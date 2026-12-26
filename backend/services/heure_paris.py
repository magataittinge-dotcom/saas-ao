"""Le jour qu'il est à Paris, seul fuseau des consultations.

Le serveur compte en temps universel : entre minuit et 1 h (2 h l'été), sa date est encore celle de la veille. À 0 h 30, un
même écran disait « Remise dans 39 jours » et « Il reste 40 jours », et une attestation finie la veille passait pour
valable (vu le 24/12/2026). `date.today()` est donc refusé dans le code du serveur (`ruff.toml`, règle DTZ011)."""
from datetime import date, datetime, timedelta, timezone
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


# Code du travail, L3133-1 : les fêtes à date fixe, puis le lundi de Pâques, l'Ascension et le lundi de Pentecôte, comptés depuis Pâques.
_FETES = frozenset({(1, 1), (5, 1), (5, 8), (7, 14), (8, 15), (11, 1), (11, 11), (12, 25)})
_APRES_PAQUES = (1, 39, 50)


def _paques(an: int) -> date:
    """Calcul grégorien de Meeus, Jones et Butcher, le même que l'écran (`lib/joursOuvres.ts`)."""
    a, (b, c) = an % 19, divmod(an, 100)
    (d, e), (i, k) = divmod(b, 4), divmod(c, 4)
    h = (19 * a + b - d - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    j = (32 + 2 * e + 2 * i - h - k) % 7
    mois, jour = divmod(h + j - 7 * ((a + 11 * h + 22 * j) // 451) + 114, 31)
    return date(an, mois, jour + 1)


def ouvre(jour: date) -> bool:
    """Du lundi au vendredi, hors jours fériés."""
    return jour.weekday() < 5 and (jour.month, jour.day) not in _FETES and (jour - _paques(jour.year)).days not in _APRES_PAQUES


def jour_ouvre_d_avant(jour: date) -> date:
    veille = jour - timedelta(days=1)
    while not ouvre(veille):
        veille -= timedelta(days=1)
    return veille


def debut_du_mois() -> datetime:
    """Le 1er à minuit, heure de Paris, écrit comme les instants de la base."""
    return pour_la_base(maintenant().replace(day=1, hour=0, minute=0, second=0, microsecond=0))
