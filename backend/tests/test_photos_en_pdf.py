"""Une attestation photographiée part en PDF dans le dossier de réponse (services/image_en_pdf.py). Images fabriquées ici."""
import io
import zipfile
from datetime import timedelta

import pytest
from PIL import Image
from pypdf import PdfReader

from models.document import Document
from services import image_en_pdf
from services.heure_paris import aujourdhui
from services.image_en_pdf import ImageIllisible, en_pdf, est_une_image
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
