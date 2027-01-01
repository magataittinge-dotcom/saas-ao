"""Deux tests du même nom dans un fichier : Python ne garde que le second, et le premier ne tourne plus, sans que rien ne le dise.

Vu le 1/01/2027 : la formule de révision du lot choisi n'était plus éprouvée. Ruff ne le voit pas (F811 est écartée des tests, où une fixture
importée se reçoit en argument)."""
import ast
from collections import Counter
from pathlib import Path

_DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def _masques(source: str) -> list[str]:
    arbre = ast.parse(source)
    corps = [arbre.body, *(n.body for n in ast.walk(arbre) if isinstance(n, ast.ClassDef))]
    return [nom for bloc in corps for nom, fois in Counter(n.name for n in bloc if isinstance(n, _DEFINITIONS)).items() if fois > 1]


def test_deux_tests_d_un_fichier_n_ont_jamais_le_meme_nom():
    assert _masques("def test_a(): ...\nclass TestB:\n    def test_c(self): ...\n    async def test_c(self): ...\ndef test_a(x): ...\n") == ["test_a", "test_c"]
    dossier = Path(__file__).parent
    assert {str(f.relative_to(dossier)): noms for f in sorted(dossier.rglob("*.py")) if (noms := _masques(f.read_text(encoding="utf-8")))} == {}
