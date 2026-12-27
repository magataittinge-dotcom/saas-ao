"""Une pièce dit le marché sans lots, une autre le découpe en lots : l'écran des lots le dit avant le choix, et la question à l'acheteur est prête (sans IA)."""
from __future__ import annotations

import re
from pathlib import PurePath
from typing import Collection, NamedTuple, Optional

from models.project import TYPE_ADDITIF, TYPE_AE
from services.lot_detector import _ALLOTISSEMENT_NIE, _COMBIEN
from services.texte_libre import abreger

_PIECES = {"rc": "le règlement", TYPE_AE: "l'acte d'engagement", "ccap": "le CCAP"}
_EN_CAS = re.compile(r"\b(?:en|au|dans\s+le)\s+cas\s+(?:d(?:'|’|e\s+|es\s+)|ou\s+)[^.\n]{0,40}\ballot\w+")
_EN_LOTS = re.compile(rf"\b(?:allot|decompos|divis|decoup|repart|scind|separ|fractionn)\w*\s+en\s+(?!(?:un|1)\s){_COMBIEN}\s+lots\b")


class Dite(NamedTuple):
    piece: str          # « le règlement »
    source: dict


def nommer(type_: Optional[str], fichier: str) -> str:
    return _PIECES.get(type_) or f"la pièce « {abreger(PurePath(fichier).stem, 120)} »"


def _lire(norm: str) -> tuple[Optional[re.Match], Optional[re.Match]]:
    """(ce qui dit le marché sans lots, ce qui le découpe), aux rangs du texte normalisé."""
    lisible = _EN_CAS.sub(lambda m: " " * len(m[0]), norm.replace("’", "'"))
    return _ALLOTISSEMENT_NIE.search(lisible), _EN_LOTS.search(lisible)


def desaccord(pieces: Collection) -> Optional[tuple[Dite, Dite]]:
    """(celle qui dit le marché sans lots, celle qui le découpe). None quand elles s'accordent, qu'une pièce dit les deux ou qu'un additif en parle."""
    from services.critical_fields import source_du_passage, textes_normalises
    if any(any(_lire(norm)) for _, _, norm in textes_normalises(pieces, (TYPE_ADDITIF,))):
        return None
    sans = avec = None
    for piece, texte, norm in textes_normalises(pieces, tuple(_PIECES)):
        nie, dit = _lire(norm)
        if nie and dit:
            return None
        if nie and not sans:
            sans = Dite(nommer(piece.type, piece.file_name), source_du_passage(piece, texte, *nie.span()))
        elif dit and not avec:
            avec = Dite(nommer(piece.type, piece.file_name), source_du_passage(piece, texte, *dit.span()))
    return (sans, avec) if sans and avec else None
