"""Les questions auxquelles l'acheteur a déjà répondu, sans IA : sa réponse publiée à un candidat porte sur le même sujet qu'un « point à
éclaircir ». Reposer la question ferait perdre un délai compté, et passer à côté de la réponse. L'écran le dit sous la question et renvoie au
passage ; c'est au client de juger si elle suffit. Dans le doute, rien : une question sur autre chose n'est jamais dite répondue."""
import re
from typing import Iterable, NamedTuple, Optional

from services.points_eclaircir import MAX_EXTRAIT, _mots
from services.titre_de_piece import PAGE, page_du_rang

_MAX_TEXTE = 200_000             # un recueil de réponses en fait 10 000
_PHRASE = re.compile(r"[^?.;:!]{12,500}\?")
_MOT_DE_FIN = re.compile(r"[\s»\"”)]*(?:cordialement|merci)?[\s,.!»\"”)]*", re.I)
# Ce dont parle n'importe quelle question d'un marché de travaux.
_PARTOUT = frozenset({"travaux", "candida", "techniq", "offre", "acheteu", "entrepr", "documen", "bonjour", "cordial", "questio", "repons", "souhait",
                      "possibl", "savoir", "retenir", "prevoir", "prevue", "prevu", "present", "concern", "exacte", "exact", "applica"})
PARTAGES = 3                     # mots communs, et le tiers au moins de ceux du point


class Repondue(NamedTuple):
    document: str
    page: Optional[int]
    extrait: str


def _sujet(texte: str) -> set[str]:
    return _mots(texte) - _PARTOUT


def questions_posees(texte: str) -> list[tuple[int, str]]:
    """(place, texte) de chaque question du document ; celles qui se suivent (« Obligatoire ? Pour tous les lots ? ») n'en font qu'une."""
    posees: list[tuple[int, str]] = []
    fin = -1
    for m in _PHRASE.finditer(texte[:_MAX_TEXTE]):
        if posees and _MOT_DE_FIN.fullmatch(texte, fin, m.start()):
            posees[-1] = (posees[-1][0], texte[posees[-1][0]:m.end()])
        else:
            debut = m.start() + len(m[0]) - len(m[0].lstrip(" \n\r\t«\"“-–•"))
            posees.append((debut, texte[debut:m.end()]))
        fin = m.end()
    return posees


def deja_repondues(questions: Iterable[str], additifs: Iterable[tuple[str, str]]) -> dict[str, Repondue]:
    """Pour chaque question qui a sa réponse, la question du candidat qui en parle le plus. `additifs` : (nom, texte), le plus récent d'abord."""
    recues = [(nom, texte, place, posee, _sujet(posee)) for nom, texte in additifs for place, posee in questions_posees(texte or "")]
    trouvees = {}
    for question in questions:
        sujet = _sujet(question)
        communs, nom, texte, place, posee = max(((len(sujet & autre), *le_reste) for *le_reste, autre in recues), key=lambda c: c[0], default=(0, "", "", 0, ""))
        if communs >= PARTAGES and 3 * communs >= len(sujet):
            trouvees[question] = Repondue(nom, page_du_rang(nom, texte, place), " ".join(posee.replace(PAGE, " ").split())[:MAX_EXTRAIT])
    return trouvees
