"""Les mots qu'un PDF justifié coupe en fin de ligne : « les différentes presta-⏎tions » redevient « les différentes prestations⏎ ».

Coupé, un mot échappe aux recherches (« péna-⏎lités de retard ») et s'affiche tel quel : le plan du mémoire s'ouvrait sur « Méthodologie
des différentes presta- tions ». Un mot composé garde son trait d'union et sa coupe, comme une adresse (« www.marches-⏎publics.gouv.fr »)."""
import re

_COUPE = re.compile(r"(?<![^\W\d_])([^\W\d_]{1,30})-\n[ \t]*([a-zà-öø-ÿœ][^\W\d_]*)(\S*)[ \t]*\n?")
_MOT = re.compile(r"[^\W\d_]+")
_COMPOSE = re.compile(r"[^\W\d_]+-[^\W\d_]+")
_D_UNE_ADRESSE = re.compile(r"[/@_]|\.\w")
# Ce qui ouvre un mot composé, que le document l'écrive ou non ailleurs d'un seul tenant ; ce qui le ferme.
_OUVRENT = frozenset(
    """à anti arrière avant bloc brise chasse chef compte contre coupe court courts couvre demi eau essuie faux ferme garde grand grands gros haut
    hors lave maître mètre moins monte non pare passe plus porte post procès quasi rendez rez sapeurs savoir semi sèche sous sus toiture ventilo""".split())
_FERMENT = frozenset("ci là même mêmes delà dessous dessus il ils on t vous".split())
# « au-⏎tomatique », « ci-⏎ment », « pré-⏎sence » : ces débuts n'ouvrent un mot composé que devant un mot entier.
_OU_SYLLABES = frozenset("au auto bas bi ci co entre ex mi mono multi pré sur vis".split())


def recoller(texte: str) -> str:
    if "-\n" not in texte:
        return texte
    ailleurs = _COUPE.sub(" ", texte).lower()
    entiers, composes = set(_MOT.findall(ailleurs)), set(_COMPOSE.findall(ailleurs))

    def remis(coupe: re.Match) -> str:
        debut, suite = coupe[1].lower(), coupe[2].lower()
        if debut + suite in entiers and not _dans_une_adresse(coupe):
            garde = False
        else:
            garde = f"{debut}-{suite}" in composes or _dans_une_adresse(coupe) or _compose(coupe[1], suite, entiers)
        return coupe[0] if garde else f"{coupe[1]}{coupe[2]}{coupe[3]}\n"

    return _COUPE.sub(remis, texte)


def _dans_une_adresse(coupe: re.Match) -> bool:
    return coupe.string[coupe.start() - 1:coupe.start()] in tuple("/.@_-") or _D_UNE_ADRESSE.search(coupe[3]) is not None


def _compose(debut: str, suite: str, entiers: set[str]) -> bool:
    if debut.isupper() and len(debut) > 1:                          # « CCAG-⏎travaux »
        return True
    debut = debut.lower()
    return (suite in _FERMENT or debut in _OUVRENT or (debut in _OU_SYLLABES and suite in entiers)
            or (len(debut) > 3 and len(suite) > 3 and {debut, suite} <= entiers))
