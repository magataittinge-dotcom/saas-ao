"""Une tranche optionnelle engage l'entreprise, pas l'acheteur : jusqu'à quand il peut la décider, et s'il doit une indemnité quand il y renonce. Lu sans IA.

« L'acheteur envisage d'affermir la tranche optionnelle dans un délai de 24 mois maximum à l'issue de la tranche ferme. Le contrat ne prévoit aucune
indemnité […] en cas de non-affermissement. » Des faits et leur passage, jamais un avis. Une clause type (« si le marché fixe une indemnité de
dédit… ») ou une tranche propre à certains lots : rien. Dans le doute, rien."""
import re
from collections.abc import Iterable
from itertools import islice
from typing import NamedTuple, Optional

from models.project import types_portant
from services.listes_texte import Texte, fond
from services.rc_article import phrase_entiere
from services.texte_libre import abreger

_TYPES = (*types_portant("ccap"), "acte_engagement_template", *types_portant("rc"))
_MOT = re.compile(r"\baffermi\w*|\bnon[- ]affermi\w*|\bindemnites?\b")
_TRANCHE = re.compile(r"\btranches? (?:\w+ )?optionnelles?\b")
_PLUSIEURS = re.compile(r"\btranches (?:\w+ )?optionnelles\b")
_AFFERMIR = re.compile(r"\baffermi(?:r|ssement)\b|\b(?:sera|seront|peut|peuvent|pourra|pourront|est|sont) (?:\w+ )?affermies?\b")
_SANS_INDEMNITE = re.compile(r"\baucune indemnite\b|\bsans indemnite\b|\b(?:ni|pas d.)\s?indemnites?\b|\bn.ouvre\w* (?:pas )?droit a (?:aucune )?indemnite")
_POUR_ELLE = re.compile(r"\b(?:attente|dedit|affermi\w*|tranches? optionnelles?)\b")
_CONDITIONNELLE = re.compile(r"^\W*(?:si|lorsqu\w*|dans le cas|le cas echeant)\b|\bsi tranches? optionnelles?\b|\beventuellement prevues?\b")
# « Tranche optionnelle 1 | Lots 4 et 5 | Ravalement » : elle n'engage pas les autres lots.
_A_CERTAINS_LOTS = re.compile(r"\btranches? optionnelles?\b.{0,40}?\blots? (?:n\w{0,2} ?)?\d|\blots? (?:n\w{0,2} ?)?\d[^.]{0,20}? tranches? optionnelles?\b|"
                              r"\btranches? optionnelles?\b[^.]{0,40}\bpropres? a chaque lot\b", re.S)
_QUAND = re.compile(r"\b(?:dans (?:un|le) delai\b(?! d.execution)|durant|pendant|au plus tard|avant (?:la fin|l.expiration|le)\b)")
_UNE_DUREE = re.compile(r"\b(?:mois|semaines?|jours?|ans?|annees?|delai d.execution|travaux|fin|notification|\d{1,2}/\d{1,2}/\d{2,4}|20\d\d)\b")
_FIN = re.compile(r"[.;:(]|, (?!\d)| prevue?s? (?:a|au|aux|par|dans)\b")
_REGARDEES, _PHRASE, _DIT = 60, 400, 140


class _Dit(NamedTuple):
    moment: Optional[str]
    phrase: str
    source: dict


def du_dossier(pieces: Iterable) -> tuple[Optional[dict], Optional[dict]]:
    """({"quand": "dans un délai de 24 mois maximum à l'issue de la tranche ferme", "sans_indemnite": True, "plusieurs": False}, sa source)."""
    quand = sans = None
    for piece in sorted((p for p in pieces if (getattr(p, "type", "") or "") in _TYPES and getattr(p, "extracted_text", None)), key=lambda p: _TYPES.index(p.type)):
        t = Texte(piece.extracted_text)
        if not _TRANCHE.search(t.plie):
            continue
        if _A_CERTAINS_LOTS.search(t.plie):
            return None, None
        for m in islice(_MOT.finditer(t.plie), _REGARDEES):
            phrase, _ = phrase_entiere(t, m.start(), m.end())
            dite = " ".join(fond(phrase).split())
            if _CONDITIONNELLE.search(dite) or "....." in phrase:
                continue
            source = {"document": piece.file_name, "page": None, "excerpt": abreger(phrase, _PHRASE)}
            if not quand and _TRANCHE.search(dite) and _AFFERMIR.search(dite) and (fragment := _moment(phrase)):
                quand = _Dit(fragment, dite, source)
            if not sans and _SANS_INDEMNITE.search(dite) and _POUR_ELLE.search(dite):
                sans = _Dit(None, dite, source)
    if not quand and not (sans and _TRANCHE.search(sans.phrase)):
        return None, None
    dit = quand or sans
    return {"quand": dit.moment, "sans_indemnite": bool(sans), "plusieurs": bool(_PLUSIEURS.search(dit.phrase))}, dit.source


def _moment(phrase: str) -> Optional[str]:
    """« dans un délai de 18 mois suivant la notification du Marché », dans les mots du contrat."""
    lisse = " ".join(phrase.split())
    if not (m := _QUAND.search(plie := fond(lisse))) or len(plie) != len(lisse):
        return None
    fin = _FIN.search(plie, m.end())
    dit = lisse[m.start():fin.start() if fin else None].strip()
    return dit[:1].lower() + dit[1:] if len(dit) <= _DIT and _UNE_DUREE.search(fond(dit)) else None
