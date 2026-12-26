"""Le texte d'une page numérisée, reconnu sur le serveur par le vrai Tesseract, dans son bac à sable (services/ocr_local.py).

Sautés là où Tesseract n'est pas installé avec le français ; GitHub l'installe (.github/actions/serveur-de-test)."""
import io
import logging
import os
import subprocess
import sys

import pytest

from services import isolement, landlock, ocr_local
from services.pdf_lecture import lire_pages, pages_numerisees
from tests.pdf_fabrique import ecrire_pdf, pdf_numerise, pdf_texte, photographie

PAGE = ("REGLEMENT DE LA CONSULTATION\n\nCommune de Valfleury. Réfection de la toiture du gymnase.\n"
        "Date limite de remise des offres : mardi 16 mars 2027 à 12 h 00.\n\nLe prix compte pour 40 points, la valeur technique pour 60 points.\n"
        "La signature électronique n'est pas demandée au dépôt de l'offre.\n")
avec_tesseract = pytest.mark.skipif(ocr_local._programme() is None, reason="Tesseract n'est pas installé avec le français")


@pytest.fixture
def ocr(monkeypatch, tmp_path):
    monkeypatch.setenv("SYNORIX_OCR", "1")
    monkeypatch.setenv("SYNORIX_OCR_DIR", str(tmp_path / "ocr"))

    def lire(octets: bytes, pages: list[int], **options):
        (tmp_path / "scan.pdf").write_bytes(octets)
        return ocr_local.copie_lisible(tmp_path / "scan.pdf", tmp_path / "copie.pdf", pages, **options), tmp_path / "copie.pdf"
    return lire


# ─── Avec le vrai Tesseract ───────────────────────────────────────────────────

@avec_tesseract
def test_les_pages_en_image_recoivent_leur_texte_les_autres_gardent_le_leur(ocr, tmp_path):
    avancement = []
    scan = pdf_numerise([PAGE, "Page restée en texte.", PAGE, ""], natives=(2,), couchees=(3,))
    reconnues, copie = ocr(scan, [1, 3, 4], on_page=lambda *pages: avancement.append(pages))
    assert reconnues == ocr_local.Reconnues(lues=(1, 3), blanches=(4,))
    lues = lire_pages(str(copie))
    assert len(lues) == 4 and lues[1] == "Page restée en texte.\n" and not lues[3].strip()
    for page in (lues[0], lues[2]):         # la troisième était de travers
        for dit in ("REGLEMENT DE LA CONSULTATION", "toiture du gymnase", "16 mars 2027 à 12", "60 points"):
            assert dit in page.replace("\n", " ")
    assert avancement and avancement[-1] == (3, 3) and avancement == sorted(set(avancement))
    assert [d.name for d in (tmp_path / "ocr").iterdir()] == ["ocr.lock"]
    assert pages_numerisees(str(copie)) == [4]


@avec_tesseract
def test_le_texte_reconnu_se_retrouve_a_sa_place_sur_la_page(ocr):
    """« Voir dans le dossier » surligne une phrase d'une pièce numérisée : le texte de la copie est posé sur ses mots."""
    from services.pdf_ancre import calculer_ancres
    _, copie = ocr(pdf_numerise([PAGE]), [1])
    demande = {"id": "e", "extrait": "le prix compte pour 40 points, la valeur technique pour 60 points", "page": 1}
    lue, vraie = (calculer_ancres(source, "piece", [demande])["e"] for source in (str(copie), pdf_texte([PAGE])))
    assert (lue["page"], lue["niveau"], lue["citation"]) == (1, "passage", vraie["citation"])
    assert lue["rects"] == [pytest.approx(vraie["rects"][0], abs=0.012)]


@avec_tesseract
def test_une_page_sans_lettre_reste_une_image(ocr):
    from PIL import Image
    tampon = io.BytesIO()
    Image.effect_noise((1240, 1754), 90).save(tampon, "PDF", resolution=150)
    reconnues, copie = ocr(tampon.getvalue(), [1])
    assert reconnues == ocr_local.Reconnues((), ()) and not copie.exists()


@avec_tesseract
@pytest.mark.parametrize("nom,format_,couchee", [("photo.jpg", "JPEG", True), ("photo.JPEG", "JPEG", False), ("photo.png", "PNG", True)])
def test_la_photo_d_une_page_se_lit_malgre_l_ombre_et_l_appareil_tenu_de_cote(ocr, tmp_path, nom, format_, couchee):
    (tmp_path / nom).write_bytes(photographie(PAGE, format_, couchee))
    copie = ocr_local.copie_jetable(tmp_path / nom, [1], attente_s=1)
    [lue] = lire_pages(copie)
    for dit in ("REGLEMENT DE LA CONSULTATION", "toiture du gymnase", "16 mars 2027 à 12", "60 points", "signature électronique"):
        assert dit in lue.replace("\n", " "), lue
    assert [d.name for d in (tmp_path / "ocr").iterdir()] == ["ocr.lock"]


def test_la_photo_se_remet_a_l_endroit_que_dit_l_appareil(monkeypatch, tmp_path):
    from services import ocr_enfant
    monkeypatch.chdir(tmp_path)
    (tmp_path / "entree.image").write_bytes(photographie(PAGE, couchee=True))
    ocr_enfant.feuille("entree.image")
    with ocr_enfant.pdfium.PdfDocument("entree.pdf") as pdf:
        largeur, hauteur = pdf[0].get_size()
    assert largeur < hauteur == pytest.approx(842, abs=2)


@avec_tesseract
def test_une_photo_de_cinquante_millions_de_points_se_lit(ocr, tmp_path):
    from PIL import Image
    with Image.open(io.BytesIO(photographie(PAGE))) as petite:
        petite.resize((8160, 6120)).convert("RGB").save(tmp_path / "photo.jpg", exif=petite.getexif())
    assert "toiture du gymnase" in lire_pages(ocr_local.copie_jetable(tmp_path / "photo.jpg", [1], attente_s=1))[0]


@avec_tesseract
@pytest.mark.parametrize("octets", [b"\x89PNG\r\n\x1a\n" + b"\x00" * 64, b"GIF89a" + b"\x00" * 64, b""])
def test_une_image_abimee_est_un_echec_et_ne_laisse_rien(ocr, tmp_path, octets):
    (tmp_path / "photo.png").write_bytes(octets)
    with pytest.raises(ocr_local.OcrEchoue, match="echec"):
        ocr_local.copie_jetable(tmp_path / "photo.png", [1], attente_s=1)
    assert [d.name for d in (tmp_path / "ocr").iterdir()] == ["ocr.lock"]


@avec_tesseract
def test_une_image_qui_se_deplie_en_centaines_de_mega_octets_est_refusee_avant_de_l_ouvrir(ocr, tmp_path):
    from PIL import Image
    Image.new("1", (12_000, 12_000), 1).save(tmp_path / "bombe.png")
    assert (tmp_path / "bombe.png").stat().st_size < 50_000
    with pytest.raises(ocr_local.OcrEchoue, match="echec"):
        ocr_local.copie_jetable(tmp_path / "bombe.png", [1], attente_s=1)


# ─── Le bac à sable ───────────────────────────────────────────────────────────

HOSTILE = """#!/bin/sh
# Tient lieu de Tesseract : dit ce qu'il peut atteindre, puis écrit ce qu'un enfant compromis écrirait.
essai() {{ if cat "$2" >/dev/null 2>&1; then echo "$1=LU"; else echo "$1=refuse"; fi; }}
{{ essai env {env}; essai voisin {voisin}; essai entree entree.pdf
   if echo x > {hors} 2>/dev/null; then echo "dehors=ECRIT"; else echo "dehors=refuse"; fi; }} > vu.txt
{suite}
"""
sans_landlock = landlock.abi_version() < 1


@pytest.fixture
def hostile(ocr, monkeypatch, tmp_path):
    """Un faux Tesseract, et le dossier jetable gardé après coup dans ``vu``."""
    (tmp_path / ".env").write_text("CLE=factice")
    (tmp_path / "voisin.pdf").write_bytes(pdf_texte(["Pièce d'un autre client"]))
    vu = {}
    rmtree = ocr_local.shutil.rmtree

    def garder(dossier, **options):
        vu.update({f.name: f.read_bytes() for f in dossier.iterdir() if f.is_file() and not f.is_symlink()})
        rmtree(dossier, **options)
    monkeypatch.setattr(ocr_local.shutil, "rmtree", garder)

    def lancer(suite: str = "", pages: int = 1):
        faux = tmp_path / "faux_tesseract"
        faux.write_text(HOSTILE.format(env=tmp_path / ".env", voisin=tmp_path / "voisin.pdf", hors=tmp_path / "dehors.txt", suite=suite))
        faux.chmod(0o755)
        monkeypatch.setattr(ocr_local, "_programme", lambda: str(faux))
        return ocr(pdf_numerise([PAGE] * pages), list(range(1, pages + 1)))
    lancer.vu = vu
    return lancer


@pytest.mark.skipif(sans_landlock, reason="Landlock absent de ce noyau")
def test_un_enfant_compromis_ne_lit_ni_les_secrets_ni_les_pieces_des_autres(hostile, tmp_path):
    reconnues, copie = hostile()
    assert reconnues == ocr_local.Reconnues((), ()) and not copie.exists()
    assert hostile.vu["vu.txt"].decode().split() == ["env=refuse", "voisin=refuse", "entree=LU", "dehors=refuse"]
    assert not (tmp_path / "dehors.txt").exists()
    assert "landlock" in hostile.vu["reseau.txt"].decode() and "seccomp" in hostile.vu["reseau.txt"].decode()


def test_ni_cle_ni_adresse_de_la_base_dans_son_environnement(hostile, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "cle-factice")
    hostile("env > environnement.txt")
    noms = {ligne.split("=")[0] for ligne in hostile.vu["environnement.txt"].decode().splitlines()}
    assert noms <= {"PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "PYTHONDONTWRITEBYTECODE", "OMP_THREAD_LIMIT", "PWD", "SHLVL", "_", "OLDPWD"}


@pytest.mark.parametrize("bilan", ['{"lues": [1]}', '{"lues": 3, "blanches": []}', '[1]', "", "[" * 300, '{"lues": null, "blanches": null}'])
def test_un_bilan_qui_ne_tient_pas_debout_est_un_echec(tmp_path, bilan):
    (tmp_path / "bilan.json").write_text(bilan)
    assert ocr_local._bilan(tmp_path, [1, 2]) is None


def test_le_bilan_ne_parle_que_des_pages_demandees(tmp_path):
    (tmp_path / "bilan.json").write_text('{"lues": [900, 2, -1, "1"], "blanches": [1, 7]}')
    assert ocr_local._bilan(tmp_path, [1, 2]) == ocr_local.Reconnues((2,), (1,))


def test_une_copie_qui_est_un_lien_n_est_jamais_suivie(ocr, monkeypatch, tmp_path):
    (tmp_path / ".env").write_text("CLE=factice")

    def piege(cmd, env, base, delai, **_):
        (base / "bilan.json").write_text('{"lues": [1], "blanches": []}')
        (base / "copie.pdf").symlink_to(tmp_path / ".env")
        return 0
    monkeypatch.setattr(ocr_local, "_programme", lambda: "/bin/true")
    monkeypatch.setattr(isolement, "executer", piege)
    with pytest.raises(ocr_local.OcrEchoue, match="echec"):
        ocr(pdf_numerise([PAGE]), [1])
    assert not (tmp_path / "copie.pdf").exists()


@pytest.mark.parametrize("panne, raison", [(subprocess.TimeoutExpired("x", 1), "delai"), (FileNotFoundError(), "indisponible"), (1, "echec"), (-9, "echec")])
def test_une_panne_dit_sa_raison_sans_rien_laisser(ocr, monkeypatch, tmp_path, caplog, panne, raison):
    def tomber(cmd, env, base, delai, **_):
        (base / "stderr.txt").write_text("Traceback\n  ligne\npypdfium2.PdfiumError: contenu de la pièce")
        if isinstance(panne, Exception):
            raise panne
        return panne
    monkeypatch.setattr(ocr_local, "_programme", lambda: "/bin/true")
    monkeypatch.setattr(isolement, "executer", tomber)
    with caplog.at_level(logging.INFO), pytest.raises(ocr_local.OcrEchoue) as echec:
        ocr(pdf_numerise([PAGE]), [1])
    assert echec.value.raison == raison and "contenu de la pièce" not in caplog.text
    assert ("pypdfium2.PdfiumError" in caplog.text) is (raison == "echec")
    assert [d.name for d in (tmp_path / "ocr").iterdir()] == ["ocr.lock"]


def test_une_seule_piece_a_la_fois_et_une_attente_bornee(ocr, monkeypatch):
    monkeypatch.setattr(ocr_local, "_programme", lambda: "/bin/true")
    with ocr_local._VERROU, pytest.raises(ocr_local.OcrEchoue, match="attente"):
        ocr(pdf_numerise([PAGE]), [1], attente_s=0.1)


def test_un_fichier_abime_est_un_echec(ocr, monkeypatch):
    monkeypatch.setattr(ocr_local, "_programme", lambda: "/bin/true")
    with pytest.raises(ocr_local.OcrEchoue, match="echec"):
        ocr(b"%PDF-1.4 rompu", [1])


@pytest.mark.parametrize("reglage, programme, attendu", [("0", "/usr/bin/tesseract", False), ("1", None, False), ("1", "/usr/bin/tesseract", True),
                                                         (None, "/usr/bin/tesseract", True)])
def test_eteint_par_un_reglage_ou_faute_de_programme(monkeypatch, tmp_path, reglage, programme, attendu):
    if reglage is None:
        monkeypatch.delenv("SYNORIX_OCR", raising=False)
    else:
        monkeypatch.setenv("SYNORIX_OCR", reglage)
    monkeypatch.setattr(ocr_local, "_programme", lambda: programme)
    assert ocr_local.disponible() is attendu
    if not attendu:
        with pytest.raises(ocr_local.OcrEchoue, match="indisponible"):
            ocr_local.copie_lisible(ecrire_pdf(tmp_path / "x.pdf", ["x"]), tmp_path / "y.pdf", [1])


def test_sans_le_francais_tesseract_ne_sert_pas(monkeypatch, tmp_path):
    faux = tmp_path / "tesseract"
    faux.write_text("#!/bin/sh\nprintf 'List of available languages (2):\\neng\\nosd\\n'\n")
    faux.chmod(0o755)
    monkeypatch.setattr(ocr_local.shutil, "which", lambda *a, **k: str(faux))
    assert ocr_local._programme.__wrapped__() is None
    faux.write_text(faux.read_text().replace("eng", "fra"))
    assert ocr_local._programme.__wrapped__() == str(faux)


def test_le_code_de_l_enfant_ne_depend_que_de_python_et_de_pdfium():
    """Le bac à sable ne lui laisse lire que Python, ses paquets et ``services`` : aucun réglage, aucune base."""
    chemin = os.path.join(os.path.dirname(ocr_local.__file__), "ocr_enfant.py")
    code = f"import runpy, sys; avant = set(sys.modules); runpy.run_path({chemin!r}, run_name='enfant'); print(*sorted(m.split('.')[0] for m in set(sys.modules) - avant))"
    charges = set(subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True).stdout.split())
    assert not charges & {"services", "config", "database", "models", "sqlalchemy", "anthropic"}
