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

Rejouable à volonté : POST /checklist/regenerate ou fin d'analyse.
"""
import logging
from typing import Optional

from sqlalchemy import or_, text
from sqlalchemy.orm import Session, load_only, make_transient

from models.checklist_item import ChecklistItem
from schemas.compliance import sans_note_regroupement
from models.compliance_item import ComplianceItem
from models.document import Document
from models.project import ProjectDocument
from services.ai.checklist_matcher import (
    _index_vault_by_type,
    _pick_best_vault_doc,
    _vault_doc_status,
)
from services.checklist_typology import ChecklistLine, plan_checklist
from services.pieces_recues import pieces_recues
from services.vault_classifier import is_document_expired

logger = logging.getLogger(__name__)

_CHECKLIST_CATEGORIES = ("candidature", "offre")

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


# Formulaire à compléter / workflow → type de template DCE (ProjectDocument).
_TEMPLATE_TYPE_FOR: dict[str, str] = {
    "dc1": "dc1_template", "dc2": "dc2_template",
    "acte_engagement": "acte_engagement_template",
    "attestation_visite": "attestation_visite_template",
    "dpgf": "dpgf_template", "bpu": "bpu_template", "dqe": "dqe_template",
}


def _vault_status(ctype: str, vault_by_type: dict) -> tuple[Optional[str], str]:
    """(linked_document_id, status) pour une pièce à fournir depuis le coffre."""
    candidates: list[Document] = []
    for t in _VAULT_TYPES_FOR.get(ctype, []):
        candidates += vault_by_type.get(t, [])
    best = _pick_best_vault_doc(candidates)   # B1 : valable > expirée, jamais supprimée
    if best is None:
        return None, "manquant"
    return str(best.id), _vault_doc_status(best)


def statut_du_depot(piece: ProjectDocument) -> str:
    """L'état de la ligne où ce formulaire rempli est déposé : « À relire » si son contrôle a relevé quelque chose, et tant que
    personne ne l'a relu."""
    return "warning" if piece.motif and not piece.relu else "present"


def _piece_du_lot(pieces: list, lot: Optional[str]):
    """B2 §7 n°3 — la trame du BON lot, d'après le
    rattachement des pièces aux lots (related_lots ; numéros comparés avec
    document_tagger._normalize_lot_num). Sans lot, ou une seule pièce : celle-ci.
    Sinon celle du lot, à défaut l'unique pièce commune (« all » ou non
    rattachée) ; plusieurs pièces et aucune pour ce lot → None : jamais la
    trame d'un autre lot."""
    from services.document_tagger import _normalize_lot_num
    if not pieces:
        return None
    if not lot or lot in ("all", "_commun") or len(pieces) == 1:
        return pieces[0]
    cible = _normalize_lot_num(lot)
    du_lot = [p for p in pieces
              if any(_normalize_lot_num(t) == cible for t in (p.related_lots or []) if t not in ("all", "info"))]
    if du_lot:
        return du_lot[0]
    communes = [p for p in pieces if not p.related_lots or "all" in p.related_lots]
    return communes[0] if len(communes) == 1 else None


def _trame_du_lot(project_id: str, db: Session, template_type: str, lot: Optional[str] = None) -> Optional[str]:
    """La trame remise par l'acheteur, pour le lot de la ligne (ou le lot sélectionné)."""
    trames = (pieces_recues(db, project_id).options(load_only(ProjectDocument.id, ProjectDocument.related_lots))
              .filter(ProjectDocument.type == template_type).all())
    trame = _piece_du_lot(trames, lot)
    return trame.id if trame else None


def _line_to_item(line: ChecklistLine, project_id: str, db: Session,
                  vault_by_type: dict, position: int,
                  selected_lot: Optional[str] = None) -> ChecklistItem:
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
        lot=line.scope,
        document_group=line.group,
    )

    if line.group == "synorix":
        # Jalon : produit par Synorix à l'étape Rédiger — jamais un upload. Le nom seul : l'écran dit déjà « À l'étape Rédiger ».
        base.update(source_kind="vault", status="non_applicable", details=line.label[:490])
        return ChecklistItem(**base)

    if line.group == "fournir":
        linked, status = _vault_status(line.canonical_type, vault_by_type)
        base.update(source_kind="vault", linked_document_id=linked, status=status)
        return ChecklistItem(**base)

    # completer / workflow : à remplir. Le formulaire déposé, lui, vient de la ligne remplacée (_reprendre_les_choix).
    base.update(source_kind="dce_template", status="manquant")
    tt = _TEMPLATE_TYPE_FOR.get(line.canonical_type)
    if tt:
        base.update(document_type_required=tt,
                    template_project_doc_id=_trame_du_lot(project_id, db, tt, line.scope or selected_lot))
    return ChecklistItem(**base)


def recaler_lignes_coffre(lines, docs_by_id: dict) -> int:
    """B1 — recale les pièces du coffre liées sur l'état du document AUJOURD'HUI.

    Le statut d'une ligne est figé quand elle est générée ou liée : une
    attestation qui expire ensuite, ou un document retiré du coffre, restait
    « Conforme » à l'écran alors que le ZIP l'écarte. Ne touche ni une ligne
    « non applicable », ni un formulaire du DCE ; ne change jamais le document
    lié (le choix reste celui de la génération ou de l'utilisateur) ; un
    document absent de ``docs_by_id`` (retiré du coffre, ou d'une autre org)
    n'est plus lié. Modifie les lignes en mémoire, sans commit ; retourne le
    nombre de lignes modifiées.

    ``docs_by_id`` : documents de l'org du projet, NON supprimés, par id."""
    changed = 0
    for line in lines:
        if (line.source_kind != "vault" or not line.linked_document_id
                or line.status == "non_applicable"):
            continue
        doc = docs_by_id.get(line.linked_document_id)
        if doc is None:
            line.linked_document_id = None
            line.status = "manquant"
            changed += 1
            continue
        status = _vault_doc_status(doc)
        if line.status != status:
            line.status = status
            changed += 1
    return changed


def sync_vault_lines(db: Session, project_id: str, org_id: str) -> int:
    """Recalage (voir ``recaler_lignes_coffre``) appelé à la lecture de la
    checklist et du score. Idempotent : n'écrit que ce qui change."""
    lines = (
        db.query(ChecklistItem)
        .filter(ChecklistItem.project_id == project_id,
                ChecklistItem.source_kind == "vault",
                ChecklistItem.linked_document_id.isnot(None),
                ChecklistItem.status != "non_applicable")
        .all()
    )
    if not lines:
        return 0
    docs = {
        d.id: d for d in db.query(Document).filter(
            Document.id.in_({l.linked_document_id for l in lines}),
            Document.organization_id == org_id,
            Document.deleted_at.is_(None),
        ).all()
    }
    changed = recaler_lignes_coffre(lines, docs)
    if changed:
        db.commit()
        logger.info("Checklist %s : %d pièce(s) du coffre recalée(s) sur leur état du jour",
                    project_id, changed)
    return changed


def sync_vault_lines_safe(db: Session, project_id: str, org_id: str) -> None:
    """Lecture d'abord : un échec du recalage ne casse jamais l'affichage."""
    try:
        sync_vault_lines(db, project_id, org_id)
    except Exception:
        logger.exception("Recalage des pièces du coffre impossible (%s)", project_id)
        db.rollback()


def _lecteurs_rc(db: Session, project_id: str, lignes) -> dict:
    """Un lecteur par document cité par les lignes (texte lu une fois) : id de la pièce → LecteurRc."""
    from services.ancres_projet import trouver_piece
    from services.rc_article import LecteurRc
    citees = {l.source_document for l in lignes if l.source_excerpt and l.source_document}
    if not citees:
        return {}
    pieces = pieces_recues(db, project_id).all()
    lecteurs: dict = {}
    for nom in citees:
        piece = trouver_piece(nom, pieces)
        if piece is not None and piece.extracted_text:
            lecteurs.setdefault(piece.id, (piece, LecteurRc(piece.extracted_text)))
    return {"pieces": [p for p, _ in lecteurs.values()], "lecteurs": {i: l for i, (_, l) in lecteurs.items()}}


def _article_de(line, lecteurs: dict) -> Optional[str]:
    """Article qui précède l'extrait dans le document cité ; None si rien n'est lu (jamais deviné)."""
    if not lecteurs or not line.source_excerpt or not line.source_document:
        return None
    from services.ancres_projet import trouver_piece
    piece = trouver_piece(line.source_document, lecteurs["pieces"])
    lecteur = lecteurs["lecteurs"].get(piece.id) if piece is not None else None
    return lecteur.article_avant(line.source_excerpt) if lecteur else None


def _cle_ligne(item) -> tuple:
    """Même pièce, même lot. Les pièces inconnues (« autre ») ne sont jamais
    fusionnées : leur libellé les distingue."""
    type_ = item.document_type_required
    # une pièce enregistrée avant le 12/11/2026 porte encore la note de regroupement : même pièce que sans elle
    return (type_, item.lot, sans_note_regroupement(item.details) if type_ == "autre" else None)


def _reprendre_les_choix(item, ancienne: ChecklistItem, docs_par_id: dict, remplis: dict) -> None:
    """B2 §7 n°2 — la ligne régénérée reprend les choix de celle qu'elle remplace :
    pièce choisie au coffre (tant qu'elle n'est ni supprimée ni expirée — sinon
    le choix automatique B1 s'applique), formulaire déposé avec son état,
    confirmation de signature, « Non concerné »."""
    item.signature_confirmed = bool(ancienne.signature_confirmed)
    depose = remplis.get(ancienne.completed_project_doc_id)
    if item.source_kind == "vault" and item.document_group != "synorix":
        doc = docs_par_id.get(ancienne.linked_document_id)
        if doc is not None and not is_document_expired(doc):   # le choix repris garde son dépôt
            item.linked_document_id, item.status = doc.id, _vault_doc_status(doc)
            item.depose_le, item.depose_par_id = ancienne.depose_le, ancienne.depose_par_id
    elif item.source_kind == "dce_template" and depose is not None:
        item.completed_project_doc_id, item.status = depose.id, statut_du_depot(depose)
        item.depose_le, item.depose_par_id = ancienne.depose_le, ancienne.depose_par_id
    if ancienne.status == "non_applicable":
        item.status = "non_applicable"


def _reprendre_la_liste(nouvelles: list, anciennes: list, docs_par_id: dict, remplis: dict) -> list:
    """Chaque ligne reprend les choix et l'identifiant de celle qu'elle remplace : même pièce, même lot. L'écran ouvert avant
    (lecture lancée pendant l'analyse, autre onglet, collègue) agit ainsi toujours sur elle.

    Un formulaire déposé ne perd jamais sa ligne. La pièce est demandée pour un autre périmètre (commune, devenue propre à un
    lot, ou l'inverse) : il la suit. Elle n'est plus demandée : l'ancienne ligne reste, jusqu'à ce qu'on le retire. Rend les
    lignes ainsi gardées."""
    # à pièce et lot égaux, celle qui porte un dépôt passe devant (listes écrites deux fois, avant le verrou)
    choix = {_cle_ligne(a): a for a in sorted(anciennes, key=lambda a: bool(a.completed_project_doc_id))}
    restantes = dict(choix)
    for ligne in nouvelles:
        cle = _cle_ligne(ligne)
        if cle not in choix:
            continue
        _reprendre_les_choix(ligne, choix[cle], docs_par_id, remplis)
        if restantes.pop(cle, None):    # une seule fois : deux pièces « autre » de même libellé restent deux lignes
            ligne.id = choix[cle].id
    gardees = []
    for ancienne in restantes.values():
        if ancienne.completed_project_doc_id not in remplis:
            continue
        suivante = next((n for n in nouvelles if n.document_type_required == ancienne.document_type_required
                         and not n.completed_project_doc_id and None in (n.lot, ancienne.lot)), None)
        if suivante is None:
            make_transient(ancienne)    # elle vient d'être effacée : réécrite telle quelle
            gardees.append(ancienne)
        else:
            _reprendre_les_choix(suivante, ancienne, docs_par_id, remplis)
            suivante.id = suivante.id or ancienne.id
    return gardees


def une_seule_generation(db: Session, project_id: str) -> None:
    """Une génération à la fois par projet. Deux générations simultanées (deux écrans ouverts, un double clic sur
    « Actualiser ») effaçaient la même liste, puis écrivaient chacune la leur : toutes les pièces étaient demandées deux
    fois. Verrou rendu avec la transaction ; sans effet hors PostgreSQL, comme ``quota.advisory_org_lock``."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"checklist:{project_id}"})


def lacher_les_pieces(db: Session, project_id: str, ids: set[str]) -> bool:
    """Ces pièces du dossier vont être supprimées : les lignes qui les désignent (trame à remplir, formulaire rempli) les
    lâchent, sinon la base refuse de les effacer. Un formulaire rempli qui disparaît redevient à fournir. Vrai si une ligne
    était concernée : la liste est ensuite à refaire, pour prendre l'autre version de la trame s'il en reste une.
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
    db.flush()
    return bool(lignes)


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
                ComplianceItem.category.in_(_CHECKLIST_CATEGORIES))
        .order_by(ComplianceItem.created_at)
        .all()
    )
    if not rows:
        logger.info("Checklist %s : aucune exigence candidature/offre en base", project_id)
        return 0

    plan = plan_checklist(rows)
    # B1 — un document supprimé du coffre n'est jamais candidat.
    coffre = db.query(Document).filter(Document.organization_id == org_id,
                                       Document.deleted_at.is_(None)).all()
    vault_by_type = _index_vault_by_type(coffre)

    # B2 §7 n°2 — « Actualiser » garde les choix : les lignes sont lues, détachées, puis remplacées d'un seul tenant.
    anciennes = db.query(ChecklistItem).filter(ChecklistItem.project_id == project_id).populate_existing().all()
    remplis = {p.id: p for p in db.query(ProjectDocument).options(load_only(ProjectDocument.id, ProjectDocument.controle)).filter(
        ProjectDocument.project_id == project_id, ProjectDocument.is_user_completed.is_(True))}
    for ancienne in anciennes:
        db.expunge(ancienne)
    db.query(ChecklistItem).filter(ChecklistItem.project_id == project_id).delete(
        synchronize_session=False)

    from models.project import Project
    selected_lot = db.query(Project.selected_lot).filter(Project.id == project_id).scalar()
    lecteurs = _lecteurs_rc(db, project_id, plan.lines)
    nouvelles = []
    for position, line in enumerate(plan.lines):
        item = _line_to_item(line, project_id, db, vault_by_type, position, selected_lot)
        item.source_article = _article_de(line, lecteurs)
        nouvelles.append(item)
    gardees = _reprendre_la_liste(nouvelles, anciennes, {d.id: d for d in coffre}, remplis)
    db.add_all(nouvelles + gardees)
    db.commit()

    logger.info("Checklist %s : %s (entrée=%d exigences)",
                project_id, plan.summary(), len(rows))
    return len(nouvelles) + len(gardees)
