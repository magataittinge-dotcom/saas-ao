"""Assemble les visuels d'un mémoire à partir des données saisies (jamais inventées).

Chaque générateur renvoie None quand il n'a pas de donnée : le bloc disparaît.
Une erreur dans un visuel ne casse jamais l'export : elle est journalisée et le
visuel est omis.
"""
from __future__ import annotations

import logging

from services.moyens_declares import MATERIEL, VEHICULES, du_profil, elements
from services.structure_memoire import chapitres_du_memoire

from .couleurs import ACCENT_PAR_DEFAUT, Theme, couleur_dominante_logo
from .modele import Visuel

logger = logging.getLogger(__name__)

# Le plan du mémoire ne garde pas toujours la section d'un visuel : la première de celles-ci qu'il garde le porte, là où le texte en parle.
# Aucune : rien de tel n'est demandé, le visuel ne sort pas.
HOTES = {
    "organigramme": ("partie_a.organigramme", "partie_a.roles_missions", "partie_c.effectifs"),
    "moyens humains": ("partie_c.effectifs", "partie_a.roles_missions", "partie_a.organigramme"),
    "moyens matériels": ("partie_c.materiels", "partie_a.materiel", "partie_a.vehicules"),
    "gantt": ("partie_c.delai", "partie_b.respect_planning", "partie_c.methodologie"),
}
PLANNING_ECRIT = "planning écrit"           # dessiné d'après le calendrier du texte : le tableau reste quand la place manque au dessin


# Ce que ces dessins disent déjà, et ce qu'il reste au texte à dire : l'IA le sait avant d'écrire (``memoire_appels``).
DEJA_DIT = {
    "références": ("un tableau donne pour chaque référence l'opération, le lieu, le maître d'ouvrage, l'année et le montant",
                   "nomme-la et dis ce qu'elle prouve pour CE chantier"),
    "moyens matériels": ("une liste donne chaque matériel et sa quantité", "dis à quoi sert ici chacun de ceux qui comptent"),
    "gantt": ("un planning à barres montre les phases, semaine par semaine", "dis ce qui fait tenir le délai"),
}


def _hote(nom: str, gardees: set[str], sinon: tuple[str, ...] = ()) -> str | None:
    """La section qui porte ce visuel. ``gardees`` : celles du mémoire."""
    return next((h for h in HOTES.get(nom, sinon) if h in gardees), None)


def _texte(contenu: dict | None, hote: str) -> str:
    partie, _, section = hote.partition(".")
    return ((contenu or {}).get(partie) or {}).get(section) or ""


def _placer(visuel: Visuel | None, nom: str, visuels: list[Visuel], gardees: set[str]) -> None:
    """Ajoute le visuel à la liste, dans la section qui le porte."""
    if visuel and (hote := _hote(nom, gardees, (".".join(visuel.section),))):
        visuel.section, visuel.nom = tuple(hote.split(".")), nom
        visuels.append(visuel)


def _dessine(visuel: Visuel) -> bool:
    """Calcule son PNG de repli : une erreur de rastérisation le fait disparaître ici, jamais dans la construction du Word."""
    try:
        return bool(visuel.tableau or visuel.png)
    except Exception as exc:       # journal sans donnée personnelle
        logger.warning("Visuel %s omis : %s", ".".join(visuel.section), type(exc).__name__)
        return False


def construire_visuels(variables: dict, cfg, logo_image: bytes | None = None, team_members=None,
                       references=None, profile_overrides: dict | None = None,
                       content_json: dict | None = None, *, lot: str | None = None, images: bool = True, debout: bool = False) -> list[Visuel]:
    """``images=False`` : sans leurs PNG de repli, longs à calculer ; assez pour compter les pages (``pages_memoire``).
    ``debout`` : le planning aussi, quelle que soit sa durée. ``lot`` : le nom de celui du mémoire, qui écarte les engins d'un autre métier."""
    visuels: list[Visuel] = []
    gardees = {f"{section.partie}.{section.cle}" for chapitre in chapitres_du_memoire(content_json) for section in chapitre.sections}

    th = Theme(couleur_dominante_logo(logo_image) if logo_image else ACCENT_PAR_DEFAUT)

    from .organigramme import construire, personnes_du_chantier
    equipe = personnes_du_chantier(cfg, team_members, variables)
    if variables.get("include_organigramme"):
        try:
            _placer(construire(equipe, th), "organigramme", visuels, gardees)
        except Exception as exc:
            logger.warning("Organigramme omis : %s", type(exc).__name__)

    # Schéma de la méthodologie : intertitres du texte rédigé (aucun appel IA)
    try:
        from . import methode
        _placer(methode.construire(_texte(content_json, "partie_c.methodologie"), th), "schéma de méthodologie", visuels, gardees)
    except Exception as exc:
        logger.warning("Schéma de méthodologie omis : %s", type(exc).__name__)

    if variables.get("gantt_phases") or content_json:
        try:
            from services.calendrier_ecrit import a_dessiner

            from .gantt import construire as gantt
            if variables.get("gantt_phases"):
                _placer(gantt(variables["gantt_phases"], th, debout=debout), "gantt", visuels, gardees)
            elif (ecrit := a_dessiner(content_json)) and (dessine := gantt(ecrit.phases, th, debout=debout, espacees=ecrit.espacees)):
                dessine.section, dessine.nom = tuple(ecrit.section.split(".")), PLANNING_ECRIT
                visuels.append(dessine)
        except Exception as exc:
            logger.warning("Gantt omis : %s", type(exc).__name__)

    # Moyens humains (C.2) et matériels (C.3) : toujours, dès qu'il y a une donnée saisie
    try:
        from . import moyens
        _placer(moyens.construire_humains(equipe, variables.get("nb_ouvriers"), th), "moyens humains", visuels, gardees)
        corriges, ecartes = profile_overrides or {}, {MATERIEL: variables.get("materiel_ecarte") or ()}
        declares = [e for champ in (MATERIEL, VEHICULES)
                    for e in (elements(None, corriges[champ]) if champ in corriges else du_profil(champ, cfg, ecartes=ecartes.get(champ, ()), lot=lot))]
        items = moyens.lignes_materiel(*declares, variables.get("materiel_specifique"))
        if (hote := _hote("moyens matériels", gardees)) and not moyens.en_tableau(items, _texte(content_json, hote)):
            _placer(moyens.construire_materiels(items, th), "moyens matériels", visuels, gardees)
    except Exception as exc:
        logger.warning("Moyens omis : %s", type(exc).__name__)

    # Tableau des références (A.10)
    try:
        from . import references as refs
        _placer(refs.construire(references, th.accent), "références", visuels, gardees)
    except Exception as exc:
        logger.warning("Tableau des références omis : %s", type(exc).__name__)
    return [v for v in visuels if _dessine(v)] if images else visuels
