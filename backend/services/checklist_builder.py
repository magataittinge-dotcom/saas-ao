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
from typing import Optional

from sqlalchemy import or_, text
from sqlalchemy.orm import Query, Session, defer, load_only, make_transient

from models.checklist_item import ChecklistItem
from schemas.compliance import sans_note_regroupement
from models.compliance_item import ComplianceItem
from models.document import Document
from models.project import TYPE_DPGF, TYPES_GRILLES_DE_PRIX, Project, ProjectDocument
from services.ai.checklist_matcher import (
    _index_vault_by_type,
    _pick_best_vault_doc,
    _vault_doc_status,
)
from services.checklist_typology import PIECES, ChecklistLine, plan_checklist
from services.journaux import motif
from services.pieces_par_lot import TRAMES, decliner
from services.pieces_recues import pieces_recues
from services.vault_classifier import is_document_expired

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


def _vault_status(ctype: str, vault_by_type: dict) -> tuple[Optional[str], str]:
    """(linked_document_id, status) pour une pièce à fournir depuis le coffre."""
    candidates: list[Document] = []
    for t in _VAULT_TYPES_FOR.get(ctype, []):
        candidates += vault_by_type.get(t, [])
    best = _pick_best_vault_doc(candidates)   # B1 : valable > expirée, jamais supprimée
    if best is None:
        return None, "manquant"
    return str(best.id), _vault_doc_status(best, ctype)


def statut_du_depot(piece: ProjectDocument) -> str:
    """L'état de la ligne où ce formulaire rempli est déposé : « À relire » si son contrôle a relevé quelque chose, et tant que
    personne ne l'a relu."""
    return "warning" if piece.motif and not piece.relu else "present"


def _line_to_item(line: ChecklistLine, project_id: str, vault_by_type: dict, position: Optional[int]) -> ChecklistItem:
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
    base.update(source_kind="dce_template", status="manquant", template_project_doc_id=line.trame_id,
                document_type_required=TRAMES.get(line.canonical_type, line.canonical_type))
    return ChecklistItem(**base)


def lignes_du_dossier(db: Session, project_id: str) -> Query:
    """La liste des pièces du dossier ouvert (`DU_DOSSIER_OUVERT`), dans l'ordre du règlement : sans ordre, PostgreSQL renvoyait
    en fin de liste la ligne où l'on venait de déposer."""
    return (db.query(ChecklistItem).join(Project, Project.id == ChecklistItem.project_id)
            .filter(ChecklistItem.project_id == project_id, DU_DOSSIER_OUVERT)
            .order_by(ChecklistItem.rc_position.asc().nulls_last(), ChecklistItem.id))


def ligne_pour_un_tableau(db: Session, project_id: str) -> Optional[ChecklistItem]:
    """Où déposer un tableau de prix quand le dossier ouvert n'en demande pas (marché sans tableau de l'acheteur, devis libre) : sa
    ligne DPGF, ajoutée à la liste si elle n'y est pas. None : elle porte déjà un fichier. SANS valider."""
    lignes = lignes_du_dossier(db, project_id).filter(ChecklistItem.document_type_required == TYPE_DPGF).populate_existing().all()
    if lignes:
        return next((l for l in lignes if not l.completed_project_doc_id), None)
    groupe, libelle = PIECES["dpgf"]
    lot = db.query(Project.selected_lot).filter(Project.id == project_id).scalar()
    ligne = _line_to_item(ChecklistLine(None if lot in _DOSSIER_ENTIER else lot, groupe, "dpgf", libelle, "", None), project_id, {}, None)
    db.add(ligne)
    db.flush()
    return ligne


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
        status = _vault_doc_status(doc, line.document_type_required)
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
    pieces = pieces_recues(db, project_id).options(defer(ProjectDocument.extracted_text)).all()      # seuls les textes cités sont lus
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
    """Même pièce, même lot. Les pièces inconnues (« autre ») ne sont jamais fusionnées, ni les tableaux de prix d'un même
    lot : leur libellé les distingue."""
    type_ = item.document_type_required
    # une pièce enregistrée avant le 12/11/2026 porte encore la note de regroupement : même pièce que sans elle
    return (type_, item.lot, sans_note_regroupement(item.details) if type_ == "autre" or type_ in TYPES_GRILLES_DE_PRIX else None)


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
            item.linked_document_id, item.status = doc.id, _vault_doc_status(doc, item.document_type_required)
            item.depose_le, item.depose_par_id = ancienne.depose_le, ancienne.depose_par_id
    elif item.source_kind == "dce_template" and depose is not None:
        item.completed_project_doc_id, item.status = depose.id, statut_du_depot(depose)
        item.depose_le, item.depose_par_id = ancienne.depose_le, ancienne.depose_par_id
    if ancienne.status == "non_applicable":
        item.status = "non_applicable"


def _reprendre_la_liste(nouvelles: list, anciennes: list, docs_par_id: dict, remplis: dict, lot_ouvert: Optional[str]) -> list:
    """Chaque ligne reprend les choix et l'identifiant de celle qu'elle remplace : même pièce, même lot. L'écran ouvert avant
    (lecture lancée pendant l'analyse, autre onglet, collègue) agit ainsi toujours sur elle.

    Un formulaire déposé ne perd jamais sa ligne. La pièce est demandée pour un autre périmètre (commune, devenue propre à un
    lot, ou l'inverse) : il la suit, d'abord vers la même trame, puis vers le lot ouvert. Elle n'est plus demandée : l'ancienne
    ligne reste, jusqu'à ce qu'on le retire. Rend les lignes ainsi gardées."""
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
                _reprendre_les_choix(suivante, ancienne, docs_par_id, remplis)
                suivante.id = suivante.id or ancienne.id
                gardees.remove(ancienne)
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
    trames = _trames_de_l_acheteur(db, project_id)
    if not rows and not trames:
        logger.info("Checklist %s : aucune exigence candidature/offre en base", project_id)
        return 0

    plan = plan_checklist(rows)
    selected_lot, lots_detectes, analyses = db.query(
        Project.selected_lot, Project.lots_detectes, Project.critical_fields).filter(Project.id == project_id).one()
    lot_ouvert = None if selected_lot in _DOSSIER_ENTIER else selected_lot
    lignes = decliner(plan.lines, trames, lot_ouvert=lot_ouvert, lots_du_rc=[l["id"] for l in lots_detectes or [] if l.get("id")],
                      lots={lot_ouvert, *(analyses or {}), *(r.lot for r in rows)} - {None, "all", "_all", "_commun"})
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

    lecteurs = _lecteurs_rc(db, project_id, lignes)
    nouvelles = []
    for position, line in enumerate(lignes):
        item = _line_to_item(line, project_id, vault_by_type, position)
        item.source_article = _article_de(line, lecteurs)
        nouvelles.append(item)
    gardees = _reprendre_la_liste(nouvelles, anciennes, {d.id: d for d in coffre}, remplis, lot_ouvert)
    db.add_all(nouvelles + gardees)
    db.commit()

    logger.info("Checklist %s : %s (entrée=%d exigences)",
                project_id, plan.summary(), len(rows))
    return len(nouvelles) + len(gardees)


def _trames_de_l_acheteur(db: Session, project_id: str) -> dict[str, list]:
    """Les formulaires à remplir remis par l'acheteur, par pièce de la liste."""
    par_type: dict[str, list] = {}
    for trame in (pieces_recues(db, project_id).filter(ProjectDocument.type.in_(TRAMES.values())).order_by(ProjectDocument.id)
                  .options(load_only(ProjectDocument.type, ProjectDocument.file_name, ProjectDocument.related_lots))):
        par_type.setdefault(trame.type, []).append(trame)
    return {piece: par_type[type_] for piece, type_ in TRAMES.items() if type_ in par_type}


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
