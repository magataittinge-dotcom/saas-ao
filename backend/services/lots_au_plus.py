"""Combien de lots au plus une même entreprise peut demander, ou se voir attribuer : « Un même candidat pourra se voir attribuer un nombre
maximal de 2 lots », « Possibilité de présenter une offre pour un nombre maximal de 2 lots » (code de la commande publique, L2113-10).

Un règlement sur trente l'écrit, au détour d'une phrase : sans elle, l'entreprise paie l'analyse et rédige pour des lots qu'elle ne peut pas
avoir. Sans IA. Dans le doute, rien."""
from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from itertools import islice
from typing import Optional

from models.project import types_portant
from services.listes_texte import Texte
from services.rc_article import phrase_entiere
from services.texte_libre import abreger

_EN_LETTRES = {"un": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "six": 6, "sept": 7, "huit": 8, "neuf": 9, "dix": 10}
_N = rf"(?P<n>\d{{1,2}}|{'|'.join(_EN_LETTRES)})(?:\s*\(\s*\d{{1,2}}\s*\))?"
_LIMITE = re.compile(
    rf"\b(?:(?:nombre\s+)?maxim(?:al|um)\s+d.\s?|(?:limitee?s?\s+a|limite\s+de|au\s+plus|(?P<nie>plus\s+d.|au[\s-]dela\s+d.|qu.\s?(?:a|pour|sur)?))\s*){_N}\s+(?:seuls?\s+)?lots?\b"
    rf"|\b{_N.replace('<n>', '<avant>')}\s+lots?\s+(?:au\s+)?(?:maximum|plus)\b"
    rf"|\bnombre\s+maxim(?:al|um)\s+de\s+lots?\b[^.;]{{0,140}}?(?:\b(?:a|de|est)|:|=)\s*{_N.replace('<n>', '<fixe>')}\b(?=\s*(?:lots?\b|[.,;)]|\n|$))")
_NEGATION = re.compile(r"\b(?:ne|nul|aucun)\b|\bn.")
_GESTES = re.compile(r"\b(?:(?P<attribuer>attribu\w+|titulaires?|remporter)|presenter|soumettre|soumissionner|repondre|remettre|deposer|postuler|candidater|offres?)\b")
_ENTREPRISE = re.compile(r"\b(?:candidats?|soumissionnaires?|entreprises?|operateurs?|concurrents?|titulaires?|offres?|attributaires?)\b")
_DEBUT = re.compile(r"[.;](?=\s)|\n\s*\n")
_PHRASE, _MENTIONS, _EXTRAIT = 260, 60, 320


def _dites(t: Texte) -> Iterator[tuple[str, int, int, int]]:
    """(« attribuer » ou « presenter », combien, et la place du passage)"""
    for m in islice(_LIMITE.finditer(t.plie), _MENTIONS):
        avant = t.plie[max(0, m.start() - _PHRASE):m.start()]
        avant = avant[max((f.end() for f in _DEBUT.finditer(avant)), default=0):]
        dit = avant + m[0]
        gestes = list(_GESTES.finditer(dit))
        ecrit = m["n"] or m["avant"] or m["fixe"]
        combien = int(ecrit) if ecrit.isdigit() else _EN_LETTRES[ecrit]
        if gestes and combien and _ENTREPRISE.search(dit) and (not m["nie"] or _NEGATION.search(avant)):
            yield "attribuer" if gestes[-1]["attribuer"] else "presenter", combien, m.start(), m.end()


def lots_au_plus(pieces: Iterable, nb_lots: int) -> Optional[dict]:
    """Ce que le règlement écrit : `presenter` et `attribuer`, chacun None s'il n'en dit rien, et sa phrase. Une limite qui couvre tous les
    lots n'en est pas une ; deux nombres différents pour le même geste : rien."""
    lus: dict[str, tuple[int, str]] = {}
    for piece in pieces:
        if piece.type not in types_portant("rc") or not piece.extracted_text:
            continue
        t = Texte(piece.extracted_text)
        for geste, combien, debut, fin in _dites(t):
            if lus.setdefault(geste, (combien, abreger(phrase_entiere(t, debut, fin)[0], _EXTRAIT)))[0] != combien:
                return None
    lus = {geste: lu for geste, lu in lus.items() if lu[0] < nb_lots}
    if not lus:
        return None
    return {**{geste: lus.get(geste, (None,))[0] for geste in ("presenter", "attribuer")}, "phrase": next(iter(lus.values()))[1]}
