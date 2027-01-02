"""L'acte d'engagement et les tableaux de prix : une ligne par lot, un seul endroit où les déposer.

Le règlement les demande une fois pour tous les lots. La liste n'avait qu'une ligne : l'acte d'engagement du lot 2 effaçait celui du
lot 1. Et le tableau de prix se déposait à deux endroits qui s'ignoraient (écran Pièces, écran Export) : le dossier partait avec
deux tableaux, donc deux prix, ou l'Export le réclamait alors qu'il était déposé."""
import importlib.util
import io
import json
import threading
import zipfile
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.orm import make_transient, sessionmaker

import routers.candidature as candidature
from models.checklist_item import ChecklistItem
from models.compliance_item import ComplianceItem
from models.memoire import MemoireTechnique
from models.project import Project, ProjectDocument
from routers import relecture_memoire
from routers.projects import _detect_doc_type
from services.checklist_builder import generate_checklist_from_db
from services.checklist_typology import PIECES, ChecklistLine
from services.pieces_par_lot import TRAMES, decliner
from tests.test_controle_tableau_de_prix import FACADE
from tests.test_purge_ao_audit_9 import moteur  # noqa: F401 — clés étrangères contrôlées
from tests.test_tableurs_lecture import _xlsx

AO = "ao-lots"
AE, DPGF, BPU = "acte_engagement_template", "dpgf_template", "bpu_template"
LOTS = [{"id": "lot1", "nom": "Lot 01 : Gros œuvre"}, {"id": "lot2", "nom": "Lot 02 : Façades"}, {"id": "lot3", "nom": "Lot 03 : Peinture"}]


@pytest.fixture
def ao(client, db_session, test_org, tmp_path, monkeypatch):
    """Deux lots analysés sur trois, le premier ouvert. Le règlement demande l'acte d'engagement et la DPGF, sans dire le lot."""
    import routers.export
    import routers.projects
    import services.file_storage
    for module in (candidature, routers.export, routers.projects, services.file_storage):
        monkeypatch.setattr(module, "UPLOADS_ROOT", tmp_path)
    db_session.add(Project(id=AO, organization_id=test_org.id, name="AO", processing_status="ready", lots_detectes=LOTS,
                           selected_lot="lot1", selected_lot_name="Lot 01 : Gros œuvre", critical_fields={"lot1": {}, "lot2": {}},
                           lectures={"_commun": [], "lot1": [], "lot2": []}))
    db_session.flush()
    for rang, (id_, texte, categorie) in enumerate([
            ("dc1", "Compléter le formulaire DC1", "candidature"), ("ae", "Compléter l'acte d'engagement (AE)", "offre"),
            ("dpgf", "Remettre la DPGF complétée", "offre")]):
        db_session.add(ComplianceItem(id=id_, project_id=AO, exigence_text=texte, category=categorie, priority="obligatoire",
                                      status="non_couvert", lot="_commun", source_excerpt=f"5.{rang} {texte}"))
    _trames(db_session, ("AE.docx", AE, ["all"]), ("DPGF lot 1.xlsx", DPGF, ["1"]), ("DPGF lot 2.xlsx", DPGF, ["2"]))
    _refaire(db_session, test_org)
    return db_session


def _trames(db, *trames):
    for nom, type_, lots in trames:
        db.add(ProjectDocument(id=nom, project_id=AO, type=type_, file_name=nom, file_url=f"/uploads/{nom}", related_lots=lots,
                               extracted_text=""))
    db.commit()


def _refaire(db, org):
    generate_checklist_from_db(db, AO, org.id)
    db.expire_all()


def _liste(client) -> list[dict]:
    reponse = client.get(f"/api/projects/{AO}/checklist")
    assert reponse.status_code == 200, reponse.text
    return reponse.json()


def _lignes(client, type_) -> list[dict]:
    return [l for l in _liste(client) if l["document_type_required"] == type_]


def _ouvrir(client, lot):
    nom = next((l["nom"] for l in LOTS if l["id"] == lot), None)
    reponse = client.post(f"/api/projects/{AO}/lots/select", json={"lot_id": lot, "lot_name": nom})
    assert reponse.status_code == 200, reponse.text


def _deposer(client, ligne, nom, lignes=FACADE):
    reponse = client.post(f"/api/projects/{AO}/checklist/{ligne['id']}/upload-completed",
                          files={"file": (nom, io.BytesIO(_xlsx({"Prix": lignes})), "application/octet-stream")})
    assert reponse.status_code == 200, reponse.text
    return reponse.json()


def _ajouter(client, nom="Devis.xlsx", ao=AO, **params):
    """Le tableau de prix d'un dossier qui n'en demande pas (étape Déposer)."""
    return client.post(f"/api/projects/{ao}/dpgf-upload", params=params,
                       files={"file": (nom, io.BytesIO(_xlsx({"Prix": FACADE})), "application/octet-stream")})


def _zip(client):
    reponse = client.get(f"/api/projects/{AO}/export/zip")
    assert reponse.status_code == 200, reponse.text
    noms = [n.split("/", 1)[1] for n in zipfile.ZipFile(io.BytesIO(reponse.content)).namelist()]
    return sorted(noms), json.loads(reponse.headers["x-export-warnings"])


# ─── Un seul endroit ─────────────────────────────────────────────────────────

def test_un_seul_tableau_de_prix_part_dans_le_dossier(client, ao):
    """Déposé à l'étape Pièces, puis à l'étape Déposer : le dossier partait avec les deux."""
    _deposer(client, _lignes(client, DPGF)[0], "DPGF v1.xlsx")
    _ajouter(client, "DPGF v2.xlsx")
    noms, _ = _zip(client)
    assert len([n for n in noms if "DPGF" in n]) == 1, noms


def test_le_tableau_depose_sur_sa_ligne_n_est_plus_reclame(client, ao):
    def reclames():
        return [a for a in _zip(client)[1] if "DPGF" in a]
    assert reclames() == ["DPGF remplie : à déposer"]
    _deposer(client, _lignes(client, DPGF)[0], "DPGF.xlsx")
    assert reclames() == []


# ─── Une ligne par lot ───────────────────────────────────────────────────────

def test_chaque_lot_a_son_acte_d_engagement_et_son_tableau(client, ao):
    for lot, trame in (("lot1", "DPGF lot 1.xlsx"), ("lot2", "DPGF lot 2.xlsx")):
        _ouvrir(client, lot)
        [ae], [dpgf] = _lignes(client, AE), _lignes(client, DPGF)
        assert (ae["lot"], dpgf["lot"], ae["template_project_doc_id"], dpgf["template_project_doc_id"]) == (lot, lot, "AE.docx", trame)
        assert ae["source_in_rc"].endswith("(AE)")          # la même demande du règlement, citée à chaque lot
        _deposer(client, ae, f"AE {lot}.xlsx")
        _deposer(client, dpgf, f"Prix {lot}.xlsx")
    for lot in ("lot1", "lot2"):
        _ouvrir(client, lot)
        assert _zip(client)[0] == [f"02_Offre/01_AE_{lot}.xlsx", f"02_Offre/02_Prix_{lot}.xlsx"]


def test_le_nom_du_fichier_dit_le_tableau(client):
    noms = {"CDPGF.xlsx": DPGF, "DPGF01.xlsx": DPGF, "Lot2_DPGF_Façades.pdf": DPGF, "BPU2026.xlsx": BPU, "DQE1.xls": "dqe_template",
            "Plan RDC.pdf": "plan"}
    assert {nom: _detect_doc_type(nom, "autre") for nom in noms} == noms


# ─── Quelles lignes, avec quelle trame ───────────────────────────────────────

def _plan(*trames, type_="dpgf", demande=True, lot="lot1", lots=("lot1",), lots_du_rc=("lot1", "lot2", "lot3")):
    """[(lot, nom, trame)] des lignes d'une pièce ; `trames` : (nom du fichier, lots de son nom) ; `lot` : celui qui est ouvert."""
    groupe, libelle = PIECES[type_]
    remises = [SimpleNamespace(id=nom, type=TRAMES[type_], file_name=nom, related_lots=etiquettes) for nom, etiquettes in trames]
    lignes = decliner([ChecklistLine(None, groupe, type_, libelle, "", None)] if demande else [], {type_: remises},
                      lots=lots, lot_ouvert=lot, lots_du_rc=list(lots_du_rc))
    return [(l.scope, l.label.removeprefix(libelle).removeprefix(" : "), l.trame_id) for l in lignes]


@pytest.mark.parametrize("noms, a_remplir", [
    (["DPGF lot 1.pdf", "DPGF lot 1.xlsx"], ["DPGF lot 1.xlsx"]),                   # le même, en Excel et en PDF
    (["DPGF Lot 1.xls", "2026-12 DPGF Lot 01.pdf"], ["DPGF Lot 1.xls"]),
    (["DPGF.pdf", "DPGF lot 1 Gros œuvre.xlsx"], ["DPGF lot 1 Gros œuvre.xlsx"]),
    (["CDPGF LOT 01 - VRD.xls", "DPGF LOT 01 - VRD.pdf"], ["CDPGF LOT 01 - VRD.xls"]),       # « CDPGF » : le cadre de la DPGF
    (["Cadre DPGF lot 1.pdf", "CDPGF lot 1.xlsx"], ["CDPGF lot 1.xlsx"]),
    (["DPGF lot 1 bâtiment B.xlsx", "DPGF lot 1 bâtiment A.pdf", "DPGF lot 1 bâtiment B.pdf"],
     ["DPGF lot 1 bâtiment A.pdf", "DPGF lot 1 bâtiment B.xlsx"]),                  # deux bâtiments, deux tableaux
    (["DPGF lot 1 tranche 10.xlsx", "DPGF lot 1 tranche 2.xlsx"], ["DPGF lot 1 tranche 2.xlsx", "DPGF lot 1 tranche 10.xlsx"]),
])
def test_une_ligne_par_tableau_du_lot(noms, a_remplir):
    lignes = _plan(*[(nom, ["1"]) for nom in noms])
    assert [trame for _, _, trame in lignes] == a_remplir
    assert [nom for _, nom, _ in lignes] == ([""] if len(a_remplir) == 1 else [nom.rsplit(".", 1)[0] for nom in a_remplir])


def test_jamais_la_trame_d_un_autre_lot():
    lot_2, commune = ("DPGF lot 2.xlsx", ["2"]), ("DPGF.xlsx", ["all"])
    assert _plan(lot_2) == [("lot1", "", None)]                     # demandée, pas de trame pour ce lot : à déposer sans trame
    assert _plan(lot_2, demande=False) == []
    assert _plan(lot_2, commune) == [("lot1", "", "DPGF.xlsx")]
    assert _plan(lot_2, commune, lot="lot2", lots=("lot1", "lot2")) == [("lot1", "", "DPGF.xlsx"), ("lot2", "", "DPGF lot 2.xlsx")]


def test_les_sous_lots_que_le_reglement_ne_connait_pas_sont_du_lot():
    a, b = ("DPGF lot 01a.xlsx", ["1a"]), ("DPGF lot 01b.xlsx", ["1b"])
    assert _plan(a, b) == [("lot1", "DPGF lot 01a", "DPGF lot 01a.xlsx"), ("lot1", "DPGF lot 01b", "DPGF lot 01b.xlsx")]
    separes = {"lots": ("lot1a",), "lots_du_rc": ("lot1a", "lot1b")}
    assert _plan(a, b, lot="lot1a", **separes) == [("lot1a", "", "DPGF lot 01a.xlsx")]
    for lots_du_rc, lots in ((("lot1",), ["lot1", "lot1"]), (("lot1a", "lot1b"), ["lot1a", "lot1b"])):
        assert [lot for lot, _, _ in _plan(a, b, lot=None, lots=(), lots_du_rc=lots_du_rc)] == lots


def test_tout_le_dossier_une_ligne_par_lot_lu_ou_nomme_par_une_trame():
    trames = [("DPGF lot 10.xlsx", ["10"]), ("DPGF lot 2.xlsx", ["2"]), ("Récapitulatif DPGF.xlsx", ["all"])]
    assert _plan(*trames, lot=None, lots=("lot2",)) == [
        ("lot2", "", "DPGF lot 2.xlsx"), ("lot10", "", "DPGF lot 10.xlsx"), (None, "", "Récapitulatif DPGF.xlsx")]
    assert _plan(lot=None, lots=()) == [(None, "", None)]           # marché unique
    assert _plan(lot=None, lots=(), demande=False) == []


def test_l_acte_d_engagement_pas_son_annexe_et_dans_word():
    trames = [(nom, ["all"]) for nom in ("AE annexe 1.docx", "AE.pdf", "Acte d'engagement des lots 1 à 3.docx", "Acte d'engagement.docx")]
    assert _plan(*trames, type_="acte_engagement") == [("lot1", "", "Acte d'engagement.docx")]
    assert _plan(trames[0], type_="acte_engagement", demande=False) == [("lot1", "", "AE annexe 1.docx")]


TROIS = ("MSQ DPGF BPU DQE - Lot 1.xlsx", DPGF, ["1"])
LES_TROIS = "Décomposition du prix global et forfaitaire (DPGF), bordereau des prix unitaires (BPU) et détail quantitatif estimatif (DQE)"


@pytest.mark.parametrize("demandes", [("dpgf", "bpu", "dqe"), ("bpu", "dqe"), ()])
def test_trois_tableaux_dans_un_fichier_n_ont_qu_une_ligne(demandes):
    """Le même fichier ne se dépose pas trois fois, et rien n'est dit sans trame ; la ligne garde la source de ce qui est demandé."""
    lues = [ChecklistLine(None, PIECES[t][0], t, PIECES[t][1], f"Remettre le {t}", f"le {t}", source_page=n) for n, t in enumerate(demandes, 4)]
    remise = SimpleNamespace(id="x", file_name=TROIS[0], related_lots=["1"])
    [ligne] = decliner(lues, {"dpgf": [remise]}, lots=["lot1"], lot_ouvert="lot1", lots_du_rc=["lot1", "lot2"])
    assert (ligne.canonical_type, ligne.label, ligne.trame_id, ligne.scope) == ("dpgf", LES_TROIS, "x", "lot1")
    assert (ligne.source_excerpt, ligne.source_page) == ((f"le {demandes[0]}", 4) if demandes else (None, None))


@pytest.mark.parametrize("demande, donne", [("dpgf", "dqe"), ("dqe", "dpgf")])
def test_la_dpgf_du_reglement_est_le_dqe_de_l_acheteur(demande, donne):
    """Un seul détail chiffré sous deux noms : une ligne, avec la phrase du règlement et le fichier à remplir."""
    lue = ChecklistLine(None, PIECES[demande][0], demande, PIECES[demande][1], f"Remettre : {demande}", "p", source_page=12)
    def rendues(fichiers, lot="lot6", autres=(), lots_du_rc=("lot6", "lot7")):
        remises = {donne: [SimpleNamespace(id=nom, file_name=nom, related_lots=[n]) for nom, n in fichiers]}
        return [(l.scope, l.canonical_type, l.trame_id, l.label, l.source_page) for l in decliner(
            [lue, *autres], remises, lots=[lot] if lot else [], lot_ouvert=lot, lots_du_rc=list(lots_du_rc))]
    nom = PIECES[demande][1]
    un, deux = (f"{donne.upper()} lot 6.pdf", "6"), (f"{donne.upper()} Lot 7.xls", "7")
    assert rendues([un, deux]) == [("lot6", demande, un[0], nom, 12)]
    assert rendues([un, deux], None) == [("lot6", demande, un[0], nom, 12), ("lot7", demande, deux[0], nom, 12)]
    assert rendues([un], None) == [(None, demande, None, nom, 12), ("lot6", demande, un[0], nom, 12)]            # le lot 7 n'a rien reçu
    # deux bâtiments, deux fichiers
    batiments = [(f"{donne.upper()} bâtiment {b}.xlsx", "6") for b in "AB"]
    assert [(t, l) for _, t, _, l, _ in rendues(batiments)] == [(demande, f"{PIECES[donne][1]} : {donne.upper()} bâtiment {b}") for b in "AB"]
    # les deux demandés, ou un bordereau à côté : le doute garde les deux lignes
    for type_ in (donne, "bpu"):
        lignes = rendues([un], autres=[replace(lue, canonical_type=type_, label=PIECES[type_][1])])
        assert {l[1] for l in lignes} == {demande, donne, type_}


@pytest.mark.parametrize("dqe_dit_par, avec_bordereau, gardes", [
    ({"CCTP.pdf"}, False, ["dpgf"]),
    ({"CCTP.pdf", "RC.pdf"}, False, ["dpgf", "dqe"]), ({"RC.pdf"}, False, ["dpgf", "dqe"]),       # le règlement veut les deux
    ({"CCTP.pdf"}, True, ["dpgf", "bpu", "dqe"]), (set(), False, ["dpgf", "dqe"])])               # celui du bordereau ; on ne sait d'où
def test_le_devis_quantitatif_du_cahier_est_la_dpgf_du_reglement(dqe_dit_par, avec_bordereau, gardes):
    """Brest : « l'offre devra comporter un devis quantitatif estimatif détaillé établi sur le cadre joint », au cahier des charges ; l'acheteur
    n'en joint qu'un, la DPGF que son règlement demande."""
    dites = {"dpgf": {"RC.pdf"}, **({"bpu": {"RC.pdf"}} if avec_bordereau else {}), "dqe": dqe_dit_par}
    lues = [ChecklistLine(None, PIECES[t][0], t, PIECES[t][1], f"Remettre : {t}", "p", demandee_par=frozenset(d)) for t, d in dites.items()]
    remises = {"dpgf": [SimpleNamespace(id="x", file_name="DPGF lot 6.xlsx", related_lots=["6"])]}
    for lot_ouvert in ("lot6", None):
        lignes = decliner(lues, remises, lots=["lot6"], lot_ouvert=lot_ouvert, lots_du_rc=["lot6"], reglements=["RC.pdf"])
        assert [l.canonical_type for l in lignes if l.scope == "lot6"] == gardes
    sans_fichier = decliner(lues, {}, lots=["lot6"], lot_ouvert="lot6", lots_du_rc=["lot6"], reglements=["RC.pdf"])
    assert {l.canonical_type for l in sans_fichier} == set(dites)                                  # sans fichier, rien ne dit qu'ils n'en font qu'un


def test_un_tableau_donne_aussi_a_part_garde_sa_ligne():
    remises = {"dpgf": [SimpleNamespace(id="x", file_name=TROIS[0], related_lots=["1"])],
               "bpu": [SimpleNamespace(id="b", file_name="BPU lot 1.xlsx", related_lots=["1"])]}
    lues = [ChecklistLine(None, PIECES[t][0], t, PIECES[t][1], "", None) for t in ("dpgf", "bpu", "dqe")]
    lignes = decliner(lues, remises, lots=["lot1", "lot2"], lot_ouvert="lot1", lots_du_rc=["lot1", "lot2"])
    assert [(l.scope, l.canonical_type, l.trame_id) for l in lignes] == [
        ("lot1", "dpgf", "x"), ("lot2", "dpgf", None), ("lot1", "bpu", "b"), ("lot2", "bpu", None), ("lot2", "dqe", None)]     # le lot 2 n'a rien reçu


@pytest.mark.parametrize("a_part, types", [
    ("Voirie-LOT 1-DQE.pdf", ["bpu"]),                  # l'impression du classeur : un seul fichier à rendre
    ("Voirie-LOT 1-DQE.xls", ["bpu", "dqe"]), ("Voirie-LOT 1-DQE bâtiment B.pdf", ["bpu", "dqe"]), ("Voirie-LOT 1-DQE.docx", ["bpu", "dqe"])])
def test_le_pdf_d_un_tableau_du_classeur_n_est_pas_un_second_tableau(a_part, types):
    remises = {"bpu": [SimpleNamespace(id="x", file_name="Voirie-LOT 1-BPU DQE.xls", related_lots=["1"]),
                       SimpleNamespace(id="i", file_name="Voirie-LOT 1-BPU.pdf", related_lots=["1"])],
               "dqe": [SimpleNamespace(id="d", file_name=a_part, related_lots=["1"])]}
    lues = [ChecklistLine(None, PIECES[t][0], t, PIECES[t][1], f"Remettre le {t}", None) for t in ("bpu", "dqe")]
    lignes = decliner(lues, remises, lots=["lot1"], lot_ouvert="lot1", lots_du_rc=["lot1", "lot2"])
    assert [l.canonical_type for l in lignes] == types and lignes[0].trame_id == "x"
    assert lignes[0].label == "Bordereau des prix unitaires (BPU) et détail quantitatif estimatif (DQE)"


def test_dans_le_dossier_entier_la_ligne_reste_tant_qu_un_lot_n_a_pas_son_fichier():
    remise = SimpleNamespace(id="x", file_name=TROIS[0], related_lots=["1"])
    lues = [ChecklistLine(None, PIECES[t][0], t, PIECES[t][1], f"Remettre le {t}", None) for t in ("dpgf", "bpu", "dqe")]
    def types(lots_du_rc):
        return [(l.scope, l.canonical_type) for l in decliner(lues, {"dpgf": [remise]}, lots=[], lot_ouvert=None, lots_du_rc=lots_du_rc)]
    assert types(["lot1"]) == [("lot1", "dpgf")]
    assert types(["lot1", "lot2"]) == [("lot1", "dpgf"), (None, "bpu"), (None, "dqe")]


def test_la_ligne_du_fichier_porte_la_phrase_qui_demande_un_de_ses_tableaux():
    """Le règlement cite le BPU et le DQE, pas la DPGF : chaque lot garde sa ligne, avec la phrase qui la demande."""
    lues = [ChecklistLine(None, PIECES[t][0], t, PIECES[t][1], f"Remettre le {t}", None) for t in ("bpu", "dqe")]
    fichiers = [SimpleNamespace(id=n, file_name=TROIS[0], related_lots=[n]) for n in ("1", "2")]
    rendues = decliner(lues, {"dpgf": fichiers}, lots=[], lot_ouvert=None, lots_du_rc=["lot1", "lot2"])
    assert [(l.scope, l.canonical_type, l.trame_id, l.text) for l in rendues] == [(f"lot{n}", "dpgf", n, "Remettre le bpu") for n in ("1", "2")]


def test_le_fichier_des_trois_tableaux_part_une_fois(client, ao, test_org):
    ao.query(ProjectDocument).filter_by(id="DPGF lot 1.xlsx").delete()
    _trames(ao, TROIS)
    for type_ in ("bpu", "dqe"):
        ao.add(ComplianceItem(id=type_, project_id=AO, exigence_text=f"Remettre le {type_.upper()}", source_excerpt=type_, category="offre",
                              priority="obligatoire", status="non_couvert", lot="_commun", piece={"type": type_, "nom": type_, "quand": "depot", "si": None}))
    ao.commit()
    _refaire(ao, test_org)
    prix = [l for l in _liste(client) if l["document_type_required"] in (DPGF, BPU, "dqe_template")]
    assert [(l["details"], l["document_type_required"]) for l in prix] == [(LES_TROIS, DPGF)]
    assert [a for a in _zip(client)[1] if "à déposer" in a] == ["DPGF remplie : à déposer"]
    _deposer(client, prix[0], "MSQ prix rempli.xlsx")
    noms, avis = _zip(client)
    assert noms == ["02_Offre/01_MSQ_prix_rempli.xlsx"] and not [a for a in avis if "à déposer" in a]


@pytest.mark.parametrize("priorite, obligation", [("obligatoire", "obligatoire"), ("souhaitée", "facultatif")])
def test_la_qualification_exigee_d_un_seul_lot_l_est_dans_sa_liste(client, ao, test_org, priorite, obligation):
    """« Au choix » : une preuve équivalente vaut autant. Exigée, elle n'en est pas moins due."""
    ao.add(ComplianceItem(id="quali", project_id=AO, exigence_text="Lot 1 : justifier de la qualification Qualibat 2112", source_excerpt="Lot 1 : 2112",
                          category="candidature", priority=priorite, status="non_couvert", lot="_commun",
                          piece={"type": "qualification", "nom": "Qualibat 2112", "quand": "depot", "si": "au_choix"}))
    ao.commit()
    _refaire(ao, test_org)
    assert [(l["lot"], l["obligation"]) for l in _liste(client) if "2112" in l["details"]] == [("lot1", obligation)]


def test_une_trame_que_le_reglement_ne_cite_pas_est_a_remplir(client, ao, test_org):
    _trames(ao, ("BPU lot 1.xlsx", BPU, ["1"]))
    _refaire(ao, test_org)
    [bpu] = _lignes(client, BPU)
    assert (bpu["details"], bpu["source_kind"], bpu["document_group"], bpu["status"], bpu["source_in_rc"], bpu["lot"]) == (
        "Bordereau des prix unitaires (BPU)", "dce_template", "workflow", "manquant", None, "lot1")
    assert "BPU rempli : à déposer" in _zip(client)[1]


def _visite(db, statut, lot="lot1"):
    projet = db.query(Project).filter(Project.id == AO).one()
    phrase = "Les visites sont obligatoires. Prendre rendez-vous auprès des services techniques."
    projet.critical_fields = {**projet.critical_fields, lot: {"visite_site": {
        "value": {"statut": statut, "date": None}, "source": {"document": "RC.pdf", "page": 4, "excerpt": phrase}}}}
    db.commit()


@pytest.mark.parametrize("statut, attendue", [("obligatoire", ["obligatoire"]), ("facultative", []), ("aucune", [])])
def test_l_attestation_demandee_a_d_autres_lots_suit_le_cahier_qui_oblige_celui_ci_a_la_visite(client, ao, test_org, statut, attendue):
    """Un vrai cinéma : le règlement l'exige des lots 2, 3 et 14 ; le cahier commun exige la visite de tous, « sous peine de se voir écarter »."""
    _visite(ao, statut)
    _refaire(ao, test_org)
    assert _lignes(client, "attestation_visite_template") == []                 # personne n'en parle : rien ne s'invente
    ao.add(ComplianceItem(id="visite-lot-2", project_id=AO, exigence_text="Lot 2 : joindre l'attestation de visite du site", category="offre",
                          priority="obligatoire", status="non_couvert", lot="lot2",
                          piece={"type": "attestation_visite", "nom": "Attestation de visite du site", "quand": "depot", "si": None}))
    ao.commit()
    _refaire(ao, test_org)
    lignes = _lignes(client, "attestation_visite_template")
    assert [l["obligation"] for l in lignes] == attendue
    assert all(l["source_document"] == "RC.pdf" and l["source_page"] == 4 for l in lignes)
    assert {i.lot for i in ao.query(ChecklistItem).filter_by(document_type_required="attestation_visite_template")} <= {"lot1", "lot2"}      # pas à tous les lots


@pytest.mark.parametrize("statut, obligation", [
    ("obligatoire", "obligatoire"), ("facultative", "facultatif"), ("non_mentionnee", "facultatif"), ("aucune", None)])
def test_l_attestation_de_visite_de_l_acheteur_est_dans_la_liste(client, ao, test_org, statut, obligation):
    """Il la donne à remplir, son règlement n'en parle pas : la visite obligatoire faite, rien ne disait de la joindre."""
    _trames(ao, ("Attestation de visite.doc", "attestation_visite_template", ["all"]))
    _visite(ao, statut)
    _refaire(ao, test_org)

    lignes = _lignes(client, "attestation_visite_template")
    assert [(l["obligation"], l["template_project_doc_id"]) for l in lignes] == ([(obligation, "Attestation de visite.doc")] if obligation else [])
    if statut == "obligatoire":
        assert "Les visites sont obligatoires" in lignes[0]["source_in_rc"] and lignes[0]["source_page"] == 4


@pytest.mark.parametrize("champ, nom", [
    ("prestations_supplementaires", "Acte d'engagement distinct pour les prestations supplémentaires (PSE)"),
    ("variantes_exigees", "Acte d'engagement distinct pour la variante")])
@pytest.mark.parametrize("prestations, attendu", [
    ([{"code": "Option 1", "nom": "Luminaires", "lot": "lot1"}], "obligatoire"), ([{"code": "PSE 1", "nom": "Portail", "lot": None}], "obligatoire"),
    ([{"code": "PSE 1", "nom": "Portail", "lot": "lot2"}], "si_concerne"), ([], "si_concerne"), (None, "si_concerne")])
def test_l_acte_d_engagement_d_une_option_imposee_a_ce_lot_est_a_joindre(client, ao, test_org, champ, nom, prestations, attendu):
    """« Toute offre ne comportant pas de réponse à l'ensemble des PSE sera irrégulière » : celui de l'option restait dans « Si concerné »."""
    ao.add(ComplianceItem(project_id=AO, exigence_text="Un acte d'engagement par prestation", category="offre", priority="obligatoire", status="non_couvert",
                          lot="_commun", source_excerpt="L'acte d'engagement (document distinct de l'offre de base)", piece={
                              "type": "acte_engagement", "quand": "depot", "si": "autre",
                              "nom": "Acte d'engagement distinct de la " + ("PSE" if champ.startswith("p") else "variante")}))
    ao.query(ComplianceItem).filter(ComplianceItem.id == "ae").one().piece = {"type": "acte_engagement", "nom": "Acte d'engagement", "quand": "depot"}
    projet = ao.query(Project).filter(Project.id == AO).one()
    valeur = None if prestations is None else {"prestations": prestations, "ecartee": False}
    projet.critical_fields = {**projet.critical_fields, "lot1": {champ: {"value": valeur, "source": None}}}
    ao.commit()
    _refaire(ao, test_org)
    assert [l["obligation"] for l in _liste(client) if l["details"] == nom] == [attendu]


@pytest.mark.parametrize("heures, attendu", [
    ({"par_lot": {"lot2": 105, "lot3": 70}}, {"lot1": "si_concerne", "lot2": "obligatoire"}),        # rien pour le lot 1
    ({"par_lot": {"lot1": 70, "lot2": 105}}, {"lot1": "obligatoire", "lot2": "obligatoire"}),
    ({"par_lot": {"lot3": 105}}, {"lot1": "si_concerne", "lot2": "si_concerne"}),
    ({"heures": 280}, {"lot1": "obligatoire", "lot2": "obligatoire"}), ({}, {"lot1": "obligatoire", "lot2": "obligatoire"}),
    (None, {"lot1": "obligatoire", "lot2": "obligatoire"})])
def test_l_annexe_d_insertion_n_est_due_qu_aux_lots_qui_ont_des_heures(client, ao, test_org, heures, attendu):
    nom = "Annexe à l'acte d'engagement relative à l'insertion sociale"
    for dit in (nom, "Note environnementale"):
        ao.add(ComplianceItem(project_id=AO, exigence_text=f"Remettre : {dit}", category="offre", priority="obligatoire", status="non_couvert",
                              lot="_commun", source_excerpt=dit, piece={"type": "autre", "quand": "depot", "si": None, "nom": dit}))
    ao.query(Project).filter(Project.id == AO).one().critical_fields = {
        lot: {"insertion": {"value": heures, "source": None}} for lot in ("lot1", "lot2")}
    ao.commit()
    _refaire(ao, test_org)
    lues = {}
    for lot in attendu:
        _ouvrir(client, lot)
        lues[lot] = [l["obligation"] for l in _liste(client) if l["details"] == nom]
        assert [l["obligation"] for l in _liste(client) if l["details"] == "Note environnementale"] == ["obligatoire"]
    assert lues == {lot: [dite] for lot, dite in attendu.items()}


@pytest.mark.parametrize("du_dossier, champs, restent", [
    (False, {}, False), (True, {}, True), (None, {}, True),
    (False, {"variantes": {"value": {"lots": {"lot1": {"autorisees": True, "sur": []}}}, "source": None}}, True),
    (True, {"variantes": {"value": {"lots": {"lot1": {"autorisees": False, "sur": []}}}, "source": None}}, False),
    (False, {"variantes_exigees": {"value": {"prestations": [{"code": None, "nom": "Ossature bois", "lot": "lot1"}]}, "source": None}}, True)])
def test_un_devis_de_variante_ne_se_demande_pas_quand_le_reglement_les_refuse(client, ao, test_org, du_dossier, champs, restent):
    """« Si le règlement autorise les variantes, un autre devis… », écrit d'avance dans un cahier des charges. Ce qui vaut aussi pour autre chose,
    ce qui n'est pas « si concerné » et une variante exigée restent."""
    toujours = {"Dossier « variantes exigées »": "autre", "Plans des options ou variantes": "autre", "Note sur les variantes": None}
    for dit, si in {"Devis de variante précisant les modifications": "autre", **toujours}.items():
        ao.add(ComplianceItem(project_id=AO, exigence_text=f"Remettre : {dit}", category="offre", priority="obligatoire", status="non_couvert",
                              lot="_commun", source_excerpt=dit, piece={"type": "autre", "quand": "depot", "si": si, "nom": dit}))
    projet = ao.query(Project).filter(Project.id == AO).one()
    projet.infos_marche, projet.critical_fields = {"variantes_autorisees": du_dossier}, {"lot1": champs}
    ao.commit()
    _refaire(ao, test_org)
    _ouvrir(client, "lot1")
    noms = {l["details"] for l in _liste(client)}
    assert toujours.keys() <= noms and ("Devis de variante précisant les modifications" in noms) is restent


def test_l_attestation_demandee_n_a_qu_une_ligne_et_suit_le_lot_ouvert(client, ao, test_org):
    _trames(ao, ("Attestation de visite lot 2.doc", "attestation_visite_template", ["2"]))
    _visite(ao, "obligatoire", "lot2")
    _refaire(ao, test_org)
    assert _lignes(client, "attestation_visite_template") == []             # celle d'un autre lot
    _ouvrir(client, "lot2")
    assert [l["obligation"] for l in _lignes(client, "attestation_visite_template")] == ["obligatoire"]

    ao.add(ComplianceItem(id="visite", project_id=AO, exigence_text="Joindre l'attestation de visite du site", category="offre", priority="obligatoire",
                          status="non_couvert", lot="_commun", source_excerpt="5.4 Joindre l'attestation de visite du site"))
    ao.commit()
    _refaire(ao, test_org)
    assert [l["source_in_rc"] for l in _lignes(client, "attestation_visite_template")] == ["5.4 Joindre l'attestation de visite du site"]


@pytest.mark.parametrize("dit, obligation", [
    ({"statut": "facultative", "compte": True}, "si_concerne"), ({"statut": "facultative", "conseillee": True}, "si_concerne"),
    ({"statut": "facultative"}, "obligatoire"), ({"statut": "obligatoire"}, "obligatoire")])
def test_le_certificat_d_une_visite_que_l_acheteur_ne_dit_que_recommander(client, ao, test_org, dit, obligation):
    """Le règlement demande un certificat de visite, l'acheteur a répondu depuis qu'elle est facultative : qui ne l'a pas faite n'en a pas."""
    ao.add(ComplianceItem(id="visite", project_id=AO, exigence_text="Joindre le certificat de visite du site", category="offre", priority="obligatoire",
                          status="non_couvert", lot="_commun", source_excerpt="Un certificat de visite signé"))
    projet = ao.query(Project).filter(Project.id == AO).one()
    projet.critical_fields = {**projet.critical_fields, "lot1": {"visite_site": {"value": {"date": None, **dit}, "source": None}}}
    ao.commit()
    _refaire(ao, test_org)
    assert [l["obligation"] for l in _lignes(client, "attestation_visite_template")] == [obligation]


def test_un_dossier_sans_reglement_a_son_tableau_a_remplir(client, ao):
    """Marché privé : un CCTP et une DPGF. La liste des pièces restait vide."""
    ao.query(ChecklistItem).delete()
    ao.query(ComplianceItem).update({"category": "technique"})
    ao.query(ProjectDocument).filter(ProjectDocument.type == AE).delete()
    ao.commit()
    assert [(l["document_type_required"], l["template_project_doc_id"]) for l in _liste(client)] == [(DPGF, "DPGF lot 1.xlsx")]


# ─── Le dossier ouvert, le même sur chaque écran ─────────────────────────────

def test_aucun_ecran_ne_montre_les_pieces_d_un_autre_lot(client, ao, test_org, monkeypatch):
    for id_, texte, lot in (("kbis", "Fournir un extrait Kbis", "_commun"), ("rge", "Fournir le certificat Qualibat", "lot2")):
        ao.add(ComplianceItem(id=id_, project_id=AO, exigence_text=texte, category="candidature", priority="obligatoire",
                              status="non_couvert", lot=lot))
    ao.add_all(MemoireTechnique(project_id=AO, lot=lot, version=1, content_json={}) for lot in ("lot1", "lot2"))
    ao.commit()
    _refaire(ao, test_org)
    relues = []
    relire = relecture_memoire.relire_memoire
    monkeypatch.setattr(relecture_memoire, "relire_memoire", lambda *a, **k: relues.append([p["type"] for p in k["pieces"]]) or relire(*a, **k))

    def lire(chemin):
        reponse = client.get(f"/api/projects{chemin}")
        assert reponse.status_code == 200, reponse.text
        return reponse.json()
    for lot in ("lot2", "lot1"):
        _ouvrir(client, lot)
        liste = _liste(client)
        assert {l["lot"] for l in liste} == {None, lot}
        if lot == "lot2":
            for type_ in (AE, DPGF):
                _deposer(client, _lignes(client, type_)[0], f"{type_}.xlsx")
            liste = _liste(client)
        detail, resume = lire(f"/{AO}/export/detail"), lire(f"/{AO}/export/summary")
        assert detail["checklist_items"] == liste
        assert detail["checklist_total"] == resume["checklist_total"] == len(liste)
        demandees = sum(l["document_group"] in ("fournir", "completer") for l in liste)
        assert lire(f"/{AO}/checklist/score")["total"] == demandees
        assert [a["avancement"]["pieces"]["total"] for a in lire("")] == [demandees]
        lire(f"/{AO}/memoire/relecture")
        assert relues[-1] == [l["document_type_required"] for l in liste]
        deposes = 2 if lot == "lot2" else 0                     # l'acte d'engagement et le tableau du lot 2 ne partent qu'avec lui
        assert len([n for n in _zip(client)[0] if "template" in n]) == deposes
        assert lire(f"/{AO}/export/controle-fichiers")["fichiers"] == 1 + deposes       # et le mémoire
        assert lire(f"/{AO}/go-no-go")["breakdown"]["dpgf"]["score"] == (15 if deposes else 0)


def test_la_liste_garde_l_ordre_du_reglement(client, ao):
    """Sur PostgreSQL, la ligne qui venait de recevoir un fichier passait en bas de la liste."""
    avant = [l["id"] for l in _liste(client)]
    lignes = {l.id: l for l in ao.query(ChecklistItem)}
    ao.expunge_all()
    ao.query(ChecklistItem).delete()
    for id_ in reversed(list(lignes)):
        make_transient(lignes[id_])
        ao.add(lignes[id_])
        ao.commit()
    assert [l["id"] for l in _liste(client)] == avant


def test_le_dossier_complet_dit_quel_lot_et_quel_tableau(client, ao):
    _trames(ao, ("DPGF lot 2 option.xlsx", DPGF, ["2"]))
    _ouvrir(client, None)
    assert [a for a in _zip(client)[1] if "engagement" in a or "DPGF" in a] == [
        "Acte d'engagement complété (lot 1) : à joindre", "Acte d'engagement complété (lot 2) : à joindre",
        "DPGF remplie (lot 1) : à déposer", "DPGF remplie (lot 2, DPGF lot 2.xlsx) : à déposer",
        "DPGF remplie (lot 2, DPGF lot 2 option.xlsx) : à déposer"]


def test_une_analyse_du_dossier_entier_ne_nomme_aucun_lot(client, ao, test_org):
    ao.query(Project).update({"selected_lot": "all", "critical_fields": {"_all": {}}})
    ao.query(ComplianceItem).update({"lot": "all"})
    ao.query(ProjectDocument).filter(ProjectDocument.type == DPGF).delete()
    ao.query(ChecklistItem).delete()
    ao.commit()
    assert [(l["document_type_required"], l["lot"]) for l in _liste(client)] == [("dc1_template", None), (AE, None), (DPGF, None)]


# ─── La liste suit le dossier ────────────────────────────────────────────────

def test_ouvrir_un_autre_lot_montre_ses_pieces(client, ao):
    """Un lot pas encore lu : son acte d'engagement et son tableau sont déjà là."""
    _ouvrir(client, "lot3")
    assert [(l["document_type_required"], l["lot"], l["template_project_doc_id"]) for l in _liste(client)] == [
        ("dc1_template", None, None), (AE, "lot3", "AE.docx"), (DPGF, "lot3", None)]


def test_une_trame_ajoutee_retypee_ou_retiree_change_la_liste(client, ao):
    def trames(type_):
        _pieces_lues()
        noms = {d.id: d.file_name for d in ao.query(ProjectDocument)}
        return [noms.get(l["template_project_doc_id"]) for l in _lignes(client, type_)]
    tableau = _xlsx({"Prix": FACADE})
    documents = f"/api/projects/{AO}/documents"
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("DCE/DQE lot 1.xlsx", tableau)
    for nom, contenu, type_ in (("BPU lot 1.xlsx", tableau, BPU), ("dce.zip", archive.getvalue(), "dqe_template")):
        assert client.post(documents, files={"file": (nom, contenu, "application/octet-stream")}).status_code == 200
        assert trames(type_) == [{BPU: "BPU lot 1.xlsx"}.get(type_, "DQE lot 1.xlsx")]
    assert trames(DPGF) == ["DPGF lot 1.xlsx"]

    assert client.patch(f"{documents}/DPGF lot 1.xlsx", json={"type": "autre"}).status_code == 200
    assert trames(DPGF) == [None]
    assert client.patch(f"{documents}/DPGF lot 1.xlsx", json={"type": DPGF}).status_code == 200
    assert trames(DPGF) == ["DPGF lot 1.xlsx"]
    bpu = _lignes(client, BPU)[0]["template_project_doc_id"]
    assert client.delete(f"{documents}/{bpu}").status_code == 204
    assert trames(BPU) == []


def _pieces_lues():
    for fil in threading.enumerate():
        if fil.name.startswith("synorix-"):
            fil.join(20)


def test_un_depot_fait_sur_l_ancienne_ligne_unique_rejoint_son_lot(client, ao, test_org):
    """Avant, une seule ligne pour tous les lots. Le tableau déposé suit sa trame ; l'acte d'engagement, le lot ouvert."""
    ao.query(ChecklistItem).delete()
    for type_, trame in ((AE, "AE.docx"), (DPGF, "DPGF lot 1.xlsx")):
        ao.add(ProjectDocument(id=f"rempli-{type_}", project_id=AO, type=type_, file_name="Rempli.xlsx", file_url="/uploads/x",
                               is_user_completed=True))
        ao.flush()
        ao.add(ChecklistItem(project_id=AO, document_type_required=type_, source_kind="dce_template", status="present",
                             template_project_doc_id=trame, completed_project_doc_id=f"rempli-{type_}"))
    ao.commit()
    _ouvrir(client, "lot2")
    deposes = {(l.document_type_required, l.lot) for l in ao.query(ChecklistItem) if l.completed_project_doc_id}
    assert deposes == {(AE, "lot2"), (DPGF, "lot1")}


def test_deux_tableaux_d_un_lot_gardent_chacun_leur_fichier(client, ao, test_org):
    """L'acheteur ajoute une option après le dépôt du premier tableau : la ligne unique devient deux lignes."""
    _deposer(client, _lignes(client, DPGF)[0], "Base.xlsx")
    _trames(ao, ("DPGF lot 1 option.xlsx", DPGF, ["1"]))
    _refaire(ao, test_org)

    def depots():
        return {l["template_project_doc_id"]: l["depot_nom"] for l in _lignes(client, DPGF)}
    assert depots() == {"DPGF lot 1.xlsx": "Base.xlsx", "DPGF lot 1 option.xlsx": None}
    assert "DPGF remplie (DPGF lot 1 option.xlsx) : à déposer" in _zip(client)[1]
    _deposer(client, next(l for l in _lignes(client, DPGF) if not l["depot_nom"]), "Option.xlsx")
    for _ in range(2):
        assert depots() == {"DPGF lot 1.xlsx": "Base.xlsx", "DPGF lot 1 option.xlsx": "Option.xlsx"}
        _refaire(ao, test_org)
    assert _zip(client)[0] == ["02_Offre/01_Base.xlsx", "02_Offre/02_Option.xlsx"]


# ─── Un tableau de prix que le dossier ne demande pas ────────────────────────

@pytest.mark.parametrize("analyse", [True, False])
def test_un_devis_libre_prend_sa_ligne_puis_s_en_va(client, ao, test_org, tmp_path, analyse):
    """Marché privé sans tableau de l'acheteur : l'étape Déposer accepte quand même le sien."""
    ao.query(ChecklistItem).delete()
    ao.query(ProjectDocument).delete()
    ao.query(ComplianceItem).filter(ComplianceItem.id == "dpgf" if analyse else ComplianceItem.project_id == AO).delete()
    ao.commit()
    _refaire(ao, test_org)
    assert _lignes(client, DPGF) == [] and not any("DPGF" in a for a in _zip(client)[1])

    ligne = _ajouter(client).json()
    assert (ligne["lot"], ligne["status"], ligne["depot_nom"], ligne["details"], ligne["tableau"]["valid"]) == (
        "lot1", "present", "Devis.xlsx", "Décomposition du prix global et forfaitaire (DPGF)", True)
    second = _ajouter(client, "Devis 2.xlsx")
    assert second.status_code == 409 and "déjà déposé" in second.json()["detail"]
    assert [p.name.split("_", 1)[1] for p in tmp_path.rglob("*.xlsx")] == ["Devis.xlsx"]
    _refaire(ao, test_org)
    assert [l["id"] for l in _lignes(client, DPGF)] == [ligne["id"]]
    assert "02_Offre/01_Devis.xlsx" in _zip(client)[0]

    assert client.delete(f"/api/projects/{AO}/documents/{ligne['completed_project_doc_id']}").status_code == 204
    assert _lignes(client, DPGF) == [] and not any("DPGF" in a for a in _zip(client)[1])


def test_l_ajout_se_pose_sur_la_ligne_qui_attend(client, ao):
    [attend] = _lignes(client, DPGF)
    assert _ajouter(client, lot="lot1").json()["id"] == attend["id"]


def test_les_prix_d_un_lot_n_entrent_pas_dans_le_dossier_d_un_autre(client, ao):
    """Un collègue ouvre le lot 2 pendant qu'on choisit le fichier du lot 1."""
    _ouvrir(client, "lot2")
    refus = _ajouter(client, lot="lot1")
    assert refus.status_code == 409 and "Un autre lot est maintenant ouvert" in refus.json()["detail"]
    assert not any(l["completed_project_doc_id"] for l in _lignes(client, DPGF))


# ─── La migration ────────────────────────────────────────────────────────────

def test_la_migration_0044_range_les_tableaux_deposes_a_part(moteur):  # noqa: F811
    spec = importlib.util.spec_from_file_location(
        "m0044", Path(__file__).resolve().parents[1] / "alembic/versions/0044_un_seul_tableau_de_prix.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)

    def jouer(fonction):
        with moteur.begin() as c, Operations.context(MigrationContext.configure(c)):
            fonction()

    def colonnes():
        return {c["name"] for c in sa.inspect(moteur).get_columns("projects")} & {f"dpgf_remplie_{s}" for s in ("url", "name", "check")}
    jouer(m.downgrade), jouer(m.downgrade)                      # idempotent
    assert len(colonnes()) == 3
    juste = {"valid": True, "warnings": [], "total_ht": 100.0, "nb_lignes": 2, "nb_lignes_remplies": 2, "nb_lignes_vides": 0}
    a_revoir = {**juste, "valid": False, "warnings": ["1 ligne sans prix."]}
    #        AO        lot ouvert  contrôle   lignes DPGF déjà dans la liste (lot, déjà un fichier)
    cas = {"lots":    ("lot2",     juste,    [(None, False), ("lot1", False), ("lot2", False)]),
           "commune": ("lot2",     a_revoir, [(None, False), ("lot1", False)]),
           "deux":    (None,       None,     [(None, True)]),
           "sans":    ("lot1",     juste,    []),
           "ailleurs": ("lot2",    juste,    [("lot1", False)]),
           "vide":    ("lot1",     None,     [("lot1", False)])}
    with moteur.begin() as c:
        c.execute(sa.text("INSERT INTO organizations (id, name, plan, billing_provider, billing_country, siret_verified, "
                          "trial_granted) VALUES ('o', 'O', 'free', 'stripe', 'FR', false, true)"))
        for ao_, (lot, controle, lignes) in cas.items():
            depose = ao_ != "vide"
            c.execute(sa.text("INSERT INTO projects (id, organization_id, name, status, selected_lot, updated_at, dpgf_remplie_url, "
                              "dpgf_remplie_name, dpgf_remplie_check) VALUES (:i, 'o', 'AO', 'en_cours', :l, :d, :u, :n, :c)"),
                      {"i": ao_, "l": lot, "d": datetime(2026, 12, 1, 9, 0), "u": f"/uploads/{ao_}" if depose else None,
                       "n": f"DPGF {ao_}.xlsx" if depose else None, "c": json.dumps(controle)})
            for lot_ligne, plein in lignes:
                if plein:
                    c.execute(sa.text("INSERT INTO project_documents (id, project_id, type, file_url, file_name, is_user_completed) "
                                      "VALUES ('ancien', :i, 'dpgf_template', 'u', 'Ancien.xlsx', true)"), {"i": ao_})
                c.execute(sa.text("INSERT INTO checklist_items (id, project_id, document_type_required, source_kind, document_group, "
                                  "status, lot, completed_project_doc_id) VALUES (:x, :i, 'dpgf_template', 'dce_template', "
                                  "'workflow', :s, :l, :p)"),
                          {"x": f"{ao_}-{lot_ligne}", "i": ao_, "l": lot_ligne, "s": "present" if plein else "manquant",
                           "p": "ancien" if plein else None})
    jouer(m.upgrade), jouer(m.upgrade)
    assert colonnes() == set()
    with sessionmaker(bind=moteur)() as s:
        lues = {}
        for ligne in s.query(ChecklistItem).filter(ChecklistItem.completed_project_doc_id.isnot(None)):
            piece = ligne.completed_project_doc
            assert piece.is_user_completed and piece.type == DPGF and piece.uploaded_at == datetime(2026, 12, 1, 9, 0)
            assert ligne.id == f"{ligne.project_id}-{ligne.lot}" or ligne.project_id in ("sans", "ailleurs")
            assert (ligne.source_kind, ligne.document_group) == ("dce_template", "workflow")
            lues[ligne.project_id] = (ligne.lot, ligne.status, piece.file_name, piece.file_url, ligne.tableau, ligne.motif)
        assert lues == {
            "lots": ("lot2", "present", "DPGF lots.xlsx", "/uploads/lots", juste, None),
            "commune": (None, "warning", "DPGF commune.xlsx", "/uploads/commune", a_revoir, "1 ligne sans prix."),
            "deux": (None, "present", "DPGF deux.xlsx", "/uploads/deux", None, None),
            "sans": ("lot1", "present", "DPGF sans.xlsx", "/uploads/sans", juste, None),
            "ailleurs": ("lot2", "present", "DPGF ailleurs.xlsx", "/uploads/ailleurs", juste, None)}
        assert s.query(ProjectDocument).count() == 6 and s.query(ChecklistItem).count() == 10
