"""Les montants en toutes lettres d'un acte d'engagement (`services/montant_en_lettres.py`). Montants inventés."""
import random
import time

import pytest

from services import montant_en_lettres as ml

TRAME = "Montant TTC : ............ €\nSoit en toutes lettres : ............\nPénalité de deux cents euros par jour de retard."


def test_tout_nombre_se_relit_tel_qu_il_s_ecrit():
    tirage = random.Random(7)
    for n in [*range(2200), *(tirage.randrange(10 ** tirage.randint(4, 11)) for _ in range(2000))]:
        assert ml._valeur(ml._en_mots(n)) == n


@pytest.mark.parametrize("ecrit, euros, centimes", [
    ("cinq mille six cent vingt-cinq euros et trente-six centimes", 5625, 36), ("Cinq Mille Six Cents Vingt Cinq Euros trente six cents", 5625, 36),
    ("CENT VINGT-QUATRE MILLE\nCINQ CENTS EUROS TTC", 124500, None), ("....quatre-vingt-onze mille €....", 91000, None), ("vingt et un mille euros HT", 21000, None),
    ("soixante et onze mille deux cents euros", 71200, None), ("un million deux cent mille euros", 1200000, None), ("mille euros et quatre-vingts centimes", 1000, 80),
    ("huit cent quatre-vingt-dix-neuf mille neuf cents", 899900, None)])
def test_un_montant_en_lettres_se_lit_comme_il_s_ecrit(ecrit, euros, centimes):
    assert ml.lire(f"Montant TTC en toutes lettres : {ecrit}") == [(euros, centimes, True)]


@pytest.mark.parametrize("texte", [
    "en lettres : quarente deux mille euros", "en lettres : cinq mille quarente deux euros", "en lettres : dix-sept cent euros",    # une faute : dans le doute, rien
    "en lettres : trois mille quinze trente euros", "en lettres : cinquante euros", "en lettres : ........", "deux exemplaires, cent pages",
    "en lettres : cinq mille quatre\nexemplaires"])
def test_dans_le_doute_rien_n_est_lu(texte):
    assert ml.lire(texte) == []


@pytest.mark.parametrize("ecrit, trame, seuls", [
    (("5 625,36", "cinq mille quatre cent quatre-vingt-dix euros"), TRAME, [5490]), (("5 625,36", "cinq mille six cent vingt-cinq euros et trente-six centimes"), TRAME, []),
    (("5 625,36", "cinq mille six cent vingt-cinq euros et trente-cinq centimes"), TRAME, [5625.35]), (("5 625,36", "cinq mille six cent vingt-cinq euros"), TRAME, []),
    (("5 625,36", "............"), TRAME, []),
    (("5 625,36", "cinq mille quatre cent quatre-vingt-dix euros"), "", [5490]), (("5 625,36", "............"), "", [])])         # sans la trame, la pénalité se tait aussi
def test_un_montant_en_lettres_que_rien_ne_redit_en_chiffres(ecrit, trame, seuls):
    rempli = TRAME.replace("............", ecrit[0], 1).replace("............", ecrit[1], 1)
    assert ml.sans_chiffres(rempli, trame, [5625.36]) == seuls


def test_un_texte_hostile_se_lit_en_temps_lineaire():
    debut = time.perf_counter()
    ml.sans_chiffres("un mille cent " * 80_000 + "en lettres : cent euros " * 40_000, "", [100.0])
    assert time.perf_counter() - debut < 3
