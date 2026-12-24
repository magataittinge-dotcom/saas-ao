"""Le serveur installe `requirements.lock` : chaque paquet, même tiré par un autre, à sa version et à son empreinte exactes.
Un paquet monté dans `requirements.txt` sans régénérer le verrou ne serait jamais installé (docs/SETUP.md)."""
import re
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parent.parent
_PAQUET = re.compile(r"^([A-Za-z0-9._-]+)(?:\[[^\]]+\])?==([^\s;\\]+)(.*)$")


def _paquets(fichier):
    """{nom normalisé: version} ; dans un verrou, vérifie au passage que chaque paquet porte une empreinte."""
    lignes = (BACKEND / fichier).read_text(encoding="utf-8").splitlines()
    trouves = {}
    for i, ligne in enumerate(lignes):
        if lu := _PAQUET.match(ligne):
            trouves[re.sub(r"[-_.]+", "-", lu[1]).lower()] = lu[2]
            if fichier.endswith(".lock"):
                assert re.match(r"\s+--hash=sha256:[0-9a-f]{64}", lignes[i + 1]), ligne
        else:
            assert not re.match(r"^[A-Za-z]", ligne), f"{fichier} : version non épinglée, {ligne}"
    return trouves


@pytest.mark.parametrize("declare, verrou", [("requirements.txt", "requirements.lock"),
                                             ("requirements-dev.txt", "requirements-dev.lock")])
def test_le_verrou_suit_les_paquets_declares(declare, verrou):
    demandes, verrouilles = _paquets(declare), _paquets(verrou)
    assert demandes and {nom: verrouilles.get(nom) for nom in demandes} == demandes
    # une archive source exécute son code à l'installation, avec des outils téléchargés sans empreinte
    assert "\n--only-binary :all:\n" in (BACKEND / verrou).read_text(encoding="utf-8")


def test_les_tests_tournent_sur_les_versions_de_la_production():
    production, dev = _paquets("requirements.lock"), _paquets("requirements-dev.lock")
    assert len(production) > 60 and {nom: dev.get(nom) for nom in production} == production
