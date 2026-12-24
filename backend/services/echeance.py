"""L'échéance d'un AO : une seule lecture, pour les écrans comme pour les alertes de remise.

Les alertes ne lisaient que `projects.deadline`, que seule la veille remplit : un AO déposé par le client, dont l'analyse
avait trouvé la date, n'était jamais annoncé (vu le 24/12/2026)."""
from datetime import date, datetime, time
from typing import Optional

from services.critical_fields import champs_ranges
from services.heure_paris import PARIS


def echeance_de(projet) -> Optional[dict]:
    """{"date": "AAAA-MM-JJ", "heure": "14h00" ou None} : la date saisie si elle existe (avec l'heure du règlement quand il
    donne le même jour), sinon la date et l'heure lues dans le règlement (champs critiques du lot courant), sinon la date
    relevée par l'analyse ; None sans date."""
    rc = None
    lot = champs_ranges(projet.critical_fields, projet.selected_lot)
    champ = lot.get("date_limite_remise") if isinstance(lot, dict) else None
    valeur = champ.get("value") if isinstance(champ, dict) else None
    if isinstance(valeur, dict) and valeur.get("date"):
        rc = {"date": str(valeur["date"])[:10], "heure": valeur.get("heure") or None}
    if projet.deadline:
        jour = projet.deadline.isoformat()
        return {"date": jour, "heure": rc["heure"] if rc and rc["date"] == jour else None}
    if rc:
        return rc
    infos = projet.infos_marche if isinstance(projet.infos_marche, dict) else {}
    brut = str(infos.get("date_limite_reponse") or "")
    if len(brut) >= 10 and brut[4] == "-" and brut[7] == "-":
        return {"date": brut[:10], "heure": None}
    return None


def jour_de(echeance: Optional[dict]) -> Optional[date]:
    """Le jour de l'échéance ; None si elle manque ou n'est pas une date (texte du règlement rangé tel quel)."""
    try:
        return date.fromisoformat((echeance or {}).get("date") or "")
    except ValueError:
        return None


def limite_de(echeance: Optional[dict]) -> Optional[datetime]:
    """L'instant limite, à Paris ; sans heure lisible, la fin du jour."""
    jour = jour_de(echeance)
    if jour is None:
        return None
    heures, _, minutes = str(echeance.get("heure") or "").partition("h")
    try:
        heure = time(int(heures), int(minutes or 0))
    except ValueError:
        heure = time(23, 59, 59)
    return datetime.combine(jour, heure, tzinfo=PARIS)
