"""Le métier d'un lot, lu dans son nom : la méthode de référence que reçoit la rédaction, et les références de l'entreprise qui lui
ressemblent le plus.

Un nom se lit par mots entiers, sans accents ni casse, au singulier ou au pluriel : « ELECTRICITE » et « protection du site »
contiennent « ite » et ne sont pas des façades, « TERRASSEMENT » n'est pas une terrasse. Un lot nomme parfois deux métiers
(« Charpente, couverture, bardage ») : ils viennent dans l'ordre de son nom.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from typing import Any, Optional

from services.memoire_criteres import _racines, _racines_precises
from services.sans_accents import sans_accents

# ── Lire un nom ───────────────────────────────────────────────────────────────

_SIGLE = re.compile(r"\b[a-z](?:\.[a-z]){1,3}\b\.?")          # « V.R.D. » vaut « vrd »


def en_mots(texte: Optional[str]) -> str:
    """Les mots d'un nom, sans accents, casse ni ponctuation, séparés d'une espace."""
    sans = _SIGLE.sub(lambda m: m.group().replace(".", ""), sans_accents(texte).lower())
    return " ".join(re.findall(r"[a-z0-9]+", sans))


def un_de(*expressions: str) -> re.Pattern[str]:
    """Trouve l'une de ces expressions dans ``en_mots(…)``, la plus longue d'abord. Elles s'écrivent sans accents, au singulier ;
    « ext* » : le début d'un mot."""
    def un(expression: str) -> str:
        return " ".join(f"{mot[:-1]}[a-z]*" if mot.endswith("*") else f"{mot}[sx]?" for mot in expression.split())
    return re.compile(rf"\b(?:{'|'.join(map(un, sorted(expressions, key=len, reverse=True)))})\b")


# ── La méthode de référence ───────────────────────────────────────────────────

# Les méthodes d'``ai_skills/methodologie-par-corps-de-metier/references`` et les mots qui nomment leur métier. À la même place d'un nom,
# l'expression la plus longue l'emporte : un « revêtement de façade » n'est pas un revêtement de sol. None : un métier sans méthode, reconnu
# pour ne pas recevoir celle d'un autre (une menuiserie intérieure ne se pose pas comme une fenêtre).
_METHODES: tuple[tuple[Optional[str], re.Pattern[str]], ...] = (
    ("01-facades-ite-ravalement.md", un_de(
        "facade", "ite", "ravalement", "bardage", "veture", "enduit ext*", "revetement de facade", "revetement ext*", "isolation ext*",
        "isolation par l ext*", "isolation thermique ext*", "isolation thermique par ext*", "isolation thermique par l ext*")),
    ("02-gros-oeuvre-maconnerie.md", un_de("gros oeuvre", "sous oeuvre", "maconnerie", "beton", "fondation", "dallage", "structure")),
    ("03-peinture-revetements.md", un_de("peinture", "papier peint", "revetement", "sol souple", "enduit int*")),
    ("04-electricite.md", un_de("electricite", "electrique", "courant fort", "courant faible", "cfo", "cfa")),
    ("05-vrd.md", un_de(
        "vrd", "voirie", "assainissement", "reseau divers", "reseau humide", "reseau eau*", "reseau d eau*", "aep", "adduction d eau", "enrobe", "terrassement", "revetement de chaussee", "revetement de voirie")),
    ("06-plomberie-cvc.md", un_de(
        "plomberie", "sanitaire", "ecs", "cvc", "chauffage", "chaufferie", "ventilation", "vmc", "climatisation", "genie climatique")),
    ("07-etancheite-couverture.md", un_de(
        "etancheite", "revetement d etancheite", "toiture", "terrasse", "couverture", "zinguerie", "charpente", "ossature bois", "structure bois")),
    ("08-menuiseries-exterieures.md", un_de(
        "menuiserie", "menuiserie int* et ext*", "fenetre", "porte ext*", "baie", "volet", "fermeture", "occultation")),
    (None, un_de("menuiserie int*", "menuiserie bois int*", "structure metal*", "structure acier")),
)


def methodes(nom: Optional[str]) -> list[str]:
    """Les méthodes de référence des métiers que dit un nom, dans son ordre."""
    dit = en_mots(nom)
    par_place: dict[int, tuple[int, Optional[str]]] = {}
    for methode, mots in _METHODES:
        for m in mots.finditer(dit):
            if len(m.group()) > par_place.get(m.start(), (0, None))[0]:
                par_place[m.start()] = (len(m.group()), methode)
    return list(dict.fromkeys(methode for _place, (_n, methode) in sorted(par_place.items()) if methode))


# ── L'étude de sol ────────────────────────────────────────────────────────────

_AU_SOL = frozenset({"02-gros-oeuvre-maconnerie.md", "05-vrd.md"})
_SECOND_OEUVRE = un_de("menuiserie int*", "platrerie", "cloison*", "doublage", "plafond", "carrelage", "faience", "chape", "parquet",
                       "serrurerie", "metallerie", "ascenseur", "elevateur", "agencement", "mobilier", "signaletique", "nettoyage")


def touche_au_sol(nom: Optional[str]) -> bool:
    """Ce lot creuse ou fonde : l'étude de sol le concerne. Dans le doute (« Démolition », tout le bâtiment en un lot), oui."""
    siennes = methodes(nom)
    return not _AU_SOL.isdisjoint(siennes) if siennes else not _SECOND_OEUVRE.search(en_mots(nom))


# ── Les engins du sol ─────────────────────────────────────────────────────────

_ENGINS_DU_SOL = un_de("pelle", "mini pelle", "minipelle", "pelleteuse", "tractopelle", "tracto pelle", "chargeuse", "bulldozer", "niveleuse",
                       "compacteur", "rouleau vibrant", "rouleau compresseur", "plaque vibrante", "pilonneuse", "dameuse", "blindage", "trancheuse",
                       "laser de canalisation", "tombereau", "dumper", "finisseur", "raboteuse", "gravillonneu*", "porte engin")
_SES_TRANCHEES = un_de("reseau", "tranchee", "eclairage public", "amenagement*", "espace vert", "paysag*", "cloture", "demolition", "geotherm*")

# Une pelle charge aussi des gravats ; un compacteur ou un laser de canalisation, non.
_ENGINS_DES_TRANCHEES = un_de("compacteur", "rouleau vibrant", "rouleau compresseur", "plaque vibrante", "pilonneuse", "dameuse", "blindage", "trancheuse",
                              "laser de canalisation", "niveleuse", "finisseur", "raboteuse", "gravillonneu*")
_ASSAINIR = un_de("desamiantage", "deplombage", "depollution", "decontamination", "retrait d amiante", "retrait de plomb")
_OUVRIR_LE_SOL = un_de("demolition", "deconstruction", "sol", "terre*", "nappe", "canalisation", "cuve*", "remblai*")


def engin_hors_metier(designation: Optional[str], nom_du_lot: Optional[str]) -> bool:
    """Une pelle ou un compacteur, pour un lot qui ne creuse ni ne fonde : l'entreprise l'a, ce chantier n'en a pas l'usage."""
    lot = en_mots(nom_du_lot)
    if (_ASSAINIR.search(lot) and not methodes(nom_du_lot) and not _OUVRIR_LE_SOL.search(lot) and not _SES_TRANCHEES.search(lot)
            and _ENGINS_DES_TRANCHEES.search(en_mots(designation))):
        return True
    return bool(lot and _ENGINS_DU_SOL.search(en_mots(designation))) and not touche_au_sol(nom_du_lot) and not _SES_TRANCHEES.search(lot)


# ── Les références proches du lot ─────────────────────────────────────────────

_MOTS_DE_TOUS_LES_LOTS = frozenset({"lot"})


def _parle_du_metier(nom_du_lot: Optional[str]) -> Callable[[Optional[str]], bool]:
    """Un texte est-il du métier du lot ? Sans méthode pour ce métier (« Carrelage », « Ascenseurs »), les mots du nom le disent."""
    if siennes := set(methodes(nom_du_lot)):
        return lambda texte: not siennes.isdisjoint(methodes(texte))
    mots = _racines_precises(nom_du_lot or "") - _MOTS_DE_TOUS_LES_LOTS
    return lambda texte: not mots.isdisjoint(_racines(texte or ""))


_COUPE = re.compile(r"\s[-–/]\s|[,;/&+()]|\set\s", re.I)
# Le sigle du lot et ce qu'en dit une ligne de planning : « 2b CFO-CFA » pour « travaux d'ELEC », « CVC » pour « Pose de la ventilation ».
_ELECTRICITE = un_de("electricite", "elec", "courant fort", "courant faible", "cfo", "cfa")
_SIGLES = ((_ELECTRICITE, _ELECTRICITE),
           (un_de("cvc", "genie climatique"), un_de("cvc", "genie climatique", "chauffage", "ventilation", "climatisation", "vmc")))


def nomme_un_ouvrage(nom_du_lot: Optional[str]) -> Callable[[str], bool]:
    """Un texte dit-il en entier l'un des ouvrages que nomme le lot ? « Pose des faux plafonds » pour « Menuiserie - Faux plafond ». Le métier
    ne suffit pas : la plomberie et la ventilation ont la même méthode, pas les mêmes tâches."""
    parts = [part for part in _COUPE.split(nom_du_lot or "") if _racines_precises(part) - _MOTS_DE_TOUS_LES_LOTS]
    sigles = [dit for part in parts for sigle, dit in _SIGLES
              if sigle.search(en_mots(part)) and not _racines_precises(sigle.sub(" ", en_mots(part))) - _MOTS_DE_TOUS_LES_LOTS]
    ouvrages = [_racines_precises(part) - _MOTS_DE_TOUS_LES_LOTS for part in parts]
    return lambda texte: any(mots <= _racines(texte) for mots in ouvrages) or any(dit.search(en_mots(texte)) for dit in sigles)


def classer(references: Iterable[Any], nom_du_lot: Optional[str]) -> list[tuple[Any, bool]]:
    """(référence, du métier du lot ?), de la plus proche à la moins proche : son lot le dit, puis son intitulé ; à égalité, la plus
    récente, puis la plus importante."""
    parle = _parle_du_metier(nom_du_lot)
    notees = [(2 if parle(r.lot) else 1 if parle(r.intitule) else 0, r) for r in references]
    notees.sort(key=lambda n: (-n[0], -(n[1].annee or 0), -(n[1].montant_ht or 0), str(n[1].id)))
    return [(r, note > 0) for note, r in notees]
