"""Le tableau collé en image dans un Word : copié d'Excel, il y est un dessin (métafichier EMF) dont les mots restent écrits dedans.

Vu : le cadre de réponse d'une grande ville, où « Thèmes | Résultats attendus » (ce que le jury note, sous-critère par sous-critère) n'était que
neuf images de ce genre ; ni l'analyse ni la rédaction n'en savaient rien. Aucune reconnaissance de caractères : le dessin dit chaque ligne de
texte, où elle est posée et la case qui la borne (MS-EMF, EMR_EXTTEXTOUTW et EMR_INTERSECTCLIPRECT). Une photo n'a pas de mots : rien."""
from __future__ import annotations

import posixpath
import re
import struct
import zipfile
from itertools import combinations, pairwise
from operator import attrgetter
from statistics import mode
from typing import NamedTuple, Optional

_TEXTE, _BORNE, _GARDER, _RENDRE, _ALIGNER, _FIN = 84, 30, 33, 34, 22, 14
_TRANSFORMER = (35, 36)                                     # le dessin tourné ou étiré : on ne sait plus où sont ses mots
_TAILLE_MAX, _TOTAL_MAX, _TEXTES_MAX = 8 * 1024 * 1024, 64 * 1024 * 1024, 5_000
_RELATIONS_MAX = 4 * 1024 * 1024
_SUR_LA_LIGNE, _LIGNE_D_APRES = 0.4, 1.6                    # parts de l'interligne
_PUCE = re.compile(r"\s*(?:[-–—•▪◦*]\s|\d{1,2}[.)]\s)")

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_IMAGES = ("{http://schemas.openxmlformats.org/drawingml/2006/main}blip", "{urn:schemas-microsoft-com:vml}imagedata")
_DESSINS = frozenset(_W + nom for nom in ("drawing", "pict", "object"))


class _Mots(NamedTuple):
    gauche: int
    droite: int
    y: int
    texte: str
    borne: Optional[tuple[int, int]]        # le haut et le bas de la case qui les contient


class _Case(NamedTuple):
    gauche: int
    haut: int
    bas: int
    lignes: list[str]


def rangees(emf: bytes) -> list[list[list[str]]]:
    """Le tableau que dessine ce métafichier : ses rangées, leurs cases, les paragraphes de chacune. Une case fusionnée, à côté de plusieurs
    rangées, en fait une à elle, au-dessus des leurs."""
    mots, en_place = _mots(emf)
    if not en_place:
        return [[[m.texte.strip()]] for m in mots]
    cases = _cases(mots)
    fusionnees = [c for c in cases if any(a.bas <= b.haut or b.bas <= a.haut for a, b in combinations([x for x in cases if x is not c and _dans(x, c)], 2))]
    sortie = [(c.haut, 0, [c]) for c in fusionnees]
    for case in sorted((c for c in cases if c not in fusionnees), key=lambda c: (c.haut + c.bas, c.gauche)):
        if sortie and sortie[-1][1] and any(_dans(case, c) or _dans(c, case) for c in sortie[-1][2]):
            sortie[-1][2].append(case)
        else:
            sortie.append((case.haut, 1, [case]))
    return [[_paragraphes(c.lignes) for c in sorted(rang, key=attrgetter("gauche"))] for _, _, rang in sorted(sortie, key=lambda r: r[:2])]


def _dans(case: _Case, autre: _Case) -> bool:
    return autre.haut <= (case.haut + case.bas) / 2 <= autre.bas


def _mots(emf: bytes) -> tuple[list[_Mots], bool]:
    """Chaque texte du dessin, dans l'ordre où il est posé, et si leurs places se comparent."""
    lus: list[_Mots] = []
    borne, gardees, aligne, en_place, i = None, [], 0, True, 0
    while i + 8 <= len(emf) and len(lus) < _TEXTES_MAX:
        genre, taille = struct.unpack_from("<II", emf, i)
        if taille < 8 or i + taille > len(emf) or genre == _FIN:
            break
        if genre == _GARDER:
            gardees.append(borne)
        elif genre == _RENDRE and gardees:
            borne = gardees.pop()
        elif genre == _BORNE and taille >= 24:
            haut, bas = struct.unpack_from("<i4xi", emf, i + 12)
            borne = (haut, bas) if borne is None else (max(haut, borne[0]), min(bas, borne[1]))
        elif genre == _ALIGNER and taille >= 12:
            aligne = struct.unpack_from("<I", emf, i + 8)[0] & 6
        elif genre in _TRANSFORMER:
            en_place = False
        elif genre == _TEXTE and taille >= 76:
            x, y, combien, ou = struct.unpack_from("<iiII", emf, i + 36)
            pas = struct.unpack_from("<I", emf, i + 72)[0]
            if ou >= 76 and ou + 2 * combien <= taille:
                texte = emf[i + ou:i + ou + 2 * combien].decode("utf-16-le", "ignore").replace("\0", "")
                large = sum(struct.unpack_from(f"<{combien}I", emf, i + pas)) if 76 <= pas and pas + 4 * combien <= taille else 8 * combien
                x -= large // 2 if aligne == 6 else large if aligne == 2 else 0
                if texte.strip():
                    lus.append(_Mots(x, x + large, y, texte, borne))
        i += taille
    return lus, en_place


def _cases(mots: list[_Mots]) -> list[_Case]:
    """Les mots posés à la suite dans une même case : sur la ligne, ou à la ligne d'après."""
    sauts = [b.y - a.y for a, b in pairwise(mots) if b.y > a.y and b.borne == a.borne]
    interligne = mode(sauts) if sauts else 20
    groupes: list[list[_Mots]] = []
    for m in mots:
        d_avant = groupes[-1][-1] if groupes else None
        if d_avant is not None and m.borne == d_avant.borne:
            descend = m.y - d_avant.y
            a_la_suite = abs(descend) <= _SUR_LA_LIGNE * interligne and -interligne <= m.gauche - d_avant.droite <= interligne
            dessous = _SUR_LA_LIGNE * interligne < descend <= _LIGNE_D_APRES * interligne and any(
                m.gauche < autre.droite and autre.gauche < m.droite for autre in groupes[-1])
            if a_la_suite or dessous:
                groupes[-1].append(m)
                continue
        groupes.append([m])
    # la borne de tout le dessin n'est pas celle d'une case
    vagues = {a[0].borne for a, b in combinations(groupes, 2) if a[0].borne == b[0].borne and (a[-1].y < b[0].y or b[-1].y < a[0].y)}
    sortie = []
    for groupe in groupes:
        borne = groupe[0].borne
        haut, bas = borne if borne is not None and borne not in vagues else (groupe[0].y, groupe[-1].y + interligne)
        lignes: list[list[_Mots]] = []
        for m in groupe:
            if lignes and abs(m.y - lignes[-1][-1].y) <= _SUR_LA_LIGNE * interligne:
                lignes[-1].append(m)
            else:
                lignes.append([m])
        sortie.append(_Case(min(m.gauche for m in groupe), haut, bas, [" ".join("".join(m.texte for m in ligne).split()) for ligne in lignes]))
    return sortie


def _paragraphes(lignes: list[str]) -> list[str]:
    """Les lignes coupées par la largeur de la case reprennent leur phrase ; une puce en ouvre une autre."""
    sortie: list[str] = []
    for ligne in lignes:
        if sortie and not _PUCE.match(ligne):
            colle = re.search(r"[^\W\d_]-$", sortie[-1]) and ligne[:1].islower()          # « sous-critère »
            sortie[-1] += ligne if colle else f" {ligne}"
        else:
            sortie.append(ligne)
    return sortie


class Images:
    """Les métafichiers d'un Word ouvert, lus à la demande."""

    def __init__(self, archive: zipfile.ZipFile, partie: str, parseur) -> None:
        self._archive, self._reste, self._lues = archive, _TOTAL_MAX, {}
        self._cibles = _cibles(archive, partie, parseur)

    def en_tableaux(self, bloc) -> None:
        """Derrière chaque dessin du bloc, le tableau qu'il montre, comme le texte d'une zone de texte."""
        for image in [x for x in bloc.iter(*_IMAGES)] if self._cibles else ():
            if (cible := self._cibles.get(image.get(f"{_R}embed") or image.get(f"{_R}id") or "")) and (lues := self._rangees(cible)):
                dessin = next((a for a in image.iterancestors() if a.tag in _DESSINS), None)
                if dessin is not None:
                    dessin.addnext(_zone(bloc, lues))

    def _rangees(self, cible: str) -> list[list[list[str]]]:
        if cible not in self._lues:
            self._lues[cible] = []
            try:
                taille = self._archive.getinfo(cible).file_size
                if taille <= min(_TAILLE_MAX, self._reste):
                    self._reste -= taille
                    self._lues[cible] = rangees(self._archive.read(cible))
            except (KeyError, struct.error, zipfile.BadZipFile):                     # un dessin illisible reste un dessin
                pass
        return self._lues[cible]


def _cibles(archive: zipfile.ZipFile, partie: str, parseur) -> dict[str, str]:
    from lxml import etree

    dossier, nom = posixpath.split(partie)
    try:
        info = archive.getinfo(f"{dossier}/_rels/{nom}.rels" if dossier else f"_rels/{nom}.rels")
    except KeyError:
        return {}
    if info.file_size > _RELATIONS_MAX:
        return {}
    liens = etree.fromstring(archive.read(info), parser=parseur)
    return {lien.get("Id"): posixpath.normpath(posixpath.join(dossier, lien.get("Target")) if not lien.get("Target").startswith("/") else lien.get("Target")[1:])
            for lien in liens if (lien.get("Target") or "").lower().endswith(".emf") and lien.get("TargetMode") != "External"}


def _zone(bloc, lues: list[list[list[str]]]):
    zone = bloc.makeelement(f"{_W}txbxContent")
    tableau = zone.makeelement(f"{_W}tbl")
    zone.append(tableau)
    for rang in lues:
        rangee = tableau.makeelement(f"{_W}tr")
        tableau.append(rangee)
        for paragraphes in rang:
            case = rangee.makeelement(f"{_W}tc")
            rangee.append(case)
            for texte in paragraphes:
                p = case.makeelement(f"{_W}p")
                case.append(p)
                passage = p.makeelement(f"{_W}r")
                p.append(passage)
                t = passage.makeelement(f"{_W}t")
                t.text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff\ud800-\udfff]", "", texte)
                passage.append(t)
    return zone
