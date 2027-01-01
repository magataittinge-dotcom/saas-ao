"""Un cahier des charges de tous les lots en un seul fichier, ramené au lot choisi.

Un CCTP de deux cent quarante pages réunit parfois les prescriptions communes et les clauses de dix lots. Lu en entier pour un seul, il coûte
dix fois trop, noie ses clauses sous celles des autres, et leur prête les siennes. Ses pages disent souvent leur lot : la ligne qui revient en
haut ou en bas de chacune (« CCTP DCE LOT 10 VRD et espaces verts »). Il se lit alors en deux pièces : les pages du lot, suivies de ce que les
clauses des autres mettent à sa charge (« regards en sorties de façades à la charge du lot VRD »), et les pages d'aucun lot.

Dans le doute, le cahier entier : un lot oublié ne se verrait pas. Module pur : ni base, ni fichier, ni modèle."""
from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from itertools import groupby
from typing import Any, NamedTuple, Optional

from models.project import types_portant
from services.ai.dtu_autorises import LotCible, _mots
from services.document_tagger import est_commune, rattache_au_lot
from services.lots_cites import lots_cites
from services.titre_de_piece import PAGE

_LONG = 60_000                  # signes : un cahier plus court se lit d'un coup, en entier
_EN_HAUT, _EN_BAS = 8, 4        # lignes d'une page où se lit celle qui revient
_LIGNE_MAX = 160
_PREMIERES_PAGES = 3            # une couverture, un sommaire : le lot d'une suite de pages s'y annonce
_LOT_DIT = re.compile(r"\blots?\b[\s\"«»“”'’:°n(-]{0,6}(?P<suite>\w[^\n;:]{0,60})", re.IGNORECASE)
_MOTS_DU_LOT = 5                # « lot Voirie Réseaux Divers et espaces verts »
_AVANT, _APRES = 250, 500       # signes autour d'une mention : la phrase, et la liste qu'elle annonce
_AILLEURS_MAX = 25_000
_AILLEURS = ("=== CE QUE LES CLAUSES DES AUTRES LOTS DISENT DU LOT {} (même pièce ; « le présent lot » y désigne l'autre lot : n'en retiens "
             "que ce qui revient au lot {}, ou ce qui le touche) ===")


class _Partage(NamedTuple):
    commun: str
    du_lot: str


class _Part:
    """Une partie d'une pièce, qui se lit comme elle."""

    def __init__(self, piece: Any, texte: str, lots: list[str]) -> None:
        self._piece, self.extracted_text, self.related_lots = piece, texte, lots

    def __getattr__(self, nom: str) -> Any:
        return getattr(self._piece, nom)


def separer(pieces: Iterable, cible: Optional[LotCible]) -> list:
    """Les pièces du dossier, chaque cahier de tous les lots remplacé par les pages de ce lot, puis par celles d'aucun (rangées comme une
    pièce du lot 00)."""
    rendues: list = []
    for piece in pieces:
        partage = _partager(piece, cible)
        rendues += [_Part(piece, partage.du_lot, [cible.numero])] if partage else [piece]
        if partage and partage.commun:
            rendues.append(_Part(piece, partage.commun, ["0"]))
    return rendues


def _partager(piece: Any, cible: Optional[LotCible]) -> Optional[_Partage]:
    texte = getattr(piece, "extracted_text", None) or ""
    if cible is None or not cible.autres or len(texte) < _LONG or piece.type not in types_portant("cctp") or not est_commune(piece.related_lots):
        return None
    pages = texte.split(PAGE)
    lots = _lots_des_pages(pages, [cible.numero, *(numero for numero, _nom in cible.autres)])
    if cible.numero not in lots:
        return None
    siennes, ailleurs = [page for page, lot in zip(pages, lots) if lot == cible.numero], _a_sa_charge(pages, lots, cible)
    if ailleurs:
        siennes += [_AILLEURS.format(cible.numero, cible.numero), *ailleurs]
    return _Partage(PAGE.join(page for page, lot in zip(pages, lots) if lot is None).strip("\n"), PAGE.join(siennes))


# ─── Le lot de chaque page ────────────────────────────────────────────────────

def _lots_des_pages(pages: list[str], numeros: list[str]) -> list[Optional[str]]:
    """Le lot que dit la ligne qui revient au bord de chaque page, ou None. Aucun si les pages d'un même lot ne se suivent pas : ce qui
    revient n'est alors pas le titre d'une partie."""
    bords = [_bords(page, numeros) for page in pages]
    lots: list[Optional[str]] = []
    for n, siens in enumerate(bords):
        voisins = (bords[n - 1] if n else set()) | (bords[n + 1] if n + 1 < len(bords) else set())
        dits = {lot for lot, _ligne in siens & voisins}
        lots.append(dits.pop() if len(dits) == 1 else None)
    suites = list(_suites(lots))
    for (avant, _, fin), (_rien, debut, apres), (suivant, _, _) in zip(suites, suites[1:], suites[2:]):
        if _rien is None and avant and suivant:
            lots[debut:apres] = [avant if avant == suivant else _annonce(pages[fin:apres], avant, suivant, numeros)] * (apres - debut)
    nommes = [lot for lot, _, _ in _suites(lots) if lot]
    return lots if len(nommes) == len(set(nommes)) > 1 else [None] * len(pages)


def lots_par_page(texte: str) -> list[Optional[str]]:
    """Le lot de chaque page d'un cahier de tous les lots, parmi ceux que le bord de ses pages nomme ; None pour une page commune, ou partout si
    les pages ne disent pas leur lot."""
    pages = texte.split(PAGE)
    numeros = {cites[0] for page in pages for ligne in _lignes_du_bord(page) if len(ligne) <= _LIGNE_MAX and len(cites := lots_cites(ligne)) == 1}
    return _lots_des_pages(pages, sorted(numeros, key=_rang))


def _lignes_du_bord(page: str) -> set[str]:
    lignes = [ligne.strip() for ligne in page.split("\n") if ligne.strip()]
    return {*lignes[:_EN_HAUT], *lignes[-_EN_BAS:]}


def _bords(page: str, numeros: list[str]) -> set[tuple[str, str]]:
    """(lot, ligne sans ses chiffres) des lignes du bord de la page qui ne nomment qu'un lot, « Page 3 / 12 » à part."""
    return {(lot, re.sub(r"\d+", "", ligne)) for ligne in _lignes_du_bord(page) if (lot := _seul_lot(ligne, numeros))}


def _seul_lot(ligne: str, numeros: list[str]) -> Optional[str]:
    if len(ligne) > _LIGNE_MAX or len(cites := lots_cites(ligne)) != 1:
        return None
    return next((numero for numero in numeros if rattache_au_lot(cites[0], numero, numeros)), None)


def _suites(lots: list[Optional[str]]) -> Iterator[tuple[Optional[str], int, int]]:
    """(lot, première page, page qui suit la dernière) de chaque suite de pages du même lot."""
    debut = 0
    for lot, groupe in groupby(lots):
        fin = debut + len(list(groupe))
        yield lot, debut, fin
        debut = fin


def _annonce(pages: list[str], avant: str, suivant: str, numeros: list[str]) -> Optional[str]:
    """Le lot de pages qui ne le disent pas à leur bord, entre celles des lots 8 et 10 : le 9, si leurs premières pages ne nomment que lui."""
    entre = {n for n in numeros if _rang(avant) < _rang(n) < _rang(suivant)}
    dits = {lot for page in pages[:_PREMIERES_PAGES] for ligne in page.split("\n") if (lot := _seul_lot(ligne.strip(), numeros))}
    return dits.pop() if len(entre) == 1 and dits == entre else None


def _rang(numero: str) -> tuple[int, str]:
    chiffres = re.match(r"\d*", numero)[0]
    return int(chiffres or 0), numero[len(chiffres):]


# ─── Ce que les autres lots disent de lui ─────────────────────────────────────

def _a_sa_charge(pages: list[str], lots: list[Optional[str]], cible: LotCible) -> list[str]:
    """Les passages des pages des autres lots qui nomment celui-ci, chacun sous la page d'où il vient."""
    passages, reste = [], _AILLEURS_MAX
    for n, (page, lot) in enumerate(zip(pages, lots), 1):
        if lot in (None, cible.numero):
            continue
        for debut, fin in _autour(page, [m.start() for m in _LOT_DIT.finditer(page) if _le_nomme(m["suite"], cible)]):
            passage = page[debut:fin].strip()
            if len(passage) > reste:
                return passages
            reste -= len(passage)
            passages.append(f"[Page {n}, clauses du lot {lot}]\n{passage}")
    return passages


def _autour(page: str, mentions: list[int]) -> list[tuple[int, int]]:
    """Les lignes entières qui entourent ces mentions ; deux passages qui se touchent n'en font qu'un."""
    trouves: list[tuple[int, int]] = []
    for place in mentions:
        debut = page.rfind("\n", 0, max(0, place - _AVANT)) + 1
        fin = page.find("\n", place + _APRES)
        fin = len(page) if fin < 0 else fin
        if trouves and debut <= trouves[-1][1]:
            debut = trouves.pop()[0]
        trouves.append((debut, fin))
    return trouves


def _le_nomme(suite: str, cible: LotCible) -> bool:
    """« 10 », « VRD », « Voirie Réseaux Divers » désignent le lot 10, « Voiries Réseaux Divers - Espaces Verts » ; « technique » aucun."""
    if (cites := lots_cites(f"lot {suite}")):
        return cible.numero in cites
    mots = suite.split()[:_MOTS_DU_LOT]
    siens, autres = _mots(cible.designation), [_mots(nom) for _numero, nom in cible.autres]
    return any(dits <= siens and not any(dits <= d_un_autre for d_un_autre in autres)
               for n in range(1, len(mots) + 1) if (dits := _mots(" ".join(mots[:n]))))
