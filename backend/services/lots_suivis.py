"""Un appel d'offres à plusieurs lots se répond lot par lot : chaque lot a son plan, son mémoire et son avancée.

`projects.selected_lot` est le lot OUVERT, celui que montrent tous les écrans, pour toute l'entreprise. Il change dès que l'un ouvre
un autre lot, même pendant une rédaction ou une retouche.

- Un mémoire se cherche toujours par son lot, ici : cherché par le seul appel d'offres, c'était parfois celui d'un autre lot.
- `current_step` et `completed_steps` sont l'avancée du lot ouvert. Celle des autres est rangée dans `projects.lots_suivis` :
  {"lot1": {"nom": "Lot 1 — Gros œuvre", "etape": 6, "faites": ["3", "4", "5"]}}. `ouvrir` échange les deux, `avancer` écrit au bon
  endroit.
- Une analyse ou une rédaction n'est en cours, ou en échec, que pour ses lots (`activite_lots`) : on ouvre un autre lot pendant ce
  temps, et l'on y travaille.

Qui écrit une étape ou ouvre un lot tient la ligne de l'appel d'offres (FOR UPDATE)."""
import re
from typing import Annotated, Iterable, Optional

from fastapi import HTTPException, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from models.memoire import MemoireTechnique
from models.project import STATUTS_OUVERTS, Project
from services.activite_ao import ANALYSE, REDACTION
from services.critical_fields import CLE_DOSSIER, champs_ranges
from services.texte_libre import abreger

# Le lot que montrait l'écran d'où part la demande (vide : le dossier entier). Absent : le lot ouvert.
LotAffiche = Annotated[Optional[str], Query(alias="lot", max_length=50)]

DECIDER = 3                     # la première étape d'un lot ; avant elle, on dépose le dossier (1) et l'on choisit ses lots (2)


def cle_du_lot(lot: Optional[str]) -> str:
    """« lot1 » ; vide pour le dossier entier (aucun lot choisi)."""
    return "" if not lot or lot == "all" else lot


CLE_DU_LOT_OUVERT = func.coalesce(func.nullif(Project.selected_lot, "all"), "")      # la même clé, dans une requête


def lot_de_la_demande(project, lot: Optional[str]) -> str:
    """La clé du lot où l'écran travaillait, à défaut du lot ouvert ; 404 pour un lot que cet appel d'offres n'a pas analysé."""
    ouvert = cle_du_lot(project.selected_lot)
    cle = ouvert if lot is None else cle_du_lot(lot)
    if cle != ouvert and _rangee(project, cle) is None:
        raise HTTPException(status_code=404, detail="Ce lot n’est pas dans cet appel d’offres.")
    return cle


def memoire_du_lot(db: Session, project, lot: Optional[str] = None, *, verrouille: bool = False) -> Optional[MemoireTechnique]:
    """Le mémoire du lot demandé, à défaut celui du lot ouvert."""
    requete = db.query(MemoireTechnique).filter(
        MemoireTechnique.project_id == project.id,
        MemoireTechnique.lot == cle_du_lot(project.selected_lot if lot is None else lot))
    return (requete.with_for_update() if verrouille else requete).first()


def variables_du_memoire(db: Session, project) -> Optional[dict]:
    """Les choix rangés avec le mémoire du lot ouvert, sans charger ses parties. None : pas encore de mémoire."""
    return db.query(MemoireTechnique.variables).filter(
        MemoireTechnique.project_id == project.id, MemoireTechnique.lot == cle_du_lot(project.selected_lot)).scalar()


def exiger_lot_ouvert(project, lot: Optional[str]) -> None:
    """409 si l'écran d'où part la demande montrait un autre lot : il allait rédiger, ou emporter, le dossier de celui-ci."""
    if lot is not None and cle_du_lot(lot) != cle_du_lot(project.selected_lot):
        ouvert = project.selected_lot_name or "Tout le dossier"
        raise HTTPException(status_code=409, detail=(
            f"Un autre lot est maintenant ouvert sur cet appel d’offres : « {ouvert} ». Rechargez la page pour continuer."))


def nom_du_lot(project, lot: Optional[str], donne: Optional[str] = None) -> Optional[str]:
    """Le nom sous lequel le client connaît ce lot ; None pour le dossier entier. `donne` : celui qu'il vient d'écrire pour un lot
    ajouté à la main, que le dossier ne nomme pas."""
    cle = cle_du_lot(lot)
    lu = next((l for l in project.lots_detectes or [] if isinstance(l, dict) and l.get("id") == cle), {})
    if donne and not lu:
        return abreger(donne, 255)
    if cle == cle_du_lot(project.selected_lot) and project.selected_lot_name:
        return project.selected_lot_name
    range_ = (project.lots_suivis or {}).get(cle) or {}
    return lu.get("user_label") or range_.get("nom") or lu.get("nom") or cle.replace("lot", "Lot ") or None


def renommer(project, lot: str, nom: str) -> bool:
    """Le nom que le client donne à un lot, partout où il est gardé. False si cet appel d'offres n'a pas ce lot."""
    lus, suivis = project.lots_detectes or [], project.lots_suivis or {}
    dans_la_liste = any(isinstance(l, dict) and l.get("id") == lot for l in lus)
    if dans_la_liste:
        project.lots_detectes = [{**l, "user_label": nom} if isinstance(l, dict) and l.get("id") == lot else l for l in lus]
    if lot in suivis:
        project.lots_suivis = {**suivis, lot: {**suivis[lot], "nom": nom}}
    if lot == project.selected_lot:
        project.selected_lot_name = nom
    return dans_la_liste or lot in suivis or lot == project.selected_lot


# ─── L'avancée de chaque lot ─────────────────────────────────────────────────

def analyse(project, lot: Optional[str]) -> bool:
    return champs_ranges(project.critical_fields, lot) is not None


def _porte_sur(project) -> set[str]:
    """Les lots de l'analyse ou de la rédaction en cours, ou de la dernière si elle s'est arrêtée avant la fin."""
    if project.processing_status not in (ANALYSE, REDACTION, "error"):
        return set()
    return {cle_du_lot(l) for l in project.activite_lots or []}


def activite_du_lot(project, lot: Optional[str]) -> Optional[str]:
    """« analyzing », « generating » ou « error » ; None : Synorix ne fait rien de ce lot."""
    return project.processing_status if cle_du_lot(lot) in _porte_sur(project) else None


def occupe_ailleurs(project) -> bool:
    """L'activité de l'appel d'offres, ou son échec, est celle d'un autre lot que celui qui est ouvert."""
    lots = _porte_sur(project)
    return bool(lots) and cle_du_lot(project.selected_lot) not in lots


def _rangee(project, cle: str) -> Optional[dict]:
    """L'avancée d'un lot qui n'est pas ouvert, en attente de sa décision s'il vient d'être analysé. None s'il n'y a rien à reprendre."""
    rangee = (project.lots_suivis or {}).get(cle) or {"etape": DECIDER, "faites": []}
    return rangee if rangee["faites"] or analyse(project, cle) or activite_du_lot(project, cle) else None


def ouvrir(project, lot: Optional[str], nom: Optional[str] = None) -> bool:
    """Ouvre un lot : l'avancée de celui que l'on quitte est rangée, celle du lot ouvert reprend où elle s'était arrêtée ; jamais
    analysé, il repart du choix des lots. Un appel d'offres clos garde son statut. False si ce lot était déjà ouvert."""
    cle, quitte = cle_du_lot(lot), cle_du_lot(project.selected_lot)
    nom = abreger(nom_du_lot(project, cle, nom), 255) or None
    if cle == quitte:
        project.selected_lot_name = nom
        return False
    etape = project.current_step or 1
    faites = {e for e, faite in (project.completed_steps or {}).items() if faite}
    suivis, reprise = dict(project.lots_suivis or {}), _rangee(project, cle)
    suivis.pop(cle, None)
    if etape >= DECIDER:
        suivis[quitte] = {"nom": project.selected_lot_name, "etape": etape, "faites": sorted(faites - {"1", "2"})}
    project.lots_suivis = suivis or None
    project.selected_lot, project.selected_lot_name = cle or None, nom
    project.current_step = reprise["etape"] if reprise else min(etape, DECIDER - 1)
    project.completed_steps = dict.fromkeys(sorted(faites & {"1"} | ({"2", *reprise["faites"]} if reprise else set())), True)
    if project.status in STATUTS_OUVERTS:
        if analyse(project, cle) and "5" not in project.completed_steps:
            project.status = "analyzed"
        elif project.status == "analyzed":
            project.status = "en_cours"
    return True


def avancer(project, lot: Optional[str], faites: Iterable[int], etape: int, nom: Optional[str] = None) -> bool:
    """Coche ces étapes d'un lot et le porte au moins à `etape`, qu'il soit ouvert ou non. True s'il est ouvert."""
    cle = cle_du_lot(lot)
    if cle == cle_du_lot(project.selected_lot):
        project.completed_steps = {**(project.completed_steps or {}), **{str(f): True for f in faites}}
        project.current_step = max(project.current_step or 1, etape)
        return True
    rangee = (project.lots_suivis or {}).get(cle) or {"etape": DECIDER, "faites": []}
    project.lots_suivis = {**(project.lots_suivis or {}), cle: {
        "nom": nom_du_lot(project, cle, nom), "etape": max(rangee["etape"], etape),
        "faites": sorted({str(f) for f in faites if f >= DECIDER} | set(rangee["faites"]))}}
    return False


def mes_lots(project) -> list[dict]:
    """Les lots où l'on a commencé à répondre, l'étape de chacun et ce que Synorix en fait, dans l'ordre de leur numéro ; « all » : le
    dossier entier."""
    ouvert = cle_du_lot(project.selected_lot)
    cles = {"" if c == CLE_DOSSIER else cle_du_lot(c)
            for c in (*(project.critical_fields or {}), *(project.lots_suivis or {}), *(project.activite_lots or []))}
    etapes = {cle: project.current_step if cle == ouvert else rangee["etape"] for cle in cles if (rangee := _rangee(project, cle))}
    return [{"id": cle or "all", "nom": nom_du_lot(project, cle), "etape": etapes[cle], "activite": activite_du_lot(project, cle)}
            for cle in sorted(etapes, key=lambda c: (int(re.sub(r"\D", "", c) or 0), c))]
