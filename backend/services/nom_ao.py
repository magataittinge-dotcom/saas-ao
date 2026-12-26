"""Le nom d'un appel d'offres déposé sous un nom qui n'en dit rien.

La plateforme de l'État nomme toutes ses archives « DCE.zip » : la liste « Mes AO » se remplissait d'AO tous nommés « DCE ». Celui-là
prend, à sa première analyse, l'objet du marché lu dans le dossier. Un nom qui dit quelque chose ne change jamais."""
from __future__ import annotations

import re
from typing import Optional

from services.listes_texte import fond
from services.texte_libre import abreger

NOM_MAX = 120
_NE_DIT_RIEN = frozenset(
    "dce rc rdc ccap cctp ccp ae bpu dpgf dqe dossier dossiers de des du la le les et d l consultation consultations entreprise entreprises "
    "reglement marche marches public publics appel appels offre offres ao zip final finale complet complete modifie version piece pieces "
    "document documents fichier fichiers archive telechargement telecharge nouveau nouvel tous toutes lot lots mapa".split())
_NOMME_LE_DOSSIER = re.compile(r"\b(?:dce|rc|rdc|ccap|cctp|ccp|ae|bpu|dpgf|dqe|dossiers?|consultations?|reglement|offres?|ao|zip|pieces?|documents?|fichiers?|archive)\b")

# « Marché d'entretien des espaces verts pour la commune » garde tout : seuls les mots qui décrivent le contrat s'enlèvent.
_CADRE = re.compile(
    r"(?:l[ea] |present(?:e)? )*(?:accords?[ -]cadres?|marches?|consultation|mapa)"
    r"(?:[ ,]+(?:publics?|uniques?|simples?|allotis?|ordinaires?|mono-?attributaires?|multi-?attributaires?|a bons? de commande|a marches subsequents|"
    r"a procedure adaptee|sur bordereau|de travaux|de prestations|\([^)]{1,60}\)))*"
    r" (?:pour|relati(?:f|fs|ve|ves) (?:a|aux?)|concernant|portant sur|ayant pour objet|en vue de) (?:les |la |le |l'|des |de l'|de la |une? )?(?=[a-z]{4})")
_SUITE = re.compile(r"\s*(?:\(\s*\d+ lots?\s*\)|[,;(–—-]\s*(?:mapa|marche|consultation|accord-cadre|affaire|ref(?:erence|\.)?|ao)\s*(?:n\s?[°o]|:)).*$")


def ne_dit_rien(nom: Optional[str]) -> bool:
    """« DCE », « 2026057PAT DCE V2 », « Dossier de consultation (1) » : aucun mot n'y dit de quel marché il s'agit. Une référence seule
    (« 24-056 ») a pu être choisie : elle reste."""
    plie = fond(nom or "")
    mots = re.findall(r"[a-z0-9]+", plie)
    return bool(_NOMME_LE_DOSSIER.search(plie)) and all(
        mot in _NE_DIT_RIEN or any(c.isdigit() for c in mot) or len(mot) == 1 for mot in mots)


def d_apres_l_objet(objet: Optional[str]) -> Optional[str]:
    """« Accords-cadres à bons de commande pour les travaux d'entretien des bâtiments (9 lots), MAPA n° 12 » → « Travaux d'entretien des
    bâtiments » : ce qu'il y a à faire vient en tête, une liste coupe la fin."""
    entier = " ".join((objet or "").split())
    debut = _CADRE.match(fond(entier))
    reste = entier[debut.end():] if debut else entier
    suite = _SUITE.search(fond(reste))
    reste = (reste[:suite.start()] if suite else reste).strip(" ,;:.–—-") or entier
    return abreger(reste[:1].upper() + reste[1:], NOM_MAX) or None


def nom_apres_lecture(nom: Optional[str], avant: Optional[dict], infos: Optional[dict]) -> Optional[str]:
    """Le nom à donner à l'AO quand son dossier vient d'être lu ; None s'il garde le sien. Une seule fois : après la première analyse,
    « DCE » est un choix."""
    if (avant or {}).get("objet") or not ne_dit_rien(nom):
        return None
    return d_apres_l_objet((infos or {}).get("objet"))
