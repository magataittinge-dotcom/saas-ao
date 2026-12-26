"""Les unités et les dimensions, écrites pareil d'un bout à l'autre du mémoire : ses parties s'écrivent en même temps, sans se lire, et l'une
disait « 120 m2 » où l'autre disait « 120 m² ». Module pur."""
from __future__ import annotations

import re

_CARRE_OU_CUBE = re.compile(r"(?<![A-Za-zÀ-ÿ_])([cdkm]?m)([23])(?![\w²³])")
# « 20x50 » est une dimension ; « 4x4 » et « 6x4 », un véhicule.
_PAR = re.compile(r"(?<![\d,.])[468]x[2468](?![\d,.])|(?<=\d) ?[xX×] ?(?=\d)")


def ecrites(texte: str) -> str:
    texte = _CARRE_OU_CUBE.sub(lambda m: m[1] + ("²" if m[2] == "2" else "³"), texte)
    return _PAR.sub(lambda m: m[0] if m[0][0].isdigit() else " × ", texte)
