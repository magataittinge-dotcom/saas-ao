"""Ce que l'entreprise possède, tel qu'elle l'a écrit dans « Mon entreprise » : une liste (quantité, désignation) et une description libre.

Une seule lecture pour la rédaction, l'étape « Rédiger » et les dessins : la liste d'abord, puis les lignes de la description qui n'y sont pas
déjà. Module pur : ni base, ni fichier, ni modèle."""
from __future__ import annotations

import re
from collections.abc import Collection, Iterable
from typing import Any

from services.corps_metier import engin_hors_metier
from services.sans_accents import sans_accents

MATERIEL, VEHICULES = "materiel", "vehicules"

_PUCE = re.compile(r"^[\s\-–—*•·>]+")
_NOMBRE_DEVANT = re.compile(r"^\d{1,4}\s*(?:[x×]\s*|\s)")
_COUPURE = re.compile(r"\s*(?:;|(?<!\d),|,(?!\d)|\bet\b)\s*", re.I)


def nom_de(ligne: Any) -> str:
    """La désignation d'une ligne de la liste ; vide pour tout ce qui n'en est pas une."""
    return " ".join(str(ligne.get("designation") or "").split()) if isinstance(ligne, dict) else ""


def quantite_de(ligne: dict) -> str:
    """« 4 », « 120 m² » ; vide si rien n'est écrit."""
    quantite = ligne.get("quantite")
    return "" if quantite in (None, "") else f"{quantite} {ligne.get('unite') or ''}".strip()


def ligne_dite(ligne: dict) -> str:
    """« 4 × Échafaudage de façade », « Banches métalliques : 120 m² »."""
    nom, quantite = nom_de(ligne), quantite_de(ligne)
    if not quantite:
        return nom
    return f"{nom} : {quantite}" if ligne.get("unite") else f"{quantite} × {nom}"


def cle(texte: str) -> str:
    """Ce qui fait qu'un nom en vaut un autre : « Nacelles ciseaux. » et « nacelle ciseau »."""
    return " ".join(mot.rstrip("sx") or mot for mot in re.findall(r"\w+", sans_accents(texte).lower()))


def _lignes_du_texte(texte: str | None) -> list[str]:
    return [propre for ligne in (texte or "").splitlines() if (propre := _PUCE.sub("", ligne).strip())]


def sans_les_ecartes(liste: Any, ecartes: Collection[str] = ()) -> list[dict]:
    """Les lignes de la liste qui nomment quelque chose, sans celles que l'entreprise a décochées partout dans le plan."""
    retires = {cle(e) for e in ecartes}
    return [ligne for ligne in (liste if isinstance(liste, list) else []) if (nom := nom_de(ligne)) and cle(nom) not in retires]


def _sans_les_engins(ligne: str, ecartes: set[str], lot: str) -> str:
    """« Pelle 14 t, nacelle, plaque vibrante. » pour un lot de chauffage : « Nacelle ». Une parenthèse coupée en deux, et rien ne change."""
    morceaux = [m for m in _COUPURE.split(ligne.rstrip(" .")) if m]
    gardes = [m for m in morceaux if cle(_NOMBRE_DEVANT.sub("", m)) not in ecartes and not engin_hors_metier(m, lot)]
    if len(gardes) == len(morceaux) or any(m.count("(") != m.count(")") for m in morceaux):
        return ligne
    dit = ", ".join(gardes)
    return dit[:1].upper() + dit[1:]


def elements(liste: Any, texte: str | None, ecartes: Collection[str] = (), lot: str | None = None) -> list[dict | str]:
    """Ce que l'entreprise déclare : les lignes de sa liste, telles quelles, puis celles de sa description. ``lot`` : le nom de celui que le
    mémoire traite, dont la description perd les engins d'un autre métier (la liste, elle, se coche dans le plan)."""
    de_la_liste = sans_les_ecartes(liste, ecartes)
    retires = {cle(e) for e in ecartes}
    connus = {cle(e) for ligne in de_la_liste for e in (nom_de(ligne), ligne_dite(ligne))} | retires
    libres = [ligne for ligne in _lignes_du_texte(texte) if not {cle(ligne), cle(_NOMBRE_DEVANT.sub("", ligne))} & connus]
    return [*de_la_liste, *(filter(None, (_sans_les_engins(ligne, retires, lot) for ligne in libres)) if lot else libres)]


def du_profil(champ: str, cfg: Any, organisation: Any = None, ecartes: Collection[str] = (), lot: str | None = None) -> list[dict | str]:
    """``champ`` : MATERIEL ou VEHICULES. La description libre d'avant (celle de l'organisation) sert à qui n'en a pas écrit d'autre."""
    lus = elements(getattr(cfg, f"{champ}_liste", None), getattr(cfg, champ, None) or getattr(organisation, champ, None), ecartes, lot)
    if champ == VEHICULES:                              # aucune fiche du plan ne montre les véhicules : le « porte-engins » s'écarte ici
        return [e for e in lus if isinstance(e, str) or not engin_hors_metier(nom_de(e), lot)]
    return lus


def dits(declares: Iterable[dict | str]) -> list[str]:
    return [e if isinstance(e, str) else ligne_dite(e) for e in declares]


def repartir(saisi: str, liste: Any, ecartes: Collection[str] = ()) -> tuple[list[dict], str]:
    """Le texte corrigé à l'étape « Rédiger », rangé dans le profil : (les lignes de la liste qu'il garde telles quelles, le reste). Ce qui
    est décoché dans le plan n'y était pas montré : il reste dans la liste."""
    lignes = _lignes_du_texte(saisi)
    montrees = list(map(id, sans_les_ecartes(liste, ecartes)))
    gardees = [ligne for ligne in sans_les_ecartes(liste) if id(ligne) not in montrees or ligne_dite(ligne) in lignes]
    dites = set(map(ligne_dite, gardees))
    return gardees, "\n".join(ligne for ligne in lignes if ligne not in dites)
