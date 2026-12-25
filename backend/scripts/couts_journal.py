#!/usr/bin/env python3
"""Coût réel des appels au modèle, tiré des lignes ``jetons`` du journal (services/jetons.py).

    python3 backend/scripts/couts_journal.py api-locale.log
    python3 backend/scripts/couts_journal.py api-locale.log --depuis-ligne 1200   # seulement la fin du journal

Par modèle : nombre d'appels, jetons (entrée, lecture du cache, écriture du cache, sortie) et coût en dollars, puis le
total en dollars et en euros (taux INDICATIF ``--taux``, 0,92 par défaut ; le dollar est la donnée sûre).
Les tarifs sont ceux du registre `couts_ia` (`services/ai/modeles.tarif` : entrée, sortie, lecture et écriture du cache,
palier de longueur de requête appliqué APPEL PAR APPEL) : le fichier `config/modeles_ia.py` et, quand la base répond, les
versions adoptées en service. Un modèle sans tarif est compté en jetons et signalé, jamais deviné.
Lecture seule.
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Iterable

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # la racine du backend : services/, config/

from services.ai import modeles  # noqa: E402

LIGNE = re.compile(
    r"\bjetons etape=(?P<etape>\S+) modele=(?P<modele>\S+) entree=(?P<e>\d+) cache_lecture=(?P<cl>\d+) "
    r"cache_ecriture=(?P<ce>\d+) sortie=(?P<s>\d+)\s*$"
)


def cout_usd(modele: str, e: int, cl: int, ce: int, s: int) -> float | None:
    """Le coût en dollars d'UN appel ; None si le modèle n'a pas de tarif."""
    try:
        tarif = modeles.tarif(modele, e + cl + ce)
    except modeles.ModeleSansTarif:
        return None
    return (e * tarif.entree + cl * tarif.entree * tarif.facteur_lecture_cache
            + ce * tarif.entree * tarif.facteur_ecriture_cache + s * tarif.sortie) / 1_000_000


def additionner(lignes: Iterable[str]) -> dict[str, dict]:
    """Par modèle : appels, jetons et coût en dollars (`usd`, somme des coûts APPEL PAR APPEL ; None sans tarif)."""
    par_modele: dict[str, dict] = defaultdict(lambda: {"appels": 0, "e": 0, "cl": 0, "ce": 0, "s": 0, "usd": 0.0})
    for ligne in lignes:
        m = LIGNE.search(ligne.rstrip("\n"))
        if not m:
            continue
        t = par_modele[m["modele"]]
        t["appels"] += 1
        for cle in ("e", "cl", "ce", "s"):
            t[cle] += int(m[cle])
        usd = cout_usd(m["modele"], int(m["e"]), int(m["cl"]), int(m["ce"]), int(m["s"]))
        t["usd"] = None if (usd is None or t["usd"] is None) else t["usd"] + usd
    return dict(par_modele)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Coût réel des appels au modèle, tiré des lignes « jetons » du journal.")
    p.add_argument("journal", nargs="?", help="fichier de journal (sinon l'entrée standard)")
    p.add_argument("--depuis-ligne", type=int, default=1, help="première ligne lue (1 = tout le journal)")
    p.add_argument("--taux", type=float, default=0.92, help="taux dollar -> euro, indicatif")
    a = p.parse_args(argv)
    modeles.rafraichir()
    flux = open(a.journal, encoding="utf-8", errors="replace") if a.journal else sys.stdin
    with flux:
        lignes = [l for i, l in enumerate(flux, start=1) if i >= a.depuis_ligne]
    total = 0.0
    inconnus = []
    for modele, t in sorted(additionner(lignes).items()):
        usd = t["usd"]
        print(f"{modele} : {t['appels']} appels, entrée {t['e']}, lecture du cache {t['cl']}, "
              f"écriture du cache {t['ce']}, sortie {t['s']} -> "
              + (f"{usd:.3f} $" if usd is not None else "TARIF INCONNU"))
        if usd is None:
            inconnus.append(modele)
        else:
            total += usd
    print(f"TOTAL : {total:.3f} $ = {total * a.taux:.3f} € (taux indicatif {a.taux})")
    return 2 if inconnus else 0


if __name__ == "__main__":
    sys.exit(main())
