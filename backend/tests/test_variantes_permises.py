"""Les variantes permises à un lot, refusées à un autre (``services/variantes_permises.py``). Textes inventés."""
from types import SimpleNamespace

import pytest

from models.project import Project, ProjectDocument
from services import variantes_permises as vp
from services.critical_fields import build_critical_fields
from services.critical_fields_pages import _REQUIS, termes_du_fait

PAR_LOT = ("2.3 – Variantes autorisées\nLes variantes suivantes sont autorisées pour le lot 1 :\n- Structures de chaussée\n- Bordures en granit.\n"
           "Aucune variante n’est autorisée pour le lot 2 et le lot 3.\n2.4 - Variantes exigées\nSans objet.\n")


def _piece(texte, type_="rc"):
    return SimpleNamespace(id="1", type=type_, file_name="RC.pdf", extracted_text=texte, related_lots=None, file_url="", uploaded_at=None)


def _lots(texte, type_="rc"):
    champ, _ = vp.du_dossier([_piece(texte, type_)])
    return champ and {lot: lu["autorisees"] for lot, lu in champ["lots"].items()}


def test_ce_que_le_reglement_dit_a_chaque_lot():
    champ, source = vp.du_dossier([_piece(PAR_LOT)])
    assert champ["lots"] == {"lot1": {"autorisees": True, "sur": ["Structures de chaussée", "Bordures en granit"]},
                             "lot2": {"autorisees": False, "sur": []}, "lot3": {"autorisees": False, "sur": []}}
    assert source == {"document": "RC.pdf", "page": None, "excerpt": "Les variantes suivantes sont autorisées pour le lot 1 :"}


@pytest.mark.parametrize("texte, lots", [
    ("Les variantes sont interdites pour les lots 2 et 3.", {"lot2": False, "lot3": False}),
    ("Les variantes ne sont pas admises pour le lot n° 4.", {"lot4": False}),
    ("Lot 2 : les variantes sont acceptées.", {"lot2": True}),
    ("Les variantes sont autorisées.", None), ("Pour tous les lots, les variantes sont autorisées ; voir le lot 1.", None),
    ("Les variantes sont autorisées, sauf pour le lot 3.", None),
    ("Les variantes sont autorisées pour le lot 1 mais pas pour le lot 2.", None),                    # un oui et un non : dans le doute, rien
    ("Les variantes sont autorisées pour le lot 1.\nLes variantes sont interdites pour le lot 1.", None),
    ("La variante du lot 2 n'est pas décrite au CCTP.", None), ("Variantes exigées pour le lot 2 : autorisées", None),
])
def test_dans_le_doute_rien(texte, lots):
    assert _lots(texte) == lots


def test_seul_le_reglement_le_dit():
    assert _lots(PAR_LOT, "cctp") is None and _lots("") is None


def test_un_additif_qui_en_parle_l_emporte():
    champs = build_critical_fields({}, [], [_piece(PAR_LOT)])
    assert champs["variantes"]["value"]["lots"]["lot2"]["autorisees"] is False
    assert termes_du_fait("variantes", champs["variantes"]["value"]) and "variante" in _REQUIS["variantes"]
    infos = {"variantes_autorisees": False, "additifs": {"variantes_autorisees": {"avant": True, "source": {"document": "Additif.pdf", "page": None, "excerpt": "x"}}}}
    assert build_critical_fields(infos, [], [_piece(PAR_LOT)])["variantes"]["value"] is None


@pytest.mark.parametrize("lot, value", [
    ("lot1", {"autorisees": True, "sur": ["Structures de chaussée", "Bordures en granit"]}), ("lot3", {"autorisees": False, "sur": []}), ("lot4", None), (None, None)])
def test_l_ecran_recoit_ce_qui_vaut_pour_le_lot_ouvert(db_session, test_org, lot, value):
    from routers.analysis import _champs_critiques_lus
    projet = Project(id="ao-var", organization_id=test_org.id, name="AO", selected_lot=lot, lots_detectes=[{"id": f"lot{n}", "nom": f"Lot {n}"} for n in (1, 2, 3, 4)])
    db_session.add(projet)
    db_session.add(ProjectDocument(id="rc-var", project_id=projet.id, type="rc", file_url="x", file_name="RC.pdf", extracted_text=PAR_LOT))
    db_session.commit()
    assert _champs_critiques_lus(db_session, projet)["variantes"]["value"] == value
