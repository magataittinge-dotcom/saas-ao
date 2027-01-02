"""« E03_CCTP_Ravalement.pdf », « DPGF 05 - Peinture.xlsx » : la pièce d'un seul lot, sans le mot « lot » (`services/pieces_numerotees.py`).

Tribunal, dentisterie, musée : dix cahiers des charges lus pour un lot, neuf tableaux de prix demandés à l'entreprise. Noms inventés, de même
forme."""
import re
from types import SimpleNamespace as N

import pytest

import routers.projects as projects_mod
from models.project import ProjectDocument
from services.document_tagger import get_documents_for_lot, lots_de_la_piece
from services.pieces_numerotees import attacher, dans_sa_serie
from tests.test_depot_pieces_separees import PID, _ao, _piece

LOTS = [{"id": f"lot{i}", "nom": f"Lot {i:02d} — {nom}"} for i, nom in enumerate(
    ["VRD – GROS-ŒUVRE", "PAYSAGE", "RAVALEMENT DE FAÇADE & CHANVRE", "CHARPENTE BOIS – COUVERTURE", "MENUISERIES EXTÉRIEURES", "FLUIDES",
     "PEINTURE"], start=1)]
CAHIERS = ["E00_TJ_CCTC.pdf", "E01_TJ_CCTP_VRD - GO.pdf", "E02_TJ_CCTP_Paysage.pdf", "E03_TJ_CCTP_RavalementFacade-Chanvre.pdf",
           "E04_TJ_CCTP_Charpente-Couverture.pdf", "E05_TJ_CCTP_M ext.pdf", "E06_TJ_CCTP_Fluide.pdf"]
TABLEAUX = ["DPGF 01 - V.R.D.xlsx", "DPGF 03 - RAVALEMENT.xlsx", "DPGF 03 - RAVALEMENT.pdf", "DPGF 05 - MEXT.xlsx"]


def _p(nom, type_=None, texte="", lots=("all",)):
    return N(id=nom, file_name=nom, type=type_ or ("cctp" if "CCT" in nom else "dpgf_template"), extracted_text=texte, related_lots=list(lots))


def _attaches(noms, lots=LOTS, **k):
    return attacher([_p(nom, **k) for nom in noms], lots)


def test_les_cahiers_et_les_tableaux_vont_a_leur_lot_le_cahier_commun_reste_a_tous():
    assert _attaches([*CAHIERS, *TABLEAUX]) == {
        CAHIERS[1]: ["1"], CAHIERS[2]: ["2"], CAHIERS[3]: ["3"], CAHIERS[4]: ["4"], CAHIERS[5]: ["5"], CAHIERS[6]: ["6"],
        TABLEAUX[0]: ["1"], TABLEAUX[1]: ["3"], TABLEAUX[2]: ["3"], TABLEAUX[3]: ["5"]}


def test_le_numero_suit_le_type_au_milieu_du_nom():
    noms = ["06.2 PL-MM_PRO-MEXT_DPGF01VRD.xlsx", "07.2 PL-MM_PRO-MEXT_DPGF02PAYS.xlsx", "08.2 PL-MM_PRO-MEXT_DPGF07PEINT.xlsx", "04. PL-MM_CCTP00.pdf"]
    assert _attaches(noms) == {noms[0]: ["1"], noms[1]: ["2"], noms[2]: ["7"]}


def test_le_nom_de_l_operation_devant_le_numero_ne_le_cache_pas():
    noms = ["BEFFROI_CB_1 VRD.pdf", "BEFFROI_CB_2-PAYSAGE.pdf", "BEFFROI_CB_6 CVC.xlsx", "BEFFROI_CB_7 PEINT.pdf"]
    engagement = _p("1_TVX_AE VALANT CCAP.pdf", "acte_engagement_template")        # la première pièce, pas celle du lot 1
    assert attacher([*map(_p, noms), engagement], LOTS) == {noms[0]: ["1"], noms[1]: ["2"], noms[2]: ["6"], noms[3]: ["7"]}
    assert _attaches([*noms, "Cadre du BEFFROI.xlsx"]) == {} == _attaches(noms[:2])           # un nom d'une autre forme, ou deux noms : rien ne le dit


@pytest.mark.parametrize("noms, attendus", [
    (["CCTP - Lot n°01 VRD.pdf", "25022_PRO_ELE_CCTP_DescriptifLotFluides.pdf"], {1: ["6"]}),
    (["CCTP Lot Charpente.pdf"], {0: ["4"]}),
    (["CCTP Peinture.pdf", "CCTP Paysage.pdf", "CCTP commun.pdf"], {0: ["7"], 1: ["2"]}),
    (["CCTP Peinture.pdf"], {}),                                                 # sans le mot « lot », un seul ne suffit pas
    (["CCTP Lot Peinture - Paysage.pdf"], {}),                                   # deux lots
    (["CCTP Lot Menuiseries intérieures.pdf"], {}),                              # un mot que l'intitulé n'a pas
    (["CCTP - Lot n°06 Fluides.pdf", "CCTP Lot Fluides.pdf"], {}),               # il a déjà le sien
    (["Plan lot Peinture.pdf"], {})])
def test_l_intitule_du_lot_sans_son_numero(noms, attendus):
    """Les cahiers de l'électricité et du chauffage, seuls sans numéro, étaient lus pour les treize autres lots."""
    pieces = [_p(nom, "plan" if nom.startswith("Plan") else None, lots=lots_de_la_piece(_p(nom))) for nom in noms]
    assert attacher(pieces, LOTS) == {noms[i]: lots for i, lots in attendus.items()}
    for i, lots in attendus.items():
        assert dans_sa_serie(pieces[i], [p for p in pieces if p is not pieces[i]], LOTS) == lots


@pytest.mark.parametrize("noms", [
    ["1_RC.pdf", "3_CCTP.pdf", "4_DPGF.xlsx"],                                                  # la troisième pièce, pas le lot 3
    ["02_CCTP_Rénovation peinture.pdf"],                                                        # seule de sa série : rien à recouper
    ["01_CCTP_Peinture.pdf", "02_CCTP_Paysage.pdf", "03_CCTP_Ravalement.pdf"],                   # le 01 est la peinture : un autre ordre
    ["01_CCTP_VRD-Charpente-Peinture.pdf", "02_CCTP_Paysage.pdf"],                              # plusieurs lots dans la même pièce
    ["CCTP 26 012.pdf", "CCTP 05 12 2026.pdf"],
    ["194_95_2026_CCTP.pdf"],
    ["CCTP 01 Notice.pdf", "CCTP 02 Détails.pdf", "CCTP 03 Coupes.pdf"],                         # aucun mot ne le confirme
])
def test_au_moindre_doute_la_piece_reste_a_tous(noms):
    assert _attaches(noms) == {}


def test_le_nom_de_l_operation_repete_partout_ne_dit_rien():
    noms = [f"DPGF 0{i}_Peinture école_{m}.xlsx" for i, m in ((1, "VRD"), (2, "Paysage"), (4, "Charpente"))]
    assert set(_attaches(noms)) == set(noms)


def test_un_nom_qui_dit_son_lot_ou_un_titre_passent_devant():
    dit, titre = _p("DPGF 02 - Lot 6.xlsx"), _p("E02_CCTP_X.pdf", texte="Tribunal\nLOT 02 PAYSAGE\nCahier des clauses techniques")
    voisins = [_p(CAHIERS[3]), _p(CAHIERS[4])]
    assert attacher([dit, titre, *voisins], LOTS) == {dit.id: ["6"], titre.id: ["2"], CAHIERS[3]: ["3"], CAHIERS[4]: ["4"]}
    # le titre du 02 dit un autre lot : les numéros de cette série ne sont pas ceux des lots
    assert attacher([_p("E02_CCTP_X.pdf", texte="Tribunal\nLOT 06 FLUIDES\nCahier"), *voisins], LOTS) == {"E02_CCTP_X.pdf": ["6"]}


def test_un_dossier_sans_lots_ou_d_un_seul_ne_change_rien():
    assert _attaches(CAHIERS, lots=None) == _attaches(CAHIERS, lots=[]) == _attaches(CAHIERS, lots=LOTS[:1]) == {}


def test_les_etiquettes_d_une_recherche_passee_tombent():
    assert attacher([_p(CAHIERS[1], lots=["1"])], []) == {CAHIERS[1]: ["all"]}


def test_une_piece_arrivee_apres_rejoint_sa_serie():
    voisines = [_p(nom, lots=[str(i)]) for i, nom in enumerate(CAHIERS) if i]
    assert dans_sa_serie(_p("E07_TJ_CCTP_Peint.pdf"), voisines, LOTS) == ["7"]
    assert dans_sa_serie(_p("E07_TJ_CCTP_Peint.pdf"), [], LOTS) == ["all"]
    assert dans_sa_serie(_p("RC.pdf", type_="rc"), voisines, LOTS) == ["all"]


# ── Dans l'AO ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _dossier(db, org_id, **valeurs):
    _ao(db, org_id, **valeurs)
    for i, nom in enumerate([*CAHIERS, *TABLEAUX]):
        _piece(db, f"p{i}", "Cahier des clauses", "cctp" if "CCT" in nom else "dpgf_template", nom, related_lots=["all"])


def _lots_en_base(db):
    db.expire_all()
    return {p.file_name: p.related_lots for p in db.query(ProjectDocument).filter(ProjectDocument.project_id == PID)}


def test_la_recherche_des_lots_range_les_pieces(db_session, test_org):
    _dossier(db_session, test_org.id)
    docs = [{"id": p.id, "type": p.type, "file_name": p.file_name, "file_url": None, "extracted_text": p.extracted_text, "related_lots": p.related_lots}
            for p in db_session.query(ProjectDocument).filter(ProjectDocument.project_id == PID)]
    db_session.commit()
    projects_mod._ranger_lots(PID, docs, lots_detectes=LOTS, lots_announced=7, lots_ecartes=None)
    lots = _lots_en_base(db_session)
    assert (lots[CAHIERS[0]], lots[CAHIERS[3]], lots[TABLEAUX[2]]) == (["all"], ["3"], ["3"])


def test_un_type_corrige_garde_la_piece_dans_son_lot(client, db_session, test_org):
    _dossier(db_session, test_org.id, lots_detectes=LOTS)
    for i in range(1, 7):
        db_session.get(ProjectDocument, f"p{i}").related_lots = [str(i)]
    autre = db_session.get(ProjectDocument, "p3")
    autre.type, autre.related_lots = "notice", ["all"]
    db_session.commit()
    r = client.patch(f"/api/projects/{PID}/documents/p3", json={"type": "cctp"})
    assert r.status_code == 200, r.text
    assert _lots_en_base(db_session)[CAHIERS[3]] == ["3"]


def test_la_nouvelle_version_d_une_piece_garde_le_lot_de_l_ancienne(client, db_session, test_org):
    _dossier(db_session, test_org.id, lots_detectes=LOTS)
    db_session.get(ProjectDocument, "p8").related_lots = ["3"]
    _piece(db_session, "v2", "Cahier", "dpgf_template", "DPGF ravalement V2.xlsx", related_lots=["all"])
    r = client.post(f"/api/projects/{PID}/documents/remplacer", json={"remplacements": [{"ancienne": "p8", "nouvelle": "v2"}]})
    assert r.status_code == 204, r.text
    db_session.expire_all()
    assert db_session.get(ProjectDocument, "v2").related_lots == ["3"]


CADRES = ["CMT-Lot 01.docx", "CMT-Lot 02-10.docx", "CMT-Lot 03-05-07-08-12-17.docx", "CMT-Lot 04.docx", "CMT-Lot 06-09-13-15.docx", "CMT-Lot 11.docx",
          "CMT-Lot 14-16.docx", "CMT-Lot 18.docx"]


def test_un_tiret_entre_deux_lots_quand_ceux_du_milieu_ont_leur_piece():
    """Le lot 5 recevait deux cadres de mémoire : le sien, et celui des lots 2 et 10."""
    lots = [{"id": f"lot{i}", "nom": f"Lot {i} — Métier"} for i in range(1, 19)]
    lus = _attaches(CADRES, lots, type_="cadre_reponse")
    assert (lus[CADRES[1]], lus[CADRES[6]]) == (["2", "10"], ["14", "16"])
    assert [nom for nom in CADRES if "5" in lus[nom]] == [CADRES[2]]
    voisines = [_p(nom, "cadre_reponse") for nom in CADRES]
    assert dans_sa_serie(_p(CADRES[1], "cadre_reponse", lots=[str(n) for n in range(2, 11)]), voisines, lots) == ["2", "10"]      # retypée ensuite


@pytest.mark.parametrize("nom, type_, voisines, lots", [
    ("CMT-Lot 02-04.docx", "cadre_reponse", ["CMT-Lot 01.docx"], ["2", "3", "4"]),                                # le lot 3 n'a que celui-là
    ("CMT-Lots 2-4.docx", "cadre_reponse", ["CMT-Lot 03.docx"], ["2", "3", "4"]),                                 # « Lots 2-4 » : de 2 à 4
    ("CMT-Lot 02-05.docx", "cadre_reponse", ["CMT-Lot 03.docx"], ["2", "3", "4", "5"]),                           # le lot 4 resterait sans rien
    ("CCTP Lot 2-4.pdf", "cctp", ["CCTP Lot 3.pdf"], ["2", "3", "4"]),                                            # un cahier de trop, jamais un oublié
], ids=["sans-voisine", "pluriel", "un-lot-sans-piece", "cahier"])
def test_dans_le_doute_le_tiret_reste_un_intervalle(nom, type_, voisines, lots):
    assert _attaches([nom, *voisines], type_=type_)[nom] == lots


# ── « Lot 00 – Désamiantage » ─────────────────────────────────────────────────

AVEC_LE_ZERO = [{"id": "lot0", "nom": "Lot 00 — Désamiantage"}, *LOTS]
CAHIERS_00 = ["CCTP LOT 00 DESAMIANTAGE_2026.pdf", "CCTP_LOT 02 PAYSAGE.pdf", "CCTP_LOT COMMUNS TCE.pdf", "CCTP lot 00 Prescriptions communes.pdf"]


def test_le_cahier_du_lot_00_ne_va_qu_a_lui_quand_le_reglement_en_fait_un_lot():
    """Mairie : lot 00, désamiantage. Son cahier des charges était lu pour les dix lots."""
    pieces = [_p(nom, lots=lots_de_la_piece(_p(nom))) for nom in CAHIERS_00]
    assert attacher(pieces, AVEC_LE_ZERO) == {CAHIERS_00[0]: ["lot0"]}
    pieces[0].related_lots = ["lot0"]
    lots = [lot["id"] for lot in AVEC_LE_ZERO]
    assert [p.id for p in get_documents_for_lot(pieces, "lot0", lots)] == [CAHIERS_00[0], *CAHIERS_00[2:]]
    assert [p.id for p in get_documents_for_lot(pieces, "lot2", lots)] == CAHIERS_00[1:]
    assert dans_sa_serie(_p("CCTP lot 0 Désamiantage V2.pdf"), pieces, AVEC_LE_ZERO) == ["lot0"]


def test_sans_lot_00_au_reglement_sa_piece_vaut_pour_tous():
    pieces = [_p(CAHIERS_00[0], lots=["lot0"])]
    assert attacher(pieces, LOTS) == {CAHIERS_00[0]: ["all"]}
    assert dans_sa_serie(_p(CAHIERS_00[0]), [], LOTS) == ["all"]


def test_le_cahier_00_reste_a_tous_quand_le_lot_00_se_traite_ailleurs():
    """Laboratoire : « 00 Désamiantage (hors présente consultation) », et un « CCTP lot 00 » qui porte les prescriptions communes."""
    lots = [{**lot, "hors_consultation": True} if lot["id"] == "lot0" else lot for lot in AVEC_LE_ZERO]
    assert attacher([_p("CCTP lot 00.pdf")], lots) == {}
    assert attacher([_p("CCTP lot 00.pdf")], AVEC_LE_ZERO) == {"CCTP lot 00.pdf": ["lot0"]}


# ─── « CCTP03-CB.pdf » : des noms trop courts pour dire le lot, une page de garde qui le dit ────────────────────

ABREGES = ["21-DCE-CCTP00.pdf", "21-DCE-CCTP01-GO.pdf", "21-DCE-CCTP03-RF.pdf", "21-DCE-CCTP05-MEX_ALU.pdf"]


def _garde(lot, *citations):
    return "\n".join(["MAITRISE D'OUVRAGE", "Commune inventée", f"CCTP LOT {lot}", "DCE", *citations])


def _abreges(*gardes):
    return [_p(nom, texte=_garde(lot, "Suivant CCT lot 00.", "Réservations par le lot 2, réseaux du lot 6.")) for nom, lot in zip(ABREGES, gardes)]


def test_la_page_de_garde_confirme_le_numero_du_nom():
    """Dix cahiers d'un dossier étaient lus pour chaque lot : « CB », « GO » ne disent pas l'intitulé, et chacun cite les autres lots."""
    assert attacher(_abreges("00", "01", "03", "05"), LOTS) == {ABREGES[1]: ["1"], ABREGES[2]: ["3"], ABREGES[3]: ["5"]}


def test_un_cahier_abrege_range_sous_un_autre_type_rejoint_son_lot_une_fois_corrige(client, db_session, test_org):
    _ao(db_session, test_org.id, lots_detectes=LOTS)
    for i, piece in enumerate(_abreges("00", "01", "03", "05")):
        _piece(db_session, f"a{i}", piece.extracted_text, "autre" if i == 2 else "cctp", piece.file_name, related_lots=["all"])
    assert client.patch(f"/api/projects/{PID}/documents/a2", json={"type": "cctp"}).status_code == 200
    assert _lots_en_base(db_session)[ABREGES[2]] == ["3"]


def test_une_page_de_garde_qui_ne_suit_pas_le_numero_ne_confirme_rien():
    assert attacher(_abreges("00", "02", "04", "06"), LOTS) == {}
    assert attacher([_p(nom, texte="Le lot 1 installe la base vie.") for nom in ABREGES], LOTS) == {}
    assert attacher([_p(nom, texte=f"CCTP\nLots {n} et 7") for n, nom in enumerate(ABREGES)], LOTS) == {}


# ─── Un contrat pour quelques lots, un autre pour le reste ────────────────────

CONTRATS = ("B03 Contrat Tout lot sauf 4 et 6.doc", "B04 Contrat Lot 4.doc", "B05 Contrat Lot 6.doc")


def test_chaque_lot_a_son_contrat():
    ccaps = [_p(nom, "ccap") for nom in CONTRATS]
    assert attacher(ccaps, LOTS) == {CONTRATS[0]: ["1", "2", "3", "5", "7"], CONTRATS[1]: ["4"], CONTRATS[2]: ["6"]}
    assert attacher([*ccaps, _p("CCAP commun.pdf", "ccap")], LOTS).keys() == set(CONTRATS), "un CCAP commun reste à tous"
    sauf_un_inconnu = "Contrat Tout lot sauf 4 et 12.doc"
    assert attacher([_p(sauf_un_inconnu, "ccap"), ccaps[1]], LOTS) == {CONTRATS[1]: ["4"]}, "pas de lot 12 : ce qu'il exclut n'est pas sûr"


@pytest.mark.parametrize("noms, lots", [
    (CONTRATS[1:], LOTS),                                                                       # les autres lots n'ont pas de contrat
    (["CCAP lot 4.pdf"], LOTS), (CONTRATS, []), (["CCAP lot 1.pdf"], LOTS[:1]),
])
def test_sans_un_ccap_pour_chaque_lot_ils_valent_pour_tous(noms, lots):
    assert attacher([_p(nom, "ccap") for nom in noms], lots) == {}
    assert attacher([_p(nom, "ccap", lots=["4"]) for nom in noms], lots) == {nom: ["all"] for nom in noms}


def test_une_piece_a_remplir_pour_tous_les_lots_sauf_un():
    nom = "AE tous lots sauf lot 4.docx"
    autres = ["1", "2", "3", "5", "6", "7"]
    assert attacher([_p(nom, "acte_engagement_template"), _p("AE lot 4.docx", "acte_engagement_template", lots=["4"])], LOTS) == {nom: autres}
    assert dans_sa_serie(_p(nom, "acte_engagement_template"), [], LOTS) == autres


_SALLE = [{"id": f"lot{i}", "nom": f"Lot {i:02d} — {nom}"} for i, nom in enumerate(
    ["GROS-OEUVRE", "PEINTURE - ITE", "MENUISERIES EXTERIEURES", "MENUISERIES INTERIEURES", "ELECTRICITE CFO CFA", "VENTILATION"], start=1)]
_PAGE = "\n\n\n"


def _titree(titre, *pages, nom="CCTP_03_Salle_DCE_A_261201.pdf", type_="cctp", ailleurs=None):
    pieces = [_p(nom, type_=type_, texte=_PAGE.join(["Bureau d’études\n" + titre + "\nRénovation d'une salle", *pages]))]
    return attacher(pieces, ailleurs or _SALLE).get(nom)


@pytest.mark.parametrize("titre,lot", [
    ("CCTP – Lot n° : VMC Plomberie", ["6"]), ("CCTP – Lot : Electricité courants forts et faibles", ["5"]), ("LOT N°  – VMC PLOMBERIE", ["6"]),
    ("LOT : COURANTS FAIBLES - CFA", ["5"]), ("Lot menuiseries extérieures", ["3"]), ("Lot Peinture", ["2"])])
def test_le_titre_dit_le_lot_par_son_intitule_le_numero_laisse_vide(titre, lot):
    """Deux cahiers « CCTP_03_… » (la phase 3 du projet) allaient à tous les lots : 177 000 signes de trop lus pour chacun."""
    assert _titree(titre) == lot
    assert _titree(titre, nom="DPGF_03_Salle_CVC_261201.xls", type_="dpgf_template") == lot


@pytest.mark.parametrize("titre", [
    "Lot menuiseries", "CCTP – Lot : Peinture et électricité", "CCTP – Lot : Automatisme", "Le lot électricité doit la mise à la terre des menuiseries",
    "LOT N°00 – Généralités électricité", "Cahier des charges de ventilation"])
def test_un_titre_qui_dit_deux_lots_ou_aucun_laisse_la_piece_a_tous(titre):
    assert _titree(titre) is None


def test_un_cahier_qui_titre_plusieurs_lots_reste_a_tous():
    assert _titree("Lot : Ventilation", "Lot : Peinture\nPréparation des supports") is None
    pied = [f"Article {i}\nCCTP – Lot : Ventilation / {i}" for i in range(12)]
    assert _titree("Prescriptions communes à toutes les entreprises.\n" * 40 + "Lot : Ventilation") is None, "un titre lu trop loin n'est pas celui de la pièce"
    assert _titree("CCTP – Lot : Ventilation", *pied, "Réservations à la charge du\nlot électricité pour les croisements de gaines") == ["6"]


def test_une_piece_titree_arrivee_apres_rejoint_son_lot():
    piece = _p("CCTP_03_Salle.pdf", texte="CCTP – Lot : Ventilation\nGénéralités")
    assert dans_sa_serie(piece, [], _SALLE) == ["6"]


# ── L'acheteur a décalé ses numéros ──

LOGEMENTS = [{"id": f"lot{i}", "nom": f"Lot {i:02d} — {nom}"} for i, nom in enumerate(
    ["Ravalement - ITE", "Étanchéité", "Cloisons sèches - isolation", "Peinture", "Électricité", "Plomberie – chauffage"], start=1)]
JUSTES = ("LOT 05_CCTP ELEC_ind2.pdf", "LOT 06_CCTP PLOMBERIE-VENTILATION_ind2.pdf")
DECALES = ("LOT04_DPGF ELEC.xlsx", "LOT05_DPGF CHAUFFAGE-VENTILATION-PLOMBERIE.xlsx")


def _numerotes(*noms, lots=LOGEMENTS):
    """Des pièces déjà rangées sous le numéro que porte leur nom."""
    return attacher([_p(nom, lots=[str(int(re.search(r"\d+", nom)[0]))]) for nom in noms], lots)


def test_un_tableau_de_prix_numerote_de_travers_va_au_lot_de_son_intitule():
    """Le chauffage arrivait chez l'électricien, et le peintre recevait l'électricité."""
    assert _numerotes(*JUSTES, *DECALES) == {DECALES[0]: ["5"], DECALES[1]: ["6"]}
    assert _numerotes(JUSTES[0], DECALES[0]) == {DECALES[0]: ["5"]}         # le cahier bien numéroté le confirme
    assert _numerotes(*DECALES) == {DECALES[0]: ["5"], DECALES[1]: ["6"]}   # deux tableaux, le même décalage


@pytest.mark.parametrize("noms", [
    DECALES[:1],                                                                            # seul : rien ne dit qui a raison
    ("LOT 03_CCTP Cloisons isolation.pdf", "LOT01_DPGF Isolation façade.xlsx"),             # le métier du lot 1, sous d'autres mots
    ("LOT 03_CCTP Cloisons isolation.pdf", "LOT04_DPGF Isolation peinture.xlsx"),           # un mot de son propre lot
    (*JUSTES, "LOT02_DPGF Électricité plomberie.xlsx"),                                     # deux autres lots s'y reconnaissent
    ("LOT 05_CCTP ELEC.pdf", "LOT04_DPGF ind2.xlsx"),                                       # aucun mot
    ("LOT04_DPGF ELEC.xlsx", "LOT02_DPGF Chauffage.xlsx"),                                  # deux écarts différents
])
def test_dans_le_doute_le_numero_reste_celui_du_nom(noms):
    assert _numerotes(*noms) == {}


CINEMA = [{"id": f"lot{i}", "nom": f"Lot {i:02d} — {nom}"} for i, nom in ((2, "Gros œuvre"), (3, "Peinture"), (13, "Sièges de cinéma"), (14, "Équipements CVC et électricité"))]


def _du_cinema(*pieces):
    return attacher([_p(nom, type_, lots=lots) for nom, type_, lots in pieces], CINEMA)


def test_le_nom_de_l_operation_n_est_pas_l_intitule_d_un_lot():
    """Le cahier du lot 14 et son tableau de prix passaient au lot 13, « Sièges de cinéma » : toutes les pièces s'appellent « Cinéma de… »."""
    cahier, prix = ("Cinéma de Port - CCTP - Lot n°14.pdf", "cctp", ["14"]), ("Cinéma de Port - DPGF - Lot n°14.xlsx", "dpgf_template", ["14"])
    assert _du_cinema(cahier, prix, ("Cinéma de Port - CCTP - Lot n°0 à 13.pdf", "cctp", ["all"])) == {}
    assert _du_cinema(cahier, prix, ("Cinéma de Port - DPGF - Lots n°2, 3 et 13.xlsx", "dpgf_template", ["2", "3", "13"])) == {}
    # un cahier par lot : trois lots au moins redisent le mot, ou le lot 13 a déjà le sien
    assert _du_cinema(cahier, *((f"Cinéma de Port - CCTP - Lot n°{n}.pdf", "cctp", [str(n)]) for n in (2, 13))) == {}
    assert _du_cinema(cahier, ("Cinéma de Port - CCTP - Lot n°13.pdf", "cctp", ["13"])) == {}


def test_un_tableau_arrive_apres_la_recherche_des_lots_rejoint_aussi_le_sien():
    voisines = [_p(JUSTES[0], lots=["5"]), _p(JUSTES[1], lots=["6"])]
    assert dans_sa_serie(_p(DECALES[0], lots=["4"]), voisines, LOGEMENTS) == ["5"]
    assert dans_sa_serie(_p("LOT04_DPGF Peinture.xlsx", lots=["4"]), voisines, LOGEMENTS) == ["4"]
