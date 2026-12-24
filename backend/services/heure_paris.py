"""Le jour qu'il est à Paris, seul fuseau des consultations.

Le serveur compte en temps universel : entre minuit et 1 h (2 h l'été), sa date est encore celle de la veille. À 0 h 30, un
même écran disait « Remise dans 39 jours » et « Il reste 40 jours », et une attestation finie la veille passait pour
valable (vu le 24/12/2026). `date.today()` est donc refusé dans le code du serveur (`ruff.toml`, règle DTZ011)."""
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

PARIS = ZoneInfo("Europe/Paris")


def maintenant() -> datetime:
    return datetime.now(PARIS)


def aujourdhui() -> date:
    return maintenant().date()


def jour_a_paris(moment: datetime) -> date:
    """Le jour d'un instant de la base, rangé en temps universel sans fuseau."""
    return moment.replace(tzinfo=timezone.utc).astimezone(PARIS).date()


def pour_la_base(moment: datetime) -> datetime:
    """Un instant écrit comme ceux de la base : en temps universel, sans fuseau."""
    return moment.astimezone(timezone.utc).replace(tzinfo=None)


def debut_du_mois() -> datetime:
    """Le 1er à minuit, heure de Paris, écrit comme les instants de la base."""
    return pour_la_base(maintenant().replace(day=1, hour=0, minute=0, second=0, microsecond=0))
