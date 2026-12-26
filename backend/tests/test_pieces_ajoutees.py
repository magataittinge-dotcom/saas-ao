"""Le client ajoute lui-même une pièce à la liste : ce que l'analyse n'a pas relevé, ou ce qu'il veut joindre de plus.

Rien ne le permettait : une pièce oubliée par la lecture du règlement ne pouvait pas partir dans l'archive."""
import io

import pytest

import services.pieces_ajoutees as pieces_ajoutees
from models.checklist_item import ChecklistItem
from models.document import Document
from models.project import Project, ProjectDocument
from services.avancement_ao import avancements_par_projet
from tests.pdf_fabrique import pdf_texte
from tests.test_pieces_par_lot import AE, AO, _lignes, _liste, _ouvrir, _refaire, _zip, ao  # noqa: F401
from tests.test_pieces_par_lot import moteur  # noqa: F401 — clés étrangères contrôlées

URL = f"/api/projects/{AO}/checklist"


def _ajouter(client, nom="Planning signé", dossier="offre", origine="fichier", **params):
    reponse = client.post(URL, params=params, json={"nom": nom, "dossier": dossier, "origine": origine})
    assert reponse.status_code == 201, reponse.text
    return reponse.json()


def _deposer(client, ligne, nom="planning.pdf"):
    reponse = client.post(f"{URL}/{ligne['id']}/upload-completed", files={"file": (nom, io.BytesIO(pdf_texte(["Un planning"])), "application/pdf")})
    assert reponse.status_code == 200, reponse.text
    return reponse.json()


def _ajoutees(client):
    return [(l["details"], l["lot"], l["status"], l["depot_nom"]) for l in _liste(client) if l["document_type_required"].startswith("ajout_")]


def _au_coffre(db, org, tmp_path):
    (tmp_path / "qualibat.pdf").write_bytes(b"%PDF-1.4")
    db.add(Document(id="d-q", organization_id=org.id, type="autre", category="documents_legaux", status="valid", file_name="qualibat.pdf",
                    file_url="/uploads/qualibat.pdf"))
    db.commit()


def test_un_fichier_ajoute_part_du_cote_choisi(client, ao):  # noqa: F811
    offre, candidature = _ajouter(client, "  Planning \n signé "), _ajouter(client, "Note d'organisation", "candidature")
    assert (offre["details"], offre["lot"], offre["status"], offre["document_group"], offre["obligation"], offre["phase"]) == (
        "Planning signé", "lot1", "manquant", "completer", "obligatoire", "depot")
    assert _deposer(client, offre)["status"] == "present"        # il ne nomme pas l'entreprise : ce n'est pas un formulaire à relire
    _deposer(client, candidature, "note.pdf")
    noms, _ = _zip(client)
    assert "02_Offre/01_planning.pdf" in noms and any(n.startswith("01_Candidature/") and n.endswith("note.pdf") for n in noms)


def test_une_piece_du_coffre_fort_aussi(client, ao, test_org, tmp_path):  # noqa: F811
    _au_coffre(ao, test_org, tmp_path)
    ligne = _ajouter(client, "Certificat Qualibat", "candidature", "coffre")
    assert (ligne["source_kind"], ligne["document_group"]) == ("vault", "fournir")
    assert client.put(f"{URL}/{ligne['id']}/link", json={"document_id": "d-q"}).status_code == 200
    [lue] = [l for l in _liste(client) if l["id"] == ligne["id"]]
    assert (lue["status"], lue["jointe"], lue["piece_nom"]) == ("present", True, "qualibat.pdf")
    assert any(n.startswith("01_Candidature/") and n.endswith("qualibat.pdf") for n in _zip(client)[0])
    _refaire(ao, test_org)
    [relue] = [l for l in _liste(client) if l["id"] == ligne["id"]]
    assert (relue["linked_document_id"], relue["depose_par"] is not None) == ("d-q", True)


def test_une_nouvelle_lecture_la_garde_avec_ou_sans_fichier(client, ao, test_org):  # noqa: F811
    _ajouter(client, "Plan")
    _ajouter(client, "Plan")                                     # deux pièces de même nom restent deux pièces
    _deposer(client, _ajouter(client, "Planning"))
    avant = {l["id"] for l in _liste(client)}
    for _ in range(2):
        rendues = client.post(f"{URL}/regenerate").json()["items"]
        assert rendues == ao.query(ChecklistItem).filter(ChecklistItem.project_id == AO).count()     # chacune comptée une fois
    assert {l["id"] for l in _liste(client)} == avant
    assert sorted(_ajoutees(client)) == [("Plan", "lot1", "manquant", None)] * 2 + [("Planning", "lot1", "present", "planning.pdf")]


def test_elle_est_celle_du_lot_ouvert(client, ao):  # noqa: F811
    _ajouter(client, "Planning du gros œuvre")
    _ouvrir(client, "lot2")
    assert _ajoutees(client) == []
    refus = client.post(URL, params={"lot": "lot1"}, json={"nom": "Plan", "dossier": "offre", "origine": "fichier"})
    assert refus.status_code == 409 and "Un autre lot est maintenant ouvert" in refus.json()["detail"]
    _ajouter(client, "Planning des façades", lot="lot2")
    assert [(nom, lot) for nom, lot, _, _ in _ajoutees(client)] == [("Planning des façades", "lot2")]


def test_mes_ao_la_compte(client, ao, test_org):  # noqa: F811
    def pieces():
        ao.expire_all()
        return avancements_par_projet(ao, test_org.id, [ao.get(Project, AO)])[AO].pieces
    avant = pieces()
    ligne = _ajouter(client)
    assert (pieces().a_joindre, pieces().pretes) == (avant.a_joindre + 1, avant.pretes)
    _deposer(client, ligne)
    assert (pieces().a_joindre, pieces().pretes) == (avant.a_joindre, avant.pretes + 1)


def test_retiree_son_fichier_part_avec_elle(client, ao, tmp_path):  # noqa: F811
    ligne = _ajouter(client)
    _deposer(client, ligne)
    [fichier] = ao.query(ProjectDocument.file_url).filter_by(project_id=AO, is_user_completed=True).one()
    sur_le_disque = tmp_path / fichier.removeprefix("/uploads/")
    assert sur_le_disque.exists()
    assert client.delete(f"{URL}/{ligne['id']}").status_code == 204
    ao.expire_all()
    assert _ajoutees(client) == [] and not sur_le_disque.exists()
    assert ao.query(ProjectDocument).filter_by(project_id=AO, is_user_completed=True).count() == 0
    assert client.delete(f"{URL}/{ligne['id']}").status_code == 404


def test_retiree_une_piece_du_coffre_fort_y_reste(client, ao, test_org, tmp_path):  # noqa: F811
    _au_coffre(ao, test_org, tmp_path)
    ligne = _ajouter(client, origine="coffre")
    client.put(f"{URL}/{ligne['id']}/link", json={"document_id": "d-q"})
    assert client.delete(f"{URL}/{ligne['id']}").status_code == 204
    ao.expire_all()
    assert ao.get(Document, "d-q").deleted_at is None and (tmp_path / "qualibat.pdf").exists()


def test_retirer_le_fichier_seul_garde_la_ligne(client, ao):  # noqa: F811
    ligne = _deposer(client, _ajouter(client))
    assert client.delete(f"/api/projects/{AO}/documents/{ligne['completed_project_doc_id']}").status_code == 204
    assert _ajoutees(client) == [("Planning signé", "lot1", "manquant", None)]


def test_ce_que_le_dossier_demande_ne_se_retire_pas(client, ao):  # noqa: F811
    [ae] = _lignes(client, AE)
    refus = client.delete(f"{URL}/{ae['id']}")
    assert refus.status_code == 409 and "Non concerné" in refus.json()["detail"]
    assert _lignes(client, AE) == [ae]


@pytest.mark.parametrize("corps", [
    {"nom": "   ", "dossier": "offre", "origine": "fichier"}, {"nom": "x" * 201, "dossier": "offre", "origine": "fichier"},
    {"nom": "Plan", "dossier": "../..", "origine": "fichier"}, {"nom": "Plan", "dossier": "offre", "origine": "ailleurs"},
    {"nom": "Plan", "dossier": "offre", "origine": "fichier", "lot": "lot2"}, {"nom": "Plan"},
])
def test_une_demande_mal_faite_est_refusee(client, ao, corps):  # noqa: F811
    assert client.post(URL, json=corps).status_code == 422
    assert _ajoutees(client) == []


def test_sans_liste_ou_au_dela_du_plafond_elle_ne_s_ajoute_pas(client, ao, monkeypatch):  # noqa: F811
    monkeypatch.setattr(pieces_ajoutees, "PAR_AO", 1)
    _ajouter(client)
    corps = {"nom": "Plan", "dossier": "candidature", "origine": "fichier"}
    refus = client.post(URL, json=corps)
    assert refus.status_code == 409 and "déjà ajouté 1" in refus.json()["detail"]
    ao.query(ChecklistItem).delete()        # le dossier n'est pas encore analysé : sa liste doit pouvoir s'établir
    ao.commit()
    refus = client.post(URL, json=corps)
    assert refus.status_code == 409 and "fin de l’analyse" in refus.json()["detail"]
    assert len(_liste(client)) > 0


def test_retirer_sous_de_vraies_cles_etrangeres(moteur, tmp_path, monkeypatch):  # noqa: F811
    """PostgreSQL refuse d'effacer un fichier que la ligne désigne encore : la ligne d'abord, et le fichier du disque en dernier."""
    import services.file_storage
    from sqlalchemy.orm import sessionmaker

    from models.organization import Organization
    monkeypatch.setattr(services.file_storage, "UPLOADS_ROOT", tmp_path)
    (tmp_path / "plan.pdf").write_bytes(b"%PDF-1.4")
    with sessionmaker(bind=moteur, autoflush=False)() as db:
        db.add(Organization(id="o", name="O"))
        db.flush()
        db.add(Project(id="p", organization_id="o", name="AO"))
        db.flush()
        db.add(ProjectDocument(id="f", project_id="p", type="autre", file_name="plan.pdf", file_url="/uploads/plan.pdf", is_user_completed=True))
        db.flush()
        db.add(ChecklistItem(id="l", project_id="p", document_type_required="ajout_offre", source_kind="dce_template", document_group="completer",
                             completed_project_doc_id="f", status="present", details="Plan"))
        db.commit()
        assert pieces_ajoutees.retirer(db, "autre-ao", "l") is None
        assert pieces_ajoutees.retirer(db, "p", "l") is True
        assert db.query(ChecklistItem).count() == db.query(ProjectDocument).count() == 0
    assert not (tmp_path / "plan.pdf").exists()
