"""Les variantes que le règlement permet à un lot et refuse à un autre, lues sans IA.

« Les variantes suivantes sont autorisées pour le lot 1 : structures de chaussée. Aucune variante n'est autorisée pour le lot 2 et le lot 3. »
L'analyse n'en garde qu'un oui ou un non pour tout le dossier : le lot 2 lisait « autorisées », et une variante rend son offre irrégulière.
Dans le doute (« sauf pour le lot 3 », un oui et un non dans la même phrase), rien : la réponse du dossier entier reste."""
import re
from collections.abc import Iterable
from itertools import islice, takewhile
from typing import Optional

from models.project import types_portant
from services.listes_texte import Texte, fond, ligne_de_sommaire
from services.lots_cites import lots_ecrits
from services.rc_article import phrase_entiere
from services.texte_libre import abreger

_VARIANTE = re.compile(r"\bvariantes?\b(?!\s+(?:exigee|imposee|obligatoire))")
_PERMISE = re.compile(r"\b(?:autorise|admise|accepte|permise|possible|recevable)e?s?\b")
_NIEE = re.compile(r"\b(?:aucune?|pas|non|ni)\b")
_REFUSEE = re.compile(r"\b(?:interdites?|proscrites?|exclues?|refusees?|irrecevables?)\b|\baucune variante\b")
_EXCEPTION = re.compile(r"\b(?:sauf|hormis|excepte\w*|exception|hors|uniquement|seule?s?|seulement|tous les lots|chaque lot|limite)\b")
_PUCE = re.compile(r"\s*[-–—•▪*·]\s*(?=\w)")
_REGARDEES, _LISTE, _SUJETS, _SUJET = 60, 1200, 4, 90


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
        for m in islice(_VARIANTE.finditer(t.plie), _REGARDEES):
            if ligne_de_sommaire(t.lignes(t.brut.rfind("\n", 0, m.start()) + 1, 1)[0]):
                continue
            phrase, fin = phrase_entiere(t, m.start(), m.end())
            dite = fond(phrase)
            permise = _PERMISE.search(dite)
            refusee = _REFUSEE.search(dite) or permise and _NIEE.search(dite)
            cites = [f"lot{numero}" for numero in lots_ecrits(phrase)]
            if not cites or not (permise or refusee) or _EXCEPTION.search(dite) or permise and refusee and refusee.start() > permise.end():
                continue
            lu = {"autorisees": not refusee, "sur": _sujets(t.brut[fin:fin + _LISTE]) if not refusee and phrase.endswith(":") else []}
            contredits.update(lot for lot in cites if lots.setdefault(lot, lu)["autorisees"] != lu["autorisees"])
            source = source or {"document": piece.file_name, "page": None, "excerpt": phrase}
        if lots := {lot: lu for lot, lu in lots.items() if lot not in contredits}:
            return {"lots": lots}, source
    return None, None


def _sujets(dessous: str) -> list[str]:
    """« - Structures de chaussée », sous « Les variantes suivantes sont autorisées pour le lot 1 : »."""
    lignes = takewhile(lambda ligne: _PUCE.match(ligne), (ligne for ligne in dessous.split("\n") if ligne.strip()))
    return [abreger(_PUCE.sub("", ligne, count=1).strip(" .;,"), _SUJET) for ligne in islice(lignes, _SUJETS)]


def du_lot(champ: Optional[dict], lot: Optional[str]) -> dict:
    """Ce que le règlement dit au lot ouvert ; sans valeur s'il n'en dit rien de propre."""
    lots = ((champ or {}).get("value") or {}).get("lots") or {}
    return {**champ, "value": lots[lot]} if champ and lot in lots else {"value": None, "source": None}
