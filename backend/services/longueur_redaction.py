"""Combien de mots pour chaque partie d'un mémoire qui a une limite de pages.

Annoncer la limite à l'IA ne suffit pas : à qui on en demandait 20 à 25, elle a écrit 50 à 55 pages. Elle tient bien mieux un nombre de
mots, donné partie par partie ; au moins et au plus, car sous un simple plafond elle s'arrête aux deux tiers. Il se calcule donc avant
d'écrire : la place que la page de garde, le sommaire, les titres et les dessins laissent au texte, partagée selon ce que chaque partie
demande d'ordinaire et les points qu'elle rapporte.

Module pur : ni base, ni fichier, ni modèle. L'appelant compte les pages (``pages_memoire``), sur un texte de remplissage.
"""
from __future__ import annotations

from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from functools import partial
from typing import Any, Protocol

from services.limite_pages import PRESENTATION_COURTE, presentation
from services.memoire_criteres import _racines, _racines_precises
from services.structure_memoire import MODELE, chapitre_de, cle_entiere, parties_suivies, plan_range
from services.visuels.assemblage import PLANNING_ECRIT

PREAMBULE = "preambule"

# Les mots de chaque section dans un mémoire de vingt à vingt-cinq pages.
_D_ORDINAIRE = {
    "partie_a.implantation": 120, "partie_a.historique": 120, "partie_a.engagement_qualitatif": 150, "partie_a.activites": 180,
    "partie_a.organigramme": 150, "partie_a.roles_missions": 350, "partie_a.moyens_informatiques": 120, "partie_a.vehicules": 120,
    "partie_a.materiel": 250, "partie_a.references": 300, "partie_a.fournisseurs": 200,
    "partie_b.demarrage": 350, "partie_b.interlocuteur": 200, "partie_b.qualite_ouvrages": 450, "partie_b.respect_planning": 450,
    "partie_b.securite": 500, "partie_b.dechets": 300, "partie_b.environnement": 350,
    "partie_c.methodologie": 1800, "partie_c.effectifs": 250, "partie_c.materiels": 300, "partie_c.hygiene_securite": 500,
    "partie_c.mesures_environnementales": 350, "partie_c.gpa": 200, "partie_c.delai": 450,
}
_AJOUT = 500                    # une partie propre au dossier
_PREAMBULE = (30, 200)          # le moins, le plus : une phrase quand l'acheteur ne laisse que quelques pages
_MOINS = 40                     # en dessous, une partie ne dit rien
_QUELQUES_PHRASES, _ASSEZ_LONG = 50, 100        # jusque-là une partie n'a ni tableau ni intertitre ; à partir de là elle en a
_AU_MOINS = 0.92                # de son nombre de mots
_ECART = 1.5                    # une partie très bien notée ne se délaie pas pour autant
_AU_LARGE = 1.2                 # ni un mémoire à qui la limite laisse de la place
_A_L_AISE = 2.5                 # sans consigne de longueur, l'IA écrit une à deux fois plus que ces tailles : au-delà, la limite ne change rien
_MARGE = 0.97                   # l'IA compte les mots à peu près, et plutôt en dessous

# Ce qu'un mémoire très court laisse de côté, dans cet ordre. L'organigramme et les références n'y sont pas : l'acheteur les attend. Le
# planning non plus, sauf quand il l'a demandé dans son propre fichier (`planning_remis`).
DESSINS = {
    "carte": "la carte", "moyens matériels": "le dessin des matériels", "schéma de méthodologie": "le schéma de la méthodologie",
    "moyens humains": "le dessin des effectifs", PLANNING_ECRIT: "le dessin du planning",
}
_PLANNING = {"gantt": "le planning, remis dans son propre fichier"}
_DEJA_AILLEURS = {"moyens matériels", PLANNING_ECRIT, *_PLANNING}       # le texte nomme les matériels, et donne le calendrier ; l'autre fichier porte le planning
_PART_DES_DESSINS = 1 / 4


class _Pages(Protocol):
    def comptees(self, sans: Any) -> int: ...


class Compter(Protocol):
    """Les pages du Word que donnerait ce contenu ; avec des ``chapitres``, celles du fichier de l'acheteur qui les porte, ou les leurs
    seules quand il en a d'autres."""
    def __call__(self, contenu: dict, chapitres: Collection[str] | None = None) -> _Pages: ...


@dataclass(frozen=True)
class Longueur:
    """La longueur que doit avoir un mémoire."""
    limite: dict | None                     # ``limite_pages.limite_retenue`` ; None : seules les notes en ont une
    mots: dict[str, tuple[int, int]]        # au moins et au plus, par section : « preambule », « partie_c.methodologie »
    notes: tuple[dict, ...] = ()            # ``limite_des_notes`` : celles que le dossier tire de ce mémoire, et qui le resserrent

    def au_plus(self, sections: Iterable[str]) -> int:
        return sum(self.mots[section][1] for section in sections)


def _plan_habituel() -> list[dict]:
    return [{"partie": partie, "sous_cle": cle, "titre": titre} for partie, sections in MODELE.items() for cle, titre in sections]


class _Tailles:
    """Ce que chaque partie demande de place : pour moitié ce qu'elle prend d'ordinaire, pour moitié les points qu'elle rapporte. Plus la
    limite est courte, plus les points l'emportent : en deux pages, tout se dit en peu de mots, et l'acheteur note."""

    def __init__(self, plan: list[dict]) -> None:
        self.d_ordinaire = {cle: _D_ORDINAIRE.get(cle, _AJOUT) for cle in map(cle_entiere, plan)}
        self.en_tout = sum(self.d_ordinaire.values())
        points = _points(plan, self.d_ordinaire)
        self.notees = {cle: self.en_tout / sum(points.values()) * points.get(cle, 0) for cle in self.d_ordinaire} if points else self.d_ordinaire

    def pour(self, total: float) -> dict[str, float]:
        """Les tailles, l'une par rapport à l'autre, d'un mémoire de ``total`` mots."""
        court = min(1, max(total, 1) / self.en_tout)
        return {cle: min(_ECART * mots / court, mots * court / 2 + self.notees[cle] * (1 - court / 2)) for cle, mots in self.d_ordinaire.items()}


def _points(plan: list[dict], d_ordinaire: dict[str, float]) -> dict[str, float]:
    """Les points des sous-critères du règlement, partie par partie ; sans pondération, chacun compte autant. Au plan de l'acheteur, ceux
    d'un sous-critère vont au chapitre qui lui répond ou qui en porte le nom ; quand plusieurs le portent, à tous ceux qui ne servent que lui (les huit
    questions d'un cadre environnemental, dont cinq disent « déchets ») ; à défaut à ceux dont une partie le sert ; au plan habituel, aux parties qui le servent. La méthodologie, qui touche à tout, n'y prend pas plus qu'une partie ordinaire."""
    groupes: dict[str, list[dict]] = {}
    for p in plan:
        groupes.setdefault(p["chapitre"]["id"] if p.get("chapitre") else cle_entiere(p), []).append(p)
    criteres = {(c.get("id"), c["nom"], c.get("part", c["poids"]), c.get("critere")) for p in plan for c in p.get("criteres") or ()}
    ponderes = all(poids for _id, _nom, poids, _critere in criteres)
    points: dict[str, float] = {}
    for identifiant, nom, poids, critere in criteres:
        racines = _racines_precises(nom)
        servent = {id(g): [any((c.get("id"), c["nom"]) == (identifiant, nom) for c in p.get("criteres") or ()) for p in g] for g in groupes.values()}
        du_nom = [g for g in groupes.values() if g[0].get("chapitre") and racines & _racines_precises(g[0]["chapitre"]["titre"])]
        entiers = [g for g in groupes.values() if all(servent[id(g)])]
        if identifiant in groupes:
            siens = [groupes[identifiant]]
        elif du_critere := [g for g in groupes.values() if critere and g[0].get("chapitre") and _racines(g[0]["chapitre"]["titre"]) == _racines(critere)]:
            siens = du_critere                                  # le chapitre porte le nom du critère entier : tous ses sous-critères y sont
        elif len(du_nom) > 1 and all(g in entiers for g in du_nom):
            siens = entiers
        else:
            siens = du_nom or [g for g in groupes.values() if any(servent[id(g)])]
        poids_des_groupes = [sum(min(d_ordinaire[cle_entiere(p)], _AJOUT) for p in g) for g in siens]
        for groupe, du_groupe in zip(siens, poids_des_groupes):
            de_ses_parties = sum(d_ordinaire[cle_entiere(p)] for p in groupe)
            for cle in map(cle_entiere, groupe):
                points[cle] = points.get(cle, 0) + ((poids if ponderes else 1) * du_groupe / sum(poids_des_groupes)
                                                    * d_ordinaire[cle] / de_ses_parties)
    return points


def _partager(total: float, demandees: _Tailles, ouvre: bool = True) -> dict[str, int]:
    """``total`` mots entre le préambule et les parties, à la dizaine. ``ouvre`` : faux pour un fichier qui n'est pas le premier du mémoire,
    il n'a pas de préambule."""
    moins, plus = _PREAMBULE
    preambule = min(plus, max(moins, total / 20)) if ouvre else 0
    tailles = demandees.pour(total)
    pour_un = (total - preambule) / sum(tailles.values())
    return {**({PREAMBULE: int(preambule) // 10 * 10} if ouvre else {}),
            **{cle: max(_MOINS, int(taille * pour_un) // 10 * 10) for cle, taille in tailles.items()}}


def _fourchette(au_plus: int) -> tuple[int, int]:
    return int(_AU_MOINS * au_plus) // 10 * 10, au_plus


def _remplissage(mots: float) -> str:
    """Un texte qui prend la place de ``mots`` mots de l'IA : ses listes, ses tableaux et ses intertitres en font tenir 375 par page, ce
    texte plein 511. En quelques phrases, elle n'en met pas, et ses mots sont plus courts que celui-ci : sept parties de 60 mots laissaient
    une demi-page blanche sur deux."""
    aere = min(1, max(0, mots - _QUELQUES_PHRASES) / (_ASSEZ_LONG - _QUELQUES_PHRASES))
    pleins = ["chantier"] * int(mots * (0.9 + 0.46 * aere) + 15 * aere)
    return "\n\n".join(" ".join(pleins[i:i + 60]) for i in range(0, len(pleins), 60))


def _contenu(plan: list[dict] | None, texte: Callable[[str], str]) -> dict:
    contenu: dict[str, Any] = {PREAMBULE: texte(PREAMBULE), **{partie: {} for partie in MODELE}}
    for p in plan or _plan_habituel():
        contenu[p["partie"]][p["sous_cle"]] = texte(cle_entiere(p))
    return {**contenu, "_plan": plan_range(plan)} if plan else contenu


def esquisse(plan: list[dict] | None) -> dict:
    """Un mémoire pas encore écrit, pour savoir quels dessins il portera : chaque partie y a un texte, et la méthodologie ses étapes, dont
    l'export fait un schéma."""
    etapes = "\n\n".join(f"### Étape {n} : étape des travaux n° {n}" for n in range(1, 7))
    return _contenu(plan, lambda section: etapes if section == "partie_c.methodologie" else "À écrire.")


def au_plus_court(contenu: dict) -> dict:
    """Ce mémoire, dont chaque partie ne dirait que le minimum."""
    court = _remplissage(_MOINS)
    return {**contenu, PREAMBULE: "", **{partie: {cle: court for cle, texte in (contenu.get(partie) or {}).items() if texte} for partie in MODELE}}


def dessins_de_trop(limite: dict | None, places: dict[str, float], corps: float | None = None, *, planning_a_part: bool = False) -> dict[str, str]:
    """Les dessins qui ne laisseraient pas assez de place au texte, et comment les nommer. ``places`` : la part de page que chacun prend ;
    ``corps`` : ce que laisse le cadre de l'acheteur (`cadre_acheteur.Cadre.place`). Sans lui, notre page de garde et notre sommaire en prennent.
    En quelques pages, rien ne se dit deux fois : ni la liste des matériels, que le texte nomme, ni le planning remis à part."""
    if not limite:
        return {}
    court = (limite["pages"] if corps is None else corps) <= PRESENTATION_COURTE
    if corps is None:
        devant = presentation(limite)
        corps = limite["pages"] - (devant.garde and "garde" not in limite["sans"]) - (devant.sommaire and "sommaire" not in limite["sans"])
    reste, de_trop = sum(places.values()), {}
    for nom, libelle in {**DESSINS, **(_PLANNING if planning_a_part else {})}.items():
        if nom in places and (reste > corps * _PART_DES_DESSINS or court and nom in _DEJA_AILLEURS):
            reste -= places[nom]
            de_trop[nom] = libelle
    return de_trop


def _le_plus(bas: float, haut: float, tient: Callable[[float], bool]) -> float:
    """Le plus grand nombre de mots qui tient, de ``bas`` (admis d'office) à ``haut`` : à deux centièmes près de lui, dix mots au moins. Deux
    centièmes de ``haut`` en perdaient deux cents, sur les six cents de deux pages."""
    if tient(haut):
        return haut
    while haut - bas > max(10, bas / 50):
        milieu = (bas + haut) / 2
        bas, haut = (milieu, haut) if tient(milieu) else (bas, milieu)
    return bas


def longueur_a_tenir(limite: dict | None, plan: list[dict] | None, compter: Compter) -> Longueur | None:
    """Les mots que chaque partie de ``plan`` (``plan_fiches.pour_generation`` ; None : les 25 sections du modèle) peut prendre pour que
    le mémoire tienne dans ``limite``. None : pas de limite, ou elle est assez large pour ne rien changer."""
    if not limite:
        return None
    if not limite.get("fichiers") or not plan:
        mots = _mots_a_tenir(limite, plan, compter)
        return mots and Longueur(limite, mots)
    if limite.get("chapitres"):
        return _chapitre_par_chapitre(limite, plan, compter)
    mots, serre = {}, False
    for fichier in limite["fichiers"]:                          # chacun a la sienne : la place de l'un ne sert pas à l'autre
        siennes = [p for p in plan if (p.get("chapitre") or {}).get("id") in fichier["chapitres"]]
        tenus = _mots_a_tenir(fichier, siennes, partial(compter, chapitres=fichier["chapitres"]), ouvre=not mots) if siennes and fichier["pages"] else None
        serre = serre or tenus is not None
        mots |= tenus or (_mots_au_large(siennes, ouvre=not mots) if siennes else {})
    return Longueur(limite, mots) if serre else None


def avec_les_notes(longueur: Longueur | None, plan: list[dict], notes: Iterable[tuple[dict, list[dict], Compter]]) -> Longueur | None:
    """``longueur``, quand le règlement veut aussi certaines parties dans une note à part qui a sa limite (``limite_des_notes``) : ces parties-là
    tiennent dans la note, les autres gardent leur place. ``notes`` : (sa limite, ses parties du plan, de quoi compter ses pages)."""
    mots: dict[str, tuple[int, int]] = {}
    serrees = []
    for limite, siennes, compter in notes:
        if siennes and longueur and compter(_contenu(siennes, lambda section: _remplissage(longueur.mots.get(section, (0, 0))[1]))).comptees(limite["sans"]) <= limite["pages"]:
            continue                                            # aussi longues que le mémoire les veut, elles tiennent dans la note
        tenus = siennes and _mots_a_tenir(limite, siennes, compter, ouvre=False) or {}
        plus_courts = {s: f for s, f in tenus.items() if all(f[1] < autre[s][1] for autre in (mots, longueur.mots if longueur else {}) if s in autre)}
        if plus_courts:
            serrees.append(limite)
            mots |= plus_courts
    if not mots:
        return longueur
    if longueur:
        return Longueur(longueur.limite, longueur.mots | mots, tuple(serrees))
    libres = [p for p in plan if cle_entiere(p) not in mots]
    return Longueur(None, (_mots_au_large(libres, ouvre=True) if libres else {PREAMBULE: _fourchette(_PREAMBULE[1])}) | mots, tuple(serrees))


def _chapitre_par_chapitre(limite: dict, plan: list[dict], compter: Compter) -> Longueur | None:
    """De même quand l'acheteur limite certains chapitres : les autres parties gardent leur place ordinaire, ou celle que leur laisse la limite
    de tout le mémoire (``en_tout``), la plus courte des deux. Le préambule prend la sienne sur les pages du premier chapitre, qu'il ouvre."""
    mots: dict[str, tuple[int, int]] = {}
    for f in limite["fichiers"]:
        siennes = [p for p in plan if (p.get("chapitre") or {}).get("id") in f["chapitres"]]
        mots |= siennes and _mots_a_tenir(f, siennes, partial(compter, chapitres=f["chapitres"]), ouvre=siennes[0] is plan[0], entier=plan) or {}
    en_tout = limite.get("en_tout") and _mots_a_tenir(limite["en_tout"], plan, compter) or {}
    if not mots:
        return Longueur(limite, en_tout) if en_tout else None
    libres = [p for p in plan if cle_entiere(p) not in mots]
    au_large = _mots_au_large(libres, ouvre=True) if libres else {PREAMBULE: _fourchette(_PREAMBULE[1])}
    par_chapitre = au_large | mots
    return Longueur(limite, {section: min(f, en_tout.get(section, f), key=lambda fourchette: fourchette[1]) for section, f in par_chapitre.items()})


def _mots_a_tenir(limite: dict, plan: list[dict] | None, compter: Compter, ouvre: bool = True,
                  entier: list[dict] | None = None) -> dict[str, tuple[int, int]] | None:
    """``entier`` : tout le plan, quand ``plan`` n'en est qu'un chapitre ; il se compte entre ceux qui l'entourent."""
    tailles = _Tailles(plan or _plan_habituel())
    d_ordinaire = sum(tailles.pour(tailles.en_tout).values())

    def tient(total: float) -> bool:
        mots = _partager(total, tailles, ouvre)
        contenu = _contenu(entier or plan, lambda section: _remplissage(mots.get(section, _MOINS if entier and section != PREAMBULE else 0)))
        return compter(contenu).comptees(limite["sans"]) <= limite["pages"]

    place = _le_plus(0, _A_L_AISE * d_ordinaire, tient)
    if place >= _A_L_AISE * d_ordinaire:
        return None
    mots = _partager(min(place * _MARGE, _AU_LARGE * d_ordinaire), tailles, ouvre)
    return {section: _fourchette(n) for section, n in mots.items()}


def _mots_au_large(plan: list[dict], ouvre: bool) -> dict[str, tuple[int, int]]:
    tailles = _Tailles(plan)
    return {section: _fourchette(n) for section, n in _partager(_AU_LARGE * sum(tailles.pour(tailles.en_tout).values()), tailles, ouvre).items()}


def pour_refaire(longueur: Longueur, contenu: dict, partie: str, cle: str, compter: Compter) -> Longueur:
    """La même, pour une partie refaite dans un mémoire déjà écrit : la place que les autres lui laissent, à un tiers près de la sienne."""
    section, limite = f"{partie}.{cle}", longueur.limite
    prevus, en_tout, tous = longueur.mots[section][1], limite.get("en_tout"), compter
    if limite.get("fichiers"):
        chapitre = next((chapitre_de(p) or {} for p in parties_suivies(contenu) or [] if cle_entiere(p) == section), {}).get("id")
        limite = next((f for f in limite["fichiers"] if chapitre in f["chapitres"]), None)
        if not limite or not limite["pages"]:                   # ce chapitre n'a pas de limite
            return longueur
        compter = partial(compter, chapitres=limite["chapitres"])

    def tient(mots: float) -> bool:
        essai = {**contenu, partie: {**(contenu.get(partie) or {}), cle: _remplissage(mots)}}
        return compter(essai).comptees(limite["sans"]) <= limite["pages"] and (not en_tout or tous(essai).comptees(en_tout["sans"]) <= en_tout["pages"])

    mots = _le_plus(prevus * 2 / 3, prevus * 4 / 3, tient)
    return Longueur(longueur.limite, {**longueur.mots, section: _fourchette(int(mots) // 10 * 10)})
