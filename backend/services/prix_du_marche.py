"""Le prix du marché, lu dans le CCAP ou le règlement : ferme, ferme et actualisable, ou révisable.

Un prix ferme ne bouge plus pendant les travaux. Actualisable, il est mis à jour une fois, si le chantier commence plus de trois mois après la
date où il a été fixé (articles R2112-9 à R2112-11 du code de la commande publique). Révisable, il suit un index du début à la fin. Un titre
(« Révision des prix »), le calendrier « prévisionnel » ou le prix d'un sous-traitant n'en disent rien. Synorix rapporte ce que le contrat
écrit, jamais un avis sur le prix."""
import re
from collections.abc import Collection
from typing import NamedTuple, Optional

from services.critical_fields import source_du_passage, textes_normalises
from services.lots_cites import lots_cites

FERME, ACTUALISABLE, REVISABLE = "ferme", "actualisable", "revisable"
_REGIME = {"f": FERME, "a": ACTUALISABLE, "r": REVISABLE}

_MENTION = re.compile(r"\b(?:fermes?|(?:actualis|revis)(?:ables?|ee?s?))\b")
_FIN_DE_PHRASE = re.compile(r"[.;](?=\s)|\n\s*\n")
_PORTEE = 160                                   # en signes : de quoi remonter au mot « prix »
_SON_PRIX = re.compile(r"\bprix\b(?!.*\b(?:tranche|offre|commande|engagement|candidat|sous.?trait\w*)\b)", re.S)
_NIE = re.compile(r"\b(?:non|ni|pas|nullement|jamais)\s+(?:(?!fermes?\b|mais\b)\w+\s+){0,2}$"
                  r"|\bne\s+(?:peu(?:t|vent)|pourr\w+|ser\w+)\s+(?:(?:en aucun cas|pas|etre)\s+){0,3}$")
_SI = re.compile(r"\b(?:si|lorsqu\w*|quand|en cas de|en l.absence de|dans le cas (?:de|ou))\s+(?:\w+\s+){0,3}prix\b")
# Sur une pièce scannée, Tesseract lit « [ » ou « [ ] » pour une case vide.
_CASE_VIDE = re.compile(r"(?:[☐□❏❑◻]|\[\s*\]?)\s*(?:(?:a|les?|prix|sont)\s+){0,3}(?:fermes?\s+(?:(?:et|mais|non)\s+)?)?$")
# « L'actualisation est effectuée par application d'un coefficient » : la clause elle-même, pas son titre.
_CLAUSE = re.compile(r"\b(?P<mot>revision|actualisation)\b[^.;]{0,90}?\b(?:est|sont|sera|seront|s.effectue|s.applique|s.opere|se fait)\b"
                     r"(?=[^.;]{0,160}\b(?:formule|coefficient|index|indice)\b)")
_FORMULE = re.compile(r"\b(?:P1?|C[nm]?)\s*=\s*[^\n]{0,120}")
_CALCUL = re.compile(r"[/×(]")
_LIGNES_DE_SUITE, _LONGUE = 4, 400           # une formule de plusieurs index va à la ligne dans sa case : « [(50.0% TP01 (n) / TP01 (o)) + (25.0% »
_REVISION_OU_ACTUALISATION = re.compile(r"\b(?:r[ée]vis|(actualis))\w+", re.I)
_PENALITE = re.compile(r"\bp[ée]nalit[ée]s?\b", re.I)
# « … / BT10 (o)) Tous » : la colonne suivante du tableau (« Prix concernés »), pas la formule.
_COLONNE_SUIVANTE = re.compile(r"(?<=[)\]])\s+[^\W\d_]{2,}[^()\[\]=+×*/]*$")
# « 02 - 913 26 97 Cn = … », « Lot 3 : P = … » : la rangée d'un lot, dans un tableau qui donne à chacun sa formule.
_RANGEE = re.compile(r"(?i)(?:(?:^|\n)[^\S\n]*|\blots?[^\S\n]*)(?:n[°o][^\S\n]*)?(\d{1,2}[a-z]?)\b(?![.,)]?\d)[^\n=]{0,60}\n?[^\S\n]*$")


class Prix(NamedTuple):
    regimes: frozenset[str]                     # ce que le contrat écrit ; ferme et révisable à la fois : selon le lot, la durée ou l'année
    exclus: frozenset[str]                      # « non révisables ni actualisables »
    source: dict
    formule: Optional[str]


def du_dossier(pieces: Collection, lot: str = "") -> Optional[Prix]:
    """Le CCAP parle d'abord, puis le règlement ; None si aucun des deux n'en dit rien. `lot` : « lot2 », quand chacun a sa formule."""
    for piece, texte, norme in textes_normalises(pieces, ("ccap", "rc")):
        dits, exclus = _lire(norme)
        if dits:
            regime = next(r for r in (REVISABLE, ACTUALISABLE, FERME) if r in dits)
            return Prix(frozenset(dits), frozenset(exclus - dits.keys()), source_du_passage(piece, texte, *dits.get(FERME, dits[regime])),
                        None if regime == FERME else _formule(texte, lot))
    return None


def _lire(norme: str) -> tuple[dict[str, tuple[int, int]], set[str]]:
    """Chaque régime écrit, avec la place de sa première mention, et ceux que le texte exclut. Des cases à cocher tranchent seules : la suite
    de la clause parle d'autres prix (« ces nouveaux prix sont fermes »)."""
    dits: dict[str, tuple[int, int]] = {}
    places: dict[str, set[int]] = {}            # où commencent les phrases qui disent ce régime
    a_cocher: set[int] = set()                  # celles qui laissent une case vide
    exclus: set[str] = set()
    for m in _MENTION.finditer(norme):
        avant = _debut_de_phrase(norme, m.start())
        prix = _SON_PRIX.search(avant)
        if prix is None or "sous-trait" in avant or _SI.search(avant):
            continue
        debut = m.start() - len(avant) + prix.start()
        if _CASE_VIDE.search(avant):
            a_cocher.add(debut)
            continue
        regime = _REGIME[m[0][0]]
        if _NIE.search(avant):
            exclus.add(regime)
        else:
            dits.setdefault(regime, (debut, m.end()))
            places.setdefault(regime, set()).add(debut)
    if cochees := {regime: dits[regime] for regime, debuts in places.items() if debuts & a_cocher}:
        return cochees, exclus
    for m in _CLAUSE.finditer(norme):
        if "sous-trait" not in _debut_de_phrase(norme, m.start()) + m[0] + _FIN_DE_PHRASE.split(norme[m.end():m.end() + _PORTEE], maxsplit=1)[0]:
            dits.setdefault(_REGIME[m["mot"][0]], m.span())
    return dits, exclus


def _debut_de_phrase(norme: str, fin: int) -> str:
    avant = norme[max(0, fin - _PORTEE):fin]
    return avant[max((f.end() for f in _FIN_DE_PHRASE.finditer(avant)), default=0):]


def _formule(texte: str, lot: str) -> Optional[str]:
    """La formule telle que le contrat l'écrit : les index (BT01, TP01) y gardent leurs majuscules. D'un tableau qui en donne une à chaque lot,
    celle du lot ouvert ; aucune si l'on ne sait pas laquelle, plutôt que celle d'un autre."""
    formules = [m for m in _FORMULE.finditer(texte) if _CALCUL.search(m[0]) and not _d_une_penalite(texte, m)]
    par_lot: dict[str, str] = {}
    for m in formules:
        if rangee := _RANGEE.search(texte, max(0, m.start() - 80), m.start()):
            for numero in lots_cites(f"lot {rangee[1]}"):
                par_lot.setdefault(numero, _seule(_entiere(texte, m)))
    if len(par_lot) > 1:
        return par_lot.get(lot.removeprefix("lot"))
    # Un contrat ferme pour l'un, révisable pour l'autre, écrit les deux : l'actualisation ne joue qu'une fois, la révision chaque année.
    return _seule(_entiere(texte, next((m for m in formules if not _pour_actualiser(texte, m.start())), formules[0]))) if formules else None


def _entiere(texte: str, m: re.Match) -> str:
    """La formule, suivie à la ligne tant qu'une parenthèse y reste ouverte ; celle de sa seule ligne si aucune suite ne la referme."""
    suite = m[0]
    for ligne in texte[m.end():m.end() + _LONGUE].splitlines(keepends=True)[:_LIGNES_DE_SUITE]:
        if _ouvertes(suite) <= 0:
            return suite
        suite += ligne
    return suite if _ouvertes(suite) <= 0 else m[0]


def _ouvertes(formule: str) -> int:
    return sum(formule.count(c) for c in "([") - sum(formule.count(c) for c in ")]")


def _d_une_penalite(texte: str, m: re.Match) -> bool:
    """« Les pénalités suivantes seront appliquées : P = V * R / 3000 »."""
    avant = texte[max(0, m.start() - 400):m.start()]
    penalites = [p.end() for p in _PENALITE.finditer(avant)]
    return bool(penalites) and not _REVISION_OU_ACTUALISATION.search(avant, penalites[-1])


def _pour_actualiser(texte: str, position: int) -> bool:
    """Le dernier des deux mots écrits avant la formule dit laquelle c'est."""
    dits = [bool(m[1]) for m in _REVISION_OU_ACTUALISATION.finditer(texte, max(0, position - 1500), position)]
    return bool(dits) and dits[-1]


def _seule(formule: str) -> str:
    return _COLONNE_SUIVANTE.sub("", " ".join(formule.split())).rstrip(" .;")
