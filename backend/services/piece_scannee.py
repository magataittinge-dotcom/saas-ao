"""Une pièce scannée, dont le texte est reconnu automatiquement (`services/pieces_numerisees.py`) : ce que son avertissement en dit, et
ce que l'IA en apprend. Sans cela, un « 1 ½ mois » lu « 1 2 mois » devenait une contradiction du dossier, et une question toute
prête à poser à l'acheteur."""
import re
from typing import Optional

NUMERISE = "Document numérisé : "           # le début de `project_documents.extraction_warning`
MARQUE = " SCANNÉ"
_MARQUEE = re.compile(rf"^=== [^\n]*{MARQUE} (?:—|:) ", re.MULTILINE)
_AVIS = ("Un document marqué SCANNÉ a été lu automatiquement sur l'image de ses pages : un caractère a pu y être mal lu "
         "(« 1 ½ mois » devenu « 1 2 mois »). N'y vois pas une erreur de l'acheteur et n'en tire aucune question ; un chiffre ou une "
         "date qui n'a pas de sens ne se reprend pas et ne se devine pas. Nomme ce document sans le mot SCANNÉ.\n\n")


def numerisee(avertissement: Optional[str]) -> bool:
    """La pièce est lue, dans sa copie : ce qu'elle dit ne demande pas d'en déposer une autre version."""
    return (avertissement or "").startswith(NUMERISE)


def marque(piece) -> str:
    """À la suite du libellé ou du nom de la pièce, dans son en-tête « === CCAP SCANNÉ — ccap.pdf === »."""
    return MARQUE if numerisee(getattr(piece, "extraction_warning", None)) else ""


def avis(texte: str) -> str:
    """À lire avant ces pièces ; vide si aucune n'est scannée."""
    return _AVIS if _MARQUEE.search(texte) else ""
