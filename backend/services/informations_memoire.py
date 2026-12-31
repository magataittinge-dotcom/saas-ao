"""Les informations qu'un mémoire attend de l'entreprise : chacune se donne une fois, et se reporte partout où le texte la demande.

La rédaction écrit « [À COMPLÉTER : suppléant du chef de chantier] » dans chaque partie qui en parle, avec les mêmes mots (la fiche
commune les fixe). Ici, sans IA : la liste de ces informations, et le texte où une réponse a pris leur place. Fonctions pures.
"""
from __future__ import annotations

import copy
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from services.ai.memoire_entreprise import INFORMATIONS
from services.docx_exporter import _A_COMPLETER_RE
from services.passages_memoire import Section
from services.structure_memoire import texte_utile

_PARTIES = ("partie_a", "partie_b", "partie_c")


@dataclass
class Information:
    libelle: str                                          # vide : la rédaction n'a rien précisé
    nombre: int = 0                                       # passages du mémoire qui l'attendent
    ancres: list[str] = field(default_factory=list)       # leurs sections, chacune une fois


def cle(libelle: str) -> str:
    """Deux écritures de la même demande ont la même clé : ni la casse, ni les espaces, ni le point final ne comptent."""
    return " ".join(libelle.replace("’", "'").split()).rstrip(" .;,").casefold()


def attendues(sections: Iterable[Section]) -> list[Information]:
    """Dans l'ordre du mémoire. Un passage sans précision ne se rapproche que de ceux de sa section."""
    vues: dict[tuple[str, str], Information] = {}
    for s in sections:
        for m in _A_COMPLETER_RE.finditer(texte_utile(s.texte)):          # une partie que la rédaction a manquée se refait, elle ne se renseigne pas
            libelle = " ".join((m.group(1) or "").split())
            info = vues.setdefault((cle(libelle), "" if libelle else s.ancre), Information(libelle))
            info.nombre += 1
            if s.ancre not in info.ancres:
                info.ancres.append(s.ancre)
    return list(vues.values())


def reporter(contenu: dict[str, Any], reponses: dict[str, str]) -> tuple[dict[str, Any], Counter[str]]:
    """Le mémoire où chaque réponse a pris la place des passages qui la demandaient, et le nombre de ces passages, par clé."""
    connues = {cle(libelle): _en_ligne(texte) for libelle, texte in reponses.items() if cle(libelle) and texte.strip()}
    passages: Counter[str] = Counter()

    def remplacer(m) -> str:
        demande = cle(m.group(1) or "")
        if demande not in connues:
            return m.group(0)
        passages[demande] += 1
        return f"{_en_titre(m.group(1))} : {connues[demande]}" if _seul(m) else connues[demande]

    rempli = copy.deepcopy(contenu)
    if isinstance(rempli.get("preambule"), str):
        rempli["preambule"] = _A_COMPLETER_RE.sub(remplacer, rempli["preambule"])
    for partie in _PARTIES:
        for nom, texte in (rempli.get(partie) or {}).items():
            if isinstance(texte, str):
                rempli[partie][nom] = _A_COMPLETER_RE.sub(remplacer, texte)
    return rempli, passages


_MARQUE_DE_LISTE = re.compile(r"(?:[-*+•–]|\d{1,3}[.)])\s+")


def _seul(m: re.Match[str]) -> bool:
    """Le passage fait à lui seul une ligne, une puce ou une phrase : « - [À COMPLÉTER : suppléant du chef de chantier] ». La réponse nue,
    « - Paul Durand », ne dirait pas de qui l'on parle. Une case de tableau a son en-tête."""
    debut, fin = m.string.rfind("\n", 0, m.start()) + 1, m.string.find("\n", m.end())
    avant = _MARQUE_DE_LISTE.sub("", m.string[debut:m.start()].lstrip(), count=1).strip(" \t*_")
    apres = m.string[m.end():fin if fin >= 0 else None].strip(" \t*_.")
    return not apres and (not avant or avant[-1] in ".!?…")


def _en_titre(libelle: str) -> str:
    """« sous-traitants envisagés, ou aucun » → « Sous-traitants envisagés » : ce qui suit la virgule aide à répondre."""
    titre = " ".join(libelle.split(",")[0].split()).rstrip(" .;")
    return titre[:1].upper() + titre[1:]


def _en_ligne(texte: str) -> str:
    """Sur une ligne et sans barre verticale : la réponse se pose aussi dans une case de tableau."""
    return " ".join(texte.replace("|", "/").split())


def avec_les_reponses(variables: dict[str, Any], memoire: Optional[Any]) -> dict[str, Any]:
    """Les variables d'une rédaction, et ce que l'entreprise a déjà répondu pour ce mémoire : une partie refaite ne le redemande pas."""
    deja = ((memoire.variables if memoire else None) or {}).get(INFORMATIONS)
    return {**variables, INFORMATIONS: deja} if deja else variables
