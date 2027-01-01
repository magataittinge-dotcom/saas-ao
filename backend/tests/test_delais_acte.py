"""Le délai que l'entreprise propose, laissé en pointillés dans l'acte d'engagement qu'elle dépose. Textes inventés, de la même forme que
ceux de cinq vrais actes (janvier 2027), où ce délai est noté."""
import pytest

from services.delais_acte import encore_vides
from tests.test_case_avance import _word

PLAFONDS = ("Le candidat doit préciser :", "le délai plafond entre la demande et l'envoi du devis :", "…………………………semaines",
            "le délai plafond entre le bon de commande et le début des travaux :", "…………………………semaines")


@pytest.mark.parametrize("depose, combien", [
    (PLAFONDS, 2),
    ((*PLAFONDS[:2], "2 semaines", *PLAFONDS[3:]), 1),
    ((*PLAFONDS[:2], "……2……semaines", PLAFONDS[3], "…… 3 …… semaines"), 0),
])
def test_les_delais_encore_en_pointilles(depose, combien):
    assert encore_vides(_word(*depose), _word(*PLAFONDS)) == combien


@pytest.mark.parametrize("ligne", ["Le délai d'exécution que propose le candidat est de : ......................jours ouvrés (à compléter)",
                                   "Je m'engage à réaliser les travaux dans un délai de ____ mois.", "Délai proposé : … jours"])
def test_un_delai_dans_la_ligne(ligne):
    assert encore_vides(_word(ligne), _word(ligne)) == 1


@pytest.mark.parametrize("ligne", ["La durée d'exécution du marché est de ............ mois ou ......... jours", "Le délai d'exécution est de ............ mois.",
                                   "Le candidat précise la durée de garantie : ......... mois", "Le candidat propose un délai de 12 mois.",
                                   "Le candidat a pris connaissance du délai. Mois 0 : ..............."])
def test_ce_qui_n_est_pas_a_l_entreprise(ligne):
    assert encore_vides(_word(ligne), _word(ligne)) == 0


def test_un_pointille_que_le_modele_n_a_pas_ne_compte_pas():
    assert encore_vides(_word("Le candidat propose un délai de ……… jours."), _word("Le candidat propose son délai au mémoire.")) == 0
