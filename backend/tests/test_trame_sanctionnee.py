"""Un mémoire qui ne suit pas la trame de l'acheteur, et ce que son règlement en fait (``services/trame_sanctionnee.py``). Textes inventés."""
import time

import pytest

from services import trame_sanctionnee


def _dite(*textes):
    return trame_sanctionnee.phrase(textes)


@pytest.mark.parametrize("phrase", [
    "En cas de non-respect de cette trame dans le mémoire technique remis, le candidat sera pénalisé de 2 points.",
    "Le candidat doit respecter le plan du mémoire ci-dessous, sous peine d'irrégularité de son offre.",
    "Un mémoire technique ne respectant pas le cadre fourni sera noté zéro.",
    "Les mémoires non conformes à la trame imposée entraînent le rejet de l'offre.",
])
def test_la_phrase_qui_le_dit(phrase):
    assert _dite("Le règlement.", f"2.5 Développement durable 5 %\n{phrase}\nEn cas d'erreur de calcul, l'offre est rectifiée.") == phrase


@pytest.mark.parametrize("texte", [
    "Le mémoire technique suit la trame jointe.", "En cas de non-respect de la trame du mémoire, l'acheteur demandera une précision.",
    "Le mémoire technique suit ce plan. Le non-respect du nombre de pages entraîne une minoration de 2 points.",
    "Le non-respect du plan d'installation décrit au mémoire est pénalisé.", "Le non-respect du cadre de la DPGF rend l'offre irrégulière.",
    "Le mémoire, dans la trame fournie, ne respectant pas la limite de 20 pages, sera pénalisé.", "",
])
def test_dans_le_doute_rien(texte):
    assert _dite(texte) is None


def test_un_texte_demesure_se_lit_vite():
    depart = time.perf_counter()
    _dite("non-respect de la trame du mémoire " * 12_000, "sous peine " * 40_000)
    assert time.perf_counter() - depart < 3
