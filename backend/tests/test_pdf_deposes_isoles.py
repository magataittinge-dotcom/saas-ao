"""Bloc 6, point 7 — les PDF DÉPOSÉS lus hors du processus plafonné (détection des lots, ancrage des
sources, import d'un mémoire) passent par le processus pdfium (services/pdfium_processus.py) : plafond de
mémoire, délai, et jamais de relecture dans l'API d'un fichier qui vient de faire tomber le processus."""
from __future__ import annotations

import io

import docx
import httpx
import pytest
from httpx import ASGITransport

from services import extraction_processus as ep
from services import pdfium_processus as pp
from tests.odt_fabrique import odt, paragraphe
from tests.pdf_fabrique import ecrire_pdf, pdf_texte
from tests.test_pdf_bombe_pypdf import _pdf_bombe
from tests.test_pdfium_landlock import needs_landlock
from tests.word97_fabrique import word97


@pytest.fixture(autouse=True)
def _processus(monkeypatch):
    """La suite tourne en direct (conftest) ; ici le processus est actif, un enfant neuf par test."""
    monkeypatch.setenv("SYNORIX_EXTRACTION_PROCESSUS", "1")
    for nom in ("SYNORIX_PDFIUM_PROCESSUS", "SYNORIX_PDFIUM_AS_MO"):
        monkeypatch.delenv(nom, raising=False)
    pp.arreter()
    yield
    pp.arreter()


@pytest.fixture
def appels(monkeypatch):
    """Les travaux envoyés au processus pdfium (nom de la fonction exécutée)."""
    vus = []
    reel = pp.executer

    def espion(fonction, *args, **kw):
        vus.append(fonction.__name__)
        return reel(fonction, *args, **kw)

    monkeypatch.setattr(pp, "executer", espion)
    return vus


def test_les_lots_lisent_le_pdf_dans_le_processus(tmp_path, appels, monkeypatch):
    import pypdf
    from services import lot_detector
    pdf = ecrire_pdf(tmp_path / "rc.pdf", ["LOT 01 GROS OEUVRE", "", "LOT 02 COUVERTURE"])
    monkeypatch.setattr(pypdf, "PdfReader", lambda *a, **k: pytest.fail("pypdf appelé dans l'API"))

    texte = lot_detector._extract_pdf_text_limited(pdf, max_pages=3)

    assert texte == "LOT 01 GROS OEUVRE\n\nLOT 02 COUVERTURE\n" or "LOT 02 COUVERTURE" in texte
    assert appels == ["lire_pages_pdf"]


def test_une_bombe_pdf_donne_un_texte_vide_sans_relecture_dans_l_api(tmp_path, appels, monkeypatch):
    """Avant : PDFium puis pypdf lisaient la bombe DANS l'API (jusqu'à +75 Mo pour pypdf, davantage
    pour PDFium). Maintenant le travail échoue dans le processus ; l'API répond « texte vide »."""
    import pypdf
    from services import lot_detector, pdf_lecture
    monkeypatch.setenv("SYNORIX_PDFIUM_AS_MO", "300")
    bombe = tmp_path / "bombe.pdf"
    _pdf_bombe(bombe)
    monkeypatch.setattr(pypdf, "PdfReader", lambda *a, **k: pytest.fail("repli pypdf dans l'API"))
    monkeypatch.setattr(pdf_lecture, "lire_pages", lambda *a, **k: pytest.fail("PDFium dans l'API"))

    assert lot_detector._extract_pdf_text_limited(bombe, max_pages=10) == ""
    assert appels == ["lire_pages_pdf"]


def test_l_ancrage_relit_le_pdf_dans_le_processus(tmp_path, appels, monkeypatch):
    from services.ai import excerpt_anchor
    from services import pdf_lecture
    pdf = ecrire_pdf(tmp_path / "ccap.pdf", ["Article premier : les paiements se font à 30 jours."])
    monkeypatch.setattr(pdf_lecture, "lire_pages", lambda *a, **k: pytest.fail("PDFium dans l'API"))
    excerpt_anchor._PAGES_CACHE.clear()

    pages = excerpt_anchor._pages_normalisees(str(pdf))

    assert pages and "paiements" in pages[0]
    assert appels == ["lire_pages_pdf"]


def test_ancrage_d_une_bombe_pas_de_page_pas_de_relecture_dans_l_api(tmp_path, appels, monkeypatch):
    from services.ai import excerpt_anchor
    from services import pdf_lecture
    monkeypatch.setenv("SYNORIX_PDFIUM_AS_MO", "300")
    bombe = tmp_path / "bombe.pdf"
    _pdf_bombe(bombe)
    monkeypatch.setattr(pdf_lecture, "lire_pages", lambda *a, **k: pytest.fail("PDFium dans l'API"))
    excerpt_anchor._PAGES_CACHE.clear()

    assert excerpt_anchor._pages_normalisees(str(bombe)) == []
    assert appels == ["lire_pages_pdf"]


def test_le_repli_pypdf_est_dans_la_fonction_du_processus(tmp_path, monkeypatch):
    """PDFium ne lit pas le fichier : pypdf lit les premières pages, dans ``lire_pages_pdf`` (donc dans le
    processus plafonné). Pour toutes les pages (ancrage), pas de repli : l'erreur remonte."""
    from services import pdf_lecture
    pdf = ecrire_pdf(tmp_path / "x.pdf", ["LOT 01 GROS OEUVRE"])

    def illisible(*a, **k):
        raise pdf_lecture.PdfIllisible(pdf_lecture.ERREUR_FORMAT)

    monkeypatch.setattr(pdf_lecture, "lire_pages", illisible)
    assert "LOT 01" in "".join(ep.lire_pages_pdf(str(pdf), 3))
    with pytest.raises(pdf_lecture.PdfIllisible):
        ep.lire_pages_pdf(str(pdf), None)


def _client_import(db_session, test_org, test_user):
    from database import get_db
    from main import app
    from routers.auth import get_auth_user
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_auth_user] = lambda: test_user
    return httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


def _docx(texte):
    document = docx.Document()
    document.add_paragraph(texte)
    flux = io.BytesIO()
    document.save(flux)
    return flux.getvalue()


PRESENTATION = "Notre entreprise fictive intervient sur des chantiers de ravalement depuis vingt ans. " * 3
MEMOIRES = {"memoire.pdf": lambda: pdf_texte([PRESENTATION]), "memoire.docx": lambda: _docx(PRESENTATION),
            "Mémoire 2009.DOC": lambda: word97(PRESENTATION), "memoire.odt": lambda: odt(paragraphe(PRESENTATION))}


@pytest.mark.parametrize("isole", ["aucun", pytest.param("auto", marks=needs_landlock)])
@pytest.mark.parametrize("nom", MEMOIRES)
@pytest.mark.asyncio
async def test_import_d_un_memoire_lu_par_le_processus(db_session, test_org, test_user, appels, monkeypatch, nom, isole):
    """Sous les règles du serveur (« auto »), le processus n'ouvre que les dossiers de pièces : un mémoire en PDF, passé par un fichier
    de /tmp, n'y était jamais lu."""
    from routers import memoire_config as mc
    monkeypatch.setenv("SYNORIX_PDFIUM_LANDLOCK", isole)
    lus = []

    async def faux_extract(self, texte):
        lus.append(texte)
        return {"champ": "v"}

    monkeypatch.setattr(mc.MemoireImporter, "extract", faux_extract)
    async with _client_import(db_session, test_org, test_user) as c:
        r = await c.post("/api/memoire-config/import", files={"file": (nom, MEMOIRES[nom](), "application/octet-stream")})
    assert r.status_code == 200, r.text
    assert "ravalement depuis vingt ans" in " ".join(lus[0].split())
    assert appels == ["lire_un_fichier"]


@pytest.mark.parametrize("par_octets", [True, False])
def test_un_fichier_se_lit_page_par_page_ou_d_un_seul_tenant(tmp_path, appels, par_octets):
    contenus = {"DC1.PDF": pdf_texte(["Une", "", "Trois", "Quatre"]), "DC1.docx": _docx("Candidat"), "abime.pdf": b"%PDF-1.4 rien", "abime.odt": b"PK rien"}
    sources = dict(contenus)
    if not par_octets:
        for nom in contenus:
            sources[nom] = tmp_path / nom
            sources[nom].write_bytes(contenus[nom])
    assert [page.strip() for page in ep.pages_du_fichier(sources["DC1.PDF"], "DC1.PDF", 3)] == ["Une", "", "Trois"]
    assert ep.pages_du_fichier(sources["DC1.docx"], "DC1.docx", 3) == ["Candidat"]
    assert ep.pages_du_fichier(sources["abime.pdf"], "abime.pdf") == ep.pages_du_fichier(sources["abime.odt"], "abime.odt") == []
    assert appels == ["lire_un_fichier"] * 4


@pytest.mark.parametrize("nom", ["DC1.pdf", "DC1.docx"])
def test_un_formulaire_rempli_se_lit_dans_le_processus(tmp_path, appels, monkeypatch, nom):
    """Au dépôt comme avant de déposer : PDFium lisait ces fichiers dans l'API."""
    from services import controle_fichiers_zip, formulaires_remplis
    texte = "Candidat : Bocage Construction [À COMPLÉTER : SIRET]"
    chemin = tmp_path / nom
    chemin.write_bytes(pdf_texte([texte]) if nom.endswith("pdf") else _docx(texte))
    assert formulaires_remplis.controler(chemin, "dc1_template", raison_sociale="Bocage Construction", siret=None) is None
    [ligne] = controle_fichiers_zip.controler_fichiers([controle_fichiers_zip.FichierAControler(f"01_{nom}", 10, lambda: chemin)])
    assert ligne["nombre"] == 1
    assert appels == ["lire_un_fichier"] * 2


@pytest.mark.asyncio
async def test_un_serveur_occupe_demande_de_reessayer(db_session, test_org, test_user, monkeypatch):
    def occupe(*a, **k):
        raise pp.TravailPdfiumEchoue("attente")
    monkeypatch.setattr(ep, "pages_du_fichier", occupe)
    async with _client_import(db_session, test_org, test_user) as c:
        r = await c.post("/api/memoire-config/import", files={"file": ("memoire.pdf", pdf_texte(["Texte"]), "application/pdf")})
    assert (r.status_code, r.headers["Retry-After"]) == (503, "5") and "Réessayez" in r.json()["detail"]


@pytest.mark.asyncio
async def test_un_memoire_scanne_ou_protege_se_refuse_en_disant_quoi_faire(db_session, test_org, test_user, appels):
    async with _client_import(db_session, test_org, test_user) as c:
        for nom, contenu in (("scan.pdf", pdf_texte(["", ""])), ("abime.pdf", b"%PDF-1.4 rien"), ("protege.doc", word97("Texte. " * 50, chiffre=True))):
            r = await c.post("/api/memoire-config/import", files={"file": (nom, contenu, "application/octet-stream")})
            assert r.status_code == 422 and "enregistré depuis votre traitement de texte" in r.json()["detail"], (nom, r.text)
    assert appels == ["lire_un_fichier"] * 3


@pytest.mark.asyncio
async def test_import_d_une_bombe_pdf_refus_en_clair(db_session, test_org, test_user, tmp_path, monkeypatch):
    monkeypatch.setenv("SYNORIX_PDFIUM_AS_MO", "300")
    bombe = tmp_path / "bombe.pdf"
    _pdf_bombe(bombe)
    async with _client_import(db_session, test_org, test_user) as c:
        r = await c.post("/api/memoire-config/import",
                         files={"file": ("memoire.pdf", bombe.read_bytes(), "application/pdf")})
    assert r.status_code == 422
    detail = r.json()["detail"].lower()
    assert "n'a pas pu être lu" in detail and "manquant" not in detail
