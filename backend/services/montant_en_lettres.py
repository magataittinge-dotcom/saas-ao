"""Les montants écrits en toutes lettres dans un acte d'engagement rempli : « cinq mille six cent vingt-cinq euros et trente-six centimes ».

L'acheteur demande souvent le prix deux fois, en chiffres et en lettres, et bien des règlements font passer les lettres devant : un oubli
s'y voit mal et se paie cher. Un nombre n'est lu que s'il s'écrit ainsi (`_en_mots` refait ce qui a été lu) ; au moindre mot inconnu devant
lui, rien n'est dit. Ni modèle, ni réseau."""
import re
from itertools import pairwise
from typing import Iterable, Iterator, NamedTuple, Optional

from services.sans_accents import sans_accents

_UNITES = "zero un deux trois quatre cinq six sept huit neuf dix onze douze treize quatorze quinze seize".split()
_DIZAINES = {"vingt": 20, "trente": 30, "quarante": 40, "cinquante": 50, "soixante": 60}
_ECHELLES = {"mille": 10 ** 3, "million": 10 ** 6, "milliard": 10 ** 9}
_PETITS = {mot: n for n, mot in enumerate(_UNITES)} | _DIZAINES
_NOMBRE = {*_PETITS, *_ECHELLES, "cent"}
_VARIANTES = {"une": "un", "vingts": "vingt", "cents": "cent", "milles": "mille", "mil": "mille", "millions": "million", "milliards": "milliard"}
_EUROS, _CENTIMES = {"euro", "euros", "eur"}, {"centime", "centimes", "cts", "ct"}
# Ce qui peut précéder le nombre sans en être un morceau mal écrit (« quarente deux euros »).
_DEVANT = {"lettre", "lettres", "soit", "de", "d", "a", "est", "somme", "montant", "ht", "ttc", "taxe", "taxes", "comprise", "comprises", "global",
           "forfaitaire", *_EUROS}
_MOTS = re.compile(r"[a-z]+|\d+|[^\s\w-]")
_PROCHE = 4             # mots entre « en lettres » et le nombre


def _en_mots(n: int) -> list[str]:
    """`n` en toutes lettres, sans « et » ni pluriel."""
    for mot, echelle in (("milliard", 10 ** 9), ("million", 10 ** 6), ("mille", 1000), ("cent", 100)):
        if n >= echelle:
            devant = [] if n // echelle == 1 and echelle <= 1000 else _en_mots(n // echelle)
            return [*devant, mot, *(_en_mots(n % echelle) if n % echelle else [])]
    if n < 17:
        return [_UNITES[n]]
    if n < 20:
        return ["dix", _UNITES[n - 10]]
    if n >= 80:
        return ["quatre", "vingt", *(_en_mots(n - 80) if n > 80 else [])]
    dizaine = min(n // 10 * 10, 60)
    return [next(mot for mot, valeur in _DIZAINES.items() if valeur == dizaine), *(_en_mots(n - dizaine) if n > dizaine else [])]


def _valeur(mots: list[str]) -> Optional[int]:
    total = courant = 0
    for mot in mots:
        if mot in _ECHELLES:
            total, courant = total + (courant or 1) * _ECHELLES[mot], 0
        elif mot == "cent":
            courant = (courant or 1) * 100
        else:
            courant += 76 if mot == "vingt" and courant % 100 == 4 else _PETITS[mot]          # quatre-vingts
    n = total + courant
    return n if n < 10 ** 12 and _en_mots(n) == mots else None


class _Suite(NamedTuple):
    """Des mots de nombre qui se suivent, le mot qui les précède et celui qui les coupe."""
    devant: str
    mots: list[str]
    apres: str
    demandee: bool          # « en lettres » vient d'être écrit


def _suites(texte: str) -> Iterator[_Suite]:
    mots: list[str] = []
    dernier, depuis, demandee = "", _PROCHE, False
    for trouve in _MOTS.finditer(sans_accents(texte.replace("€", " euros ")).lower()):
        mot = _VARIANTES.get(trouve[0], trouve[0])
        depuis += mot[0].isalnum() and mot not in _NOMBRE
        if mot == "et":                             # « vingt et un », « mille euros et dix centimes » : il ne coupe rien
            continue
        if mot in _NOMBRE:
            demandee = depuis < _PROCHE and dernier not in ("de", "d")         # « une pénalité de cent euros »
            mots.append(mot)
            continue
        if mots:
            yield _Suite(dernier, mots, mot, demandee)
            mots = []
        if mot[0].isalnum():
            dernier = mot
        if mot.startswith("lettre"):
            depuis = 0
    if mots:
        yield _Suite(dernier, mots, "", demandee)


def _centimes(suite: Optional[_Suite], euros: str) -> Optional[int]:
    """« … euros et trente-six centimes », ou « cents »."""
    if suite is None or suite.devant != euros:
        return None
    mots = suite.mots if suite.apres in _CENTIMES else suite.mots[:-1] if suite.mots[-1] == "cent" else []
    n = _valeur(mots) if mots else None
    return n if n is not None and n < 100 else None


def lire(texte: str) -> list[tuple[int, Optional[int], bool]]:
    """Les montants d'au moins cent euros : les euros, les centimes s'ils sont dits, et si le formulaire les demandait « en lettres »."""
    lus = []
    for suite, suivante in pairwise([*_suites(texte), None]):
        en_euros = suite.apres in _EUROS
        seul = suite.devant.startswith("lettre") and not (suite.apres.isalpha() and suite.apres not in _DEVANT)       # « en lettres : cinq mille »
        if not (en_euros or seul) or suite.devant and suite.devant not in _DEVANT and not suite.devant[0].isdigit():
            continue
        if (n := _valeur(suite.mots)) is not None and n >= 100:
            lus.append((n, _centimes(suivante, suite.apres) if en_euros else None, suite.demandee))
    return lus


def sans_chiffres(texte: str, trame: str, nombres: Iterable[float]) -> list[float]:
    """Les montants en lettres qu'aucun nombre du formulaire ne redit. Ceux que l'acheteur avait imprimés ne comptent pas ; sans sa trame,
    seul compte celui que le formulaire demande « en lettres »."""
    imprimes = {montant[:2] for montant in lire(trame)}
    centimes = {round(n * 100) for n in nombres}
    entiers = {c // 100 for c in centimes}
    seuls = [n + (c or 0) / 100 for n, c, demande in lire(texte) if (n, c) not in imprimes and (demande or imprimes or trame.strip())
             and (n not in entiers if c is None else n * 100 + c not in centimes)]
    return list(dict.fromkeys(seuls))[:4]
