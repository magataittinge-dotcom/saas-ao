"""Quota de stockage par entreprise et garde du disque (audit de sécurité, S-06).

Toute route qui range un fichier du client appelle ``verifier_avant_depot`` AVANT d'écrire (liste fermée :
``tests/test_quota_stockage_s06.py``), sur la taille annoncée de la requête (`Content-Length`, borne haute du fichier) :
- disque : l'envoi laisserait moins de `DISQUE_LIBRE_MIN_POURCENT` (15 %) d'espace libre → 507, pour tout le monde : un
  disque plein ferait tomber la base, l'API et les autres clients ;
- quota : ce que l'entreprise garde, plus l'envoi, dépasserait `QUOTA_STOCKAGE_GO` (20 Go ; offre gratuite :
  `QUOTA_STOCKAGE_GRATUIT_GO`, 5 Go ; 0 = pas de quota) → 413.
Une archive est mesurée une seconde fois, sur ce qu'elle va écrire (``Place.verifier``, `routers/projects.py`).

Ce qu'une entreprise supprime reste sur le disque jusqu'à la purge (`SYNORIX_PURGE_AO_JOURS`, 30 jours). Sa place lui
revient tout de suite, puisque le refus lui conseille de supprimer ; mais le total, supprimé compris, ne dépasse jamais
deux fois le quota : déposer, supprimer et recommencer remplirait le serveur.

Tailles : `project_documents.file_size` pour les dossiers ; les documents du coffre-fort (dépôts de Mon entreprise
compris) et les tableaux de prix remplis n'en ont pas en base, elle est lue sur le disque au moment du contrôle (un
`stat` par document, quelques centaines au plus par entreprise).
"""
from __future__ import annotations

import logging
import math
import os
import shutil
from dataclasses import dataclass

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

MO = 1024 ** 2
GO = 1024 ** 3
MSG_DISQUE = ("Le dépôt est momentanément indisponible. Vos documents déjà déposés sont intacts ; "
              "réessayez dans quelques heures.")
_ECRIRE = "écrivez à support@synorix.tech."


def _nombre(nom: str, defaut: float) -> float:
    try:
        valeur = float(os.environ.get(nom, "") or defaut)
    except ValueError:
        return defaut
    return valeur if valeur >= 0 else defaut


def quota_octets(plan: str | None) -> int:
    if (plan or "free") == "free":
        return int(_nombre("QUOTA_STOCKAGE_GRATUIT_GO", 5) * GO)
    return int(_nombre("QUOTA_STOCKAGE_GO", 20) * GO)


def _lisible(octets: float) -> str:
    valeur, unite = (octets / GO, "Go") if octets >= GO else (octets / MO, "Mo")
    return f"{valeur:.1f}".removesuffix(".0").replace(".", ",") + f" {unite}"


def message_quota(plan: str | None, garde: int) -> str:
    """Le refus d'une entreprise dont l'espace est plein ; seule une entreprise sans abonnement y gagnerait à en prendre un."""
    quota, abonne = quota_octets(plan), quota_octets("pro")
    phrase = (f"Ce dépôt ne tient pas dans votre espace de stockage : vous occupez déjà {_lisible(garde)} sur "
              f"{_lisible(quota)}. Supprimez d’anciens appels d’offres ou des documents du coffre-fort pour faire de la place")
    if (plan or "free") == "free" and abonne > quota:
        return f"{phrase}, ou choisissez une offre : votre espace passe à {_lisible(abonne)}."
    return f"{phrase}. Si cela ne suffit pas, {_ECRIRE}"


def message_corbeille() -> str:
    from services.purge_ao import jours_de_conservation
    return ("Ce dépôt ne tient pas dans votre espace de stockage : ce que vous avez supprimé récemment y compte encore. "
            f"Sa place se libère {jours_de_conservation()} jours après chaque suppression ; pour aller plus vite, {_ECRIRE}")


def occupation(db: Session, org_id: str) -> tuple[int, int]:
    """(octets gardés, octets supprimés encore sur le disque) de l'entreprise."""
    from models.document import Document
    from models.project import Project, ProjectDocument
    octets = {False: 0, True: 0}        # clé : supprimé ?
    supprime = Project.deleted_at.isnot(None)
    for est_supprime, somme in (
            db.query(supprime, func.coalesce(func.sum(ProjectDocument.file_size), 0))
            .join(ProjectDocument, ProjectDocument.project_id == Project.id)
            .filter(Project.organization_id == org_id).group_by(supprime)):
        octets[bool(est_supprime)] += int(somme)
    for modele, adresse in ((Document, Document.file_url), (Project, Project.dpgf_remplie_url)):
        for url, supprime_le in db.query(adresse, modele.deleted_at).filter(
                modele.organization_id == org_id, adresse.isnot(None)):
            octets[supprime_le is not None] += _sur_le_disque(url)
    return octets[False], octets[True]


def _sur_le_disque(url: str) -> int:
    """Taille d'un fichier déposé. Fichier disparu, adresse hors du dossier des dépôts ou non locale : 0."""
    from services.file_storage import UPLOADS_ROOT
    if not url.startswith("/uploads/"):
        return 0
    racine = UPLOADS_ROOT.resolve()
    try:
        chemin = (racine / url.removeprefix("/uploads/")).resolve()
        return chemin.stat().st_size if chemin.is_relative_to(racine) and chemin.is_file() else 0
    except (OSError, ValueError):
        return 0


def _espace_disque(chemin) -> tuple[int, int]:
    """(total, libre) en octets."""
    u = shutil.disk_usage(str(chemin))
    return u.total, u.free


def _place_du_disque() -> float:
    """Octets que le disque peut encore recevoir avant de passer sous son seuil d'espace libre."""
    from services.file_storage import UPLOADS_ROOT
    seuil = _nombre("DISQUE_LIBRE_MIN_POURCENT", 15)
    try:
        total, libre = _espace_disque(UPLOADS_ROOT)
    except OSError:
        return math.inf
    return libre - total * seuil / 100 if seuil and total else math.inf


@dataclass(frozen=True)
class Place:
    """Ce qu'une entreprise peut encore déposer, en octets (relevé au début du dépôt)."""
    disque: float
    garde: float = math.inf         # avant que ce qu'elle garde n'atteigne son quota
    total: float = math.inf         # avant que le tout, supprimé compris, n'atteigne deux fois son quota
    refus: str = ""

    def verifier(self, octets: int) -> None:
        """507 si le disque passerait sous son seuil, 413 si l'entreprise dépasserait son quota."""
        if octets > self.disque:
            logger.error("Disque des dépôts : l'espace libre passerait sous son seuil, dépôt refusé")
            raise HTTPException(status_code=507, detail=MSG_DISQUE)
        if octets > self.garde:
            raise HTTPException(status_code=413, detail=self.refus)
        if octets > self.total:
            raise HTTPException(status_code=413, detail=message_corbeille())


def verifier_avant_depot(db: Session, org_id: str, request=None, octets: int = 0) -> Place:
    """Refuse (413, 507) un dépôt qui ne tient pas, AVANT d'écrire. La taille est celle de la requête, ou ``octets`` quand
    le fichier est déjà sur le serveur. Rend la place qui restait, pour mesurer ensuite le contenu d'une archive."""
    from models.organization import Organization
    disque = _place_du_disque()
    plan = db.query(Organization.plan).filter(Organization.id == org_id).scalar()
    quota = quota_octets(plan)
    place = Place(disque)
    if quota:
        garde, supprime = occupation(db, org_id)
        place = Place(disque, quota - garde, 2 * quota - garde - supprime, message_quota(plan, garde))
    if request is not None:
        try:
            octets = max(octets, int(request.headers.get("content-length") or 0))
        except ValueError:
            pass
    place.verifier(octets)
    return place
