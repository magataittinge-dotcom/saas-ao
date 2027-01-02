"""
Génération de la checklist de Vérification depuis la BASE (déterministe, 0 €).

Fix « Vérification vide » (racine) : la checklist n'était produite QUE pendant
le run d'analyse (bloc best-effort silencieux — un échec la laissait vide à
jamais) et ignorait les scopes multi-lots.

Consolidation experte (typologie 4 groupes — cf. ``checklist_typology``) :
chaque exigence candidature/offre est classée en ``fournir`` / ``completer`` /
``synorix`` / ``workflow``, les variantes d'une même pièce physique sont
fusionnées, et les non-pièces (dépôt, format, chiffrage, contenu de mémoire…)
sont exclues et loggées — jamais mappées en upload, jamais perdues.

Statut par groupe :
  • ``fournir``   → matching coffre-fort (✓/⚠️/✗) par type de pièce ;
  • ``completer`` → template DCE lié si présent, sinon « à compléter » ;
  • ``workflow``  → template DCE (DPGF/BPU) lié, complétion suivie par C12 ;
  • ``synorix``   → jalon ``non_applicable`` (produit à l'étape Mémoire).

L'acte d'engagement et les tableaux de prix ont une ligne par lot (``pieces_par_lot``) ; un écran ne lit que celles du
dossier ouvert (``lignes_du_dossier``).

Rejouable à volonté : POST /checklist/regenerate, fin d'analyse, ou quand le dossier change (``suivre_le_dossier``).
"""
import logging
import re
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, Optional

from sqlalchemy import func, or_, text
from sqlalchemy.orm import Query, Session, defer, joinedload, load_only, make_transient

from models.checklist_item import ChecklistItem
from schemas.compliance import sans_note_regroupement
from models.compliance_item import ComplianceItem
from models.document import Document
from models.project import STATUTS_REMIS, TYPE_DPGF, TYPES_GRILLES_DE_PRIX, Project, ProjectDocument, types_portant
from services.ai.checklist_matcher import (
    _CONFORME_STATUSES,
    _index_vault_by_type,
    _pick_best_vault_doc,
    _vault_doc_status,
    lire_obligation,
    lire_phase,
    signature_requise,
)
from services import annexes_acte, annexes_du_cadre, attestation_acceptation, cadre_tableur, insertion_sociale, prestations_supplementaires, variantes_permises
from services.cahiers_acheteur import CADRE, CAHIER, PREMIER_ARTICLE, TYPES, ccap_vaut_acte_au_reglement, vaut_acte
from services.checklist_typology import ACTE_DE_LA_VARIANTE, ACTE_DES_PSE, AJOUTEES, PIECES, ChecklistLine, plan_checklist
from services.critical_fields import champs_ranges
from services.dpgf_ouvrages import est_tableur, norm
from services.equipe_dossier import PROFESSIONNELLE, habilitations_citees
from services.exigences_du_lot import du_lot
from services.formulaires_acheteur import DEBUT_LU, avec_ceux_qui_se_disent, avec_les_formulaires, avec_leur_titre, donne_sa_candidature, donne_sa_declaration, pages_en_annexe
from services.journaux import motif
from services.lots_cites import en_tete
from services.notes_remises import EXTRAIT
from services.page_annexe import attestation_de_visite
from services.pieces_demandees import AUTRE_CONDITION, DEPOT, OU_DEVIS
from services.pieces_par_lot import PROPRE_AU_MARCHE, TRAMES, VISITE, avec_l_attestation_de_visite, avec_les_cadres, decliner
from services.pieces_recues import pieces_recues
from services.sans_accents import sans_accents
from services.signature_demandee import normaliser, peut_se_signer, suite_signee
from services.texte_libre import abreger
from services.vault_classifier import remplacees
from services.version_de_piece import recentes_d_abord
from services.visite import A_VENIR

logger = logging.getLogger(__name__)

_CHECKLIST_CATEGORIES = ("candidature", "offre")
_DOSSIER_ENTIER = (None, "", "all")
# Les lignes que montre le dossier ouvert : les pièces communes et celles de son lot, jamais l'acte d'engagement ou le tableau de
# prix d'un autre. Sans lot ouvert (tout le dossier) : toutes. Requête jointe à Project.
DU_DOSSIER_OUVERT = or_(ChecklistItem.lot.is_(None), ChecklistItem.lot == Project.selected_lot,
                        Project.selected_lot.is_(None), Project.selected_lot.in_(("", "all")))

# Pièce à fournir → type(s) de document du coffre-fort à matcher (C10).
_VAULT_TYPES_FOR: dict[str, list[str]] = {
    "urssaf": ["urssaf"], "fiscal": ["fiscal"], "decennale": ["decennale"],
    "rc_civile": ["rc_civile"], "pro_btp": ["pro_btp"], "cibtp": ["cibtp"],
    "qualibat_rge": ["qualibat", "rge"], "caces": ["caces"], "amiante_ss4": ["amiante_ss4"],
    "chiffre_affaires": ["chiffre_affaires"], "effectifs": ["effectifs"],
    "attestation_travaux": ["attestation_travaux"], "kbis": ["kbis"],
    "organigramme_doc": ["organigramme_doc"], "dume": ["dume"], "pouvoir": ["pouvoir"],
    "rib": ["rib"],
}

def type_coffre_pour_piece(type_demande: Optional[str], nom_fichier: str) -> str:
    """Type du coffre d'un fichier déposé depuis une ligne de checklist (B2 §7 n°4).

    La modale « Choisir une pièce » envoie le type de la LIGNE (typologie des
    pièces, ex. « qualibat_rge ») : il est traduit en type du coffre (le nom du
    fichier départage « qualibat » et « rge ») ; un type du coffre est gardé ;
    sinon le nom du fichier classe la pièce. Jamais un type que la contrainte
    CHECK refuserait (erreur 500 après stockage)."""
    from models.document import DOCUMENT_TYPES
    from services.vault_classifier import detect_vault_type
    detecte = detect_vault_type(nom_fichier or "")
    if type_demande in DOCUMENT_TYPES and type_demande != "autre":
        return type_demande
    candidats = _VAULT_TYPES_FOR.get(type_demande or "", [])
    if candidats:
        return detecte if detecte in candidats else candidats[0]
    return detecte


class Coffre:
    """Le coffre-fort d'une entreprise : quelle pièce va sur chaque ligne d'un dossier, aujourd'hui."""

    def __init__(self, documents):
        self.par_id = {d.id: d for d in documents if d.deleted_at is None}
        self._par_type = _index_vault_by_type(list(self.par_id.values()))
        self._anciennes = remplacees(self.par_id.values())

    def piece_de(self, ligne) -> Optional[Document]:
        """La pièce choisie par le client tient tant qu'elle est valable. Celle que Synorix a trouvée tient tant qu'elle est prête
        et que la suivante n'est pas arrivée. Sinon : la meilleure du coffre-fort."""
        piece = self.par_id.get(ligne.linked_document_id)
        if piece is not None:
            statut = _vault_doc_status(piece, ligne.document_type_required)
            convient = ligne.depose_le or self._convient(ligne, piece)
            tient = statut != "expire" if ligne.depose_le else convient and statut in _CONFORME_STATUSES and piece.id not in self._anciennes
            if tient:
                return piece
            piece = piece if convient else None
        candidates = (d for t in _VAULT_TYPES_FOR.get(ligne.document_type_required, ()) for d in self._par_type.get(t, ()))
        return _pick_best_vault_doc([d for d in candidates if self._convient(ligne, d)]) or piece

    @staticmethod
    def _convient(ligne, piece: Document) -> bool:
        """« Habilitations AIPR et CATEC », « Certificats FNTP 5121 » : une Qualibat n'y répond pas. « Certificats de qualification
        professionnelle » les prend tous."""
        if ligne.document_type_required != "qualibat_rge" or PROFESSIONNELLE.search(ligne.details or ""):
            return True
        nommees = habilitations_citees(ligne.details or "").keys()
        return not nommees or bool(nommees & {"qualibat", "rge"}) or bool(nommees & habilitations_citees(piece.file_name or "").keys())


def lire_le_coffre(db: Session, org_id: str) -> Coffre:
    return Coffre(db.query(Document).filter(Document.organization_id == org_id, Document.deleted_at.is_(None)).all())


def statut_sans_depot(ligne: ChecklistItem) -> str:
    """L'état d'une ligne à remplir où rien n'est déposé. Le CCAP ou le CCTP de l'acheteur, demandé au dépôt sans signature, est déjà
    prêt : son fichier part tel quel (`cahiers_acheteur.fichier_joint`)."""
    tel_quel = (ligne.document_type_required == CAHIER and ligne.template_project_doc_id and not signature_requise(ligne)
                and (lire_phase(ligne), lire_obligation(ligne)) == ("depot", "obligatoire"))
    return "present" if tel_quel else "manquant"


def statut_du_depot(piece: ProjectDocument) -> str:
    """L'état de la ligne où ce formulaire rempli est déposé : « À relire » si son contrôle a relevé quelque chose, et tant que
    personne ne l'a relu."""
    return "warning" if piece.motif and not piece.relu else "present"


def _line_to_item(line: ChecklistLine, project_id: str, position: Optional[int]) -> ChecklistItem:
    excerpt = (line.source_excerpt or "")[:490] or None
    # Le nom de la pièce, sans note du logiciel : « (N exigences du RC regroupées) » n'est plus écrit (12/11/2026).
    base = dict(
        project_id=project_id,
        document_type_required=line.canonical_type,
        details=line.label[:490],
        source_in_rc=excerpt,
        source_document=line.source_document if excerpt else None,
        source_page=line.source_page if excerpt else None,
        source_exigence_id=line.source_exigence_id if excerpt else None,
        rc_position=position,
        quand=line.quand,
        condition=line.si,
        lot=line.scope,
        document_group=line.group,
    )

    if line.group == "synorix":
        # Jalon : produit par Synorix à l'étape Rédiger — jamais un upload. Le nom seul : l'écran dit déjà « À l'étape Rédiger ».
        base.update(source_kind="vault", status="non_applicable", details=line.label[:490])
        return ChecklistItem(**base)

    if line.group == "fournir":      # sa pièce vient du coffre-fort (`recaler_lignes_coffre`)
        base.update(source_kind="vault", status="manquant")
        return ChecklistItem(**base)

    # completer / workflow : à remplir. Le formulaire déposé, lui, vient de la ligne remplacée (_reprendre_les_choix).
    base.update(source_kind="dce_template", template_project_doc_id=line.trame_id,
                document_type_required=TRAMES.get(line.canonical_type, line.canonical_type))
    ligne = ChecklistItem(**base)
    ligne.status = statut_sans_depot(ligne)
    return ligne


def lignes_du_dossier(db: Session, project_id: str) -> Query:
    """La liste des pièces du dossier ouvert (`DU_DOSSIER_OUVERT`), dans l'ordre du règlement : sans ordre, PostgreSQL renvoyait
    en fin de liste la ligne où l'on venait de déposer."""
    return (db.query(ChecklistItem).join(Project, Project.id == ChecklistItem.project_id)
            .filter(ChecklistItem.project_id == project_id, DU_DOSSIER_OUVERT)
            .order_by(ChecklistItem.rc_position.asc().nulls_last(), ChecklistItem.id))


def lot_du_dossier_ouvert(db: Session, project_id: str) -> Optional[str]:
    """Le lot d'une ligne ajoutée au dossier ouvert ; None : tout le dossier."""
    lot = db.query(Project.selected_lot).filter(Project.id == project_id).scalar()
    return None if lot in _DOSSIER_ENTIER else lot


def ligne_pour_un_tableau(db: Session, project_id: str) -> Optional[ChecklistItem]:
    """Où déposer un tableau de prix quand le dossier ouvert n'en demande pas (marché sans tableau de l'acheteur, devis libre) : sa
    ligne DPGF, ajoutée à la liste si elle n'y est pas. None : elle porte déjà un fichier. SANS valider."""
    lignes = lignes_du_dossier(db, project_id).filter(ChecklistItem.document_type_required == TYPE_DPGF).populate_existing().all()
    if lignes:
        return next((l for l in lignes if not l.completed_project_doc_id), None)
    groupe, libelle = PIECES["dpgf"]
    ligne = _line_to_item(ChecklistLine(lot_du_dossier_ouvert(db, project_id), groupe, "dpgf", libelle, "", None), project_id, None)
    db.add(ligne)
    db.flush()
    return ligne


def recaler_lignes_coffre(lignes, coffre: Coffre, *, remis: bool = False) -> int:
    """Chaque ligne du coffre-fort prend la pièce et l'état d'AUJOURD'HUI, en mémoire. Retourne le nombre de lignes changées.

    Une attestation renouvelée au coffre-fort prend sa place dans tous les dossiers en cours, une pièce qui y arrive aussi ;
    une pièce qui expire ou qui en est retirée ne reste pas « Prêt ». Un dossier déjà ``remis`` garde ses pièces. Ne touche ni
    « Non concerné », ni un formulaire à remplir."""
    changees = 0
    for ligne in lignes:
        if ligne.source_kind != "vault" or ligne.status == "non_applicable":
            continue
        piece = coffre.par_id.get(ligne.linked_document_id) if remis else coffre.piece_de(ligne)
        if piece is None and ligne.linked_document_id is None:
            continue
        lie = piece.id if piece is not None else None
        statut = _vault_doc_status(piece, ligne.document_type_required) if piece is not None else "manquant"
        if (ligne.linked_document_id, ligne.status) == (lie, statut):
            continue
        if ligne.linked_document_id != lie:
            ligne.effacer_depot()
            ligne.linked_document_id = lie
        ligne.status = statut
        changees += 1
    return changees


def lire_les_lignes(db: Session, project: Project) -> tuple[list[ChecklistItem], dict[str, Document]]:
    """Les lignes du dossier ouvert, recalées sur le coffre-fort et le mémoire d'aujourd'hui, et ses pièces par identifiant. SANS valider : un
    commit avant la réponse bâtie rechargerait chaque ligne une par une (`garder_le_recalage`)."""
    lignes = lignes_du_dossier(db, project.id).options(joinedload(ChecklistItem.deposant)).all()     # sans requête par ligne
    coffre = lire_le_coffre(db, project.organization_id)
    remis = project.status in STATUTS_REMIS
    recaler_lignes_coffre(lignes, coffre, remis=remis)
    if not remis:
        cadre_tableur.recaler(db, project, lignes)
    return lignes, coffre.par_id


def garder_le_recalage(db: Session, project_id: str) -> None:
    """Écrit ce que `lire_les_lignes` a recalé. Lecture d'abord : un échec ne casse jamais l'affichage."""
    if not db.dirty:
        return
    try:
        db.commit()
    except Exception:
        logger.exception("Recalage des pièces du coffre non enregistré (%s)", project_id)
        db.rollback()


def _lecteurs_rc(db: Session, project_id: str, lignes) -> dict:
    """Un lecteur par document cité par les lignes (texte lu une fois) : id de la pièce → LecteurRc."""
    from services.ancres_projet import trouver_piece
    from services.rc_article import LecteurRc
    citees = {l.source_document for l in lignes if l.source_excerpt and l.source_document}
    if not citees:
        return {}
    pieces = pieces_recues(db, project_id).options(defer(ProjectDocument.extracted_text)).all()      # seuls les textes cités sont lus
    lecteurs: dict = {}
    for nom in citees:
        piece = trouver_piece(nom, pieces)
        if piece is not None and piece.extracted_text:
            lecteurs.setdefault(piece.id, (piece, LecteurRc(piece.extracted_text)))
    return {"pieces": [p for p, _ in lecteurs.values()], "lecteurs": {i: l for i, (_, l) in lecteurs.items()}}


def _situer(item: ChecklistItem, line, lecteurs: dict, citation: Optional[dict] = None) -> None:
    """L'article qui précède l'extrait dans le document cité, et sa phrase entière ; rien si le document n'est pas lu (jamais deviné).
    `citation` : le passage que l'écran montre, avec les mots qui l'entourent, pour un extrait que le document écrit deux fois.

    La phrase est là pour être lue par le client. Ce que l'extrait demande (signature, condition, moment) reste ce qu'il en dit :
    si la phrase y change quelque chose, elle parle aussi d'une autre pièce, et l'extrait reste seul. Seuls y ajoutent la colonne
    « Signature » du règlement, parce qu'elle répond pour cette pièce, la phrase qui veut signés toute sa liste ou tout le pli, et celle
    que l'extrait ouvre et coupe avant « signés »."""
    if not lecteurs or not line.source_excerpt or not line.source_document:
        return
    from services.ancres_projet import trouver_piece
    piece = trouver_piece(line.source_document, lecteurs["pieces"])
    lecteur = lecteurs["lecteurs"].get(piece.id) if piece is not None else None
    if lecteur is None:
        return
    item.source_article = lecteur.article_avant(line.source_excerpt, citation)
    extrait, demande = item.source_in_rc, _demande(item)
    item.source_in_rc, signature = lecteur.phrase(line.source_excerpt, _PHRASE_MAX, citation)
    if not signature and (honneur := line.comprise) and honneur.source_excerpt and honneur.source_document == line.source_document:
        passage, dite = lecteur.phrase(honneur.source_excerpt, _PHRASE_MAX)
        if dite == "oui":                                 # le règlement veut signée la déclaration : le DC1, qui la comprend, l'est donc
            item.source_in_rc, signature = passage, dite
            item.source_exigence_id, item.source_page = honneur.source_exigence_id, honneur.source_page
            item.source_article = lecteur.article_avant(honneur.source_excerpt)
    if signature:
        item.source_in_rc += f" (signature : {signature})"
    elif (lue := _demande(item)) != demande and not (lue[1:] == demande[1:] and suite_signee(line.source_excerpt, item.source_in_rc)):
        item.source_in_rc = extrait
    voulue = not signature and peut_se_signer(item.document_type_required) and (
        lecteur.signature_d_ensemble(line.source_excerpt, citation) or not _demande(item)[0] and lecteur.signature_du_pli(item.document_type_required))
    if voulue:
        item.source_in_rc = f"{item.source_in_rc} (« {abreger(voulue.rstrip(' .:'), _DEMANDE_MAX)} », signature : oui)"
    if item.condition is None and item.quand == DEPOT and _SOUS_CONDITION.match(normaliser(item.source_in_rc)):
        item.condition = AUTRE_CONDITION
    if item.document_type_required == CAHIER:
        item.status = statut_sans_depot(item)


# « Dans le cas où il s'agit de matériaux stockés avant le marché, un rapport détaillé… » : la condition ouvre la phrase, l'extrait l'avait laissée.
_SOUS_CONDITION = re.compile(r"\W*(?:dans (?:le cas|l.hypothese) (?:ou\b|d)|au cas ou\b|en cas d|en presence d|s.il\b|si\b|lorsqu)[^.;]{3,250}?,")


def _demande(item: ChecklistItem) -> tuple:
    return signature_requise(item), lire_obligation(item), lire_phase(item)


_PHRASE_MAX = 300      # une phrase citée au client, plus longue, se coupe à un mot
_DEMANDE_MAX = 170     # de même, celle qui veut signées toutes les pièces d'une liste
_DISTINGUEES_PAR_LEUR_NOM = {"autre", EXTRAIT, CADRE, CAHIER, *TYPES_GRILLES_DE_PRIX}


def _cle_ligne(item) -> tuple:
    """Même pièce, même lot. Les pièces inconnues (« autre ») ne sont jamais fusionnées, ni les tableaux de prix ou les cahiers d'un
    même lot : leur libellé les distingue."""
    type_ = item.document_type_required
    # une pièce enregistrée avant le 12/11/2026 porte encore la note de regroupement : même pièce que sans elle
    return (type_, item.lot, sans_note_regroupement(item.details) if type_ in _DISTINGUEES_PAR_LEUR_NOM else None)


def _reprendre_les_choix(item, ancienne: ChecklistItem, remplis: dict) -> None:
    """B2 §7 n°2 — la ligne régénérée reprend les choix de celle qu'elle remplace :
    pièce du coffre (`recaler_lignes_coffre` dit ensuite si elle tient encore),
    formulaire déposé avec son état, confirmation de signature, « Non concerné »."""
    item.signature_confirmed = bool(ancienne.signature_confirmed)
    depose = remplis.get(ancienne.completed_project_doc_id)
    if item.source_kind == "vault" and item.document_group != "synorix":
        item.linked_document_id = ancienne.linked_document_id
        item.depose_le, item.depose_par_id = ancienne.depose_le, ancienne.depose_par_id
    elif item.source_kind == "dce_template" and depose is not None:
        item.completed_project_doc_id, item.status = depose.id, statut_du_depot(depose)
        item.depose_le, item.depose_par_id = ancienne.depose_le, ancienne.depose_par_id
    if ancienne.status == "non_applicable" and ancienne.document_group != "synorix":       # d'un jalon, ce n'est pas un choix
        item.status = "non_applicable"


def _reprendre_la_liste(nouvelles: list, anciennes: list, remplis: dict, lot_ouvert: Optional[str]) -> list:
    """Chaque ligne reprend les choix et l'identifiant de celle qu'elle remplace : même pièce, même lot. L'écran ouvert avant
    (lecture lancée pendant l'analyse, autre onglet, collègue) agit ainsi toujours sur elle.

    Un formulaire déposé ne perd jamais sa ligne. La pièce est demandée pour un autre périmètre (commune, devenue propre à un
    lot, ou l'inverse) : il la suit, d'abord vers la même trame, puis vers le lot ouvert. Elle n'est plus demandée : l'ancienne
    ligne reste, jusqu'à ce qu'on le retire. Une pièce ajoutée par le client reste toujours. Rend les lignes ainsi gardées."""
    ajoutees = [a for a in anciennes if a.document_type_required in AJOUTEES.values()]
    anciennes = [a for a in anciennes if a not in ajoutees]
    # à pièce et lot égaux, celle qui porte un dépôt passe devant (listes écrites deux fois, avant le verrou)
    choix = {_cle_ligne(a): a for a in sorted(anciennes, key=lambda a: bool(a.completed_project_doc_id))}
    restantes = dict(choix)
    for ligne in nouvelles:
        if ligne.document_type_required == EXTRAIT and (sienne := choix.get(("autre", *_cle_ligne(ligne)[1:]))) and sienne.linked_document_id:
            ligne.document_type_required, ligne.document_group, ligne.status = "autre", "fournir", "manquant"      # le client a joint la sienne
        cle = _cle_ligne(ligne)
        if cle not in choix:
            continue
        _reprendre_les_choix(ligne, choix[cle], remplis)
        if restantes.pop(cle, None):    # une seule fois : deux pièces « autre » de même libellé restent deux lignes
            ligne.id = choix[cle].id

    def libres(ancienne) -> list:
        return [n for n in nouvelles if n.document_type_required == ancienne.document_type_required
                and not n.completed_project_doc_id and (n.lot == ancienne.lot or None in (n.lot, ancienne.lot))]

    gardees = [a for a in restantes.values() if a.completed_project_doc_id in remplis]
    for meme_trame in (True, False):
        for ancienne in list(gardees):
            suivantes = [n for n in libres(ancienne) if not meme_trame or (
                n.template_project_doc_id is not None and n.template_project_doc_id == ancienne.template_project_doc_id)]
            if suivantes:
                suivante = min(suivantes, key=lambda n: n.lot != lot_ouvert)
                _reprendre_les_choix(suivante, ancienne, remplis)
                suivante.id = suivante.id or ancienne.id
                gardees.remove(ancienne)
    gardees += ajoutees
    for ancienne in gardees:
        make_transient(ancienne)        # elle vient d'être effacée : réécrite telle quelle
    return gardees


def une_seule_generation(db: Session, project_id: str) -> None:
    """Une génération à la fois par projet. Deux générations simultanées (deux écrans ouverts, un double clic sur
    « Actualiser ») effaçaient la même liste, puis écrivaient chacune la leur : toutes les pièces étaient demandées deux
    fois. Verrou rendu avec la transaction ; sans effet hors PostgreSQL, comme ``quota.advisory_org_lock``."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"checklist:{project_id}"})


def lacher_les_pieces(db: Session, project_id: str, ids: set[str]) -> bool:
    """Ces pièces du dossier vont être supprimées : les lignes qui les désignent (trame à remplir, formulaire rempli) les
    lâchent, sinon la base refuse de les effacer. Un formulaire rempli qui disparaît redevient à fournir ; un tableau de prix que
    rien ne demandait part avec sa ligne. Vrai si une ligne était concernée : la liste est ensuite à refaire, pour prendre l'autre
    version de la trame s'il en reste une.
    SANS valider : le verrou tient jusque-là, une génération simultanée ne remet pas la pièce."""
    une_seule_generation(db, project_id)
    lignes = db.query(ChecklistItem).filter(
        ChecklistItem.project_id == project_id,
        or_(ChecklistItem.template_project_doc_id.in_(ids), ChecklistItem.completed_project_doc_id.in_(ids))).all()
    for ligne in lignes:
        if ligne.template_project_doc_id in ids:
            ligne.template_project_doc_id = None
        if ligne.completed_project_doc_id in ids:
            ligne.completed_project_doc_id = None
            ligne.effacer_depot()
            if ligne.status != "non_applicable":
                ligne.status = "manquant"
            if ligne.document_type_required == TYPE_DPGF and not (ligne.template_project_doc_id or ligne.source_in_rc):
                db.delete(ligne)        # `ligne_pour_un_tableau` ; demandée sans extrait du règlement, elle revient avec la liste
    db.flush()
    return bool(lignes)


def _d_un_contrat_a_venir(exigence: ComplianceItem, reglements: list[str]) -> bool:
    """« Joindre à l'offre un planning, dans le respect des dates fixées dans les marchés subséquents » : la pièce d'une consultation à venir
    entre les titulaires, pas de celle-ci. Le règlement, lui, parle de l'offre à remettre aujourd'hui."""
    return exigence.source_document not in reglements and any(A_VENIR.search(sans_accents(dit or "")) for dit in (exigence.exigence_text, exigence.source_excerpt))


def generate_checklist_from_db(db: Session, project_id: str, org_id: str, *, si_absente: bool = False) -> int:
    """(Re)génère la checklist typée du projet. Retourne le nb de lignes. ``si_absente`` (première lecture) : une liste
    écrite pendant l'attente du verrou est gardée, avec les identifiants que l'autre écran a déjà reçus."""
    une_seule_generation(db, project_id)
    if si_absente:
        presentes = db.query(ChecklistItem).filter(ChecklistItem.project_id == project_id).count()
        if presentes:
            return presentes
    rows = (
        db.query(ComplianceItem)
        .filter(ComplianceItem.project_id == project_id,
                or_(ComplianceItem.category.in_(_CHECKLIST_CATEGORIES), ComplianceItem.piece.isnot(None)))
        .order_by(ComplianceItem.created_at)
        .all()
    )
    trames = _trames_de_l_acheteur(db, project_id)
    if not rows and not trames:
        logger.info("Checklist %s : aucune exigence candidature/offre en base", project_id)
        return 0

    selected_lot, lots_detectes, analyses, statut, infos = db.query(
        Project.selected_lot, Project.lots_detectes, Project.critical_fields, Project.status, Project.infos_marche).filter(Project.id == project_id).one()
    lot_ouvert = None if selected_lot in _DOSSIER_ENTIER else selected_lot
    lots = {lot_ouvert, *(analyses or {}), *(r.lot for r in rows)} - {None, "all", "_all", "_commun"}
    propres = _pieces_du_type(db, project_id, PROPRE_AU_MARCHE)
    perimetre = {"lots": lots, "lot_ouvert": lot_ouvert, "lots_du_rc": [l["id"] for l in lots_detectes or [] if l.get("id")]}
    cadres_lus = pieces_recues(db, project_id, ProjectDocument.file_name, ProjectDocument.related_lots, ProjectDocument.extracted_text).filter(
        ProjectDocument.type == CADRE).order_by(ProjectDocument.id).all()
    a_joindre = annexes_du_cadre.exigences_du_cadre(cadres_lus, lots, perimetre["lots_du_rc"])
    reglements = [nom for (nom,) in pieces_recues(db, project_id).filter(ProjectDocument.type.in_(types_portant("rc"))).with_entities(ProjectDocument.file_name)]
    rows = [r for r in rows if not _d_un_contrat_a_venir(r, reglements)]
    plan = plan_checklist([*_selon_les_heures(_par_lot_vise(rows, lots, lots_detectes), lots, analyses), *a_joindre], declaration_a_remplir=donne_sa_declaration(propres),
                          candidature_a_remplir=donne_sa_candidature(propres))
    lignes = decliner(plan.lines, {**trames, CAHIER: _cahiers_de_l_acheteur(db, project_id)}, **perimetre, reglements=reglements)
    lignes = _avec_les_annexes_de_l_acte(db, project_id, lignes)
    cadres = _pieces_du_type(db, project_id, CADRE)
    lignes = avec_les_cadres(lignes, [c for c in cadres if est_tableur(c.file_name)], rows, **perimetre)
    lignes = avec_les_formulaires(lignes, [*(c for c in cadres if not est_tableur(c.file_name)), *propres],
                                  lot_ouvert=lot_ouvert, lots_du_rc=perimetre["lots_du_rc"])
    debuts = _avec_leur_debut(db, propres)
    lignes = avec_leur_titre(lignes, debuts, lot_ouvert=lot_ouvert, lots_du_rc=perimetre["lots_du_rc"])
    lignes = avec_ceux_qui_se_disent(lignes, debuts, lot_ouvert=lot_ouvert, lots_du_rc=perimetre["lots_du_rc"])
    lignes = _avec_les_annexes_du_reglement(db, project_id, lignes)
    lignes = [l if l.trame_id else replace(l, label=l.devis) if l.devis else replace(l, label=f"{l.label}{OU_DEVIS}") if l.devis_accepte else l for l in lignes]
    lus = [champs] if (champs := champs_ranges(analyses, lot_ouvert)) else (analyses or {}).values()
    lignes = _sans_les_variantes_refusees(_avec_les_actes_dus(lignes, champs, lot_ouvert), infos, champs, lot_ouvert)
    lignes = avec_l_attestation_de_visite(lignes, trames.get(VISITE, []), [c["visite_site"] for c in lus if c.get("visite_site")],
                                          lot_ouvert=lot_ouvert, lots_du_rc=perimetre["lots_du_rc"],
                                          en_annexe=not trames.get(VISITE) and attestation_en_annexe(db, project_id) is not None,
                                          pour_d_autres=any((r.piece or {}).get("type") == VISITE for r in rows))
    # B2 §7 n°2 — « Actualiser » garde les choix : les lignes sont lues, détachées, puis remplacées d'un seul tenant.
    anciennes = db.query(ChecklistItem).filter(ChecklistItem.project_id == project_id).populate_existing().all()
    remplis = {p.id: p for p in db.query(ProjectDocument).options(load_only(ProjectDocument.id, ProjectDocument.controle)).filter(
        ProjectDocument.project_id == project_id, ProjectDocument.is_user_completed.is_(True))}
    for ancienne in anciennes:
        db.expunge(ancienne)
    db.query(ChecklistItem).filter(ChecklistItem.project_id == project_id).delete(
        synchronize_session=False)

    lecteurs, ancres = _lecteurs_rc(db, project_id, lignes), {r.id: r.ancre or {} for r in rows}
    nouvelles = []
    for position, line in enumerate(lignes):
        item = _line_to_item(line, project_id, position)
        _situer(item, line, lecteurs, ancres.get(line.source_exigence_id, {}).get("citation"))
        nouvelles.append(item)
    gardees = _reprendre_la_liste(nouvelles, anciennes, remplis, lot_ouvert)
    recaler_lignes_coffre(nouvelles, lire_le_coffre(db, org_id), remis=statut in STATUTS_REMIS)
    db.add_all(nouvelles + gardees)
    db.commit()

    logger.info("Checklist %s : %s (entrée=%d exigences)",
                project_id, plan.summary(), len(rows))
    return len(nouvelles) + len(gardees)


def _par_lot_vise(exigences: list, lots: set[str], lots_detectes) -> list:
    """« Lot 2 : justifier de la qualification Qualibat 2112 », lue dans le règlement avec les exigences communes, demande une pièce au
    lot 2 seul : elle devient la sienne, et celle d'un lot que l'entreprise ne suit pas n'entre pas dans sa liste. Sans lot ouvert ni
    analysé (dossier entier), rien ne change."""
    rendues, juges = [], {lot: du_lot(lot, lots_detectes) for lot in sorted(lots)}
    for e in exigences:
        if not lots or e.lot not in (None, "_commun") or en_tete(e.exigence_text) is None:
            rendues.append(e)
            continue
        rendues += [_pour_le_lot(e, lot, e.piece) for lot, vaut in juges.items() if vaut(e.exigence_text, e.source_excerpt)]
    return rendues


def _pour_le_lot(e: Any, lot: str, piece: Any) -> SimpleNamespace:
    return SimpleNamespace(id=e.id, lot=lot, exigence_text=e.exigence_text, source_excerpt=e.source_excerpt,
                           source_document=e.source_document, source_page=e.source_page, piece=piece, priority=e.priority)


def _selon_les_heures(exigences: list, lots: set[str], analyses: Optional[dict]) -> list:
    """L'annexe d'insertion se demande à tous ; quand le dossier fixe les heures lot par lot, elle n'est due qu'aux lots qui en ont, et « si
    concerné » aux autres."""
    lues = ((champs_ranges(analyses, lot) or {}).get("insertion") for lot in sorted(lots))
    par_lot = next((dites["value"]["par_lot"] for dites in lues if dites and (dites.get("value") or {}).get("par_lot")), None)
    if not par_lot or lots <= par_lot.keys():
        return exigences
    rendues = []
    for e in exigences:
        piece = e.piece if isinstance(e.piece, dict) else {}
        if e.lot not in (None, "_commun") or not insertion_sociale.en_parle(piece.get("nom") or ""):
            rendues.append(e)
        else:
            rendues += [_pour_le_lot(e, lot, piece if lot in par_lot else {**piece, "si": piece.get("si") or AUTRE_CONDITION}) for lot in sorted(lots)]
    return rendues


def _trames_de_l_acheteur(db: Session, project_id: str) -> dict[str, list]:
    """Les formulaires à remplir remis par l'acheteur, par pièce de la liste."""
    par_type: dict[str, list] = {}
    for trame in (pieces_recues(db, project_id).filter(ProjectDocument.type.in_(TRAMES.values())).order_by(ProjectDocument.id)
                  .options(load_only(ProjectDocument.type, ProjectDocument.file_name, ProjectDocument.related_lots))):
        par_type.setdefault(trame.type, []).append(trame)
    if TRAMES["acte_engagement"] not in par_type and (actes := _cahiers_valant_acte(db, project_id)):
        par_type[TRAMES["acte_engagement"]] = actes
    return {piece: par_type[type_] for piece, type_ in TRAMES.items() if type_ in par_type}


def _cahiers_valant_acte(db: Session, project_id: str) -> list:
    """« 01 CCAP valant AE.docx » : sans acte d'engagement à part, c'est lui que l'entreprise complète et rend. Le règlement peut le dire à
    sa place, quand le dossier n'a qu'un CCAP."""
    cahiers = pieces_recues(db, project_id, ProjectDocument.id, ProjectDocument.type, ProjectDocument.file_name, ProjectDocument.related_lots,
                            func.substr(ProjectDocument.extracted_text, 1, PREMIER_ARTICLE).label("debut"))
    cahiers = cahiers.filter(ProjectDocument.type.in_(types_portant("ccap"))).order_by(ProjectDocument.id).all()
    if actes := [c for c in cahiers if vaut_acte(c.file_name, c.debut)]:
        return actes
    reglements = pieces_recues(db, project_id, ProjectDocument.extracted_text).filter(ProjectDocument.type == "rc").all() if len(cahiers) == 1 else []
    return cahiers if any(ccap_vaut_acte_au_reglement(r.extracted_text) for r in reglements) else []


def _avec_les_annexes_de_l_acte(db: Session, project_id: str, lignes: list) -> list:
    """Les lignes sans les annexes que l'acte d'engagement porte déjà (`services/annexes_acte.py`). Rien n'est lu sans acte à remplir ni annexe
    demandée."""
    if not any(l.canonical_type == annexes_acte.ACTE and l.trame_id or annexes_acte.numero_demande(l) for l in lignes):
        return lignes
    pieces = pieces_recues(db, project_id, ProjectDocument.id, ProjectDocument.file_name).order_by(ProjectDocument.id).all()
    voulues = {l.trame_id for l in lignes if l.canonical_type == annexes_acte.ACTE} | {
        p.id for p in pieces if annexes_acte.numero_du_fichier(p.file_name)}
    lues = pieces_recues(db, project_id).filter(ProjectDocument.id.in_(voulues - {None})).order_by(ProjectDocument.id).all()
    return annexes_acte.avec_les_annexes(lignes, lues)


def _avec_les_actes_dus(lignes: list, champs: Optional[dict], lot: Optional[str]) -> list:
    """L'acte d'engagement à part n'est pas « si concerné » quand le règlement impose à ce lot une prestation supplémentaire, ou une variante,
    que l'acheteur nomme."""
    dus = {nom for cle, nom in (("prestations_supplementaires", ACTE_DES_PSE), ("variantes_exigees", ACTE_DE_LA_VARIANTE))
           if prestations_supplementaires.noms((champs or {}).get(cle), lot)}
    return [replace(l, si=None) if l.label in dus else l for l in lignes]


_DE_LA_VARIANTE = re.compile(r"\bvariantes?\b(?! (?:exigee|imposee|obligatoire))")
_ET_D_AUTRE_CHOSE = re.compile(r"\b(?:ou|options?|pse|prestations? supplementaires?)\b")


def _sans_les_variantes_refusees(lignes: list, infos: Optional[dict], champs: Optional[dict], lot: Optional[str]) -> list:
    """« Un autre devis si le règlement autorise les variantes », écrit d'avance dans un cahier des charges : le règlement les refuse, et une
    variante rendrait l'offre irrégulière."""
    champs = champs or {}
    du_lot_ouvert = variantes_permises.du_lot(champs.get("variantes"), lot).get("value")
    permises = du_lot_ouvert["autorisees"] if du_lot_ouvert else (infos or {}).get("variantes_autorisees")
    if permises is not False or prestations_supplementaires.noms(champs.get("variantes_exigees"), lot):
        return lignes
    return [l for l in lignes if not (l.si and _DE_LA_VARIANTE.search(nom := norm(l.label)) and not _ET_D_AUTRE_CHOSE.search(nom))]


def attestation_en_annexe(db: Session, project_id: str) -> Optional[ProjectDocument]:
    """Le règlement qui porte, en annexe, l'attestation à faire signer le jour de la visite (`services/page_annexe.py`)."""
    reglements = pieces_recues(db, project_id).filter(ProjectDocument.type.in_(types_portant("rc"))).all()
    return next((p for p in recentes_d_abord(reglements) if attestation_de_visite(p.extracted_text or "")), None)


def _reglements(db: Session, project_id: str) -> list:
    """Le règlement et ce qui le complète, en PDF : le plus récent d'abord. C'est là que l'acheteur met ses formulaires en annexe."""
    pieces = pieces_recues(db, project_id).filter(ProjectDocument.type.in_(types_portant("rc"))).all()
    return [p for p in recentes_d_abord(pieces) if (p.file_name or "").lower().endswith(".pdf") and p.extracted_text]


def _sans_modele(ligne) -> bool:
    """Une pièce propre à ce marché, dont l'acheteur n'a donné aucun fichier à remplir."""
    return ligne.group == "fournir" and ligne.canonical_type == "autre" and not ligne.trame_id


def _avec_les_annexes_du_reglement(db: Session, project_id: str, lignes: list) -> list:
    """« Cadre de réponse en annexe du RC à compléter » : la pièce se remplit, au lieu de se chercher au coffre-fort. L'attestation
    d'acceptation du dossier aussi : Synorix en prépare la page (`services/attestation_acceptation.py`)."""
    if not any(map(_sans_modele, lignes)):
        return lignes
    textes = [p.extracted_text for p in _reglements(db, project_id)]
    return [replace(l, group="completer") if _sans_modele(l) and (attestation_acceptation.demandee(l.label) or any(pages_en_annexe(l.label, t) for t in textes))
            else l for l in lignes]


def formulaire_en_annexe(db: Session, project_id: str, nom: str) -> Optional[tuple[ProjectDocument, range]]:
    """La pièce de l'acheteur dont une annexe est ce formulaire, et ses pages."""
    return next(((p, pages) for p in _reglements(db, project_id) if (pages := pages_en_annexe(nom, p.extracted_text))), None)


def dire_l_annexe(db: Session, project_id: str, lignes: list) -> list:
    """Les lignes à rendre à l'écran, où celles des formulaires que l'acheteur ne donne pas à part nomment la pièce qui les porte."""
    propres = [l for l in lignes if (l.document_group, l.document_type_required) == ("completer", "autre") and not l.template_project_doc_id]
    if propres:
        reglements = _reglements(db, project_id)
        for ligne in propres:
            porteuse = next((p for p in reglements if pages_en_annexe(ligne.details or "", p.extracted_text)), None)
            ligne.modele_annexe = porteuse and porteuse.file_name
    sans_trame = [l for l in lignes if l.document_type_required == TRAMES[VISITE] and not l.template_project_doc_id]
    if sans_trame and (piece := attestation_en_annexe(db, project_id)):
        for ligne in sans_trame:
            ligne.modele_annexe = piece.file_name
    return lignes


def _cahiers_de_l_acheteur(db: Session, project_id: str) -> list:
    """Le CCAP, les CCTP et le CCP du dossier : ceux que le règlement demande avec l'offre partent tels quels."""
    return (pieces_recues(db, project_id).filter(ProjectDocument.type.in_(TYPES)).order_by(ProjectDocument.id)
            .options(load_only(ProjectDocument.type, ProjectDocument.file_name, ProjectDocument.related_lots)).all())


def _pieces_du_type(db: Session, project_id: str, type_: str) -> list:
    return (pieces_recues(db, project_id).filter(ProjectDocument.type == type_).order_by(ProjectDocument.id)
            .options(load_only(ProjectDocument.type, ProjectDocument.file_name, ProjectDocument.related_lots)).all())


def _avec_leur_debut(db: Session, pieces: list) -> list[tuple]:
    """Ces pièces et les premiers caractères de leur texte, en une requête."""
    debuts = dict(db.query(ProjectDocument.id, func.substr(ProjectDocument.extracted_text, 1, DEBUT_LU))
                  .filter(ProjectDocument.id.in_([p.id for p in pieces])).all()) if pieces else {}
    return [(p, debuts.get(p.id)) for p in pieces]


def suivre_le_dossier(db: Session, project_id: str, org_id: str) -> None:
    """Le dossier vient de changer (autre lot ouvert, trame ajoutée, retirée ou retypée) : la liste déjà établie est refaite,
    choix et dépôts gardés. Pas encore établie, elle le sera à la fin de l'analyse. Jamais bloquant : le geste est déjà fait."""
    if db.query(ChecklistItem.id).filter(ChecklistItem.project_id == project_id).first() is None:
        return
    try:
        generate_checklist_from_db(db, project_id, org_id)
    except Exception as exc:        # « Actualiser » la refait
        db.rollback()
        logger.error("Liste des pièces non refaite après un changement du dossier, projet %s : %s", project_id, motif(exc))
