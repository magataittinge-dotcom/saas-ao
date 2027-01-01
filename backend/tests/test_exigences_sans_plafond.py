"""Les consignes de l'analyse : tout ce que la pièce impose, rien de ce qu'elle ne dit pas.

Elles annonçaient un nombre d'exigences (« TOTAL PASSE 2 : 15-45 ») : l'IA s'y tenait, et la moitié d'un CCTP dense n'était jamais
relevée. Quatre référentiels les suivaient, 30 000 à 49 000 signes : ils demandaient un acte d'engagement signé quand la consigne
disait le contraire, des listes de pièces « habituelles », et donnaient des titres de DTU faux. L'IA ne reçoit plus que la consigne."""
import re

import pytest

from services.ai import appels, dce_analyzer
from services.ai.prompts import DCE_PASS1_SYSTEM, DCE_PASS2_SYSTEM

ANNONCE = re.compile(r"TOTAL (?:PASSE|ATTENDU|:)|\d+ ?(?:-|à) ?\d+\+? exigences|moins de \d+ exigences|Si <\d+")
PASSES = pytest.mark.parametrize("passe", [DCE_PASS1_SYSTEM, DCE_PASS2_SYSTEM], ids=["passe 1", "passe 2"])


@PASSES
def test_aucune_consigne_n_annonce_un_nombre_d_exigences(passe):
    assert "Aucun nombre n'est attendu" in passe and ANNONCE.findall(passe) == []


@pytest.mark.parametrize("ancienne", ["TOTAL PASSE 2 : 15-45 exigences. Si <10, relis le CCTP.", "- Candidature : 10-20 exigences",
                                      "**TOTAL : 40 à 80+ exigences**", "Si tu trouves moins de 25 exigences, RELIS les documents."])
def test_le_controle_reconnait_les_anciennes_annonces(ancienne):
    assert ANNONCE.search(ancienne)


def test_l_ia_ne_recoit_que_la_consigne(monkeypatch):
    envois = []

    def _en_flux(_client, _role, *, systeme, **_autres):
        envois.append(systeme)
        return appels.Reponse('{"requirements": []}', "modele", {}, "end_turn", 0.1)
    monkeypatch.setattr(appels, "en_flux", _en_flux)
    dce_analyzer.DCEAnalyzer()._run_pass_chunked("=== CCTP — cctp.pdf ===\nPeinture des murs.", DCE_PASS2_SYSTEM, "passe2-lot1")
    assert envois == [[{"type": "text", "text": DCE_PASS2_SYSTEM, "cache_control": {"type": "ephemeral"}}]]


@PASSES
def test_rien_ne_vient_d_ailleurs_que_de_la_piece(passe):
    assert "Tout vient du texte" in passe
    # Une valeur d'usage écrite dans la consigne revenait comme une exigence du marché ; un titre de DTU retenu de travers, aussi.
    assert not re.search(r"\(<\s?\d+ mois\)|par défaut|si >|DTU \d|\b(?:13|20|31|40|45|59|60|65)\.\d{1,2}\b", passe)


def test_une_clause_de_marche_ecrite_dans_le_cctp_est_relevee():
    """Un CCTP de peinture portait la retenue de garantie, l'assurance et la qualification exigée : aucune autre pièce ne les disait."""
    assert "personne d'autre ne lit cette pièce" in DCE_PASS2_SYSTEM and "NE PAS extraire les exigences administratives" not in DCE_PASS2_SYSTEM


def test_la_passe_technique_regroupe_sans_rien_perdre():
    assert "1 prescription = 1 exigence" in DCE_PASS2_SYSTEM and "1 obligation = 1 exigence" not in DCE_PASS2_SYSTEM
    assert "Regrouper ne fait jamais disparaître une obligation, une interdiction ni une valeur." in DCE_PASS2_SYSTEM


def test_un_document_a_remettre_reste_une_exigence_a_lui_seul():
    """La liste des pièces à fournir se construit ligne à ligne sur ces exigences : « DC1 et DC2 » en une seule en perdrait une."""
    assert "1 obligation = 1 exigence séparée" in DCE_PASS1_SYSTEM
    assert "Une phrase qui demande plusieurs documents donne une exigence par document." in DCE_PASS1_SYSTEM


def test_la_reponse_d_une_tranche_dense_n_est_pas_coupee():
    """Mesuré sur quatre CCTP réels : jusqu'à 146 exigences et 55 000 caractères pour une tranche de 40 000."""
    assert dce_analyzer.SORTIE_MAX * 3 > 55_000 * 1.5 and dce_analyzer._CHUNK_CHARS <= 40_000
