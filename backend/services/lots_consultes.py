"""Les lots que cette consultation attribue, quand le règlement en liste d'autres : « cette opération est divisée en 21 lots, mais seuls les
lots 2, 6, 9 et 20 font l'objet de la présente consultation », « RELANCE DU LOT N° 5 ».

Sur onze règlements réels de ce genre, neuf listent tous les lots de l'opération : une entreprise payait l'analyse d'un lot déjà attribué.
Sans IA. Dans le doute, rien : tous les lots restent proposés."""
from __future__ import annotations

import re
from collections.abc import Collection, Iterator
from itertools import islice
from typing import NamedTuple, Optional

from models.project import types_portant
from services.listes_texte import Texte, ligne_de_sommaire
from services.lots_cites import lots_cites
from services.sans_accents import sans_accents
from services.texte_libre import abreger

_NUM = r"(?:n\s?[°ºo]?s?\.?\s*)?\d{1,2}(?:[a-z](?![a-z]))?(?![\d/])"
_NUMEROS = rf"(?P<numeros>{_NUM}(?:\s*(?:,\s*(?:et\s+)?|;|et\s|&|au?\s|-)\s*(?:les?\s+)?(?:lots?\s+)?{_NUM})*)"
_LOTS = rf"\blot(?P<pluriel>s?)\s+(?:(?:infructueux|restants?|non\s+(?:attribues?|pourvus?))\s+)?{_NUMEROS}"
_CETTE = r"(?:la\s+(?:presente\s+)?|cette\s+)consultation\b"
_DANS_LA_PHRASE = r"(?:(?!\blots?\s+(?:n\W{0,3})?\d)(?:[^.;]|\.(?=\d))){0,160}?"      # sans passer par un autre lot : la liste est juste au-dessus

# « les lots 2, 6, 9 et 20 définis à l'article 1.1 font l'objet de la présente consultation »
_OBJET = re.compile(rf"(?:\bseu\w{{1,8}}\s+)?(?:\bles?\s+)?{_LOTS}{_DANS_LA_PHRASE}\bf(?:ai|on)t\s+l'objet\s+de\s+{_CETTE}")
# « le présent contrat a pour objet le lot n°6 menuiseries extérieures »
_A_POUR_OBJET = re.compile(rf"\b(?:consultation|marche|contrat|accord-cadre)\s+a\s+pour\s+objet\s+les?\s+{_LOTS}")
# « la présente consultation concerne le lot 15 uniquement », « concerne uniquement la relance des lots suivants : »
_CONCERNE = re.compile(r"(?:\b(?:la\s+presente|cette|la)\s+)?\bconsultation\s+(?:ne\s+)?(?:concerne|porte|vise)\b")
_SEULEMENT = re.compile(r"\b(?:uniquement|seulement|exclusivement|seuls?|relance|ne\s+(?:concerne|porte|vise)\s+que)\b")
# « les 3 lots suivants sont concernés par la présente consultation : »
_SUIVANTS = re.compile(rf"(?:\bles?\s+(?:\d+\s+)?)?\blots?\s+suivants?\s+(?:sont|est)\s+concernes?\s+par\s+{_CETTE}[^\n:]{{0,20}}:")
# « RELANCE LOTS 6 et 11 » ; pas « en cas de relance du lot 2 »
_RELANCE = re.compile(rf"\brelance\w*\s+(?:(?:du|des?|pour|les?)\s+){{0,2}}{_LOTS}")
_PEUT_ETRE = re.compile(r"\b(?:en\s+cas|si|pourra\w*|peut|possibilite|eventuel\w*)\b[^.\n]{0,60}$")
# « Le lot 1 Désamiantage ne fait donc pas partie de la présente consultation » ; pas « les percements du lot 3 ne font pas partie de… »
_PAS_ICI = rf"(?:ne\s+f(?:ai|on)t\s+(?:donc\s+)?pas\s+(?:partie\s+de|l'objet\s+de)|n(?:'est|e\s+sont)\s+(?:donc\s+)?pas\s+concernes?\s+par)\s+{_CETTE}"
_RETIRES = re.compile(rf"\bles?\s+{_LOTS}{_DANS_LA_PHRASE}\b{_PAS_ICI}")
_SUITE, _PHRASE = re.compile(r":|[.;](?=\s)"), 300
_UN_LOT = re.compile(rf"\W*(?:lots?\b[\s:–—-]*){{0,2}}(?P<numero>{_NUM})(?=\s*[:.–—-]?\s*[^\W\d_]{{3}})")
_TITRE = re.compile(r"\s*\d{1,2}(?:\.\d{1,2}){1,3}\b|\s*(?:article|chaque\s+lot)\b")
# « 00 Désamiantage – Curage (hors présente consultation) », « Démolition (marché déjà attribué) » : l'intitulé le dit lui-même
_INTITULE = re.compile(r"[(\[-]\s*(?:lot\s+|marche\s+)?(?:hors\s+(?:de\s+)?(?:la\s+)?(?:presente\s+)?(?:consultation|marche)\b|deja\s+attribue\b"
                       r"|ne\s+f(?:ai|on)t\s+pas\s+(?:partie\s+de|l'objet\s+de)\s+(?:la\s+(?:presente\s+)?|cette\s+)consultation\b"
                       r"|(?:non|pas)\s+concerne\w*\s+par\s+(?:la\s+(?:presente\s+)?|cette\s+)consultation\b)")
_LIGNES_DE_LISTE = 40
_REGARDEES = 40
_EXTRAIT = 320


class Consultes(NamedTuple):
    lots: frozenset[str]        # « 2 », « 7b »
    phrase: str                 # celle du règlement


def marquer(pieces: Collection, lots: list[dict]) -> Optional[dict]:
    """Pose `hors_consultation` sur les lots que le règlement n'attribue pas ici, et rend sa phrase. Ils restent dans la liste : les pièces de
    l'opération se rangent avec elle, et le client peut toujours en choisir un."""
    numeros = [str(lot["id"]).removeprefix("lot") for lot in lots]
    dits = lots_consultes([p.extracted_text or "" for p in pieces if p.type in types_portant("rc")], numeros)
    nommes = {numero: lot["nom"] for numero, lot in zip(numeros, lots) if se_dit_hors_consultation(lot.get("nom"))}
    if not dits and (not nommes or len(nommes) == len(lots)):
        return None
    for numero, lot in zip(numeros, lots):
        if numero in nommes or (dits and numero not in dits.lots):
            lot["hors_consultation"] = True
    return {"phrase": dits.phrase if dits else abreger(" ; ".join(nommes.values()), _EXTRAIT)}


def se_dit_hors_consultation(nom: Optional[str]) -> bool:
    """L'intitulé du lot, tel que l'acheteur l'écrit, dit que ce lot n'est pas à prendre ici."""
    return bool(_INTITULE.search(sans_accents(re.sub("[–—]", "-", nom or "")).lower()))


def lots_consultes(reglements: Collection[str], detectes: Collection[str]) -> Optional[Consultes]:
    """`detectes` : les numéros des lots du dossier. None quand le règlement n'en écarte aucun, ou en cite un que le dossier n'a pas."""
    connus = frozenset(detectes)
    for texte in reglements:
        t = Texte(texte)
        for lire in (_dits_l_objet, _dits_concernes, _relances):
            for lots, debut, fin in lire(t):
                if lots and lots < connus:
                    return Consultes(frozenset(lots), abreger(" ".join(t.brut[debut:fin].split()).rstrip(" :"), _EXTRAIT))
                if lots == connus:
                    return None
        for m in islice(_RETIRES.finditer(t.plie), _REGARDEES):
            if (retires := _numeros(t, m)) and retires < connus:
                return Consultes(connus - retires, abreger(" ".join(t.brut[m.start():m.end()].split()), _EXTRAIT))
    return None


def _dits_l_objet(t: Texte) -> Iterator[tuple[set[str], int, int]]:
    for m in islice(_OBJET.finditer(t.plie), _REGARDEES):
        yield _numeros(t, m), *m.span()
    for m in islice(_A_POUR_OBJET.finditer(t.plie), _REGARDEES):
        yield _numeros(t, m), m.start(), t.lignes(m.end(), 1)[0].fin


def _dits_concernes(t: Texte) -> Iterator[tuple[set[str], int, int]]:
    for m in islice(_SUIVANTS.finditer(t.plie), _REGARDEES):
        yield _liste_dessous(t, m.end()), *m.span()
    for m in islice(_CONCERNE.finditer(t.plie), _REGARDEES):
        suite = _SUITE.search(t.plie, m.end(), m.end() + _PHRASE)
        fin = suite.end() if suite else t.lignes(m.end(), 1)[0].fin
        if not _SEULEMENT.search(t.plie, m.start(), fin):
            continue
        if cite := re.compile(_LOTS).search(t.plie, m.end(), fin):
            yield _numeros(t, cite), m.start(), fin
        elif suite and suite[0] == ":" and re.search(r"\blots?\b", t.plie[m.end():fin]):
            yield _liste_dessous(t, fin), m.start(), fin


def _relances(t: Texte) -> Iterator[tuple[set[str], int, int]]:
    for m in islice(_RELANCE.finditer(t.plie), _REGARDEES):
        if not _PEUT_ETRE.search(t.plie, max(0, m.start() - 90), m.start()):
            yield _numeros(t, m), m.start(), t.lignes(m.end(), 1)[0].fin


def _numeros(t: Texte, m: re.Match[str]) -> set[str]:
    """« lots 1, 3 à 5 » : ce qu'en lit `lots_cites` ; d'un singulier (« lot 6 - 15 logements »), le premier numéro."""
    ecrits = t.brut[m.start("numeros"):m.end("numeros")]
    return set(lots_cites(f"lots {ecrits}") or lots_cites(f"lot {ecrits}")) if m["pluriel"] else set(lots_cites(f"lot {ecrits}")[:1])


def _liste_dessous(t: Texte, debut: int) -> set[str]:
    """« Lot n° 6 : Menuiseries… », « 9 Mobilier » : un lot par ligne, dans l'ordre, jusqu'au titre suivant."""
    lots: list[str] = []
    for ligne in t.lignes(debut, _LIGNES_DE_LISTE):
        if lots and (_TITRE.match(ligne.plie) or ligne_de_sommaire(ligne)):
            break
        if not (m := _UN_LOT.match(ligne.plie)) or not (lu := lots_cites(f"lot {ligne.brut[m.start('numero'):m.end('numero')]}")):
            continue
        if lots and _rang(lu[0]) <= _rang(lots[-1]):
            break
        lots.append(lu[0])
    return set(lots)


def _rang(numero: str) -> tuple[int, str]:
    chiffres = re.match(r"\d+", numero)
    return (int(chiffres[0]) if chiffres else 0, numero)
