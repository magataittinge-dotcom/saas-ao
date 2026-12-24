"""Un formulaire rempli par l'entreprise (DC1, acte d'engagement, tableau de prix) n'est pas une pièce de l'acheteur.

Rangé dans la même table que le dossier reçu, il était traité comme lui : montré à l'écran Dépôt et emporté par « Tout
supprimer », lu en arrière-plan (les prix de l'entreprise restaient en base), fouillé pour y trouver des lots, compté dans les
pièces à analyser ; et « Voir dans le dossier » ouvrait le formulaire de l'entreprise quand il portait le nom de la trame."""
import ast
import io
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import routers.projects as projets
from models.checklist_item import ChecklistItem
from models.compliance_item import ComplianceItem
from models.project import Project, ProjectDocument
from services import ancres_projet, lecture_pieces, run_reconciliation
from services.checklist_builder import generate_checklist_from_db
from tests.pdf_fabrique import pdf_texte

AO = "ao-remplis"
RC = "Règlement de la consultation. Le marché est alloti.\nLot 1 : Gros œuvre\nLot 2 : Peinture\n" * 3


@pytest.fixture
def ao(client, db_session, test_org, tmp_path, monkeypatch):
    """Un AO : règlement, trame d'acte d'engagement, et cet acte rempli par l'entreprise SOUS LE MÊME NOM, déposé il y a une
    heure (au-delà, une pièce que personne ne lit repart en lecture)."""
    import routers.candidature
    import services.file_storage
    for module in (routers.candidature, services.file_storage):
        monkeypatch.setattr(module, "UPLOADS_ROOT", tmp_path)
    hier = datetime.utcnow() - timedelta(hours=1)
    db_session.add(Project(id=AO, organization_id=test_org.id, name="AO", processing_status="ready"))
    db_session.commit()
    db_session.add_all([
        ProjectDocument(id="rc", project_id=AO, type="rc", file_name="RC.pdf", file_url="/uploads/rc.pdf",
                        extracted_text=RC, uploaded_at=hier),
        ProjectDocument(id="ae", project_id=AO, type="acte_engagement_template", file_name="Acte d'engagement.pdf",
                        file_url="/uploads/ae.pdf", extracted_text="Acte d'engagement à compléter. " * 5, uploaded_at=hier),
        ProjectDocument(id="ae-rempli", project_id=AO, type="acte_engagement_template", file_name="Acte d'engagement.pdf",
                        file_url=f"/uploads/projects/{AO}/completed/ae.pdf", uploaded_at=hier, is_user_completed=True),
        ChecklistItem(id="ligne", project_id=AO, document_type_required="acte_engagement_template", document_group="completer",
                      source_kind="dce_template", template_project_doc_id="ae", completed_project_doc_id="ae-rempli",
                      status="present", details="Acte d'engagement"),
    ])
    db_session.commit()
    fichier = tmp_path / "projects" / AO / "completed" / "ae.pdf"
    fichier.parent.mkdir(parents=True)
    fichier.write_bytes(pdf_texte(["Acte d'engagement", "Montant : 123 456 euros"]))
    return db_session


def _lire(client, chemin):
    reponse = client.get(f"/api/projects/{AO}{chemin}")
    assert reponse.status_code == 200, reponse.text
    return reponse.json()


# ─── À l'écran Dépôt ─────────────────────────────────────────────────────────

def test_l_ecran_depot_montre_le_dossier_recu(client, ao):
    assert {d["id"] for d in _lire(client, "/documents")} == {"rc", "ae"}


def test_deposer_puis_retirer_un_formulaire_ne_change_pas_le_dossier_recu(client, ao, test_org):
    """Dépôt et retrait par les vraies routes : ni pièce de plus à lire, ni recherche des lots à refaire."""
    lots = [{"id": "lot1", "nom": "Gros œuvre"}, {"id": "lot2", "nom": "Peinture"}]
    ao.get(Project, AO).lots_detectes = lots
    ao.commit()
    depot = client.post(f"/api/projects/{AO}/checklist/ligne/upload-completed", files={
        "file": ("AE signé.pdf", io.BytesIO(pdf_texte([f"Candidat : {test_org.name}"])), "application/pdf")})
    assert depot.status_code == 200, depot.text
    rempli = depot.json()["completed_project_doc_id"]
    assert (len(_lire(client, "/documents")), _lire(client, "/extraction-status")["total"]) == (2, 2)

    assert client.delete(f"/api/projects/{AO}/documents/{rempli}").status_code == 204

    ao.expire_all()
    assert ao.get(Project, AO).lots_detectes == lots
    assert ao.get(ProjectDocument, rempli) is None
    assert ao.get(ChecklistItem, "ligne").completed_project_doc_id is None


def test_la_ligne_nomme_le_fichier_depose_meme_a_relire(client, ao):
    """L'écran Pièces le nomme pour le voir, le retirer ou le remplacer, qu'il soit prêt ou « À relire »."""
    for statut in ("present", "warning"):
        ao.get(ChecklistItem, "ligne").status = statut
        ao.commit()
        assert [ligne["depot_nom"] for ligne in _lire(client, "/checklist")] == ["Acte d'engagement.pdf"]
    ao.get(ChecklistItem, "ligne").completed_project_doc_id = None
    ao.commit()
    assert [ligne["depot_nom"] for ligne in _lire(client, "/checklist")] == [None]


def test_le_type_d_un_formulaire_rempli_ne_se_change_pas(client, ao):
    """Son type est celui de la ligne où il est déposé : la liste du Dépôt, seule à le proposer, ne le montre plus."""
    assert client.patch(f"/api/projects/{AO}/documents/ae-rempli", json={"type": "rc"}).status_code == 404


# ─── La lecture en arrière-plan ──────────────────────────────────────────────

def test_un_formulaire_rempli_n_est_ni_attendu_ni_lu(client, ao, monkeypatch):
    relues = []
    monkeypatch.setattr(lecture_pieces, "relire", lambda projet, pieces, lire: relues.extend(pieces))
    etat = _lire(client, "/extraction-status")
    assert (etat["ready"], etat["total"], etat["extracted"]) == (True, 2, 2)
    assert relues == []


def test_un_formulaire_rempli_sans_texte_ne_se_signale_pas_illisible(client, ao):
    ao.get(ProjectDocument, "ae-rempli").extraction_warning = "Document scanné"
    ao.commit()
    assert _lire(client, "/extraction-status")["warnings"] == []


@pytest.mark.parametrize("statut", ["extracting_text", "extracting_zip"])
def test_la_reprise_au_demarrage_ne_lit_pas_les_formulaires(ao, statut):
    ao.get(Project, AO).processing_status = statut
    ao.commit()
    repris = []
    run_reconciliation.reconcile_orphan_runs(ao, relancer_extraction=lambda projet, pieces: repris.append(pieces))
    ao.expire_all()
    assert (repris, ao.get(Project, AO).processing_status) == ([], "ready")
    assert ao.get(ProjectDocument, "ae-rempli").extraction_warning is None


def test_la_reprise_sans_relecture_ne_marque_pas_les_formulaires(ao):
    """Sans fil de reprise, une pièce non lue dit « à redéposer » : jamais le formulaire, que personne ne lit."""
    ao.get(ProjectDocument, "rc").extracted_text = None
    ao.get(Project, AO).processing_status = "extracting_text"
    ao.commit()
    run_reconciliation.reconcile_orphan_runs(ao, relancer_extraction=None)
    ao.expire_all()
    assert ao.get(ProjectDocument, "rc").extraction_warning
    assert ao.get(ProjectDocument, "ae-rempli").extraction_warning is None


def test_un_formulaire_rempli_volumineux_n_est_pas_relu_au_demarrage(ao):
    ao.get(ProjectDocument, "ae-rempli").extracted_text = "[document volumineux - lecture en cours]"
    ao.commit()
    repris = []
    run_reconciliation.reconcile_orphan_runs(ao, relancer_extraction=lambda projet, pieces: repris.append(pieces))
    assert repris == []


def test_une_archive_coupee_ne_se_croit_pas_recue_pour_un_formulaire(ao):
    """Aucune pièce reçue : l'AO dit de redéposer l'archive, même si un formulaire rempli est là."""
    ao.query(ProjectDocument).filter(ProjectDocument.is_user_completed.is_(False)).delete()
    ao.get(Project, AO).processing_status = "extracting_zip"
    ao.commit()
    run_reconciliation.reconcile_orphan_runs(ao, relancer_extraction=lambda *a: None)
    ao.expire_all()
    assert ao.get(Project, AO).processing_status == "error"


# ─── Les lots ────────────────────────────────────────────────────────────────

def test_les_lots_se_cherchent_dans_le_seul_dossier_recu(client, ao):
    """Jusqu'au résultat : il n'est gardé que si les pièces lues sont encore celles du dossier (`_ranger_lots`)."""
    rempli = ao.get(ProjectDocument, "ae-rempli")
    rempli.type, rempli.file_name, rempli.extracted_text = "autre", "Lot 9 Serrurerie.pdf", "Lot 9 : Serrurerie\n" * 9
    ao.commit()
    _lire(client, "/lots?sans_ia=1")
    import threading
    for fil in [f for f in threading.enumerate() if f.name.startswith("synorix-lots-")]:
        fil.join(30)
    ao.expire_all()
    assert [lot["id"] for lot in ao.get(Project, AO).lots_detectes or []] == ["lot1", "lot2"]


def test_un_ao_sans_dossier_recu_le_dit(client, ao):
    ao.query(ProjectDocument).filter(ProjectDocument.is_user_completed.is_(False)).delete()
    ao.commit()
    for methode, chemin, corps in (("GET", "/lots", None), ("POST", "/analyze/estimation", {}),
                                   ("POST", "/memoire/generate", {})):
        reponse = client.request(methode, f"/api/projects/{AO}{chemin}", json=corps)
        assert (reponse.status_code, "document" in reponse.json()["detail"].lower()) == (400, True), (chemin, reponse.text)


# ─── Les sources ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("cite", ["Acte d'engagement.pdf", "AE p. 2"])
def test_voir_dans_le_dossier_ouvre_la_piece_de_l_acheteur(ao, cite):
    exigence = ComplianceItem(project_id=AO, exigence_text="Délai", category="offre", priority="obligatoire",
                              status="non_couvert", source_document=cite)
    ao.add(exigence)
    # l'ordre de lecture ne doit rien décider : la trame est réécrite après le formulaire
    trame = ao.get(ProjectDocument, "ae")
    ao.expunge(trame)
    ao.query(ProjectDocument).filter(ProjectDocument.id == "ae").delete()
    ao.add(ProjectDocument(id="ae-2", project_id=AO, type=trame.type, file_name=trame.file_name, file_url=trame.file_url))
    ao.commit()
    assert ancres_projet.piece_de(ao, exigence).id == "ae-2"


def test_l_export_rend_la_trame_de_l_acheteur_pas_le_tableau_rempli(client, ao, test_org):
    """« Télécharger la trame » rendait le tableau rempli, avec les prix de l'entreprise, dès qu'il était rangé avant elle."""
    ao.add_all([
        ProjectDocument(id="dpgf-rempli", project_id=AO, type="dpgf_template", file_name="DPGF.xlsx",
                        file_url="/uploads/rempli.xlsx", is_user_completed=True),
        ProjectDocument(id="dpgf-trame", project_id=AO, type="dpgf_template", file_name="DPGF.xlsx", file_url="/uploads/trame.xlsx"),
    ])
    ao.commit()

    def trames():
        generate_checklist_from_db(ao, AO, test_org.id)
        return [l["template_project_doc_id"] for l in _lire(client, "/export/detail")["checklist_items"]
                if l["document_type_required"] == "dpgf_template"]
    assert trames() == ["dpgf-trame"]
    ao.query(ChecklistItem).filter(ChecklistItem.template_project_doc_id == "dpgf-trame").delete()
    ao.query(ProjectDocument).filter(ProjectDocument.id == "dpgf-trame").delete()
    ao.commit()
    assert trames() == []


# ─── Toute nouvelle lecture du dossier choisit ───────────────────────────────

RACINE = Path(projets.__file__).resolve().parents[1]
_AVEC_LES_REMPLIS = {
    ("main.py", "_backfill_project_doc_types"): "reprise unique des anciens types",
    ("main.py", "_backfill_filename_encoding"): "reprise unique des anciens noms",
    ("routers/candidature.py", "_avec_le_fait_jointe"): "plan du ZIP : les formulaires remplis y partent",
    ("routers/controle_depot.py", "controle_des_fichiers"): "contrôle des fichiers qui partent",
    ("routers/export.py", "get_export_detail"): "plan du ZIP",
    ("routers/export.py", "export_zip"): "plan du ZIP",
    ("services/stockage.py", "occupation"): "place prise sur le disque, formulaires compris",
}


def _lectures_du_dossier():
    for fichier in sorted([RACINE / "main.py", *RACINE.glob("routers/*.py"), *RACINE.glob("services/**/*.py"),
                           *RACINE.glob("tasks/*.py"), *RACINE.glob("scripts/*.py")]):
        source = fichier.read_text(encoding="utf-8")
        arbre = ast.parse(source)
        parent = {enfant: noeud for noeud in ast.walk(arbre) for enfant in ast.iter_child_nodes(noeud)}
        for noeud in ast.walk(arbre):
            if not (isinstance(noeud, ast.Call) and isinstance(noeud.func, ast.Attribute) and noeud.func.attr == "query"
                    and any(isinstance(n, ast.Name) and n.id == "ProjectDocument" for a in noeud.args for n in ast.walk(a))):
                continue
            chaine = noeud          # db.query(…).options(…).filter(…).all()
            while isinstance(parent.get(chaine), ast.Attribute) or (
                    isinstance(parent.get(chaine), ast.Call) and parent[chaine].func is chaine):
                chaine = parent[chaine]
            fonction = noeud
            while fonction in parent and not isinstance(fonction, (ast.FunctionDef, ast.AsyncFunctionDef)):
                fonction = parent[fonction]
            yield (str(fichier.relative_to(RACINE)), getattr(fonction, "name", ""), noeud.lineno,
                   ast.get_source_segment(source, chaine) or "")


def test_toute_lecture_du_dossier_dit_si_elle_veut_les_formulaires_remplis():
    """`services/pieces_recues.py` rend les pièces de l'acheteur. Une requête directe désigne ses pièces par leur identifiant,
    choisit avec `is_user_completed`, ou figure ci-dessus avec sa raison."""
    par_identifiant = ("ProjectDocument.id ==", "ProjectDocument.id.in_(")
    lectures = list(_lectures_du_dossier())
    assert len(lectures) > 20
    muettes = {(fichier, fonction): ligne for fichier, fonction, ligne, texte in lectures
               if "is_user_completed" not in texte and not any(m in texte for m in par_identifiant)}
    assert set(muettes) - set(_AVEC_LES_REMPLIS) == set(), "passer par services/pieces_recues.py"
    assert set(_AVEC_LES_REMPLIS) - set(muettes) == set(), "à retirer de la liste"
