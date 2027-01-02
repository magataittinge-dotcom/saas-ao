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


_TABLEAU = ("2.3 - Variantes\nLes candidats peuvent présenter une offre comportant des variantes pour le(s) lot(s) suivant(s) :\nLot(s) Exigences minimales détaillées\n"
            "01 Variante autorisée sur le type de grave (GB3 remplacée par GB4) en \nrespectant le plan de nivellement, sous\n10 jours.\nUne seule variante autorisée par candidat.\n"
            "03a Revêtements équivalents\nLa réponse à la solution de base est obligatoire.\n2.4 - Développement durable\n05 Hors du tableau\n")


def test_le_tableau_des_lots_qui_ont_droit_a_une_variante():
    champ, source = vp.du_dossier([_piece(_TABLEAU)])
    assert champ == {"autres": False, "lots": {
        "lot1": {"autorisees": True, "sur": [], "base": True, "condition": "Variante autorisée sur le type de grave (GB3 remplacée par GB4) en respectant le plan de nivellement, sous "
                                                                          "10 jours. Une seule variante autorisée par candidat."},
        "lot3a": {"autorisees": True, "sur": [], "base": True, "condition": "Revêtements équivalents"}}}
    assert source["excerpt"] == "Les candidats peuvent présenter une offre comportant des variantes pour le(s) lot(s) suivant(s) :"
    assert vp.du_lot({"value": champ, "source": source}, "lot2")["value"] == {"autorisees": False, "sur": []}, "le lot 2 n'est pas dans la liste"
    assert vp.du_lot({"value": champ, "source": source}, None)["value"] is None
    assert vp.du_lot({"value": champ, "source": source}, "lot1")["value"]["base"] is True


RESERVEE = ("Variantes :\nLes variantes à l’initiative des candidats sont autorisées dans les conditions suivantes :\nVariante autorisée uniquement pour le lot n°2 "
            "« menuiseries extérieures » et dans la\nlimite de 3 variantes :\nVariante autorisée (lot n°2) Exigences à respecter\n"
            "L’entreprise peut proposer une variante concernant :\n- Les stores\n- Les volets\nSous réserve de respecter les exigences thermiques.\n")


def test_une_variante_reservee_a_un_lot_est_refusee_aux_autres():
    """« Les variantes sont autorisées », lu au lot 4 d'une relance où seul le lot 2 y avait droit : son offre aurait été irrégulière."""
    champ, source = vp.du_dossier([_piece(RESERVEE)])
    assert champ == {"lots": {"lot2": {"autorisees": True, "sur": ["Les stores", "Les volets"]}}, "autres": False}
    assert source["excerpt"] == "Variante autorisée uniquement pour le lot n°2 « menuiseries extérieures » et dans la limite de 3 variantes :"
    assert vp.du_lot({"value": champ, "source": source}, "lot4")["value"] == {"autorisees": False, "sur": []}


def test_autorisees_a_un_lot_et_rien_des_autres():
    """Salle de sports, janvier 2027 : le lot 2 lisait « Les variantes sont autorisées », d'après une phrase qui ne parle que du lot 1."""
    champ, source = vp.du_dossier([_piece("1.7. Variante entreprise\nLes variantes proposées par les entreprises répondant au lot 01 – Désamiantage, sont "
                                       "autorisées pour d’autres solutions que celles indiquées au CCTP.\n")])
    assert vp.du_lot({"value": champ, "source": source}, "lot2") == {"value": {"autorisees": None, "sur": [], "pour": ["1"]}, "source": source}
    assert vp.du_lot({"value": champ, "source": source}, "lot1")["value"]["autorisees"] is True
    assert vp.du_lot({"value": champ, "source": source}, None)["value"] is None


@pytest.mark.parametrize("texte, lots", [
    ("Les variantes sont autorisées uniquement pour les lots 2 et 5.", ["lot2", "lot5"]),
    ("Les variantes sont autorisées pour le lot 3 uniquement.", ["lot3"]),
    ("Les variantes ne sont admises que pour le lot n° 4.", ["lot4"]),
    ("Pour le lot 1 seulement, les candidats peuvent proposer des variantes : elles sont autorisées.", ["lot1"]),
    ("Les variantes sont autorisées uniquement pour le lot 2, sauf sur les stores.", None),
    ("Les variantes sont autorisées uniquement sur les matériaux du lot 2.", None),
    ("Lot 2 : une variante est admise uniquement sur les stores.", None),
    ("Les variantes ne sont pas autorisées, uniquement pour le lot 2.", None),
])
def test_seuls_ces_lots_ont_droit_a_une_variante(texte, lots):
    champ, _ = vp.du_dossier([_piece(texte)])
    assert (champ and champ.get("autres") is False and sorted(champ["lots"])) == lots


@pytest.mark.parametrize("texte", [
    "Aucune variante n'est permise, ni de variantes pour les lots suivants :\n01 Terrassements", "Des variantes pour les lots suivants :\n\nArticle 3\n04 Divers",
    "Des variantes pour le lot suivant : voir annexe\nSans numéro ici"])
def test_sans_tableau_lisible_rien(texte):
    assert _lots(texte) is None


def test_sans_phrase_sur_la_base_rien_ne_le_dit():
    champ, _ = vp.du_dossier([_piece("Des variantes pour les lots suivants :\n02 Menuiseries en bois\n")])
    assert champ["lots"] == {"lot2": {"autorisees": True, "sur": [], "condition": "Menuiseries en bois"}}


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


LES_DEUX = ("Prix Prix global forfaitaire\nVariante Sans\nPSE Sans\n3. CARACTERISTIQUES DE LA CONSULTATION :\n1. Procédure : adaptée.\n3. Variantes :\n"
            "Les variantes sont autorisées, sans obligation de répondre à la solution de base. Les conditions générales ne changent pas.\n")


def test_un_reglement_qui_les_refuse_puis_les_permet():
    """L'écran disait « pas autorisées », et la question n'était pas posée."""
    from services import points_eclaircir as pe
    champ, source = vp.du_dossier([_piece(LES_DEUX)])
    dits = ["Variante Sans", "Les variantes sont autorisées, sans obligation de répondre à la solution de base."]
    assert champ == {"contredit": dits} and source["document"] == "RC.pdf" and "variantes sont autorisées" in source["excerpt"]
    assert vp.du_lot({"value": champ, "source": source}, "lot2") == {"value": {"autorisees": None, "sur": [], "contredit": dits}, "source": source}
    lus = pe.faits_connus(None, {"variantes_autorisees": False})            # ce que l'analyse a lu ne la fait pas taire
    [question] = pe.normaliser(pe.du_texte([_piece(LES_DEUX)]), faits=lus)
    assert not pe.normaliser([{"question": "Les variantes sont-elles autorisées ?", "pourquoi": "", "extrait": "x"}], faits=lus)
    assert "« Variante Sans », puis « Les variantes sont autorisées, sans" in question["question"] and question["question"].endswith("si les variantes sont autorisées ?")
    assert pe.precedes([{"question": "Les variantes sont-elles admises ?", "pourquoi": "", "extrait": "x"}], [question]) == [question]


@pytest.mark.parametrize("refus", ["Les variantes ne sont pas autorisées.", "Aucune variante n’est admise.", "Les variantes libres sont interdites.", "Variantes : non autorisées"])
def test_les_mots_du_refus(refus):
    assert vp.du_dossier([_piece(LES_DEUX.replace("forfaitaire\nVariante Sans", f"forfaitaire.\n{refus}"))])[0]["contredit"][0] == refus


@pytest.mark.parametrize("texte", [
    LES_DEUX.replace("Variante Sans", "Variante Avec"), LES_DEUX.replace("Variante Sans", "Variante exigée : Sans"), LES_DEUX.replace("sont autorisées", "ne sont pas autorisées"),
    LES_DEUX.replace("sont autorisées, sans", "sont autorisées uniquement pour les ouvrages en bois, sans"), LES_DEUX.replace("Les variantes sont", "Les options sont"),
    "Les variantes ne sont pas autorisées.\nVariantes : Non\n", "Les variantes sont autorisées.\nAucune variante ne peut modifier le délai.\n"])
def test_un_reglement_d_accord_avec_lui_meme(texte):
    assert vp.du_dossier([_piece(texte)]) == (None, None)
