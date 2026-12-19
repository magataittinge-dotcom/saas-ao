"""Tranche 1-5 — la lecture du cache de Sonnet 5.5 au tarif officiel : 0,05 × l'entrée, soit 0,10 $ par million.

Page des tarifs (https://platform.claude.com/docs/en/about-claude/pricing), relue le 18/12/2026 :
« Claude Sonnet 5.5 | 0.05x | $0.10 USD ». Les autres modèles restent à 0,10 × l'entrée."""
import pytest

from services import couts_ia
from services.ai import modeles

SONNET_55 = "claude-sonnet-5-5"


def test_lecture_du_cache_de_sonnet_55_a_0_10_dollar_le_million():
    t = modeles.tarif(SONNET_55)
    assert t.facteur_lecture_cache == pytest.approx(0.05)
    assert t.entree * t.facteur_lecture_cache == pytest.approx(0.10)


def test_un_million_de_jetons_lus_en_cache_coute_0_10_dollar():
    usd, _eur = couts_ia.calculer(SONNET_55, {"cache_read_input_tokens": 1_000_000})
    assert usd == pytest.approx(0.10)


def test_le_reste_du_tarif_de_sonnet_55_ne_bouge_pas():
    t = modeles.tarif(SONNET_55)
    assert (t.entree, t.sortie, t.facteur_ecriture_cache) == (2.00, 10.00, 1.25)


@pytest.mark.parametrize("modele", ["claude-sonnet-4-6", "claude-haiku-4-5-20251001", "claude-haiku-5-5"])
def test_les_autres_modeles_restent_a_0_10_fois_l_entree(modele):
    assert modeles.tarif(modele).facteur_lecture_cache == pytest.approx(0.10)
