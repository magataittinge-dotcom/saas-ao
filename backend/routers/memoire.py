import asyncio
import io
import json
import logging
import threading
import zipfile
from collections.abc import Callable, Collection, Sequence
from contextlib import contextmanager
from datetime import datetime
from pathlib import PurePath
from types import SimpleNamespace
from urllib.parse import quote
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import or_
from sqlalchemy.orm import Session, defer

from database import SessionLocal, get_db, rendre_connexion
from models.user import User
from models.project import STATUTS_OUVERTS, Project, ProjectDocument
from models.memoire import MemoireTechnique
from services.accords import accord
from services.ai.api_preflight import exiger_service_ia
from services.ai.dtu_autorises import regle_dtu
from models.organization import Organization
from models.team_member import TeamMember
from models.reference import Reference
from models.memoire_config import MemoireConfig
from models.memoire_template import MemoireTemplate
from models.qualification import Qualification
from schemas.memoire import (
    MemoireGenerateRequest, MemoireUpdateRequest, MemoireResponse,
    PassageRewriteRequest, EtatSectionRequest, InformationsRequest, MiseEnPageRequest, PlanningRequest, MEMOIRE_MAX,
)
from schemas.export import CadreAcheteur
from routers.auth import get_auth_user
from services import budget_ia, cadre_acheteur, corps_metier, notes_remises, planning_acheteur, planning_remis
from services.budget_ia import exiger_budget_ia  # S-01 — filet du budget d'IA par organisation et par jour
from services.ai.memoire_entreprise import effectifs_dits
from services.ai.memoire_generator import MemoireGenerator
from services.caracteres import HABITUELS, Caracteres
from services.chrono import chronometre, lot_du_projet
from services.docx_exporter import CARTE, PARTIE_DE_LA_CARTE, bandeau, build_memoire_docx, dessins_poses, titre_du_marche
from services.exigences import exigences_pour_memoire
from services.exigences_du_lot import criteres_du_projet
from services.export_naming import FICHIER_MAX, nom_de_la_reponse, nom_propre
from services.raison_sociale import nom_entreprise_effectif, raison_sociale_de
from services.informations_memoire import INFORMATIONS, avec_les_reponses, reporter
from services.informations_memoire import cle as cle_information
from services.limite_des_notes import note_trop_longue
from services.limite_pages import PRESENTATION_COURTE, chapitres_limites, depassement, pour_ces_chapitres, presentation, sans_fichiers
from services.libreoffice_isole import PdfConversionError
from services.longueur_redaction import DESSINS, Compter, Longueur, avec_les_notes, dessins_de_trop, esquisse, longueur_a_tenir, pour_refaire
from services.maps_service import generate_location_map, lieu_execution, lieu_source
from services.notifications import emettre, nom_court, prevenir_arret
from services.moyens_declares import MATERIEL, VEHICULES, dits, du_profil, repartir
from services.document_tagger import get_documents_for_lot, ids_des_lots
from services.pages_memoire import Pages, pages_des_chapitres, pages_du_memoire, part_de_page
from services.pieces_recues import pieces_recues
from services.plan_dossier import caracteres_du_memoire, choix_du_plan, limites_des_notes, limites_du_memoire, plan_de_la_redaction
from services.structure_memoire import MODELE, chapitre_de, cle_entiere, parties_suivies, plan_redige, sections_a_rediger, texte_utile
from services.visuels.assemblage import DEJA_DIT, PLANNING_ECRIT


from services import activite_ao, pipeline_tracker, quota
from services.audit_logger import log_action
from services.lots_suivis import (
    LotAffiche, avancer, cle_du_lot, exiger_lot_ouvert, lot_de_la_demande, memoire_du_lot, nom_du_lot,
)
from services.project_status import ensure_relaunchable

logger = logging.getLogger(__name__)

router = APIRouter()
from services.rate_limit import limiter  # S1.2 — limiter partagé (org-keyed)


@router.get("/{project_id}/memoire", response_model=MemoireResponse,
            responses={204: {"description": "Pas encore de mémoire pour ce projet"}})
def get_memoire(
    project_id: str,
    lot: LotAffiche = None,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Le mémoire du lot que montre l'écran, même si un autre s'est ouvert depuis : il sera enregistré dans ce lot."""
    project = _get_project_or_404(project_id, user.organization_id, db)   # 404 : projet inconnu ou d'une autre organisation
    memoire = memoire_du_lot(db, project, lot_de_la_demande(project, lot))
    if not memoire:
        # R31 : « pas encore de mémoire » est un état normal, pas une erreur : 204, la console du navigateur reste muette.
        return Response(status_code=204)
    reponse = MemoireResponse.model_validate(memoire)
    reponse.titre = _titre(project, memoire.lot)
    return reponse


def _titre(project: Project, lot: str | None) -> str:
    """Le titre que l'acheteur reconnaît : le même à l'écran, sur la page de garde du Word et pour la rédaction. « DCE_Neuvic » est le
    nom du ZIP déposé, pas celui du marché."""
    objet = project.infos_marche.get("objet") if isinstance(project.infos_marche, dict) else None
    return titre_du_marche(objet, nom_du_lot(project, lot), project.name)


@router.get("/{project_id}/memoire/criteres")
def get_memoire_criteres(
    project_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """E1 — sous-critères du RC (hors prix) rattachés aux parties du mémoire, et ceux « À couvrir ».
    Calcul déterministe sur le texte enregistré (services/memoire_criteres.py) : aucun appel IA."""
    from services.memoire_criteres import rattacher

    project = _get_project_or_404(project_id, user.organization_id, db)
    memoire = memoire_du_lot(db, project)
    if not memoire:
        # Pas encore de mémoire : un état normal (comme le GET du mémoire, R31), rien à rattacher ni « À couvrir ».
        return {"sous_criteres": [], "a_couvrir": []}
    return rattacher(memoire.content_json, criteres_du_projet(project))


@router.get("/{project_id}/memoire/preflight")
def get_memoire_preflight(
    project_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """C9a — pre-flight avant génération : profil condensé éditable,
    références classées par pertinence pour CE lot, celles du plan cochées (sinon les huit plus proches),
    rappel quota (« consommera 1 mémoire — X/30 ce mois » en Pro)."""
    from services import quota

    project = _get_project_or_404(project_id, user.organization_id, db)
    org = db.query(Organization).filter(Organization.id == user.organization_id).first()
    cfg = db.query(MemoireConfig).filter(
        MemoireConfig.organization_id == user.organization_id,
    ).first()

    choix = choix_du_plan(db, project, cle_du_lot(project.selected_lot))
    profil = {
        "nom": (cfg.nom_entreprise if cfg and cfg.nom_entreprise else raison_sociale_de(org, db)),
        "gerant_nom": cfg.gerant_nom if cfg else None,
        "gerant_titre": cfg.gerant_titre if cfg else None,
        "zone_intervention": cfg.zone_intervention if cfg else None,
        "activites": (cfg.activites if cfg and cfg.activites else org.activites),
        "organigramme_description": (
            cfg.organigramme_description if cfg and cfg.organigramme_description
            else org.organigramme
        ),
        "moyens_informatiques": (
            cfg.moyens_informatiques if cfg and cfg.moyens_informatiques
            else org.moyens_informatiques
        ),
        "vehicules": "\n".join(dits(du_profil(VEHICULES, cfg, org))) or None,
        "materiel": "\n".join(dits(du_profil(MATERIEL, cfg, org, choix.materiel_ecarte))) or None,
        "effectifs": effectifs_dits(cfg),
        "effectif_tranche": org.effectif_tranche,
    }

    refs = db.query(Reference).filter(
        Reference.organization_id == user.organization_id,
        Reference.is_reference == True,
        Reference.deleted_at.is_(None),
    ).all()
    ranked = [r for r, _du_metier in corps_metier.classer(refs, project.selected_lot_name)]
    # Celles que présente le plan suivi. Sans partie pour elles dans ce plan, les huit plus proches du lot en plus.
    cochees = {*(choix.references or ()), *(() if choix.partie_des_references else (r.id for r in ranked[:8]))}
    references = [
        {
            "id": r.id,
            "intitule": r.intitule,
            "lot": r.lot,
            "maitre_ouvrage": r.maitre_ouvrage,
            "annee": r.annee,
            "montant_ht": r.montant_ht,
            "selected": r.id in cochees,
        }
        for r in ranked
    ]

    status = quota.get_quota_status(db, org)
    from services.organigramme import organigramme_available

    # BONUS — pièces du coffre proposées en annexes du ZIP d'export
    from models.document import Document as _VaultDoc
    vault_documents = [
        {"id": d.id, "file_name": d.file_name, "category": d.category}
        for d in db.query(_VaultDoc).filter(
            _VaultDoc.organization_id == user.organization_id,
            _VaultDoc.deleted_at.is_(None),
        ).order_by(_VaultDoc.category, _VaultDoc.file_name).all()
    ]

    lots = {lot["id"]: lot.get("nom") or "" for lot in project.lots_detectes or [] if lot.get("id")}
    plannings = get_documents_for_lot(
        pieces_recues(db, project_id).filter(ProjectDocument.type == "planning")
        .order_by(ProjectDocument.uploaded_at.desc(), ProjectDocument.file_name).all(), project.selected_lot, lots, avec_info=True)

    dit = {
        "lot": project.selected_lot,
        "profil": profil,
        "references": references,
        "references_du_plan": choix.partie_des_references,
        "quota": status["memoires"],
        # C8a — l'option organigramme n'est proposée que si le profil équipe
        # permet un rendu réel (jamais d'organigramme vide).
        "organigramme_available": organigramme_available(cfg, _membres_equipe(db, user.organization_id)),
        "vault_documents": vault_documents,
    }
    rendre_connexion(db)               # la lecture d'un planning dessiné peut attendre son tour
    # Ce que l'acheteur prévoit pour ce lot, à côté du délai que l'entreprise annonce.
    dit["planning_acheteur"] = planning_acheteur.pour_le_lot(plannings, project.selected_lot, lots, project.selected_lot_name,
                                                             planning_acheteur.cases_coloriees,
                                                             sans_lots=project.lots_detectes is not None and len(lots) < 2)
    return dit


def _prendre_le_creneau(db: Session, project: Project, lot: str | None, detail: str = "") -> None:
    """Anti double-run ATOMIQUE (R3), génération ou « Refaire » : le créneau du lot ouvert (`activite_ao.reserver`), 409 si l'écran
    en montrait un autre. L'appelant committe."""
    activite_ao.reserver(db, project, activite_ao.REDACTION, detail=detail)
    try:
        exiger_lot_ouvert(project, lot)
    except HTTPException:
        db.rollback()      # rend le créneau
        raise


# « Générer » et « Refaire » sont des routes SYNCHRONES : FastAPI les joue dans un fil. Elles attendent des verrous de la base
# et le service d'IA ; sur la boucle d'événements, une seule de ces attentes prive tous les clients de réponse, et deux
# lancements simultanés s'y bloquaient pour toujours (tests/test_api_jamais_figee.py).

@router.post("/{project_id}/memoire/generate", dependencies=[Depends(exiger_budget_ia)])
@limiter.limit("3/minute")
def generate_memoire(
    request: Request,
    project_id: str,
    payload: MemoireGenerateRequest,
    lot: LotAffiche = None,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Lance la génération en TÂCHE DE FOND — même architecture que l'analyse
    détachée : POST → {"status": "started"} immédiat, run en thread démon qui
    survit à la navigation, au reload et à la coupure HTTP/proxy. Suivi via
    /processing-status + SSE ; notification memoire_ready à la fin ; échec →
    statut error + relance, jamais de régression d'étape."""
    project = _get_project_or_404(project_id, user.organization_id, db)
    ensure_relaunchable(project)  # le client l'a déclaré clos : lui seul le rouvre
    # S-04 — plafond de lancements par jour (toutes offres) : compté ici, refusés compris.
    from services import plafonds_ia
    plafonds_ia.compter_lancement(db, user, plafonds_ia.ACTION_LANCER_MEMOIRE)
    org = db.query(Organization).filter(Organization.id == user.organization_id).first()
    quota.exiger_siret_pour_essai(org)   # S-05 — ESSAI_EXIGE_SIRET (allumée par défaut, 2a)

    # Les textes du DCE (plusieurs Mo) ne sont pas lus ici : le job les recharge ;
    # seul compte qu'il y ait des pièces pour le lot.
    all_docs = pieces_recues(db, project_id).options(defer(ProjectDocument.extracted_text)).all()
    docs = get_documents_for_lot(all_docs, project.selected_lot, ids_des_lots(project))
    if not docs:
        raise HTTPException(status_code=400, detail="Aucun document du DCE déposé")

    # ── Quota (C1) : blocage doux 402 AVANT lancement ; l'unité n'est
    # décomptée qu'AU SUCCÈS, dans le job — « 1 mémoire PAR LOT généré ».
    thread_name = f"synorix-memoire-{project_id[:12]}"
    quota.check_quota(db, org, "memoire", en_cours=_generations_en_cours(db, org.id, project_id))
    exiger_service_ia(db)      # audit risque #4 : jamais de run condamné d'avance (API down / crédit épuisé)

    # S-04 — l'unité n'est décomptée qu'au succès : les générations EN COURS de l'organisation comptent dans le contrôle du
    # quota. Le contrôle est refait sous le verrou de l'organisation, une fois le créneau pris, et validé avec lui (une seule
    # transaction, plus bas) : sinon des générations lancées en même temps sur plusieurs AO passaient toutes le contrôle.
    # Verrou de l'organisation, puis ligne du projet : le même ordre que le lancement de l'analyse.
    quota.advisory_org_lock(db, org.id)
    _prendre_le_creneau(db, project, lot)
    try:
        quota.check_quota(db, org, "memoire", en_cours=_generations_en_cours(db, org.id, project_id))
    except HTTPException:
        db.rollback()      # rend le créneau
        raise

    variables = payload.model_dump(
        exclude_none=True,
        exclude={"profile_overrides", "reference_ids", "update_profile"},
    )
    profile_overrides = payload.profile_overrides or None

    # C9a — case « mettre à jour mon profil » : propage les overrides dans la
    # couche stable entreprise (MemoireConfig). Sans la case, ils restent
    # LOCAUX à ce mémoire. Écrite avec le créneau, hors run.
    if profile_overrides and payload.update_profile:
        memoire_cfg = db.query(MemoireConfig).filter(
            MemoireConfig.organization_id == user.organization_id).first()
        if not memoire_cfg:
            memoire_cfg = MemoireConfig(organization_id=user.organization_id)
            db.add(memoire_cfg)
        _CFG_FIELD_MAP = {"nom": "nom_entreprise"}
        for key, value in profile_overrides.items():
            if key in (MATERIEL, VEHICULES):        # l'écran y montre la liste du profil et sa description : chacune reprend la sienne
                ecartes = choix_du_plan(db, project, cle_du_lot(project.selected_lot)).materiel_ecarte if key == MATERIEL else ()
                gardees, value = repartir(value or "", getattr(memoire_cfg, f"{key}_liste"), ecartes)
                setattr(memoire_cfg, f"{key}_liste", gardees)
            setattr(memoire_cfg, _CFG_FIELD_MAP.get(key, key), value)

    # État persistant : un reload retrouve « génération en cours ». L'étape
    # ne bouge pas ici — elle n'avance qu'au succès, dans le job.
    project.status = "en_cours"
    lot_redige = cle_du_lot(project.selected_lot)
    db.commit()  # persiste le créneau, relâche les verrous

    pipeline_tracker.start_pipeline(project_id, "memoire")
    pipeline_tracker.start_step(project_id, "preparing")
    pipeline_tracker.complete_step(project_id, "preparing")

    # ── Run DÉTACHÉ (thread démon) avec sa propre session DB ────────────────
    thread = threading.Thread(
        target=_run_memoire_job,
        args=(project_id, user.organization_id, user.id, variables,
              profile_overrides, payload.reference_ids, lot_redige),
        kwargs={"reservation": budget_ia.reservation_de(request)},   # S-01 : sa réservation, exacte
        daemon=True,
        name=thread_name,
    )
    thread.start()

    return {"status": "started", "project_id": project_id, "lot": lot_redige or None}


def _generations_en_cours(db, org_id: str, sauf_projet: str) -> int:
    """Générations de mémoire en cours pour l'organisation (créneau « generating » hors « Refaire », qui ne décompte
    aucune unité), le projet courant exclu."""
    return (db.query(Project)
            .filter(Project.organization_id == org_id, Project.id != sauf_projet,
                    Project.processing_status == "generating",
                    or_(Project.processing_detail.is_(None), ~Project.processing_detail.startswith(REFAIRE_DETAIL)))
            .count())


def _references_a_jour(choisies: list | None, alors: list | None, maintenant: list | None) -> list | None:
    """« Refaire » : les références choisies à l'étape « Rédiger », plus ce qui s'est coché dans le plan depuis, moins ce qui s'y est
    décoché. ``alors`` : celles que le plan présentait quand le mémoire s'est écrit."""
    if choisies is None or alors is None or maintenant is None:
        return choisies
    changees = set(alors) ^ set(maintenant)
    return [*(r for r in choisies if r not in changees), *(r for r in maintenant if r in changees)]


def _lire_contexte_generation(db, project_id: str, org_id: str, reference_ids: list | None, lot: str,
                              references_du_plan_alors: list | None = None) -> dict:
    """Tout ce que le générateur lit en base pour construire le préfixe du mémoire de ce lot.

    Source UNIQUE de la génération complète et de « Refaire cette partie » : même contexte, donc même préfixe
    (et même cache). Les objets rendus sont chargés en entier, utilisables après `db.close()`."""
    project = db.query(Project).filter(Project.id == project_id).first()
    choix = choix_du_plan(db, project, lot)
    reference_ids = _references_a_jour(reference_ids, references_du_plan_alors, choix.references)
    org = db.query(Organization).filter(Organization.id == org_id).first()
    memoire_cfg = db.query(MemoireConfig).filter(
        MemoireConfig.organization_id == org_id).first()
    all_docs = pieces_recues(db, project_id).order_by(ProjectDocument.uploaded_at, ProjectDocument.id).all()    # le même préfixe à chaque appel
    docs = get_documents_for_lot(all_docs, lot, ids_des_lots(project), avec_info=True)
    refs = db.query(Reference).filter(
        Reference.organization_id == org_id,
        Reference.is_reference == True,
        Reference.deleted_at.is_(None),
    ).all()
    # C9a — sélection du pre-flight : si fournie, seules ces références
    # partent au générateur (ids étrangers ignorés par le scope org).
    if reference_ids is not None:
        wanted = set(reference_ids)
        refs = [r for r in refs if r.id in wanted]
    qualifications = (db.query(Qualification)
                      .filter(Qualification.organization_id == org_id, Qualification.deleted_at.is_(None))
                      .order_by(Qualification.famille, Qualification.intitule, Qualification.id).all())
    # Tranche A (bloc 3) : toutes les exigences du lot (communes +
    # propres au lot), pas celles des autres lots ; le générateur les range.
    compliance_items = exigences_pour_memoire(db, project, lot)

    # Check for reference template (imported mémoire)
    ref_template = db.query(MemoireTemplate).filter(
        MemoireTemplate.organization_id == org_id,
    ).first()
    ref_template_text = None
    if ref_template and ref_template.content_json:
        cj = ref_template.content_json
        parts = [cj.get("preambule", "")]
        for section in ("partie_a", "partie_b", "partie_c"):
            sec = cj.get(section, {})
            if isinstance(sec, dict):
                parts.extend(sec.values())
        ref_template_text = "\n\n".join(str(p) for p in parts if p)

    # Lot 7 T3 — enrichissement réglementaire, UNIQUEMENT si RAG_ENRICHMENT
    # (env, défaut false). Flag off → chemin strictement inchangé (testé).
    reglementaire_block = None
    from config import get_settings as _gs
    if _gs().RAG_ENRICHMENT:
        from services.rag.enrichment import build_reglementaire_block
        reglementaire_block = build_reglementaire_block(db, compliance_items)

    plan, limite = plan_de_la_redaction(db, project, lot, compliance_items, reference_ids)
    return {
        "plan": plan, "limite": limite, "limites_des_notes": limites_des_notes(db, project, lot, compliance_items),
        "reference_ids": reference_ids,
        "references_du_plan": references_du_plan_alors if choix.references is None else choix.references,
        "materiel_ecarte": choix.materiel_ecarte, "personnes_ecartees": choix.personnes_ecartees,
        "organization": org, "memoire_config": memoire_cfg, "tous_les_docs": all_docs, "docs": docs,
        "references": refs, "qualifications": qualifications, "compliance_items": compliance_items,
        "reference_template_text": ref_template_text, "reglementaire_block": reglementaire_block,
        "snap": {
            "titre": _titre(project, lot),
            "maitre_ouvrage": project.maitre_ouvrage or "",
            "selected_lot": lot or None,
            "selected_lot_name": nom_du_lot(project, lot) or "",
            "criteres_jugement": criteres_du_projet(project) or [],
            "lots_detectes": project.lots_detectes or [],
            "ids_des_lots": ids_des_lots(project),
            # lue avant la fermeture de la session : le générateur ne reçoit jamais le nom du compte
            "raison_sociale": raison_sociale_de(org, db),
        },
    }


def _ouvrages_du_contexte(ctx: dict) -> str | None:
    """Les ouvrages du lot, lus sans IA dans la DPGF (à appeler hors session, dans le thread du job)."""
    from services.ouvrages_du_lot import texte_ouvrages_du_lot
    from services.file_storage import UPLOADS_ROOT as _uploads_root
    snap = ctx["snap"]
    return texte_ouvrages_du_lot(
        ctx["tous_les_docs"], snap["selected_lot"], _uploads_root, snap["selected_lot_name"],
        snap["ids_des_lots"])


def _arguments_generateur(ctx: dict, ouvrages_dpgf: str | None) -> dict:
    """Les arguments du préfixe du mémoire, communs à `generate` et `refaire_section` (hors session : un planning dessiné s'y lit)."""
    snap = ctx["snap"]
    return dict(
        organization=ctx["organization"],
        raison_sociale=snap["raison_sociale"],
        memoire_config=ctx["memoire_config"],
        qualifications=ctx["qualifications"],
        materiel_ecarte=ctx["materiel_ecarte"],
        project_name=snap["titre"],
        maitre_ouvrage=snap["maitre_ouvrage"],
        selected_lot_name=snap["selected_lot_name"],
        all_docs=ctx["docs"],
        compliance_items=ctx["compliance_items"],
        references=ctx["references"],
        criteres_jugement=snap["criteres_jugement"],
        reference_template_text=ctx["reference_template_text"],
        reglementaire_block=ctx["reglementaire_block"],
        ouvrages_dpgf=ouvrages_dpgf,
        plannings={piece.id: lu for piece in ctx["docs"] if (lu := planning_acheteur.texte_dessine(piece))},
        selected_lot=snap["selected_lot"],
        lots_detectes=snap["lots_detectes"],
    )


def _run_memoire_job(*args, **kwargs) -> None:
    """S-01 — le travail ci-dessous, et ses jetons facturés (lignes « jetons » du journal) inscrits dans `couts_ia`
    à la fin, réussite ou échec, et la réservation du budget d'IA réglée (services/budget_ia.py)."""
    from services import couts_ia, jetons
    from services.ai import modeles
    reservation = kwargs.pop("reservation", None)      # référence exacte de la réservation du budget d'IA
    org_id = kwargs.get("org_id", args[1] if len(args) > 1 else None)
    project_id = kwargs.get("project_id", args[0] if args else None)
    with modeles.figer(), jetons.collecter() as collecte:
        try:
            return _run_memoire_job_corps(*args, **kwargs)
        finally:
            if org_id:
                couts_ia.enregistrer_collecte(
                    org_id, "memoire", collecte, reference=project_id,
                    reservation=reservation)


# Après un échec de la rédaction : ce qui s'est passé et que rien n'est décompté (l'unité « mémoire » ne l'est qu'au succès,
# `quota.consume` ci-dessous) ; l'écran propose « Relancer la rédaction » (rapport E2E-2).
MSG_ECHEC_REDACTION = "La rédaction du mémoire s’est arrêtée avant la fin. Rien n’a été décompté de votre abonnement."


@chronometre("memoire", lot=lambda demande: demande["lot"])
def _run_memoire_job_corps(
    project_id: str, org_id: str, user_id: str, variables: dict,
    profile_overrides: dict | None, reference_ids: list | None, lot: str,
) -> None:
    """Job de génération détaché — session DB propre, tout le contexte est
    rechargé par id (jamais d'objets ORM partagés entre threads).

    ``lot`` : celui qui était ouvert au lancement. Un autre a pu s'ouvrir depuis : le lot ouvert n'est jamais relu ici."""
    db = SessionLocal()
    try:
        ctx = _lire_contexte_generation(db, project_id, org_id, reference_ids, lot)
        project = db.get(Project, project_id)
        redige = memoire_du_lot(db, project, lot)
        variables = avec_les_reponses(variables, redige)
        a_ecrire = SimpleNamespace(lot=lot, profile_overrides=profile_overrides, content_json=esquisse(ctx["plan"]),
                                   variables=cadre_acheteur.garder_le_choix(_variables_stockees(variables, ctx), redige or SimpleNamespace(variables=None)))
        longueur, plan = _longueur_de_la_redaction(db, project, ctx, a_ecrire)
        # B5 — tout est lu : on RENDS la connexion au pool avant le travail long (lecture du
        # tableur DPGF, puis génération, plusieurs minutes). Les objets chargés restent
        # lisibles (détachés, aucun accès paresseux) ; on rouvre une session courte pour écrire.
        db.close()

        # B2 — la DPGF n'entre au mémoire que par la liste de ses ouvrages (lue sans
        # IA, ici dans le thread du job) : jamais son tableur brut ni ses prix.
        ouvrages_dpgf = _ouvrages_du_contexte(ctx)

        pipeline_tracker.start_step(project_id, "generating")
        generator = MemoireGenerator()
        content = asyncio.run(generator.generate(
            **_arguments_generateur(ctx, ouvrages_dpgf),
            variables=variables,
            project_id=project_id,
            profile_overrides=profile_overrides,
            plan=plan,
            longueur=longueur,
        ))
        # Aucune partie rédigée, le préambule seul compris : panne du service IA en plein run. C'est un échec : ni mémoire
        # enregistré, ni unité décomptée. Quelques-unes seulement : le mémoire est gardé, elles attendent « Refaire cette partie ».
        manquantes, ecrites = sections_a_rediger(content)
        if not ecrites and (manquantes or not texte_utile(content.get("preambule"))):
            raise RuntimeError("Génération vide : aucune partie rédigée (service IA indisponible)")
        if manquantes:
            content[CLE_ETATS] = dict.fromkeys(manquantes, "a_refaire")
        pipeline_tracker.complete_step(project_id, "generating")
        pipeline_tracker.start_step(project_id, "finalizing")

        # B5 — session courte d'écriture : projet et organisation relus (la session de
        # lecture a été fermée avant la génération).
        project = db.query(Project).filter(Project.id == project_id).with_for_update().first()     # son avancée s'écrit plus bas
        org = db.query(Organization).filter(Organization.id == org_id).first()

        # Upsert mémoire
        existing = memoire_du_lot(db, project, lot)
        variables = avec_les_reponses(variables, existing)
        content, _ = reporter(content, variables.get(INFORMATIONS) or {})
        if existing:
            existing.content_json = content
            existing.version += 1
            existing.variables = cadre_acheteur.garder_le_choix(_variables_stockees(variables, ctx), existing)
            existing.profile_overrides = profile_overrides
            existing.generated_at = datetime.utcnow()
            memoire = existing
        else:
            memoire = MemoireTechnique(
                project_id=project_id,
                lot=lot,
                content_json=content,
                variables=_variables_stockees(variables, ctx),
                profile_overrides=profile_overrides,
            )
            db.add(memoire)

        # Génération réussie → décompte de l'unité (1 mémoire = 1 lot). Audit 2c : un mémoire d'essai rédigé sans
        # analyse inscrit lui aussi l'entreprise au registre (sinon : un mémoire offert par compte supprimé puis recréé).
        from services import registre_essais
        registre_essais.inscrire(db, org, strict=False)
        quota.consume(db, org, "memoire", project_id=project_id, lot=lot or None)

        # C23 — notification sobre « mémoire prêt » (in-app + e-mail en file). Même transaction que le mémoire : `emettre`
        # ne lève jamais, un refus de la base y perdait le texte rédigé.
        nom_lot = nom_du_lot(project, lot)
        emettre(
            db, org_id, "memoire_ready", project_id=project_id,
            titre=f"Mémoire technique prêt — {nom_court(project.name)}",
            corps=f"Le mémoire de l’appel d’offres « {project.name} »"
                  + (f" ({nom_lot})" if nom_lot else "")
                  + (f" est rédigé, sauf {accord(len(manquantes), 'partie', 'parties')} à refaire : ouvrez-le à l’étape « Rédiger »." if manquantes
                     else " est rédigé. Relisez-le avant l’export."),
        )

        # Rédiger, c'est avoir décidé d'y aller (3) ; ses pièces vues, son mémoire écrit, il reste à déposer. Déclaré « Déposé » ou « Sans suite » pendant la rédaction, il le reste.
        if avancer(project, lot, (3, 4, 5), 6) and project.status in STATUTS_OUVERTS:
            project.status = "en_cours"
        project.processing_status = "ready"
        project.processing_detail = ""
        db.commit()
        pipeline_tracker.complete_pipeline(project_id)

        job_user = db.query(User).filter(User.id == user_id).first()
        if job_user is not None:
            log_action(
                db, job_user, "memoire.generate",
                target_type="project", target_id=project_id,
                extra={"version": memoire.version, "lot": lot or None},
            )
    except Exception:
        logger.error("Erreur génération mémoire projet %s", project_id, exc_info=True)
        db.rollback()
        # Le flux porte la phrase du produit (l'écran l'affiche) ; l'erreur technique est au journal, ci-dessus.
        echec = MSG_ECHEC_REDACTION
        pipeline_tracker.fail_pipeline(project_id, echec)
        try:
            p = db.query(Project).filter(Project.id == project_id).first()
            if p is not None:
                # Jamais de régression d'étape : l'utilisateur retrouve son
                # écran mémoire avec un statut d'erreur et un bouton relancer.
                p.processing_status = "error"
                p.processing_detail = echec
                prevenir_arret(db, p, redaction=True, pourquoi="Rien n'a été décompté de votre abonnement. Relancez-la depuis l'étape « Rédiger ».")
                db.commit()
        except Exception:
            logger.exception("Impossible d'enregistrer l'échec mémoire %s", project_id)
    finally:
        db.close()


def _section_connue(part: str, cle: str, contenu: dict | None = None) -> None:
    """404 si ``part.cle`` n'est pas une section de ce mémoire (jamais le préambule) : celles du plan qu'il a suivi, à défaut
    les 25 du modèle."""
    suivies = parties_suivies(contenu)
    if not (any(p["partie"] == part and p["sous_cle"] == cle for p in suivies) if suivies else cle in dict(MODELE.get(part, ()))):
        raise HTTPException(status_code=404, detail="Partie du mémoire inconnue")


def _memoire_de_la_partie(db, project, lot: str | None, part: str, cle: str, *, verrouille: bool = False):
    """Le mémoire du lot, ou None ; 404 si la partie n'en est pas une."""
    memoire = memoire_du_lot(db, project, lot, verrouille=verrouille)
    _section_connue(part, cle, memoire.content_json if memoire else None)
    return memoire


CLE_ETATS = "_etat_sections"   # {"partie_b.dechets": "a_refaire"} : seules les parties « À refaire » y figurent


@router.post("/{project_id}/memoire/informations")
def donner_des_informations(
    project_id: str,
    payload: InformationsRequest,
    lot: LotAffiche = None,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Ce que le mémoire attendait de l'entreprise, donné une fois : chaque réponse prend la place de tous les passages
    « [À COMPLÉTER : …] » qui la demandaient, sans IA. Gardée avec le mémoire : une partie refaite la reprend."""
    project = _get_project_or_404(project_id, user.organization_id, db)
    memoire = memoire_du_lot(db, project, lot, verrouille=True)
    if not memoire or not isinstance(memoire.content_json, dict):
        raise HTTPException(status_code=404, detail="Mémoire introuvable")
    reponses = {r.information: r.texte for r in payload.reponses}
    contenu, passages = reporter(memoire.content_json, reponses)
    attendues = {information: texte for information, texte in reponses.items() if cle_information(information) in passages}
    if len(json.dumps(contenu, ensure_ascii=False)) > MEMOIRE_MAX:
        raise HTTPException(status_code=422, detail="Avec ces réponses, le mémoire dépasse un million de caractères.")
    memoire.content_json = contenu
    memoire.variables = {**(memoire.variables or {}),
                         INFORMATIONS: {**((memoire.variables or {}).get(INFORMATIONS) or {}), **attendues}}
    db.commit()
    return {"informations": len(passages), "passages": passages.total()}


@router.put("/{project_id}/memoire/planning")
def definir_planning(
    project_id: str,
    payload: PlanningRequest,
    lot: LotAffiche = None,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Le planning des travaux d'un mémoire rédigé, posé, changé ou retiré sans IA : le Word et le PDF le dessinent."""
    project = _get_project_or_404(project_id, user.organization_id, db)
    memoire = memoire_du_lot(db, project, lot, verrouille=True)
    if not memoire:
        raise HTTPException(status_code=404, detail="Mémoire introuvable")
    memoire.variables = avec_le_planning(memoire.variables or {}, [p.model_dump(exclude_none=True) for p in payload.phases])
    db.commit()
    return {"phases": len(payload.phases)}


@router.get("/{project_id}/memoire/cadre", response_model=CadreAcheteur | None)
def lire_le_cadre(
    project_id: str,
    lot: LotAffiche = None,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Le cadre de mémoire de l'acheteur, et si le mémoire remis y est écrit ; `null` : ni cadre, ou pas encore de mémoire. À part du
    détail de l'export : la première lecture d'un ancien Word passe par LibreOffice."""
    project = _get_project_or_404(project_id, user.organization_id, db)
    memoire = memoire_du_lot(db, project, lot)
    cadre = cadre_acheteur.du_memoire(db, project, memoire) if memoire else None
    if cadre is None:
        return None
    ecrits = {"candidat": cadre_acheteur.candidat(db.get(Organization, user.organization_id), db), "lot": nom_du_lot(project, memoire.lot)}
    rendre_connexion(db)
    with _cadre_a_reessayer():
        return cadre.etat(memoire.content_json or {}, **ecrits)


@router.put("/{project_id}/memoire/mise-en-page", status_code=204)
def choisir_la_mise_en_page(
    project_id: str,
    payload: MiseEnPageRequest,
    lot: LotAffiche = None,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Le Word, le PDF et le dossier : dans le cadre que l'acheteur donne à remplir (le réglage de départ), ou dans la mise en page
    habituelle. Le choix suit le mémoire, une nouvelle rédaction le garde."""
    project = _get_project_or_404(project_id, user.organization_id, db)
    memoire = memoire_du_lot(db, project, lot, verrouille=True)
    if not memoire:
        raise HTTPException(status_code=404, detail="Mémoire introuvable")
    memoire.variables = cadre_acheteur.avec_le_choix(memoire.variables, payload.cadre)
    db.commit()


@router.put("/{project_id}/memoire/sections/{part}/{cle}/etat")
def definir_etat_section(
    project_id: str,
    part: str,
    cle: str,
    payload: EtatSectionRequest,
    lot: LotAffiche = None,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """E3 — « Rédigée » (par défaut) ou « À refaire » pour une partie du mémoire. Un seul état, aucun autre champ.

    Rangé dans le JSON du mémoire, sous une clé à part que l'export ignore : pas de migration."""
    import copy
    project = _get_project_or_404(project_id, user.organization_id, db)    # l'AO d'abord : rien ne se lit d'un AO d'autrui
    memoire = _memoire_de_la_partie(db, project, lot, part, cle, verrouille=True)
    if not memoire:
        raise HTTPException(status_code=409, detail="Aucun mémoire : générez d'abord le mémoire.")
    contenu = copy.deepcopy(memoire.content_json)
    etats = dict(contenu.get(CLE_ETATS) or {})
    if payload.etat == "a_refaire":
        etats[f"{part}.{cle}"] = "a_refaire"
    else:
        etats.pop(f"{part}.{cle}", None)
    if etats:
        contenu[CLE_ETATS] = etats
    else:
        contenu.pop(CLE_ETATS, None)
    memoire.content_json = contenu
    db.commit()
    return {"etats": etats}


REFAIRE_DETAIL = "refaire:"   # processing_detail pendant un « Refaire » : l'écran sait de quoi parle l'attente
# Plafond de dépense : « Refaire » est un appel payant (~0,30 €) qui ne décompte pas d'unité. Compté par
# organisation sur 24 heures glissantes, au DÉPART de chaque demande (ligne d'audit « memoire.refaire_section »).
REFAIRE_MAX_PAR_JOUR = 10
ACTION_REFAIRE = "memoire.refaire_section"
MSG_REFAIRE_PLAFOND = (f"Vous avez refait {REFAIRE_MAX_PAR_JOUR} parties dans les dernières 24 heures : "
                       "c'est le plafond du jour. Vous pourrez en refaire d'autres demain.")


def _refaire_des_dernieres_24h(db: Session, org_id: str) -> int:
    from datetime import timedelta
    from models.audit_log import AuditLog
    depuis = datetime.utcnow() - timedelta(hours=24)
    return (db.query(AuditLog)
            .filter(AuditLog.organization_id == org_id, AuditLog.action == ACTION_REFAIRE,
                    AuditLog.created_at >= depuis)
            .count())


@router.get("/{project_id}/memoire/sections/{part}/{cle}/refaire/estimation")
def estimation_refaire_section(
    project_id: str,
    part: str,
    cle: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """E2 — coût estimé de « Refaire cette partie », affiché avant de cliquer (déterministe, aucun appel IA)."""
    from services.ai.memoire_generator import modele_du_segment
    from services.memoire_refaire import estimer

    project = _get_project_or_404(project_id, user.organization_id, db)    # l'AO d'abord : rien ne se lit d'un AO d'autrui
    memoire = _memoire_de_la_partie(db, project, None, part, cle)
    if not memoire:
        raise HTTPException(status_code=404, detail="Mémoire non généré")
    return estimer(memoire.content_json, part, cle, modele_du_segment(part))


@router.post("/{project_id}/memoire/sections/{part}/{cle}/refaire", dependencies=[Depends(exiger_budget_ia)])
@limiter.limit("3/minute")
def refaire_section_memoire(
    request: Request,
    project_id: str,
    part: str,
    cle: str,
    lot: LotAffiche = None,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """E2 — « Refaire cette partie » : régénère UNE sous-section en TÂCHE DE FOND, le reste du mémoire intact.

    Même mécanisme détaché que la génération (POST -> « started », suivi par /processing-status et le flux SSE).
    Ne décompte AUCUNE unité de quota : le mémoire de ce lot est déjà décompté. Un seul « Refaire » (ou une seule
    génération) à la fois par projet."""
    project = _get_project_or_404(project_id, user.organization_id, db)    # l'AO d'abord (cloisonnement)
    exiger_lot_ouvert(project, lot)
    memoire = _memoire_de_la_partie(db, project, None, part, cle)
    ensure_relaunchable(project)
    if not memoire:
        raise HTTPException(status_code=409, detail="Aucun mémoire à retoucher : générez d'abord le mémoire.")
    if _refaire_des_dernieres_24h(db, user.organization_id) >= REFAIRE_MAX_PAR_JOUR:
        raise HTTPException(status_code=429, detail=MSG_REFAIRE_PLAFOND)

    exiger_service_ia(db)
    # Même réservation atomique que la génération : deux Refaire (ou un Refaire pendant une génération) ne
    # peuvent pas courir ensemble sur le même mémoire.
    _prendre_le_creneau(db, project, memoire.lot, f"{REFAIRE_DETAIL}{part}.{cle}")
    lot_refait = memoire.lot
    db.commit()
    # Comptée dès le départ (plafond ci-dessus), même si l'appel échoue ensuite.
    log_action(db, user, ACTION_REFAIRE, target_type="project", target_id=project_id,
               extra={"part": part, "cle": cle})

    pipeline_tracker.start_pipeline(project_id, "memoire")
    pipeline_tracker.start_step(project_id, "preparing")
    pipeline_tracker.complete_step(project_id, "preparing")

    threading.Thread(
        target=_run_refaire_job,
        args=(project_id, user.organization_id, user.id, part, cle, lot_refait),
        kwargs={"reservation": budget_ia.reservation_de(request)},   # S-01 : sa réservation, exacte
        daemon=True,
        name=f"synorix-refaire-{project_id[:12]}",
    ).start()
    return {"status": "started", "project_id": project_id, "part": part, "cle": cle}


MSG_REFAIRE_ECHEC = "Cette partie n'a pas pu être refaite. Le mémoire est resté tel quel : réessayez dans un instant."

def _run_refaire_job(*args, **kwargs) -> None:
    """S-01 — le travail ci-dessous, et ses jetons facturés (lignes « jetons » du journal) inscrits dans `couts_ia`
    à la fin, réussite ou échec, et la réservation du budget d'IA réglée (services/budget_ia.py)."""
    from services import couts_ia, jetons
    from services.ai import modeles
    reservation = kwargs.pop("reservation", None)      # référence exacte de la réservation du budget d'IA
    org_id = kwargs.get("org_id", args[1] if len(args) > 1 else None)
    project_id = kwargs.get("project_id", args[0] if args else None)
    with modeles.figer(), jetons.collecter() as collecte:
        try:
            return _run_refaire_job_corps(*args, **kwargs)
        finally:
            if org_id:
                couts_ia.enregistrer_collecte(
                    org_id, "memoire_refaire", collecte, reference=project_id,
                    reservation=reservation)


def _run_refaire_job_corps(project_id: str, org_id: str, user_id: str, part: str, cle: str, lot: str) -> None:
    """Job « Refaire cette partie » — session propre, contexte rechargé par id comme la génération.

    Seule la sous-section visée est réécrite, à partir du contenu LU AU MOMENT D'ÉCRIRE (une retouche faite dans
    l'éditeur pendant l'attente sur une autre partie n'est pas écrasée). Échec : le mémoire n'est pas touché."""
    import copy
    db = SessionLocal()
    try:
        memoire = memoire_du_lot(db, db.get(Project, project_id), lot)
        stockees = dict(memoire.variables or {})
        choisies, du_plan, *_ecartes = (stockees.pop(cle_stockee, None) for cle_stockee in _STOCKEES)
        profile_overrides = memoire.profile_overrides or None
        ctx = _lire_contexte_generation(db, project_id, org_id, choisies, lot, du_plan)
        plan = plan_redige(memoire.content_json, ctx["plan"])        # celui qu'il a suivi, même si le dossier en a un autre depuis
        longueur, plan = _longueur_pour_refaire(db, project_id, ctx, memoire, plan, part, cle)
        db.close()

        ouvrages_dpgf = _ouvrages_du_contexte(ctx)
        pipeline_tracker.start_step(project_id, "generating")
        texte, _meta = asyncio.run(MemoireGenerator().refaire_section(
            memoire.content_json, part, cle,
            plan=plan,
            longueur=longueur,
            **_arguments_generateur(ctx, ouvrages_dpgf),
            variables=stockees,
            project_id=project_id,
            profile_overrides=profile_overrides,
        ))
        pipeline_tracker.complete_step(project_id, "generating")
        pipeline_tracker.start_step(project_id, "finalizing")

        project = db.query(Project).filter(Project.id == project_id).first()
        memoire = memoire_du_lot(db, project, lot, verrouille=True)
        contenu = copy.deepcopy(memoire.content_json)
        contenu.setdefault(part, {})[cle] = texte
        # E3 — une partie refaite redevient « Rédigée » ; les autres gardent l'état choisi par le patron.
        etats = dict(contenu.get(CLE_ETATS) or {})
        etats.pop(f"{part}.{cle}", None)
        if etats:
            contenu[CLE_ETATS] = etats
        else:
            contenu.pop(CLE_ETATS, None)
        stockees = avec_le_planning(avec_les_reponses(stockees, memoire), (memoire.variables or {}).get("gantt_phases"))    # changé entre-temps
        memoire.content_json, _ = reporter(contenu, stockees.get(INFORMATIONS) or {})
        memoire.variables = cadre_acheteur.garder_le_choix(_variables_stockees(stockees, ctx), memoire)      # le tableau des références du Word suit ce qui vient d'être écrit
        project.processing_status = "ready"
        project.processing_detail = ""
        db.commit()
        pipeline_tracker.complete_pipeline(project_id)
    except Exception:
        logger.error("Erreur « Refaire cette partie » projet %s (%s.%s)", project_id, part, cle, exc_info=True)
        db.rollback()
        pipeline_tracker.fail_pipeline(project_id, MSG_REFAIRE_ECHEC)
        try:
            p = db.query(Project).filter(Project.id == project_id).first()
            if p is not None:
                # Le mémoire n'a pas bougé : le projet reste utilisable, aucun statut d'erreur à relancer.
                p.processing_status = "ready"
                p.processing_detail = ""
                db.commit()
        except Exception:
            logger.exception("Impossible de rendre le projet %s après l'échec d'un « Refaire »", project_id)
    finally:
        db.close()


# Plafond de dépense de la réécriture de passage (éditeur) : un appel au modèle de la rédaction sur un passage (≤ 6 000 caractères),
# ~0,01 à 0,02 €, sans unité décomptée. Compté par organisation sur 24 heures glissantes, au DÉPART de chaque demande
# (ligne d'audit « memoire.rewrite_passage »), comme « Refaire » (10 par jour) mais plus haut : la reformulation est
# bien plus légère (60 appels ≈ 1 € au plus). Le front annonce la même valeur (RewritePassageBar.tsx : un test les compare).
REECRIRE_MAX_PAR_JOUR = 60
ACTION_REECRIRE = "memoire.rewrite_passage"
# Le plafond est partagé avec C1 (« Proposer un paragraphe ») et C2 (trois propositions), éteintes par défaut
# (services/fonctions_ia.py) : éteintes, elles n'écrivent aucune ligne et le compte d'aujourd'hui est inchangé.
ACTIONS_PLAFOND_REECRIRE = (ACTION_REECRIRE, "memoire.proposer_paragraphe", "memoire.reecrire_trois")
MSG_REECRIRE_PLAFOND = (f"Vous avez réécrit {REECRIRE_MAX_PAR_JOUR} passages dans les dernières 24 heures : "
                        "c'est le plafond du jour. Vous pourrez en réécrire d'autres demain.")


@router.post("/{project_id}/memoire/rewrite-passage", dependencies=[Depends(exiger_budget_ia)])
@limiter.limit("10/minute")
async def rewrite_passage_endpoint(
    request: Request,
    project_id: str,
    payload: PassageRewriteRequest,
    lot: LotAffiche = None,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """C9b — réécrit le passage sélectionné SEUL (le modèle de la génération du mémoire).

    Ne modifie JAMAIS le mémoire en base : le front affiche le diff
    avant/après et applique (ou non) via le PATCH mémoire existant.
    Ne décompte aucune unité ; plafonné par jour et par organisation (REECRIRE_MAX_PAR_JOUR, 429)."""
    from services.ai.passage_rewriter import rewrite_passage

    from services import fonctions_ia as F

    project = _get_project_or_404(project_id, user.organization_id, db)
    lot = lot_de_la_demande(project, lot)
    # Place réservée sous verrou AVANT l'attente ci-dessous (contrôle du plafond puis ligne d'audit, sans attente entre
    # les deux, comme C1, C2 et C4 : services/fonctions_ia.reserver) ; sinon des demandes simultanées passaient toutes
    # le contrôle. Comptée dès le départ, même si l'appel au modèle échoue ensuite — comme « Refaire ».
    ligne = F.reserver(db, user, ACTION_REECRIRE, ACTIONS_PLAFOND_REECRIRE, REECRIRE_MAX_PAR_JOUR,
                       MSG_REECRIRE_PLAFOND, target_type="project", target_id=project_id,
                       extra={"action": payload.action, "chars": len(payload.passage)})
    try:
        # Même règle DTU que la génération (décision du 27/10) : liste fermée du lot dans
        # la consigne, garde-fou déterministe sur la sortie. Lue ici, hors du thread SDK.
        docs = pieces_recues(db, project_id).all()
        regle = await asyncio.to_thread(
            regle_dtu, docs, lot, nom_du_lot(project, lot), project.lots_detectes or [], ids_des_lots(project))
    except BaseException:
        F.rendre(db, ligne)                    # échec avant l'appel au modèle : la place est rendue
        raise
    from services import couts_ia, jetons
    try:
        # Dépense réelle inscrite dans couts_ia (budget d'IA du jour), même si la suite échoue après l'appel.
        with jetons.collecter() as collecte:
            try:
                rewritten = await rewrite_passage(
                    payload.passage, payload.action, payload.instruction, regle,
                )
            finally:
                couts_ia.enregistrer_collecte(user.organization_id, "reecriture_passage", collecte,
                                              reference=project_id)
    except Exception:
        import logging as _logging
        _logging.getLogger(__name__).error("Réécriture passage échouée (projet %s)", project_id, exc_info=True)
        raise HTTPException(
            status_code=502,
            detail="La réécriture a échoué — réessayez dans un instant.",
        )

    return {
        "original": payload.passage,
        "rewritten": rewritten,
        "action": payload.action,
    }


def _membres_equipe(db, org_id):
    """Membres de l'équipe de l'organisation (seconde source de l'organigramme)."""
    return db.query(TeamMember).filter(TeamMember.organization_id == org_id).all()


def _references_du_memoire(db, org_id, variables: dict):
    """Références de l'organisation pour le tableau : celles choisies au pre-flight si la
    sélection a été conservée, sinon toutes (comme le générateur). Jamais celles d'une autre org."""
    refs = db.query(Reference).filter(
        Reference.organization_id == org_id,
        Reference.is_reference == True,  # noqa: E712
        Reference.deleted_at.is_(None),
    ).all()
    ids = variables.get("reference_ids")
    if ids is not None:
        voulues = set(ids)
        refs = [r for r in refs if r.id in voulues]
    return refs


# Rangés avec le mémoire, jamais envoyés au générateur : les références choisies (le tableau du Word les reprend), celles que le plan
# présentait alors (« Refaire » y lit ce qui a changé depuis), le matériel et les personnes décochés (les dessins ne les montrent pas non plus).
_STOCKEES = ("reference_ids", "references_du_plan", "materiel_ecarte", "personnes_ecartees")


def avec_le_planning(variables: dict, phases: list | None) -> dict:
    """Les variables d'un mémoire, avec ces phases de travaux ; sans clé quand il n'a pas de planning."""
    reste = {cle: valeur for cle, valeur in variables.items() if cle != "gantt_phases"}
    return {**reste, "gantt_phases": phases} if phases else reste


def _variables_stockees(variables: dict, ctx: dict) -> dict:
    """Variables rangées avec le mémoire : celles du générateur, plus ce que le plan en a choisi (``ctx`` : `_lire_contexte_generation`)."""
    choisi = {cle: ctx[cle] for cle in _STOCKEES}
    if choisi["reference_ids"] is None:
        choisi["references_du_plan"] = None
    for cle in ("materiel_ecarte", "personnes_ecartees"):
        choisi[cle] = choisi[cle] or None
    return {**variables, **{cle: list(valeur) for cle, valeur in choisi.items() if valeur is not None}}


def _visuels_du_memoire(project, memoire, db, logo_image, **choix) -> list:
    """Visuels du mémoire (organigramme, Gantt, moyens, références, plan, schéma), tirés des
    seules données saisies. Sans base ou en cas d'erreur : aucun visuel, l'export continue."""
    if db is None:
        return []
    try:
        from services.visuels.assemblage import construire_visuels
        variables = getattr(memoire, "variables", None) or {}
        cfg = db.query(MemoireConfig).filter(
            MemoireConfig.organization_id == project.organization_id,
        ).first()
        return construire_visuels(
            variables, cfg, logo_image,
            _membres_equipe(db, project.organization_id),
            _references_du_memoire(db, project.organization_id, variables),
            getattr(memoire, "profile_overrides", None) or None,
            getattr(memoire, "content_json", None), lot=nom_du_lot(project, getattr(memoire, "lot", None)), **choix)
    except Exception as exc:
        import logging as _logging
        _logging.getLogger(__name__).warning("Visuels omis : %s", type(exc).__name__)
        return []


def _dessins_du_memoire(project, memoire, org, db, logo_image=None, **choix) -> tuple[list, bool]:
    """Ses visuels (``choix`` : `assemblage.construire_visuels`), et s'il porte la carte. L'IGN n'est pas appelé : elle compte dès qu'une
    adresse est connue."""
    return dessins_poses(memoire.content_json or {}, _visuels_du_memoire(project, memoire, db, logo_image, **choix),
                         carte=bool((org and org.address or "").strip() or lieu_execution(project)))


def _debout(limite: dict | None, cadre) -> bool:
    """Le planning s'y dessine debout. Une page couchée coupe celles qui l'entourent : trop pour un mémoire de quelques pages, et le cadre
    de l'acheteur n'en a pas."""
    return bool(cadre and cadre.a_remplir) or bool(limite and (limite.get("chapitres") or limite["pages"] <= PRESENTATION_COURTE))


def _qui_tiennent(visuels: list, carte: bool, limite: dict | None, contenu: dict, places: Sequence[float] = (),
                  planning_a_part: bool = False, caracteres: Caracteres = HABITUELS) -> tuple[list, bool, dict[str, str]]:
    """Les mêmes, sans ceux que ``limite`` (`limite_pages`) fait laisser de côté, et ces derniers. ``places`` : celles que laisse le cadre de
    l'acheteur. Un fichier de l'acheteur, ou un chapitre, qui a sa limite ne perd que les siens : les trois pages du mémoire environnemental
    ne retirent rien au mémoire technique."""
    def de_trop_dans(borne: dict | None, siens: list, sa_carte: bool, place: float | None) -> dict[str, str]:
        prennent = {v.nom: part_de_page(v, caracteres) for v in siens} | ({CARTE: part_de_page(CARTE, caracteres)} if sa_carte else {})
        return dessins_de_trop(borne, prennent, place, planning_a_part=planning_a_part)

    if bornes := [f for f in (limite or {}).get("fichiers") or () if f["pages"]]:
        de_trop = {}
        for f, place in zip(bornes, places or [f["pages"] for f in bornes]):
            siennes = {(p["partie"], p["sous_cle"]) for p in parties_suivies(contenu) or () if (chapitre_de(p) or {}).get("id") in f["chapitres"]}
            de_trop |= de_trop_dans(f, [v for v in visuels if v.section in siennes], carte and any(cle == PARTIE_DE_LA_CARTE for _, cle in siennes), place)
    else:
        de_trop = de_trop_dans(limite, visuels, carte, min(places, default=None))
    return [v for v in visuels if v.nom not in de_trop], carte and CARTE not in de_trop, de_trop


def build_project_memoire_docx(project, memoire, org, db, *, carte: bool = True) -> bytes:
    """Le Word du mémoire dans la mise en page habituelle, que l'acheteur donne un cadre ou non.
    `carte=False` : sans la carte, donc sans appel au service de l'IGN (export de toutes les données)."""
    [(_nom, octets)] = fichiers_du_memoire(project, memoire, org, db, carte=carte, cadre=False)
    return octets


def logo_de(org) -> bytes | None:
    """Le logo de l'entreprise ; None : pas de logo, ou son fichier ne se lit pas."""
    if not (org and org.logo_url and org.logo_url.startswith("/uploads/")):
        return None
    from services.file_storage import UPLOADS_ROOT
    try:
        return (UPLOADS_ROOT / org.logo_url.removeprefix("/uploads/")).read_bytes()
    except OSError:
        return None


def _identite(project, memoire, org, db) -> dict[str, str | None]:
    """Le marché et l'entreprise, comme les nomme la page de garde, ou le bandeau d'un mémoire très court."""
    infos = project.infos_marche if isinstance(project.infos_marche, dict) else {}
    return {"project_name": project.name, "org_name": nom_entreprise_effectif(org, db) if org else "",       # vide : « À compléter »
            "lot_name": nom_du_lot(project, memoire.lot), "maitre_ouvrage": project.maitre_ouvrage,
            "org_address": org.address if org else None, "org_siret": org.siret if org else None, "objet_marche": infos.get("objet")}


def fichiers_du_memoire(project, memoire, org, db, *, carte: bool = True, cadre: bool = True) -> list[tuple[str, bytes]]:
    """Construit le DOCX complet du mémoire (page de garde, carte,
    organigramme, logo) — source unique pour export-docx, export-pdf et ZIP.
    Quand l'acheteur donne un cadre Word à remplir, c'est ce fichier, rempli (`cadre_acheteur`) ; `cadre=False` : jamais.
    Un par critère, chacun est rendu avec son nom ; un fichier seul prend celui du mémoire.
    Lève `PdfConversionError` quand un ancien Word attend LibreOffice, occupé."""
    identite = _identite(project, memoire, org, db)
    org_name, lot_name = identite["org_name"], identite["lot_name"]

    logo_image = logo_de(org)
    limite = _limites(db, project, memoire)[0] if db else None
    caracteres = caracteres_du_memoire(db, project, memoire.lot or "") if db else HABITUELS
    a_remplir = cadre_acheteur.du_memoire(db, project, memoire) if cadre and db else None
    poses = _dessins_du_memoire(project, memoire, org, db, logo_image, debout=_debout(limite, a_remplir))
    if limite and any(v.nom == PLANNING_ECRIT for v in poses[0]) and PLANNING_ECRIT in _compter(db, project, memoire, org, limite)[2]:
        poses = [v for v in poses[0] if v.nom != PLANNING_ECRIT], poses[1]
    a_part = bool(limite) and planning_remis.demande(db, project.id, memoire.lot)
    ecrits = a_remplir and a_remplir.a_remplir and {
        "candidat": cadre_acheteur.candidat(org, db), "lot": lot_name, "en_haut": chapitres_limites(limite), "caracteres": caracteres}
    annexes = cadre_acheteur.annexes(db, project, memoire) if ecrits else []
    contenu, places = memoire.content_json or {}, []
    if ecrits:
        rendre_connexion(db)                   # un ancien Word passe par LibreOffice
        try:
            places = a_remplir.places(contenu, limite, **ecrits) if limite else []
        except _CADRE_NON_REMPLI as exc:
            ecrits = _hors_du_cadre(exc)

    # Carte IGN : le siège, et le CHANTIER seulement si l'analyse en a extrait le
    # lieu d'exécution — jamais le nom de l'acheteur (bloc 3, tranche B).
    map_image = map_caption = None
    if carte and _qui_tiennent(*poses, limite, contenu, places, caracteres=caracteres)[1]:       # le planning gardé ou non, la carte part avant lui
        if db:
            rendre_connexion(db)               # tout est lu : l'IGN peut mettre quatorze secondes à répondre
        map_image, map_caption = generate_location_map((org and org.address) or "", lieu_execution(project), source_lieu=lieu_source(project))

    if ecrits:
        try:
            return a_remplir.remplir(
                memoire.content_json, **ecrits, annexes=annexes, titre=titre_du_marche(identite["objet_marche"], lot_name, project.name), org_name=org_name,
                visuels=_qui_tiennent(*poses, limite, contenu, places, caracteres=caracteres)[0], map_image=map_image, map_caption=map_caption)
        except _CADRE_NON_REMPLI as exc:
            _hors_du_cadre(exc)

    visuels, avec_carte, _de_trop = _qui_tiennent(*poses, limite, contenu, planning_a_part=a_part, caracteres=caracteres)
    return [("", build_memoire_docx(
        content_json=memoire.content_json,
        **identite,
        **presentation(sans_fichiers(limite))._asdict(),
        map_image=map_image if avec_carte else None,
        map_caption=map_caption,
        visuels=visuels,
        logo_image=logo_image,
        caracteres=caracteres,
        en_haut=chapitres_limites(limite),
    ))]


def note_du_memoire(project, memoire, org, db, nom: str) -> bytes:
    """Le Word d'une note que le règlement demande à part (`notes_remises`) : ses parties du mémoire et leurs dessins, sans la carte."""
    logo_image = logo_de(org)
    note = notes_remises.du_memoire(memoire.content_json, nom, criteres_du_projet(project))
    return build_memoire_docx(note, **_identite(project, memoire, org, db), garde=False, sommaire=False,
                              visuels=_visuels_du_memoire(project, memoire, db, logo_image), logo_image=logo_image, piece=nom,
                              caracteres=caracteres_du_memoire(db, project, memoire.lot or ""))


_CADRE_NON_REMPLI = (cadre_acheteur.CadreInadapte, cadre_acheteur.CadreIllisible)      # l'écran le dit aussi (`cadre_acheteur.etat`)


def _hors_du_cadre(exc: Exception) -> None:
    logging.getLogger(__name__).info("Mémoire hors du cadre de l'acheteur : %s", type(exc).__name__)


@contextmanager
def _cadre_a_reessayer():
    """Un ancien Word de l'acheteur attend LibreOffice, occupé ailleurs : cela se dit, et se réessaie."""
    try:
        yield
    except PdfConversionError as exc:
        raise HTTPException(status_code=503, headers={"Retry-After": str(exc.retry_apres_s)},
                            detail="Le cadre de l'acheteur n'a pas pu être ouvert pour l'instant. Réessayez dans une minute.") from None


def telecharger_le_memoire(project, memoire, org, db, extension: str, convertir: Callable[[bytes], bytes]) -> Response:
    """Le mémoire seul ; écrit dans plusieurs fichiers de l'acheteur, l'archive de ceux-ci. ``convertir`` passe par LibreOffice."""
    with _cadre_a_reessayer():
        fichiers = fichiers_du_memoire(project, memoire, org, db)
    nom = nom_du_memoire(project, memoire, extension)
    rendre_connexion(db)                       # avant LibreOffice : jamais une connexion prise pendant la conversion
    if len(fichiers) == 1:
        return _attachment_response(convertir(fichiers[0][1]), nom, _TYPES_MEMOIRE[extension])
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        for rang, (ecrit, octets) in enumerate(fichiers, 1):
            zf.writestr(f"{nom_propre(f'{rang:02d}_{PurePath(ecrit).stem}', FICHIER_MAX)}.{extension}", convertir(octets))
    return _attachment_response(archive.getvalue(), f"{PurePath(nom).stem}.zip", "application/zip")


def _limites(db, project, memoire, exigences: list | None = None) -> tuple[dict | None, dict | None]:
    """La limite de pages que suit ce mémoire, et celle que dit le dossier."""
    lot = memoire.lot or ""
    return limites_du_memoire(db, project, lot, exigences_pour_memoire(db, project, lot) if exigences is None else exigences)


_DEVANT_LE_TEXTE = {"garde": "la page de garde", "sommaire": "le sommaire"}


def _compter(db, project, memoire, org, limite: dict | None) -> tuple[Compter, dict | None, dict[str, str], Caracteres]:
    """(de quoi compter les pages de ce que `fichiers_du_memoire` écrirait pour un contenu, la limite à y tenir, les dessins laissés de côté,
    la police et la taille que l'acheteur impose). Dans le cadre de l'acheteur quand il se remplit ; sinon dans la mise en page habituelle, où sa limite vaut pour le tout."""
    contenu = memoire.content_json or {}
    limite = pour_ces_chapitres(limite, {(chapitre_de(p) or {}).get("id") for p in parties_suivies(contenu) or ()})
    cadre = cadre_acheteur.du_memoire(db, project, memoire)
    poses = _dessins_du_memoire(project, memoire, org, db, images=False, debout=_debout(limite, cadre))
    a_part = bool(limite) and planning_remis.demande(db, project.id, memoire.lot)
    caracteres = caracteres_du_memoire(db, project, memoire.lot or "")
    if cadre and cadre.a_remplir:
        ecrits = {"candidat": cadre_acheteur.candidat(org, db), "lot": nom_du_lot(project, memoire.lot), "en_haut": chapitres_limites(limite),
                  "caracteres": caracteres}
        if cadre.a_convertir:
            rendre_connexion(db)
        try:
            visuels, carte, de_trop = _qui_tiennent(*poses, limite, contenu, cadre.places(contenu, limite, **ecrits) if limite else (),
                                                    caracteres=caracteres)
            visuels, de_trop = _sans_deborder(lambda v: cadre.compteur(**ecrits, visuels=v, carte=carte), contenu, limite, visuels, de_trop)
            compter = cadre.compteur(**ecrits, visuels=visuels, carte=carte)
            compter(contenu)                                    # un cadre où il manque un chapitre ne se voit qu'ici
            return compter, limite, de_trop, caracteres
        except (*_CADRE_NON_REMPLI, PdfConversionError) as exc:
            _hors_du_cadre(exc)
    limite = sans_fichiers(limite)
    visuels, carte, de_trop = _qui_tiennent(*poses, limite, contenu, planning_a_part=a_part, caracteres=caracteres)
    devant = presentation(limite)
    ouverture = {"sommaire": devant.sommaire, "bandeau": () if devant.garde else bandeau(**_identite(project, memoire, org, db))}
    retires = {nom: libelle for nom, libelle in _DEVANT_LE_TEXTE.items() if not getattr(devant, nom)}

    def avec(visuels: list) -> Compter:
        dessines = {"visuels": visuels, "carte": carte, "caracteres": caracteres}

        def compter(contenu: dict, chapitres: Collection[str] | None = None) -> Pages:
            return pages_du_memoire(contenu, **ouverture, **dessines, en_haut=chapitres_limites(limite)) if chapitres is None else pages_des_chapitres(contenu, chapitres, **dessines)
        return compter

    visuels, de_trop = _sans_deborder(avec, contenu, limite, visuels, de_trop)
    return avec(visuels), limite, {**retires, **de_trop}, caracteres


def _sans_deborder(avec: Callable[[list], Compter], contenu: dict, limite: dict | None, visuels: list, de_trop: dict[str, str]) -> tuple[list, dict[str, str]]:
    """Le planning dessiné d'après le calendrier écrit n'avait pas de place gardée : il ne reste que si le mémoire tient avec lui."""
    if not limite or all(v.nom != PLANNING_ECRIT for v in visuels) or not any(dit for _, _, dit in _face_a_la_limite(avec(visuels), contenu, limite)):
        return visuels, de_trop
    return [v for v in visuels if v.nom != PLANNING_ECRIT], {**de_trop, PLANNING_ECRIT: DESSINS[PLANNING_ECRIT]}


def _face_a_la_limite(compter: Compter, contenu: dict, limite: dict | None, pages=None) -> list[tuple[int, dict | None, str | None]]:
    """(ses pages comptées, sa limite, ce qui la dépasse), pour chaque fichier ou chapitre de l'acheteur qui a la sienne, puis pour le mémoire entier
    (``pages``, s'il est déjà compté) quand il en a une aussi, ou quand rien d'autre n'en a."""
    limites = [(n := compter(contenu, f["chapitres"]).comptees(f["sans"]), f, depassement(n, f)) for f in (limite or {}).get("fichiers") or () if f["pages"]]
    limite = limite.get("en_tout") if limites else limite
    if limites and not limite:
        return limites
    n = (pages or compter(contenu)).comptees(limite["sans"] if limite else ())
    return [*limites, (n, limite, depassement(n, limite))]


def _avec_les_dessins(db, project, memoire, org, plan: list[dict] | None, de_trop: Collection[str] = ()) -> list[dict] | None:
    """Le plan, où chaque partie sait ce que montre déjà le dessin imprimé sous son texte (``memoire_appels``)."""
    montre: dict[str, list] = {}
    for v in _dessins_du_memoire(project, memoire, org, db, images=False)[0]:
        if v.nom in DEJA_DIT and v.nom not in de_trop:
            montre.setdefault(".".join(v.section), []).append(DEJA_DIT[v.nom])
    return plan and [{**p, "montre": montre[cle]} if (cle := cle_entiere(p)) in montre else p for p in plan]


def _longueur_de_la_redaction(db, project, ctx: dict, a_ecrire) -> tuple[Longueur | None, list[dict] | None]:
    """(les mots que la limite de pages laisse à chaque partie du mémoire ``a_ecrire``, son plan et ce que ses dessins disent déjà)."""
    longueur, de_trop = None, {}
    if ctx["limite"]:
        compter, limite, de_trop, _ = _compter(db, project, a_ecrire, ctx["organization"], ctx["limite"])
        longueur = longueur_a_tenir(limite, ctx["plan"], compter)
    longueur = _avec_ses_notes(db, project, ctx, a_ecrire, ctx["plan"], longueur)
    return longueur, _avec_les_dessins(db, project, a_ecrire, ctx["organization"], ctx["plan"], de_trop)


def _longueur_pour_refaire(db, project_id: str, ctx: dict, memoire, plan: list[dict], part: str, cle: str) -> tuple[Longueur | None, list[dict]]:
    """De même pour une seule partie d'un mémoire écrit ; ``plan`` : celui qu'il a suivi."""
    project, org = db.get(Project, project_id), ctx["organization"]
    longueur, de_trop = None, {}
    suivi = plan if parties_suivies(memoire.content_json) else None
    if ctx["limite"]:
        compter, limite, de_trop, _ = _compter(db, project, memoire, org, ctx["limite"])
        longueur = longueur_a_tenir(limite, suivi, compter)
        longueur = longueur and pour_refaire(longueur, memoire.content_json, part, cle, compter)
    return _avec_ses_notes(db, project, ctx, memoire, suivi, longueur), _avec_les_dessins(db, project, memoire, org, plan, de_trop)


def _compteur_de_note(db, project, memoire, org) -> Callable[[str, dict], Pages | None]:
    """De quoi compter les pages de ce que `note_du_memoire` écrirait ; None quand ce contenu ne traite pas de la note."""
    visuels, _ = _dessins_du_memoire(project, memoire, org, db, images=False)
    identite, caracteres = _identite(project, memoire, org, db), caracteres_du_memoire(db, project, memoire.lot or "")

    def compter(nom: str, contenu: dict) -> Pages | None:
        note = notes_remises.du_memoire(contenu, nom, criteres_du_projet(project))
        return note and pages_du_memoire(note, sommaire=False, bandeau=bandeau(**identite, piece=nom), visuels=visuels, caracteres=caracteres)
    return compter


def _avec_ses_notes(db, project, ctx: dict, memoire, plan: list[dict] | None, longueur: Longueur | None) -> Longueur | None:
    """La même, quand une note que le règlement veut à part a sa limite de pages : les parties qu'elle reprend y tiennent."""
    if not ctx["limites_des_notes"] or not plan:
        return longueur
    compter = _compteur_de_note(db, project, memoire, ctx["organization"])
    notes = []
    for limite in ctx["limites_des_notes"]:
        reprises = {cle_entiere(p) for p in parties_suivies(notes_remises.du_memoire(esquisse(plan), limite["nom"], criteres_du_projet(project))) or ()}
        notes.append((limite, [p for p in plan if cle_entiere(p) in reprises], lambda contenu, chapitres=None, nom=limite["nom"]: compter(nom, contenu)))
    return avec_les_notes(longueur, plan, notes)


def _longueur_des_notes(db, project, memoire, org, exigences: list | None) -> list[dict]:
    """Chaque note remise à part dont l'acheteur limite les pages, face à sa limite."""
    lot = memoire.lot or ""
    limites = limites_des_notes(db, project, lot, exigences_pour_memoire(db, project, lot) if exigences is None else exigences)
    compter = _compteur_de_note(db, project, memoire, org) if limites else None
    comptees = ((limite, compter(limite["nom"], memoire.content_json or {})) for limite in limites)
    return [{"nom": limite["nom"], "pages": (n := pages.comptees(limite["sans"])), "limite": limite, "depassement": note_trop_longue(n, limite)}
            for limite, pages in comptees if pages]


def longueur_du_memoire(project, memoire, org, db, exigences: list | None = None) -> dict:
    """La longueur du mémoire remis, face à celle qu'il doit tenir (`LongueurMemoire`) : dans chaque fichier de l'acheteur, s'il en fixe une
    à chacun. La page de garde que l'acheteur met dans le sien n'est pas comptée : l'écran le dit."""
    contenu = memoire.content_json or {}
    suivie, du_dossier = _limites(db, project, memoire, exigences)
    compter, limite, de_trop, caracteres = _compter(db, project, memoire, org, suivie)
    pages = compter(contenu)
    chacun = _face_a_la_limite(compter, contenu, limite, pages)
    longs = [(dit, f) for _, f, dit in chacun if dit]
    comptees, trop = chacun[-1][0] if (limite or {}).get("en_tout") else sum(n for n, *_ in chacun), "\u00a0; ".join(dit for dit, _ in longs) or None
    if limite:
        limite = {**limite, "source": (longs[0][1] if longs else chacun[0][1])["source"]}
    if limite and getattr(pages, "garde", 0) and "garde" not in limite["sans"]:
        limite = {**limite, "precision": ", ".join(filter(None, (limite["precision"], "sans la page de garde de l’acheteur")))}
    return {"pages": pages.total, "pages_comptees": comptees, "limite_pages": limite, "limite_dossier": du_dossier,
            "depassement": trop, "notes": _longueur_des_notes(db, project, memoire, org, exigences), "caracteres": caracteres._asdict() if caracteres.source else None, "dessins_retires": list(de_trop.values())}


def nom_du_memoire(project, memoire, extension: str) -> str:
    """« Memoire_Technique_<AO>_<lot>.docx », sans accent comme le reste du dossier : deux lots n'ont jamais le même fichier."""
    nom = nom_de_la_reponse("Memoire_Technique", project.name, nom_du_lot(project, memoire.lot), memoire.lot, maximum=120)
    return f"{nom}.{extension}"


_TYPES_MEMOIRE = {"docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "pdf": "application/pdf"}


def _attachment_response(content: bytes, filename: str, media_type: str) -> Response:
    ascii_name = filename.encode("ascii", errors="replace").decode("ascii")
    utf8_name = quote(filename, safe="")
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{utf8_name}"},
    )


@router.get("/{project_id}/memoire/export-docx")
@limiter.limit("20/minute")          # comme /export/docx : la numérotation du sommaire passe par LibreOffice
@chronometre("export", lot=lot_du_projet)
def export_memoire_docx(
    request: Request,
    project_id: str,
    lot: LotAffiche = None,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """DOCX = version retouche (le PDF est la version dépôt, cf. export-pdf)."""
    project = _get_project_or_404(project_id, user.organization_id, db)
    exiger_lot_ouvert(project, lot)
    memoire = memoire_du_lot(db, project)
    if not memoire:
        raise HTTPException(status_code=404, detail="Mémoire non généré")
    org = db.query(Organization).filter(Organization.id == user.organization_id).first()

    from services.pdf_export import docx_numerote
    return telecharger_le_memoire(project, memoire, org, db, "docx", docx_numerote)       # sommaire numéroté ; LibreOffice occupé ou absent : tel quel


@router.get("/{project_id}/memoire/export-pdf")
@limiter.limit("20/minute")          # conversion LibreOffice : bornée par organisation
@chronometre("export", lot=lot_du_projet)
def export_memoire_pdf(
    request: Request,
    project_id: str,
    lot: LotAffiche = None,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """C13a — PDF fidèle du mémoire : la version dépôt par défaut."""
    from services.pdf_export import docx_to_pdf, soffice_available

    project = _get_project_or_404(project_id, user.organization_id, db)
    exiger_lot_ouvert(project, lot)
    memoire = memoire_du_lot(db, project)
    if not memoire:
        raise HTTPException(status_code=404, detail="Mémoire non généré")
    if not soffice_available():
        raise HTTPException(
            status_code=503,
            detail="Export PDF indisponible sur ce serveur (LibreOffice non installé) — "
                   "utilisez l'export Word en attendant.",
        )
    org = db.query(Organization).filter(Organization.id == user.organization_id).first()

    try:
        return telecharger_le_memoire(project, memoire, org, db, "pdf", docx_to_pdf)
    except PdfConversionError as exc:
        # message écrit pour l'utilisateur (services/libreoffice_isole.py), réessai proposé
        raise HTTPException(status_code=503, detail=str(exc),
                            headers={"Retry-After": str(exc.retry_apres_s)})


@router.patch("/{project_id}/memoire", response_model=MemoireResponse)
def update_memoire(
    project_id: str,
    payload: MemoireUpdateRequest,
    lot: LotAffiche = None,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Le texte retouché, enregistré dans le mémoire du lot où il a été écrit (``lot``), même si un autre s'est ouvert depuis."""
    project = _get_project_or_404(project_id, user.organization_id, db)
    memoire = memoire_du_lot(db, project, lot)
    if not memoire:
        raise HTTPException(status_code=404, detail="Mémoire introuvable")
    # E3 — l'état des parties (« À refaire ») est choisi par le patron via sa propre route : l'enregistrement du
    # texte depuis l'éditeur ne le modifie jamais.
    nouveau = dict(payload.content_json)
    etats = (memoire.content_json or {}).get(CLE_ETATS)
    if etats:
        nouveau[CLE_ETATS] = etats
    else:
        nouveau.pop(CLE_ETATS, None)
    # B3 — le plan suivi à la rédaction (titres, ordre, parties ajoutées) est posé par le serveur : un envoi du client ne
    # le remplace jamais.
    suivi = (memoire.content_json or {}).get("_plan")
    if suivi:
        nouveau["_plan"] = suivi
    else:
        nouveau.pop("_plan", None)
    memoire.content_json = nouveau
    db.commit()
    db.refresh(memoire)
    return memoire


# R11 — source UNIQUE (filtre org + soft-delete) ; fini les 7 copies.
from services.project_access import get_owned_project as _get_project_or_404
