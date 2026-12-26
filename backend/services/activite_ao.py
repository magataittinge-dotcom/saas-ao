"""L'activité en cours d'un AO (`projects.processing_status`) : une seule à la fois, prise et rendue ici.

Écrire ce statut sans regarder ce qu'il portait effaçait l'activité d'un autre : ouvrir l'écran des lots pendant une analyse
remettait l'AO au repos, et une seconde analyse pouvait partir. `prendre` est un seul UPDATE conditionnel : un seul appelant
l'obtient, jamais sur une activité en cours. `rendre` ne libère que ce que l'on tient encore.

Une analyse ou une rédaction porte sur des lots (`projects.activite_lots`) : les écrans des autres lots n'en montrent rien
(services/lots_suivis.py, `activite_du_lot`). `reserver` prend leur créneau.
"""
from fastapi import HTTPException
from sqlalchemy import or_, update
from sqlalchemy.orm import Session

from models.project import Project
from services.project_status import ensure_relaunchable

DEPOT = ("extracting_zip", "extracting_text")
LOTS = "detecting_lots"
ANALYSE, REDACTION = "analyzing", "generating"
EN_COURS = (*DEPOT, LOTS, ANALYSE, REDACTION)
_TRAVAUX = {ANALYSE: ("Une analyse", "lancer l’analyse"), REDACTION: ("Une rédaction", "lancer la rédaction")}
_EN_PREPARATION = {**dict.fromkeys(DEPOT, ("ouvre encore les pièces", "elles seront lues")), LOTS: ("cherche encore les lots", "ils seront trouvés")}


def msg_occupe(en_cours: str, suite: str) -> str:
    """« Une analyse est en cours pour cet appel d’offres. Vous pourrez lancer la rédaction dès qu’elle sera finie. »"""
    if en_cours in _EN_PREPARATION:
        fait, fini = _EN_PREPARATION[en_cours]
        return f"Synorix {fait} de cet appel d’offres. Vous pourrez {suite} dès qu’{fini}."
    return f"{_TRAVAUX[en_cours][0]} est en cours pour cet appel d’offres. Vous pourrez {suite} dès qu’elle sera finie."


def prendre(db: Session, project_id: str, activite: str, **valeurs) -> bool:
    pris = db.execute(
        update(Project)
        .where(Project.id == project_id,
               or_(Project.processing_status.is_(None), Project.processing_status.not_in(EN_COURS)))
        .values(processing_status=activite, processing_progress=0, activite_lots=None, **valeurs)).rowcount
    db.commit()
    return pris == 1


def reserver(db: Session, project: Project, travail: str, lots: list | None = None, detail: str = "") -> None:
    """Le créneau d'une analyse ou d'une rédaction de ces lots, à défaut du lot ouvert : un seul travail à la fois par appel
    d'offres, jamais sur un dossier dont les pièces s'ouvrent ou dont les lots se cherchent encore (le lot y serait lu sans son nom),
    409 sinon. Sans commit : l'appelant range ou décompte le reste dans la même transaction, sans appel réseau entre
    les deux. Le projet est relu sous le verrou de sa ligne : un autre lot a pu s'ouvrir, ou l'appel d'offres se clore, depuis le
    début de la demande."""
    pris = db.execute(
        update(Project)
        .where(Project.id == project.id,
               or_(Project.processing_status.is_(None), Project.processing_status.not_in(EN_COURS)))
        .values(processing_status=travail, processing_detail=detail)).rowcount
    if not pris:
        db.rollback()
    db.refresh(project)
    if not pris:
        en_cours, (nom, suite) = project.processing_status, _TRAVAUX[travail]
        raise HTTPException(status_code=409, detail=(
            msg_occupe(en_cours, suite) if en_cours in EN_COURS and en_cours != travail else
            f"{nom} est déjà en cours pour cet appel d’offres."))
    try:
        ensure_relaunchable(project)
    except HTTPException:
        db.rollback()
        raise
    project.activite_lots = lots or [project.selected_lot or "all"]


def rendre(db: Session, project_id: str, *activites: str, etat: str = "ready", detail: str = "") -> bool:
    rendu = db.execute(
        update(Project)
        .where(Project.id == project_id, Project.processing_status.in_(activites))
        .values(processing_status=etat, processing_progress=100 if etat == "ready" else 0, processing_detail=detail)).rowcount
    db.commit()
    return rendu == 1
