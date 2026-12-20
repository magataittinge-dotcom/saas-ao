"""Veille des modèles d'IA, à la demande (étape 5 du plan coûts) : le constat complet, dans le terminal.

    cd backend && venv/bin/python scripts/veille_modeles_ia.py

Lit ANTHROPIC_API_KEY et les variables de rôle comme l'application (environnement, puis `.env`). Sans `.env` :
    DEBUG=true SECRET_KEY=x DATABASE_URL=sqlite:///:memory: ANTHROPIC_API_KEY=<clé> venv/bin/python scripts/veille_modeles_ia.py

Aucun appel payant (lecture du catalogue des modèles seulement) et rien n'est changé : voir
`services/ai/veille_modeles.py`. La suite, quand un modèle intéresse : docs/changer-de-modele.md.

Code de sortie : 0 rien à traiter ; 1 un modèle configuré est à traiter (déprécié, retiré, inconnu de l'API ou sans
tarif) ; 2 la liste des modèles n'a pas pu être lue.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))


def main(argv=None) -> int:
    argparse.ArgumentParser(description="Veille des modèles d'IA : modèles plus récents que ceux configurés, "
                                        "modèles configurés dépréciés ou retirés. Ne change rien.").parse_args(argv)
    from services.ai import veille_modeles
    try:
        constat = veille_modeles.constater()
    except veille_modeles.VeilleErreur as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(veille_modeles.en_texte(constat))
    return 1 if constat.alertes else 0


if __name__ == "__main__":
    sys.exit(main())
