"""Un nom de fichier long n'arrête plus un dépôt.

Un nom de fichier tient en 255 octets sur le disque ; un accent en prend deux et l'identifiant posé devant 37. Vers 200
lettres, l'écriture échouait : erreur 500 pour une pièce seule et, dans une archive, tout le dossier refusé pour un fichier.
Noms inventés, aucun appel extérieur."""
import io
import unicodedata
import zipfile

import pytest

from models.document import Document
from models.organization import Organization
from models.project import Project, ProjectDocument
from services.file_storage import NOM_MAX, _safe_filename, nom_depose
from tests.test_depots_plafonnes import _xlsx
from tests.test_quota_stockage_s06 import PDF, _fichiers, _image, projet  # noqa: F401 (projet : fixture)

PHRASE = "Réhabilitation énergétique de l’école élémentaire, lot n° 3 Charpente et façades à ossature bois, "


def _nom(longueur, extension):
    """Un nom de `longueur` signes, fini par une lettre accentuée : la coupe tombe au milieu d'un signe de deux octets."""
    return (PHRASE * 4)[:longueur - len(extension) - 1] + "é" + extension


def _piece(client, db, nom):
    return client.post("/api/projects/p-sto/documents", files={"file": (nom, PDF, "application/pdf")})


def _archive(client, db, nom):
    flux = io.BytesIO()
    with zipfile.ZipFile(flux, "w") as zf:
        zf.writestr(f"Dossier de consultation/{nom}", PDF)
        zf.writestr("Dossier de consultation/RC.pdf", PDF)
    return client.post("/api/projects/p-sto/documents", files={"file": ("dce.zip", flux.getvalue(), "application/zip")})


def _formulaire(client, db, nom):
    from models.checklist_item import ChecklistItem
    db.add(ChecklistItem(id="l-dc1", project_id="p-sto", document_type_required="dc1_template",
                         source_kind="dce_template", status="manquant"))
    db.commit()
    return client.post("/api/projects/p-sto/checklist/l-dc1/upload-completed", files={"file": (nom, PDF, "application/pdf")})


DEPOTS = {
    "pièce d'un AO": (_piece, ".pdf"),
    "archive": (_archive, ".pdf"),
    "formulaire rempli": (_formulaire, ".pdf"),
    "coffre-fort": (lambda client, db, nom: client.post(
        "/api/documents", files={"file": (nom, PDF, "application/pdf")}, data={"type": "kbis"}), ".pdf"),
    "Mon entreprise": (lambda client, db, nom: client.post(
        "/api/entreprise/depots/kbis", files={"fichiers": (nom, PDF, "application/pdf")}), ".pdf"),
    "tableau des prix rempli": (lambda client, db, nom: client.post(
        "/api/projects/p-sto/dpgf-upload", files={"file": (nom, _xlsx(), "application/octet-stream")}), ".xlsx"),
    "logo de l'entreprise": (lambda client, db, nom: client.post(
        "/api/organizations/me/logo", files={"file": (nom, _image(), "image/png")}), ".png"),
}


@pytest.mark.parametrize("longueur", [200, 255, 300])       # 255 : le plus long que Windows laisse écrire ; 300 : forgé
@pytest.mark.parametrize("depot", DEPOTS)
def test_un_nom_long_est_accepte_et_garde_son_extension(client, db_session, test_org, projet, tmp_path, depot, longueur):  # noqa: F811
    envoyer, extension = DEPOTS[depot]
    nom = _nom(longueur, extension)
    r = envoyer(client, db_session, nom)
    assert r.status_code == 200, r.text
    db_session.expire_all()
    noms = [n for (n,) in db_session.query(ProjectDocument.file_name)] + [n for (n,) in db_session.query(Document.file_name)]
    noms += [n for (n,) in db_session.query(Project.dpgf_remplie_name) if n]
    range_, = [n for n in noms if n != "RC.pdf"]
    assert range_ == nom if longueur <= NOM_MAX else 240 < len(range_) <= NOM_MAX
    assert range_.startswith(PHRASE) and range_.endswith(extension)
    ecrits = [f for f in _fichiers(tmp_path) if not f.name.endswith("RC.pdf")]
    assert len(ecrits) == 1 and ecrits[0].suffix == extension and PHRASE[:40] in ecrits[0].name


def test_un_nom_long_n_empeche_pas_les_autres_pieces_de_l_archive(client, db_session, test_org, projet):  # noqa: F811
    r = _archive(client, db_session, _nom(240, ".pdf"))
    assert r.json()["extracted_count"] == 2 and "warnings" not in r.json()


def test_le_nom_sur_le_disque_tient_avec_son_identifiant():
    for nom in (_nom(300, ".xlsx"), "é" * 5000 + ".pdf", "a" * 5000, "sans point " * 60 + ". Et la suite sans extension" * 9):
        court = _safe_filename(nom)
        assert len(court.encode()) <= 180 and "\ufffd" not in court
    assert _safe_filename(_nom(300, ".xlsx")).endswith(".xlsx")
    assert _safe_filename("CCTP lot 2.pdf") == "CCTP lot 2.pdf"


def test_le_meme_nom_d_un_mac_et_d_un_pc():
    du_mac = unicodedata.normalize("NFD", "Règlement de la consultation.pdf")
    assert du_mac != "Règlement de la consultation.pdf"
    assert nom_depose(du_mac) == nom_depose("Règlement de la consultation.pdf") == "Règlement de la consultation.pdf"
    assert nom_depose("  RC\x00\n.pdf ") == "RC.pdf" and nom_depose(None) == nom_depose("") == ""


def test_un_nom_de_mac_dans_une_archive_est_recompose(client, db_session, test_org, projet):  # noqa: F811
    assert _archive(client, db_session, unicodedata.normalize("NFD", "Pièces écrites.pdf")).status_code == 200
    assert {n for (n,) in db_session.query(ProjectDocument.file_name)} == {"RC.pdf", "Pièces écrites.pdf"}


def test_l_adresse_d_un_fichier_au_nom_long_tient_dans_sa_colonne(client, db_session, test_org, projet):  # noqa: F811
    client.post("/api/organizations/me/logo", files={"file": (_nom(255, ".png"), _image(), "image/png")})
    db_session.expire_all()
    assert 0 < len(db_session.get(Organization, test_org.id).logo_url) <= 500
