"""Une attestation photographiée part en PDF dans le dossier de réponse (services/image_en_pdf.py). Images fabriquées ici."""
import io
import zipfile
from datetime import timedelta

import pytest
from PIL import Image
from pypdf import PdfReader

from models.document import Document
from models.project import ProjectDocument
from services import image_en_pdf
from services.heure_paris import aujourdhui
from services.image_en_pdf import ImageIllisible, en_pdf, est_une_image
from tests.test_candidature_upload import _make_dce_item, _make_project, _make_template
from tests.test_pieces_du_coffre_pretes import PID, _ligne, _piece, uploads  # noqa: F401  (uploads : fixture)


def _photo(chemin, taille=(300, 200), mode="RGB", couleur=None, orientation=None, **options):
    image = Image.new(mode, taille, couleur if couleur is not None else {"RGB": (200, 30, 30), "L": 90}.get(mode))
    if orientation:
        exif = Image.Exif()
        exif[0x0112] = orientation
        options["exif"] = exif
    image.save(chemin, **options)
    return chemin


def _lue(octets):
    lecteur = PdfReader(io.BytesIO(octets), strict=True)
    page, = lecteur.pages
    image, = page.images
    return page, image.image


@pytest.mark.parametrize("taille, orientation, feuille, tournee", [
    ((200, 300), None, (595, 842), 0), ((300, 200), None, (842, 595), 0),
    ((300, 200), 6, (842, 595), 90),                 # tenu debout, l'appareil range l'image couchée : la page se redresse
    ((300, 200), 8, (842, 595), 270), ((300, 200), 3, (842, 595), 180)])
def test_une_photo_jpeg_garde_ses_octets_et_se_lit_a_l_endroit(tmp_path, taille, orientation, feuille, tournee):
    photo = _photo(tmp_path / "kbis.JPG", taille, orientation=orientation, format="JPEG")
    pdf = en_pdf(photo)
    page, image = _lue(pdf)
    assert photo.read_bytes() in pdf                                                    # aucune recompression
    assert (image.size, tuple(map(int, page.mediabox[2:])), page.get("/Rotate")) == (taille, feuille, tournee)


@pytest.mark.parametrize("mode, couleur, attendue", [
    ("RGB", (10, 200, 30), (10, 200, 30)), ("L", 90, (90, 90, 90)), ("1", 1, (255, 255, 255)), ("RGBA", (0, 0, 0, 0), (255, 255, 255)),
    ("LA", (0, 255), (0, 0, 0)), ("P", 0, None)])
def test_un_png_se_redessine_sur_fond_blanc(tmp_path, mode, couleur, attendue):
    _page, image = _lue(en_pdf(_photo(tmp_path / "scan.png", mode=mode, couleur=couleur)))
    assert image.size == (300, 200)
    assert attendue is None or image.convert("RGB").getpixel((5, 5)) == attendue


def test_une_photo_en_miroir_ou_en_quadrichromie_se_redessine(tmp_path):
    page, image = _lue(en_pdf(_photo(tmp_path / "miroir.jpg", orientation=5)))
    assert (image.size, page.get("/Rotate")) == ((200, 300), 0)
    assert _lue(en_pdf(_photo(tmp_path / "cmjn.jpg", mode="CMYK", couleur=(0, 0, 0, 0))))[1].convert("RGB").getpixel((5, 5)) == (255, 255, 255)


def test_l_image_tient_dans_la_feuille_et_la_remplit(tmp_path):
    page, _image = _lue(en_pdf(_photo(tmp_path / "large.jpg", (4000, 100))))
    large, haut, x, y = (float(v) for i, v in enumerate(page.get_contents().get_data().split()[1:7]) if i not in (1, 2))
    assert (large, x) == (842 - 36, 18) and haut < 21 and abs(2 * y + haut - 595) < 0.1


def test_illisible_ou_trop_grande_elle_le_dit(tmp_path, monkeypatch):
    (tmp_path / "abimee.png").write_bytes(b"\x89PNG\r\n\x1a\nabimee")
    with pytest.raises(ImageIllisible):
        en_pdf(tmp_path / "abimee.png")
    monkeypatch.setattr(image_en_pdf, "PIXELS_MAX", 1000)
    with pytest.raises(ImageIllisible, match="trop de pixels"):
        en_pdf(_photo(tmp_path / "geante.png"))
    assert en_pdf(_photo(tmp_path / "geante.jpg"))                                       # jamais décodée : pas de limite
    assert [est_une_image(tmp_path / nom) for nom in ("a.JPEG", "a.png", "a.pdf", "a")] == [True, True, False, False]


def _au_coffre(db, uploads, org_id, nom, octets):  # noqa: F811
    _piece(db, uploads, org_id, nom.split(".")[0], "autre", category="autres", status="valid", expiry_date=aujourdhui() + timedelta(days=90))
    piece = db.get(Document, nom.split(".")[0])
    piece.file_name, piece.file_url = nom, f"/uploads/organizations/{org_id}/vault/{nom}"
    (uploads / piece.file_url.removeprefix("/uploads/")).write_bytes(octets)
    db.commit()


def test_dans_le_dossier_la_photo_est_un_pdf_a_son_rang(client, db_session, test_org, uploads, tmp_path):  # noqa: F811
    photo = _photo(tmp_path / "x.jpg").read_bytes()
    for i, (nom, octets) in enumerate((("urssaf.jpg", photo), ("abimee.png", b"\x89PNG\r\n\x1a\nabimee"), ("kbis.pdf", b"%PDF-1.4 kbis"))):
        _au_coffre(db_session, uploads, test_org.id, nom, octets)
        _ligne(db_session, f"ligne-{i}", "autre", nom.split(".")[0], status="present")
    prevus = client.get(f"/api/projects/{PID}/export/detail").json()["pieces_zip"]
    r = client.get(f"/api/projects/{PID}/export/zip")
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        contenu = {n.rsplit("/", 1)[-1]: z.read(n) for n in z.namelist()}
    noms = {n.rsplit("-", 1)[1]: n for n in contenu}                                      # « 01_Piece_ligne-0.pdf »
    assert set(noms) == {"0.pdf", "1.png", "2.pdf"}
    assert photo in contenu[noms["0.pdf"]] and contenu[noms["2.pdf"]] == b"%PDF-1.4 kbis"
    assert contenu[noms["1.png"]].endswith(b"abimee")                                     # illisible : telle que déposée
    assert noms["0.pdf"] in str(prevus)                                                   # l'écran annonce le nom remis


def _remplir(client, db, org, uploads, type_, nom, octets, monkeypatch):  # noqa: F811
    import routers.candidature as candidature
    monkeypatch.setattr(candidature, "UPLOADS_ROOT", uploads)
    ao = _make_project(db, org)
    ligne = _make_dce_item(db, ao, _make_template(db, ao, type_))
    reponse = client.post(f"/api/projects/{ao.id}/checklist/{ligne.id}/upload-completed", files={"file": (nom, octets, "image/jpeg")})
    dossier = uploads / "projects" / ao.id / "completed"
    return reponse, sorted(dossier.iterdir()) if dossier.exists() else []


@pytest.mark.parametrize("nom, format_", [("Visite signée.JPG", "JPEG"), ("Visite signée.jpeg", "JPEG"), ("Visite signée.png", "PNG")])
def test_une_attestation_signee_sur_place_se_depose_en_photo(client, db_session, test_org, tmp_path, monkeypatch, nom, format_):
    photo = _photo(tmp_path / "p", format=format_).read_bytes()
    reponse, ranges = _remplir(client, db_session, test_org, tmp_path / "u", "dc1_template", nom, photo, monkeypatch)
    assert reponse.status_code == 200, reponse.text
    piece = db_session.get(ProjectDocument, reponse.json()["completed_project_doc_id"])
    assert (piece.file_name, [f.suffix for f in ranges]) == ("Visite signée.pdf", [".pdf"])      # la photo elle-même n'est pas gardée
    assert (piece.file_url.rsplit("/", 1)[1], piece.file_size) == (ranges[0].name, ranges[0].stat().st_size)
    assert _lue(ranges[0].read_bytes())[1].size == (300, 200)
    assert reponse.json()["a_relire"] and "ne se lit pas" in reponse.json()["motif"]              # rien d'écrit à recouper : la personne relit


def test_une_photo_abimee_est_refusee_sans_rien_laisser(client, db_session, test_org, tmp_path, monkeypatch):
    reponse, ranges = _remplir(client, db_session, test_org, tmp_path / "u", "dc1_template", "a.png", b"\x89PNG\r\n\x1a\nabimee", monkeypatch)
    assert (reponse.status_code, ranges) == (415, []) and "ne s’ouvre pas" in reponse.json()["detail"]


@pytest.mark.parametrize("type_", ["dpgf_template", "bpu_template", "dqe_template"])
def test_un_tableau_de_prix_ne_se_depose_pas_en_photo(client, db_session, test_org, tmp_path, monkeypatch, type_):
    photo = _photo(tmp_path / "p", format="JPEG").read_bytes()
    reponse, ranges = _remplir(client, db_session, test_org, tmp_path / "u", type_, "dpgf.jpg", photo, monkeypatch)
    assert (reponse.status_code, ranges) == (415, []) and "JPG" not in reponse.json()["detail"].split("acceptés")[1]
