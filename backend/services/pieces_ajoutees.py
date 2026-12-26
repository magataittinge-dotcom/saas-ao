"""Les pièces que le client ajoute lui-même à la liste : l'analyse ne les a pas relevées, ou il veut les joindre de plus.

Une ligne comme les autres : elle attend son fichier (déposé pour cet AO, ou pris au coffre-fort), se compte et part dans l'archive,
du côté choisi. Rien ne la demande dans le dossier : une nouvelle lecture la garde, et elle seule se retire de la liste."""
from __future__ import annotations

import logging
from typing import Optional

from sqlalchemy.orm import Session

from models.checklist_item import ChecklistItem
from models.project import Project
from services.checklist_builder import lot_du_dossier_ouvert, une_seule_generation
from services.checklist_typology import AJOUTEES
from services.file_storage import FileStorage
from services.journaux import motif

logger = logging.getLogger(__name__)

NOM_MAX = 200
PAR_AO = 40


class AjoutRefuse(ValueError):
    """Pourquoi la pièce ne s'ajoute pas, dit au client."""


def ajouter(db: Session, project: Project, *, nom: str, dossier: str, du_coffre: bool) -> ChecklistItem:
    """Une ligne de plus, à la fin de la liste du lot ouvert."""
    project_id = project.id
    une_seule_generation(db, project_id)
    types = [t for t, in db.query(ChecklistItem.document_type_required).filter(ChecklistItem.project_id == project_id)]
    if not types:           # sa première ligne tiendrait lieu de liste : celle du dossier ne s'établirait plus
        raise AjoutRefuse("La liste des pièces s’établit à la fin de l’analyse du dossier : ajoutez la vôtre ensuite.")
    if sum(t in AJOUTEES.values() for t in types) >= PAR_AO:
        raise AjoutRefuse(f"Vous avez déjà ajouté {PAR_AO} pièces à ce dossier : retirez-en une avant d’en ajouter une autre.")
    ligne = ChecklistItem(project_id=project_id, document_type_required=AJOUTEES[dossier], details=nom, status="manquant",
                          lot=lot_du_dossier_ouvert(db, project_id), document_group="fournir" if du_coffre else "completer",
                          source_kind="vault" if du_coffre else "dce_template")
    db.add(ligne)
    db.commit()
    return ligne


def retirer(db: Session, project_id: str, ligne_id: str) -> Optional[bool]:
    """Retire la ligne, avec le fichier déposé pour elle ; une pièce du coffre-fort y reste. None : elle n'y est plus ; False : le
    dossier la demande, elle ne se retire pas."""
    une_seule_generation(db, project_id)
    ligne = db.query(ChecklistItem).filter(ChecklistItem.id == ligne_id, ChecklistItem.project_id == project_id).populate_existing().first()
    if ligne is None:
        return None
    if ligne.document_type_required not in AJOUTEES.values():
        return False
    fichier = ligne.completed_project_doc
    adresse = fichier.file_url if fichier else None
    db.delete(ligne)
    db.flush()
    if fichier:
        db.delete(fichier)
    db.commit()
    if adresse:             # APRÈS la ligne : effacé avant, un refus de la base laissait une pièce sans son fichier
        try:
            FileStorage().delete_local(adresse)
        except OSError as exc:      # il partira avec le dossier de l'AO
            logger.warning("Fichier d'une pièce ajoutée resté sur le disque : %s", motif(exc))
    return True
