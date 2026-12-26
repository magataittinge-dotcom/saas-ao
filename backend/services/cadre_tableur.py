"""Le cadre de réponse que l'acheteur donne dans un tableur : sa ligne dans la liste des pièces, et ce que le mémoire y répond.

En Word, le cadre EST le mémoire (`cadre_acheteur`). En tableur, il se remet à côté, avec un renvoi par question. Avant la rédaction, sa
ligne est un jalon, comme le mémoire (« À l'étape Rédiger ») ; ensuite, elle est prête si chaque question a sa réponse, sinon à
compléter. Le fichier rempli n'est pas gardé : il se refait à chaque téléchargement, avec les pages du mémoire remis. L'entreprise peut
toujours déposer le sien. Le remplissage, sans base, est dans `cadre_excel`."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from sqlalchemy.orm import Session

from models.checklist_item import ChecklistItem
from models.project import TYPE_ADDITIF, TYPE_CADRE, ProjectDocument, types_portant
from services import cadre_acheteur, cadre_excel
from services.cadre_rempli import CadreIllisible, CadreInadapte
from services.lots_suivis import memoire_du_lot, nom_du_lot
from services.pieces_recues import pieces_recues


@dataclass(frozen=True)
class CadreTableur:
    """Le cadre d'une ligne, lu en base : le reste se fait sans elle."""
    chemin: Path
    libelles: dict[str, str]        # le titre de chaque chapitre dans ce fichier, par son identifiant dans le plan
    lot: Optional[str]

    def verifier(self, contenu: dict[str, Any]) -> tuple[int, list[str]]:
        return cadre_excel.verifier(self.chemin.read_bytes(), contenu, libelles=self.libelles, lot=self.lot)

    def remplir(self, contenu: dict[str, Any], **parametres: Any) -> bytes:
        return cadre_excel.remplir(self.chemin.read_bytes(), contenu, libelles=self.libelles, lot=self.lot, **parametres)


def du_dossier(db: Session, project, piece_id: Optional[str]) -> Optional[CadreTableur]:
    """None : l'entreprise le remplit elle-même. Autre format, fichier absent, renvois refusés ou que l'acheteur ne prévoit pas."""
    piece = pieces_recues(db, project.id).filter(ProjectDocument.id == piece_id, ProjectDocument.type == TYPE_CADRE).first()
    if piece is None or not (piece.file_name or "").lower().endswith(cadre_excel.EXTENSIONS):
        return None
    chemin = cadre_acheteur.chemin_du_fichier(piece)
    if chemin is None or not cadre_excel.renvois_admis(piece.extracted_text):
        return None
    reglement = pieces_recues(db, project.id, ProjectDocument.extracted_text).filter(ProjectDocument.type.in_((*types_portant("rc"), TYPE_ADDITIF)))
    if not cadre_excel.renvois_admis(piece.extracted_text, *(texte for (texte,) in reglement)):
        return None
    return CadreTableur(chemin, cadre_acheteur.libelles_du_cadre(piece), nom_du_lot(project, project.selected_lot))


def recaler(db: Session, project, lignes: Iterable[ChecklistItem]) -> None:
    """Le groupe et l'état d'aujourd'hui de chaque ligne de cadre où rien n'est déposé, en mémoire. « Non concerné » reste dit."""
    concernees = [l for l in lignes if l.document_type_required == TYPE_CADRE and not l.completed_project_doc_id
                  and (l.status != "non_applicable" or l.document_group == "synorix")]
    memoire = memoire_du_lot(db, project) if concernees else None
    for ligne in concernees:
        ligne.document_group, ligne.status, ligne.cadre = _etat(du_dossier(db, project, ligne.template_project_doc_id), memoire)


def _etat(cadre: Optional[CadreTableur], memoire) -> tuple[str, str, Optional[dict]]:
    """(groupe, statut, ce que le mémoire y remplit)."""
    if cadre is None:
        return "completer", "manquant", None
    if memoire is None:
        return "synorix", "non_applicable", None
    try:
        remplies, restantes = cadre.verifier(memoire.content_json or {})
    except (CadreIllisible, CadreInadapte):
        return "completer", "manquant", None
    return "completer", "manquant" if restantes else "present", {"remplies": remplies, "restantes": restantes}
