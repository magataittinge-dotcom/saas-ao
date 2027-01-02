"""Les polices qui mentent dans un PDF.

Une page qui s'affiche bien et ne se lit pas : le PDF a été réimprimé (Ghostscript, PDFCreator) et ses polices ne disent plus à quelle lettre
correspond chaque dessin. Son texte sort « !"#$!%&'() *+,- » : il ne vaut rien pour l'analyse ni pour la rédaction, et se reconnaît sur l'image.

Ou seuls ses accents mentent : un PDF fait sur Mac rend « rÈalisÈ prËs du rÈseau » pour « réalisé près du réseau »."""
import re

_MIN = 40                   # signes d'une page, sans ses points de conduite : en dessous, rien à en dire
_MENEURS = re.compile("[\\s._\\-–—…·•*/|=\ue000-\uf8ff]+")                # points de conduite, lignes à remplir, puces des polices de symboles
_SIGNES = re.compile("[!\"#$&<>?@\\[\\\\\\]^`{}~\x01-\x08\x0e-\x1f\x7f-\x9f\ufffd]")     # jamais un sur huit, même dans un tableau de mesures
_MOT = re.compile(r"[^\W\d_]{3,}")
_ACCENTS = {lettre.encode("cp1252").decode("mac_roman"): lettre for lettre in "àâäçèéêëîïôöùûüœ"}
_APOSTROPHE = "’".encode("cp1252").decode("mac_roman")
_MAL_ACCENTUE = re.compile("(?<=[a-z])[ÈË](?![A-ZÀ-Ý])")
_ACCENT = re.compile("(?<=[a-z])[{0}]|[{0}](?=[a-z{0}])|(?<!\\S)‡(?!\\S)".format("".join(_ACCENTS)))


def sans_lettres(page: str) -> bool:
    """Mesuré sur 40 900 pages de 68 dossiers : aucune page qui se lit n'en est, tableaux de prix, courbes et sommaires compris. Une signature
    électronique, ajoutée après coup, garde ses lettres au bas d'une page qui n'en a plus."""
    utile = _MENEURS.sub(" ", page)
    total = len(utile) - utile.count(" ")
    if total < _MIN or (signes := len(_SIGNES.findall(utile))) < 0.12 * total:
        return False
    return sum(len(mot) for mot in _MOT.findall(utile) if not mot.isupper()) < (0.1 if signes < 0.3 * total else 0.3) * total


def accents_remis(page: str) -> str:
    """« dÈlivrÈ ‡ titre informatif » : « délivré à titre informatif », quand trois mots de la page au moins sont ainsi faits."""
    if sum(1 for _ in _MAL_ACCENTUE.finditer(page)) < 3:
        return page
    page = _ACCENT.sub(lambda m: _ACCENTS[m.group()], page)
    return re.sub(f"(?<=[a-zA-Z]){_APOSTROPHE}(?=[a-zA-Zà-ÿ])", "’", page)
