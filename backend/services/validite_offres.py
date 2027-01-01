"""La durée pendant laquelle l'entreprise reste tenue par son offre, telle que chaque pièce l'écrit (sans IA).

Le règlement dit « le délai de validité des offres est fixé à 180 jours », l'acte d'engagement « l'offre me lie pour une durée de 120 jours » :
l'analyse lit chaque pièce dans son propre appel et ne peut pas voir que les deux ne s'accordent pas. Un additif qui en parle tranche."""
from __future__ import annotations

import re
from typing import Collection, Iterator, NamedTuple, Optional

from models.project import TYPE_ADDITIF, TYPE_AE

PORTEUSES = ("rc", TYPE_AE, "ccap")
_NOMBRE = r"\b(\d{1,3})\s*\)?\s*(?:\([^)\n]{1,30}\)\s*)?(jour|mois)s?\b"
_DITE = re.compile(
    rf"(?:\bvalidite\b[^.]{{0,40}}\boffres?\b|\boffres?\b[^.]{{0,60}}\b(?:valid(?:ite|es?)|valables?|lie(?:nt)?)\b"
    rf"|\b(?:(?:liee?|engagee?|tenue?)s?\s+par|(?:delai|duree)\s+d.engagement\s+(?:de|par)(?=\s+(?:l.|leurs?\s|son\s|ses\s|mon\s|[nv]otre\s))|maint(?:enir|ien\w*))\b[^.]{{0,30}}\boffres?\b)[^.]{{0,160}}?{_NOMBRE}")
_AUTRE_DUREE = re.compile(r"\b(?:attestations?|certificats?|extraits?|kbis|paiement|garantie|caution|moins de|questions?|renseignements?)\b")
_ECART = 5              # « 6 mois » et « 182 jours » disent la même chose


class Duree(NamedTuple):
    jours: int
    ecrite: str         # « 6 mois », « 120 jours »
    debut: int
    fin: int


class Dite(NamedTuple):
    type: str
    nom: str
    ecrite: str
    source: dict


def durees(norm: str) -> Iterator[Duree]:
    """Celles d'un texte en minuscules sans accents."""
    for m in _DITE.finditer(norm):
        nombre, mois = int(m[1]), m[2] == "mois"
        if nombre and not _AUTRE_DUREE.search(m[0]):
            yield Duree(nombre * 30 if mois else nombre, f"{nombre} mois" if mois else f"{nombre} jour{'s' if nombre > 1 else ''}", *m.span())


def meme(a: int, b: int) -> bool:
    return abs(a - b) <= _ECART


def desaccord(pieces: Collection) -> Optional[tuple[Dite, Dite]]:
    """Les deux premières pièces qui n'écrivent pas la même durée, le règlement d'abord ; None quand elles s'accordent ou qu'un additif en parle."""
    from services.critical_fields import source_du_passage, textes_normalises
    if any(True for _, _, norm in textes_normalises(pieces, (TYPE_ADDITIF,)) for _ in durees(norm)):
        return None
    premiere, jours = None, 0
    for piece, texte, norm in textes_normalises(pieces, PORTEUSES):
        if (lue := next(durees(norm), None)) is None:
            continue
        dite = Dite(piece.type, piece.file_name, lue.ecrite, source_du_passage(piece, texte, lue.debut, lue.fin))
        if premiere is None:
            premiere, jours = dite, lue.jours
        elif not meme(jours, lue.jours):
            return premiere, dite
    return None
