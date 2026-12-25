"""Une pièce donne autant d'exigences qu'elle en impose. Les consignes en annonçaient un nombre (« TOTAL PASSE 2 : 15-45 »,
« moins de 25, RELIS ») : l'IA s'y tenait, et la moitié d'un CCTP dense n'était jamais relevée."""
import re

import pytest

from services.ai import dce_analyzer
from services.ai.prompts import DCE_PASS1_SYSTEM, DCE_PASS2_SYSTEM

ANNONCE = re.compile(r"TOTAL (?:PASSE|ATTENDU|:)|\d+ ?(?:-|à) ?\d+\+? exigences|moins de \d+ exigences|Si <\d+")


def _consigne(passe: str, lot: "str | None") -> str:
    return passe + "\n" + dce_analyzer._build_dce_skills(lot)[0]


@pytest.mark.parametrize("passe", [DCE_PASS1_SYSTEM, DCE_PASS2_SYSTEM], ids=["passe 1", "passe 2"])
@pytest.mark.parametrize("lot", [None, "Lot 01 : VRD", "Lot 02 : Gros œuvre", "Lot 09 : Électricité"])
def test_aucune_consigne_n_annonce_un_nombre_d_exigences(passe, lot):
    consigne = _consigne(passe, lot)
    assert "Aucun nombre n'est attendu" in passe and "Aucun nombre n'est attendu" in dce_analyzer._build_dce_skills(lot)[0]
    assert ANNONCE.findall(consigne) == []


@pytest.mark.parametrize("ancienne", ["TOTAL PASSE 2 : 15-45 exigences. Si <10, relis le CCTP.", "- Candidature : 10-20 exigences",
                                      "**TOTAL : 40 à 80+ exigences**", "Si tu trouves moins de 25 exigences, RELIS les documents."])
def test_le_controle_reconnait_les_anciennes_annonces(ancienne):
    assert ANNONCE.search(ancienne)


def test_la_passe_technique_regroupe_sans_rien_perdre():
    assert "1 prescription = 1 exigence" in DCE_PASS2_SYSTEM and "1 obligation = 1 exigence" not in _consigne(DCE_PASS2_SYSTEM, None)
    assert "Regrouper ne fait jamais disparaître une obligation, une interdiction ni une valeur." in DCE_PASS2_SYSTEM


def test_un_document_a_remettre_reste_une_exigence_a_lui_seul():
    """La liste des pièces à fournir se construit ligne à ligne sur ces exigences : « DC1 et DC2 » en une seule en perdrait une."""
    assert "1 obligation = 1 exigence séparée" in DCE_PASS1_SYSTEM
    assert '"DC1 et DC2" = 2 exigences' in dce_analyzer._build_dce_skills(None)[0]


def test_la_reponse_d_une_tranche_dense_n_est_pas_coupee():
    """Mesuré sur quatre CCTP réels : jusqu'à 146 exigences et 55 000 caractères pour une tranche de 40 000."""
    assert dce_analyzer.SORTIE_MAX * 3 > 55_000 * 1.5 and dce_analyzer._CHUNK_CHARS <= 40_000
