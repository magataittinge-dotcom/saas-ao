"""L'échéance d'un AO : une seule lecture, pour les écrans, le score, le rétro-planning et les alertes de remise.

La date saisie passe avant celle du dossier : un acheteur reporte sa remise par un simple message, sans refaire son
règlement. Celle du dossier reste rappelée (`date_du_dossier`), pour être vérifiée ou reprise ; une date saisie
qui répète celle du dossier le suit (`suivre_la_remise`)."""
from datetime import date, datetime, time
from typing import Optional

from services import additifs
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


def du_dossier(projet) -> Optional[dict]:
    """Ce que dit le dossier : la date et l'heure du règlement lues pour le lot ouvert ; tant qu'il n'est pas analysé, la date de
    la dernière analyse, avec l'heure lue pour un autre lot (le règlement vaut pour tous)."""
    lots = projet.critical_fields if isinstance(projet.critical_fields, dict) else {}
    infos = projet.infos_marche if isinstance(projet.infos_marche, dict) else {}
    relevee = _echeance(infos.get(additifs.REMISE), infos.get(additifs.HEURE))
    ailleurs = (lue for lue in map(_du_reglement, lots.values()) if lue and (not relevee or lue["date"] == relevee["date"]))
    return _du_reglement(champs_ranges(lots, projet.selected_lot)) or next(ailleurs, relevee)


def echeance_de(projet) -> Optional[dict]:
    """{"date": "AAAA-MM-JJ", "heure": "14h00" ou None} : la date saisie si elle existe (sans heure saisie, celle du dossier
    quand il donne le même jour), sinon la date et l'heure du dossier ; None sans date."""
    lue = du_dossier(projet)
    if not projet.deadline:
        return lue
    jour = projet.deadline.isoformat()
    return {"date": jour, "heure": projet.deadline_heure or (lue["heure"] if lue and lue["date"] == jour else None)}


def date_du_dossier(projet) -> Optional[dict]:
    """La date que donne le dossier, quand celle qui est retenue en est une autre (remise reportée, avis) ; None sinon."""
    lue, retenue = du_dossier(projet), echeance_de(projet)
    if lue and lue["date"] == retenue["date"] and lue["heure"] in (None, retenue["heure"]):
        return None
    return lue


def saisir(projet, jour: Optional[date], heure: Optional[str]) -> None:
    """La date indiquée par le client. Sans date, ou quand c'est celle du dossier, rien n'est rangé : le dossier fait foi, et
    une nouvelle analyse la mettra à jour."""
    lue = du_dossier(projet)
    if jour and lue and lue["date"] == jour.isoformat() and heure in (None, lue["heure"]):
        jour = None
    projet.deadline, projet.deadline_heure = jour, heure if jour else None


def meme_remise(a: Optional[dict], b: Optional[dict]) -> bool:
    """Le même jour, et la même heure ou aucune."""
    return bool(a and b) and a["date"] == b["date"] and (a["heure"] == b["heure"] or None in (a["heure"], b["heure"]))


def suivre_la_remise(projet, jusque_la: Optional[dict]) -> bool:
    """Le dossier vient d'être relu ; `jusque_la` : la date qu'il donnait (None : jamais lu). Une date saisie qui la répétait, comme
    celle de l'avis d'où vient l'AO, s'efface quand un additif ou un nouveau règlement en donne une autre : sinon l'ancienne date
    passerait devant la nouvelle. Toute autre date saisie est un choix du client, et reste. Vrai si elle s'efface."""
    lue, saisie = du_dossier(projet), projet.deadline and {"date": projet.deadline.isoformat(), "heure": projet.deadline_heure}
    if jusque_la is None and isinstance(projet.infos_marche, dict):       # première lecture : la remise sans les additifs
        jusque_la = _echeance(*(additifs.avant(projet.infos_marche, fait) for fait in (additifs.REMISE, additifs.HEURE)))
    if not lue or meme_remise(lue, jusque_la) or not meme_remise(saisie, jusque_la):
        return False
    projet.deadline = projet.deadline_heure = None
    return True


def en_clair(echeance: dict) -> str:
    """« 26/03/2027 à 11h30 »"""
    return f"{jour_de(echeance):%d/%m/%Y}" + (f" à {echeance['heure']}" if echeance.get("heure") else "")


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
