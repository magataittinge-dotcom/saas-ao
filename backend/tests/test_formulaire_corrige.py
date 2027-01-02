"""Un formulaire rempli (DC1, acte d'engagement, tableau de prix) : le dernier déposé, et lui seul, part dans le dossier.

Déposer un acte d'engagement corrigé laissait l'ancien en place : le ZIP emportait les deux, avec deux prix. Et le dépôt perdait
en route le nom de la pièce, son état « À relire » ou sa ligne, dès que la liste était refaite."""
import importlib.util
import io
import json
import time
import zipfile
from datetime import date, timedelta
from pathlib import Path

import docx
import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

import routers.candidature as candidature
from models.audit_log import AuditLog
from models.checklist_item import ChecklistItem
from models.compliance_item import ComplianceItem
from models.document import Document
from models.organization import Organization
from models.project import Project, ProjectDocument
from services.checklist_builder import generate_checklist_from_db
from tests.pdf_fabrique import pdf_texte
from tests.test_api_jamais_figee import PID, _ensemble, base  # noqa: F401 (base : la fixture)
from tests.test_purge_ao_audit_9 import moteur  # noqa: F401 (la fixture)

AO = "ao-corrige"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
DEMANDES = {
    "dc1": ("Compléter le formulaire DC1", "candidature"),
    "kbis": ("Fournir un extrait Kbis", "candidature"),
    "ae": ("Compléter l'acte d'engagement (AE)", "offre"),
    "dc4": ("Fournir la déclaration de sous-traitance (DC4)", "offre"),
}


@pytest.fixture
def ao(client, db_session, test_org, tmp_path, monkeypatch):
    """Un AO analysé : la trame de l'acte d'engagement est dans le dossier, le DC1 se prend sur le site du ministère."""
    import routers.export
    import services.file_storage
    for module in (candidature, routers.export, services.file_storage):
        monkeypatch.setattr(module, "UPLOADS_ROOT", tmp_path)
    db_session.add(Project(id=AO, organization_id=test_org.id, name="AO", processing_status="ready"))
    db_session.commit()
    kbis = tmp_path / "kbis.pdf"
    kbis.write_bytes(b"%PDF-1.4")
    db_session.add(Document(id="kbis", organization_id=test_org.id, type="kbis", status="valid", category="autres",
                            file_name="Kbis.pdf", file_url="/uploads/kbis.pdf", expiry_date=date.today() + timedelta(days=60)))
    db_session.add(ProjectDocument(id="trame-ae", project_id=AO, type="acte_engagement_template", file_name="AE.docx",
                                   file_url="/uploads/ae.docx", extracted_text=""))
    for rang, (id_, (texte, categorie)) in enumerate(DEMANDES.items()):
        _demander(db_session, id_, texte, categorie, rang)
    _refaire(db_session, test_org)
    return db_session


def _demander(db, id_, texte, categorie="offre", rang=9, lot="_commun"):
    db.add(ComplianceItem(id=id_, project_id=AO, exigence_text=texte, category=categorie, priority="obligatoire",
                          status="non_couvert", lot=lot, created_at=date(2026, 1, 1 + rang)))
    db.commit()


def _refaire(db, org):
    generate_checklist_from_db(db, AO, org.id)
    db.expire_all()


def _ligne(db, type_, lot=None):
    db.expire_all()
    return db.query(ChecklistItem).filter_by(project_id=AO, document_type_required=type_, lot=lot).one()


def _deposer(client, ligne, nom, texte="Candidat : Synorix Test BTP"):
    return client.post(f"/api/projects/{AO}/checklist/{ligne.id}/upload-completed",
                       files={"file": (nom, io.BytesIO(pdf_texte([texte])), "application/pdf")})


def _depose(client, ligne, nom, **k) -> dict:
    reponse = _deposer(client, ligne, nom, **k)
    assert reponse.status_code == 200, reponse.text
    return reponse.json()


def _zip(client):
    reponse = client.get(f"/api/projects/{AO}/export/zip")
    assert reponse.status_code == 200, reponse.text
    noms = [n.split("/", 1)[1] for n in zipfile.ZipFile(io.BytesIO(reponse.content)).namelist() if not n.endswith("/")]
    return noms, json.loads(reponse.headers["x-export-warnings"])


def _remplis(db):
    db.expire_all()
    return sorted(p.file_name for p in db.query(ProjectDocument).filter(ProjectDocument.is_user_completed.is_(True)))


def _sur_disque(tmp_path):
    return sorted(f.name.split("_", 1)[1] for f in tmp_path.rglob("completed/*") if f.is_file())


# ─── Une seule version ───────────────────────────────────────────────────────

def test_l_acte_d_engagement_corrige_prend_la_place_du_premier(client, ao, tmp_path):
    ligne = _ligne(ao, "acte_engagement_template")
    _depose(client, ligne, "AE v1.pdf")
    _depose(client, ligne, "AE v2.pdf")
    assert _remplis(ao) == ["AE v2.pdf"]
    assert _sur_disque(tmp_path) == ["AE v2.pdf"]
    noms, _ = _zip(client)
    assert [n for n in noms if "AE" in n] == ["02_Offre/01_AE_v2.pdf"]


def test_deux_lignes_qui_partagent_un_formulaire_prennent_le_nouveau(client, ao, tmp_path):
    ligne = _ligne(ao, "acte_engagement_template")
    premier = _depose(client, ligne, "AE v1.pdf")["completed_project_doc_id"]
    ao.add(ChecklistItem(id="autre", project_id=AO, document_type_required="acte_engagement_template", lot="lot1",
                         source_kind="dce_template", completed_project_doc_id=premier, status="present"))
    ao.commit()
    second = _depose(client, ligne, "AE v2.pdf", texte="Candidat : une autre")["completed_project_doc_id"]
    autre = _ligne(ao, "acte_engagement_template", "lot1")
    assert (autre.completed_project_doc_id, autre.status, autre.depose_par_id) == (second, "warning", "user-test-1")
    assert _remplis(ao) == ["AE v2.pdf"]
    assert [n for n in _zip(client)[0] if "AE" in n] == ["02_Offre/01_AE_v2.pdf"]


def test_la_ligne_est_relue_au_moment_du_depot(ao, test_user):
    """Une autre demande a pu y poser un fichier depuis qu'elle a été chargée."""
    ligne = _ligne(ao, "dc1_template")
    assert ligne.completed_project_doc_id is None
    ao.add(ProjectDocument(id="entre-temps", project_id=AO, type="dc1_template", file_name="DC1 v1.pdf",
                           file_url="/uploads/v1.pdf", is_user_completed=True))
    ao.flush()
    ao.execute(sa.text("UPDATE checklist_items SET completed_project_doc_id = 'entre-temps' WHERE id = :i"), {"i": ligne.id})
    candidature.formulaires_remplis.deposer(ao, AO, ligne.id, test_user, url="/uploads/v2.pdf", nom="DC1 v2.pdf", taille=1, controle=None)
    assert _remplis(ao) == ["DC1 v2.pdf"]


def test_confirmer_la_signature_vaut_pour_le_fichier_depose(client, ao):
    """Cochée avant le dépôt, elle reste ; un autre fichier ou un retrait la remet à faire."""
    ligne = _ligne(ao, "acte_engagement_template")
    client.patch(f"/api/projects/{AO}/checklist/{ligne.id}", json={"signature_confirmed": True})
    assert _depose(client, ligne, "AE v1.pdf")["signature_confirmed"] is True
    depose = _depose(client, ligne, "AE v2.pdf")
    assert depose["signature_confirmed"] is False
    client.patch(f"/api/projects/{AO}/checklist/{ligne.id}", json={"signature_confirmed": True})
    assert client.delete(f"/api/projects/{AO}/documents/{depose['completed_project_doc_id']}").status_code == 204
    assert _ligne(ao, "acte_engagement_template").signature_confirmed is False


def test_une_autre_piece_du_coffre_se_confirme_a_son_tour(client, ao, test_org):
    ao.add(Document(id="kbis-2", organization_id=test_org.id, type="kbis", status="valid", category="autres", file_name="Kbis 2.pdf",
                    file_url="/uploads/kbis.pdf", expiry_date=date.today() + timedelta(days=30)))
    ao.commit()
    adresse = f"/api/projects/{AO}/checklist/{_ligne(ao, 'kbis').id}"
    client.put(f"{adresse}/link", json={"document_id": "kbis"})
    client.patch(adresse, json={"signature_confirmed": True})
    assert client.put(f"{adresse}/link", json={"document_id": "kbis"}).json()["signature_confirmed"] is True      # la même
    assert client.put(f"{adresse}/link", json={"document_id": "kbis-2"}).json()["signature_confirmed"] is False


def test_detacher_une_piece_du_coffre_ne_lache_pas_un_formulaire(client, ao):
    """Lâché par sa ligne, le fichier restait dans le dossier sans que rien ne permette de le retirer."""
    depose = _depose(client, _ligne(ao, "dc1_template"), "DC1.pdf")["completed_project_doc_id"]
    for type_ in ("dc1_template", "kbis"):
        assert client.patch(f"/api/projects/{AO}/checklist/{_ligne(ao, type_).id}", json={"unlink": True}).status_code == 200
    assert (_ligne(ao, "dc1_template").completed_project_doc_id, _ligne(ao, "dc1_template").status) == (depose, "present")
    assert (_ligne(ao, "kbis").linked_document_id, _ligne(ao, "kbis").status) == (None, "manquant")


# ─── Ce que dit la ligne ─────────────────────────────────────────────────────

def test_le_depot_garde_le_nom_de_la_piece_et_dit_son_motif_a_part(client, ao):
    ligne = _ligne(ao, "dc1_template")
    nom = ligne.details
    depose = _depose(client, ligne, "DC1.pdf", texte="Candidat : une autre entreprise")
    assert (depose["details"], depose["a_relire"]) == (nom, True)
    for chemin in ("checklist", "export/detail"):
        lu = client.get(f"/api/projects/{AO}/{chemin}").json()
        vue = next(l for l in (lu if isinstance(lu, list) else lu["checklist_items"]) if l["id"] == ligne.id)
        assert (vue["details"], vue["depot_nom"], vue["motif"]) == (nom, "DC1.pdf", depose["motif"]), chemin
        assert "raison sociale" in vue["motif"], chemin
    assert _depose(client, ligne, "DC1 corrigé.pdf")["motif"] is None


def test_un_formulaire_a_relire_le_reste(client, ao, test_org):
    """Liste refaite, puis « Non concerné » défait : la ligne disait « Prêt » sans que rien n'ait été relu."""
    ligne = _ligne(ao, "dc1_template")
    motif = _depose(client, ligne, "DC1.pdf", texte="Candidat : une autre entreprise")["motif"]
    _refaire(ao, test_org)
    assert (_ligne(ao, "dc1_template").status, _ligne(ao, "dc1_template").motif) == ("warning", motif)
    for non_concerne in (True, False):
        client.post(f"/api/projects/{AO}/checklist/{ligne.id}/non-concerne", json={"non_concerne": non_concerne})
    assert _ligne(ao, "dc1_template").status == "warning"


# ─── « Je l'ai relu » ────────────────────────────────────────────────────────

def _relire(client, piece_id, relu=True) -> int:
    return client.post(f"/api/projects/{AO}/documents/{piece_id}/relu", json={"relu": relu}).status_code


def test_je_l_ai_relu_clot_la_relecture(client, ao, test_org):
    """Un formulaire signé à la main puis scanné n'a pas de texte : il restait « À relire » pour toujours, le dossier jamais prêt."""
    def prets():
        return client.get(f"/api/projects/{AO}/checklist/score").json()["conformes"]
    depose = _depose(client, _ligne(ao, "dc1_template"), "DC1 scanné.pdf", texte="")
    piece, avant = depose["completed_project_doc_id"], prets()
    assert depose["a_relire"] is True

    assert (_relire(client, piece), prets()) == (204, avant + 1)
    _refaire(ao, test_org)                                          # « Actualiser » ne le redemande pas
    assert (_ligne(ao, "dc1_template").status, _ligne(ao, "dc1_template").motif) == ("present", depose["motif"])
    assert (_relire(client, piece, False), prets()) == (204, avant)
    assert _ligne(ao, "dc1_template").status == "warning"
    assert [a.action for a in ao.query(AuditLog).filter_by(target_id=piece).order_by(AuditLog.created_at)
            if a.action.startswith("formulaire")] == ["formulaire.relu", "formulaire.a_relire"]


def test_la_relecture_ne_vaut_que_pour_le_fichier_relu(client, ao):
    """L'écran d'un collègue, ouvert avant le remplacement, ne valide pas le nouveau fichier à la place de l'ancien."""
    ligne = _ligne(ao, "dc1_template")
    premier = _depose(client, ligne, "DC1 v1.pdf", texte="")["completed_project_doc_id"]
    second = _depose(client, ligne, "DC1 v2.pdf", texte="")["completed_project_doc_id"]
    assert (_relire(client, premier), _ligne(ao, "dc1_template").status) == (404, "warning")
    assert (_relire(client, second), _ligne(ao, "dc1_template").status) == (204, "present")
    assert _depose(client, ligne, "DC1 v3.pdf", texte="")["a_relire"] is True


def test_le_formulaire_d_une_autre_entreprise_ne_se_relit_pas(client, ao):
    """Ni par son AO, ni en passant par le sien."""
    ao.add(Organization(id="org-autre", name="Autre"))
    ao.flush()
    ao.add(Project(id="ao-autre", organization_id="org-autre", name="AO"))
    ao.flush()
    ao.add(ProjectDocument(id="dc1-autre", project_id="ao-autre", type="dc1_template", file_name="DC1.pdf", file_url="/uploads/x.pdf",
                           is_user_completed=True, controle={"motif": "Le texte de ce PDF ne se lit pas."}))
    ao.commit()
    codes = [client.post(f"/api/projects/{projet}/documents/dc1-autre/relu", json={"relu": True}).status_code for projet in ("ao-autre", AO)]
    ao.expire_all()
    assert codes == [404, 404] and not ao.get(ProjectDocument, "dc1-autre").relu


def test_seul_un_formulaire_rempli_se_relit_et_une_piece_ecartee_le_reste(client, ao):
    assert _relire(client, "trame-ae") == 404                       # la trame de l'acheteur
    ligne = _ligne(ao, "dc1_template")
    piece = _depose(client, ligne, "DC1.pdf", texte="")["completed_project_doc_id"]
    ecarter = f"/api/projects/{AO}/checklist/{ligne.id}/non-concerne"
    client.post(ecarter, json={"non_concerne": True})
    assert (_relire(client, piece), _ligne(ao, "dc1_template").status) == (204, "non_applicable")
    client.post(ecarter, json={"non_concerne": False})
    assert _ligne(ao, "dc1_template").status == "present"


# ─── Un dépôt ne perd jamais sa ligne ────────────────────────────────────────

def test_une_piece_qui_n_est_plus_demandee_garde_sa_ligne_tant_qu_un_fichier_y_est(client, ao, test_org):
    """Une nouvelle analyse ne relève plus le DC4 : le fichier déposé n'était plus nulle part à l'écran, et partait quand même."""
    ligne = _ligne(ao, "dc4_template")
    depose = _depose(client, ligne, "DC4.pdf")["completed_project_doc_id"]
    ao.query(ComplianceItem).filter_by(id="dc4").delete()
    ao.commit()
    _refaire(ao, test_org)
    gardee = _ligne(ao, "dc4_template")
    assert (gardee.id, gardee.completed_project_doc_id, gardee.status) == (ligne.id, depose, "present")
    assert client.delete(f"/api/projects/{AO}/documents/{depose}").status_code == 204
    assert ao.query(ChecklistItem).filter_by(project_id=AO, document_type_required="dc4_template").count() == 0


def test_le_depot_suit_une_piece_qui_change_de_perimetre(client, ao, test_org):
    """Lue comme commune à tous les lots, puis comme propre au lot 1 : c'est la même pièce."""
    depose = _depose(client, _ligne(ao, "acte_engagement_template"), "AE.pdf")["completed_project_doc_id"]
    ao.query(ComplianceItem).filter_by(id="ae").one().lot = "lot1"
    ao.commit()
    _refaire(ao, test_org)
    assert _ligne(ao, "acte_engagement_template", "lot1").completed_project_doc_id == depose
    assert ao.query(ChecklistItem).filter_by(project_id=AO, document_type_required="acte_engagement_template").count() == 1


def test_le_formulaire_d_un_lot_ne_vaut_pas_pour_un_autre(client, ao, test_org):
    """« Actualiser » donnait l'acte d'engagement du lot 1 à la ligne du lot 2, qui passait « Prêt »."""
    ao.query(ComplianceItem).filter_by(id="ae").one().lot = "lot1"
    _demander(ao, "ae-2", "Compléter l'acte d'engagement (AE)", lot="lot2")
    _refaire(ao, test_org)
    depose = _depose(client, _ligne(ao, "acte_engagement_template", "lot1"), "AE lot 1.pdf")["completed_project_doc_id"]
    _refaire(ao, test_org)
    assert _ligne(ao, "acte_engagement_template", "lot1").completed_project_doc_id == depose
    autre = _ligne(ao, "acte_engagement_template", "lot2")
    assert (autre.completed_project_doc_id, autre.status) == (None, "manquant")
    # le lot 1 n'en demande plus : son formulaire reste le sien
    ao.query(ComplianceItem).filter_by(id="ae").delete()
    ao.commit()
    _refaire(ao, test_org)
    assert _ligne(ao, "acte_engagement_template", "lot1").completed_project_doc_id == depose
    assert _ligne(ao, "acte_engagement_template", "lot2").completed_project_doc_id is None


def _word(chemin, *lignes):
    doc = docx.Document()
    for ligne in lignes:
        doc.add_paragraph(ligne)
    doc.save(chemin)
    return chemin


def test_un_formulaire_word_dit_ses_cases_encore_vides(client, ao, tmp_path):
    """Nom écrit, SIRET et courriel laissés en blanc : « Prêt », sans un mot. Un acte d'engagement sans SIRET revient avec une demande de l'acheteur."""
    _word(tmp_path / "ae.docx", "Le titulaire", "Nom de la société : ………", "SIRET : ………", "Courriel : ………")
    ligne = _ligne(ao, "acte_engagement_template")
    assert ligne.template_project_doc_id == "trame-ae"

    def deposer(*lignes, nom="AE rempli.docx"):
        rempli = _word(tmp_path / "rempli.docx", "Le titulaire", "Nom de la société : Synorix Test BTP", *lignes)
        reponse = client.post(f"/api/projects/{AO}/checklist/{ligne.id}/upload-completed", files={"file": (nom, rempli.read_bytes(), DOCX)})
        assert reponse.status_code == 200, reponse.text
        return reponse.json()
    vue = deposer("SIRET : ………", "Courriel : ………")
    assert (vue["status"], vue["a_relire"]) == ("warning", True)
    assert vue["motif"] == "Encore à écrire dans ce formulaire : courriel et SIRET. Complétez-le, puis déposez-le de nouveau."
    assert client.post(f"/api/projects/{AO}/documents/{vue['completed_project_doc_id']}/relu", json={"relu": True}).status_code == 204
    assert _ligne(ao, "acte_engagement_template").status == "present"           # jamais bloquant
    vue = deposer("SIRET : 123 456 782 00012", "Courriel : contact@exemple.fr")
    assert (vue["status"], vue["motif"]) == ("present", None)


def test_le_delai_propose_laisse_en_pointilles_se_dit(client, ao, tmp_path):
    _word(tmp_path / "ae.docx", "Nom de la société : ………", "SIRET : ………", "Le délai que propose le candidat est de : ………… jours")

    def motif(*lignes):
        rempli = _word(tmp_path / "rempli.docx", "Nom de la société : Synorix Test BTP", *lignes)
        return client.post(f"/api/projects/{AO}/checklist/{_ligne(ao, 'acte_engagement_template').id}/upload-completed",
                           files={"file": ("AE.docx", rempli.read_bytes(), DOCX)}).json()["motif"]
    assert motif("SIRET : ………", "Le délai que propose le candidat est de : ………… jours") == (
        "Encore à écrire dans ce formulaire : SIRET et délai que vous proposez. Complétez-le, puis déposez-le de nouveau.")
    assert motif("SIRET : 123 456 782 00012", "Le délai que propose le candidat est de : 45 jours") is None


def test_la_case_de_l_avance_laissee_vide_se_dit_avant_et_apres_le_depot(client, ao, tmp_path):
    question = ("Le candidat renonce au bénéfice de l'avance :", "☐ NON", "☐ OUI")
    nota = "Si aucune case n'est cochée, le pouvoir adjudicateur considérera que l'entreprise renonce au bénéfice de l'avance."
    _word(tmp_path / "ae.docx", "Nom de la société : ………", *question, nota)
    apercu = client.get(f"/api/projects/{AO}/formulaires/trame-ae/apercu").json()
    assert apercu["avance_a_cocher"] is True

    def deposer(*cases):
        rempli = _word(tmp_path / "rempli.docx", "Nom de la société : Synorix Test BTP", question[0], *cases, nota)
        return client.post(f"/api/projects/{AO}/checklist/{_ligne(ao, 'acte_engagement_template').id}/upload-completed",
                           files={"file": ("AE.docx", rempli.read_bytes(), DOCX)}).json()
    vue = deposer("☐ NON", "☐ OUI")
    assert (vue["status"], vue["motif"]) == ("warning", "Aucune case n’est cochée pour l’avance, la somme versée au démarrage : l’acheteur écrit "
                                             "qu’il y verra une renonciation. Corrigez-le, puis déposez-le de nouveau.")
    vue = deposer("☒ NON", "☐ OUI")
    assert (vue["status"], vue["motif"]) == ("present", None)


def test_le_dc1_du_ministere_se_compare_a_lui_meme(client, ao):
    """Le règlement demande un DC1 sans le fournir : celui du ministère, téléchargé chez Synorix, est le modèle."""
    from services.formulaires_preremplis import OFFICIELS
    doc = docx.Document(OFFICIELS["dc1_template"])
    doc.add_paragraph("Synorix Test BTP")
    sortie = io.BytesIO()
    doc.save(sortie)
    reponse = client.post(f"/api/projects/{AO}/checklist/{_ligne(ao, 'dc1_template').id}/upload-completed", files={"file": ("DC1.docx", sortie.getvalue(), DOCX)})
    assert reponse.json()["motif"].startswith("Encore à écrire dans ce formulaire : ") and "SIRET" in reponse.json()["motif"]


@pytest.mark.parametrize("trame", ["introuvable", "illisible", "pdf"])
def test_sans_modele_a_relire_le_formulaire_se_depose_sans_un_mot(client, ao, tmp_path, monkeypatch, trame):
    if trame == "illisible":
        (tmp_path / "ae.docx").write_bytes(b"PK pas un Word")
    if trame == "pdf":
        (tmp_path / "ae.pdf").write_bytes(pdf_texte(["SIRET : ………"]))
        ao.query(ProjectDocument).filter_by(id="trame-ae").update({"file_url": "/uploads/ae.pdf"})
        ao.commit()
        monkeypatch.setattr("services.cadre_acheteur.convertir_en_docx", lambda *a: pytest.fail("un PDF ne se convertit pas en Word"))
    rempli = _word(tmp_path / "rempli.docx", "Nom de la société : Synorix Test BTP", "SIRET : ………")
    reponse = client.post(f"/api/projects/{AO}/checklist/{_ligne(ao, 'acte_engagement_template').id}/upload-completed",
                          files={"file": ("AE.docx", rempli.read_bytes(), DOCX)})
    assert (reponse.status_code, reponse.json()["motif"]) == (200, None)


@pytest.mark.parametrize("pendant", ["refaite", "sans la ligne"])
def test_la_liste_change_pendant_le_controle_du_fichier(client, ao, test_org, tmp_path, monkeypatch, pendant):
    ligne = _ligne(ao, "dc1_template")
    controle = candidature.formulaires_remplis.controler

    def pendant_ce_temps(*a, **k):
        if pendant == "refaite":
            _refaire(ao, test_org)
        else:
            ao.query(ChecklistItem).filter_by(id=ligne.id).delete()
            ao.commit()
        return controle(*a, **k)
    monkeypatch.setattr(candidature.formulaires_remplis, "controler", pendant_ce_temps)
    reponse = _deposer(client, ligne, "DC1.pdf")
    if pendant == "refaite":
        assert reponse.status_code == 200, reponse.text
        assert _ligne(ao, "dc1_template").completed_project_doc_id == reponse.json()["completed_project_doc_id"]
    else:
        assert reponse.status_code == 404 and "Rechargez la page" in reponse.json()["detail"]
        assert (_remplis(ao), _sur_disque(tmp_path)) == ([], [])


def test_un_depot_refuse_par_la_base_ne_laisse_pas_son_fichier(client, ao, tmp_path, monkeypatch):
    from sqlalchemy.exc import OperationalError
    from sqlalchemy.orm import Session
    ligne = _ligne(ao, "dc1_template")
    _depose(client, ligne, "DC1 v1.pdf")

    def refus(self):
        raise OperationalError("INSERT", {}, Exception("base arrêtée"))
    with monkeypatch.context() as m:
        m.setattr(Session, "commit", refus)
        with pytest.raises(OperationalError):
            _deposer(client, ligne, "DC1 v2.pdf")
    assert (_remplis(ao), _sur_disque(tmp_path)) == (["DC1 v1.pdf"], ["DC1 v1.pdf"])


# ─── Ce qui part dans le dossier ─────────────────────────────────────────────

@pytest.mark.parametrize("type_, dossier", [
    *((t, "02_Offre") for t in ("acte_engagement_template", "dpgf_template", "bpu_template", "dqe_template", "cadre_reponse")),
    *((t, "01_Candidature") for t in ("dc1_template", "dc2_template", "dc4_template", "declaration_honneur", "attestation_visite_template")),
])
def test_un_formulaire_se_range_d_apres_sa_ligne(client, ao, type_, dossier):
    """Sans trame dans le dossier de l'acheteur, un acte d'engagement partait avec la candidature."""
    ao.add(ChecklistItem(id="seule", project_id=AO, document_type_required=type_, source_kind="dce_template", lot="lot9",
                         status="manquant", document_group="completer"))
    ao.commit()
    depose = _depose(client, ao.get(ChecklistItem, "seule"), "rempli.pdf")
    contenu = client.get(f"/api/projects/{AO}/export/detail").json()["pieces_zip"]
    assert [p["dossier"] for p in contenu if p["document_projet_id"] == depose["completed_project_doc_id"]] == [dossier]


@pytest.mark.parametrize("type_, categorie, dossier", [
    ("autre", "offre", "02_Offre/01_Plans.pdf"), ("moyens_materiels", "offre", "02_Offre/01_Plans.pdf"), ("dc4_template", "offre", "02_Offre/01_DC4.pdf"),
    ("autre", "technique", "02_Offre/01_Plans.pdf"),          # demandé par un CCTP
    ("autre", "candidature", "01_Candidature/01_Plans.pdf"), ("autre", None, "01_Candidature/01_Plans.pdf"),
    # qui est l'entreprise reste la candidature, le prix reste l'offre, quoi qu'en dise le passage
    ("kbis", "offre", "01_Candidature/01_Plans.pdf"), ("dc1_template", "offre", "01_Candidature/01_DC1.pdf"),
    ("dqe_template", "candidature", "02_Offre/01_DQE.pdf"),
    # « Dossier Offre : … le cas échéant, une délégation de pouvoir au nom du signataire de l'acte d'engagement »
    ("pouvoir", "offre", "02_Offre/01_Pouvoir.pdf"), ("pouvoir", "candidature", "01_Candidature/01_Pouvoir.pdf"),
    ("pouvoir", "technique", "01_Candidature/01_Pouvoir.pdf"), ("pouvoir", None, "01_Candidature/01_Pouvoir.pdf"),
])
def test_une_piece_se_range_ou_le_reglement_la_demande(client, ao, test_org, tmp_path, type_, categorie, dossier):
    """Des plans et une notice de sécurité demandés avec l'offre partaient dans la candidature."""
    ao.query(ChecklistItem).delete()
    (tmp_path / "plans.pdf").write_bytes(b"%PDF-1.4")
    ao.add(Document(id="plans", organization_id=test_org.id, type="autre", category="autres", status="valid", file_name="Plans.pdf", file_url="/uploads/plans.pdf"))
    if categorie:
        _demander(ao, "exigence", "Des plans d'ensemble et de détail explicitant les offres.", categorie)
    ao.add(ChecklistItem(id="seule", project_id=AO, document_type_required=type_, source_kind="vault", status="present", document_group="fournir",
                         linked_document_id="plans", source_exigence_id=categorie and "exigence"))
    ao.commit()
    assert _zip(client)[0] == [dossier]
    [ligne] = client.get(f"/api/projects/{AO}/checklist").json()
    assert ligne["avec_l_offre"] is dossier.startswith("02_Offre")      # l'écran la range du même côté


@pytest.mark.parametrize("type_, quand, dossier", [
    ("rc_civile", "attribution", "01_Candidature"), ("decennale", "attribution", "01_Candidature"), ("rc_civile", "depot", "02_Offre"),
    ("moyens_materiels", "attribution", "02_Offre")])
def test_les_deux_attestations_d_assurance_restent_ensemble(client, ao, test_org, tmp_path, type_, quand, dossier):
    """Morlaix : la décennale, promise au règlement, partait avec la candidature, et la responsabilité civile, demandée par le CCAP, avec l'offre."""
    ao.query(ChecklistItem).delete()
    (tmp_path / "attestation.pdf").write_bytes(b"%PDF-1.4")
    ao.add(Document(id="att", organization_id=test_org.id, type="autre", category="autres", status="valid", file_name="Attestation.pdf", file_url="/uploads/attestation.pdf"))
    _demander(ao, "exigence", "Une assurance en responsabilité civile.", "offre")
    ao.add(ChecklistItem(id="seule", project_id=AO, document_type_required=type_, source_kind="vault", status="present", document_group="fournir",
                         linked_document_id="att", source_exigence_id="exigence", quand=quand))
    ao.commit()
    assert [n.split("/")[0] for n in _zip(client)[0]] == [dossier]


def test_le_rib_que_demande_l_acte_d_engagement_part_avec_l_offre(client, ao, test_org, tmp_path):
    """Lue dans l'acte d'engagement, la demande est rangée par l'analyse avec la candidature : l'acte, lui, est une pièce de l'offre."""
    ao.query(ChecklistItem).delete()
    (tmp_path / "rib.pdf").write_bytes(b"%PDF-1.4")
    ao.add(Document(id="rib", organization_id=test_org.id, type="rib", category="autres", status="valid", file_name="RIB.pdf", file_url="/uploads/rib.pdf"))
    ao.add(ProjectDocument(project_id=AO, type="acte_engagement_template", file_name="Acte.docx", file_url="acte.docx"))
    _demander(ao, "exigence", "Joindre un relevé d'identité bancaire.", "candidature")
    ao.add(ChecklistItem(id="seule", project_id=AO, document_type_required="rib", source_kind="vault", status="present", document_group="fournir",
                         linked_document_id="rib", source_exigence_id="exigence"))
    ao.commit()
    assert _zip(client)[0] == ["01_Candidature/01_RIB.pdf"]
    ao.query(ComplianceItem).filter(ComplianceItem.id == "exigence").update({"source_document": "Acte.docx"})
    ao.commit()
    assert _zip(client)[0] == ["02_Offre/01_RIB.pdf"]


def test_les_pieces_sont_numerotees_dans_l_ordre_du_reglement(client, ao, test_org):
    """Les formulaires remplis suivaient toutes les pièces du coffre, dans un ordre que rien ne fixait."""
    _demander(ao, "dc2", "Compléter le formulaire DC2", "candidature", rang=8)
    _refaire(ao, test_org)
    for type_, nom in (("dc2_template", "DC2.pdf"), ("dc1_template", "DC1.pdf"), ("acte_engagement_template", "AE.pdf")):
        _depose(client, _ligne(ao, type_), nom)
    noms, _ = _zip(client)
    assert "02_Offre/01_AE.pdf" in noms        # entre le Kbis et le DC2 au règlement : chaque dossier a ses numéros
    assert [n for n in noms if n.startswith("01_")] == [f"01_Candidature/{n}" for n in ("01_DC1.pdf", "02_Kbis.pdf", "03_DC2.pdf")]


@pytest.mark.parametrize("type_, nom", [("dc1_template", "DC1.pdf"), ("kbis", "Kbis.pdf")])
def test_une_piece_non_concernee_reste_hors_du_dossier_et_y_revient(client, ao, type_, nom):
    if type_ == "dc1_template":
        _depose(client, _ligne(ao, type_), nom)
    for non_concerne in (True, False):
        reponse = client.post(f"/api/projects/{AO}/checklist/{_ligne(ao, type_).id}/non-concerne", json={"non_concerne": non_concerne})
        assert reponse.status_code == 200, reponse.text
        noms, _ = _zip(client)
        assert any(n.endswith(nom) for n in noms) is not non_concerne


def test_une_ancienne_version_que_la_liste_ne_porte_plus_ne_part_pas(client, ao, tmp_path):
    """Les versions remplacées avant cette correction sont encore en base."""
    (tmp_path / "vieux.pdf").write_bytes(b"%PDF-1.4")
    ao.add(ProjectDocument(id="vieux", project_id=AO, type="acte_engagement_template", file_name="AE vieux.pdf",
                           file_url="/uploads/vieux.pdf", is_user_completed=True))
    ao.commit()
    noms, avertissements = _zip(client)
    assert not any("vieux" in n for n in noms)
    assert any("Acte d'engagement" in a for a in avertissements)


def test_l_acte_d_engagement_ne_se_reclame_que_s_il_est_attendu(client, ao):
    def reclame():
        return any("Acte d'engagement" in a for a in _zip(client)[1])
    ligne = _ligne(ao, "acte_engagement_template")
    assert reclame()
    client.post(f"/api/projects/{AO}/checklist/{ligne.id}/non-concerne", json={"non_concerne": True})
    assert not reclame()
    client.post(f"/api/projects/{AO}/checklist/{ligne.id}/non-concerne", json={"non_concerne": False})
    _depose(client, ligne, "AE.pdf")
    assert not reclame()


# ─── Deux dépôts au même moment, et la migration ─────────────────────────────

def test_deux_depots_ensemble_ne_laissent_qu_un_formulaire(base, monkeypatch):  # noqa: F811
    """Deux onglets, ou un double envoi : le second attend le premier, puis le remplace (PostgreSQL). Pendant que le fichier se
    lit, la demande ne garde pas de connexion à la base."""
    tenues = []
    monkeypatch.setattr(candidature.formulaires_remplis, "controler",
                        lambda *a, **k: time.sleep(0.2) or tenues.append(base.kw["bind"].pool.checkedout()))
    monkeypatch.setattr(candidature.formulaires_remplis, "statut_du_depot", lambda piece: time.sleep(0.3) or "present")
    fichier = {"files": {"file": ("DC1.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf")}}
    codes, _ = _ensemble(*[("POST", f"/api/projects/{PID}/checklist/ligne-dc1/upload-completed", fichier)] * 2)
    assert codes == [200, 200]
    assert tenues[0] == 0
    with base() as s:
        [reste] = s.query(ProjectDocument.id).filter(ProjectDocument.is_user_completed.is_(True)).all()
        assert s.get(ChecklistItem, "ligne-dc1").completed_project_doc_id == reste.id


def test_la_migration_0043_deplace_le_motif_et_se_defait(moteur):  # noqa: F811
    spec = importlib.util.spec_from_file_location(
        "m0043", Path(__file__).resolve().parents[1] / "alembic/versions/0043_controle_des_formulaires.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)

    def jouer(fonction):
        with moteur.begin() as c, Operations.context(MigrationContext.configure(c)):
            fonction()

    def lire(requete):
        with moteur.begin() as c:
            return dict(c.execute(sa.text(requete)).all())
    with moteur.begin() as c:
        c.execute(sa.text("INSERT INTO organizations (id, name, plan, billing_provider, billing_country, siret_verified, "
                          "trial_granted) VALUES ('o', 'O', 'free', 'stripe', 'FR', false, true)"))
        c.execute(sa.text("INSERT INTO projects (id, organization_id, name, status) VALUES ('ao', 'o', 'AO', 'en_cours')"))
    jouer(m.downgrade), jouer(m.downgrade)                       # idempotent
    lignes = [("relire", "warning", "Ni votre SIRET…"), ("prete", "present", "Template complété : DC1.pdf"),
              ("prix", "present", "DPGF vérifiée : 12 lignes remplies"), ("nom", "present", "Acte d'engagement (AE)")]
    with moteur.begin() as c:
        for id_, statut, details in lignes:
            c.execute(sa.text("INSERT INTO project_documents (id, project_id, type, file_url, file_name) "
                              "VALUES (:i, 'ao', 'autre', 'u', 'f')"), {"i": f"p-{id_}"})
            c.execute(sa.text("INSERT INTO checklist_items (id, project_id, document_type_required, status, details, "
                              "completed_project_doc_id) VALUES (:i, 'ao', 'dc1_template', :s, :d, :p)"),
                      {"i": id_, "s": statut, "d": details, "p": f"p-{id_}"})
        c.execute(sa.text("INSERT INTO checklist_items (id, project_id, document_type_required, status, details) "
                          "VALUES ('coffre', 'ao', 'kbis', 'warning', 'Extrait Kbis')"))
    jouer(m.upgrade), jouer(m.upgrade)
    assert lire("SELECT id, details FROM checklist_items") == {
        "relire": None, "prete": None, "prix": None, "nom": "Acte d'engagement (AE)", "coffre": "Extrait Kbis"}
    controles = lire("SELECT id, controle FROM project_documents")
    assert {i: json.loads(c) if isinstance(c, str) else c for i, c in controles.items()} == {      # texte, sur SQLite
        "p-relire": {"motif": "Ni votre SIRET…"}, "p-prete": None, "p-prix": None, "p-nom": None}
    jouer(m.downgrade)
    assert lire("SELECT id, details FROM checklist_items")["relire"] == "Ni votre SIRET…"
