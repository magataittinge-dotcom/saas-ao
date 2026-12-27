"""« Macro-lot 02 Fluide : 2a - CVC », puis « 2b – CFO-CFA » à la ligne : un seul lot, en deux parties qui ont chacune leur cahier et leur
tableau de prix. Le lot se nommait « Fluide: 2a - CVC », et les tableaux de ses deux parties passaient pour ceux de tous les lots.
Textes inventés, de même forme qu'un vrai règlement."""
import time
from types import SimpleNamespace

import pytest

from services.document_tagger import get_documents_for_lot, lots_de_la_piece
from services.lot_detector import detect_all_lots
from services.lots_cites import lot_du_titre, lots_cites
from tests.test_noms_des_lots import noms

ANNONCE = "La consultation fait l’objet de plusieurs lots comme décrits ci-dessous.\n- Lot 01 – Corps d’états architecturaux\n"
FLUIDE = "- Macro-lot 02 Fluide: 2a - CVC\n 2b – CFO-CFA\n4. VARIANTES\n2c. Sans objet ici\n"


@pytest.mark.parametrize("ecrit, nom", [
    (FLUIDE, "Lot 02 — Fluide (2a CVC, 2b CFO-CFA)"),
    ("Lot 02 : Fluides\n• 2a : Chauffage\n• 2b : Plomberie\n• 2c : Électricité\nArticle 4\n", "Lot 02 — Fluides (2a Chauffage, 2b Plomberie, 2c Électricité)"),
    ("Lot 02 : 02a Chauffage\n02b Plomberie\n", "Lot 02 — 2a Chauffage, 2b Plomberie"),
    # Tout sur sa ligne, une seule partie, ou des numéros d'autre chose : le nom reste celui que l'acheteur écrit
    ("Lot 02 : Fluide: 2a - CVC / 2b - CFO\n3 – Autres\n", "Lot 02 — Fluide: 2a - CVC / 2b - CFO"),
    ("Lot 02 : Fluide: 2a - CVC\n2c - CFO\n", "Lot 02 — Fluide: 2a - CVC"),
    ("Lot 02 : Fluides\n2b - Plomberie\n2c - Électricité\n", "Lot 02 — Fluides"),
    ("Lot 02 : Fluides\n3a - Variantes\n3b - Options\n", "Lot 02 — Fluides"),
], ids=["macro-lot", "trois-parties", "sans-nom", "une-ligne", "suite-rompue", "sans-a", "autre-numero"])
def test_le_lot_dit_toutes_ses_parties(ecrit, nom):
    assert noms(ANNONCE + ecrit) == ["Lot 01 — Corps d’états architecturaux", nom]


@pytest.mark.parametrize("ecrit, lots", [
    ("CDPGF_Macrolot Fluide_2a_CVC.xlsx", ["2a"]), ("CCTP_Macrolot Fluide 2b-CFO-CFA_indC.pdf", ["2b"]), ("MACRO-LOT FLUIDE 02a CVC", ["2a"]),
    ("macrolot n°3 Clos couvert.pdf", ["3"]), ("Macro-lot 02 Fluide: 2a - CVC", ["2"]), ("Macro lots 1 et 2.pdf", ["1", "2"]),
    ("Macro-lot second œuvre 4.pdf", ["4"]), ("Macro-lot technique 12 logements.pdf", []), ("Macro-lot technique.pdf", []), ("Lot technique 4.pdf", []),
])
def test_le_numero_d_un_macro_lot_vient_parfois_apres_son_nom(ecrit, lots):
    assert lots_cites(ecrit) == lots


def test_le_titre_d_une_piece_dit_sa_partie():
    assert lot_du_titre("Valfleury\nDCE – CCTP Lot02b CFO-CFA\nTitre du document DCE – CCTP lot02-b CFO-CFA") == "2b"
    assert lot_du_titre("Valfleury\nMACRO-LOT FLUIDE 02a CVC\nDésignation") == "2a"
    assert lot_du_titre("CCTP Lot 1 Cloisons\nLes percements sont au macro-lot 2") is None


def _piece(nom, type_, texte=""):
    return SimpleNamespace(file_name=nom, type=type_, extracted_text=texte, file_url="", related_lots=None, is_user_completed=False)


def _dossier(reglement):
    pieces = [_piece("RC.pdf", "rc", "RÈGLEMENT DE LA CONSULTATION\n" + reglement), _piece("CDPGF_Lot_1.xlsx", "dpgf_template"),
              _piece("CDPGF_Macrolot Fluide_2a_CVC.xlsx", "dpgf_template"), _piece("CDPGF_Macrolot Fluide_2b_CFO-CFA.xlsx", "dpgf_template"),
              _piece("CCTP_Macrolot Fluide 2b.pdf", "cctp", "DCE – CCTP Lot 2b CFO-CFA"), _piece("CCAP.pdf", "ccap", "Lot 2a : CVC\nLot 2b : CFO-CFA")]
    for piece in pieces:
        piece.related_lots = lots_de_la_piece(piece)
    return pieces, detect_all_lots(pieces)


def test_chaque_partie_va_avec_son_lot_et_n_en_fait_pas_un():
    pieces, lots = _dossier(ANNONCE + FLUIDE)
    assert [lot["id"] for lot in lots] == ["lot1", "lot2"]
    tableaux = {lot: [p.file_name for p in get_documents_for_lot(pieces, lot, ["lot1", "lot2"]) if p.type == "dpgf_template"] for lot in ("lot1", "lot2")}
    assert tableaux == {"lot1": ["CDPGF_Lot_1.xlsx"], "lot2": ["CDPGF_Macrolot Fluide_2a_CVC.xlsx", "CDPGF_Macrolot Fluide_2b_CFO-CFA.xlsx"]}


def test_des_sous_lots_que_le_reglement_definit_restent_des_lots():
    _pieces, lots = _dossier(ANNONCE + "- Lot 2a – CVC\n- Lot 2b – CFO-CFA\n")
    assert [lot["id"] for lot in lots] == ["lot1", "lot2a", "lot2b"]
    _pieces, lots = _dossier(ANNONCE + "- Lot 2 – Fluides\n- Lot 2a – CVC\n- Lot 2b – CFO-CFA\n")          # et son lot 2 à côté : tous les siens
    assert [lot["id"] for lot in lots] == ["lot1", "lot2", "lot2a", "lot2b"]


def test_un_nom_hostile_se_lit_vite():
    debut = time.perf_counter()
    for motif in ("macro lot ", "macrolot fluide ", "macro-lot a", "lot 2 : 2a "):
        lots_cites(motif * 50_000)
        noms(motif * 20_000)
    assert time.perf_counter() - debut < 5
