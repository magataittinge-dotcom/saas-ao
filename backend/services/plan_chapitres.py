"""Le plan du mémoire quand l'acheteur donne le sien : ses rubriques deviennent les chapitres, dans son ordre et sous ses titres.

Une offre peut être rejetée parce que son mémoire ne suit pas le cadre imposé. Le plan proposé suit donc le cadre de mémoire
joint au dossier, à défaut la liste que le règlement annonce (« le mémoire technique comprendra : … »), et les parties du modèle
s'y rangent :

- une sous-rubrique de l'acheteur devient une partie du chapitre, sous son titre à lui ; un chapitre sans sous-rubrique garde les
  parties du modèle qui traitent son sujet (``services/sujets_memoire.py``) ; ce que le modèle ne traite pas donne une partie nouvelle ;
- une partie du modèle ne sert qu'une fois : deux parties sur le même sujet se répéteraient ;
- ce que le dossier demande ailleurs (cahier des charges, additif), et un sous-critère du règlement que rien ne sert encore,
  gardent la partie du modèle qui les traite, dans le chapitre le plus proche ;
- les autres parties du modèle y sont aussi, décochées : l'entreprise les ajoute d'un geste.

Module pur, sans IA. Les clés du contenu (``partie_a.references``…) ne changent pas : seuls l'ordre et les titres sont ceux de
l'acheteur.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from services.listes_texte import fond
from services.memoire_criteres import _THEMES, _racines_precises
from services.plan_memoire import (
    MAX_TITRE, _partie, _partie_d_une_attendue, parties_de_base, rattacher_criteres, valider,
)
from services.sujets_memoire import Sujet, sujets

_MIN_RUBRIQUES = 3                          # une liste plus courte ne fait pas un plan ; deux suffisent à un cadre joint
_MAX_SOUS, _MAX_SOUS_A_PUCES = 15, 8        # au-delà, les sous-rubriques restent dans la demande du chapitre
_MAX_RUBRIQUES = 30                         # chapitres et sous-rubriques réunis
_MAX_PROPOSEES = 50                         # sur les 60 parties d'un plan : l'entreprise peut encore en ajouter


# ── Titres ────────────────────────────────────────────────────────────────────

_ARTICLE = re.compile(r"(?:l'|(?:les?|la|une?|des|ses|son|sa|leurs?|votre|vos|notre|nos)\s)")
_CANDIDAT = re.compile(
    r"(?:chaque\s|les?\s|la\s|l')(?:candidat|entreprise|entrepreneur|soumissionnaire)s?\s(?:\w+\s){0,2}?"
    r"(?:\w+(?:[eid]ra|[eid]ront|er|ire|dre)|presente|precise|indique|detaille|decrit|expose|explique|joint|fournit|remet)\s")
_ENTREE = re.compile(
    r"(?:(?:une?|des|les|la)\s)?(?:notes?|indications?|precisions?|informations?|renseignements?|explications?|elements?)\s"
    r"(?:\w+\s){0,2}?(?:concernant|indiquant|precisant|decrivant|presentant|detaillant|expliquant|relati(?:f|ve)s?\s(?:a|aux?)|sur|"
    r"suite\s(?:a|aux?)|quant\s(?:a|aux?))\s|la\spresentation\sd'une\s(?=liste\s)")
_COUPE = re.compile(r"\s*[,(;]|\s(?:indiquant|precisant|explicitant|decrivant|detaillant|avec|notamment|y\scompris|ainsi\sque)\s")
_INCISE = re.compile(r"\s(?:et|ou),")         # « … et, le cas échéant, … »
_TITRE_LONG = 80


def titre_court(libelle: str, exact: bool = False) -> str:
    """Le titre d'une rubrique dans le mémoire. ``exact`` (cadre de l'acheteur) : ses mots, tels quels. Dans une phrase du
    règlement : « Des indications concernant la provenance des principales fournitures et, éventuellement, … » se titre
    « Provenance des principales fournitures ». Un titre trop long s'arrête à la fin d'un groupe de mots."""
    titre = libelle
    if not exact:
        for motif in (_CANDIDAT, _ENTREE, _ARTICLE):
            if m := motif.match(fond(titre)):
                titre = titre[m.end():]
    if titre.endswith("…") or not exact and len(titre) > _TITRE_LONG:
        plie = fond(titre)
        incise = _INCISE.search(plie, 25)
        fins = [m.start() for m in _COUPE.finditer(plie, 25, incise.start() if incise else len(plie))]
        fins += [incise.start()] if incise else []
        if fins:
            titre = titre[:max((f for f in fins if f <= _TITRE_LONG), default=fins[0])]
    titre = titre.strip(" ,;:.")
    return titre[:1].upper() + titre[1:MAX_TITRE]


# ── La liste qui donne les chapitres ──────────────────────────────────────────

def liste_du_plan(listes: list[dict]) -> dict | None:
    """Le cadre de mémoire joint au dossier, sinon la première liste des parties du mémoire. Celle d'une pièce technique
    (``plan`` faux) ne donne pas le plan : ses demandes se rangent dans les chapitres."""
    donnees = [l for l in listes if l["plan"]]
    completes = [l for l in donnees if len(l["parties"]) >= _MIN_RUBRIQUES]
    return next((l for l in donnees if l["cadre"] and len(l["parties"]) >= 2), None) or next(
        (l for l in completes if l["memoire"]), completes[0] if completes else None)


def _sous_rubriques(parties: list[dict]) -> dict[str, list[dict]]:
    """Celles qui deviennent des parties, par chapitre : numérotées, ou quelques puces, sans dépasser un plan lisible."""
    gardees = {p["id"]: p["sous"] for p in parties
               if 2 <= len(p["sous"]) <= (_MAX_SOUS if p["sous"][0]["numero"] else _MAX_SOUS_A_PUCES)}
    while gardees and len(parties) + sum(map(len, gardees.values())) > _MAX_RUBRIQUES:
        del gardees[max(gardees, key=lambda i: len(gardees[i]))]
    return gardees


# ── Le rangement ──────────────────────────────────────────────────────────────

@dataclass(eq=False)
class _Chapitre:
    id: str
    titre: str
    sujets: list[Sujet]                     # de quoi parle son titre
    sous: list[dict]                        # les sous-rubriques qui deviennent des parties
    parties: list[dict] = field(default_factory=list)

    def cite(self, cle: str) -> bool:
        """Son titre, ou celui d'une sous-rubrique, parle du sujet de cette partie du modèle, ou d'un sujet voisin."""
        dits = [*self.sujets, *(s for r in self.sous for s in sujets(r["libelle"]))]
        return any(cle == s.principale or cle in (*s.gardees, *s.jumelles, *s.proches) for s in dits)


class _Rangement:
    def __init__(self, liste: dict):
        sous = _sous_rubriques(liste["parties"])
        self.exact = liste["cadre"]
        self.libres = {p["cle"]: p["titre"] for p in parties_de_base()}
        self.ajouts = 0
        self.chapitres: list[_Chapitre] = []
        for p in liste["parties"]:
            titre = titre_court(p["libelle"], self.exact)
            if any(c.titre == titre for c in self.chapitres):
                titre = p["libelle"]
            self.chapitres.append(_Chapitre(p["id"], titre, sujets(p["libelle"]), sous.get(p["id"], [])))
        # Le sujet d'un chapitre lui revient : la sous-rubrique « Analyse du planning » d'un autre ne le prend pas.
        self.reservees: dict[str, _Chapitre] = {}
        for c in self.chapitres:
            for s in c.sujets:
                self.reservees.setdefault(s.principale, c)

    def _prendre(self, c: _Chapitre, cles: tuple[str, ...], titre: str | None = None, attendue: str | None = None,
                 debut: bool = False) -> bool:
        """Range dans le chapitre la première de ces parties du modèle qui est libre ; faux s'il n'y en a pas."""
        for cle in cles:
            if cle in self.libres and self.reservees.get(cle, c) is c:
                habituel = self.libres.pop(cle)
                c.parties.insert(0 if debut else len(c.parties), _partie(cle, titre or habituel, attendue, {"id": c.id, "titre": c.titre}))
                return True
        return False

    def _ajouter(self, c: _Chapitre, titre: str, attendue: str) -> None:
        self.ajouts += 1
        famille = _partie_d_une_attendue(_racines_precises(titre))
        c.parties.append(_partie(f"{famille}.ajout_{self.ajouts}", titre, attendue, {"id": c.id, "titre": c.titre}))

    def plan(self) -> list[dict]:
        return [p for c in self.chapitres for p in c.parties]

    def rubriques(self) -> None:
        """Les rubriques de l'acheteur."""
        for c in self.chapitres:
            for r in c.sous:
                titre = titre_court(r["libelle"], self.exact)
                if not any(self._prendre(c, (s.principale, *s.jumelles), titre, r["id"]) for s in sujets(r["libelle"])):
                    self._ajouter(c, titre, r["id"])
        for c in self.chapitres:
            if c.sous:                      # ce que son titre demande et qu'aucune sous-rubrique ne traite : d'abord en introduction
                for s in c.sujets:
                    intro = not any(p["titre"] == c.titre for p in c.parties)
                    self._prendre(c, (s.principale,), c.titre if intro else None, debut=intro)
            else:
                for cle in dict.fromkeys(cle for s in c.sujets for cle in s.gardees):
                    self._prendre(c, (cle,))
                if len(c.parties) == 1:
                    c.parties[0]["titre"] = c.titre
            if not c.parties:
                self._ajouter(c, c.titre, c.id)

    def _proche(self, racines: frozenset[str], cle: str) -> _Chapitre:
        """Le chapitre qui parle du même sujet, à défaut des mêmes mots, à défaut celui des parties voisines."""
        famille = cle.split(".")[0] + "."
        return max(self.chapitres, key=lambda c: (
            c.cite(cle), len(racines & _racines_precises(" ".join([c.titre, *(r["libelle"] for r in c.sous)]))),
            sum(p["cle"].startswith(famille) for p in c.parties), any(p["cle"] == "partie_c.methodologie" for p in c.parties)))

    def _garder(self, cles: tuple[str, ...], racines: frozenset[str], attendue: str | None = None) -> None:
        cle = next((c for c in cles if c in self.libres), None)
        if cle:
            self.reservees.pop(cle, None)
            self._prendre(self._proche(racines, cle), (cle,), attendue=attendue)

    def autres_demandes(self, demandes: list[dict]) -> None:
        """Ce que le dossier demande ailleurs que dans la liste suivie."""
        for d in demandes:
            racines, dits = _racines_precises(d["libelle"]), sujets(d["libelle"])
            placees = {p["cle"] for p in self.plan()}
            for s in dits:
                if not placees & {s.principale, *s.jumelles}:
                    self._garder((s.principale, *s.jumelles), racines, d["id"])
            titres = [_racines_precises(t) for t in {x for p in self.plan() for x in (p["titre"], p["chapitre"]["titre"])}]
            deja_dite = any(2 * len(racines & t) >= len(racines) for t in titres)
            if not dits and not deja_dite and len(placees) + len(self.libres) < _MAX_PROPOSEES:
                titre = titre_court(d["libelle"])
                self._ajouter(self._proche(racines, _partie_d_une_attendue(racines) + "."), titre, d["id"])

    def criteres(self, criteres: Any) -> None:
        """Les sous-critères du règlement que rien ne sert encore."""
        for c in rattacher_criteres(self.plan(), criteres)["a_couvrir"]:
            racines = _racines_precises(c["nom"])
            if any(racines & _THEMES.get(p["cle"], frozenset()) for p in self.plan()):
                continue                    # une partie gardée à l'instant pour un autre le sert aussi
            directes = [cle for s in sujets(c["nom"]) for cle in (s.principale, *s.jumelles)]
            voisines = sorted((cle for cle in self.libres if racines & _THEMES[cle]), key=lambda cle: -len(racines & _THEMES[cle]))
            self._garder((*directes, *voisines), racines)

    def reste(self) -> None:
        """Les autres parties du modèle, décochées, dans le chapitre le plus proche."""
        proches = {cle: self._proche(_THEMES[cle], cle) for cle in self.libres}
        for cle, c in proches.items():
            self.reservees.pop(cle, None)
            self._prendre(c, (cle,))
            c.parties[-1]["retiree"] = True


def proposer(criteres: Any, listes: list[dict]) -> list[dict] | None:
    """Le plan proposé dans les chapitres de l'acheteur, ou None quand le dossier n'en donne pas (le plan est alors celui du
    modèle, ``plan_memoire.proposer``). ``listes`` : ``parties_annoncees.listes_du_memoire``."""
    liste = liste_du_plan(listes)
    if liste is None:
        return None
    r = _Rangement(liste)
    r.rubriques()
    r.autres_demandes([p for l in listes if l is not liste for p in l["parties"]])
    r.criteres(criteres)
    r.reste()
    return valider(r.plan())
