"""Les lots que cite un nom de fichier ou de dossier : « CCTP Lot 02 et 03.pdf », « Lots 1 à 4 », « DPGF lots 1, 3 et 5.xlsx ».

Pur : ni base, ni fichier, ni IA. Dans le doute, un lot de trop plutôt qu'un lot oublié : l'analyse de celui-ci se passerait de la
pièce sans que rien ne le dise."""
from __future__ import annotations

import re
import unicodedata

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
_COMMUN = re.compile(r"\btous (?:les )?lots\b|\b(?:sauf|hors|excepte) (?:les? )?lots?\b", re.IGNORECASE)

# Ce qui suit un nombre qui n'est pas un lot : « Lot 2 - 12 logements », « Lot 01-02-CCTP », « Lot 3, 12 rue des Lilas ».
_PAS_UN_LOT = re.compile(
    r"[ -]*(?:(?:logements|logts?|lgts|maisons|villas|pavillons|appartements|batiments|etages|niveaux|classes|salles|places|lits|chambres"
    r"|tranches|phases|variantes|options|annexes|planches|pages|pieces|mois|ans|jours|semaines|ml|m[23]?|cm|mm|km|kw\w*|kva|h|bis|ter"
    r"|rue|avenue|av|place|boulevard|bd|chemin|allee|impasse|route|quai|square|cours"
    r"|cctp|cctg|ccap|ccp|c?dpgf|dqe|bpu|ae|acte|attri\w*|dc\d|rc|cadre|plans?|coupes?|notice|annexe|memoire|planning|attestation"
    r"|descriptif)(?![a-z])|%)", re.IGNORECASE)
_DATE = re.compile(
    r"(?<!\d)(?:\d{1,2}([-./ ])\d{1,2}\1(?:19|20)\d{2}|(?:0[1-9]|1[0-2])[-./](?:19|20)\d{2}|(?:19|20)\d{2}([-./ ]?)\d{2}\2\d{2}"
    r"|\d{1,2}(?:er)? ?(?:janv|fevr|mars|avr|mai|juin|juil|aout|sept|oct|nov|dec)[a-z]*)(?!\d)", re.IGNORECASE)


def lots_cites(nom: str) -> list[str]:
    """Leurs numéros, sans zéro de tête : « Lot 02 et 03 » → ['2', '3'], « Lots 1 à 3 » → ['1', '2', '3'], « Lot 7.1 » → ['7a'],
    « Lot B » → ['2']. Aucun si le nom n'en cite pas, ou les dit tous."""
    texte = _a_plat(nom)
    if _COMMUN.search(texte):
        return []
    sans_dates = _DATE.sub(lambda m: "|" * len(m[0]), texte)
    return list(dict.fromkeys(_canonique(rang) for m in _LOT.finditer(texte) for rang in _enumeration(sans_dates, m)))


def _a_plat(nom: str) -> str:
    """Sans accent, un seul espace, un seul tiret. « à » devient « > » : « 1à 5 » n'est pas le lot 1a."""
    texte = unicodedata.normalize("NFC", (nom or "")[:_LONGUEUR]).replace("à", ">").replace("À", ">")
    texte = "".join(c for c in unicodedata.normalize("NFKD", texte) if not unicodedata.combining(c))
    return re.sub(r"[\s_]+", " ", re.sub("[‐-―−]", "-", texte))


def _enumeration(texte: str, premier: re.Match) -> list[tuple[int, int]]:
    """Le premier numéro et ceux qui le suivent."""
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
            rangs += _de_a(precedent, rang)                 # « Lots 1-5 »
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


def _canonique(rang: tuple[int, int]) -> str:
    return f"{rang[0]}{chr(ord('a') - 1 + rang[1])}" if rang[1] else str(rang[0])
