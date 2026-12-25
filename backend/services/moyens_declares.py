"""Ce que l'entreprise possède, tel qu'elle l'a écrit dans « Mon entreprise » : une liste (quantité, désignation) et une description libre.

Une seule lecture pour la rédaction, l'étape « Rédiger » et les dessins : la liste d'abord, puis les lignes de la description qui n'y sont pas
déjà. Module pur : ni base, ni fichier, ni modèle."""
from __future__ import annotations

import re
from collections.abc import Collection, Iterable
from typing import Any

from services.sans_accents import sans_accents

MATERIEL, VEHICULES = "materiel", "vehicules"

_PUCE = re.compile(r"^[\s\-–—*•·>]+")
_NOMBRE_DEVANT = re.compile(r"^\d{1,4}\s*(?:[x×]\s*|\s)")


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


def elements(liste: Any, texte: str | None, ecartes: Collection[str] = ()) -> list[dict | str]:
    """Ce que l'entreprise déclare : les lignes de sa liste, telles quelles, puis celles de sa description."""
    de_la_liste = sans_les_ecartes(liste, ecartes)
    connus = {cle(e) for ligne in de_la_liste for e in (nom_de(ligne), ligne_dite(ligne))} | {cle(e) for e in ecartes}
    return [*de_la_liste, *(ligne for ligne in _lignes_du_texte(texte) if not {cle(ligne), cle(_NOMBRE_DEVANT.sub("", ligne))} & connus)]


def du_profil(champ: str, cfg: Any, organisation: Any = None, ecartes: Collection[str] = ()) -> list[dict | str]:
    """``champ`` : MATERIEL ou VEHICULES. La description libre d'avant (celle de l'organisation) sert à qui n'en a pas écrit d'autre."""
    return elements(getattr(cfg, f"{champ}_liste", None), getattr(cfg, champ, None) or getattr(organisation, champ, None), ecartes)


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
