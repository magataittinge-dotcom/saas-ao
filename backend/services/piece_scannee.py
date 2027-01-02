"""Une pièce scannée, dont le texte est reconnu automatiquement (`services/pieces_numerisees.py`) : ce que son avertissement en dit, et
ce que l'IA en apprend. Sans cela, un « 1 ½ mois » lu « 1 2 mois » devenait une contradiction du dossier, et une question toute
prête à poser à l'acheteur."""
import re
from typing import Optional

from services.accords import enumerer

NUMERISE = "Document numérisé : "           # le début de `project_documents.extraction_warning`
ILLISIBLE_EN_PARTIE = "Document numérisé en partie : pas de texte à lire "
_PLAGES_CITEES = 6
MARQUE = " SCANNÉ"
_MARQUEE = re.compile(rf"^=== [^\n]*{MARQUE} (?:—|:) ", re.MULTILINE)
_AVIS = ("Un document marqué SCANNÉ a été lu automatiquement sur l'image de ses pages : un caractère a pu y être mal lu "
         "(« ½ » lu « 2 », « l » lu « 1 »). N'y vois pas une erreur de l'acheteur et n'en tire aucune question ; un chiffre ou une "
         "date qui n'a pas de sens ne se reprend pas et ne se devine pas. Nomme ce document sans le mot SCANNÉ.\n\n")


def numerisee(avertissement: Optional[str]) -> bool:
    """La pièce est lue, dans sa copie : ce qu'elle dit ne demande pas d'en déposer une autre version."""
    return (avertissement or "").startswith(NUMERISE)


def en_partie(pages: int, sans_texte: list[int]) -> Optional[str]:
    """L'avertissement d'une pièce dont ces pages ne se lisent pas ; rien pour quelques pages dans un document qui se lit."""
    return ILLISIBLE_EN_PARTIE + plages(sans_texte) if sans_texte and 4 * len(sans_texte) >= pages else None


def pages_non_lues(piece) -> str:
    """« pages 4 à 47 » ; vide quand tout est lu, ou rien."""
    dit = getattr(piece, "extraction_warning", None) or ""
    return dit.removeprefix(ILLISIBLE_EN_PARTIE) if dit.startswith(ILLISIBLE_EN_PARTIE) else ""


def plages(numeros: list[int]) -> str:
    """« page 2 », « pages 2, 7 à 9 et 12 »."""
    suites: list[list[int]] = []
    for numero in numeros:
        if suites and numero == suites[-1][1] + 1:
            suites[-1][1] = numero
        else:
            suites.append([numero, numero])
    dites = [f"{debut} à {fin}" if fin > debut else str(debut) for debut, fin in suites[:_PLAGES_CITEES]]
    reste = len(suites) - _PLAGES_CITEES
    return ("page " if len(numeros) == 1 else "pages ") + enumerer([*dites, *(["suivantes"] if reste > 0 else [])])


def marque(piece) -> str:
    """À la suite du libellé ou du nom de la pièce, dans son en-tête « === CCAP SCANNÉ — ccap.pdf === »."""
    return MARQUE if numerisee(getattr(piece, "extraction_warning", None)) else ""


def avis(texte: str) -> str:
    """À lire avant ces pièces ; vide si aucune n'est scannée."""
    return _AVIS if _MARQUEE.search(texte) else ""
