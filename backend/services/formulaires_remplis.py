"""Un formulaire rempli (DC1, acte d'engagement, tableau de prix) déposé sur une ligne de la liste des pièces.

Une ligne porte un fichier et un seul : le dernier déposé remplace le précédent, qui est effacé (le ZIP emportait les deux). Ce que
le contrôle a relevé suit le fichier (`ProjectDocument.controle`), jamais la ligne, réécrite à chaque « Actualiser » : `motif` dit
pourquoi il est « À relire », `tableau` est le rapport d'un tableau de prix, `relu` dit que la personne l'a relu elle-même.
Pour le retirer : `DELETE …/documents/{id}`."""
import logging
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session

from models.checklist_item import ChecklistItem
from models.project import PROJECT_DOC_TYPES, TYPES_GRILLES_DE_PRIX, Project, ProjectDocument, types_portant
from services import autre_marche, dpgf_checker, extraction_processus, formulaires_preremplis, montant_offre
from services.cahiers_acheteur import CAHIER
from services.checklist_builder import ligne_pour_un_tableau, statut_du_depot, une_seule_generation
from services.checklist_typology import AJOUTEES
from services.controle_formulaire import MOTIF_AUTRE_NOM, controle_formulaire_rempli, motif_encore_a_remplir
from services.document_processor import EXTENSIONS_TEXTE
from services.file_storage import FileStorage
from services.journaux import motif as cause
from services.pieces_recues import pieces_recues

logger = logging.getLogger(__name__)

_PAGES_LUES = 30
_ATTENTE_S = 30         # d'un processus de lecture libre : un « À relire » de trop reste sur la ligne, l'attente non
_REMARQUES = 3          # écrites sur la ligne ; le rapport les garde toutes
_PIECES_QUI_NOMMENT = (*types_portant("rc"), *types_portant("ccap"), montant_offre.ACTE)
_TABLEAUX = (".xlsx", ".xlsm", ".xls", ".ods", ".pdf", ".docx", ".doc", ".odt", ".rtf")


def type_de(ligne: ChecklistItem) -> str:
    """Le type du fichier est celui de la ligne : la trame peut venir d'ailleurs que du dossier (DC1 du ministère)."""
    return ligne.document_type_required if ligne.document_type_required in PROJECT_DOC_TYPES else "autre"


def _reprend(texte: str, trame: str) -> bool:
    """Le fichier déposé est le modèle de l'acheteur, complété : il en garde les phrases."""
    phrases = {ligne.strip() for ligne in trame.splitlines() if len(ligne.strip()) >= 20}
    return len(phrases) >= 5 and len(phrases & {ligne.strip() for ligne in texte.splitlines()}) >= 0.8 * len(phrases)


def controler(chemin: Path, type_: str, *, raison_sociale: str, siret: Optional[str], trame: str = "",
              modele: Optional[Path] = None, marche: Optional[autre_marche.Marche] = None) -> Optional[dict]:
    """Ce que la lecture du fichier relève ; None : rien à dire. Le texte lu n'est jamais conservé. Longue (jusqu'à trente
    pages) : à appeler dans un fil, sans transaction ouverte. Un fichier illisible se dépose quand même. `trame` : le texte du modèle vierge ;
    `modele` : le fichier vierge de l'acheteur ; `marche` : ce qui distingue ce dossier d'un autre (`marche_de`)."""
    releve: dict = {}
    if type_ not in (CAHIER, *AJOUTEES.values()) and chemin.suffix.lower() in (".pdf", *EXTENSIONS_TEXTE):      # l'un ne nomme que l'acheteur, l'autre est ce qu'on veut
        try:
            texte = "\n".join(extraction_processus.pages_du_fichier(chemin, chemin.name, _PAGES_LUES, _ATTENTE_S))
        except Exception as exc:        # délai, mémoire, serveur occupé : jamais relu dans l'API
            logger.warning("Lecture d'un formulaire rempli impossible : %s", cause(exc))
            texte = None
        releve["motif"] = (controle_formulaire_rempli(texte, raison_sociale=raison_sociale, siret=siret, trame=trame, connu=type_ != "autre")
                           or (autre_marche.motif(texte, type_, marche, trame=trame if type_ == montant_offre.ACTE else "") if marche else None)
                           or motif_encore_a_remplir(*formulaires_preremplis.ce_qui_reste(chemin, type_, modele)))
        if type_ == montant_offre.ACTE:
            releve["montants"] = montant_offre.lire(texte, trame)
    if type_ in TYPES_GRILLES_DE_PRIX and chemin.suffix.lower() in _TABLEAUX:
        tableau = releve["tableau"] = dpgf_checker.check_dpgf(chemin, _ATTENTE_S, modele)
        # Des prix y sont écrits, ou le bordereau décrit chaque prix en toutes phrases, sans tableau : il n'a souvent aucune case où se nommer.
        if tableau["nb_lignes_remplies"] or releve.get("motif") == MOTIF_AUTRE_NOM and _reprend(texte, trame):
            releve.pop("motif", None)
        if not tableau["valid"]:
            releve["motif"] = " · ".join(tableau["warnings"][:_REMARQUES])
    return {cle: valeur for cle, valeur in releve.items() if valeur} or None


def marche_de(db: Session, project_id: str) -> autre_marche.Marche:
    """L'acheteur, le lot ouvert et les mots qu'écrivent les pièces administratives reçues."""
    project = db.get(Project, project_id)
    textes = pieces_recues(db, project_id, ProjectDocument.extracted_text).filter(ProjectDocument.type.in_(_PIECES_QUI_NOMMENT))
    return autre_marche.Marche((project.maitre_ouvrage or "").strip(), (project.selected_lot or "").removeprefix("lot"), autre_marche.mots_de(t for (t,) in textes))


def deposer(db: Session, project_id: str, ligne_id: Optional[str], user, *, url: str, nom: str, taille: int,
            controle: Optional[dict]) -> Optional[ChecklistItem]:
    """Pose le fichier sur sa ligne et efface celui qu'il remplace, d'un seul tenant. Sans `ligne_id`, un tableau de prix que le
    dossier ne demande pas : il ne remplace rien. None : la ligne n'est plus dans la liste, ou ce tableau y est déjà.

    La liste peut être refaite pendant que le fichier se lit : la ligne est relue sous le verrou des générations, que deux
    dépôts simultanés prennent aussi l'un après l'autre."""
    une_seule_generation(db, project_id)
    lignes = db.query(ChecklistItem).filter(ChecklistItem.project_id == project_id).populate_existing()
    ligne = lignes.filter(ChecklistItem.id == ligne_id).first() if ligne_id else ligne_pour_un_tableau(db, project_id)
    if ligne is None:
        return None
    piece = ProjectDocument(project_id=project_id, type=type_de(ligne), file_url=url, file_name=nom, file_size=taille,
                            is_user_completed=True, controle=controle)
    db.add(piece)
    db.flush()          # l'identifiant de la pièce
    remplacee = ligne.completed_project_doc
    ancien_fichier = remplacee.file_url if remplacee else None
    concernees = lignes.filter(ChecklistItem.completed_project_doc_id == remplacee.id).all() if remplacee else [ligne]
    for l in concernees:
        if remplacee:
            l.effacer_depot()       # la signature confirmée était celle de l'ancien fichier
        l.completed_project_doc_id = piece.id
        l.status = statut_du_depot(piece)
        l.marquer_depose(user)
    db.flush()
    if remplacee:
        db.delete(remplacee)
    db.commit()
    if ancien_fichier:              # APRÈS la ligne : effacé avant, un refus de la base laissait une pièce sans son fichier
        try:
            FileStorage().delete_local(ancien_fichier)
        except OSError as exc:      # il partira avec le dossier de l'AO
            logger.warning("Fichier d'un formulaire remplacé resté sur le disque : %s", cause(exc))
    return ligne


def marquer_relu(db: Session, project_id: str, piece_id: str, relu: bool) -> bool:
    """« Je l'ai relu », ou l'inverse. C'est le fichier qui est relu, pas la ligne : celui qui le remplace se relit à son tour, et
    « Actualiser » n'y change rien. False : ce fichier n'est plus dans l'AO (un collègue l'a remplacé ou retiré)."""
    une_seule_generation(db, project_id)
    piece = db.query(ProjectDocument).filter(
        ProjectDocument.id == piece_id, ProjectDocument.project_id == project_id,
        ProjectDocument.is_user_completed.is_(True)).populate_existing().first()
    if piece is None:
        return False
    if piece.motif:
        piece.controle = {**piece.controle, "relu": relu}
        for ligne in db.query(ChecklistItem).filter(ChecklistItem.project_id == project_id,
                                                    ChecklistItem.completed_project_doc_id == piece.id).populate_existing():
            if ligne.status != "non_applicable":
                ligne.status = statut_du_depot(piece)
    db.commit()
    return True
