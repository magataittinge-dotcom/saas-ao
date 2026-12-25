"""Le matériel et les véhicules de « Mon entreprise » : la liste et la description libre, lues d'une seule façon (services/moyens_declares.py)."""
from types import SimpleNamespace

import pytest

from services.moyens_declares import MATERIEL, VEHICULES, cle, dits, du_profil, elements, repartir

ECHAFAUDAGE = {"quantite": 4, "designation": "Échafaudage de façade", "unite": None, "famille": "Accès"}
BANCHES = {"quantite": 120, "designation": "Banches métalliques", "unite": "m²", "famille": None}
NACELLE = {"quantite": 1, "designation": "Nacelle ciseaux", "unite": None, "famille": None}


def test_la_liste_d_abord_puis_ce_que_la_description_ajoute():
    texte = "- 4 échafaudages de façade\n• Nacelle ciseau.\n\n  Outillage électroportatif, coffrages\nBanches métalliques : 120 m²"
    assert dits(elements([ECHAFAUDAGE, BANCHES, NACELLE], texte)) == [
        "4 × Échafaudage de façade", "Banches métalliques : 120 m²", "1 × Nacelle ciseaux", "Outillage électroportatif, coffrages"]
    assert dits(elements(None, texte)) == ["4 échafaudages de façade", "Nacelle ciseau.", "Outillage électroportatif, coffrages",
                                           "Banches métalliques : 120 m²"]


def test_decoche_partout_un_materiel_ne_revient_pas_par_la_description():
    assert dits(elements([ECHAFAUDAGE, NACELLE], "2 nacelles ciseaux\nBétonnière", ["Nacelle ciseaux"])) == [
        "4 × Échafaudage de façade", "Bétonnière"]


@pytest.mark.parametrize("liste", [None, "Nacelle", {"designation": "Nacelle"}, [None, "Nacelle", {}, {"designation": "  "}, {"quantite": 2}]])
def test_une_liste_illisible_ne_dit_rien_et_ne_casse_rien(liste):
    assert elements(liste, None) == []


def test_une_ligne_sans_quantite_dit_son_nom():
    assert dits(elements([{"designation": "Base\n vie"}, {"designation": "Bungalow", "quantite": "", "unite": "u"}], "")) == ["Base vie", "Bungalow"]


def test_du_profil_prend_la_description_de_l_organisation_a_defaut():
    org = SimpleNamespace(materiel="Bétonnière", vehicules="Fourgon")
    cfg = SimpleNamespace(materiel_liste=[NACELLE], materiel="", vehicules_liste=None, vehicules="Camion benne")
    assert dits(du_profil(MATERIEL, cfg, org)) == ["1 × Nacelle ciseaux", "Bétonnière"]
    assert dits(du_profil(VEHICULES, cfg, org)) == ["Camion benne"]
    assert dits(du_profil(VEHICULES, None, org)) == ["Fourgon"]
    assert du_profil(VEHICULES, None) == []


def test_corriger_le_texte_range_chaque_ligne_a_sa_place():
    """Le texte montré à l'étape « Rédiger », corrigé : une ligne laissée telle quelle reste dans la liste, le reste va dans la description."""
    liste = [ECHAFAUDAGE, BANCHES, NACELLE]
    montre = "\n".join(dits(elements(liste, "Coffrages")))
    assert repartir(montre, liste) == (liste, "Coffrages")
    corrige = montre.replace("4 ×", "6 ×").replace("1 × Nacelle ciseaux\n", "")
    gardees, texte = repartir(corrige, liste)
    assert (gardees, texte) == ([BANCHES], "6 × Échafaudage de façade\nCoffrages")
    assert dits(elements(gardees, texte)) == ["Banches métalliques : 120 m²", "6 × Échafaudage de façade", "Coffrages"]
    assert repartir("", liste) == ([], "")


def test_ce_que_le_plan_decoche_n_etait_pas_montre_et_reste_dans_la_liste():
    liste = [ECHAFAUDAGE, NACELLE]
    ecartes = ["Nacelle ciseaux"]
    montre = "\n".join(dits(elements(liste, "Coffrages", ecartes)))
    assert "Nacelle" not in montre
    assert repartir(montre + "\nTreuil", liste, ecartes) == (liste, "Coffrages\nTreuil")


@pytest.mark.parametrize("a, b, pareil", [
    ("Nacelles ciseaux.", "nacelle ciseau", True), ("Échafaudage de pied", "echafaudage  de pied", True), ("120 m²", "120 m2", True),
    ("Camion 3,5 t", "Camion 19 t", False), ("Grue", "Groupe", False), ("SS", "S", False)])
def test_un_nom_en_vaut_un_autre(a, b, pareil):
    assert (cle(a) == cle(b)) == pareil
