"""Un appel d'offres à plusieurs lots se répond lot par lot : chaque lot a son plan et son mémoire.

`projects.selected_lot` est le lot OUVERT, celui que montrent tous les écrans, pour toute l'entreprise. Il change dès que l'un ouvre
un autre lot, même pendant une rédaction ou une retouche. Un mémoire se cherche donc toujours par son lot, ici : cherché par le
seul appel d'offres, c'était parfois celui d'un autre lot."""
from typing import Annotated, Optional

from fastapi import HTTPException, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from models.memoire import MemoireTechnique
from models.project import Project
from services.critical_fields import champs_ranges

# Le lot que montrait l'écran d'où part la demande (vide : le dossier entier). Absent : le lot ouvert.
LotAffiche = Annotated[Optional[str], Query(alias="lot", max_length=50)]


def cle_du_lot(lot: Optional[str]) -> str:
    """« lot1 » ; vide pour le dossier entier (aucun lot choisi)."""
    return "" if not lot or lot == "all" else lot


CLE_DU_LOT_OUVERT = func.coalesce(func.nullif(Project.selected_lot, "all"), "")      # la même clé, dans une requête


def lot_de_la_demande(project, lot: Optional[str]) -> str:
    """La clé du lot où l'écran travaillait, à défaut du lot ouvert ; 404 pour un lot que cet appel d'offres n'a pas analysé."""
    ouvert = cle_du_lot(project.selected_lot)
    cle = ouvert if lot is None else cle_du_lot(lot)
    if cle != ouvert and champs_ranges(project.critical_fields, cle) is None:
        raise HTTPException(status_code=404, detail="Ce lot n’est pas dans cet appel d’offres.")
    return cle


def memoire_du_lot(db: Session, project, lot: Optional[str] = None, *, verrouille: bool = False) -> Optional[MemoireTechnique]:
    """Le mémoire du lot demandé, à défaut celui du lot ouvert."""
    requete = db.query(MemoireTechnique).filter(
        MemoireTechnique.project_id == project.id,
        MemoireTechnique.lot == cle_du_lot(project.selected_lot if lot is None else lot))
    return (requete.with_for_update() if verrouille else requete).first()


def exiger_lot_ouvert(project, lot: Optional[str]) -> None:
    """409 si l'écran d'où part la demande montrait un autre lot : il allait rédiger, ou emporter, le dossier de celui-ci."""
    if lot is not None and cle_du_lot(lot) != cle_du_lot(project.selected_lot):
        ouvert = project.selected_lot_name or "Tout le dossier"
        raise HTTPException(status_code=409, detail=(
            f"Un autre lot est maintenant ouvert sur cet appel d’offres : « {ouvert} ». Rechargez la page pour continuer."))


def nom_du_lot(project, lot: Optional[str]) -> Optional[str]:
    """Le nom sous lequel le client connaît ce lot ; None pour le dossier entier."""
    cle = cle_du_lot(lot)
    if cle == cle_du_lot(project.selected_lot):
        return project.selected_lot_name
    noms = {l.get("id"): l.get("user_label") or l.get("nom") for l in project.lots_detectes or [] if isinstance(l, dict)}
    return noms.get(cle) or cle.replace("lot", "Lot ") or None
