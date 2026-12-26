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
    r"^ : non\b|^[^.;:!?]{0,100}?(?:\battributaire\b|\btitulaire\b|\battribution\b|n'est pas|n'est plus"
    r"|ne sont pas|ne sera pas|ne seront pas"
    r"|\b(?:pas|non) (?:requise?s?|exigee?s?|obligatoires?|demandee?s?|necessaires?|imposee?s?)\b)")


# Sans case à cocher (le mémoire se rédige ici, un tableau de prix se dépose en Excel) : la demande se lit seulement pour la pièce que
# l'extrait nomme en premier, « L'acte d'engagement signé, la DPGF » ne fait pas signer la DPGF.
_NOMS = {"memoire_technique": r"memoire|note", "pouvoir": r"pouvoir|delegation|habilitation", "dpgf_template": r"c?dpgf|decomposition",
         "bpu_template": r"bpu|bordereau", "dqe_template": r"dqe|detail"}
_PREMIERE_PIECE = re.compile(r"[^,;.]*(?:,(?! (?:l[ae]s? |l'|une? |des ))[^,;.]*)*")


_A_SIGNER = {"dc1_template", "dc2_template", "dume", "acte_engagement_template", "cahier", *_NOMS}


def peut_se_signer(type_: Optional[str]) -> bool:
    """Une pièce que l'entreprise remplit ou accepte : quand le règlement veut toute la liste signée, son Kbis ne l'est pas pour autant."""
    return type_ in _A_SIGNER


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


def a_rendre_signee(type_: str, extrait: Optional[str]) -> bool:
    """Le règlement veut-il signé ce tableau de prix, ce mémoire, ce pouvoir ? Par sa colonne « Signature »
    (`rc_article.LecteurRc.phrase`), ou par la phrase qui le demande."""
    norme = normaliser(extrait or "")
    if type_ not in _NOMS or not norme:
        return False
    premiere = _PREMIERE_PIECE.match(norme)[0]
    return norme.endswith("signature : oui)") or bool(re.search(rf"\b(?:{_NOMS[type_]})\b", premiere)) and extrait_exige_signature(premiere)
