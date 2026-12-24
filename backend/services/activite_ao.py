"""L'activité en cours d'un AO (`projects.processing_status`) : une seule à la fois, prise et rendue ici.

Écrire ce statut sans regarder ce qu'il portait effaçait l'activité d'un autre : ouvrir l'écran des lots pendant une analyse
remettait l'AO au repos, et une seconde analyse pouvait partir. `prendre` est un seul UPDATE conditionnel : un seul appelant
l'obtient, jamais sur une activité en cours. `rendre` ne libère que ce que l'on tient encore.
"""
from sqlalchemy import or_, update
from sqlalchemy.orm import Session

from models.project import Project

DEPOT = ("extracting_zip", "extracting_text")
LOTS = "detecting_lots"
EN_COURS = (*DEPOT, LOTS, "analyzing", "generating")


def prendre(db: Session, project_id: str, activite: str, **valeurs) -> bool:
    pris = db.execute(
        update(Project)
        .where(Project.id == project_id,
               or_(Project.processing_status.is_(None), Project.processing_status.not_in(EN_COURS)))
        .values(processing_status=activite, processing_progress=0, **valeurs)).rowcount
    db.commit()
    return pris == 1


def rendre(db: Session, project_id: str, *activites: str, etat: str = "ready", detail: str = "") -> bool:
    rendu = db.execute(
        update(Project)
        .where(Project.id == project_id, Project.processing_status.in_(activites))
        .values(processing_status=etat, processing_progress=100 if etat == "ready" else 0, processing_detail=detail)).rowcount
    db.commit()
    return rendu == 1
