"""L'échéance d'un AO : une seule lecture, pour les écrans, le score, le rétro-planning et les alertes de remise.

La date saisie passe avant celle du dossier : un acheteur reporte sa remise par un simple message, sans refaire son
règlement. Celle du dossier reste rappelée (`date_du_dossier`), pour être vérifiée ou reprise."""
from datetime import date, datetime, time
from typing import Optional

from services.critical_fields import champs_ranges, parse_french_date
from services.heure_paris import PARIS


def _echeance(brut, heure=None) -> Optional[dict]:
    """None quand ce n'est pas une date (« courant mars »)."""
    jour = parse_french_date(brut) if isinstance(brut, str) else None
    return {"date": jour.isoformat(), "heure": heure or None} if jour else None


def _du_reglement(champs) -> Optional[dict]:
    """La date et l'heure que l'analyse d'un lot a lues dans le règlement."""
    champ = champs.get("date_limite_remise") if isinstance(champs, dict) else None
    valeur = champ.get("value") if isinstance(champ, dict) else None
    return _echeance(valeur.get("date"), valeur.get("heure")) if isinstance(valeur, dict) else None


def _lue(projet) -> Optional[dict]:
    """Ce que dit le dossier : la date et l'heure du règlement lues pour le lot ouvert ; tant qu'il n'est pas analysé, la date de
    la dernière analyse, avec l'heure lue pour un autre lot (le règlement vaut pour tous)."""
    lots = projet.critical_fields if isinstance(projet.critical_fields, dict) else {}
    infos = projet.infos_marche if isinstance(projet.infos_marche, dict) else {}
    relevee = _echeance(infos.get("date_limite_reponse"))
    ailleurs = (lue for lue in map(_du_reglement, lots.values()) if lue and (not relevee or lue["date"] == relevee["date"]))
    return _du_reglement(champs_ranges(lots, projet.selected_lot)) or next(ailleurs, relevee)


def echeance_de(projet) -> Optional[dict]:
    """{"date": "AAAA-MM-JJ", "heure": "14h00" ou None} : la date saisie si elle existe (sans heure saisie, celle du dossier
    quand il donne le même jour), sinon la date et l'heure du dossier ; None sans date."""
    lue = _lue(projet)
    if not projet.deadline:
        return lue
    jour = projet.deadline.isoformat()
    return {"date": jour, "heure": projet.deadline_heure or (lue["heure"] if lue and lue["date"] == jour else None)}


def date_du_dossier(projet) -> Optional[dict]:
    """La date que donne le dossier, quand celle qui est retenue en est une autre (remise reportée, avis) ; None sinon."""
    lue, retenue = _lue(projet), echeance_de(projet)
    if lue and lue["date"] == retenue["date"] and lue["heure"] in (None, retenue["heure"]):
        return None
    return lue


def saisir(projet, jour: Optional[date], heure: Optional[str]) -> None:
    """La date indiquée par le client. Sans date, ou quand c'est celle du dossier, rien n'est rangé : le dossier fait foi, et
    une nouvelle analyse la mettra à jour."""
    lue = _lue(projet)
    if jour and lue and lue["date"] == jour.isoformat() and heure in (None, lue["heure"]):
        jour = None
    projet.deadline, projet.deadline_heure = jour, heure if jour else None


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
