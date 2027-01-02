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
_FIN_DE_PHRASE = re.compile(r"(?<!\.[a-z])[.;](?=\s)|\n\s*\n")               # « les prix portés au B.P.U. de l'accord-cadre sont fermes »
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
_FORMULE = re.compile(r"\b(?:P1?|C(?:[nm]|\s?\([nm]\))?)\s*=\s*[^\n]{0,120}")
_CALCUL = re.compile(r"[/×(]")
_LIGNES_DE_SUITE, _LONGUE = 4, 400           # une formule de plusieurs index va à la ligne dans sa case : « [(50.0% TP01 (n) / TP01 (o)) + (25.0% »
_REVISION_OU_ACTUALISATION = re.compile(r"\b(?:r[ée]vis|(actualis))\w+", re.I)
_PENALITE = re.compile(r"\bp[ée]nalit[ée]s?\b", re.I)
# « … / BT10 (o)) Tous » : la colonne suivante du tableau (« Prix concernés »), pas la formule.
_COLONNE_SUIVANTE = re.compile(r"(?<=[)\]])\s+[^\W\d_]{2,}[^()\[\]=+×*/]*$")
# « … (BT42 (n) / BT42 (o)) G1-01-07 » : la même colonne, qui nomme les prix par leur numéro au bordereau.
_NUMEROS_DE_PRIX = re.compile(r"(?<=[)\]])(?:[\s,;]+[A-Z]{1,3}\d{0,3}(?:[-.]\d{1,3}){1,4}[a-z]?)+$")
_LES_AUTRES_PRIX = re.compile(r"(?<=[)\]])\s+tous\s+les\s+autres\s+prix\b", re.I)
_INDEX = re.compile(r"\b(?:BT|TP|EV|FSD|ING)(?!0\b)[^\S\n]?\d{1,2}[a-z]?(?![A-Za-z0-9])")
# « P = P0 × (In / I0), où P est le prix révisé, I0 la valeur de l'index du mois zéro et In » : la légende, coupée à la longueur d'une formule.
_LEGENDE = re.compile(r"[\s,;]+(?:où|avec|dans\s+l\w+)\s.*$", re.I)
# « 02 - 913 26 97 Cn = … », « Lot 3 : P = … » : la rangée d'un lot, dans un tableau qui donne à chacun sa formule.
_RANGEE = re.compile(r"(?i)(?:(?:^|\n)[^\S\n]*|\blots?[^\S\n]*)(?:n[°o][^\S\n]*)?(\d{1,2}[a-z]?)\b(?![.,)]?\d)[^\n=]{0,60}\n?[^\S\n]*$")
# « P = Po x [0.15 + 0.85 x (BT47(m) / BT47(o))] Lot n°8 - ELECTRICITE » : la formule d'abord, son lot dans la colonne suivante ou à la ligne.
_LOT_APRES = re.compile(r"(?i)((?:(?!\blots?\b|[^\W\d_]{7})[\s\S]){5,400}?)\blots?[^\S\n]*(?:n[°o][^\S\n]*)?(\d{1,2}[a-z]?)\b")

# « 6 », « 9 PEINTURE – » : le numéro du lot en tête de sa rangée, l'index et la nature des travaux entre lui et sa formule.
_NUMERO_EN_TETE = re.compile(r"(?:^|\n)[^\S\n]*(?:lot[^\S\n]*(?:n[°o])?[^\S\n]*)?0?(\d{1,2})(?=\s)", re.I)
_RANGEES_MIN = 3
# « Lot 12 PEINTURE – REVETEMENTS MURAUX BT46 » : un tableau qui donne à chaque lot son index, quand la formule n'écrit que « In / Io ».
_TETE_DE_RANGEE = re.compile(r"(?im)^[^\S\n•·*-]*[•·*-]?[^\S\n]*(lot[^\S\n]*)?(?:n[°o][^\S\n]*)?0?(\d{1,2}[a-z]?)(?=(\s*)(?:[-–—:|][^\S\n]*)?[^\W\d_])")
_INDEX_DU_TABLEAU = re.compile(r"\b(BT|TP|EV)[ \t*]{0,2}((?:\d{1,2}[a-z]?\s?/\s?)*\d{1,2}[a-z]?)(?![A-Za-z0-9])")          # « BT 38/40/41 »
_RANGEE_LONGUE = 250
# « ▪ Lot 1 - Façades ⏎ Code index | Libellé de l'index ⏎ BT01 | Tous corps d'état ⏎ BT50 | … » : la liste d'un lot, sous son nom.
_LISTE_DU_LOT = re.compile(r"(?im)^[^\w\n]*lot[^\S\n]*(?:n[°o][^\S\n]*)?0?(\d{1,2}[a-z]?)\b[^\n]{0,120}\n(?:[^\S\n]*(?:code|index)\b[^\n]*\n|[^\S\n]*\n){0,4}"
                           r"(?P<liste>(?:[^\S\n]*(?-i:BT|TP|EV)[^\S\n]?\d{1,2}[a-z]?\b[^\n]*(?:\n(?:[^\S\n]*\n)*|\Z))+)")
_TETE_D_INDEX = re.compile(r"(?m)^[^\S\n]*(BT|TP|EV)[^\S\n]?(\d{1,2}[a-z]?)\b")
# « La liste des index utilisés est la suivante : ⏎ Code index Libellé de l'index ⏎ BT03 Maçonnerie et canalisations ⏎ carrelage… »
_LISTE_DES_INDEX = re.compile(r"(?i)\bliste\s+des\s+index\b[^\n]{0,80}\n(?:[^\S\n]*code\b[^\n]{0,80}\n)?(?P<liste>(?:(?![^\n]{0,80}liste\s+des\s+index)[^\n]{0,200}(?:\n|\Z)){1,20})")
_DES_LOTS, _ANNONCE = re.compile(r"\blots?\b", re.I), 2_500          # « révisés selon chacun des lots » : des rangées numérotées seules ne sont pas des lots


class Prix(NamedTuple):
    regimes: frozenset[str]                     # ce que le contrat écrit ; ferme et révisable à la fois : selon le lot, la durée ou l'année
    exclus: frozenset[str]                      # « non révisables ni actualisables »
    source: dict
    formule: Optional[str]
    autres_index: tuple[str, ...] = ()          # ceux que le contrat réserve à certains prix : la formule vaut alors pour tous les autres
    index_du_lot: tuple[str, ...] = ()          # ceux qu'un tableau donne au lot, quand la formule n'en nomme aucun
    index_de_la_liste: tuple[str, ...] = ()     # ceux que donne la liste des index, quand la formule n'en nomme que d'autres


def du_dossier(pieces: Collection, lot: str = "") -> Optional[Prix]:
    """Le CCAP parle d'abord, puis le règlement ; None si aucun des deux n'en dit rien. `lot` : « lot2 », quand chacun a sa formule."""
    for piece, texte, norme in textes_normalises(pieces, ("ccap", "rc")):
        dits, exclus = _lire(norme)
        if dits:
            regime = next(r for r in (REVISABLE, ACTUALISABLE, FERME) if r in dits)
            formule, autres = (None, ()) if regime == FERME else _formule(texte, lot)
            return Prix(frozenset(dits), frozenset(exclus - dits.keys()), source_du_passage(piece, texte, *dits.get(FERME, dits[regime])),
                        formule, autres, _index_du_lot(texte, lot) if regime != FERME and not _INDEX.search(formule or "") else (),
                        _liste_contraire(texte, formule or ""))
    return None


def _liste_contraire(texte: str, formule: str) -> tuple[str, ...]:
    """La formule écrit BT01, la liste des index ne connaît que BT03 : les deux à la fois ne se peuvent pas. Une seule liste, en tête de ses
    lignes, et aucun index commun ; sinon rien."""
    siens = {re.sub(r"\s", "", i[0]) for i in _INDEX.finditer(formule)}
    listes = list(_LISTE_DES_INDEX.finditer(texte))
    if not siens or len(listes) != 1:
        return ()
    donnes = tuple(dict.fromkeys(f"{i[1]}{i[2]}" for i in _TETE_D_INDEX.finditer(listes[0]["liste"])))
    return () if siens & set(donnes) else donnes


def _index_du_lot(texte: str, lot: str) -> tuple[str, ...]:
    """Les index de la rangée du lot, dans un tableau qui en donne à trois lots au moins ; rien si deux rangées du même lot se contredisent.
    Un numéro seul sur sa ligne (« 6 ⏎ Menuiseries… ») n'ouvre une rangée qu'à la suite de la précédente : ce serait celui d'une page."""
    listes: dict[str, set[tuple[str, ...]]] = {}
    for m in _LISTE_DU_LOT.finditer(texte):
        listes.setdefault(m[1].lower(), set()).add(tuple(f"{i[1]}{i[2]}" for i in _TETE_D_INDEX.finditer(m["liste"])))
    if len(listes) > 1:
        siennes = listes.get(lot.removeprefix("lot"), set())
        return next(iter(siennes)) if len(siennes) == 1 else ()
    tetes: list[re.Match] = []
    for m in _TETE_DE_RANGEE.finditer(texte):
        if "\n" not in m[3] or (tetes and m[2].isdigit() and tetes[-1][2].isdigit() and int(m[2]) == int(tetes[-1][2]) + 1):
            tetes.append(m)
    par_lot: dict[str, set[tuple[str, ...]]] = {}
    for i, tete in enumerate(tetes):
        fin = min(tete.end() + _RANGEE_LONGUE, tetes[i + 1].start() if i + 1 < len(tetes) else len(texte))
        siens = tuple(dict.fromkeys(f"{m[1]}{n.strip()}" for m in _INDEX_DU_TABLEAU.finditer(texte, tete.end(), fin) for n in m[2].split("/")))
        if siens and (tete[1] or _DES_LOTS.search(texte, max(0, tete.start() - _ANNONCE), tete.start())):
            par_lot.setdefault(tete[2].lower(), set()).add(siens)
    lus = par_lot.get(lot.removeprefix("lot"), set())
    return next(iter(lus)) if len(par_lot) >= _RANGEES_MIN and len(lus) == 1 else ()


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


def _formule(texte: str, lot: str) -> tuple[Optional[str], tuple[str, ...]]:
    """La formule telle que le contrat l'écrit : les index (BT01, TP01) y gardent leurs majuscules. D'un tableau qui en donne une à chaque lot,
    celle du lot ouvert ; aucune si l'on ne sait pas laquelle, plutôt que celle d'un autre. Avec elle, les index que le contrat réserve à
    certains prix, quand elle vaut pour « tous les autres prix »."""
    formules = [m for m in _FORMULE.finditer(texte) if _CALCUL.search(m[0]) and not _d_une_penalite(texte, m)]
    par_lot: dict[str, str] = {}
    du_numero: dict[str, list[re.Match]] = {}
    for m in formules:
        if rangee := _RANGEE.search(texte, max(0, m.start() - 80), m.start()):
            for numero in lots_cites(f"lot {rangee[1]}"):
                par_lot.setdefault(numero, _seule(_entiere(texte, m)))
                du_numero.setdefault(numero, []).append(m)
    if par_prix := _selon_le_prix(texte, du_numero.get(lot.removeprefix("lot"), []) if len(du_numero) > 1 else formules):
        return par_prix
    if len(rangees := _par_rangee(texte, formules)) > len(par_lot):
        par_lot = {numero: _seule(_entiere(texte, m)) for numero, m in rangees.items()}
    # Celui de la formule suivante ne se prend pas pour celui d'avant : d'un tableau à l'autre, la première ou la dernière reste sans lot.
    suivis = {numero: _seule(m[1]) for m in (_LOT_APRES.match(texte, f.start()) for f in formules) if m for numero in lots_cites(f"lot {m[2]}")}
    if len(suivis) > len(par_lot):
        par_lot = suivis
    if len(par_lot) > 1:
        return par_lot.get(lot.removeprefix("lot")), ()
    # Un contrat ferme pour l'un, révisable pour l'autre, écrit les deux : l'actualisation ne joue qu'une fois, la révision chaque année.
    return _seule(_entiere(texte, next((m for m in formules if not _pour_actualiser(texte, m.start())), formules[0]))) if formules else None, ()


def _selon_le_prix(texte: str, formules: list[re.Match]) -> Optional[tuple[str, tuple[str, ...]]]:
    """Un tableau « Formules | Prix concernés » : la formule de « tous les autres prix », et les index des autres rangées."""
    generale = next((m for m in formules if _LES_AUTRES_PRIX.search(m[0])), None)
    if generale is None:
        return None
    siens = {"".join(i.split()) for i in _INDEX.findall(generale[0])}
    autres = dict.fromkeys("".join(i.split()) for m in formules for i in _INDEX.findall(_entiere(texte, m)))
    return _seule(generale[0]), tuple(i for i in autres if i not in siens)


def _par_rangee(texte: str, formules: list[re.Match]) -> dict[str, re.Match]:
    """Un tableau dont chaque case va à la ligne : « 6 ⏎ MENUISERIES ⏎ BT43 (30 %) ⏎ … ⏎ P = … ». Entre deux formules, le numéro qui suit
    celui du lot d'avant ; rien si la suite se rompt avant la troisième."""
    rangees: dict[str, re.Match] = {}
    fin, attendu = 0, 1
    for m in formules:
        debut = fin if rangees else max(0, m.start() - _LONGUE)
        if str(attendu) not in {n[1] for n in _NUMERO_EN_TETE.finditer(texte[debut - 1 if debut else 0:m.start()])}:
            if rangees:
                break
            continue
        rangees[str(attendu)] = m
        fin, attendu = m.end(), attendu + 1
    return rangees if len(rangees) >= _RANGEES_MIN and _DES_LOTS.search(texte, max(0, rangees["1"].start() - _ANNONCE), rangees["1"].start()) else {}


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
    return _NUMEROS_DE_PRIX.sub("", _COLONNE_SUIVANTE.sub("", _LEGENDE.sub("", " ".join(formule.split())))).rstrip(" .;,")
