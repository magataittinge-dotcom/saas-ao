"""Après la restauration d'une sauvegarde : refaire les effacements faits depuis (audit de décembre, point 20).

    cd backend && venv/bin/python scripts/rejouer_effacements.py                    # simulation : ce qui serait refait
    cd backend && venv/bin/python scripts/rejouer_effacements.py --appliquer        # le refaire
    cd backend && venv/bin/python scripts/rejouer_effacements.py --ajouter FICHIER  # d'abord : compléter le journal
    cd backend && venv/bin/python scripts/rejouer_effacements.py --garder COMPTE    # ce compte ne sera pas effacé

Une base restaurée fait revenir les comptes supprimés depuis la sauvegarde, oublie les demandes de suppression, remet
la corbeille et l'équipe dans leur ancien état. Le journal tenu hors de la base (`uploads/_journal/effacements.jsonl`)
dit ce qui a été fait ; cette commande le compare à la base et refait ce qui manque (`services/rejeu_effacements.py`).

`--ajouter` complète le journal en place avec les lignes d'un autre fichier, sans doublon : le journal mis de côté
avant de restaurer `uploads/`, ou un fichier où l'on a collé les messages « effacement à garder pour une
restauration » reçus depuis la sauvegarde. Tout ce qui n'est pas une ligne du journal y est ignoré.

`--garder` note au journal que la suppression de ce compte est annulée : le service a rouvert avant le rejeu, la
personne a retrouvé son ancien compte et veut le garder.

À lancer avec l'utilisateur du service, jamais en root (le journal deviendrait illisible pour l'API), et avec
l'environnement de l'application : la forme exacte est dans docs/BACKUP_RECOVERY.md § 3.3.
La sortie ne porte que des identifiants techniques.

Code de sortie : 0 rien à refaire, ou tout est refait ; 1 simulation, il reste à refaire ; 2 à regarder de près (un
élément en échec, une ligne illisible, abîmée ou qui ne colle pas à la base, un fichier illisible, un mauvais
utilisateur).
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))


def _proprietaire_attendu(fichier: Path) -> int:
    """L'utilisateur à qui appartient le dossier du journal (ou son premier parent qui existe)."""
    dossier = fichier.parent
    while not dossier.exists() and dossier != dossier.parent:
        dossier = dossier.parent
    return dossier.stat().st_uid


def main(argv=None) -> int:
    analyseur = argparse.ArgumentParser(description="Refait, après une restauration, les effacements notés au "
                                                    "journal. Sans --appliquer : simulation, rien n'est changé.")
    analyseur.add_argument("--appliquer", action="store_true", help="refaire pour de vrai (sinon simulation)")
    analyseur.add_argument("--ajouter", metavar="FICHIER", type=Path, action="append", default=[],
                           help="ajoute au journal les lignes de ce fichier qu'il n'a pas déjà (répétable)")
    analyseur.add_argument("--garder", metavar="COMPTE", action="append", default=[],
                           help="note au journal que la suppression de ce compte est annulée (répétable)")
    options = analyseur.parse_args(argv)

    from database import SessionLocal
    from services import journal_effacements, rejeu_effacements

    journal = journal_effacements.chemin()
    if hasattr(os, "geteuid") and os.geteuid() != _proprietaire_attendu(journal):
        print(f"Refus : {journal.parent} n'appartient pas à l'utilisateur qui lance cette commande. Lancée ainsi, "
              "elle laisserait un journal que l'API ne pourrait plus écrire. La lancer avec l'utilisateur du service "
              "(docs/BACKUP_RECOVERY.md § 3.3).", file=sys.stderr)
        return 2

    a_regarder = False
    for source in options.ajouter:
        try:
            ajoutees, connues, abimees = journal_effacements.fusionner(source)
        except OSError as exc:
            print(f"{source} : illisible ({type(exc).__name__})", file=sys.stderr)
            return 2
        print(f"{source} : {ajoutees} lignes ajoutées au journal, {connues} déjà connues")
        if abimees:
            a_regarder = True
            print(f"ATTENTION : {abimees} lignes de {source} ressemblent à des lignes du journal mais ne se lisent "
                  "pas (coupées ?). Elles ne sont pas ajoutées : les recopier entières, puis relancer.",
                  file=sys.stderr)

    db = SessionLocal()
    try:
        for compte in options.garder:
            if not rejeu_effacements.garder(db, compte):
                print(f"{compte} : rien n'est noté (compte inconnu de la base, ou journal en échec)", file=sys.stderr)
                return 2
            print(f"{compte} : gardé, sa suppression est notée annulée au journal")
        bilan = rejeu_effacements.rejouer(db, appliquer=options.appliquer)
    except OSError as exc:
        print(f"{journal} : illisible ({type(exc).__name__})", file=sys.stderr)
        return 2
    finally:
        db.close()
    print(bilan.en_texte())
    if bilan.illisibles:
        a_regarder = True
        print(f"ATTENTION : {bilan.illisibles} lignes illisibles dans {journal}. Le geste qu'elles portaient n'est "
              "pas rejoué : ouvrir le fichier, corriger ou retirer ces lignes.", file=sys.stderr)
    if bilan.erreurs or bilan.a_regarder or a_regarder:
        return 2
    return 1 if bilan.a_faire and not options.appliquer else 0


if __name__ == "__main__":
    sys.exit(main())
