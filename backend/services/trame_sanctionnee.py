"""Ce que coûte un mémoire qui ne suit pas la trame de l'acheteur, quand son règlement le dit.

« En cas de non-respect de cette trame dans le mémoire technique, l'entreprise sera pénalisée de 2 points. » L'ordre des critères n'est plus
un conseil : renommer ou déplacer un chapitre du plan se paie. Sans IA ; dans le doute (la longueur, une autre pièce), rien."""
import re
from collections.abc import Iterable
from itertools import islice
from typing import Optional

from services.listes_texte import Texte, fond
from services.rc_article import phrase_entiere
from services.texte_libre import abreger

_NON_SUIVIE = re.compile(r"\bnon.?(?:respect|conform)\w*|\bne\s+(?:respect|suiv)\w+\s+pas\b|\bsous\s+peine\b|\bdoi(?:t|vent)\s+(?:\w+\s+)?(?:respecter|suivre)\b")
_TRAME = re.compile(r"\b(?:trame|cadre|plan|canevas|structure|sommaire)s?\b(?! (?:de |d'|du )?(?:prix|dpgf|bpu|dqe|installation|prevention|acte))")
_MEMOIRE = re.compile(r"\bmemoires?\b|\bnotes? (?:technique|methodologique)")
_SANCTION = re.compile(r"\bpenalis\w+|\bpenalites?\b|\bminor\w+|\belimin\w+|\brejet\w*|\birreguli\w+|\becart\w+|\bnotee?s? (?:de |a )?(?:0|zero)\b|\bpoints?\b|\bsous peine\b")
_AUTRE = re.compile(r"\bpages?\b|\bfeuilles?\b|\bdelais?\b")
_REGARDEES, _DITE = 40, 260


def phrase(textes: Iterable[str]) -> Optional[str]:
    """La phrase du règlement qui le dit, ou None."""
    for texte in textes:
        t = Texte(texte)
        for m in islice(_NON_SUIVIE.finditer(t.plie), _REGARDEES):
            autour = t.plie[max(0, m.start() - 300):m.end() + 300]
            if not (_TRAME.search(autour) and _MEMOIRE.search(autour)):
                continue
            entiere = phrase_entiere(t, m.start(), m.end())[0]
            dite = fond(entiere)
            if all(motif.search(dite) for motif in (_TRAME, _MEMOIRE, _SANCTION)) and not _AUTRE.search(dite):
                return abreger(entiere, _DITE)
    return None
