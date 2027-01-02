"""Les variantes que le règlement permet à un lot et refuse à un autre, lues sans IA.

« Les variantes suivantes sont autorisées pour le lot 1 : structures de chaussée. Aucune variante n'est autorisée pour le lot 2 et le lot 3. »
L'analyse n'en garde qu'un oui ou un non pour tout le dossier : le lot 2 lisait « autorisées », et une variante rend son offre irrégulière.
Dans le doute (« sauf pour le lot 3 », un oui et un non dans la même phrase), rien : la réponse du dossier entier reste."""
import re
from collections.abc import Iterable
from itertools import islice, takewhile
from typing import Optional

from models.project import types_portant
from services.listes_texte import Texte, fond
from services.lots_cites import lots_ecrits
from services.rc_article import phrase_entiere
from services.texte_libre import abreger

_VARIANTE = re.compile(r"\bvariantes?\b(?!\s+(?:exigee|imposee|obligatoire))")
_PERMISE = re.compile(r"\b(?:autorise|admise|accepte|permise|possible|recevable)e?s?\b")
_NIEE = re.compile(r"\b(?:aucune?|pas|non|ni)\b")
_REFUSEE = re.compile(r"\b(?:interdites?|proscrites?|exclues?|refusees?|irrecevables?)\b|\baucune variante\b")
_EXCEPTION = re.compile(r"\b(?:sauf|hormis|excepte\w*|exception|hors|uniquement|seule?s?|seulement|tous les lots|chaque lot|limite)\b")
# « Variante autorisée uniquement pour le lot n° 2, dans la limite de 3 variantes » : les autres lots n'en ont pas.
_RESERVEE = re.compile(r"\b(?:uniquement|seulement|exclusivement|n[e'’] ?[^.;:]{1,40}? que)\s+(?:pour|sur|au|aux|dans|le|les)\s+(?:les? )?lots?\b|"
                       r"\blots?\s*(?:n° ?)?\d[\da-z ,]{0,20}\b(?:uniquement|seulement|exclusivement)\b")
_AUTRE_EXCEPTION = re.compile(r"\b(?:sauf|hormis|excepte\w*|exception|hors|tous les lots|chaque lot)\b")
_PORTE_SUR = re.compile(r"\bvariantes?\s+(?:concernant|portant sur|sur)\s*(?:les points suivants\s*)?:")
_PUCE = re.compile(r"\s*[-–—•▪*·]\s*(?=\w)")
_REGARDEES, _LISTE, _SUJETS, _SUJET = 60, 1200, 4, 90
# « une offre comportant des variantes pour le(s) lot(s) suivant(s) : », puis le tableau des lots : un lot qui n'y est pas n'en a pas.
_TABLEAU = re.compile(r"\bvariantes? pour (?:les?|le\(s\)) lots?(?:\(s\))? suivants?(?:\(s\))?\s*:")
_ENTETE = re.compile(r"\s*(?:lots?(?:\(s\))?|n° ?(?:du |de )?lot)\b.*\b(?:exigences?|variantes?|conditions?|description|libelle|objet)\b")
_RANGEE = re.compile(r"\s*(?:[Ll]ot\s+)?(?:[Nn]° ?)?(\d{1,2}[a-zA-Z]?)\s+(?=[A-ZÀ-Ý«])")
_APRES_LE_TABLEAU = re.compile(r"\s*(?:$|(?:article\s+)?\d+(?:\.\d+)+\s|article\s+\d|(?:la reponse|l.offre|une offre|les candidats|le candidat|toute?s? )\b)")
_BASE = re.compile(r"\b(?:reponse a la |offre de base|solution de base)[^.\n]{0,60}\bobligatoire\b")
_CONDITION = 320
# Le règlement qui dit les deux : « Variante Sans » dans un tableau, « Les variantes sont autorisées » dans un article
_SANS = re.compile(r"\W*variantes?(?: libres?| facultatives?)?\s*:?\s*(?:sans(?: objet)?|non|neant|interdites?|non autorisees?)\W*")
_PERMISES = re.compile(r"\bvariantes?\b[^.;:]{0,40}\b(?:sont|seront|est|sera) (?:\w+ )?(?:autorise|admise|accepte|permise)e?s?\b")
_INTERDITES = re.compile(r"\bvariantes?\b[^.;:]{0,30}\b(?:(?:ne|n.) ?(?:sont|seront|est|sera) pas (?:autorise|admise|accepte|permise)|interdites?\b|proscrites?\b|exclues?\b|refusees?\b)|"
                         r"\baucune variante (?:n.est|ne sera|ne peut etre) (?:autorise|admise|accepte|permise)")
_TITRE = re.compile(r"^(?:\d+(?:\.\d+)*[.)]?\s*)?variantes?\s*:\s*", re.IGNORECASE)
_EXTRAIT = 200


def du_dossier(pieces: Iterable) -> tuple[Optional[dict], Optional[dict]]:
    """({"lots": {"lot1": {"autorisees": True, "sur": ["Structures de chaussée"]}, "lot2": {"autorisees": False, "sur": []}}}, sa source)."""
    for piece in pieces:
        texte = getattr(piece, "extracted_text", None)
        if (getattr(piece, "type", "") or "") not in types_portant("rc") or not texte:
            continue
        lots: dict[str, dict] = {}
        contredits: set[str] = set()
        source = None
        t = Texte(texte)
        if tableau := _du_tableau(t):
            lots_du_tableau, phrase = tableau
            return {"lots": lots_du_tableau, "autres": False}, {"document": piece.file_name, "page": None, "excerpt": phrase}
        for m in islice(_VARIANTE.finditer(t.plie), _REGARDEES):
            phrase, fin = phrase_entiere(t, m.start(), m.end())
            dite = fond(phrase)
            permise = _PERMISE.search(dite)
            if permise and (reserve := _reservee(phrase)):
                seuls, passage = reserve
                sujets = _PORTE_SUR.search(t.plie, m.start(), fin + _LISTE) if len(seuls) == 1 else None
                lu = {"autorisees": True, "sur": _sujets(t.brut[sujets.end():sujets.end() + _LISTE]) if sujets else []}
                return {"lots": dict.fromkeys(seuls, lu), "autres": False}, {"document": piece.file_name, "page": None, "excerpt": passage}
            refusee = _REFUSEE.search(dite) or permise and _NIEE.search(dite)
            cites = [f"lot{numero}" for numero in lots_ecrits(phrase)]
            if not cites or not (permise or refusee) or _EXCEPTION.search(dite) or permise and refusee and refusee.start() > permise.end():
                continue
            lu = {"autorisees": not refusee, "sur": _sujets(t.brut[fin:fin + _LISTE]) if not refusee and phrase.endswith(":") else []}
            contredits.update(lot for lot in cites if lots.setdefault(lot, lu)["autorisees"] != lu["autorisees"])
            source = source or {"document": piece.file_name, "page": None, "excerpt": phrase}
        if lots := {lot: lu for lot, lu in lots.items() if lot not in contredits}:
            return {"lots": lots}, source
        if not lots and (dits := _contredites(t)):
            return {"contredit": dits}, {"document": piece.file_name, "page": None, "excerpt": dits[1]}
    return None, None


def _contredites(t: Texte) -> Optional[list[str]]:
    """« Variante : Sans », au tableau de la première page, puis « Les variantes sont autorisées » à l'article 3 : (le refus, la permission), dans
    les mots du règlement. Une phrase qui parle d'un lot, d'une exception ou des deux à la fois n'en dit rien."""
    refus = permission = None
    for m in islice(_VARIANTE.finditer(t.plie), _REGARDEES):
        debut, fin = t.plie.rfind("\n", 0, m.start()) + 1, t.plie.find("\n", m.end())
        ligne = slice(debut, min(fin if fin >= 0 else len(t.plie), debut + _EXTRAIT))
        if _SANS.fullmatch(t.plie[ligne]):
            refus = refus or " ".join(t.brut[ligne].split())
            continue
        phrase, _ = phrase_entiere(t, m.start(), m.end())
        dite = fond(phrase)
        if _EXCEPTION.search(dite) or lots_ecrits(phrase):
            continue
        if _PERMISES.search(dite) and not (_REFUSEE.search(dite) or _NIEE.search(dite)):
            permission = permission or _TITRE.sub("", phrase)
        elif _INTERDITES.search(dite):
            refus = refus or _TITRE.sub("", phrase)
    return [abreger(refus, _EXTRAIT), abreger(permission, _EXTRAIT)] if refus and permission else None


def _reservee(phrase: str) -> Optional[tuple[list[str], str]]:
    """Les lots auxquels cette phrase réserve les variantes, et le passage qui l'écrit ; rien si elle nie ou ouvre une autre exception."""
    t = Texte(phrase)
    reserve = _RESERVEE.search(t.plie)
    if not reserve or _NIEE.search(t.plie) or _REFUSEE.search(t.plie) or _AUTRE_EXCEPTION.search(t.plie):
        return None
    debut = max((m.start() for m in _VARIANTE.finditer(t.plie, 0, reserve.end())), default=reserve.start())
    fin = re.compile(r"[:;.](?=\s|$)|$").search(t.plie, reserve.end()).end()
    lots = [f"lot{numero}" for numero in lots_ecrits(t.brut[debut:fin])]
    return (lots, t.brut[debut:fin]) if lots else None


def _du_tableau(t: Texte) -> Optional[tuple[dict[str, dict], str]]:
    """Chaque lot du tableau, avec ce que l'acheteur écrit dans sa case : c'est sa condition, mot pour mot."""
    m = _TABLEAU.search(t.plie)
    if not m:
        return None
    phrase, _ = phrase_entiere(t, m.start(), m.end())
    if _NIEE.search(fond(phrase)) or _REFUSEE.search(fond(phrase)):
        return None
    dessous, plies = t.brut[m.end():m.end() + _LISTE], t.plie[m.end():m.end() + _LISTE]
    cases: dict[str, list[str]] = {}
    numero = None
    for brute, pliee in islice(zip(dessous.split("\n"), plies.split("\n")), 1, None):
        if not cases and (not pliee.strip() or _ENTETE.match(pliee)):
            continue
        rangee = _RANGEE.match(brute)
        if rangee and (dits := lots_ecrits(f"lot {rangee[1]}")):
            numero, brute = dits[0], brute[rangee.end():]
        elif numero is None or _APRES_LE_TABLEAU.match(pliee):
            break
        cases.setdefault(f"lot{numero}", []).append(brute.strip())
    if not cases:
        return None
    base = bool(_BASE.search(plies))
    return {lot: {"autorisees": True, "sur": [], "condition": abreger(" ".join(filter(None, lignes)), _CONDITION), **({"base": True} if base else {})}
            for lot, lignes in cases.items()}, phrase[:phrase.rfind(":") + 1] or phrase


def _sujets(dessous: str) -> list[str]:
    """« - Structures de chaussée », sous « Les variantes suivantes sont autorisées pour le lot 1 : »."""
    lignes = takewhile(lambda ligne: _PUCE.match(ligne), (ligne for ligne in dessous.split("\n") if ligne.strip()))
    return [abreger(_PUCE.sub("", ligne, count=1).strip(" .;,"), _SUJET) for ligne in islice(lignes, _SUJETS)]


def du_lot(champ: Optional[dict], lot: Optional[str]) -> dict:
    """Ce que le règlement dit au lot ouvert ; sans valeur s'il n'en dit rien de propre. « Les variantes des entreprises répondant au lot 1 sont
    autorisées », sans un mot des autres : ni oui ni non, et les lots dont il parle (`pour`)."""
    valeur = (champ or {}).get("value") or {}
    lots = valeur.get("lots") or {}
    if champ and valeur.get("contredit"):
        return {**champ, "value": {"autorisees": None, "sur": [], "contredit": valeur["contredit"]}}
    if champ and lot and lot not in lots and valeur.get("autres") is False:
        return {**champ, "value": {"autorisees": False, "sur": []}}
    if champ and lot and lots and lot not in lots and all(dit.get("autorisees") for dit in lots.values()):
        return {**champ, "value": {"autorisees": None, "sur": [], "pour": [ecrit.removeprefix("lot") for ecrit in lots]}}
    return {**champ, "value": lots[lot]} if champ and lot in lots else {"value": None, "source": None}
