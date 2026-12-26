"""Un passage du dossier de la consultation exige-t-il une signature au dépôt ? Fonctions pures ; les pièces qui en dépendent sont dans
`services/ai/checklist_matcher.py` (`signature_requise`)."""
from __future__ import annotations

import re
import unicodedata
from typing import Optional

SIGNER = re.compile(r"\bsign(?:e|ee|es|ees|er|ature|atures|era|eront)\b")
# Négation dans la même proposition, juste avant le mot (« n'a pas à être
# signée », « non signé », « sans signature », « ne sont pas tenus de signer »).
_NEGATION_AVANT = re.compile(
    r"\b(?:pas|non|sans|aucune?|jamais|nullement|dispensee?s?)\b[^.;:!?]{0,40}$")
# Signature renvoyée à l'attribution (« sera signé par l'attributaire »,
# « l'attributaire devra signer », « requise qu'au stade de l'attribution »).
_ATTRIBUTION_AVANT = re.compile(r"\b(?:attributaire|titulaire|attribution)\b[^.;:!?]{0,40}$")
_ATTRIBUTION_OU_NEGATION_APRES = re.compile(
    r"^[^.;:!?]{0,100}?(?:\battributaire\b|\btitulaire\b|\battribution\b|n'est pas|n'est plus"
    r"|ne sont pas|ne sera pas|ne seront pas"
    r"|\b(?:pas|non) (?:requise?s?|exigee?s?|obligatoires?|demandee?s?|necessaires?|imposee?s?)\b)")


def normaliser(texte: str) -> str:
    s = unicodedata.normalize("NFKD", texte.lower().replace("’", "'"))
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s)


def extrait_exige_signature(extrait: Optional[str], mots: re.Pattern = SIGNER) -> bool:
    """Vrai si l'extrait du document de la consultation EXIGE une signature au
    dépôt : un mot de la famille « signer » ni nié ni renvoyé à l'attribution."""
    if not extrait:
        return False
    texte = normaliser(extrait)
    for m in mots.finditer(texte):
        avant, apres = texte[max(0, m.start() - 60):m.start()], texte[m.end():m.end() + 120]
        if _NEGATION_AVANT.search(avant) or _ATTRIBUTION_AVANT.search(avant):
            continue
        if _ATTRIBUTION_OU_NEGATION_APRES.search(apres):
            continue
        return True
    return False
