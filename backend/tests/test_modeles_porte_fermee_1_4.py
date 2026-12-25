"""Tranche 1-4 — la porte fermée : AUCUN identifiant de modèle dans le code du backend hors `config/modeles_ia.py`.

Parcourt tous les `*.py` de `backend/` (hors `venv*`, `node_modules`, `__pycache__`, `tests/`, `alembic/versions/`),
commentaires compris. Un nom de version (`claude-…`, `voyage-…`, `rerank-…`, ou la famille suivie d'un numéro) ne s'écrit
que dans le fichier unique : ailleurs, on nomme le rôle ou la famille, et un commentaire ne se périme pas à la version
suivante. Les dossiers `ai_skills/` et `docs/` et les `.md` ne sont pas concernés.
"""
import os
import re
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
FICHIER_UNIQUE = RACINE / "config" / "modeles_ia.py"
IDENTIFIANT = re.compile(r"(?<![A-Za-z0-9_])(claude|voyage|rerank)-[A-Za-z0-9]", re.IGNORECASE)
EN_TOUTES_LETTRES = re.compile(r"\b(haiku|sonnet|opus|fable|mythos)[ \u00a0]+\d", re.IGNORECASE)
IGNORES = {"node_modules", "__pycache__", "tests", "ai_skills", "docs", ".git", "uploads"}


def _fichiers_py():
    for dossier, sous, fichiers in os.walk(RACINE):
        courant = Path(dossier)
        sous[:] = [d for d in sous if d not in IGNORES and not d.startswith("venv")
                   and not (courant == RACINE / "alembic" and d == "versions")]
        for nom in fichiers:
            if nom.endswith(".py"):
                yield courant / nom


def test_aucun_identifiant_de_modele_hors_du_fichier_unique():
    fautes = []
    for chemin in _fichiers_py():
        if chemin == FICHIER_UNIQUE:
            continue
        for numero, ligne in enumerate(chemin.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
            if IDENTIFIANT.search(ligne) or EN_TOUTES_LETTRES.search(ligne):
                fautes.append(f"{chemin.relative_to(RACINE)}:{numero}: {ligne.strip()[:100]}")
    assert not fautes, "identifiant de modèle hors de config/modeles_ia.py :\n" + "\n".join(fautes)


def test_le_fichier_unique_porte_bien_les_identifiants():
    """Garde le test précédent honnête : les deux regex reconnaissent les noms du fichier unique."""
    texte = FICHIER_UNIQUE.read_text(encoding="utf-8")
    assert IDENTIFIANT.search(texte) and EN_TOUTES_LETTRES.search(texte)
    assert _fichiers_py() is not None and any(c == FICHIER_UNIQUE for c in _fichiers_py())
