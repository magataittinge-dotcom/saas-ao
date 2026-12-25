"""Assemble les visuels d'un mémoire à partir des données saisies (jamais inventées).

Chaque générateur renvoie None quand il n'a pas de donnée : le bloc disparaît.
Une erreur dans un visuel ne casse jamais l'export : elle est journalisée et le
visuel est omis.
"""
from __future__ import annotations

import logging
from types import SimpleNamespace

from services.structure_memoire import parties_par_chapitres

from .couleurs import ACCENT_PAR_DEFAUT, Theme, couleur_dominante_logo
from .modele import Visuel

logger = logging.getLogger(__name__)

# Au plan habituel, chaque visuel a sa section. Au plan de l'acheteur, elle n'est pas toujours là : la première de celles-ci qu'il garde
# le porte. Aucune : l'acheteur ne demande rien de tel, le visuel ne sort pas.
_HOTES = {
    "organigramme": ("partie_a.organigramme", "partie_a.roles_missions", "partie_c.effectifs"),
    "moyens humains": ("partie_c.effectifs", "partie_a.roles_missions", "partie_a.organigramme"),
    "moyens matériels": ("partie_c.materiels", "partie_a.materiel", "partie_a.vehicules"),
    "gantt": ("partie_c.delai", "partie_b.respect_planning", "partie_c.methodologie"),
    "plan d'installation": ("partie_b.demarrage", "partie_c.methodologie"),
}


def _placer(visuel: Visuel | None, nom: str, visuels: list[Visuel], gardees: set[str] | None) -> None:
    """Ajoute le visuel à la liste, dans la section qui le porte.
    ``gardees`` : les sections du plan de l'acheteur ; None au plan habituel."""
    if visuel is None:
        return
    if gardees is not None:
        hote = next((h for h in _HOTES.get(nom, (".".join(visuel.section),)) if h in gardees), None)
        if hote is None:
            return
        visuel.section = tuple(hote.split("."))
    visuel.nom = nom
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
                       content_json: dict | None = None, *, images: bool = True) -> list[Visuel]:
    """``images=False`` : sans leurs PNG de repli, longs à calculer ; assez pour compter les pages (``pages_memoire``)."""
    visuels: list[Visuel] = []
    suivies = parties_par_chapitres(content_json)
    gardees = suivies and {f"{p['partie']}.{p['sous_cle']}" for p in suivies}

    th = Theme(couleur_dominante_logo(logo_image) if logo_image else ACCENT_PAR_DEFAUT)

    if variables.get("include_organigramme"):
        try:
            from .organigramme import construire
            _placer(construire(cfg, team_members, th), "organigramme", visuels, gardees)
        except Exception as exc:
            logger.warning("Organigramme omis : %s", type(exc).__name__)

    # Schéma de la méthodologie : intertitres du texte rédigé (aucun appel IA)
    try:
        from . import methode
        texte = ((content_json or {}).get("partie_c") or {}).get("methodologie") or ""
        _placer(methode.construire(texte, th), "schéma de méthodologie", visuels, gardees)
    except Exception as exc:
        logger.warning("Schéma de méthodologie omis : %s", type(exc).__name__)

    if variables.get("gantt_phases"):
        try:
            from .gantt import construire as gantt
            _placer(gantt(variables["gantt_phases"], th), "gantt", visuels, gardees)
        except Exception as exc:
            logger.warning("Gantt omis : %s", type(exc).__name__)

    # Moyens humains (C.2) et matériels (C.3) : toujours, dès qu'il y a une donnée saisie
    try:
        from . import moyens
        _placer(moyens.construire_humains(cfg, team_members, variables.get("nb_ouvriers"), th), "moyens humains", visuels, gardees)
        sur = profile_overrides or {}
        champs = SimpleNamespace(
            materiel=sur["materiel"] if "materiel" in sur else getattr(cfg, "materiel", None),
            vehicules=sur["vehicules"] if "vehicules" in sur else getattr(cfg, "vehicules", None))
        _placer(moyens.construire_materiels(champs, variables.get("materiel_specifique"), th),
                "moyens matériels", visuels, gardees)
        # Plan d'installation de principe : seulement les installations écrites par l'entreprise
        from . import installation
        _placer(installation.construire(champs.materiel, champs.vehicules,
                                        " \n ".join(str(variables.get(k) or "") for k in ("materiel_specifique", "particularites")), th),
                "plan d'installation", visuels, gardees)
    except Exception as exc:
        logger.warning("Moyens omis : %s", type(exc).__name__)

    # Tableau des références (A.10)
    try:
        from . import references as refs
        _placer(refs.construire(references, th.accent), "références", visuels, gardees)
    except Exception as exc:
        logger.warning("Tableau des références omis : %s", type(exc).__name__)
    return [v for v in visuels if _dessine(v)] if images else visuels
