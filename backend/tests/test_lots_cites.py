"""Les lots que cite un nom de fichier (services/lots_cites.py), et ce qui en dépend : l'analyse de chaque lot, sa liste d'ouvrages,
ses formulaires, la recherche des lots.

Avant : « CCTP Lot 1 à 5.pdf » n'était lu que pour le lot 1, et « CCTP lots 2 et 3.pdf » l'était pour tous. Noms inventés."""
import random
import time
from types import SimpleNamespace

import pytest

from models.project import TYPE_AE, TYPE_CCP, TYPE_DPGF
from routers import analysis
from services import lot_detector as LD
from services.document_tagger import assign_document_lots, concerne_tous_les_lots
from services.lots_cites import intitule, lots_cites, lots_exclus
from services.pieces_lues import pour_tous_les_lots, pour_un_lot
from tests.test_b2_passes_dpgf import _liste, _xlsx
from tests.test_pieces_par_lot import _plan

UN_SEUL = {
    "CCTP Lot 01.pdf": "1", "CCTP_LOT_01_GROS_OEUVRE.pdf": "1", "CCTP - Lot N°03 ETANCHEITE.pdf": "3", "CCTP LOT n° 3.pdf": "3", "CCTP_Lot_N_04.pdf": "4",
    "CCTP Lot Nº05.pdf": "5", "CCTP lot No 6.pdf": "6", "CCTP lot n.7.pdf": "7", "CCTP LOT°8.pdf": "8", "CCTP lot-9.pdf": "9", "CCTP lot numéro 4.pdf": "4",
    "CCTPLOT03.pdf": "3", "LOT1CCTP.pdf": "1", "AELOT2.docx": "2", "Detail_Quantitatif-LOT1-V.pdf": "1", "CCTP ilot 2 - lot 05.pdf": "5",
    "Lot 1bis.pdf": "1", "Lot 3Façades.pdf": "3", "CCTP Lot 3 (2).pdf": "3", "CCTP Lot 2 V2.pdf": "2", "CCTP Lot 2 ind B.pdf": "2", "AE lot(s) 3.docx": "3",
    "Lot : 4.pdf": "4", "LOT. 03 PEINTURE.pdf": "3", "Lot 2 Clos couvert hors d'eau hors d'air.pdf": "2", "CCTP lot 00.pdf": "0",
    # Une date, une surface, un numéro de pièce à la suite
    "CCTP Lot 2 2024.pdf": "2", "CCTP_LOT_02_2024.pdf": "2", "CCTP lot 2 12 2024.pdf": "2", "CCTP lot 3 - 12-04-2024.pdf": "3", "AE Lot 3-05-2024.pdf": "3",
    "CCTP Lot 4 - 05-2024.pdf": "4", "DPGF lot 2 au 12 mars 2024.pdf": "2", "DPGF lot 2 au 15-03-2024.pdf": "2", "DPGF_lot_2_au_15_03_2024.xlsx": "2",
    "CCTP lot 2 à jour.pdf": "2", "CCTP LOT 2 A COMPLETER.docx": "2", "DPGF LOT 2 - 12 logements.xlsx": "2", "DPGF lot 1, 12 logements.xlsx": "1",
    "CCTP lot 2-12 logements.pdf": "2", "CCTP Lot 2 - 3 étages.pdf": "2", "CCTP Lot 3, 4 rue des Lilas.pdf": "3", "Lot 01 - 02 CCTP.pdf": "1",
    "Lot01-02-CCTP.pdf": "1", "LOT01_02_CCTP.pdf": "1", "Lot 03-1 CCTP.pdf": "3", "CCTP lot 2 logements collectifs.pdf": "2",
}
PLUSIEURS = {
    "CCTP Lot 02 et 03 Menuiseries.pdf": "2 3", "CCTP Lot 5 & 6.pdf": "5 6", "CCTP Lot 5 et 12 pièces.pdf": "5 12", "CCTP lots 2 et 3.pdf": "2 3",
    "CCTP lots 1, 2 et 3.pdf": "1 2 3", "CCTP Lot 1, 2, 3.pdf": "1 2 3", "CCTP Lots n° 1 et n° 2.pdf": "1 2", "CCTP lots n°s 1 et 2.pdf": "1 2",
    "CCTP lot 1 et lot 2.pdf": "1 2", "CCTP lot 1 - lot 2.pdf": "1 2", "CCTP lot 1 GO - lot 2 Charpente.pdf": "1 2", "CCTP lot1et2.pdf": "1 2",
    "CCTP_Lots_1_et_2.pdf": "1 2", "CCTP_Lots_1_2_3.pdf": "1 2 3", "CCTP lots 1+2.pdf": "1 2", "CCTP lots 1-3-5.pdf": "1 3 5", "CCTP Lot 1-2-3.pdf": "1 2 3",
    "CCTP lots 5, 3 et 1.pdf": "5 3 1", "CCTP lots 1 et 2 - 2024.pdf": "1 2", "CCTP_lots_1_et_2_2024.pdf": "1 2", "CCTP lots 1 et 2 12 logements.pdf": "1 2",
    "CCTP lots 1 et 2 logements collectifs.pdf": "1 2", "CCTP LOTS 2 ET 3 A COMPLETER.pdf": "2 3", "Plan lots techniques 08 et 09 CHAUFFAGE.pdf": "8 9",
    "04 Lots 2 et 3 CCTP.pdf": "2 3", "CCTP lots 00 et 01.pdf": "0 1",
}
INTERVALLES = {
    "CCTP Lot 1 à 5.pdf": "1 2 3 4 5", "CCTP LOTS 1 A 5.pdf": "1 2 3 4 5", "CCTP lots 1à5.pdf": "1 2 3 4 5", "CCTP lots 1à 5.pdf": "1 2 3 4 5",
    "CCTP lots 01 au 04.pdf": "1 2 3 4", "CCTP du lot 1 au lot 3.pdf": "1 2 3", "CCTP lot n°1 à n°3.pdf": "1 2 3", "CCTP Lots 1 - 5.pdf": "1 2 3 4 5",
    "CCTP Lot 1-5.pdf": "1 2 3 4 5", "CCTP Lot 3-4 Menuiseries.pdf": "3 4", "CCTP Lot 3 - 4 Menuiseries.pdf": "3 4", "CCTP lots 1 à 3 et 5.pdf": "1 2 3 5",
    "CCTP lots 1 à 3, 5 et 7 à 9.pdf": "1 2 3 5 7 8 9", "CCTP lots 1-3, 5-7.pdf": "1 2 3 5 6 7", "CCTP lots 1 à 3 - 2024.pdf": "1 2 3",
    "CCTP Lots 1 a\u0300 3.pdf": "1 2 3",       # un nom venu d'un Mac
    "CCTP lots 5 à 1.pdf": "", "CCTP lots 1 à douze.pdf": "",       # plusieurs lots, on ne sait pas lesquels : pour tous
}
SOUS_LOTS = {"DPGF Lot 7.1 Plomberie.xlsx": "7a", "DPGF Lot 01a GO.xlsx": "1a", "DPGF Lot 01A GO.xlsx": "1a", "DPGF Lot 1.A.xlsx": "1a",
             "CCTP Lots 01a et 01b.pdf": "1a 1b", "CCTP lots 1a à 1c.pdf": "1a 1b 1c"}
LETTRES = {"CCTP Lot B.pdf": "2", "CCTP Lot N° B.pdf": "2", "CCTP Lots A et B.pdf": "1 2", "CCTP Lots A à D.pdf": "1 2 3 4", "CCTP lot A-B.pdf": "1 2",
           "AE LOT A à compléter.docx": "1", "AE LOT A COMPLETER.docx": "", "DPGF LOT A REMPLIR.xlsx": "", "CCTP LOT C.V.C.pdf": "", "CCTP LOT C V C.pdf": "",
           "AE LOT X.docx": "", "Lot N°.pdf": "", "Lot NORD.pdf": "", "CCTP lot a.pdf": "", "Lot A1.pdf": "", "LOT D'ESCALIER.pdf": "", "PLAN ILOT A.pdf": ""}
TOUS = ["CCTP tous lots.pdf", "CCTP tous les lots sauf lot 3.pdf", "CCTP hors lot 3.pdf", "DPGF lots.xlsx", "12 lots 2 tranches.pdf", "CCTP lot unique.pdf",
        "CCTP commun à tous les lots.pdf", "Règlement du lotissement.pdf", "CCTP Lot 123.pdf", "Lot 2024.pdf", ""]


@pytest.mark.parametrize("noms", [UN_SEUL, PLUSIEURS, INTERVALLES, SOUS_LOTS, LETTRES, dict.fromkeys(TOUS, "")],
                         ids=["un seul", "plusieurs", "intervalles", "sous-lots", "lettres", "tous"])
def test_les_lots_d_un_nom(noms):
    assert {nom: " ".join(lots_cites(nom)) for nom in noms} == noms


@pytest.mark.parametrize("noms, texte", [
    (["LOT 03 - FACADES"], "Lot 3"), (["Lot 4", "LOT 03 - FACADES"], "Lots 3 et 4"), (["lots 5 à 7", "Lot 1", "Lot 2"], "Lots 1, 2 et 5 à 7"),
    (["Lot B"], "Lot B"), (["LOT A - Gros œuvre", "LOT B"], "Lots A et B"), (["Lot 7.1", "Lot 7.2"], "Lots 7.1 et 7.2"), (["Lot 1a"], "Lot 1A"),
    (["Plans", "Tous lots"], ""), ([], "")])
def test_les_lots_se_disent_en_peu_de_mots(noms, texte):
    assert intitule(noms) == texte


def test_les_lots_dits_se_relisent():
    hasard = random.Random(44)
    for _ in range(500):
        lots = sorted(hasard.sample(range(1, 40), hasard.randint(1, 8)))
        nom = f"CCTP - {intitule(f'Lot {n:02}' for n in lots)}.pdf"
        assert lots_cites(nom) == [str(n) for n in lots], nom


def test_un_nom_hostile_ne_ralentit_pas():
    noms = [motif * 20_000 for motif in ("lot ", "lots 1 ", "lots 1, ", "lot 1-", "1-", "lots 1 à ", "sauf ", "12-", " " * 5, "lot n°", "lots 1a")]
    debut = time.perf_counter()
    for nom in noms:
        lots_cites(nom)
    assert time.perf_counter() - debut < 1


# ─── La pièce de plusieurs lots : lue pour chacun, et pour eux seuls ─────────

def _doc(nom, type_="cctp", texte="Prescriptions inventées."):
    return SimpleNamespace(id=nom, file_name=nom, type=type_, extracted_text=texte, file_url=f"/uploads/{nom}", is_user_completed=False,
                           related_lots=assign_document_lots(nom, type_), created_at=None)


NOMS_DES_LOTS = {f"lot{n}": f"Lot {n}" for n in range(1, 6)}


def test_un_cctp_de_trois_lots_se_lit_pour_eux_seuls():
    docs = [_doc("CCTP lots 1 à 3.pdf"), _doc("CCTP Lots 4 et 5.pdf")]
    lus = {lot: analysis._build_lot_spec(docs, lot, NOMS_DES_LOTS)["pass2_text"].count("lots 1 à 3") for lot in NOMS_DES_LOTS}
    assert lus == {"lot1": 1, "lot2": 1, "lot3": 1, "lot4": 0, "lot5": 0}


def test_un_cctp_qui_cite_tous_les_lots_reste_dans_la_partie_commune():
    """Envoyée une fois et relue en cache d'un lot à l'autre : lot par lot, elle coûterait cinq fois son prix."""
    docs = [_doc("CCTP lots 1 à 5.pdf"), _doc("CCTP lot 2.pdf", texte="Du lot 2.")]
    specs = [analysis._build_lot_spec(docs, lot, NOMS_DES_LOTS) for lot in NOMS_DES_LOTS]
    assert {spec["pass2_commun"] for spec in specs} == {"=== CCTP — CCTP lots 1 à 5.pdf ===\nPrescriptions inventées."}
    assert [bool(spec["pass2_text"]) for spec in specs] == [False, True, False, False, False]
    assert concerne_tous_les_lots(["1a", "2"], ["lot1a", "lot2"]) and concerne_tous_les_lots(["1", "2"], ["lot1a", "lot1b", "lot2"])
    assert not concerne_tous_les_lots(["1", "2"], ["lot1", "lot2", "lot3"]) and not concerne_tous_les_lots(["1", "2"], [])


@pytest.mark.parametrize("type_", [TYPE_AE, TYPE_CCP])
def test_les_clauses_administratives_de_plusieurs_lots_se_lisent_avec_celles_de_tous(type_):
    """La passe d'un lot ne relève que le technique : un délai ou une pénalité s'y perdrait."""
    de_deux, d_un_seul = _doc("Clauses lots 1 et 2.pdf", type_), _doc("Clauses lot 1.pdf", type_)
    assert (de_deux.related_lots, pour_tous_les_lots(de_deux), pour_tous_les_lots(d_un_seul)) == (["1", "2"], True, False)
    assert pour_un_lot(d_un_seul) and pour_un_lot(de_deux) is (type_ == TYPE_CCP)


ENTETE = ["Désignation", "Unité", "Quantité", "Prix unitaire"]


def test_un_classeur_de_plusieurs_lots_ne_donne_a_chacun_que_ses_ouvrages(tmp_path):
    """Son nom cite les lots : tous ses onglets partaient avec chacun."""
    classeur = _xlsx({f"Lot {n}": [ENTETE, [f"Ouvrage du lot {n}", "u", n, None]] for n in (4, 5, 6)})
    texte = _liste(tmp_path, "DPGF lots 4 à 6.xlsx", classeur, type_=TYPE_DPGF, lots=("4", "5", "6"))
    assert "Ouvrage du lot 5\tu\t5" in texte and "du lot 4" not in texte and "du lot 6" not in texte


def test_un_classeur_dont_les_onglets_ne_disent_pas_leur_lot_se_donne_a_ceux_de_son_nom(tmp_path):
    classeur = _xlsx({"DPGF": [ENTETE, ["Bardage", "m2", 40, None]], "Lot 4": [ENTETE, ["Charpente", "m3", 6, None]]})
    texte = _liste(tmp_path, "DPGF lots 4 et 5.xlsx", classeur, type_=TYPE_DPGF, lots=("4", "5"))
    assert "Bardage\tm2\t40" in texte and "Charpente" not in texte
    assert _liste(tmp_path, "DPGF.xlsx", classeur, type_=TYPE_DPGF) == "", "commun à tous : rien ne dit que ces ouvrages sont du lot 5"
    melange = _xlsx({"DPGF": [["LOT 4 - CHARPENTE"], ["LOT 5 - FAÇADES"], ENTETE, ["Bardage", "m2", 40, None]]})
    assert "Bardage" in _liste(tmp_path, "DPGF lots 4 et 5.xlsx", melange, type_=TYPE_DPGF, lots=("4", "5"), libelle="Lot 05")


def test_un_tableau_de_plusieurs_lots_est_a_remplir_pour_chacun():
    trois = ("DPGF lots 1 à 3.xlsx", assign_document_lots("DPGF lots 1 à 3.xlsx", TYPE_DPGF))
    assert [(lot, trame) for lot, _, trame in _plan(trois, lot=None, lots=())] == [(f"lot{n}", trois[0]) for n in (1, 2, 3)]
    assert _plan(trois, demande=False, lot="lot4", lots=("lot4",)) == []
    d_un = ("DPGF lot 1.xlsx", ["1"])
    assert [lot for lot, _, _ in _plan(d_un, lot=None, lots=(), lots_du_rc=("lot1a", "lot1b"))] == ["lot1a", "lot1b"], "le règlement n'a pas de lot 1"


@pytest.mark.parametrize("nom,exclus", [
    ("B03 Contrat Tout lot sauf 4 et 6.doc", ["4", "6"]), ("CCTP commun hors lot 02.pdf", ["2"]), ("AE tous lots sauf lots 1, 3 et 5.docx", ["1", "3", "5"]),
    ("Contrat tous les lots excepté les lots 2 à 4.doc", ["2", "3", "4"]),
    ("DPGF tous lots sauf VRD.xlsx", []), ("CCTP hors site 2.pdf", []), ("CCTP Lot 3 hors d'eau 4.pdf", []), ("CCTP Lot 2 hors 3 classes.pdf", []), ("Lots 4 et 6.pdf", []),
])
def test_les_lots_qu_un_nom_exclut(nom, exclus):
    assert lots_exclus(nom) == exclus and (not exclus or lots_cites(nom) == [])


# ─── Les lots du dossier, quand seuls les noms les disent ────────────────────

def test_les_noms_des_fichiers_disent_tous_les_lots():
    noms = ["CCTP lots 1 à 3.pdf", "CCTP Lot 04 et 05.pdf", "CCTP lot 1a.pdf", "CCTP lot 00.pdf", "Plan ilot 7.pdf"]
    trouves = LD.detect_all_lots([SimpleNamespace(file_name=nom, type="cctp", file_url=None, extracted_text="") for nom in noms], None)
    assert [(lot["id"], lot["nom"]) for lot in trouves] == [
        ("lot1", "Lot 1"), ("lot1a", "Lot 1a"), ("lot2", "Lot 2"), ("lot3", "Lot 3"), ("lot4", "Lot 4"), ("lot5", "Lot 5")]


def test_un_sous_lot_est_le_meme_dans_le_reglement_et_dans_un_nom():
    """« Lot 1A » et « lot 1a » faisaient deux lots."""
    rc = "REGLEMENT DE LA CONSULTATION\nLot 1A : Gros œuvre\nLot 1B : Charpente\n"
    trouves = LD.detect_all_lots([SimpleNamespace(file_name="RC.pdf", type="rc", file_url=None, extracted_text=rc),
                                  SimpleNamespace(file_name="CCTP lot 1a.pdf", type="cctp", file_url=None, extracted_text="")], None)
    assert [(lot["id"], lot["nom"]) for lot in trouves] == [("lot1a", "Lot 1A — Gros œuvre"), ("lot1b", "Lot 1B — Charpente")]
