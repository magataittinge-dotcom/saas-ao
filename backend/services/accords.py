"""Accord en nombre des textes que le client lit (notifications, refus, libellés, documents téléchargés).

Jamais de pluriel entre parenthèses (« 605 exigence(s) extraite(s) ») : l'accord se fait au moment d'écrire.
« 0 » et « 1 » s'écrivent au singulier, comme en français (« 0 exigence extraite », « 1 exigence extraite »)."""
from datetime import date

MOIS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre")


def jour_en_lettres(jour: date) -> str:
    """« 1er mars 2027 », sans dépendre de la langue du serveur."""
    return f"{'1er' if jour.day == 1 else jour.day} {MOIS[jour.month - 1]} {jour.year}"


def mot(n: int, singulier: str, pluriel: str) -> str:
    """Le mot (ou le groupe de mots) accordé au nombre, sans le nombre : « autre élément » / « autres éléments »."""
    return pluriel if abs(n) > 1 else singulier


def enumerer(mots: list[str]) -> str:
    """« le PGC, les plans et le planning »."""
    return " et ".join([", ".join(mots[:-1]), mots[-1]]) if len(mots) > 1 else "".join(mots)


def accord(n: int, singulier: str, pluriel: str) -> str:
    """Le nombre suivi de son nom accordé : « 1 personne », « 3 personnes », « 0 personne »."""
    return f"{n} {mot(n, singulier, pluriel)}"
