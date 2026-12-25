"""Ce que l'entreprise a fixé pour le chantier, dit à la rédaction (services/ai/memoire_entreprise.py). Sans IA ni base ; données inventées."""
import pytest

from schemas.memoire import MemoireGenerateRequest
from services.ai.memoire_entreprise import chantier_dit

PHASES = [{"nom": "Installation", "duree_semaines": 2}, {"nom": "Façade nord", "duree_semaines": 3}, {"nom": "Repli", "duree_semaines": 1}]
CE_QUI_SE_DIT = {
    "nb_ouvriers": 4, "delai": "6 semaines", "chef_chantier_nom": "Camille Roy", "chef_chantier_qualification": "Chef d'équipe façadier",
    "conducteur_travaux_nom": "Dominique Petit", "conducteur_travaux_qualification": "15 ans d'expérience", "materiel_specifique": "Nacelle 16 m",
    "particularites": "École occupée le matin", "gantt_phases": PHASES}
# à l'écran, à l'export ou au dossier : rien que le mémoire ait à dire
CE_QUI_NE_SE_DIT_PAS = {
    "interlocuteur_id": "membre-1", "include_organigramme": True, "annexe_document_ids": ["doc-1"], "profile_overrides": {"nom": "Entreprise inventée"},
    "reference_ids": ["ref-1"], "update_profile": True}


def test_les_reponses_de_l_etape_rediger_sont_dites_avec_les_mots_de_l_ecran():
    assert chantier_dit(CE_QUI_SE_DIT) == {
        "ouvriers sur le chantier, chefs d'équipe compris": 4, "délai": "6 semaines", "chef de chantier": "Camille Roy",
        "qualification du chef de chantier": "Chef d'équipe façadier", "conducteur de travaux": "Dominique Petit",
        "qualification du conducteur de travaux": "15 ans d'expérience", "matériel propre à ce chantier": "Nacelle 16 m",
        "contraintes particulières": "École occupée le matin",
        "phases du chantier": ["S1 à S2 : Installation (2 semaines)", "S3 à S5 : Façade nord (3 semaines)", "S6 : Repli (1 semaine)"]}


def test_aucun_champ_de_l_etape_n_est_oublie():
    """Un champ ajouté au formulaire se range ici : dit à la rédaction, ou laissé de côté en connaissance de cause."""
    assert set(MemoireGenerateRequest.model_fields) == {*CE_QUI_SE_DIT, *CE_QUI_NE_SE_DIT_PAS}
    assert chantier_dit(CE_QUI_NE_SE_DIT_PAS) == {}


@pytest.mark.parametrize("vides", [{}, {"nb_ouvriers": 0, "delai": "", "particularites": None, "gantt_phases": []},
                                   {"gantt_phases": [{"nom": " ", "duree_semaines": 3}, {"nom": "Pose", "duree_semaines": 0}, "Pose"]}])
def test_ce_qui_n_est_pas_rempli_ne_se_dit_pas(vides):
    assert chantier_dit(vides) == {}


def test_les_semaines_sont_celles_du_planning_dessine():
    from services.visuels import gantt
    from services.visuels.couleurs import ACCENT_PAR_DEFAUT, Theme
    dessin = gantt.construire(PHASES, Theme(ACCENT_PAR_DEFAUT)).svg
    for ligne, etiquette in zip(chantier_dit({"gantt_phases": PHASES})["phases du chantier"], ("S1 à S2 · 2 sem.", "S3 à S5 · 3 sem.", "S6 · 1 sem.")):
        assert etiquette in dessin and ligne.partition(" : ")[0] == etiquette.partition(" · ")[0]
