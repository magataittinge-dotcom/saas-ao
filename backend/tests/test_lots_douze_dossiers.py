"""Ce qui n'est pas un lot, vu dans onze consultations ouvertes en décembre 2026 : l'onglet « Sommaire » d'un tableau de prix, le numéro
que l'acheteur donne au marché de chaque lot, la fin d'un code de nomenclature, une phrase coupée par la marge, une version de cahier,
le dossier des ouvrages d'un chantier fini. Textes inventés, de même forme."""
import time
from types import SimpleNamespace

import openpyxl
import pytest

from services import lot_detector as LD
from services import lots_tableur
from tests.test_tableaux_de_lots import LOTS, NOMS, noms


def _onglets(tmp_path, *titres):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for titre in titres:
        wb.create_sheet(titre).append(["Désignation", "Quantité", "Prix"])
    wb.save(tmp_path / "DPGF.xlsx")
    return [lot["nom"] for lot in LD.detect_lots_from_excel(str(tmp_path / "DPGF.xlsx"))]


@pytest.mark.parametrize("titres", [
    ("Page de garde", "DPGF"), ("DPGF SOMMAIRE", "DPGF DESCRIPTIF", "DPGF CHIFFRAGE"), ("MARCHE", "Récapitulatif général", "Feuille 2"),
    ("Page de garde", "Variante bois"), ("Variante bois", "Prix unitaires posés"), ("Plomberie", "Variante bois"),
])
def test_les_onglets_d_un_tableau_de_prix_ne_sont_pas_des_lots(tmp_path, titres):
    assert _onglets(tmp_path, *titres) == [titre for titre in titres if titre == "Plomberie"]


def test_des_onglets_nommes_par_leur_metier_restent_des_lots(tmp_path):
    """Trois métiers et un quatrième que nous ne connaissons pas : le classeur a un onglet par lot."""
    assert _onglets(tmp_path, "Page de garde", "Plomberie", "Electricité", "Scénographie", "Récap") == ["Plomberie", "Electricité", "Scénographie"]
    assert _onglets(tmp_path, "Lot 1 Maçonnerie", "Lot 2 Peinture", "Sommaire") == ["Lot 1 — Maçonnerie", "Lot 2 — Peinture"]


def test_un_nom_d_onglet_demesure_se_juge_vite():
    debut = time.perf_counter()
    for motif in ("page de garde ", "1 ", "general", "detail_", "9"):
        assert lots_tableur._ONGLET_GENERAL.match(motif * 5000 + "!x") is None
    assert time.perf_counter() - debut < 1


@pytest.mark.parametrize("numero", ["913 26 9{} ", "2026-04-0{} – ", "2026 040{} : "])
@pytest.mark.parametrize("entete, rangee", [("Lot Désignation", "{n} {m}{nom}"), ("Lot\tDésignation", "{n}\t{m}{nom}"), ("", "Lot {n} - {m}{nom}")],
                         ids=["PDF", "Word", "phrases"])
def test_le_numero_du_marche_ne_fait_pas_partie_du_nom(entete, rangee, numero):
    rangs = [rangee.format(n=n, m=numero.format(i), nom=nom) for i, (n, nom) in enumerate(LOTS)]
    assert noms("\n".join([entete, *rangs])) == NOMS


def test_un_petit_nombre_reste_dans_le_nom():
    assert noms("Lot 1 - 24 logements\nLot 2 - 3 000 m² de voirie") == ["Lot 1 — 24 logements", "Lot 2 — 3 000 m² de voirie"]


def test_la_fin_d_un_code_de_nomenclature_ne_s_ajoute_pas_au_nom():
    assert noms("Lot Désignation\n01 Gros œuvre\n45262522-6 : Travaux de\nmaçonnerie.\n02 Charpente, couverture\n45261000-4 : Travaux de charpente.\n"
                "03 Plomberie, chauffage\n45330000-9 : Plomberie") == NOMS
    # Un libellé fini par son point, puis un intitulé en minuscules : il reste
    assert noms("Lot Désignation\n01 Gros œuvre\n45262522-6 : Maçonnerie.\n02 Charpente,\n45261000-4 : Charpente.\ncouverture\n"
                "03 Plomberie, chauffage") == NOMS


def test_une_phrase_coupee_par_la_marge_n_est_pas_une_rangee():
    assert noms("Lot Désignation\n01 Gros œuvre\n02 Charpente, couverture\n03 Plomberie, chauffage\nMarché passé selon les articles R. 2122-\n"
                "7 du Code de la commande publique et\n8 à 10 du règlement\n9 l'acheteur") == NOMS


@pytest.mark.parametrize("cite", ["CCTC - Lot 0, version A du 11/12/2026", "Lot 0 – indice B", "Cahier commun, lot 00, rév. 2 du 3 mars 2026", "Lot 0 : Ind. C"])
def test_une_version_de_cahier_n_est_pas_un_lot(cite):
    listes = "\n".join(f"Lot {n} – {nom}" for n, nom in LOTS)
    assert noms(f"{listes}\nPièces du marché :\n- Le {cite}") == NOMS


def test_les_lots_d_un_chantier_fini_ne_sont_pas_ceux_du_marche(tmp_path):
    reglement = "RÈGLEMENT DE LA CONSULTATION\n" + "\n".join(f"Lot {n} – {nom}" for n, nom in LOTS)
    pieces = [SimpleNamespace(file_name="RC.pdf", type="rc", extracted_text=reglement, file_url=None),
              SimpleNamespace(file_name="CCTP Lot 06 Serrurerie - DOE.pdf", type="information", file_url=None,
                              extracted_text="CAHIER DES CLAUSES TECHNIQUES\nLot 06 – Serrurerie\nLot 07 – Ascenseur")]
    lots = LD.detect_all_lots(pieces, str(tmp_path))
    assert [lot["nom"] for lot in lots] == NOMS


def test_l_exemple_d_une_note_explicative_n_est_pas_un_lot(tmp_path):
    pieces = [SimpleNamespace(file_name="RC.pdf", type="rc", extracted_text="Allotissement : NON\nLe marché n'est pas alloti.", file_url=None),
              SimpleNamespace(file_name="Note explicative DC2.pdf", type="information", file_url=None,
                              extracted_text="L'allotissement est la règle. L'objet du lot est rappelé (exemple : « Lot \n3 : peinture »).")]
    assert LD.detect_all_lots(pieces, str(tmp_path)) == []
    assert [d.file_name for d in LD.pieces_du_marche(pieces)] == ["RC.pdf"]
