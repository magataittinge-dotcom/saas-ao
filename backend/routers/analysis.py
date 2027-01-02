import hashlib
import json
import logging
import re
import threading
from collections import OrderedDict
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from sqlalchemy import null, or_
from sqlalchemy.orm import Session

from database import get_db
from models.organization import Organization
from models.user import User
from models.project import (
    PIECES_REUNIES, TEXTE_PROVISOIRE, TYPE_ADDITIF, TYPE_AE, TYPE_CCP, TYPE_DPGF, TYPE_REUNIES, Project, ProjectDocument,
    types_portant,
)
from models.compliance_item import STATUT_A_CONFIRMER, ComplianceItem
from models.document import Document
from routers.auth import get_auth_user
from services import budget_ia, registre_essais
from services.budget_ia import exiger_budget_ia  # S-01 — filet du budget d'IA par organisation et par jour
from services.ai.api_preflight import exiger_service_ia
from services.ai.cahier_des_lots import separer
from services.ai.dce_analyzer import (
    DCEAnalyzer, ClaudeAuthenticationError, ClaudeRateLimitError, ROLE_PASSE_2, entete_du_lot,
)
from services.ai.dtu_autorises import lot_cible
from services.document_tagger import (
    concerne_tous_les_lots, d_un_seul_lot, est_commune, get_documents_for_lot, ids_des_lots, rattache_au_lot, _normalize_lot_num,
)
from services.critical_fields import CLE_DOSSIER, cle_lot
from services.ouvrages_du_lot import texte_ouvrages_du_lot
from services.echeance import du_dossier, echeance_de, en_clair, meme_remise, suivre_la_remise
from services import activite_ao, additifs, ancres_projet, borne_analyse, piece_ecourtee, pipeline_tracker, quota
from services.audit_logger import log_action
from services.checklist_builder import suivre_le_dossier
from services.exigences import deja_dites, forme, rapprocher, requete_exigences_du_dossier
from services.exigences_du_lot import criteres_du_lot, criteres_du_projet, du_lot, part_du_lot
from services.garde_cout import CoutMaxDepasse   # 1c — plafond de coût réel du run
from services.chrono import chrono, chronometre
from services.journaux import motif
from services.lots_suivis import DECIDER, analyse, avancer, cle_du_lot, nom_du_lot, ouvrir
from services.nom_ao import nom_apres_lecture
from services.notifications import emettre, nom_court, prevenir_arret
from services.points_eclaircir import fichiers_recus
from services.pieces_lues import COMMUN, Lecture, envoyable, ouvrages_decrits, pour_tous_les_lots, pour_un_lot, prevoir
from services.piece_scannee import marque
from services.pieces_en_double import sans_les_doubles
from services.pieces_recues import pieces_recues
from services.project_status import ensure_relaunchable
from services.remise import dater, mal_datee
from services.sous_criteres_ecrits import detailler
from services.texte_libre import abreger
from services.version_de_piece import recentes_d_abord

logger = logging.getLogger(__name__)

UPLOADS_ROOT = Path(__file__).parent.parent / "uploads"

router = APIRouter()
from services.rate_limit import limiter  # S1.2 — limiter partagé (org-keyed)

# B10 — borne d'UNE action : 40 lots (garde de validation de la requête ; le quota
# du mois, services/quota.py, décide ensuite : Pro 30, Business 70 depuis le 2026-11-11).
_MAX_LOTS_PAR_ANALYSE = 40
# Lots ajoutés à la main dans l'écran Lots (AddLotForm : « lot1 » à « lot30 ») :
# jamais enregistrés dans lots_detectes, mais analysables (filtre par numéro).
_LOT_AJOUTE_A_LA_MAIN = re.compile(r"^lot(?:[1-9]|[12][0-9]|30)$")

IdentifiantLot = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
NomDeLot = Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)]


class AnalyzeRequest(BaseModel):
    """B10 — corps de POST /analyze. Absent ou {} : le lot ouvert. « all », seul : le dossier entier.

    Avant : `dict` non validé — {"lots": "lot1"} était parcouru caractère par
    caractère (4 unités consommées) et un doublon faussait le remboursement."""
    model_config = ConfigDict(extra="forbid")

    lots: Optional[List[IdentifiantLot]] = Field(
        default=None, min_length=1, max_length=_MAX_LOTS_PAR_ANALYSE)
    # Le nom des lots ajoutés à la main, que le dossier ne nomme pas : {"lot9": "Lot 9 — Espaces verts"}
    noms: Dict[IdentifiantLot, NomDeLot] = Field(default_factory=dict, max_length=_MAX_LOTS_PAR_ANALYSE)
    # 1a-2 — unités annoncées par le devis (POST /analyze/estimation) et confirmées par l'utilisateur. Le serveur
    # recalcule toujours le coût : ce chiffre ne sert qu'à vérifier que le devis vu est encore le bon (412 sinon).
    cout_confirme: Optional[int] = Field(default=None, ge=1, strict=True)

    @field_validator("lots")
    @classmethod
    def _sans_doublon(cls, lots):
        if lots is not None and len(set(lots)) != len(lots):
            raise ValueError("chaque lot ne figure qu'une fois")
        return lots


def conserver_source_avis(avant, apres):
    """L'analyse réécrit `infos_marche` ; l'origine de l'AO (veille : `source_avis`) doit survivre."""
    source = avant.get("source_avis") if isinstance(avant, dict) else None
    if not source:
        return apres
    return {**(apres or {}), "source_avis": source}


def _lots_inconnus(project, lot_ids: list) -> list:
    """Lots demandés qui ne sont ni détectés, ni ouverts, ni déjà suivis, ni ajoutables à la main dans l'écran Lots."""
    if lot_ids == ["all"]:
        return []
    connus = {l.get("id") for l in (project.lots_detectes or []) if isinstance(l, dict)}
    connus.update((project.selected_lot, *(project.lots_suivis or {})))
    return [l for l in lot_ids if l not in connus and not _LOT_AJOUTE_A_LA_MAIN.match(l)]


def _accord(n: int, singulier: str, pluriel: str) -> str:
    """« 1 exigence extraite », « 448 exigences extraites » : le nombre et son nom accordé (jamais « exigence(s) extraite(s) »
    dans un texte renvoyé à l'écran). Zéro s'accorde au singulier, comme en français."""
    from services.accords import accord
    return accord(n, singulier, pluriel)


def _date_courte(iso: str | None) -> str | None:
    """« 2026-12-03T10:00:00 » → « 03/12/2026 » (date de remise à zéro du quota dans un message)."""
    if not iso:
        return None
    return f"{iso[8:10]}/{iso[5:7]}/{iso[0:4]}"


def _preparer_textes(project, project_id: str, payload, db: Session) -> tuple:
    """Ce que le lancement et l'estimation partagent : documents du projet, lots demandés (refus 400/422 identiques),
    textes des passes. Rend (documents, lot_ids, texte de la passe 1, spécification par lot, fichiers tronqués, ce qui se lit)."""
    all_docs = pieces_recues(db, project_id).order_by(ProjectDocument.uploaded_at, ProjectDocument.id).all()

    if not all_docs:
        raise HTTPException(status_code=400, detail="Aucun document déposé pour ce projet")
    en_cours = project.processing_status
    if en_cours in activite_ao.DEPOT or any(d.extracted_text is None for d in all_docs):
        en_cours = activite_ao.DEPOT[0]         # une pièce lue après le départ de l'analyse n'y serait pas
    if en_cours in (*activite_ao.DEPOT, activite_ao.LOTS):
        raise HTTPException(status_code=409, detail=activite_ao.msg_occupe(en_cours, "lancer l’analyse"))

    lot_ids = (payload.lots if payload and payload.lots else None) or [project.selected_lot or "all"]
    inconnus = _lots_inconnus(project, lot_ids) if payload and payload.lots else []
    if inconnus:
        # B10 — refusé AVANT tout décompte d'unité.
        raise HTTPException(
            status_code=422,
            detail="Lot inconnu pour ce projet : " + ", ".join(inconnus)
                   + ". Choisissez les lots dans l'écran Lots.",
        )
    lot_names = {l.get("id"): l.get("nom") for l in (project.lots_detectes or [])}
    noms = {lot: nom_du_lot(project, lot, payload and payload.noms.get(lot)) for lot in lot_ids}

    lecture = prevoir(db, project, all_docs, lot_ids)
    pass1_text, lot_specs, truncated_files = _build_texts(all_docs, lot_ids, lot_names, noms, lecture)

    if not pass1_text and not any(s["pass2_text"] or s["pass2_commun"] for s in lot_specs):
        raise HTTPException(
            status_code=400,
            detail="Aucun texte extrait des documents. Déposez des PDF ou DOCX lisibles.",
        )
    return all_docs, lot_ids, pass1_text, lot_specs, truncated_files, lecture


MSG_PLAFOND_DUR = ("Ce dossier est trop volumineux pour une seule analyse. Analysez-le lot par lot, "
                   "ou retirez les pièces en double.")


def _exiger_solde(db: Session, org: Organization, unites: int, n_lots: int) -> None:
    """402 (le front ouvre la grille des offres) si le solde ne couvre pas TOUT le lancement : jamais d'analyse
    partielle. Appelé avant la prise du créneau, puis de nouveau sous le verrou de l'organisation, dans la
    transaction qui décompte (deux lancements concurrents ne dépassent jamais le quota)."""
    status = quota.get_quota_status(db, org)
    reste = max(0, status["analyses"]["limit"] - status["analyses"]["used"])
    if reste < 1:
        # Quota épuisé (essai utilisé, essai refusé à ce SIRET, quota du mois atteint) : messages existants.
        quota.check_quota(db, org, "analysis")
    if (org.plan or "free") == "free":
        # Audit 2c : l'essai déjà pris par la même entreprise (autre compte, même supprimé depuis).
        if registre_essais.essai_deja_pris(db, org):
            raise HTTPException(status_code=402, detail=registre_essais.MSG_ESSAI_DEJA_PRIS)
        # L'AO offert couvre 1 unité, donc un seul lot.
        if n_lots > 1:
            raise HTTPException(status_code=402, detail=(
                f"Votre AO offert couvre 1 analyse, soit un seul lot. Ce lancement en compte {n_lots}. "
                "Analysez un seul lot, ou choisissez une offre."))
        if unites > 1:
            raise HTTPException(status_code=402, detail=(
                f"Votre AO offert couvre 1 analyse, soit un seul lot. Ce dossier en compte {unites}. "
                "Retirez les pièces en double, ou choisissez une offre."))
        return
    if unites > reste:
        raise HTTPException(status_code=402, detail=(
            f"Ce lancement compte pour {_accord(unites, 'analyse', 'analyses')}, il vous en reste {reste} ce mois : "
            f"il en manque {unites - reste}. "
            + quota.suite_quota_atteint(org.plan, _date_courte(status["period_end"]))))


def _exiger_devis(unites: int, cout_confirme: int | None) -> None:
    """412 si le coût confirmé n'est plus celui que le serveur recalcule, ou s'il manque alors que le lancement
    compte plus d'une unité. Absent à une unité : accepté (la relance existante n'envoie rien)."""
    if cout_confirme is None and unites > 1:
        raise HTTPException(status_code=412, detail=(
            f"Ce lancement compte pour {_accord(unites, 'analyse', 'analyses')} : confirmez-le avant de lancer."))
    if cout_confirme is not None and cout_confirme != unites:
        raise HTTPException(status_code=412, detail=(
            "Le dossier a changé depuis le devis : ce lancement compte maintenant pour "
            f"{_accord(unites, 'analyse', 'analyses')}."))


# Le devis et le lancement sont des routes SYNCHRONES : FastAPI les joue dans un fil. Elles parcourent tout le dossier,
# attendent des verrous de la base et le service d'IA ; sur la boucle d'événements, une seule de ces attentes prive tous les
# clients de réponse, et deux lancements simultanés s'y bloquaient pour toujours (tests/test_api_jamais_figee.py).

@router.post("/{project_id}/analyze/estimation")
@limiter.limit("30/minute")
def estimer_analyse(
    request: Request,
    project_id: str,
    payload: AnalyzeRequest | None = None,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Combien d'unités coûterait ce lancement, sans rien lancer : aucun appel au modèle (donc pas de filet de budget
    ni de plafond de lancements), aucune écriture, aucune unité, aucune réservation. Mêmes contrôles et mêmes refus
    que `trigger_analysis`. La réponse ne porte ni texte de DCE ni nom de fichier."""
    project = _get_project_or_404(project_id, user.organization_id, db)
    _, _, pass1_text, lot_specs, _, lecture = _preparer_textes(project, project_id, payload, db)
    estimation = borne_analyse.estimer(pass1_text, lot_specs, passe1_deja_lue=not lecture.relire_commun)
    org = db.query(Organization).filter(Organization.id == user.organization_id).first()
    statut = quota.get_quota_status(db, org)["analyses"]
    solde = max(0, statut["limit"] - statut["used"])
    return {
        "lots": [{"lot_id": l.lot_id, "appels": l.appels_communs + l.appels_propres} for l in estimation.lots],
        "appels": estimation.appels_reels,
        "unites": estimation.unites,
        "solde": solde,
        "limite": statut["limit"],
        "offre": org.plan or "free",
        "confirmation_requise": estimation.unites > 1,
        "suffisant": estimation.unites <= solde,
        "depasse_plafond_dur": estimation.depasse_plafond_dur,
    }


@router.post("/{project_id}/analyze", dependencies=[Depends(exiger_budget_ia)])
@limiter.limit("5/minute")
def trigger_analysis(
    request: Request,
    project_id: str,
    payload: AnalyzeRequest | None = None,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Analyse d'un ou PLUSIEURS lots en un seul run (1 action utilisateur).

    Multi-lots mutualisé : le tronc commun (RC/CCAP/AE) est analysé UNE
    fois et partagé ; seul le spécifique (CCTP/DPGF filtrés) est analysé
    par lot. body optionnel : {"lots": ["lot1", "lot2"]} (AnalyzeRequest).
    Le premier s'ouvre au lancement (sauf si le lot ouvert en est) : un lancement refusé laisse chacun sur son lot."""
    project = _get_project_or_404(project_id, user.organization_id, db)
    ensure_relaunchable(project)  # le client l'a déclaré clos : lui seul le rouvre
    # S-04 — plafond de lancements par jour (toutes offres) : compté ici, refusés et remboursés compris.
    from services import plafonds_ia
    plafonds_ia.compter_lancement(db, user, plafonds_ia.ACTION_LANCER_ANALYSE)
    all_docs, lot_ids, pass1_text, lot_specs, truncated_files, lecture = _preparer_textes(project, project_id, payload, db)
    docs_total = len(all_docs)
    docs_sent = max((s["docs_sent"] for s in lot_specs), default=docs_total)

    logger.info("Analyse projet %s : %d lot(s) %s — tronc commun %d chars",
                project_id, len(lot_specs), [s["lot_id"] for s in lot_specs], len(pass1_text))

    # ── Quota (C1, 1a-2) : le COÛT CALCULÉ du lancement, décompté AU LANCEMENT ──
    # Coût = unités de l'ensemble du lancement (services/borne_analyse.py), recalculé ici : le chiffre confirmé par le
    # client n'est jamais cru. Tous les refus ci-dessous passent AVANT le créneau et avant toute consommation.
    estimation = borne_analyse.estimer(pass1_text, lot_specs, passe1_deja_lue=not lecture.relire_commun)
    unites = estimation.unites
    if estimation.depasse_plafond_dur:
        raise HTTPException(status_code=422, detail=MSG_PLAFOND_DUR)
    org = db.query(Organization).filter(Organization.id == user.organization_id).first()
    quota.exiger_siret_pour_essai(org)   # S-05 — ESSAI_EXIGE_SIRET (allumée par défaut, 2a)
    _exiger_solde(db, org, unites, len(lot_specs))
    _exiger_devis(unites, payload.cout_confirme if payload else None)

    # 1b — la réservation de budget suit le volume : max(forfait, appels pondérés × coût par appel). Un 429 ici passe
    # avant le créneau et toute consommation ; la dépendance libère la réservation de la route refusée.
    budget_ia.ajuster_reservation(
        db, user.organization_id, budget_ia.reservation_de(request),
        max(budget_ia.forfait("analyse"), estimation.appels_ponderes * budget_ia.cout_appel_analyse()))

    thread_name = f"synorix-analysis-{project_id[:12]}"

    # ── Garde pré-vol IA (audit risque #4) : jamais de run condamné d'avance (API down / crédit épuisé) — vérifiée AVANT
    # le créneau et toute consommation de quota.
    exiger_service_ia(db)

    # Verrou org (anti-TOCTOU R3) : créneau, recontrôle du solde et consommation sérialisés pour l'org — deux projets
    # concurrents ne dépassent plus la limite. Pris AVANT la ligne du projet, comme par la rédaction du mémoire : deux ordres
    # différents se bloqueraient l'un l'autre.
    quota.advisory_org_lock(db, org.id)

    # Anti double-run ATOMIQUE (R3) : le créneau de l'appel d'offres, 409 AVANT toute consommation. Tout refus qui suit le rend,
    # avec les verrous (rollback).
    activite_ao.reserver(db, project, activite_ao.ANALYSE, lot_ids)

    # Les `unites` lignes sont décomptées toutes ou aucune (une seule transaction) et
    # retenues par id pour un refund exact (R4). Colonne `lot` : le lot quand le
    # lancement n'en a qu'un ; sinon vide — l'unité appartient au lancement, pas à
    # un lot (personne ne lit cette colonne pour décider : refunds par id).
    try:
        _exiger_solde(db, org, unites, len(lot_specs))
    except HTTPException:
        db.rollback()  # relâche le créneau réservé (statut inchangé) + le verrou
        raise
    seul_lot = lot_specs[0]["lot_id"] if len(lot_specs) == 1 else None
    try:
        # Audit 2c : l'AO offert est désormais pris pour cette entreprise. AVANT le décompte : une ligne déjà là alors
        # que l'organisation n'a rien consommé appartient à un autre compte de la même entreprise (402).
        registre_essais.inscrire(db, org)
    except HTTPException:
        db.rollback()  # rien n'est consommé, créneau et verrou relâchés
        raise
    consumed_rows = quota.consume_n(db, org, "analysis", unites, project_id=project_id, lot=seul_lot)
    registre = UnitesDuRun([row.id for row in consumed_rows], estimation)

    # B1 — le lot s'ouvre et l'étape Lots se coche ici, au lancement effectif de la lecture. L'étape d'un lot ne RÉGRESSE jamais :
    # le relire depuis l'étape 5 ou 6 n'en fait pas revenir ; un échec le laisse à l'étape 3, à relancer.
    noms = payload.noms if payload else {}
    autre_lot = False
    if cle_du_lot(project.selected_lot) not in {cle_du_lot(lot) for lot in lot_ids}:
        autre_lot = ouvrir(project, lot_ids[0], noms.get(lot_ids[0]))
    for lot in lot_ids:
        avancer(project, lot, (2,), DECIDER, noms.get(lot))
    project.status = "en_cours"
    # R5 — trace les unités du run EN COURS : si le process meurt avant la
    # livraison, la réconciliation au boot les recréditera exactement.
    project.active_run_consumptions = json.dumps(list(registre.ids))
    db.commit()  # persiste créneau + consommations + trace, relâche les verrous
    if autre_lot:
        suivre_le_dossier(db, project_id, user.organization_id)       # son acte d'engagement, son tableau de prix

    pipeline_tracker.start_pipeline(project_id, "analysis")
    pipeline_tracker.start_step(project_id, "preparation")
    pipeline_tracker.complete_step(project_id, "preparation")

    # ── Run DÉTACHÉ (thread démon) : l'analyse survit à la navigation, au
    # rechargement de page et à la coupure de la connexion HTTP.
    org_id = user.organization_id
    thread = threading.Thread(
        target=_run_analysis_job,
        args=(project_id, org_id, pass1_text, lot_specs,
              docs_sent, docs_total, truncated_files, registre),
        kwargs={"lecture": lecture, "reservation": budget_ia.reservation_de(request)},   # S-01 : sa réservation, exacte
        daemon=True,
        name=thread_name,
    )
    thread.start()

    return {
        "status": "started",
        "project_id": project_id,
        "lots": [s["lot_id"] for s in lot_specs],
        "docs_sent": docs_sent,
        "docs_total": docs_total,
        "unites": unites,
    }


# ── Construction des textes (tronc commun / spécifique par lot) ──────────────
#
# B2 (décision de Mohamed, 25/10/2026) : l'AE part en passe 1 ; la DPGF ne part
# jamais en tableur brut ni avec une colonne de prix : seule la liste de ses
# ouvrages (désignation, unité, quantité donnée par l'acheteur), lue sans IA,
# part en passe 2. Une pièce remplie par l'entreprise (DPGF chiffrée, AE signé)
# ne part jamais à l'IA. Quelle pièce part dans quelle passe : services/pieces_lues.py.
# Les additifs viennent en dernier : ils corrigent les autres (services/additifs.py).

_TYPES_ANCRAGE = frozenset({"rc", "ccap", "cctp", TYPE_AE, TYPE_DPGF, TYPE_ADDITIF, *PIECES_REUNIES})
# L'en-tête de section que lit l'IA, dans les mots de ses consignes : la passe 1 lit le RC et le CCAP, la passe 2 le CCTP.
_LIBELLES = {TYPE_AE: "AE", TYPE_CCP: "CCAP ET CCTP RÉUNIS", TYPE_REUNIES: "RC, CCAP ET CCTP RÉUNIS"}


def _entete(doc) -> str:
    type_ = doc.type or "autre"
    return f"=== {_LIBELLES.get(type_, type_.upper())}{marque(doc)} — {doc.file_name} ===\n"


def _build_texts(all_docs, lot_ids, lot_names, noms, lecture: Lecture) -> tuple:
    """(texte de la passe 1, spécification par lot, fichiers tronqués) — bloquant."""
    pass1_text, truncated = _build_pass1_text(all_docs, lecture.seules[COMMUN], lecture.ecartees)
    truncated_files = list(truncated)
    lot_specs = []
    for lot_id in lot_ids:
        spec = _build_lot_spec(all_docs, lot_id, lot_names, noms.get(lot_id), lecture.seules[cle_lot(lot_id)])
        truncated_files.extend(spec.pop("truncated"))
        lot_specs.append(spec)
    return pass1_text, lot_specs, truncated_files


# Garde-fou anti-pathologique PAR DOCUMENT (~500 pages, ~40 tranches, comptées en unités avant le lancement). Le chunking
# anti-troncature couvre 100 % en deçà. Tout dépassement est REMONTÉ à l'utilisateur (processing_detail), jamais silencieux.
# À 500 000, un CCTP de 242 pages pour dix lots s'arrêtait avant le dernier.
_SAFETY_MAX_CHARS = 1_500_000


def _safety(doc: ProjectDocument, truncated: list) -> str:
    text = doc.extracted_text
    if len(text) > _SAFETY_MAX_CHARS:
        logger.warning("[Analysis] pièce %s : %d chars > garde-fou %d → tronqué (REMONTÉ à l'utilisateur)",
                       doc.id, len(text), _SAFETY_MAX_CHARS)
        truncated.append(doc.file_name)
        return text[:_SAFETY_MAX_CHARS]
    return text


def _sections(docs, all_docs, truncated: list) -> list:
    """(pièce, son texte sous son en-tête), sans doublon : les pièces du dossier, puis les additifs, du plus ancien au plus récent."""
    retenues = sans_les_doubles(d for d in docs if envoyable(d))
    return [(d, _entete(d) + _safety(d, truncated)) for d in retenues if d.type != TYPE_ADDITIF] + [
        (d, additifs.entete(d, all_docs) + _safety(d, truncated)) for d in additifs.dans_l_ordre(retenues)]


# De deux pièces qui disent un même fait, la première lue l'emporte (`fusionner_infos_marche`) : le règlement, puis le CCAP. Déposées dans
# l'ordre de leurs noms, l'acte d'engagement passerait devant. De deux règlements, le plus récent (services/version_de_piece.py).
_RANG_PASSE_1 = {type_: rang for rang, type_ in enumerate(("rc", TYPE_REUNIES, "ccap", TYPE_CCP, TYPE_AE))}


def _build_pass1_text(all_docs, seules=None, ecartees=frozenset()) -> tuple:
    """Texte du tronc commun (RC, CCAP, AE commun, additifs) — identique pour tous les lots.
    Un AE propre à un lot part avec ce lot (passe 2). `seules` : les seules pièces à lire, s'il n'y en a pas d'autres.
    `ecartees` : les CCAP d'autres lots."""
    truncated: list = []
    docs = sorted(recentes_d_abord(d for d in all_docs if pour_tous_les_lots(d) and d.id not in ecartees and (not seules or d.id in seules)),
                  key=lambda d: _RANG_PASSE_1.get(d.type, len(_RANG_PASSE_1)))
    return "\n\n".join(texte for _, texte in _sections(docs, all_docs, truncated)), truncated


def _build_lot_spec(all_docs, lot_id, lot_names, nom=None, seules=None) -> dict:
    """pass2_text + en-tête de contexte pour UN lot : CCTP (d'un cahier de tous les lots, ses pages et les communes :
    services/ai/cahier_des_lots.py), AE propre au lot, additifs et, si aucun cahier ne décrit
    ses ouvrages, leur liste lue dans la DPGF (jamais le tableur brut) ; celle d'un additif, toujours. Bloquant (DPGF lue).
    `lot_names` : les lots que le dossier nomme ; `nom` : celui d'un lot qu'il ne nomme pas ;
    `seules` : les seules pièces à lire, quand le reste l'est déjà (services/pieces_lues.py)."""
    truncated: list = []
    lots_du_rc = list(lot_names)   # ids des lots du RC : sous-lots rattachés au lot
    docs = get_documents_for_lot(all_docs, lot_id, lots_du_rc)
    lot_num_norm = _normalize_lot_num(lot_id) if lot_id and lot_id != "all" else None
    lot_label = lot_names.get(lot_id) or nom or (f"Lot {lot_num_norm}" if lot_num_norm else None)
    pieces = len(docs)
    if lot_num_norm:
        docs = separer(docs, lot_cible(lot_id, lot_label, [{"id": id_, "nom": nom_} for id_, nom_ in lot_names.items()]))

    parts: list = []
    communs: list = []   # pièces communes à tous les lots (lot 00, CCTP sans lot) : préfixe en cache
    siennes = bool(lot_num_norm)        # les autres ne sont écrites que pour ce lot ; « 1 » vaut pour 1a et 1b
    for doc, texte in _sections([d for d in docs if pour_un_lot(d) and (seules is None or d.id in seules)], all_docs, truncated):
        commune = concerne_tous_les_lots(doc.related_lots, lots_du_rc)
        (communs if commune else parts).append(texte)
        siennes = siennes and (commune or (d_un_seul_lot(doc.related_lots) and _normalize_lot_num(doc.related_lots[0]).startswith(lot_num_norm)))
    if seules is None:
        decrits = ouvrages_decrits(filter(envoyable, docs), filter(envoyable, all_docs))
        tableaux = [d for d in all_docs if d.type == TYPE_ADDITIF] if decrits else all_docs     # un tableau corrigé change le dossier
        ouvrages = texte_ouvrages_du_lot(tableaux, lot_id, UPLOADS_ROOT, lot_label, lots_du_rc)
        if ouvrages:
            parts.append(ouvrages)

    return {
        "lot_id": lot_id or "all",
        "lot_label": lot_label,
        "etape": f"Analyse des pièces techniques — {lot_label}" if lot_label else "Analyse des pièces techniques",      # sans lots : « all »
        "pass2_text": "\n\n".join(parts) if parts else None,
        # Identique pour tous les lots : envoyé en premier, en cache (décision du 26/10).
        "pass2_commun": "\n\n".join(communs) if communs else None,
        "lot_header": entete_du_lot(lot_label),
        "entete_propre": entete_du_lot(lot_label, sa_piece=siennes),
        "docs_sent": pieces,
        "truncated": truncated,
    }


# B9 — même formule que la garde pré-vol (503) : le service ne peut pas servir.
_MSG_IA_INDISPONIBLE = "Synorix est momentanément indisponible. Relancez l'analyse dans quelques minutes."
# 1c — le coût réel du run a dépassé son plafond (`ANALYSE_COUT_MAX_EUR` × unités décomptées au lancement).
MSG_ARRET_COUT = ("L'analyse a été arrêtée, ce dossier dépasse ce qu'une analyse peut lire. "
                  "Elle ne vous est pas décomptée.")


_MSG_IA_SATUREE = "Synorix est très sollicité en ce moment. Relancez l'analyse dans une minute."


def _message_echec(motifs: list) -> str:
    if "rate_limit" in motifs:
        return _MSG_IA_SATUREE
    return _MSG_IA_INDISPONIBLE if "auth" in motifs else "Erreur lors de l'analyse IA. Relancez l'analyse."


def _fail_analysis(project_id: str, user_message: str, tracker_reason: str) -> None:
    """Échec du job : statut erreur EXPLICITE, jamais de régression d'étape. Le flux de progression porte la phrase du
    produit (l'écran l'affiche) ; la raison technique va au journal, jamais à l'écran."""
    from database import SessionLocal
    logger.warning("Analyse %s en échec : %s", project_id, tracker_reason)
    pipeline_tracker.fail_pipeline(project_id, user_message)
    db = SessionLocal()
    try:
        project = db.query(Project).filter(Project.id == project_id).first()
        if project:
            project.processing_status = "error"
            project.processing_detail = user_message
            project.active_run_consumptions = None  # R5 — run terminé (échec)
            prevenir_arret(db, project, redaction=False, pourquoi=user_message)
            db.commit()
    finally:
        db.close()


def _build_anchor_docs(db: Session, project_id: str, lot: str | None = None, ecartees: frozenset = frozenset()) -> tuple:
    """(textes, chemins PDF, rangs) des pièces où l'ancrage cherche les sources.

    Seules les pièces que l'IA a reçues pour la portée peuvent servir de
    source (sur Gueux, 73 exigences du lot 05 étaient sourcées dans le CCTP
    d'un autre lot, que l'IA n'avait pas reçu) :
      '_commun'       → pièces de la passe 1 (RC, CCAP, AE commun) ;
      'lotN' ou 'all' → pièces de la passe 2 (get_documents_for_lot) : CCTP, AE
                        propre au lot, et DPGF du lot quand ses ouvrages partent à
                        l'IA (son texte sert à retrouver les extraits qui les citent) ;
      None            → toutes les pièces ancrables.
    Une pièce remplie par l'entreprise n'est jamais une source, ni `ecartees` : les CCAP d'autres lots, que l'IA n'a pas reçus.
    rangs : 0 = pièce propre au lot, 1 = pièce commune (« all », non rattachée)."""
    docs = [d for d in pieces_recues(db, project_id).order_by(ProjectDocument.file_name) if d.id not in ecartees]
    lots = ids_des_lots(projet) if (projet := db.get(Project, project_id)) else []
    if lot == COMMUN:
        retenus = [d for d in docs if pour_tous_les_lots(d)]
    elif lot:
        siens = get_documents_for_lot(docs, lot, lots)
        decrits = ouvrages_decrits(filter(envoyable, siens), filter(envoyable, docs))
        retenus = [d for d in siens if pour_un_lot(d) or (d.type == TYPE_DPGF and not decrits)]
    else:
        retenus = [d for d in docs if d.type in _TYPES_ANCRAGE]
    cible = _normalize_lot_num(lot) if lot and lot not in (COMMUN, "all") else None
    texts, paths, rangs = {}, {}, {}
    for d in sans_les_doubles(retenus):                       # la même pièce en Word et en PDF : le PDF, qui a des pages à montrer
        txt = d.extracted_text or ""
        if len(txt) < 50 or txt.startswith(TEXTE_PROVISOIRE):
            continue
        texts[d.file_name] = txt
        propre = cible is not None and any(
            rattache_au_lot(str(t), cible, lots) for t in (d.related_lots or []) if t not in ("all", "info"))
        rangs[d.file_name] = 0 if propre else 1
        if chemin := ancres_projet.chemin_pdf(d):
            paths[d.file_name] = str(chemin)
    return texts, paths, rangs


def _requirements_from_rows(rows) -> list:
    return [{
        "exigence": r.exigence_text, "source_document": r.source_document,
        "source_page": r.source_page, "source_excerpt": r.source_excerpt,
        "category": r.category, "priority": r.priority,
    } for r in rows]


@dataclass
class UnitesDuRun:
    """Unités décomptées par CE lancement (ids exacts, R4) et l'estimation qui les a chiffrées (1a-2). Les unités
    ne sont attachées à aucun lot : ce qui reste dû se recalcule sur les lots encore dus (`_rendre_unites`)."""
    ids: list
    estimation: borne_analyse.Estimation


def _rendre_unites(db, registre: UnitesDuRun, lots_dus) -> None:
    """Échec TECHNIQUE (panne API/5xx/crédit) d'un ou plusieurs lots : ce qui reste dû est
    `borne_analyse.unites_pour(estimation, lots_dus)` — lots livrés ou encore en cours, hors lots en échec ; tout
    échoue → 0. Rend la DIFFÉRENCE avec les unités encore détenues, EXACTEMENT par id (R4) — jamais « la ligne la
    plus récente », donc jamais l'unité livrée d'un autre run. Idempotent (rappelé pour les mêmes lots : la
    différence est nulle) ; jamais appelé quand l'IA a tourné mais que le DCE n'a rien donné (no_requirements : due)."""
    if not registre.ids:
        return
    dues = borne_analyse.unites_pour(registre.estimation, lots_dus)
    a_rendre = registre.ids[dues:] if dues < len(registre.ids) else []
    if not a_rendre:
        return
    db.rollback()       # une écriture refusée par la base laissait la session inutilisable : l'unité n'était jamais rendue
    try:
        quota.refund_ids(db, a_rendre)
        db.commit()
        del registre.ids[dues:]
    except Exception:
        logger.exception("Refund quota impossible (unités à rendre : %d)", len(a_rendre))
        db.rollback()


def _run_analysis_job(*args, **kwargs) -> None:
    """S-01 — le travail ci-dessous, et ses jetons facturés (lignes « jetons » du journal) inscrits dans `couts_ia`
    à la fin, réussite ou échec, et la réservation du budget d'IA réglée (services/budget_ia.py).

    1c — plafond de coût réel du run posé dans son contexte (`services/garde_cout.py`) : `ANALYSE_COUT_MAX_EUR` ×
    unités décomptées AU LANCEMENT (avant tout remboursement) ; et une ligne de calibrage au journal à la fin de
    chaque lancement (réussite, échec, arrêt)."""
    from services import couts_ia, garde_cout, jetons
    from services.ai import modeles
    reservation = kwargs.pop("reservation", None)      # référence exacte de la réservation du budget d'IA
    org_id = kwargs.get("org_id", args[1] if len(args) > 1 else None)
    project_id = kwargs.get("project_id", args[0] if args else None)
    registre = kwargs.get("registre", args[7] if len(args) > 7 else None)
    unites = len(registre.ids) if registre is not None else 0
    plafond = borne_analyse.cout_max_eur() * unites
    issue = "echec"
    with modeles.figer(), jetons.collecter() as collecte, garde_cout.plafonner(plafond):
        try:
            issue = _run_analysis_job_corps(*args, **kwargs) or "echec"
        finally:
            _journaliser_calibrage(project_id, registre, unites, plafond, collecte, issue)
            if org_id:
                couts_ia.enregistrer_collecte(
                    org_id, "analyse", collecte, reference=project_id,
                    reservation=reservation)


def _journaliser_calibrage(project_id, registre, unites: int, plafond: float, collecte: list, issue: str) -> None:
    """1c — la ligne `calibrage` du lancement (`borne_analyse.ligne_calibrage`). Ne lève jamais."""
    from services import couts_ia
    try:
        if registre is None or registre.estimation is None:
            return
        cout = sum(couts_ia.calculer(modele, usage)[1] for modele, usage in collecte)
        logger.info(borne_analyse.ligne_calibrage(
            registre.estimation, appels_reels=len(collecte), unites=unites,
            unites_rendues=unites - len(registre.ids), cout_eur=cout, plafond_eur=plafond, issue=issue,
            projet=project_id))
    except Exception:
        logger.warning("Ligne de calibrage impossible (analyse %s)", project_id, exc_info=True)


def _arreter_pour_cout(db, registre: "UnitesDuRun", project_id: str, arret: CoutMaxDepasse) -> str:
    """1c — le coût réel du run dépasse son plafond : le run ENTIER s'arrête. Aucun lot n'est livré par ce run (même
    ceux qui ont fini), TOUTES les unités du lancement sont rendues (par id, R4), le dossier passe en erreur (R5 : la
    trace du run est vidée par `_fail_analysis`). Le coût déjà dépensé est inscrit par l'enveloppe (`finally`)."""
    logger.warning("Analyse %s arrêtée par la garde de coût : %.4f € > %.2f €",
                   project_id, arret.cout_eur, arret.plafond_eur)
    _rendre_unites(db, registre, [])
    _fail_analysis(project_id, MSG_ARRET_COUT, "cout_max")
    return "arret_cout"


@chronometre("analyse", lot=lambda a: [s.get("lot_id") for s in a.get("lot_specs") or []])
def _run_analysis_job_corps(
    project_id: str,
    org_id: str,
    pass1_text: str,
    lot_specs: list,
    docs_sent: int,
    docs_total: int,
    truncated_files: list,
    registre: UnitesDuRun,
    lecture: Lecture | None = None,
) -> None:
    """Analyse multi-lots MUTUALISÉE — thread démon, session DB propre.

    Tronc commun (pass1) : analysé une fois, puis réutilisé tant que ses pièces
    ne changent pas (`lecture`), ou complété des seuls additifs venus s'y ajouter ;
    un lot aussi. Spécifique (pass2) : par lot, en parallèle
    borné (2). Jamais d'exception qui fuit. `registre` : unités décomptées au
    lancement ; à chaque échec technique, `_rendre_unites` rend ce qui n'est
    plus dû (lots en échec retirés du calcul). Rend l'issue du lancement
    (`borne_analyse.ISSUES`) pour la ligne de calibrage (1c)."""
    from concurrent.futures import ThreadPoolExecutor
    from database import SessionLocal
    from services.ai.prompts import DCE_PASS1_SYSTEM, DCE_PASS2_SYSTEM

    analyzer = DCEAnalyzer()
    db = SessionLocal()
    try:
        # ── Tronc commun ────────────────────────────────────────────────────
        pipeline_tracker.start_step(project_id, "analyzing_pass1")
        # Ce qui ressert : les exigences de chaque portée qui n'est pas relue en entier.
        seules = lecture.seules if lecture else {COMMUN: frozenset()}
        ecartees = lecture.ecartees if lecture else frozenset()
        portees = {COMMUN: COMMUN} | {spec["lot_id"]: cle_lot(spec["lot_id"]) for spec in lot_specs}
        en_place = {lot: _requirements_from_rows(db.query(ComplianceItem).filter(
            ComplianceItem.project_id == project_id, ComplianceItem.lot == lot).all())
            for lot, cle in portees.items() if seules.get(cle) is not None}
        commun_reqs = en_place.get(COMMUN, [])
        projet = db.query(Project).filter(Project.id == project_id).one()
        faits_ranges, remise = (projet.infos_marche, projet.criteres_jugement), echeance_de(projet)
        lots_detectes = projet.lots_detectes
        recus = fichiers_recus(nom for nom, in pieces_recues(db, project_id, ProjectDocument.file_name).order_by(ProjectDocument.uploaded_at, ProjectDocument.id))
        # B5 — lecture finie : valeurs copiées, connexion rendue au pool AVANT la passe 1
        # (plusieurs minutes d'appels IA). La session se rouvre d'elle-même à l'écriture.
        db.rollback()
        a_verifier: set = set()       # les pièces que l'IA n'a pas lues jusqu'au bout

        try:
            if commun_reqs and not (lecture and lecture.relire_commun):
                logger.info("Analyse %s : tronc commun RÉUTILISÉ (%d exigences, 0 appel Claude)",
                            project_id, len(commun_reqs))
            else:
                completer = bool(commun_reqs)       # seuls des additifs sont lus : ils corrigent les faits déjà rangés
                r1 = analyzer._run_pass_chunked(
                    pass1_text, DCE_PASS1_SYSTEM, "passe1-admin",
                    project_id, f"{recus}\n\n", "Analyse des pièces administratives",
                )
                relevees = r1.get("requirements", [])
                a_verifier.update(r1.get("a_verifier", ()))
                lus = r1.get("additifs") or []
                pieces = pieces_recues(db, project_id).filter(ProjectDocument.type.in_(types_portant("rc", "ccap"))).all()
                infos, criteres = additifs.corriger(
                    *(faits_ranges if completer else (dater(r1.get("infos_marche"), pieces), r1.get("criteres_jugement"))), lus, pieces)
                if not completer:
                    _ancrer_points_safe(db, project_id, infos, criteres, ecartees, tuple(s["lot_id"] for s in lot_specs))
                _anchor_requirements_safe(db, project_id, relevees, COMMUN, ecartees)
                commun_reqs = commun_reqs + _ranger_commun(db, project_id, org_id, relevees, criteres, infos, lecture, completer)
        except CoutMaxDepasse as arret:
            # 1c — AVANT `except Exception` : un arrêt de coût n'est jamais une panne ordinaire.
            return _arreter_pour_cout(db, registre, project_id, arret)
        except ClaudeRateLimitError as e:
            logger.warning("Rate limit Anthropic projet %s : %s", project_id, motif(e))
            _rendre_unites(db, registre, [])   # tronc commun en échec : aucun lot livré
            _fail_analysis(project_id, _MSG_IA_SATUREE, "rate_limit")
            return "echec"
        except ClaudeAuthenticationError as e:
            # B9 — clé refusée : échec propre, unités rendues (plus jamais de
            # jeu de démonstration enregistré comme une vraie analyse).
            logger.error("Clé API refusée (analyse %s) : %s", project_id, motif(e))
            _rendre_unites(db, registre, [])   # tronc commun en échec : aucun lot livré
            _fail_analysis(project_id, _MSG_IA_INDISPONIBLE, "auth")
            return "echec"
        except Exception as e:
            logger.error("Erreur analyse IA (tronc commun) %s", project_id, exc_info=True)
            _rendre_unites(db, registre, [])   # tronc commun en échec : aucun lot livré
            _fail_analysis(project_id, "Erreur lors de l'analyse IA. Relancez l'analyse.", motif(e))
            return "echec"

        pipeline_tracker.complete_step(project_id, "analyzing_pass1")
        pipeline_tracker.start_step(project_id, "analyzing_pass2")

        # ── Spécifique par lot, parallèle borné (2) ─────────────────────────
        # Pièces communes (Généralités…) : même préfixe pour tous les lots,
        # en cache. Le premier lot qui y arrive écrit le
        # cache seul ; les autres attendent, puis le lisent en parallèle.
        verrou_commun = threading.Lock()
        cache_ecrit = threading.Event()

        def _partie_commune(spec):
            def _analyser():
                return analyzer._run_pass_chunked(
                    spec["pass2_commun"], DCE_PASS2_SYSTEM, f"passe2-{spec['lot_id']}-commun",
                    project_id, spec["lot_header"],
                    spec["etape"],
                    entete_apres=True,
                    role=ROLE_PASSE_2,
                )
            if not cache_ecrit.is_set():
                with verrou_commun:
                    if not cache_ecrit.is_set():
                        try:
                            return _analyser()
                        finally:
                            cache_ecrit.set()
            return _analyser()

        def _one_lot(spec):
            with chrono("analyse_lot", project_id, spec["lot_id"]):
                return _analyser_un_lot(spec)

        def _analyser_un_lot(spec):
            exigences: list = []
            if spec["pass2_commun"]:
                commune = _partie_commune(spec)
                exigences.extend(commune.get("requirements", []))
                a_verifier.update(commune.get("a_verifier", ()))
            if spec["pass2_text"]:
                r2 = analyzer._run_pass_chunked(
                    spec["pass2_text"], DCE_PASS2_SYSTEM, f"passe2-{spec['lot_id']}",
                    project_id, spec["entete_propre"],
                    spec["etape"],
                    role=ROLE_PASSE_2,
                )
                exigences.extend(r2.get("requirements", []))
                a_verifier.update(r2.get("a_verifier", ()))
            return spec, {"requirements": exigences}

        results = []
        failed_lots = []
        failed_lot_ids = set()
        arret_cout = None   # 1c — la garde de coût s'est déclenchée dans un lot : tout le run s'arrête

        def _lots_dus():
            # Lots livrés ou encore en cours : tous, sauf ceux déjà en échec.
            return [s["lot_id"] for s in lot_specs if s["lot_id"] not in failed_lot_ids]
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                # S-01 — `transmettre` : la collecte des jetons (couts_ia) suit chaque fil du pool.
                from services.jetons import transmettre
                futures = [(pool.submit(transmettre(_one_lot), spec), spec) for spec in lot_specs]
                for fut, spec in futures:
                    try:
                        results.append(fut.result())     # sans délai : le pool attend ses fils, et un lot lu est payé
                    except CoutMaxDepasse as arret:
                        # 1c — pas un « lot en échec » : noté, et les autres lots finissent (leurs appels déjà
                        # partis vont au bout ; la garde refuse tout nouvel appel). Décision après le pool.
                        arret_cout = arret_cout or arret
                    except ClaudeRateLimitError:
                        failed_lots.append("rate_limit")
                        failed_lot_ids.add(spec["lot_id"])
                        _rendre_unites(db, registre, _lots_dus())
                    except ClaudeAuthenticationError:
                        failed_lots.append("auth")   # B9
                        failed_lot_ids.add(spec["lot_id"])
                        _rendre_unites(db, registre, _lots_dus())
                    except Exception as e:
                        logger.error("Analyse lot échouée (projet %s, %s)", project_id, spec["lot_id"], exc_info=True)
                        failed_lots.append(motif(e))
                        failed_lot_ids.add(spec["lot_id"])
                        _rendre_unites(db, registre, _lots_dus())
        except Exception as e:
            # Exception au niveau du pool (submit/__exit__) : les lots ni
            # aboutis ni déjà remboursés restent consommés sans livraison —
            # on les rembourse et on les signale (invariant « consommé ⇒
            # livré ou remboursé »), plus jamais avalé en silence.
            logger.error("Pool lots (projet %s)", project_id, exc_info=True)
            done_ids = {rs["lot_id"] for rs, _ in results}
            orphaned = [s["lot_id"] for s in lot_specs
                        if s["lot_id"] not in done_ids and s["lot_id"] not in failed_lot_ids]
            for lot_id in orphaned:
                failed_lots.append(motif(e))
                failed_lot_ids.add(lot_id)
            _rendre_unites(db, registre, _lots_dus())

        if arret_cout is not None:
            # 1c — aucun lot livré par ce run, même ceux qui ont fini : rien n'est persisté ni rangé « Analysé ».
            return _arreter_pour_cout(db, registre, project_id, arret_cout)

        if not results and failed_lots:
            _fail_analysis(project_id, _message_echec(failed_lots), ";".join(failed_lots))
            return "echec"

        pipeline_tracker.complete_step(project_id, "analyzing_pass2")
        pipeline_tracker.start_step(project_id, "finalizing")

        # ── Persistance par lot + finalisation ──────────────────────────────
        # delivered_lots : chaque lot dont la compliance est PERSISTÉE (donc
        # livrée). En cas de crash finalize, on ne rembourse QUE les lots non
        # livrés (R4/R6) — un lot déjà en base et consultable reste dû.
        all_requirements = list(commun_reqs)
        delivered_lots = set()
        noms_additifs = {nom for nom, in pieces_recues(db, project_id, ProjectDocument.file_name).filter(ProjectDocument.type == TYPE_ADDITIF)}
        projet = db.query(Project).filter(Project.id == project_id).first()
        echeance = echeance_de(projet) if projet else None
        for spec, r2 in results:
            vaut = du_lot(spec["lot_id"], lots_detectes)
            communes = [r for r in commun_reqs if vaut(r.get("exigence"), r.get("source_excerpt"))]
            reqs2 = _dedup_against(r2.get("requirements", []), communes)
            _anchor_requirements_safe(db, project_id, reqs2, spec["lot_id"])      # dit la pièce de chacune, que l'IA nomme à sa façon
            reqs2 = _bien_datees(reqs2, noms_additifs, echeance)
            reqs2 = [r for r, dite in zip(reqs2, deja_dites(reqs2, communes, noms_additifs)) if not dite]
            rangees = _persist_scope(db, project_id, reqs2, spec["lot_id"], completer=spec["lot_id"] in en_place)
            delivered_lots.add(spec["lot_id"])
            all_requirements.extend(en_place.get(spec["lot_id"], []) + rangees)
            logger.info("Analyse %s : lot %s → %d exigences spécifiques",
                        project_id, spec["lot_id"], len(reqs2))

        livre = _finalize_analysis(db, project_id, org_id, all_requirements, docs_sent, docs_total,
                                   lot_specs=lot_specs, truncated_files=truncated_files, a_verifier=a_verifier,
                                   failed_lots=failed_lots, lots_livres=delivered_lots, lecture=lecture, remise=remise)
        return ("partiel" if failed_lots else "livre") if livre else "echec"
    except Exception as e:
        logger.error("Analyse %s : échec de finalisation", project_id, exc_info=True)
        # Refund EXACT : seuls les lots NON livrés sont retirés du calcul ; les
        # lots livrés restent dus (fini le blanket « tout rembourser » qui
        # offrait les lots livrés et pouvait supprimer l'unité d'un run
        # historique, cf. R4). Les lots déjà en échec ont déjà été retirés.
        _delivered = locals().get("delivered_lots", set())
        _rendre_unites(db, registre, [s["lot_id"] for s in lot_specs if s["lot_id"] in _delivered])
        _fail_analysis(project_id, "Erreur lors de l'enregistrement des résultats. Relancez l'analyse.", motif(e))
        return "echec"
    finally:
        db.close()


def _bien_datees(exigences: list, additifs: set[str], echeance: dict | None) -> list:
    """Sans la date de remise qu'une réponse de l'acheteur écrit avec l'année d'avant : le règlement donne la bonne, et la sienne est passée."""
    jour = date.fromisoformat(echeance["date"]) if echeance else None
    return [e for e in exigences if e.get("source_document") not in additifs or not mal_datee(e.get("exigence") or "", jour)]


def _dedup_against(new_reqs: list, existing: list) -> list:
    """Écarte les exigences déjà présentes dans le tronc commun : le même texte, en entier (deux exigences qui commencent pareil n'en font
    pas une : « … avec garantie minimale de 8 M€… », puis « … de 2 M€… »), ou le même passage dit autrement : les deux passes lisent un
    additif, et l'IA n'y met pas deux fois les mêmes mots."""
    seen = {forme(r.get("exigence")) for r in existing}
    nouvelles = [r for r in new_reqs if forme(r.get("exigence")) not in seen]
    return [r for r, connue in zip(nouvelles, rapprocher(nouvelles, existing)) if connue is None]


def _anchor_requirements_safe(db: Session, project_id: str, requirements: list,
                              lot: str | None = None, ecartees: frozenset = frozenset()) -> None:
    """Ancrage des sources d'une portée ('_commun' ou un lot), non bloquant."""
    from services.ai.excerpt_anchor import anchor_requirements, resolve_pages
    try:
        texts, paths, rangs = _build_anchor_docs(db, project_id, lot, ecartees)
        db.rollback()   # B5 : lecture finie ; l'ancrage lit des PDF sans tenir de connexion
        anchor_requirements(requirements, texts, rangs)
        resolve_pages(requirements, paths)
    except Exception:
        logger.warning("Ancrage des sources échoué (non bloquant)", exc_info=True)


def _ancrer_points_safe(db: Session, project_id: str, infos: dict, criteres: list | None = None, ecartees: frozenset = frozenset(),
                        lots: tuple[str, ...] = ()) -> None:
    """« Points à éclaircir » de la passe 1 : bornés, sans question de prix, extraits ancrés sur le dossier (verbatim) ;
    un point sans source retrouvée est écarté. Non bloquant : une panne ici ne coûte jamais l'analyse."""
    from services import points_eclaircir as pe
    if not isinstance(infos, dict) or pe.CLE_INFOS not in infos:
        return
    try:
        pieces = pieces_recues(db, project_id).filter(ProjectDocument.type.in_((*types_portant("rc", "ccap", "cctp"), TYPE_AE, TYPE_ADDITIF))).all()
        communes = [d for d in pieces if d.type in (TYPE_AE, TYPE_ADDITIF) or est_commune(d.related_lots)]
        points = pe.sans_reponse_ecrite(pe.normaliser(infos.get(pe.CLE_INFOS), faits=pe.faits_connus(criteres, infos)), pe.preparation_ecrite(communes))
        points = pe.precedes(points, pe.du_texte(communes, lots))
        coupees = piece_ecourtee.questions(communes)
        if points:
            texts, paths, rangs = _build_anchor_docs(db, project_id, COMMUN, ecartees)
            db.rollback()
            points = pe.ancrer(points, texts, paths, rangs)
        infos[pe.CLE_INFOS] = pe.fusionner(coupees, points)         # leur source est un sommaire, que l'ancrage écarte
    except Exception:
        logger.warning("Points à éclaircir non ancrés (non bloquant)", exc_info=True)
        infos.pop(pe.CLE_INFOS, None)


def _persist_scope(db: Session, project_id: str, requirements: list,
                   lot: str, also_null: bool = False, completer: bool = False) -> list:
    """Remplace les exigences d'UN scope (lot) — ne touche JAMAIS les
    autres lots (fini l'écrasement global). Une exigence qui y était déjà
    garde sa ligne, donc la confirmation du client. `completer` : celles
    qui y sont restent telles quelles, les nouvelles les suivent. Rend
    celles qui sont écrites."""
    portee = ComplianceItem.lot == lot
    rangees = db.query(ComplianceItem).filter(
        ComplianceItem.project_id == project_id, or_(portee, ComplianceItem.lot.is_(None)) if also_null else portee,
    ).order_by(ComplianceItem.created_at, ComplianceItem.id).all()
    # Les exigences se lisent partout dans l'ordre de leur création : relue, une portée garde sa place parmi les autres.
    dates = [ligne.created_at for ligne in rangees if ligne.created_at] or [datetime.utcnow()]
    debut = max(dates) + timedelta(microseconds=1) if completer else min(dates)
    gardees = set(rangees) if completer else set()
    ecrites = []
    for rang, (req, ligne) in enumerate(zip(requirements, rapprocher(requirements, rangees))):
        if ligne is not None and completer:
            continue
        ecrites.append(req)
        if ligne is None:
            ligne = ComplianceItem(project_id=project_id, status=STATUT_A_CONFIRMER)
            db.add(ligne)
        gardees.add(ligne)
        ligne.lot = lot
        ligne.exigence_text = req.get("exigence", "")
        ligne.source_document = req.get("source_document")
        ligne.source_page = _page_source(req.get("source_page"))
        ligne.source_excerpt = req.get("source_excerpt")
        ligne.source_excerpt_ia = req.get("source_excerpt_ia")
        ligne.ancrage_niveau = req.get("ancrage_niveau")
        ligne.ancrage_score = req.get("ancrage_score")
        ligne.ancre = null()            # recalculée en fin d'analyse : sa pièce a pu être remplacée
        ligne.category = _safe_category(req.get("category"))
        ligne.priority = _safe_priority(req.get("priority"))
        ligne.piece = req.get("piece") or null()
        ligne.created_at = debut + timedelta(microseconds=rang)
    for ligne in rangees:
        if ligne not in gardees:
            db.delete(ligne)
    db.commit()
    return ecrites


def _pieces_du_perimetre(project: Project, docs: list, cle: str | None) -> list:
    """Les pièces où se lisent les faits de ce lot (une clé de `critical_fields`) : les siennes et les communes. Le cahier d'un autre lot
    ne lui impose ni visite ni délai."""
    return get_documents_for_lot(docs, None if cle == CLE_DOSSIER else cle, ids_des_lots(project), avec_info=True)


def _champs_par_lot(db: Session, project: Project, infos: dict | None, criteres: list | None, docs: list, cles: Collection[str]) -> dict[str, dict]:
    """C5 : champs critiques structurés de chaque lot. Deux lots qui ont les mêmes faits partagent la recherche des pages."""
    from services.critical_fields import build_critical_fields
    rendus, vus = {}, []
    for cle in cles:
        fields = build_critical_fields(infos, criteres, _pieces_du_perimetre(project, docs, cle), None if cle == CLE_DOSSIER else cle)
        avec_pages = next((pages for sans, pages in vus if sans == fields), None)
        if avec_pages is None:
            avec_pages = _avec_leurs_pages(db, project.id, fields)
            vus.append((fields, avec_pages))
        rendus[cle] = avec_pages
    return rendus


def _avec_leurs_pages(db: Session, project_id: str, fields: dict) -> dict:
    """D-05 : la page de chaque source est cherchée ICI (travail détaché), plus par le GET (qui ne range plus rien)."""
    try:
        from services.critical_fields_pages import resoudre_pages
        return resoudre_pages(db, project_id, fields) or fields
    except Exception as exc:                      # jamais bloquant : la lecture cherchera la page
        logger.warning("Pages des champs critiques non rangées (%s)", type(exc).__name__)
        return fields


def _ranger_commun(db: Session, project_id: str, org_id: str, exigences: list, criteres: list, infos: dict,
                   lecture: Lecture | None, completer: bool = False) -> list:
    """Ce que la passe 1 a lu s'enregistre d'un seul tenant, avant les lots : si aucun n'aboutit, la relance retrouve les
    exigences ET les faits du marché. Les lots déjà analysés les partagent : leurs champs critiques et la liste des pièces suivent,
    et la date de remise suit le dossier. Rend les exigences écrites."""
    # Lieu d'exécution : gardé seulement s'il est sourcé dans le RC ou le CCAP
    # (contrôle sans IA) ; sinon écarté, la carte ne montre que le siège.
    from services.critical_fields import accorder_visite
    from services.lieu_chantier import controler_infos_marche
    project = db.query(Project).filter(Project.id == project_id).one()
    docs = pieces_recues(db, project_id).order_by(ProjectDocument.uploaded_at, ProjectDocument.id).all()
    infos = accorder_visite(controler_infos_marche(infos, docs, project.maitre_ouvrage) or {}, [d for d in docs if est_commune(d.related_lots)])
    criteres = detailler(criteres, [d.extracted_text for d in recentes_d_abord(docs) if d.type in types_portant("rc") and d.extracted_text])
    jusque_la, remise = du_dossier(project), echeance_de(project)
    analyses = list(project.critical_fields or {})
    if analyses:
        project.critical_fields = _champs_par_lot(db, project, infos, criteres, docs, analyses)
    project.criteres_jugement = criteres or None
    nom = nom_apres_lecture(project.name, project.infos_marche, infos)
    if nom:
        project.name = nom
    project.infos_marche = conserver_source_avis(project.infos_marche, infos) or None
    date_effacee = suivre_la_remise(project, jusque_la)
    # Auto-fill maitre_ouvrage from infos_marche if not already set
    if infos and infos.get("maitre_ouvrage") and not project.maitre_ouvrage:
        project.maitre_ouvrage = abreger(infos["maitre_ouvrage"], 255)     # sa colonne ; entier dans `infos_marche`
    if lecture:
        project.lectures = {**(project.lectures or {}), COMMUN: lecture.pieces[COMMUN]}
    # Les lignes legacy lot IS NULL sont remplacées ici ; valide le tout.
    exigences = _bien_datees(exigences, {d.file_name for d in docs if d.type == TYPE_ADDITIF}, echeance_de(project))
    ecrites = _persist_scope(db, project_id, exigences, COMMUN, also_null=True, completer=completer)
    if nom:
        log_action(db, None, "project.name", organization_id=org_id, target_type="project", target_id=project_id)
    if date_effacee:                   # une date saisie ne s'efface jamais sans trace
        log_action(db, None, "project.deadline", organization_id=org_id, target_type="project", target_id=project_id,
                   extra={"de": remise, "vers": echeance_de(project)})
    if analyses:
        suivre_le_dossier(db, project_id, org_id)
    return ecrites


def _finalize_analysis(
    db: Session, project_id: str, org_id: str, requirements: list,
    docs_sent: int, docs_total: int,
    lot_specs: list | None = None, truncated_files: list | None = None, a_verifier: Collection[str] = (),
    failed_lots: list | None = None, lots_livres: set | None = None, lecture: Lecture | None = None, remise: dict | None = None,
) -> bool:
    """Range les lots analysés ; rend False si rien n'est livré (projet disparu, aucune exigence), True sinon. Les critères et les
    faits du marché sont déjà dans le projet (`_ranger_commun`). `remise` : l'échéance de l'AO avant l'analyse."""
    project = db.query(Project).filter(Project.id == project_id).first()
    if project is None:
        return False

    if not requirements:
        _fail_analysis(project_id,
                       "L'IA n'a pas pu extraire d'exigences. Vérifiez que les documents "
                       "contiennent du texte lisible, puis relancez.", "no_requirements")
        return False

    # ── C5 : champs critiques structurés, persistés PAR LOT ──────────────────
    # (une relance d'analyse sur un autre lot n'écrase pas ceux-ci)
    all_docs = pieces_recues(db, project_id).order_by(ProjectDocument.uploaded_at, ProjectDocument.id).all()
    # Seuls les lots livrés sont rangés : un lot en échec (unité rendue) n'est pas « Analysé » (`lots_analyses`).
    lances = [s_["lot_id"] for s_ in (lot_specs or [])]
    lots_ranges = [lot for lot in lances if lots_livres is None or lot in lots_livres]
    # Une seule clé pour le dossier entier (« _all ») : la spec d'un dossier sans lot s'appelle « all » (REVUE-2 P2-3).
    cles = [cle_lot(lot) for lot in (lots_ranges if lot_specs else [project.selected_lot])]
    project.critical_fields = {**(project.critical_fields or {}),
                               **_champs_par_lot(db, project, project.infos_marche, project.criteres_jugement, all_docs, cles)}
    if lecture:
        project.lectures = {**(project.lectures or {}), **{cle: lecture.pieces[cle] for cle in cles}}

    # (ancrage + persistance déjà faits PAR SCOPE — commun et chaque lot)
    pipeline_tracker.update_step_progress(project_id, 0.6, detail="Enregistrement des résultats…")

    # Checklist de Vérification — générée depuis la BASE (scopes multi-lots
    # agrégés, dédupliqués) ; échec loggé ET visible, plus jamais silencieux.
    # AVANT d'annoncer la fin (`ready`) : l'écran qui s'ouvre alors demande la liste aussitôt, et la trouvait vide.
    db.commit()
    # Le lot qui s'est ouvert au lancement a échoué, et n'avait jamais été analysé : un lot analysé s'ouvre à sa place.
    db.refresh(project, with_for_update=True)
    du_lancement = {cle_du_lot(lot) for lot in lances}
    if lots_ranges and cle_du_lot(project.selected_lot) in du_lancement and not analyse(project, project.selected_lot):
        ouvrir(project, lots_ranges[0])
    db.commit()
    pipeline_tracker.update_step_progress(
        project_id, 0.8, detail="Génération de la checklist de candidature…")
    try:
        from services.checklist_builder import generate_checklist_from_db
        n_checklist = generate_checklist_from_db(db, project_id, org_id)
        if n_checklist == 0:
            logger.warning("Checklist vide après analyse %s", project_id)
    except Exception:
        logger.error("Génération checklist échouée (réparable via /checklist/regenerate), projet %s", project_id,
                     exc_info=True)
        db.rollback()

    # Analyse finie : l'AO attend la décision (étape 3, « Décider »). L'étape 3 n'est cochée que par « On y va »
    # (POST complete-step/3) ; un AO déjà décidé (relance d'un lot) repart des pièces, comme avant.
    # status 'analyzed' : le front sait que l'analyse est faite au prochain rafraîchissement du projet.
    # Un autre lot a pu s'ouvrir pendant l'analyse : le sien, analysé, attend sa décision ; celui-là ne bouge pas.
    db.refresh(project, with_for_update=True)
    if not lances or cle_du_lot(project.selected_lot) in du_lancement:
        avancer(project, project.selected_lot, (2,), DECIDER)
        if project.completed_steps.get("3") and project.current_step <= 3:
            project.current_step = 4
        if project.status in ("brouillon", "en_cours"):
            project.status = "analyzed"
    # Les lots en échec, et eux seuls, restent à relancer.
    project.activite_lots = [lot for lot in lances if lot not in lots_ranges] or None
    project.processing_status = "error" if project.activite_lots else "ready"
    project.processing_detail = _message_echec(failed_lots or []) if project.activite_lots else ""
    project.active_run_consumptions = None  # R5 — run livré : plus rien à recréditer
    db.commit()

    # Audit #12 — notification sobre « analyse terminée » (in-app + email),
    # même canal que memoire_ready. Best-effort : n'échoue jamais le run.
    try:
        seul_lot = nom_du_lot(project, lots_ranges[0]) if len(lots_ranges) == 1 else None
        juges = [du_lot(lot, project.lots_detectes) for lot in lots_ranges] or [du_lot(None, None)]
        relevees = sum(any(vaut(e.get("exigence"), e.get("source_excerpt")) for vaut in juges) for e in requirements)
        corps = (
            f"L'analyse du DCE « {project.name} »" + (f" ({seul_lot})" if seul_lot else "") + " est terminée : "
            f"{_accord(relevees, 'exigence relevée', 'exigences relevées')}"
            + (f" sur {len(lots_ranges)} lots" if len(lots_ranges) > 1 else "")
            + ". La checklist de candidature est prête."
        ) + _remise_changee(remise, echeance_de(project))
        if failed_lots:
            corps += f" {_accord(len(failed_lots), 'lot', 'lots')} à relancer depuis l'écran des lots."
        if truncated_files:
            corps += (" Au-delà de 500 000 caractères, la fin d'une pièce n'est pas lue : "
                      + ", ".join(sorted(set(truncated_files))[:3]) + ".")
        if a_verifier:
            corps += " À relire vous-même, une partie n'a pas pu être analysée : " + ", ".join(sorted(a_verifier)[:3]) + "."
        emettre(
            db, org_id, "analysis_ready", project_id=project_id,
            titre=f"Analyse terminée — {nom_court(project.name)}",
            corps=corps,
        )
        db.commit()
    except Exception:
        logger.exception("Notification analysis_ready échouée (non bloquant)")
        db.rollback()

    # Sujet A (« Voir dans le DCE ») — position de chaque source dans son PDF, calculée une
    # fois ici (un aller-retour par pièce, dans le processus PDFium). Best-effort : un échec
    # laisse l'exigence sans ancre (repli sur la page citée, calcul au premier clic), jamais
    # l'analyse en erreur.
    try:
        pipeline_tracker.update_step_progress(
            project_id, 0.95, detail="Positionnement des sources dans le DCE…")
        ancres_projet.calculer_et_stocker(db, project_id)
    except Exception:
        logger.warning("Ancres des sources non calculées (non bloquant)", exc_info=True)
        db.rollback()

    pipeline_tracker.complete_pipeline(project_id)
    logger.info(
        "Analyse %s terminée : %d exigences, %d critères (docs %d/%d)",
        project_id, len(requirements), len(project.criteres_jugement or []), docs_sent, docs_total)
    return True


def _remise_changee(avant: dict | None, apres: dict | None) -> str:
    """Ce que la notification de fin dit d'une date de remise que l'analyse a changée ; "" sinon."""
    if not avant or meme_remise(avant, apres):
        return ""
    if not apres:
        return " Le dossier ne donne plus de date de remise des offres : indiquez-la sur l'appel d'offres."
    return f" La remise des offres passe au {en_clair(apres)}, au lieu du {en_clair(avant)}."


def _page_source(valeur) -> int | None:
    """Numéro de page source (à partir de 1) ; NULL si l'analyse n'en a pas donné de valable.
    Jamais 1 « par défaut » : l'écran dirait « Page citée par l'analyse » pour une page que
    l'analyse n'a pas citée."""
    if isinstance(valeur, bool):
        return None
    try:
        page = int(valeur)
    except (TypeError, ValueError):
        return None
    return page if page >= 1 else None


def _safe_category(value: str | None) -> str:
    valid = {"candidature", "offre", "technique", "planning", "criteres_notation"}
    return value if value in valid else "offre"


def _safe_priority(value: str | None) -> str:
    return value if value in ("obligatoire", "souhaitée") else "obligatoire"


# D-05 — un GET n'écrit plus. Les champs critiques d'un lot jamais analysé, ou dont la recherche des pages date d'une
# version antérieure, sont calculés à la lecture et gardés dans un petit cache du processus (clé : projet, lot,
# empreinte des données lues, pièces du dossier comprises), pour ne pas relire les PDF à chaque appel.
_LECTURES_CF: "OrderedDict[tuple, dict]" = OrderedDict()
_LECTURES_CF_MAX = 256
_LECTURES_CF_GARDE = threading.Lock()


def _empreinte_des_pieces(db: Session, project_id: str) -> list:
    """Empreinte légère des pièces lues par le calcul (identifiant, type, nom, date de dépôt, longueur du texte
    extrait), sans charger les textes : une pièce ajoutée, retypée ou dont l'extraction différée vient de finir change
    la clé du cache (sinon des champs périmés jusqu'au redémarrage)."""
    from sqlalchemy import func
    lignes = (pieces_recues(db, project_id, ProjectDocument.id, ProjectDocument.type, ProjectDocument.file_name,
                            ProjectDocument.uploaded_at, func.length(ProjectDocument.extracted_text))
              .order_by(ProjectDocument.id).all())
    return [list(ligne) for ligne in lignes]


def _champs_critiques_lus(db: Session, project: Project, avec_pages: bool = False) -> dict:
    """Les champs critiques du dossier, réduits à ce qui vaut pour le lot ouvert : son délai (« lot 1 : 8 à 12 semaines ; lot 2 : 3 à 5 semaines »),
    les critères qui le notent, son maximum, ses prestations supplémentaires, ses variantes permises ou exigées, ses heures d'insertion."""
    from services import forme_marche, insertion_sociale, prestations_supplementaires, variantes_permises
    champs = _champs_du_dossier(db, project, avec_pages)
    for cle, reduire in (("forme_marche", forme_marche.du_lot), ("prestations_supplementaires", prestations_supplementaires.du_lot), ("options", prestations_supplementaires.du_lot),
                         ("variantes_exigees", prestations_supplementaires.du_lot), ("variantes", variantes_permises.du_lot), ("insertion", insertion_sociale.du_lot)):
        if champ := champs.get(cle):
            champs = {**champs, cle: reduire(champ, project.selected_lot)}
    if (criteres := champs.get("criteres") or {}).get("value"):
        champs = {**champs, "criteres": {**criteres, "value": criteres_du_lot(criteres["value"], project.selected_lot, project.lots_detectes)}}
    delai = champs.get("delai_execution") or {}
    if not delai.get("value"):
        return champs
    return {**champs, "delai_execution": {**delai, "value": part_du_lot(delai["value"], project.selected_lot, project.lots_detectes)}}


def _champs_du_dossier(db: Session, project: Project, avec_pages: bool) -> dict:
    """Champs critiques du lot courant, sans écrire : ceux rangés par l'analyse, sinon calculés depuis
    infos_marche/criteres + RC/CCAP ; `avec_pages` : la page des sources pas encore cherchée l'est (PDF)."""
    from services.critical_fields import champs_ranges, cle_lot
    lot_key = cle_lot(project.selected_lot)
    ranges = champs_ranges(project.critical_fields, project.selected_lot)
    if ranges is not None and not avec_pages:
        return ranges
    empreinte = hashlib.sha1(json.dumps([ranges, project.infos_marche, project.criteres_jugement,
                                         _empreinte_des_pieces(db, project.id)],
                                        sort_keys=True, default=str).encode(), usedforsecurity=False).hexdigest()
    cle = (project.id, lot_key, avec_pages, empreinte)
    with _LECTURES_CF_GARDE:
        if cle in _LECTURES_CF:
            _LECTURES_CF.move_to_end(cle)
            return _LECTURES_CF[cle]
    champs = ranges
    if champs is None:
        from services.critical_fields import build_critical_fields
        docs = _pieces_du_perimetre(project, pieces_recues(db, project.id).all(), lot_key)
        champs = build_critical_fields(project.infos_marche, project.criteres_jugement, docs, None if lot_key == CLE_DOSSIER else lot_key)
    if avec_pages:
        from services.critical_fields_pages import resoudre_pages
        champs = resoudre_pages(db, project.id, champs) or champs
    with _LECTURES_CF_GARDE:
        _LECTURES_CF[cle] = champs
        while len(_LECTURES_CF) > _LECTURES_CF_MAX:
            _LECTURES_CF.popitem(last=False)
    return champs


def _champs_a_l_echeance(db: Session, project: Project) -> dict:
    """Les champs critiques, avec la date de remise retenue quand ce n'est pas celle du dossier (remise reportée) : le score et
    le rétro-planning la suivent, le dernier jour des questions aussi s'il se compte depuis la remise."""
    champs = _champs_critiques_lus(db, project)               # D-05 : lecture pure
    lue = (champs.get("date_limite_remise") or {}).get("value") or {}
    if project.deadline is None or (lue.get("date") == project.deadline.isoformat()
                                    and project.deadline_heure in (None, lue.get("heure"))):
        return champs
    from routers.points_eclaircir import lire_date_questions
    champs = {**champs, "date_limite_remise": {"value": echeance_de(project), "source": None}}
    questions = lire_date_questions(db, project)
    if questions["regle"] == "relative" and questions["date"]:
        champs["date_limite_questions"] = {"value": questions["date"], "source": None}
    return champs


@router.get("/{project_id}/critical-fields")
def get_critical_fields(
    project_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """C5 — champs critiques structurés du lot courant (bandeau d'analyse).

    D-05 : lecture pure (aucune écriture). Les champs et la page de chaque source (R14 : « Voir dans le dossier »
    ouvre la bonne page) sont rangés à la fin de l'analyse ; sinon calculés à la lecture (`_champs_critiques_lus`)."""
    project = _get_project_or_404(project_id, user.organization_id, db)
    from services.extrait import extraits_lisibles
    return extraits_lisibles({"lot": project.selected_lot, "fields": _champs_critiques_lus(db, project, avec_pages=True)})


@router.get("/{project_id}/tresorerie")
def get_tresorerie(
    project_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """C19 — trésorerie du marché « en clair » (lecture factuelle du CCAP).

    Déterministe, calculé à la volée depuis les données extraites + regex
    ciblées. Ne commente JAMAIS le prix ni le chiffrage."""
    from services.tresorerie import build_tresorerie
    project = _get_project_or_404(project_id, user.organization_id, db)
    docs = pieces_recues(db, project_id).all()
    lignes = build_tresorerie(project.infos_marche, docs, project.selected_lot)
    from services.extrait import extraits_lisibles
    return extraits_lisibles({"lot": project.selected_lot, "lignes": lignes})


@router.get("/{project_id}/retroplanning")
def get_retroplanning(
    project_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """C20 — rétro-planning du lot courant, dérivé des champs critiques (C5)."""
    from services.retroplanning import build_retroplanning

    project = _get_project_or_404(project_id, user.organization_id, db)
    from services.extrait import extraits_lisibles
    return extraits_lisibles({"lot": project.selected_lot, "steps": build_retroplanning(_champs_a_l_echeance(db, project))})


@router.get("/{project_id}/synorix-score")
def get_synorix_score(
    project_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """C18 — Synorix Score go/no-go : croisement factuel DCE × profil org.

    Déterministe, aucun LLM, aucun commentaire de prix."""
    from models.memoire_config import MemoireConfig
    from models.qualification import Qualification
    from services.synorix_score import build_score

    project = _get_project_or_404(project_id, user.organization_id, db)
    champs_critiques = _champs_a_l_echeance(db, project)

    memoire_config = db.query(MemoireConfig).filter(
        MemoireConfig.organization_id == user.organization_id,
    ).first()
    vault_docs = db.query(Document).filter(
        Document.organization_id == user.organization_id,
        Document.deleted_at.is_(None),
    ).all()
    declares = {q.document_id: f"{q.intitule} {q.organisme or ''} {q.perimetre or ''} {q.numero or ''}" for q in db.query(Qualification).filter(
        Qualification.organization_id == user.organization_id, Qualification.deleted_at.is_(None), Qualification.document_id.isnot(None))}
    compliance_items = requete_exigences_du_dossier(db, project).order_by(ComplianceItem.created_at, ComplianceItem.id).all()

    result = build_score(
        memoire_config=memoire_config,
        vault_docs=vault_docs,
        compliance_items=compliance_items,
        criteres_jugement=criteres_du_projet(project),
        critical_fields=champs_critiques,
        infos_marche=project.infos_marche,
        declares=declares,
    )
    result["lot"] = project.selected_lot
    from services.extrait import extraits_lisibles
    return extraits_lisibles(result)


# R11 — source UNIQUE (filtre org + soft-delete) ; fini les 7 copies.
from services.project_access import get_owned_project as _get_project_or_404
