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
# « Signé par les représentants qualifiés des entreprises ayant vocation à être titulaires du marché » : ce sont les candidats, au dépôt.
_LES_CANDIDATS = re.compile(r"\b(?:ayant )?vocation a (?:etre |devenir )?(?:les? )?(?:futurs? )?(?:titulaire|attributaire)s?(?: ?\(s\))?")


# Sans case à cocher (le mémoire se rédige ici, un tableau de prix se dépose en Excel) : la demande se lit seulement pour la pièce que
# l'extrait nomme en premier, « L'acte d'engagement signé, la DPGF » ne fait pas signer la DPGF.
_NOMS = {"memoire_technique": r"memoire|note", "pouvoir": r"pouvoir|delegation|habilitation", "dpgf_template": r"c?dpgf|decomposition",
         "bpu_template": r"bpu|bordereau", "dqe_template": r"dqe|detail", "planning": r"planning|calendrier|programme"}
_PREMIERE_PIECE = re.compile(r"[^,;.]*(?:,(?! (?:l[ae]s? |l'|une? |des ))[^,;.]*)*")


_A_SIGNER = {"dc1_template", "dc2_template", "dume", "acte_engagement_template", "cahier", *_NOMS}


def peut_se_signer(type_: Optional[str]) -> bool:
    """Une pièce que l'entreprise remplit ou accepte : quand le règlement veut toute la liste signée, son Kbis ne l'est pas pour autant."""
    return type_ in _A_SIGNER


# « Les propositions doivent être signées de manière électronique lors de la remise des offres » : aucune pièce n'est nommée, toutes
# celles du pli sont visées. Les formulaires de la candidature, l'acte d'engagement et ce qui l'accompagne, ou les deux.
_CANDIDATURE = {"dc1_template", "dc2_template", "dume"}
_LE_PLI = (r"(?P<quoi>propositions?|candidatures?|offres?|plis?|reponses?|dossiers?|documents?|pieces?|acte\s+d'engagement)")
_PLI_SIGNE = re.compile(
    rf"\b(?:l'|les?\s|chaque\s|tou(?:te)?s\s+les\s){_LE_PLI}\b(?P<entre>[^.;:]{{0,160}}?)"
    r"\b(?:doit|doivent|devra|devront|sera|seront|est|sont)\s+(?:\w+\s+){0,2}?(?:etre\s+(?:\w+\s+){0,2}?)?signee?s?\b"
    rf"|\bla\s+signature(?:\s+electronique)?(?:\s+d(?:es?|u|e\s+l')\s*{_LE_PLI.replace('quoi', 'quoi2')}\b)?(?P<entre2>[^.;:]{{0,80}}?)"
    r"\best\s+(?:\w+\s+)?(?:obligatoire|exigee|requise|imposee)\b")
# Une partie du pli seulement, un cas particulier, ou plus tard.
_PAS_TOUT_LE_PLI = re.compile(
    r"\b(?:dont|lesquel(?:le)?s|laquelle|lequel|a\s+signer|si|en\s+cas\s+de|lorsque?|quand|le\s+cas\s+echeant|uniquement|seule?s?|sous-traitan\w+"
    r"|attributaires?|attribution|titulaire|retenue?s?|contrat|copie\s+de\s+sauvegarde|visite|certificat|attestations?)\b")
_AU_DEPOT = re.compile(r"\b(?:depot|depose\w*|remise?s?|remettre|transmi\w+|transmettre|offres?|candidatures?|plis?|propositions?|reponses?)\b")


def demandes_du_pli(plie: str) -> list[tuple[int, int, frozenset[str]]]:
    """[(où commence la demande, où elle finit, les types de pièces qu'elle vise)] : les phrases d'un règlement, plié ligne à ligne, qui
    veulent tout le pli signé à la remise."""
    trouvees = []
    for m in _PLI_SIGNE.finditer(plie):
        debut = max(plie.rfind(fin, 0, m.start()) for fin in ".;:•■") + 1
        phrase = re.sub(r"\s+", " ", re.match(r"[^.;:]*", plie[debut:])[0])
        quoi = re.sub(r"\s+", " ", m["quoi"] or m["quoi2"] or "documents").rstrip("s")
        if _PAS_TOUT_LE_PLI.search(phrase) or not extrait_exige_signature(phrase) or not _AU_DEPOT.search(phrase.replace(quoi, "", 1)):
            continue
        vises = (_CANDIDATURE if quoi == "candidature" and " offre" not in phrase else {"acte_engagement_template"} if quoi == "acte d'engagement"
                 else _A_SIGNER - _CANDIDATURE if quoi == "offre" and "candidature" not in phrase else _A_SIGNER)
        trouvees.append((m.start(), m.end(), frozenset(vises)))
    return trouvees


def normaliser(texte: str) -> str:
    s = unicodedata.normalize("NFKD", texte.lower().replace("’", "'"))
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s)


def extrait_exige_signature(extrait: Optional[str], mots: re.Pattern = SIGNER) -> bool:
    """Vrai si l'extrait du document de la consultation EXIGE une signature au
    dépôt : un mot de la famille « signer » ni nié ni renvoyé à l'attribution."""
    if not extrait:
        return False
    texte = _LES_CANDIDATS.sub("candidates", normaliser(extrait))
    for m in mots.finditer(texte):
        avant, apres = texte[max(0, m.start() - 60):m.start()], texte[m.end():m.end() + 120]
        if _NEGATION_AVANT.search(avant) or _ATTRIBUTION_AVANT.search(avant):
            continue
        if _ATTRIBUTION_OU_NEGATION_APRES.search(apres):
            continue
        return True
    return False


# Ce que la phrase ajoute à la pièce relevée : « (AE), dûment complété, daté et signé », ou, au pluriel, elle et ce qui lui est annexé.
_SUITE_SIGNEE = re.compile(r"(?:[,\s]|\b(?:dument|entierement|completee?|remplie?|renseignee?|datee?|paraphee?|cachetee?|et)\b)*\bsignee?\b"
                           r"|(?:(?!\b(?:les|leurs)\b)[^.;:])*?\bsignee?s\b")       # « et les DC4 signés » : eux seuls


def suite_signee(extrait: str, phrase: str) -> bool:
    """L'extrait s'arrête avant « signé », et la phrase, qu'il ouvre, le dit bien de la pièce qu'il nomme."""
    lu, entier = normaliser(extrait).strip(), normaliser(phrase).strip()
    return bool(lu) and entier.startswith(lu) and bool(_SUITE_SIGNEE.match(entier[len(lu):]))


def a_rendre_signee(type_: str, extrait: Optional[str]) -> bool:
    """Le règlement veut-il signé ce tableau de prix, ce mémoire, ce pouvoir ? Par sa colonne « Signature »
    (`rc_article.LecteurRc.phrase`), ou par la phrase qui le demande."""
    norme = normaliser(extrait or "")
    if type_ not in _NOMS or not norme:
        return False
    premiere = _PREMIERE_PIECE.match(norme)[0]
    return norme.endswith("signature : oui)") or bool(re.search(rf"\b(?:{_NOMS[type_]})\b", premiere)) and extrait_exige_signature(premiere)


_DIT_SIGNE = re.compile(r"(?:[\s,(]+(?:et|d[uû]ment|dat[ée]e?s?|paraph[ée]e?s?|cachet[ée]e?s?|tamponn[ée]e?s?))*[\s,(]+sign[ée]e?s?\b(?:\s+par\b.*)?\)?", re.I | re.S)


def sans_dire_signe(nom: Optional[str]) -> str:
    """« Planning prévisionnel d'exécution signé » : un fichier que Synorix écrit ne s'annonce pas signé, personne ne l'a encore signé."""
    return _DIT_SIGNE.sub("", nom or "").strip() or (nom or "")
