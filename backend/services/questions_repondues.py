"""Les questions auxquelles l'acheteur a déjà répondu, sans IA : sa réponse publiée à un candidat porte sur le même sujet qu'un « point à
éclaircir ». Reposer la question ferait perdre un délai compté, et passer à côté de la réponse. L'écran la montre sous la question et renvoie au
passage ; c'est au client de juger si elle suffit. Dans le doute, rien : une question sur autre chose n'est jamais dite répondue."""
import re
from typing import Iterable, NamedTuple, Optional

from services.points_eclaircir import MAX_EXTRAIT, _mots
from services.texte_libre import abreger
from services.titre_de_piece import PAGE, page_du_rang

_MAX_TEXTE = 200_000             # un recueil de réponses en fait 10 000
_PHRASE = re.compile(r"[^?.;:!]{12,500}\?")
_MOT_DE_FIN = re.compile(r"[\s»\"”)]*(?:cordialement|merci)?[\s,.!»\"”)]*", re.I)
# Ce dont parle n'importe quelle question d'un marché de travaux.
_PARTOUT = frozenset({"travaux", "candida", "techniq", "offre", "acheteu", "entrepr", "documen", "bonjour", "cordial", "questio", "repons", "souhait",
                      "possibl", "savoir", "retenir", "prevoir", "prevue", "prevu", "present", "concern", "exacte", "exact", "applica"})
PARTAGES = 3                     # mots communs, et le tiers au moins de ceux du point

# « Réponse 14/12/2026 : », « Réponse CEREMA », seule en tête de ligne ; ce qui la suit va jusqu'à la question, au lot ou à la page d'après.
_REPONSE = re.compile(r"^[^\w\n]{0,6}R[ée]ponses?\b(?! aux? | à )[^\n:?]{0,40}(?::|$)", re.M | re.I)
_ET_APRES = re.compile(r"^[ \t«\"“–—-]*(?:questions?\b|lots?\s+n?°?\s*\d|tous les lots|tce\b|r[ée]ponses?\b[^\n]{0,40}:|\d{1,2}[ \t]*$)|\n\n\n", re.M | re.I)
_FLECHE = re.compile(r"(?:^|(?<=[.;:)]))\s*(?:[Øü§➢➔→•–—\uf000-\uf0ff-]|->|à(?= [A-ZÉÀ]))\s+")      # « à L’acte d’engagement » : la flèche de Word, relue en « à »
_JUSQU_A_LA_REPONSE = 800        # la fin de la question, un remerciement, un tableau
MAX_REPONSE = 320


class Repondue(NamedTuple):
    document: str
    page: Optional[int]
    extrait: str
    reponse: Optional[str] = None


def _reponse_a(texte: str, fin_question: int) -> Optional[str]:
    """Ce que l'acheteur répond, tel qu'il l'écrit ; None quand sa réponse ne se détache pas de la question."""
    bout = texte[fin_question:fin_question + _JUSQU_A_LA_REPONSE + 2 * MAX_REPONSE]
    debut = _REPONSE.search(bout, 0, _JUSQU_A_LA_REPONSE)
    if debut is None or re.search(r"^[ \t«]*question\b", bout[:debut.start()], re.M | re.I):
        return None
    suite = bout[debut.end():]
    fin = _ET_APRES.search(suite, len(suite) - len(suite.lstrip()))
    ecrite = abreger(_FLECHE.sub(" ", " ".join(suite[:fin.start() if fin else None].split())), MAX_REPONSE)
    return ecrite if len(ecrite) >= 3 and "?" not in ecrite else None


def _sujet(texte: str) -> set[str]:
    """« signer » et « signés » sont un même mot ; « dès le dépôt » et « au moment de la remise » un même moment."""
    return {"remise" if mot == "depot" else mot.rstrip("r") for mot in _mots(texte) - _PARTOUT}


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
            trouvees[question] = Repondue(nom, page_du_rang(nom, texte, place), " ".join(posee.replace(PAGE, " ").split())[:MAX_EXTRAIT],
                                           _reponse_a(texte, place + len(posee)))
    return trouvees
