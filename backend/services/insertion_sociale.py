"""Les heures de travail que le marché réserve à des personnes en insertion, lues sans IA dans le CCAP, à défaut dans le règlement.

Trois marchés sur douze lus en décembre 2026 en imposent (« 280 heures », « 5 % du volume d'heures des travaux »), au milieu d'un article de
trois pages : une embauche, de l'intérim d'insertion ou une sous-traitance à prévoir avant de répondre. Un acheteur qui n'y fait
qu'encourager n'impose rien. Synorix dit combien et où c'est écrit ; il n'en dit jamais le coût."""
from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from itertools import islice
from typing import Optional

from models.project import types_portant
from services.listes_texte import Texte, fond, ligne_de_sommaire
from services.rc_article import phrase_entiere

# Toutes ces expressions se lisent sur un texte sans accents ni capitales, aux positions de l'original.
_CITEE = re.compile(r"\binsertion\s+(?:sociale|professionnelle|par\s+l.\s?activite)|\bd.\s?insertion\b(?!\s+paysag)")
_ACTION = re.compile(r"\b(?:clauses?|actions?|demarches?|heures?|obligations?)\b[^.;]{0,60}\binsertion\b")
_OBLIGE = re.compile(r"\b(?:devr(?:a|ont)|doi(?:t|vent)|s.\s?engage(?:nt)?|est\s+tenue?|obligat\w+|comporte\w*|impose\w*|exige\w*|du\s+(?:pour|par)|dues?|reserver|fixee?s?|minim\w+"
                     r"|au\s+moins|a\s+hauteur|est\s+de)\b")
_NIE = re.compile(r"\bn(?:e\s|.\s?)(?:\w+\s+){0,3}?(?:pas|aucune?|ni)\b|\bsans\s+objet\b|\bnon\s+(?:concerne|applicable)|\bencourag|\bsouhait|\bfacultati|\binvite")
_SANS_OBJET = re.compile(r"[\s:.–—-]{0,6}(?:sans\s+objet|neant|non\s+(?:concerne|applicable))\b")
_N = r"(\d{1,3}(?:[ .\u00a0\u202f]\d{3})+|\d{1,5})"
_H = r"\s*(?:h\b|heures?\b)"
_HEURES = (
    re.compile(rf"\b(?:heures?|volume|nombre|horaire)\b[^.;%\n]{{0,40}}(?:\n[^.;%\n]{{0,40}})?\binsertion\b(?:(?!\b(?:penalite|par\s+heure)\b)[^.;%€]){{0,120}}?\b{_N}{_H}"),
    re.compile(rf"\b{_N}{_H}[^.;%€]{{0,60}}?\binsertion\b"),
)
# « vous accueillez un stagiaire pendant 35 heures minimum », à l'article « Insertion sociale » : ni des heures de travail, ni une embauche
_PLANCHER = re.compile(r"\b(?:pouv\w+|peut|pourra|saurait)\s+(?:pas\s+)?etre\s+inferieure?\s+a\s*$")
_STAGE = re.compile(rf"\b(?:accueil\w*|recev\w*|recoi\w*)\b[^.;%€]{{0,60}}?\b(?:stagiaires?|stages?|immersion)\b[^.;%€]{{0,80}}?\b{_N}{_H}")
_A_COTE = 700
_PART = re.compile(r"\b(\d{1,2}(?:[.,]\d+)?)\s*%[^.;€]{0,60}?\b(?:heures?|temps|horaires?|effectifs?|main\s+d.\s?oeuvre)\b")
_ENVIRON = r"(?:\s*\([^()\n]{0,40}\))?"         # « 70 heures (environ 2 semaines) »
_LIGNE_DE_LOT = re.compile(rf"^\W{{0,4}}(?:lot\s*(?:n\s?[°o]\s?)?0?(\d{{1,2}})\b[^\n€%]{{0,120}}?\b{_N}{_H}?|0?(\d{{1,2}})\b(?!{_H})[^\n€%]{{0,120}}?\b{_N}{_H}){_ENVIRON}\W*$", re.M)
# « Lots | Volume d'heures d'insertion », puis « 1 Démolition - Curage 35 » : l'unité n'est que dans l'en-tête
_EN_TETE = re.compile(r"^\W{0,4}lots?\b[^\n\d]{0,80}\bheures?\b[^\n\d]{0,60}$", re.M)
_RANGEE = re.compile(rf"\W{{0,4}}(?:lot\s*(?:n\s?[°o]\s?)?)?0?(\d{{1,2}})\b[^€%]{{0,160}}?[^\d\s]\W*\s{_N}(?:{_H})?{_ENVIRON}\W*$")
_UN_LOT = re.compile(r"\blots?\b")               # « Lot 1 : 350 heures » ne vaut que pour lui
_PAR_LOT = re.compile(r"\b(?:lots?|suivants?|suivante|ci\s?-?\s?(?:dessous|apres)|tableau)\b")
_LISTE = 2500                                 # caractères après « heures d'insertion par lot : »
_SOUS_L_ANNONCE = 400                         # où commence un tableau annoncé
_REGARDEES = 120                              # l'article en parle une cinquantaine de fois


def _entier(ecrit: str) -> int:
    return int(re.sub(r"\D", "", ecrit))


def _phrases(t: Texte) -> Iterator[tuple[str, int, int]]:
    """Les phrases du dossier qui en parlent, où elles en parlent et où elles finissent ; pas le sommaire."""
    fin = -1
    for m in islice(_CITEE.finditer(t.plie), _REGARDEES):
        if m.start() < fin or ligne_de_sommaire(t.lignes(t.brut.rfind("\n", 0, m.start()) + 1, 1)[0]):
            continue
        phrase, fin = phrase_entiere(t, m.start(), m.end())
        yield phrase, m.end(), fin


def _sans_la_liste(phrase: str) -> str:
    """« …le nombre d'heures d'insertion est fixé comme suit : », sans la liste qui suit."""
    deux_points = phrase.find(":", _CITEE.search(fond(phrase)).end())
    return phrase[:deux_points + 1] if deux_points >= 0 else phrase


def _par_lot(t: Texte, debut: int) -> tuple[dict[str, int], str]:
    """« Lot 1 – Gros œuvre : 350 heures », ligne à ligne, sous la phrase qui les annonce ; ou les rangées d'un tableau, sous leur
    en-tête, qui est alors le passage à montrer."""
    ligne_d_avant = t.plie.rfind("\n", 0, debut) + 1
    if en_tete := _EN_TETE.search(t.plie[ligne_d_avant:debut + _SOUS_L_ANNONCE]):
        lots, coupee, sous = {}, "", ligne_d_avant + en_tete.end()
        for ligne in t.plie[sous:sous + _LISTE].split("\n")[1:]:
            if m := _RANGEE.match(f"{coupee} {ligne}".strip()):
                lots[f"lot{int(m[1])}"], coupee = _entier(m[2]), ""
            elif coupee or not ligne.strip():
                break
            else:
                coupee = ligne                      # un nom de lot sur deux lignes
        if lots:
            return lots, t.brut[ligne_d_avant + en_tete.start():sous].strip()
    return {f"lot{int(m[1] or m[3])}": _entier(m[2] or m[4]) for m in _LIGNE_DE_LOT.finditer(t.plie[debut:debut + _LISTE])}, ""


def _lire(t: Texte) -> tuple[Optional[dict], Optional[str]]:
    impose = nie = None
    for phrase, ici, fin in _phrases(t):
        dite = fond(phrase)
        if _PAR_LOT.search(dite) and _ACTION.search(dite) and (lue := _par_lot(t, ici))[0]:
            return {"par_lot": lue[0]}, lue[1] or _sans_la_liste(phrase)
        if _NIE.search(dite) or _SANS_OBJET.match(t.plie, fin):
            nie = nie or phrase
            continue
        if heures := next((m for motif in _HEURES if (m := motif.search(dite)) and not _UN_LOT.search(m[0])), None):
            plancher = _PLANCHER.search(dite, 0, heures.start(1)) is not None      # « ce seuil ne pouvant être inférieur à 35 heures »
            return {"heures": _entier(heures[1]), **({"plancher": True} if plancher else {})}, phrase
        if _ACTION.search(dite) and _OBLIGE.search(dite):
            if part := _PART.search(dite):
                return {"part": part[1].replace(".", ",")}, phrase
            impose = impose or phrase
    if stage := _stage(t):
        return stage
    return ({}, impose) if impose and not nie else (None, None)


def _stage(t: Texte) -> Optional[tuple[dict, str]]:
    """Le stagiaire à accueillir, quand le passage parle d'insertion."""
    for m in islice(_STAGE.finditer(t.plie), _REGARDEES):
        phrase = phrase_entiere(t, m.start(), m.end())[0]
        if _CITEE.search(t.plie, max(0, m.start() - _A_COTE), m.end() + _A_COTE) and not _NIE.search(fond(phrase)):
            return {"stage": _entier(m[1])}, phrase
    return None


def du_dossier(pieces: Iterable) -> tuple[Optional[dict], Optional[dict]]:
    """({"heures": 280} ou {"part": "5"} ou {"par_lot": {"lot1": 350}} ou {"stage": 35} ou {} quand rien n'est chiffré, où c'est écrit) ;
    (None, None) : rien n'est imposé."""
    pieces = [p for p in pieces if getattr(p, "extracted_text", None)]
    vague = None, None
    for type_ in ("ccap", "rc"):
        for piece in (p for p in pieces if (p.type or "") in types_portant(type_)):
            lu, phrase = _lire(Texte(piece.extracted_text))
            if lu is None:
                continue
            trouve = lu, {"document": piece.file_name, "page": None, "excerpt": phrase}
            if lu:
                return trouve
            vague = vague if vague[1] else trouve
    return vague


def en_parle(texte: str) -> bool:
    return _CITEE.search(fond(texte)) is not None or _ACTION.search(fond(texte)) is not None


def du_lot(champ: Optional[dict], lot: Optional[str]) -> Optional[dict]:
    """Les seules heures du lot ouvert ; ``cite`` faux : le dossier les fixe lot par lot, sans nommer celui-ci."""
    valeur = (champ or {}).get("value")
    if not valeur or "par_lot" not in valeur:
        return champ
    siennes = valeur["par_lot"].get(lot or "")
    return {**champ, "value": {"heures": siennes} if siennes else {"cite": False}}
