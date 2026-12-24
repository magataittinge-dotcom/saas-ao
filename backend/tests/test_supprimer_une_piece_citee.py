"""Supprimer une pièce du dossier que la liste des pièces à fournir désigne (trame DC1, formulaire rempli).

Après une analyse, la checklist pointe sur les trames du dossier par une clé étrangère. La route effaçait le fichier,
puis la base refusait d'effacer la ligne : erreur à l'écran, et une pièce restée dans la liste sans son fichier. Les
essais sur SQLite ne le voyaient pas (clés étrangères non contrôlées) : elles le sont ici, puis PostgreSQL."""
import threading

import pytest
from sqlalchemy.orm import sessionmaker

import routers.projects as projets
from database import Base
from models.checklist_item import ChecklistItem
from models.compliance_item import ComplianceItem
from models.document import Document
from models.organization import Organization
from models.project import Project, ProjectDocument
from models.user import User
from schemas.project import PiecesASupprimer
from services import checklist_builder
from tests.test_purge_ao_audit_9 import moteur  # noqa: F401 — SQLite à clés contrôlées, puis PostgreSQL

ORG, AO = "org-piece", "ao-piece"


@pytest.fixture
def monde(moteur, tmp_path, monkeypatch):  # noqa: F811
    import services.file_storage as fs
    monkeypatch.setattr(fs, "UPLOADS_ROOT", tmp_path)
    db = sessionmaker(bind=moteur, autoflush=False)()
    db.add(Organization(id=ORG, name="Essai"))
    db.commit()
    utilisateur = User(id="u-piece", organization_id=ORG, email="essai@exemple.fr", clerk_id="c-piece", name="Essai")
    db.add_all([utilisateur, Project(id=AO, organization_id=ORG, name="AO")])
    db.commit()
    try:
        yield db, utilisateur, tmp_path
    finally:
        db.close()


def _piece(monde, ident, type_="dc1_template", **champs):
    db, _, racine = monde
    dossier = racine / "projects" / AO / "dce"
    dossier.mkdir(parents=True, exist_ok=True)
    (dossier / f"{ident}.docx").write_bytes(b"docx")
    (dossier / f"{ident}.pdf").write_bytes(b"apercu")
    db.add(ProjectDocument(id=ident, project_id=AO, type=type_, file_name=f"{ident}.docx",
                           file_url=f"/uploads/projects/{AO}/dce/{ident}.docx",
                           pdf_preview_url=f"/uploads/projects/{AO}/dce/{ident}.pdf", **champs))
    db.commit()


def _exigence_dc1(monde):
    db = monde[0]
    db.add(ComplianceItem(project_id=AO, exigence_text="Lettre de candidature DC1 complétée et signée",
                          category="candidature", priority="obligatoire", status="non_couvert", lot="_commun"))
    db.commit()
    checklist_builder.generate_checklist_from_db(db, AO, ORG)
    return _ligne(db)


def _ligne(db):
    db.expire_all()
    return db.query(ChecklistItem).filter(ChecklistItem.project_id == AO,
                                          ChecklistItem.document_type_required == "dc1_template").one()


def _supprimer(monde, ident):
    db, utilisateur, _ = monde
    projets.delete_project_document.__wrapped__(None, AO, ident, user=utilisateur, db=db)
    db.expire_all()


def _fichiers(monde):
    return sorted(f.name for f in monde[2].rglob("*") if f.is_file())


def test_une_trame_citee_se_supprime(monde):
    _piece(monde, "dc1")
    assert _exigence_dc1(monde).template_project_doc_id == "dc1"

    _supprimer(monde, "dc1")

    assert monde[0].query(ProjectDocument).count() == 0
    assert _fichiers(monde) == []                               # la pièce et son aperçu PDF
    ligne = _ligne(monde[0])
    assert (ligne.template_project_doc_id, ligne.status) == (None, "manquant")


def test_l_autre_version_de_la_trame_la_remplace(monde):
    """L'acheteur publie un DC1 corrigé, les deux sont dans le dossier : une fois l'ancien supprimé, la ligne mène au bon."""
    _piece(monde, "dc1")
    _exigence_dc1(monde)
    _piece(monde, "dc1-v2")
    _supprimer(monde, "dc1")
    assert _ligne(monde[0]).template_project_doc_id == "dc1-v2"


def test_un_formulaire_rempli_supprime_redevient_a_fournir(monde):
    db, utilisateur, _ = monde
    _piece(monde, "dc1")
    ligne = _exigence_dc1(monde)
    intitule = ligne.details
    _piece(monde, "rempli", is_user_completed=True)
    ligne.completed_project_doc_id, ligne.status = "rempli", "present"
    ligne.details = "Template complété : rempli.docx"
    ligne.signature_confirmed = True
    ligne.marquer_depose(utilisateur)
    db.commit()

    _supprimer(monde, "rempli")

    ligne = _ligne(db)
    assert (ligne.completed_project_doc_id, ligne.status, ligne.depose_le, ligne.depose_par_id) == (None, "manquant", None, None)
    assert (ligne.template_project_doc_id, ligne.details) == ("dc1", intitule)


@pytest.mark.parametrize("statut, attendu", [("present", "manquant"), ("non_applicable", "non_applicable")])
def test_sans_exigence_en_base_la_ligne_est_quand_meme_juste(monde, statut, attendu):
    """AO ancien, liste impossible à refaire : la suppression passe et la ligne dit vrai."""
    db, utilisateur, _ = monde
    _piece(monde, "rempli", is_user_completed=True)
    ligne = ChecklistItem(project_id=AO, document_type_required="dc1_template", source_kind="dce_template",
                          completed_project_doc_id="rempli", status=statut)
    ligne.marquer_depose(utilisateur)
    db.add(ligne)
    db.commit()
    _supprimer(monde, "rempli")
    ligne = _ligne(db)
    assert (ligne.completed_project_doc_id, ligne.status, ligne.depose_le) == (None, attendu, None)


def test_une_piece_non_citee_ne_refait_pas_la_liste(monde, monkeypatch):
    _piece(monde, "dc1")
    _exigence_dc1(monde)
    _piece(monde, "plan", type_="plan")
    monkeypatch.setattr(projets, "generate_checklist_from_db", lambda *a: pytest.fail("la liste n'avait pas à être refaite"))
    _supprimer(monde, "plan")
    assert _fichiers(monde) == ["dc1.docx", "dc1.pdf"]


def test_une_liste_qui_ne_se_refait_pas_n_empeche_pas_la_suppression(monde, monkeypatch, caplog):
    _piece(monde, "dc1")
    _exigence_dc1(monde)

    def _panne(*a):
        raise RuntimeError("Entreprise Martin")
    monkeypatch.setattr(projets, "generate_checklist_from_db", _panne)
    _supprimer(monde, "dc1")
    assert monde[0].query(ProjectDocument).count() == 0 and _fichiers(monde) == []
    assert _ligne(monde[0]).template_project_doc_id is None
    assert "Liste des pièces non refaite" in caplog.text and "Martin" not in caplog.text


def test_la_base_refuse_le_fichier_reste(monde, monkeypatch):
    """La ligne d'abord, les fichiers ensuite : ce que la base refuse d'effacer garde son fichier."""
    _piece(monde, "dc1")
    _exigence_dc1(monde)
    monkeypatch.setattr(projets, "lacher_les_pieces", lambda *a: False)
    with pytest.raises(Exception, match="(?i)foreign key"):
        _supprimer(monde, "dc1")
    monde[0].rollback()
    assert _fichiers(monde) == ["dc1.docx", "dc1.pdf"]


def test_un_fichier_qui_resiste_ne_fait_pas_echouer(monde, monkeypatch, caplog):
    _piece(monde, "dc1")

    def _refus(self, url):
        raise PermissionError(13, "Permission denied", "/srv/uploads/projects/nom-de-client.docx")
    monkeypatch.setattr(projets.FileStorage, "delete_local", _refus)
    _supprimer(monde, "dc1")
    assert monde[0].query(ProjectDocument).count() == 0
    assert "resté sur le disque" in caplog.text and "nom-de-client" not in caplog.text


def test_une_suppression_attend_la_liste_en_train_de_se_refaire(monde, moteur):  # noqa: F811
    """« Actualiser » a déjà réécrit la ligne vers la pièce, sans avoir validé : la suppression attend, puis lâche la
    NOUVELLE ligne. Sans le verrou, elle modifiait l'ancienne, disparue entre-temps, et échouait (PostgreSQL)."""
    if moteur.dialect.name != "postgresql":
        pytest.skip("verrou consultatif : PostgreSQL seulement")
    _piece(monde, "dc1")
    _exigence_dc1(monde)
    monde[0].commit()
    ecrite, valider, issue = threading.Event(), threading.Event(), []

    def _actualiser():
        autre = sessionmaker(bind=moteur, autoflush=False)()
        valide = autre.commit

        def _commit():
            autre.flush()
            ecrite.set()
            valider.wait(10)
            valide()
        autre.commit = _commit
        try:
            issue.append(checklist_builder.generate_checklist_from_db(autre, AO, ORG))
        finally:
            autre.close()
    fil = threading.Thread(target=_actualiser)
    fil.start()
    assert ecrite.wait(10)
    threading.Timer(0.3, valider.set).start()

    _supprimer(monde, "dc1")

    fil.join(10)
    assert issue == [1]
    assert monde[0].query(ProjectDocument).count() == 0
    assert _ligne(monde[0]).template_project_doc_id is None


def test_toutes_les_cles_vers_une_piece_sont_connues():
    """Une nouvelle colonne qui désigne une pièce du dossier : ``lacher_les_pieces`` doit la connaître, sinon supprimer échoue."""
    import models  # noqa: F401 — toutes les tables enregistrées
    colonnes = {f"{t.name}.{fk.parent.name}" for t in Base.metadata.sorted_tables for fk in t.foreign_keys
                if fk.column.table.name == "project_documents"}
    assert colonnes == {"checklist_items.template_project_doc_id", "checklist_items.completed_project_doc_id"}


def test_le_coffre_fort_garde_sa_copie(monde):
    """Une pièce rangée au coffre est une copie : supprimer celle de l'AO ne la touche pas."""
    db, _, racine = monde
    _piece(monde, "kbis", type_="autre")
    (racine / "organizations").mkdir()
    (racine / "organizations/kbis.pdf").write_bytes(b"copie")
    db.add(Document(organization_id=ORG, type="kbis", file_name="kbis.pdf", file_url="/uploads/organizations/kbis.pdf"))
    db.commit()
    _supprimer(monde, "kbis")
    assert _fichiers(monde) == ["kbis.pdf"] and db.query(Document).count() == 1


# ── « Tout supprimer » : une seule demande ───────────────────────────────────

def _tout_supprimer(monde, *pieces):
    db, utilisateur, _ = monde
    projets.delete_project_documents.__wrapped__(None, AO, PiecesASupprimer(pieces=list(pieces)), user=utilisateur, db=db)
    db.expire_all()


def test_tout_un_dossier_se_supprime_en_une_fois(monde, monkeypatch):
    db, utilisateur, _ = monde
    _piece(monde, "dc1")
    _piece(monde, "rempli", is_user_completed=True)
    _piece(monde, "rc", type_="rc")
    ligne = _exigence_dc1(monde)
    assert (ligne.template_project_doc_id, ligne.completed_project_doc_id) == ("dc1", "rempli")
    db.get(Project, AO).lots_detectes = [{"id": "lot1", "nom": "Lot 1"}]
    db.commit()
    refaites = []
    refaire = projets.generate_checklist_from_db
    monkeypatch.setattr(projets, "generate_checklist_from_db", lambda *a: (refaites.append(a[1]), refaire(*a)))

    _tout_supprimer(monde, "dc1", "rempli", "rc")

    assert db.query(ProjectDocument).count() == 0 and _fichiers(monde) == []
    ligne = _ligne(db)
    assert (ligne.template_project_doc_id, ligne.completed_project_doc_id, ligne.status) == (None, None, "manquant")
    assert refaites == [AO]                                     # une fois, pas une par pièce
    assert not db.get(Project, AO).lots_detectes                # les lots se cherchent de nouveau


def test_ce_que_l_ecran_ne_montrait_pas_reste(monde):
    """Une pièce ajoutée entre-temps, celle d'un autre AO : ni l'une ni l'autre n'était dans la demande de cet AO."""
    db, _, _ = monde
    db.add(Project(id="ao-voisin", organization_id=ORG, name="Voisin"))
    db.commit()
    db.add(ProjectDocument(id="voisine", project_id="ao-voisin", type="rc", file_name="RC.pdf", file_url="/uploads/x.pdf"))
    _piece(monde, "affichee")
    _piece(monde, "ajoutee-depuis")
    _tout_supprimer(monde, "affichee", "voisine")
    assert {i for (i,) in db.query(ProjectDocument.id)} == {"voisine", "ajoutee-depuis"}


def test_une_demande_rejouee_ne_fait_rien(monde, monkeypatch):
    _piece(monde, "dc1")
    _tout_supprimer(monde, "dc1")
    monkeypatch.setattr(projets, "_retirer_pieces", lambda *a: pytest.fail("il n'y avait plus rien à supprimer"))
    _tout_supprimer(monde, "dc1")


def test_le_dossier_d_une_autre_entreprise_repond_404(client, db_session):
    db_session.add(Organization(id="org-autre", name="Autre"))
    db_session.add(Project(id="ao-autre", organization_id="org-autre", name="AO"))
    db_session.commit()
    db_session.add(ProjectDocument(id="piece-autre", project_id="ao-autre", type="rc", file_name="RC.pdf", file_url="x"))
    db_session.commit()
    assert client.post("/api/projects/ao-autre/documents/supprimer", json={"pieces": ["piece-autre"]}).status_code == 404
    assert client.delete("/api/projects/ao-autre/documents/piece-autre").status_code == 404
    assert db_session.query(ProjectDocument).count() == 1


@pytest.mark.parametrize("pieces", [[], ["x"] * 5001, ["x" * 65]])
def test_une_demande_demesuree_est_refusee(client, db_session, test_org, pieces):
    db_session.add(Project(id="ao-x", organization_id=test_org.id, name="AO"))
    db_session.commit()
    assert client.post("/api/projects/ao-x/documents/supprimer", json={"pieces": pieces}).status_code == 422
