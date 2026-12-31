"""« AE.docx » et « AE.pdf » : l'acheteur donne souvent la même pièce deux fois, le Word à remplir et son PDF. Lue une fois, elle ne coûte
qu'un appel à l'IA et ne donne pas deux fois les mêmes exigences.

L'une est de trop quand l'autre dit tout ce qu'elle dit, nombres compris : un délai corrigé dans un seul des deux les garde toutes deux.
Reste le PDF, dont l'écran montre la page."""
import os
import re
from collections import Counter
from collections.abc import Iterable

from services.sans_accents import sans_accents

_MOT = re.compile(r"[^\W\d_]{3,}")
_NOMBRE = re.compile(r"\d+")
_ECART = 0.02                # des mots : un en-tête, un mot coupé en bout de ligne


def sans_les_doubles(pieces: Iterable) -> list:
    """Les pièces, dans leur ordre, chacune une fois ; celles qui n'ont pas de texte restent."""
    gardees: list = []
    textes: set[str] = set()
    for piece in pieces:
        texte = (piece.extracted_text or "").strip()
        if not texte or texte not in textes:
            textes.add(texte)
            gardees.append(piece)
    memes: dict[tuple, list] = {}
    for piece in gardees:
        if piece.extracted_text:
            memes.setdefault((piece.type, tuple(piece.related_lots or ()), os.path.splitext(piece.file_name or "")[0].casefold()), []).append(piece)
    de_trop = {id(piece) for groupe in memes.values() if len(groupe) > 1 for piece in _de_trop(groupe)}
    return [piece for piece in gardees if id(piece) not in de_trop]


def _de_trop(groupe: list) -> list:
    dits = [(piece, *_dit(piece.extracted_text)) for piece in sorted(groupe, key=lambda p: not (p.file_name or "").lower().endswith(".pdf"))]
    gardes, de_trop = [], []
    for piece, mots, nombres in dits:
        dit_ailleurs = any((mots - m).total() <= _ECART * mots.total() and not nombres - n for m, n in gardes)
        if dit_ailleurs:
            de_trop.append(piece)
        else:
            gardes.append((mots, nombres))
    return de_trop


def _dit(texte: str) -> tuple[Counter, Counter]:
    plat = sans_accents(texte).lower()
    return Counter(_MOT.findall(plat)), Counter(_NOMBRE.findall(plat))
