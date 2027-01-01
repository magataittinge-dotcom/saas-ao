"""Les lots que cite un nom de fichier ou de dossier : « CCTP Lot 02 et 03.pdf », « Lots 1 à 4 », « DPGF lots 1, 3 et 5.xlsx » ; et ceux
qu'une exigence nomme avant ses deux-points (`en_tete`).

Pur : ni base, ni fichier, ni IA. Dans le doute, un lot de trop plutôt qu'un lot oublié : l'analyse de celui-ci se passerait de la
pièce sans que rien ne le dise."""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from string import ascii_lowercase
from typing import NamedTuple, Optional

_LONGUEUR = 300             # un chemin d'archive peut faire 65 000 caractères

# « 3 », « 03 », les sous-lots « 7.1 », « 1a », « 1.A », ou une lettre (« Lot B »). Pas « Lot C.V.C. », ni « LOT A COMPLETER ».
_NUMERO = (r"(?P<num>\d{1,2}(?:\.\d{1,2}|\.?[a-z](?![a-z\d]))?(?!\d)"
           r"|(?-i:[A-M])(?![\w°'’]|[. ](?-i:[A-Z])(?![a-z])| (?:completer|remplir|renseigner|definir|preciser|signer|dater|chiffrer"
           r"|parapher|joindre|fournir|retourner)\b))")
_N = r"(?:n(?:um(?:ero)?)?[o°]?s?[ .-]*|° ?)?"
# « lot » en début de mot (ni « ilot 2 » ni « pilote »), ou collé au sigle d'une pièce : « CCTPLOT03 ».
_LOT = re.compile(rf"(?:(?<![a-z])|(?<=cctp)|(?<=dpgf)|(?<=bpu)|(?<=dqe)|(?<=ccp)|(?<=ae))lot(?:(?P<s>s)|\(s\))?[ .:-]*"
                  rf"(?:(?:techniques|architecturaux|archi|secondaires|separes) )?{_N}{_NUMERO}", re.IGNORECASE)
_SUITE = re.compile(rf"(?P<lien> ?[,;&+-] ?| ?(?:et|jusqu'(?:au|a|>)|au|a|>) ?| )(?P<mot>lots? ?)?{_N}{_NUMERO}", re.IGNORECASE)
_JUSQU_A = frozenset({">", "a", "au", "jusqu'a", "jusqu'au", "jusqu'>"})
_ENCORE_UN_TIRET = re.compile(r" ?- ?\d{1,2}(?!\d)")

# Tous les lots, ou tous sauf un : le numéro cité ne dit pas à qui est la pièce.
_COMMUN = re.compile(r"\btous (?:les )?lots\b|\btout lot\b|\b(?:sauf|hors|excepte) (?:les? )?lots?\b", re.IGNORECASE)

# Ce qui suit un nombre qui n'est pas un lot : « Lot 2 - 12 logements », « Lot 01-02-CCTP », « Lot 3, 12 rue des Lilas ».
_PAS_UN_LOT = re.compile(
    r"[ -]*(?:(?:logements|logts?|lgts|maisons|villas|pavillons|appartements|batiments|etages|niveaux|classes|salles|places|lits|chambres"
    r"|tranches|phases|variantes|options|annexes|planches|pages|pieces|mois|ans|jours|semaines|ml|m[23]?|cm|mm|km|kw\w*|kva|h|bis|ter"
    r"|rue|avenue|av|place|boulevard|bd|chemin|allee|impasse|route|quai|square|cours"
    r"|cctp|cctg|ccap|ccp|c?dpgf|dqe|bpu|ae|acte|attri\w*|dc\d|rc|cadre|plans?|coupes?|notice|annexe|memoire|planning|attestation"
    r"|descriptif)(?![a-z])|%)", re.IGNORECASE)
# « Macrolot Fluide_2a_CVC », « MACRO-LOT FLUIDE 02a CVC » : le nom passe devant le numéro.
_MACRO_LOT = re.compile(rf"\bmacro ?-? ?(lots?)\b(?:(?: [^\W\d_]{{3,}}){{1,3}}(?= \d{{1,2}}[a-z]?(?![a-z\d])(?!{_PAS_UN_LOT.pattern})))?", re.IGNORECASE)
_DATE = re.compile(
    r"(?<!\d)(?:\d{1,2}([-./ ])\d{1,2}\1(?:19|20)\d{2}|(?:0[1-9]|1[0-2])[-./](?:19|20)\d{2}|(?:19|20)\d{2}([-./ ]?)\d{2}\2\d{2}"
    r"|\d{1,2}(?:er)? ?(?:janv|fevr|mars|avr|mai|juin|juil|aout|sept|oct|nov|dec)[a-z]*)(?!\d)", re.IGNORECASE)


def lots_cites(nom: str) -> list[str]:
    """Leurs numéros, sans zéro de tête : « Lot 02 et 03 » → ['2', '3'], « Lots 1 à 3 » → ['1', '2', '3'], « Lot 7.1 » → ['7a'],
    « Lot B » → ['2']. Aucun si le nom n'en cite pas, ou les dit tous."""
    return [_canonique(rang) for rang in _lus(nom)]


def intitule(noms: Iterable[str]) -> str:
    """Les lots que citent ces noms, sans le reste : « LOT 03 - FACADES » → « Lot 3 », avec « Lot 4 » → « Lots 3 et 4 », « LOT B » → « Lot B ».
    `lots_cites` y relit les mêmes."""
    ecrits = {rang: ecrit for nom in noms for rang, ecrit in _lus(nom).items()}
    suites: list[list[tuple[int, int]]] = []                # [[1, 2, 3], [5]]
    for rang in sorted(ecrits):
        if suites and rang == _suivant(suites[-1][-1]):
            suites[-1].append(rang)
        else:
            suites.append([rang])
    parts = [part for suite in suites for part in (
        [f"{ecrits[suite[0]]} à {ecrits[suite[-1]]}"] if len(suite) > 2 else [ecrits[rang] for rang in suite])]
    if len(ecrits) < 2:
        return f"Lot {parts[0]}" if parts else ""
    return "Lots " + (f"{', '.join(parts[:-1])} et {parts[-1]}" if len(parts) > 1 else parts[0])


_CITE = re.compile(r"\b(?:macro-?)?lots?(?![^\W\d_])[^\n\t]{0,60}", re.IGNORECASE)
_TITRE = re.compile(r"(?:^|[\n\t])[^\w\n\t]{0,12}(?:(?:dce|cctp|c?dpgf|bpu|dqe|ae|acte d['’]engagement)[^\w\n\t]{1,5}){0,3}(?P<lot>(?:macro[ -]?)?lot(?![^\W\d_])[^\n\t]{0,60})",
                    re.IGNORECASE)
EN_TETE_DE_PIECE = 2_000       # lettres : une page de garde


def lot_du_titre(texte: str) -> Optional[str]:
    """Le lot qu'une pièce porte en titre, « Lot n° 02 : Peinture » sur une ligne de sa première page, si elle n'en cite aucun autre. Celle du
    lot 2b peut citer le lot 2, dont il est une partie."""
    if (lot := lot_de_la_garde(texte)) is None:
        return None
    siens = {lot, lot.rstrip(ascii_lowercase)}
    return None if any(set(lots_cites(cite)) - siens for cite in {*_CITE.findall(texte)}) else lot


def lot_de_la_garde(texte: str) -> Optional[str]:
    """« CCTP LOT 03 » sur la page de garde, même si la suite cite d'autres lots. Seul, il ne suffit pas : un cahier de plusieurs lots
    s'ouvre aussi sur le premier. Il confirme le numéro que porte déjà le fichier."""
    titre = _TITRE.search(texte, 0, EN_TETE_DE_PIECE)
    lots = lots_cites(titre["lot"]) if titre else []
    return lots[0] if len(lots) == 1 and lots != ["0"] else None


def dit_tous_les_lots(nom: str) -> bool:
    """« Acte d'engagement commun à tous les lots.doc »"""
    return _COMMUN.search(_a_plat(nom)) is not None


def lots_exclus(nom: str) -> list[str]:
    """« Contrat Tout lot sauf 4 et 6.doc », « CCTP commun hors lot 2.pdf » → ['4', '6'], ['2']."""
    dit = _SAUF.search(_a_plat(nom))
    return lots_cites(f"lot {dit['liste']}") if dit else []


class EnTete(NamedTuple):
    """« Lots 4 et 5 (façade) : … » → (['4', '5'], False) ; « Tous les lots sauf le lot 2 : … » → (['2'], True)."""
    lots: list[str]
    sauf: bool


_NUM = r"(?:n[°o]?s?[ .]?)?(?:\d{1,2}(?:\.\d{1,2}|[a-z])?|(?-i:[A-M]))(?!\w)"
_LISTE = rf"{_NUM}(?: ?(?:,|;|&|/|-|>|et|ou|au?)+ ?(?:et )?(?:les? )?(?:lots? )?{_NUM})*"
_ARTICLE = r"(?:(?:les?|du|des) )?"
_SAUF = re.compile(rf"(?:\blots? |\b(?=\w+ {_ARTICLE}lots? ))(?:sauf|hors|excepte) {_ARTICLE}(?:lots? ?)?(?P<liste>{_LISTE})", re.IGNORECASE)
_EN_TETE = re.compile(
    rf"[ *•-]*(?P<pour>pour |concernant )?(?:{_ARTICLE}(?P<vises>lots?(?:\(s\))? ?{_LISTE})"
    rf"|(?:(?:tous )?{_ARTICLE}(?:autres )?lots,? )?(?:sauf|hors|excepte|(?:autres )?que|> l['’]exception) {_ARTICLE}(?P<exclus>lots? ?{_LISTE}))"
    r"(?: (?:uniquement|seulement|exclusivement))?(?P<nom> ?[(-][^:]{0,160})? ?(?P<fin>[:,])", re.IGNORECASE)
_D_AUTRES_LOTS = re.compile(r"\blots?\b|(?:,|\bet|\bou) ?\d{1,2} ?[(-]", re.IGNORECASE)      # « Lot 6 (Fluides) et lots comportant de l'isolation : … »

# « Lots 1 (Désamiantage) et 4 (Couverture) : … », « Lot 01 – Désamiantage et 04 – Couverture : … » : le nom de chacun s'ôte, la liste reste.
_NOM_ENTRE_DEUX = re.compile(r"(?<=\d)(?: ?\([^():]{1,200}\)(?= ?(?:,|;|et\b|ou\b|&|/) ?(?:les? )?(?:lots? )?\d)|"
                             r" ?- ?[^\d:;()]{3,60}?(?= ?(?:,|\bet|\bou|&) ?(?:les? )?(?:lots? )?\d{1,2} ?- ?[^\W\d_]))")


def en_tete(phrase: Optional[str]) -> Optional[EnTete]:
    """Les lots à qui cette phrase s'adresse, quand elle commence par eux, avec leur nom ou sans. None : à tous, ou on ne sait pas
    (« Le lot 1 installe la base vie : … » concerne aussi les autres)."""
    tete, deux_points, suite = _a_plat(phrase or "").partition(":")
    lu = _EN_TETE.match(_NOM_ENTRE_DEUX.sub("", tete) + deux_points + suite)
    if lu is None or (lu["fin"] == "," and not lu["pour"]) or _D_AUTRES_LOTS.search(lu["nom"] or ""):
        return None
    liste = re.sub(r" ?(?:\bou\b|/) ?", " et ", lu["vises"] or lu["exclus"])
    lots = lots_cites(liste)
    tous_lus = {int(n) for n in re.findall(r"(?<!\.)\d+", liste)} <= {int(n) for lot in lots for n in re.findall(r"\d+", lot)}
    return EnTete(lots, lu["vises"] is None) if lots and tous_lus else None


def lots_ecrits(nom: str) -> list[str]:
    """Seulement ceux que le nom écrit : « Lot 02-10 » y vaut les lots 2 et 10, sans ceux de l'intervalle (« Lots 1-5 » reste de 1 à 5)."""
    return [_canonique(rang) for rang in _lus(nom, plages=False)]


def _lus(nom: str, plages: bool = True) -> dict[tuple[int, int], str]:
    """Chaque lot cité, et comment ce nom l'écrit : « 3 », « 7.1 », « 1A », « B »."""
    texte = _a_plat(nom)
    if _COMMUN.search(texte):
        return {}
    sans_dates = _DATE.sub(lambda m: "|" * len(m[0]), texte)
    return {rang: _ecrit(rang, m["num"]) for m in _LOT.finditer(texte) for rang in _enumeration(sans_dates, m, plages)}


def _a_plat(nom: str) -> str:
    """Sans accent, un seul espace, un seul tiret. « à » devient « > » : « 1à 5 » n'est pas le lot 1a."""
    texte = unicodedata.normalize("NFC", (nom or "")[:_LONGUEUR]).replace("à", ">").replace("À", ">")
    texte = "".join(c for c in unicodedata.normalize("NFKD", texte) if not unicodedata.combining(c))
    return _MACRO_LOT.sub(r"\1", re.sub(r"[\s_]+", " ", re.sub("[‐-―−]", "-", texte)))


def _enumeration(texte: str, premier: re.Match, plages: bool = True) -> list[tuple[int, int]]:
    """Le premier numéro et ceux qui le suivent. `plages` : « Lot 1-3 » compte le lot 2 ; « Lots 1-3 » le compte toujours."""
    pluriel, rangs, fin, tiret = bool(premier["s"]), [_rang(premier["num"])], premier.end(), False
    while suite := _SUITE.match(texte, fin):
        rang, lien = _rang(suite["num"]), suite["lien"].strip().lower()
        if suite["num"].isalpha() != premier["num"].isalpha():
            break
        precedent, etait_un_tiret, tiret, fin = rangs[-1], tiret, lien == "-", suite.end()
        if lien in _JUSQU_A:
            if rang <= precedent:
                break
            rangs += _de_a(precedent, rang)
        elif lien in ("et", "&", "+", ";") or suite["mot"] or (pluriel and lien == ","):
            rangs.append(rang)
        elif rang <= precedent or not (pluriel or lien) or (not (pluriel and lien) and _PAS_UN_LOT.match(texte, fin)):
            break
        elif not tiret or etait_un_tiret or _ENCORE_UN_TIRET.match(texte, fin):
            rangs.append(rang)
        elif pluriel or rang[0] == precedent[0] + 1 or (suite["lien"] == "-" and suite["num"][0].isdigit()):
            rangs += _de_a(precedent, rang) if plages or pluriel else [rang]                 # « Lots 1-5 »
        else:
            break
    # « Lots 1 à douze » : un seul numéro compris, la pièce est lue pour tous.
    return [] if pluriel and len(rangs) < 2 else rangs


def _rang(numero: str) -> tuple[int, int]:
    """« 03 » → (3, 0), « 1a » et « 1.1 » → (1, 1), « B » → (2, 0)."""
    if numero.isalpha():
        return ord(numero) - ord("A") + 1, 0
    entier, sous_lot = re.fullmatch(r"(\d+)\.?(\w*)", numero).groups()
    lettre = int(sous_lot) if sous_lot.isdigit() else ord(sous_lot.lower()) - ord("a") + 1 if sous_lot else 0
    return int(entier), lettre if lettre <= 26 else 0


def _de_a(debut: tuple[int, int], fin: tuple[int, int]) -> list[tuple[int, int]]:
    """Ceux qui suivent `debut`, jusqu'à `fin` : 1 et 4 → 2, 3, 4 ; 1a et 1c → 1b, 1c."""
    if debut[0] == fin[0]:
        return [(debut[0], lettre) for lettre in range(debut[1] + 1, fin[1] + 1)]
    return [(n, 0) for n in range(debut[0] + 1, fin[0])] + [fin]


def _suivant(rang: tuple[int, int]) -> tuple[int, int]:
    return (rang[0], rang[1] + 1) if rang[1] else (rang[0] + 1, 0)


def _canonique(rang: tuple[int, int]) -> str:
    return f"{rang[0]}{chr(ord('a') - 1 + rang[1])}" if rang[1] else str(rang[0])


def _ecrit(rang: tuple[int, int], modele: str) -> str:
    if modele.isalpha():
        return chr(ord("A") - 1 + rang[0])
    return f"{rang[0]}.{rang[1]}" if rang[1] and modele[-1].isdigit() else _canonique(rang).upper()
