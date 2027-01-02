"""Le détail d'un sous-critère, quand le règlement le note point par point.

« Les conditions d'exécution des ouvrages : 45 points », puis, dessous, « Compréhension des besoins : 9 points, Analyse des contraintes : 9 points,
Pertinence des solutions : 18 points, Organisation du chantier : 9 points » (vrai règlement, janvier 2027) : l'analyse n'en gardait que la première
ligne. Presque la moitié de la note technique n'avait qu'une partie dans le plan du mémoire, et rien ne disait de quoi elle se compose. Le détail
se lit dans le texte, et seulement si ses lignes ont une autre puce que celle qui les coiffe et si leurs points font exactement les siens : sans
cela, ce sont les sous-critères d'à côté. Dans le doute, rien. Pur, sans IA."""
from __future__ import annotations

import re
from typing import Any, NamedTuple, Optional

from services.cadre_rempli import cle_de

_NOTE = re.compile(r"[\s:;(/–—-]*\b(?:(?:not[ée]e?s?\s+)?sur\s+)?(\d{1,3}(?:[.,]\d{1,2})?)\s*(?:points?|pts?\b\.?|%)[\s).;,]*$", re.IGNORECASE)
_PUCE = re.compile(r"(?P<rang>\d{1,2}(?:\.\d{1,2}){0,4})[.)]?(?=\s|[–—-])[\s–—-]*|(?P<signe>[^\w\s(«\"'’]|o(?=\s)|[a-z](?=[.)]\s))[.)]?\s*", re.IGNORECASE)
_TOTAL = re.compile(r"(?:sous )?total\b|soit\b|note\b")
_LIGNES_MAX, _NOM_MAX, _DETAILS_MAX = 40, 200, 12


class _Ligne(NamedTuple):
    nom: str
    note: Optional[float]
    puce: str            # « ▪ », « o », ou « 2 » : la profondeur de « 2.1 »


def detailler(criteres: Any, textes: list[str]) -> Any:
    """Les critères, où chaque ligne que le règlement détaille est remplacée par son détail. Ceux qu'il ne détaille pas restent tels quels."""
    if not isinstance(criteres, list):
        return criteres
    lus = [_lignes(texte) for texte in textes]
    rendus = []
    for critere in criteres:
        sous = critere.get("sous_criteres") if isinstance(critere, dict) else None
        if not sous or not isinstance(sous, list):
            rendus.append(critere)
            continue
        voisins = {cle_de(str(s.get("nom") or "")) for c in criteres if isinstance(c, dict) for s in (c, *(c.get("sous_criteres") or [])) if isinstance(s, dict)}
        rendus.append({**critere, "sous_criteres": [d for s in sous for d in _son_detail(s, lus, voisins) or [s]]})
    return rendus


def _son_detail(sous: Any, lus: list[list[_Ligne]], voisins: set[str]) -> Optional[list[dict]]:
    if not isinstance(sous, dict) or not isinstance(sous.get("poids"), (int, float)) or not (cle := cle_de(str(sous.get("nom") or ""))):
        return None
    for lignes in lus:
        for rang, ligne in enumerate(lignes):
            if ligne.note == sous["poids"] and cle in cle_de(ligne.nom) and (trouve := _dessous(ligne, lignes[rang + 1:rang + 1 + _LIGNES_MAX], voisins)):
                return trouve
    return None


def _dessous(coiffe: _Ligne, lignes: list[_Ligne], voisins: set[str]) -> Optional[list[dict]]:
    """Les lignes notées qui suivent, d'une même puce qui n'est pas la sienne, si leurs notes font la sienne et qu'aucune n'est un critère lu."""
    details, somme, puces = [], 0.0, set()
    for ligne in lignes:
        if ligne.note is None:
            continue
        puces.add(ligne.puce)
        dite = cle_de(ligne.nom)
        if len(puces) > 1 or puces & {"", coiffe.puce} or _TOTAL.match(dite) or any(v and v in dite for v in voisins):
            return None
        somme += ligne.note
        details.append({"nom": ligne.nom, "poids": int(ligne.note) if ligne.note == int(ligne.note) else ligne.note})
        if somme >= coiffe.note:
            return details if somme == coiffe.note and 1 < len(details) <= _DETAILS_MAX else None
    return None


def _lignes(texte: str) -> list[_Ligne]:
    """Les lignes du texte ; un intitulé écrit sur deux lignes n'en fait qu'une."""
    lues, debut, marque = [], "", ""
    for brute in texte.split("\n"):
        brute = brute.strip()[:600]
        if not brute:
            continue
        note, puce = _NOTE.search(brute), _PUCE.match(brute)
        nom = brute[puce.end() if puce else 0:note.start() if note else None].strip(" :;,(–—-")
        if puce or not debut:
            debut, marque = nom, (puce["signe"] or str(puce["rang"].count(".") + 1)) if puce else ""
        elif debut[-1:] not in ".:;" and len(debut) + len(nom) < _NOM_MAX:
            debut = f"{debut} {nom}".strip()
        else:
            debut, marque = nom, ""
        lues.append(_Ligne(debut[:1].upper() + debut[1:], float(note[1].replace(",", ".")) if note and debut else None, marque))
        if note:
            debut = ""
    return lues
