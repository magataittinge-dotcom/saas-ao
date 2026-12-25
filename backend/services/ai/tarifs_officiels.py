"""Le prix d'un modèle, lu sur la page officielle d'Anthropic : aucune API ne le donne.

La page a une version Markdown, faite pour les programmes. Seul compte le premier tableau de la rubrique « Model pricing » :
les suivants (traitement par lots, mode rapide) répètent les mêmes noms à d'autres prix. Une colonne qui a changé de nom, une
ligne ou un montant d'une autre forme, et le prix est dit inconnu : une version dont le prix n'est pas sûr n'est pas adoptée.
"""
from __future__ import annotations

import re
from typing import Optional, Union

import httpx

from schemas.version_ia import Prix

PAGE = "https://platform.claude.com/docs/en/about-claude/pricing"
_RUBRIQUE = "## Model pricing"
_DELAI_S = 20.0
_TAILLE_MAX = 3_000_000

_COLONNES = {"modele": r"^model$", "entree": r"\binput\b", "ecriture": r"\b5 ?m.*\bwrites?\b", "lecture": r"\b(?:hits?|reads?)\b",
             "sortie": r"\boutput\b"}
_NOTE = re.compile(r"<sup>[^<]{0,20}</sup>")
_LIEN = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_MONTANT = re.compile(r"\$(\d{1,4}(?:\.\d{1,4})?)(?: USD)? / MTok")
_LONGUEUR = re.compile(r"\(for prompts (up to|over) (\d{1,3}(?:,\d{3})+) tokens\)")


class PrixInconnu(Exception):
    """Le prix n'a pas pu être lu avec certitude. Le message est lisible tel quel."""


def lire_la_page() -> str:
    """Le texte de la page. Aucune donnée n'est envoyée ; une redirection n'est pas suivie (l'adresse a changé)."""
    recu = bytearray()
    try:
        with httpx.stream("GET", f"{PAGE}.md", timeout=_DELAI_S) as reponse:
            if reponse.status_code != 200:
                raise PrixInconnu(f"la page des tarifs a répondu {reponse.status_code}")
            for morceau in reponse.iter_bytes():
                recu += morceau
                if len(recu) > _TAILLE_MAX:
                    raise PrixInconnu("la page des tarifs est anormalement longue")
    except httpx.HTTPError as erreur:
        raise PrixInconnu(f"la page des tarifs est injoignable ({type(erreur).__name__})") from None
    return recu.decode("utf-8", errors="replace")


def en_dollars(prix: float) -> str:
    """« 0,125 $ » : deux décimales au moins, quatre au plus (le cache d'un petit modèle se paie moins d'un cent)."""
    entier, decimales = f"{prix:.4f}".split(".")
    return f"{entier},{decimales.rstrip('0').ljust(2, '0')} $"


def _cellules(ligne: str) -> list[str]:
    return [" ".join(_LIEN.sub(r"\1", _NOTE.sub("", c)).split()) for c in ligne.strip().strip("|").split("|")]


def _tableau(page: str) -> list[list[str]]:
    lignes = iter(page.splitlines())
    if not any(ligne.strip() == _RUBRIQUE for ligne in lignes):
        raise PrixInconnu("la page des tarifs n'a plus sa rubrique « Model pricing »")
    rendu: list[list[str]] = []
    for ligne in lignes:
        if ligne.startswith("|"):
            rendu.append(_cellules(ligne))
        elif rendu or ligne.startswith("#"):
            break
    return rendu


def _colonnes(entete: list[str]) -> dict[str, int]:
    places = {}
    for nom, motif in _COLONNES.items():
        trouvees = [i for i, titre in enumerate(entete) if re.search(motif, titre, re.I)]
        if len(trouvees) != 1:
            raise PrixInconnu("le tableau des tarifs a changé de colonnes")
        places[nom] = trouvees[0]
    return places


def _prix(ligne: list[str], places: dict[str, int]) -> dict:
    montants = {}
    for nom in ("entree", "sortie", "lecture", "ecriture"):
        lu = _MONTANT.fullmatch(ligne[places[nom]])
        if lu is None:
            raise PrixInconnu("un montant de sa ligne ne se lit pas")
        montants[nom] = float(lu.group(1))
    if not 0 < montants["entree"] <= montants["sortie"]:
        raise PrixInconnu("les montants de sa ligne ne se tiennent pas")
    try:
        return Prix(entree=montants["entree"], sortie=montants["sortie"],
                    facteur_lecture_cache=round(montants["lecture"] / montants["entree"], 6),
                    facteur_ecriture_cache=round(montants["ecriture"] / montants["entree"], 6)).model_dump()
    except ValueError:
        raise PrixInconnu("les montants de sa ligne ne se tiennent pas") from None


def prix_de(nom: str, page: str) -> dict:
    """Le prix du modèle dont `nom` est le nom affiché, à la forme d'une fiche : `entree`, `sortie`, les deux
    facteurs du cache, et `palier` s'il change avec la longueur de la requête. Lève `PrixInconnu` au moindre doute."""
    tableau = _tableau(page)
    if not tableau:
        raise PrixInconnu("la page des tarifs n'a plus de tableau")
    places = _colonnes(tableau[0])
    siennes: dict[Optional[str], list[str]] = {}
    for ligne in tableau[1:]:
        if len(ligne) != len(tableau[0]):
            continue
        reste = ligne[places["modele"]]
        if reste.casefold().startswith(nom.casefold()):
            reste = reste[len(nom):]
            if reste and not reste.startswith(" ("):
                continue                                    # la version « 5.5 » n'est pas la « 5 »
            if reste in siennes:
                raise PrixInconnu(f"{nom} y figure deux fois")
            siennes[reste] = ligne
    if not siennes:
        raise PrixInconnu(f"{nom} n'y figure pas encore")
    longueurs = {(lu.group(1), int(lu.group(2).replace(",", ""))): ligne for reste, ligne in siennes.items()
                 if (lu := _LONGUEUR.fullmatch(reste.strip()))}
    if len(siennes) == 1 and not longueurs:
        (reste, ligne), = siennes.items()
        if re.search(r"\d", reste):                         # « (through March 31, 2027) » : un prix qui va changer
            raise PrixInconnu(f"le prix de {nom} dépend d'une condition que Synorix ne sait pas lire")
        return {**_prix(ligne, places), "palier": None}
    seuils = {seuil for _, seuil in longueurs}
    if len(siennes) != 2 or len(longueurs) != 2 or len(seuils) != 1:
        raise PrixInconnu(f"le prix de {nom} dépend d'une condition que Synorix ne sait pas lire")
    seuil, = seuils
    return {**_prix(longueurs["up to", seuil], places),
            "palier": {"au_dela_de_jetons": seuil, **_prix(longueurs["over", seuil], places)}}


class Tarifs:
    """Les prix de la page officielle, lue une seule fois, à la première question ; injoignable, elle l'est pour toutes."""

    def __init__(self) -> None:
        self._lue: Union[str, PrixInconnu, None] = None

    def de(self, nom: str) -> dict:
        """`prix_de`. Lève `PrixInconnu`."""
        if self._lue is None:
            try:
                self._lue = lire_la_page()
            except PrixInconnu as panne:
                self._lue = panne
        if isinstance(self._lue, PrixInconnu):
            raise self._lue
        return prix_de(nom, self._lue)
