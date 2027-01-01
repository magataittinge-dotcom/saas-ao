"""Le nom d'un lot : entier, seul, et un par lot.

Il s'affiche partout, jusque sur la page de garde du mémoire remis à l'acheteur. Il y arrivait coupé au milieu d'un mot
(« Aménagements extér »), suivi de l'estimation de l'acheteur quand le tableau des lots en porte une, ou de tous les lots de la phrase
quand le règlement les cite sur une même ligne ; les lots suivants, eux, n'étaient pas trouvés.

Textes inventés."""
import time

import openpyxl
import pytest
import xlwt

from services import lot_detector as LD
from services import lots_tableur
from services.ai import lot_fallback
from tests.test_ods_sans_odfpy import _ods

RC = "RÈGLEMENT DE LA CONSULTATION\n"
LONG = "Démolition – Gros œuvre – Carrelage – Faïence – Aménagements extérieurs – Clôtures et portails"
TROP = ("Rénovation énergétique des menuiseries extérieures et des occultations du groupe scolaire, bâtiments A et B, dépose des "
        "anciennes menuiseries comprise")


def noms(texte: str, type_: str = "rc") -> list[str]:
    return [d.nom for d in LD._detect_lots_from_rc_text(RC + texte, type_)]


@pytest.mark.parametrize("modele", [
    "LOT\nINTITULE\n01\n{0}\n02\nPeinture\n03\n{1}\n04\nÉlectricité\n",                     # tableau d'un PDF, une cellule par ligne
    "N° lot Désignation des lots\n01 - {0}\n02 - Peinture\n03 - {1}\n04 - Électricité\n",   # tableau d'un PDF, une rangée par ligne
    "Lot 01 : {0}\nLot 02 : Peinture\nLot 03 : {1}\nLot 04 : Électricité\n",                # liste
], ids=["cellules", "rangées", "liste"])
def test_un_intitule_long_reste_entier(modele):
    premier, _, troisieme, _ = noms(modele.format(LONG, TROP))
    assert premier == f"Lot 01 — {LONG}"
    # Au-delà de 120 caractères : coupé après un mot, et il le dit.
    debut = troisieme.removeprefix("Lot 03 — ").removesuffix("…")
    assert troisieme.endswith("…") and len(debut) < 120 and TROP.startswith(debut) and TROP[len(debut)] in " ,"


def _xlsx(chemin, cellule):
    classeur = openpyxl.Workbook()
    classeur.active.title = "Bordereau général"
    classeur.active["A1"] = cellule
    classeur.save(chemin)


def _xls(chemin, cellule):
    classeur = xlwt.Workbook()
    classeur.add_sheet("Bordereau général").write(0, 0, cellule)
    classeur.save(str(chemin))


def _fichier_ods(chemin, cellule):
    chemin.write_bytes(_ods({"Bordereau général": [[cellule]]}))


@pytest.mark.parametrize("extension,ecrire", [("xlsx", _xlsx), ("xls", _xls), ("ods", _fichier_ods)])
def test_la_cellule_d_un_tableau_de_prix_donne_l_intitule_entier(tmp_path, extension, ecrire):
    chemin = tmp_path / f"dpgf.{extension}"
    ecrire(chemin, f"Lot 07 : {LONG}")
    assert f"Lot 07 — {LONG}" in [l["nom"] for l in LD.detect_lots_from_excel(str(chemin))]


def test_le_nom_d_un_onglet_reste_entier():
    assert lots_tableur._sheet_to_detection(f"Lot 07 {LONG}").nom == f"Lot 07 — {LONG}"
    assert lots_tableur._sheet_to_detection(LONG).nom == LONG


@pytest.mark.parametrize("texte,attendu", [
    # une colonne étroite : la ligne suivante s'ouvre sur un tiret, une minuscule, une parenthèse
    ("LOT\nINTITULE\n01\nGros œuvre – Carrelage\n– Faïence – Aménagements\nextérieurs\n02\nPeinture\n03\nÉlectricité\n",
     "Lot 01 — Gros œuvre – Carrelage – Faïence – Aménagements extérieurs"),
    ("N° lot Désignation des lots\n01 Menuiseries extérieures BT 43\n(aluminium et bois)\n02 Peinture\n",
     "Lot 01 — Menuiseries extérieures (aluminium et bois)"),
    ("Lot 01 : Menuiseries extérieures aluminium – Occultations –\nSerrurerie\nLot 02 : Peinture\n",
     "Lot 01 — Menuiseries extérieures aluminium – Occultations – Serrurerie"),
    # un pied de page, un saut de page, une phrase sous la liste : rien de l'intitulé
    ("LOT\nINTITULE\n01\nGros œuvre\npage 4\n02\nPeinture\n03\nÉlectricité\n", "Lot 01 — Gros œuvre"),
    ("LOT\nINTITULE\n01\nGros œuvre –\n4 / 12\n02\nPeinture\n03\nÉlectricité\n", "Lot 01 — Gros œuvre"),
    ("LOT\nINTITULE\n01\nGros œuvre –\nVille des Grèbes\nRèglement\nde la consultation\n02\nPeinture\n03\nÉlectricité\n",
     "Lot 01 — Gros œuvre"),
    ("Lot 01 : Gros œuvre\nvisite obligatoire\nLot 02 : Peinture\n", "Lot 01 — Gros œuvre"),
    ("Lot 01 : Menuiseries extérieures aluminium et occultations. Ce lot comprend\nla dépose\nLot 02 : Peinture\n",
     "Lot 01 — Menuiseries extérieures aluminium et occultations"),
    ("N° lot Désignation des lots\n01 Gros œuvre\nles offres sont remises par voie électronique\nArticle 2\nArticle 3\n",
     "Lot 01 — Gros œuvre"),
])
def test_un_intitule_ecrit_sur_plusieurs_lignes(texte, attendu):
    assert noms(texte)[0] == attendu


@pytest.mark.parametrize("texte,attendu", [
    ("Lot 02 : Menuiseries extérieures aluminium, occultations et habillages\nde façade\nArticle 3 : durée du marché\n",
     "Lot 02 — Menuiseries extérieures aluminium, occultations et habillages de façade"),
    ("N° lot Désignation des lots\n02 Menuiseries extérieures aluminium et occultations\n(bâtiments A et B)\nArticle 3\n",
     "Lot 02 — Menuiseries extérieures aluminium et occultations (bâtiments A et B)"),
    ("LOT\nINTITULE\n01\nPeinture\n02\nÉlectricité\n03\nMenuiseries extérieures aluminium et occultations\nde façade\nArticle 3\n",
     "Lot 03 — Menuiseries extérieures aluminium et occultations de façade"),
    # une autre liste, une ligne vide, un autre article, une phrase finie : l'intitulé s'arrête à sa ligne
    *((f"Lot 02 : Menuiseries extérieures aluminium et occultations{suite}\n", "Lot 02 — Menuiseries extérieures aluminium et occultations")
      for suite in ("\n– durée : 12 mois", "\n\nde façon générale", "\nArticle 3", ".\nles variantes sont admises", ". Ce lot comprend\nla dépose")),
])
def test_le_dernier_lot_a_aussi_la_fin_de_son_nom(texte, attendu):
    """Aucun lot ne le suit pour dire où il s'arrête : son nom restait coupé au bout de la ligne."""
    assert noms(texte)[-1] == attendu


@pytest.mark.parametrize("texte", [
    "N° lot\tDésignation des lots\tEstimation\n01\tGros œuvre\t120 000 € HT\n02\tCharpente\t45 000,50 € HT\n",      # tableau Word
    "N° lot\tDésignation des lots\tVisite du site\n01\tGros œuvre\tObligatoire\n02\tCharpente\tConseillée\n",
    "Lot 01\tGros œuvre\t120 000 € HT\nLot 02\tCharpente\t45 000 € HT\n",
    "N° lot Désignation Estimation\n01 Gros œuvre 120 000 € HT Qualibat 2112\n02 Charpente 45.000 euros\n",         # PDF
    "N° lot Désignation CPV\n01 Gros œuvre 45223220-4\n02 Charpente CPV : 45261100\n",
])
def test_les_autres_colonnes_du_tableau_ne_sont_pas_dans_le_nom(texte):
    """L'estimation de l'acheteur se retrouvait sur la page de garde du mémoire."""
    assert noms(texte) == ["Lot 01 — Gros œuvre", "Lot 02 — Charpente"]


@pytest.mark.parametrize("texte,attendus", [
    ("Le marché comporte 3 lots : lot 1 : gros œuvre, lot 2 : façades et lot 3 : peinture.\n",
     ["Lot 1 — Gros œuvre", "Lot 2 — Façades", "Lot 3 — Peinture"]),
    ("Lot n° 1 « Gros œuvre » ; lot n° 2 « Façades »\n", ["Lot 1 — Gros œuvre", "Lot 2 — Façades"]),
    ("Lot 1 : Gros œuvre\tLot 2 : Façades\nLot 3 : Peinture\tLot 4 : Électricité\n",
     ["Lot 1 — Gros œuvre", "Lot 2 — Façades", "Lot 3 — Peinture", "Lot 4 — Électricité"]),
    ("Lot 3 et lot 4 : Menuiseries\nLot 5 : Peinture\n", ["Lot 3 — Menuiseries", "Lot 4 — Menuiseries", "Lot 5 — Peinture"]),
    # un lot cité en passant n'en est pas un de plus
    ("Lot 5 : Plâtrerie (hors lot 6 : Peinture)\n", ["Lot 5 — Plâtrerie (hors lot 6 : Peinture)"]),
])
def test_plusieurs_lots_sur_une_ligne(texte, attendus):
    assert noms(texte) == attendus


def test_un_lot_aux_ouvrages_annexes_est_un_lot():
    texte = "Lot 0 : Annexe aux prescriptions communes\nLot 1 : Gros œuvre et ouvrages annexes\nLot 2 : Annexe 3\nLot 3 : Généralités\n"
    assert noms(texte) == ["Lot 1 — Gros œuvre et ouvrages annexes"]


def test_un_onglet_rejoint_le_lot_dont_il_porte_le_premier_metier():
    """Le nom entier d'un lot cite plus de métiers : c'est le premier qui le désigne, pas celui qui vient en tête de notre liste."""
    rc = LD.LotDetection(id="lot9", nom="Lot 09 — Électricité – Courants faibles – Tranchées et réfection de la voirie", confidence=90,
                         sources=["rc_table", "rc_text"])
    onglet = lots_tableur._sheet_to_detection("Electricité")
    assert [d.id for d in LD._rapprocher_onglets(LD._merge_detections([onglet], [rc]))] == ["lot9"]


def test_le_filet_ia_borne_aussi_les_noms(monkeypatch):
    monkeypatch.setattr(lot_fallback, "_call_claude", lambda *a, **k: [{"id": "lot1", "nom": f"Lot 1 — {TROP} {TROP}"}])
    lots, appele = lot_fallback.run_fallback_if_needed({"RC.pdf": "Le marché est alloti."}, [], None)
    assert appele and len(lots[0]["nom"]) <= 140 and lots[0]["nom"].endswith("…")


@pytest.mark.parametrize("suite", [" " * 200_000 + "!", "-" * 200_000 + "!", "( " * 100_000, "lot 1 : " * 25_000, "9 " * 100_000],
                         ids=["espaces", "tirets", "parenthèses", "lots", "chiffres"])
@pytest.mark.parametrize("debut", ["Lot ", "Lot 1 : Gros œuvre ", "Liste des lots\n01 ", "LOT\nINTITULE\n01\nGros œuvre "])
def test_une_ligne_demesuree_n_arrete_pas_le_serveur(debut, suite):
    """Les motifs relisent une suite de blancs autant de fois qu'elle a de signes, et rien d'autre ne répond pendant ce temps."""
    depart = time.perf_counter()
    noms(f"{debut}{suite}\n02 Peinture\n")
    assert time.perf_counter() - depart < 2


@pytest.mark.parametrize("ligne", ["Lot 1 : a" + "- " * 950 + "x lot 2 : b", "Lot 1" + "( " * 950 + "!"],
                         ids=["tirets entre deux lots", "parenthèses"])
def test_des_centaines_de_longues_lignes_non_plus(ligne):
    depart = time.perf_counter()
    noms("\n".join([ligne] * 400))
    assert time.perf_counter() - depart < 5


# « MARCHÉ PUBLIC DE TRAVAUX (Lot 1 et 3 : Travaux ; Lot 2 : Fournitures) N°2026-12 », en tête du règlement : la nature des lots, pas leur
# nom. Le lot 2 s'appelait « Fournitures) N°2026-12 » partout, alors que la liste le nomme plus bas.
ENTETE = "MARCHÉ PUBLIC DE TRAVAUX (Lot 1 et 3 : Travaux ; Lot 2 : Fournitures) N°2026-12\n"
LISTE = "La consultation est divisée en 3 lots :\n- Lot 1 – Voirie et réseaux\n- Lot 2 – Fourniture de bancs publics\n- Lot 3 – Jeux pour enfants\n"


@pytest.mark.parametrize("texte", [ENTETE + LISTE, LISTE + ENTETE])
def test_la_liste_nomme_les_lots_pas_la_parenthese_du_titre(texte):
    assert sorted(noms(texte)) == ["Lot 1 — Voirie et réseaux", "Lot 2 — Fourniture de bancs publics", "Lot 3 — Jeux pour enfants"]


def test_sans_liste_la_parenthese_donne_le_nom_sans_ce_qui_la_suit():
    assert noms(ENTETE) == ["Lot 2 — Fournitures"]
    assert noms("Travaux ( Lot 1 : Voirie (enrobés) ; Lot 2 : Clôtures (bois) ) N°12") == ["Lot 1 — Voirie (enrobés)", "Lot 2 — Clôtures (bois)"]
