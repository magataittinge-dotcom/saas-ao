"""Les heures réservées à des personnes en insertion (`services/insertion_sociale.py`). Textes inventés, de la forme des vrais."""
from types import SimpleNamespace

import pytest

from services import insertion_sociale
from services.critical_fields import build_critical_fields


def _piece(texte: str, type_: str = "ccap") -> SimpleNamespace:
    return SimpleNamespace(type=type_, file_name=f"{type_.upper()}.pdf", extracted_text=texte, uploaded_at=None, id=type_)


def _lu(texte: str):
    return insertion_sociale.du_dossier([_piece(texte)])[0]


@pytest.mark.parametrize("texte, attendu", [
    ("12.2 Clause sociale\nLe titulaire s'engage à réaliser une action d'insertion, au minimum à hauteur de 5% du volume d’heures des \n"
     "travaux du présent marché, en utilisant l'une des modalités définies ci-après.", {"part": "5"}),
    ("Le nombre d'heure d'insertion dû pour l'entreprise attributaire est de 280 heures. Les publics visés sont précisés plus loin.", {"heures": 280}),
    ("En cas de manquement grave, le marché est résilié. \nLe nombre d’heures d’insertion est de 1 150 heures \n5 OBLIGATIONS DU TITULAIRE", {"heures": 1150}),
    ("L'entreprise réserve un minimum de 210 heures à des actions d'insertion.", {"heures": 210}),
    ("Le volume horaire minimal d'insertion professionnelle est fixé à 95 h.", {"heures": 95}),
    ("L'attributaire réservera au moins 7,5 % du temps total de travail à une action d'insertion.", {"part": "7,5"}),
    ("Le maître d'ouvrage fixe le nombre minimal d'heures d'insertion, ce seuil ne pouvant être inférieur à 35 heures pour être utile.", {"heures": 35, "plancher": True}),
    ("Le marché comporte une clause obligatoire d'insertion par l'activité économique.", {}),
    # la première phrase dit qu'il y en a, la suite combien
    ("Le marché comporte une clause d'insertion sociale.\nTrois modalités sont possibles.\nLe nombre d'heures d'insertion est de 60 heures.", {"heures": 60}),
    # un stagiaire à accueillir : ni des heures de travail, ni une embauche
    ("18.2 Insertion sociale\nPour ce lot, vous accueillez en découverte un stagiaire pendant 35 heures minimum.", {"stage": 35}),
    ("18.2 Insertion sociale\nVous accueillez un stagiaire pendant 35 heures.\nLe nombre d'heures d'insertion est de 70 heures.", {"heures": 70}),
])
def test_ce_que_le_marche_impose(texte, attendu):
    assert _lu(texte) == attendu


@pytest.mark.parametrize("texte", [
    "20.1 Clause d'insertion sociale\nLe marché ne comporte pas de clause d'insertion professionnelle.",
    "4.2 CLAUSE D’INSERTION SOCIALE\nSans objet.\n4.3 PROVENANCE DES MATERIAUX",
    "Clause obligatoire d'insertion sociale : sans objet.",
    "Clause obligatoire d'insertion sociale.\nNéant",
    "Clause sociale. L'acheteur souhaite favoriser le retour à l'emploi de personnes en parcours d'insertion professionnelle. Le titulaire est encouragé à "
    "recourir à des actions favorisant l'insertion sociale. Bien que cette démarche ne soit pas rendue obligatoire, elle sera appréciée.",
    "La critère social est jugé sur les engagements du candidat : actions en faveur de l'insertion professionnelle, formation, véhicules propres.",
    "La notice d'insertion paysagère doit être jointe. Les points d'insertion sur le réseau sont à définir.",
    "La politique d'insertion de l'établissement est rappelée au cours du marché. La durée du travail est de 35 heures.",
    "7.1 Clause d'insertion sociale ......................... 12\n7.2 Clause environnementale .................. 13",
    "En cas de non-respect, le titulaire encourt une pénalité de 60 € par heure d'insertion non réalisée.",
    "",
])
def test_rien_n_est_impose(texte):
    assert insertion_sociale.du_dossier([_piece(texte)]) == (None, None)


@pytest.mark.parametrize("liste, attendu", [
    ("01 - Gros œuvre 350 heures\n02 - Peinture 95 h\nLot n° 3 : 60\n", {"par_lot": {"lot1": 350, "lot2": 95, "lot3": 60}}),
    ("Lot 1 : 350 heures\n", {"par_lot": {"lot1": 350}}),
    ("Lots et heures :\nLot 1 : 350 heures\nLot 2 : 40 h", {"par_lot": {"lot1": 350, "lot2": 40}}),
    ("- pour le lot Gros œuvre 350 heures ;\n", {}),       # un lot qui n'a pas de numéro : ses heures ne sont pas celles des autres
])
def test_les_formes_de_la_liste(liste, attendu):
    assert _lu(f"Le nombre minimal d'heures d'insertion est fixé par lot :\n{liste}") == attendu


EN_TABLEAU = ("Le titulaire s'engage à réaliser le nombre d'heures d'insertion porté à l'acte d'engagement, le cas échéant.\n\n"
              "Cette disposition concerne les lots suivants :\nLots Volume d’Heures d'insertion\n1 Démolition - Curage 35\n2 Terrassement – Gros-œuvre 1 070\n"
              "8 Plâtrerie – Cloisons –\nFaux-plafond 35\n17 V.R.D 35\n\nPage 13 sur 42\n3 rue du Port 67\n")


@pytest.mark.parametrize("texte", [EN_TABLEAU, EN_TABLEAU.replace("Cette disposition concerne les lots suivants", "Les heures d'insertion sont dues pour les lots suivants")])
def test_un_tableau_dont_seul_l_en_tete_parle_d_heures(texte):
    lu, source = insertion_sociale.du_dossier([_piece(texte)])
    assert lu == {"par_lot": {"lot1": 35, "lot2": 1070, "lot8": 35, "lot17": 35}} and source["excerpt"] == "Lots Volume d’Heures d'insertion"


def test_une_duree_dite_aussi_en_semaines():
    """« 70 heures (environ 2 semaines) » : aucune rangée n'était lue, et le lot passait pour dispensé."""
    texte = ("Les heures d'insertion sont réparties par lot :\nLot 2 : Gros-œuvre : 70 heures (environ 2 semaines)\n"
             "Lot 6 : Isolation : 105 heures (environ 3 semaines)\n")
    assert _lu(texte) == {"par_lot": {"lot2": 70, "lot6": 105}}


def test_un_stagiaire_que_le_lot_n_a_pas_a_accueillir():
    assert _lu("18.2 Insertion sociale\nLe titulaire n'est pas tenu d'accueillir un stagiaire pendant 35 heures.") in (None, {})


def test_un_stagiaire_hors_de_l_insertion_ne_se_dit_pas():
    assert _lu("Le titulaire accueille un stagiaire de l'école pendant 35 heures.") is None


def test_un_en_tete_sans_rangee_lisible_laisse_lire_les_lignes_qui_nomment_leur_lot():
    texte = ("Le titulaire s'engage à réaliser des heures d'insertion, dont le nombre minimal est fixé pour chaque lot :\nLots et heures d'insertion\n\n"
             "Lot 01 - Gros œuvre : 350 heures\nLot 02 - Menuiseries extérieures : 120 h\n")
    assert _lu(texte) == {"par_lot": {"lot1": 350, "lot2": 120}}


PAR_LOT = ("Le titulaire s'engage à réaliser des heures d'insertion, dont le nombre minimal est fixé pour chaque lot comme suit :\n"
           "Lot 01 - Gros œuvre : 350 heures\nLot 02 - Menuiseries extérieures (bois et aluminium) : 120 h\nLot 11 - Peinture 80 heures\nLes lots 3 à 10 ne sont pas concernés.\n")


def test_des_heures_fixees_lot_par_lot():
    champ = build_critical_fields({}, [], [_piece(PAR_LOT)])["insertion"]
    assert champ["value"] == {"par_lot": {"lot1": 350, "lot2": 120, "lot11": 80}}
    assert champ["source"]["excerpt"].endswith("est fixé pour chaque lot comme suit :")
    assert insertion_sociale.du_lot(champ, "lot2") == {**champ, "value": {"heures": 120}}
    assert insertion_sociale.du_lot(champ, "lot7")["value"] == {"cite": False}
    seul = {"value": {"heures": 280}, "source": None}
    assert insertion_sociale.du_lot(seul, "lot2") is seul and insertion_sociale.du_lot(None, "lot2") is None


def test_le_nombre_du_reglement_l_emporte_sur_un_ccap_qui_n_en_donne_pas():
    ccap, rc = _piece("Le marché comporte une clause obligatoire d'insertion."), _piece("Le nombre d'heures d'insertion est de 60 heures.", "rc")
    lu, source = insertion_sociale.du_dossier([rc, ccap])
    assert (lu, source["document"], source["excerpt"]) == ({"heures": 60}, "RC.pdf", "Le nombre d'heures d'insertion est de 60 heures.")
    assert insertion_sociale.du_dossier([ccap])[1]["document"] == "CCAP.pdf"
    chiffre = _piece("Le nombre d'heures d'insertion est de 90 heures.")
    assert insertion_sociale.du_dossier([rc, chiffre])[0] == {"heures": 90}          # deux nombres : le contrat l'emporte
    assert build_critical_fields({}, [], [_piece("Rien.")])["insertion"] == {"value": None, "source": None}
