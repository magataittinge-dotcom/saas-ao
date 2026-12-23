"""Faire la copie de toutes les données d'un client qui ne peut plus la prendre lui-même (docs/BACKUP_RECOVERY.md § 4).

    cd backend && venv/bin/python scripts/exporter_donnees.py ENTREPRISE ARCHIVE.zip

La même archive que « Exporter mes données » (Paramètres > Compte, `services/export_donnees.py`). Elle contient tout ce
que le client a confié à Synorix : vérifier d'abord qui la demande.

Un fichier déjà là n'est jamais remplacé, et celui qui est écrit n'est lisible que de l'utilisateur du service. La copie
est notée au journal des actions de l'entreprise, qui en est prévenue dans l'appli et par e-mail : une demande faite au
support au nom d'un autre se découvre ainsi.

Forme exacte à lancer sur le serveur : docs/BACKUP_RECOVERY.md § 4. La sortie ne porte aucun nom. Code de sortie : 0
fait ; 1 fait, mais des fichiers cités dans les données sont introuvables (`LISEZMOI.txt` les nomme) ; 2 aucune archive.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))


def main(argv=None) -> int:
    analyseur = argparse.ArgumentParser(description="Écrit la copie de toutes les données d'une entreprise.")
    analyseur.add_argument("entreprise", help="identifiant de l'entreprise (organizations.id)")
    analyseur.add_argument("archive", type=Path, help="fichier ZIP à créer")
    options = analyseur.parse_args(argv)

    from database import SessionLocal
    from models.organization import Organization
    from services import export_donnees
    from services.audit_logger import log_action
    from services.journaux import motif

    with SessionLocal() as db:
        if db.get(Organization, options.entreprise) is None:
            print("Arrêt : aucune entreprise ne porte cet identifiant.", file=sys.stderr)
            return 2
        contenu = export_donnees.preparer(db, options.entreprise)
    try:
        sortie = os.open(options.archive, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except OSError as exc:
        print(f"Arrêt : {options.archive} ne peut pas être créé ({exc.strerror}).", file=sys.stderr)
        return 2
    try:
        with open(sortie, "wb") as fichier:
            for octets in export_donnees.archive(contenu):
                fichier.write(octets)
    except Exception as exc:
        options.archive.unlink()
        print(f"Arrêt, aucune archive : {motif(exc)}", file=sys.stderr)
        return 2

    with SessionLocal() as db:
        log_action(db, None, "compte.export", target_type="organization", target_id=options.entreprise,
                   organization_id=options.entreprise,
                   extra={"fichiers": contenu.nombre, "octets": contenu.octets, "par": "exploitant"})
    export_donnees.prevenir(options.entreprise, "Le support de Synorix")
    print(f"Archive écrite : {options.archive} ({options.archive.stat().st_size} octets). Fichiers et mémoires : "
          f"{contenu.nombre}. Introuvables : {len(contenu.non_joints)}.")
    return 1 if contenu.non_joints else 0


if __name__ == "__main__":
    sys.exit(main())
