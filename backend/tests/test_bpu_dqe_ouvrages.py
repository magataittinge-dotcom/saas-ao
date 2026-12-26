"""BPU et DQE de l'acheteur : même traitement que la DPGF (décision du 25/10).

Seulement la liste des ouvrages (désignation, unité, quantité de l'acheteur s'il
y en a une), jamais un prix, plafonnée. Avant : seule la DPGF (ou un tableur sans
type) fournissait la liste ; un marché à prix unitaires n'en avait aucune.
"""
import io

import openpyxl
import pytest

from services import ouvrages_du_lot as dpgf

BPU = [["N° prix", "Désignation", "Unité", "Prix unitaire HT en chiffres", "Prix en lettres"],
       ["101", "Fourniture et pose de carrelage grès cérame", "m2", 48.37, "quarante-huit euros"],
       ["102", "Plinthes assorties", "ml", 11.09, "onze euros"]]
DQE = [["N°", "Désignation", "Unité", "Quantité", "PU HT", "Montant HT"],
       ["1", "Chape ciment", "m2", 310, 21.47, 6655.7],
       ["2", "Ragréage autolissant", "m2", 310, 9.83, 3047.3]]
PRIX = ("48.37", "48,37", "11.09", "11,09", "21.47", "21,47", "9.83", "9,83",
        "6655", "6 655", "3047", "3 047", "quarante-huit")


class _Piece:
    def __init__(self, nom, type_):
        self.file_name, self.type, self.file_url = nom, type_, f"/uploads/dce/{nom}"
        self.related_lots, self.is_user_completed = ["7"], False


def _xlsx(lignes) -> bytes:
    classeur = openpyxl.Workbook()
    for ligne in lignes:
        classeur.active.append(ligne)
    flux = io.BytesIO()
    classeur.save(flux)
    return flux.getvalue()


@pytest.fixture
def racine(tmp_path):
    (tmp_path / "dce").mkdir()
    (tmp_path / "dce" / "BPU lot 07.xlsx").write_bytes(_xlsx(BPU))
    (tmp_path / "dce" / "DQE lot 07.xlsx").write_bytes(_xlsx(DQE))
    return tmp_path


def test_bpu_et_dqe_donnent_la_liste_sans_prix(racine):
    pieces = [_Piece("BPU lot 07.xlsx", "bpu_template"), _Piece("DQE lot 07.xlsx", "dqe_template")]
    texte = dpgf.texte_ouvrages_du_lot(pieces, "lot7", racine, "Lot 07 — Chape carrelage")

    assert "Fourniture et pose de carrelage grès cérame\tm2" in texte   # BPU : sans quantité
    assert "Chape ciment\tm2\t310" in texte                             # DQE : quantité de l'acheteur
    for prix in PRIX:
        assert prix not in texte
    assert "€" not in texte


@pytest.mark.parametrize("unite, quantite", [("Unité de mesure", "Nbre"), ("Unité d'œuvre", "Qté totale")])
def test_les_en_tetes_d_unite_et_de_quantite_ecrits_en_long(racine, unite, quantite):
    (racine / "dce" / "DQE lot 07.xlsx").write_bytes(_xlsx([["N°", "Désignation", unite, quantite, "PU HT"], ["1", "Pose de mitigeurs", "U", 12, 84.5]]))
    texte = dpgf.texte_ouvrages_du_lot([_Piece("DQE lot 07.xlsx", "dqe_template")], "lot7", racine, "Lot 07 — Plomberie")
    assert "Pose de mitigeurs\tU\t12" in texte and "84" not in texte


def test_une_page_de_garde_dans_la_meme_feuille(racine):
    """L'en-tête du tableau à la 63e ligne, sans titre au-dessus des désignations : la colonne la plus fournie en texte."""
    garde = [["COMMUNE DE TEST"], *[[] for _ in range(60)], ["DÉTAIL ESTIMATIF"]]
    (racine / "dce" / "DQE lot 07.xlsx").write_bytes(_xlsx([*garde, ["N°", None, "Unité", "Quantité", "PU HT"], *DQE[1:]]))
    texte = dpgf.texte_ouvrages_du_lot([_Piece("DQE lot 07.xlsx", "dqe_template")], "lot7", racine, "Lot 07 — Chape")
    assert "Chape ciment\tm2\t310" in texte and "COMMUNE" not in texte and "21" not in texte


def test_l_analyse_du_lot_recoit_la_liste_du_dqe(racine, monkeypatch):
    import routers.analysis as analysis
    monkeypatch.setattr(analysis, "UPLOADS_ROOT", racine)
    dqe = _Piece("DQE lot 07.xlsx", "dqe_template")
    dqe.extracted_text = "Chape ciment\tm2\t310\t21.47\t6655.7 DQE-BRUT"
    spec = analysis._build_lot_spec([dqe], "lot7", {"lot7": "Lot 07 — Chape"})
    assert "Ragréage autolissant\tm2\t310" in spec["pass2_text"]
    assert "DQE-BRUT" not in spec["pass2_text"] and "21.47" not in spec["pass2_text"]
