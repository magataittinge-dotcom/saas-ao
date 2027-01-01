"""Un règlement scanné entre dans un dossier et se lit : ses pages sont reconnues sur le serveur, dans une copie que l'analyse lit et
surligne, et le fichier déposé reste celui de l'acheteur (services/pieces_numerisees.py). Tesseract est simulé ; le vrai est dans
tests/test_ocr_local.py. Textes inventés."""
import io
import threading
import zipfile

import anyio
import pypdf
import pytest

import routers.projects as projects_mod
from models.project import ProjectDocument
from services import lecture_pieces, ocr_local, pieces_numerisees
from services.document_processor import SANS_TEXTE
from services.pdf_lecture import pages_numerisees
from tests.pdf_fabrique import pdf_numerise, pdf_texte
from tests.test_depot_pieces_separees import PID, TROUVES, _ao, _attendre, _piece, disque, recherches  # noqa: F401

SUITE = "Le présent document fixe les conditions dans lesquelles les entreprises remettent leur offre pour les travaux. " * 3
REGLEMENT = f"REGLEMENT DE LA CONSULTATION\nCommune de Valfleury\n{SUITE}"
RECONNU = "Document numérisé : son texte est reconnu automatiquement, vérifiez-y les dates et les chiffres"


@pytest.fixture
def tesseract(monkeypatch):
    """Le moteur simulé : il « lit » ce que `textes` dit de chaque page (à défaut, REGLEMENT), et note ce qu'on lui demande."""
    class Moteur:
        textes, blanches, muettes, panne, demandes, pendant = {}, (), (), None, [], None

        @classmethod
        def copie_lisible(cls, entree, destination, pages, *, on_page=None):
            cls.demandes = [*cls.demandes, (entree.name, list(pages))]
            source, sortie = pypdf.PdfReader(io.BytesIO(entree.read_bytes())), pypdf.PdfWriter()
            if cls.pendant:
                cls.pendant()
            if cls.panne:
                raise ocr_local.OcrEchoue(cls.panne)
            lues = tuple(n for n in pages if n not in (*cls.blanches, *cls.muettes))
            for n, page in enumerate(source.pages, 1):
                if n in lues:
                    page = pypdf.PdfReader(io.BytesIO(pdf_texte([cls.textes.get(n, REGLEMENT)]))).pages[0]
                sortie.add_page(page)
                if on_page and n in pages:
                    on_page(list(pages).index(n) + 1, len(pages))
            if lues:
                sortie.write(str(destination))
            return ocr_local.Reconnues(lues, tuple(n for n in pages if n in cls.blanches))
    monkeypatch.setattr(ocr_local, "disponible", lambda: True)
    monkeypatch.setattr(ocr_local, "copie_lisible", Moteur.copie_lisible)
    return Moteur


def _deposer(client, nom, contenu, format_="application/pdf"):
    reponse = client.post(f"/api/projects/{PID}/documents", files={"file": (nom, contenu, format_)})
    assert reponse.status_code == 200, reponse.text
    _attendre()
    return reponse.json()


def _lue(db, nom="RC.pdf"):
    db.expire_all()
    return db.query(ProjectDocument).filter_by(file_name=nom).one()


def _dit(client):
    etat = client.get(f"/api/projects/{PID}/extraction-status").json()
    return etat["warnings"], etat["numerisees"]


# ─── Les pages à reconnaître ──────────────────────────────────────────────────

LONGUE = SUITE * 2


@pytest.mark.parametrize("octets, attendues", [
    (pdf_numerise([LONGUE, LONGUE]), [1, 2]),
    (pdf_numerise([LONGUE, LONGUE, LONGUE], natives=(1, 3)), [2]),          # une annexe scannée au milieu d'un cahier
    (pdf_texte([LONGUE, "Fait à Valfleury"]), []),                          # une page courte n'est pas une image
    (pdf_texte([LONGUE, ""]), []),
    (pdf_texte(["Page de garde"]), [1]),                                    # rien d'autre ne se lit : elle se regarde
    (pdf_texte([""]), []),
], ids=["scan", "annexe", "page courte", "page vide", "presque rien", "vide"])
def test_les_pages_dont_le_texte_n_est_que_sur_l_image(octets, attendues):
    assert pages_numerisees(octets) == attendues


def test_un_plan_plus_grand_qu_un_a3_ne_se_reconnait_pas():
    ecrit = pypdf.PdfWriter(io.BytesIO(pdf_numerise([LONGUE])))
    ecrit.pages[0].scale_by(2)
    sortie = io.BytesIO()
    ecrit.write(sortie)
    assert pages_numerisees(sortie.getvalue()) == []


# ─── Au dépôt ─────────────────────────────────────────────────────────────────

def test_un_reglement_scanne_se_lit_dans_sa_copie_et_garde_son_fichier(client, db_session, test_org, disque, tesseract):
    _ao(db_session, test_org.id)
    tesseract.textes[2] = f"{REGLEMENT}\n+ _ Attestation de visite"
    scan = pdf_numerise([LONGUE, LONGUE])
    _deposer(client, "RC.pdf", scan)
    piece = _lue(db_session)
    assert piece.extracted_text.count("REGLEMENT DE LA CONSULTATION") == 2 and piece.page_count == 2
    assert "\n• Attestation de visite" in piece.extracted_text
    assert (disque / piece.file_url.removeprefix("/uploads/")).read_bytes() == scan
    assert piece.pdf_preview_url == piece.file_url.replace(".pdf", ".lu.pdf") and (disque / piece.pdf_preview_url.removeprefix("/uploads/")).exists()
    assert _dit(client) == ([], [{"file_name": "RC.pdf", "detail": None}])


@pytest.mark.parametrize("panne", ["attente", "delai", "echec"])
def test_une_reconnaissance_en_panne_laisse_le_message_d_avant(client, db_session, test_org, disque, tesseract, panne):
    _ao(db_session, test_org.id)
    tesseract.panne = panne
    _deposer(client, "RC.pdf", pdf_numerise([LONGUE]))
    piece = _lue(db_session)
    assert (piece.extracted_text, piece.pdf_preview_url) == ("", None)
    assert _dit(client) == ([{"file_name": "RC.pdf", "warning": SANS_TEXTE, "detail": None, "analysee": True}], [])
    assert [f.name for f in disque.rglob("*.lu.pdf")] == []


def test_en_panne_les_pages_scannees_d_un_cahier_qui_se_lit_sont_dites(client, db_session, test_org, disque, tesseract):
    _ao(db_session, test_org.id)
    tesseract.panne = "echec"
    _deposer(client, "CCTP.pdf", pdf_numerise([LONGUE] * 4, natives=(1, 2)))
    ((piece,), numerisees), texte = _dit(client), _lue(db_session, "CCTP.pdf").extracted_text
    assert (piece["detail"], numerisees) == ("pas de texte à lire pages 3 à 4", []) and "conditions dans lesquelles" in texte


def test_les_pages_restees_muettes_sont_dites_les_blanches_non(client, db_session, test_org, disque, tesseract):
    _ao(db_session, test_org.id)
    tesseract.blanches, tesseract.muettes = (2,), (3, 5, 6)
    _deposer(client, "RC.pdf", pdf_numerise([LONGUE] * 6))
    assert _lue(db_session).extraction_warning == f"{RECONNU} (pas de texte reconnu pages 3 et 5 à 6)"
    assert _dit(client) == ([], [{"file_name": "RC.pdf", "detail": "pas de texte reconnu pages 3 et 5 à 6"}])


def test_une_annexe_scannee_dans_un_cahier_qui_se_lit_est_lue_sans_bruit(client, db_session, test_org, disque, tesseract):
    _ao(db_session, test_org.id)
    tesseract.textes = {3: f"ANNEXE SIGNEE {SUITE}"}
    _deposer(client, "CCTP.pdf", pdf_numerise([LONGUE] * 6, natives=(1, 2, 4, 5, 6)))
    assert tesseract.demandes[0][1] == [3]
    assert "ANNEXE SIGNEE" in _lue(db_session, "CCTP.pdf").extracted_text and _dit(client) == ([], [])


def test_la_notice_de_securite_d_un_permis_se_lit_pour_la_redaction(client, db_session, test_org, disque, tesseract):
    _ao(db_session, test_org.id)
    tesseract.textes = {1: f"NOTICE DESCRIPTIVE DE SECURITE\n{SUITE}"}
    _deposer(client, "PC40_notice_securite.pdf", pdf_numerise([LONGUE]))
    piece = _lue(db_session, "PC40_notice_securite.pdf")
    assert piece.type == "notice" and "NOTICE DESCRIPTIVE" in piece.extracted_text


@pytest.mark.parametrize("nom", ["DPGF.pdf", "BPU.pdf", "Plan masse.pdf", "Diagnostic amiante.pdf"])
def test_ni_les_prix_ni_ce_que_l_analyse_ne_lit_pas(client, db_session, test_org, disque, tesseract, nom):
    """Un chiffre mal reconnu dans un tableau de prix ne se verrait pas."""
    _ao(db_session, test_org.id)
    _deposer(client, nom, pdf_numerise([LONGUE]))
    assert (tesseract.demandes, _lue(db_session, nom).extracted_text) == ([], "")


def test_un_pdf_qui_se_lit_ne_demande_rien(client, db_session, test_org, disque, tesseract, monkeypatch):
    _ao(db_session, test_org.id)
    monkeypatch.setattr(pieces_numerisees.extraction_processus, "pages_numerisees", lambda _: pytest.fail("relu pour rien"))
    _deposer(client, "RC.pdf", pdf_texte([LONGUE, LONGUE]))
    assert tesseract.demandes == [] and _lue(db_session).extraction_warning is None


def test_une_archive_scannee_se_lit_apres_le_reste_et_avance_page_a_page(client, db_session, test_org, disque, recherches, tesseract, monkeypatch):
    from services import pipeline_tracker
    _ao(db_session, test_org.id)
    avancement, lues_avant = [], []
    publier = pipeline_tracker.update_step_progress
    monkeypatch.setattr(pipeline_tracker, "update_step_progress", lambda pid, part, detail=None: (avancement.append((part, detail)), publier(pid, part, detail=detail)))
    tesseract.pendant = lambda: lues_avant.append({n for n, in db_session.query(ProjectDocument.file_name).filter(ProjectDocument.extracted_text.isnot(None))})
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("RC.pdf", pdf_numerise([LONGUE] * 3))
        z.writestr("CCAP.pdf", pdf_texte([LONGUE]))
    monkeypatch.setattr("time.monotonic", iter(range(0, 10_000)).__next__)        # l'affichage n'est plus espacé
    _deposer(client, "DCE.zip", archive.getvalue(), "application/zip")
    assert lues_avant == [{"CCAP.pdf"}] and "REGLEMENT DE LA CONSULTATION" in _lue(db_session).extracted_text
    scans = [(round(part, 2), detail) for part, detail in avancement if detail and detail.startswith("Texte numérisé")]
    assert scans == [(0.75, "Texte numérisé : RC.pdf"), (0.83, "Texte numérisé : RC.pdf — page 1/3"), (0.92, "Texte numérisé : RC.pdf — page 2/3"),
                     (0.99, "Texte numérisé : RC.pdf — page 3/3")]


# ─── Une pièce que rien ne nomme ──────────────────────────────────────────────

@pytest.mark.parametrize("garde, type_, demandes, detail", [
    (REGLEMENT, "rc", [[1, 2, 3, 4, 5], [*range(1, 12)]], "pas de texte reconnu page 7"),
    (f"FACTURE\n{SUITE}", "autre", [[1, 2, 3, 4, 5]], "Synorix n'a lu que ses premières pages, qui ne disent pas de quelle pièce il s'agit"),
])
@pytest.mark.parametrize("archive", [False, True])
def test_ses_pages_de_garde_disent_s_il_faut_lire_le_reste(client, db_session, test_org, disque, recherches, tesseract, monkeypatch, archive,
                                                           garde, type_, demandes, detail):
    _ao(db_session, test_org.id)
    tesseract.textes, tesseract.muettes = {1: garde, **dict.fromkeys(range(2, 12), SUITE)}, (7,)
    contenu = pdf_numerise([LONGUE] * 11)
    if archive:
        paquet = io.BytesIO()
        with zipfile.ZipFile(paquet, "w", zipfile.ZIP_STORED) as z:
            z.writestr("SKM_C25826.pdf", contenu + b"\n%" + b"0" * 600_000)     # plus de 500 Ko : ses premières pages d'abord
        _deposer(client, "DCE.zip", paquet.getvalue(), "application/zip")
    else:
        _deposer(client, "SKM_C25826.pdf", contenu)
    assert (_lue(db_session, "SKM_C25826.pdf").type, [pages for _, pages in tesseract.demandes]) == (type_, demandes)
    assert _dit(client) == ([], [{"file_name": "SKM_C25826.pdf", "detail": detail}])


def test_courte_elle_se_lit_d_une_traite(client, db_session, test_org, disque, tesseract):
    _ao(db_session, test_org.id)
    _deposer(client, "SKM_C25826.pdf", pdf_numerise([LONGUE] * 10))
    assert (_lue(db_session, "SKM_C25826.pdf").type, [pages for _, pages in tesseract.demandes]) == ("rc", [[*range(1, 11)]])


@pytest.mark.parametrize("avant, type_, relue", [
    (SANS_TEXTE, "ccap", True), ("Document numérisé : Synorix n'a lu que ses premières pages, qui ne disent pas de quelle pièce il s'agit", "ccap", True),
    (RECONNU, "ccap", False), (None, "ccap", False), (SANS_TEXTE, "plan", False)])
def test_dire_ce_qu_elle_est_la_fait_lire_en_entier(client, db_session, test_org, disque, tesseract, avant, type_, relue):
    _ao(db_session, test_org.id)
    (disque / PID).mkdir()
    (disque / PID / "SKM.pdf").write_bytes(pdf_numerise([LONGUE] * 7))
    _piece(db_session, "p", "Début", nom="SKM.pdf", type_="autre", extraction_warning=avant)
    assert client.patch(f"/api/projects/{PID}/documents/p", json={"type": type_}).status_code == 200
    _attendre()
    piece = _lue(db_session, "SKM.pdf")
    assert (piece.type, len(tesseract.demandes), piece.extracted_text == "Début") == (type_, int(relue), not relue)


# ─── Déposée de nouveau, retirée ──────────────────────────────────────────────

@pytest.mark.parametrize("panne, lectures", [(None, 1), ("attente", 2)])
def test_redeposee_a_l_identique_elle_ne_se_relit_que_si_elle_n_a_pas_ete_reconnue(client, db_session, test_org, disque, tesseract, panne, lectures):
    _ao(db_session, test_org.id)
    scan = pdf_numerise([LONGUE])
    tesseract.panne = panne
    _deposer(client, "RC.pdf", scan)
    tesseract.panne = None
    _deposer(client, "RC.pdf", scan)
    assert len(tesseract.demandes) == lectures and "REGLEMENT" in _lue(db_session).extracted_text


def test_une_copie_d_une_lecture_passee_ne_reste_pas(client, db_session, test_org, disque, tesseract):
    _ao(db_session, test_org.id)
    (disque / PID).mkdir()
    for nom in ("RC.pdf", "RC.lu.pdf"):
        (disque / PID / nom).write_bytes(pdf_numerise([LONGUE]))
    _piece(db_session, "rc", pdf_preview_url=f"/uploads/{PID}/RC.lu.pdf")
    tesseract.panne = "echec"
    projects_mod._extract_text_from_url_background("rc", f"/uploads/{PID}/RC.pdf", "RC.pdf")()
    assert _lue(db_session).pdf_preview_url is None and [f.name for f in disque.rglob("*.pdf")] == ["RC.pdf"]


def test_retiree_du_dossier_pendant_sa_reconnaissance_elle_ne_laisse_rien(client, db_session, test_org, disque, tesseract):
    _ao(db_session, test_org.id)

    def retirer():
        piece, = client.get(f"/api/projects/{PID}/documents").json()
        assert client.delete(f"/api/projects/{PID}/documents/{piece['id']}").status_code == 204
    tesseract.pendant = retirer
    _deposer(client, "RC.pdf", pdf_numerise([LONGUE]))
    assert db_session.query(ProjectDocument).count() == 0 and [f for f in disque.rglob("*") if f.is_file()] == []


def test_supprimer_une_piece_reconnue_efface_aussi_sa_copie(client, db_session, test_org, disque, tesseract):
    _ao(db_session, test_org.id)
    piece = _deposer(client, "RC.pdf", pdf_numerise([LONGUE]))
    assert len([f for f in disque.rglob("*.pdf")]) == 2
    assert client.delete(f"/api/projects/{PID}/documents/{piece['id']}").status_code == 204
    assert [f for f in disque.rglob("*") if f.is_file()] == []


# ─── La source et les places ──────────────────────────────────────────────────

def test_la_source_d_une_exigence_se_montre_dans_la_copie(client, db_session, test_org, disque, tesseract):
    from routers import analysis
    from services import ancres_projet
    _ao(db_session, test_org.id)
    _deposer(client, "RC.pdf", pdf_numerise([LONGUE]))
    piece = _lue(db_session)
    copie = disque / piece.pdf_preview_url.removeprefix("/uploads/")
    assert ancres_projet.chemin_pdf(piece) == copie
    assert analysis._build_anchor_docs(db_session, PID)[1] == {"RC.pdf": str(copie)}
    copie.unlink()
    assert ancres_projet.chemin_pdf(piece) == disque / piece.file_url.removeprefix("/uploads/")


def test_la_piece_d_un_client_n_attend_pas_les_scans_d_un_autre():
    """Deux lectures à la fois pour tous : un scan de cinq minutes en tenait une, deux arrêtaient tous les dépôts."""
    lache, en_cours, lues = threading.Event(), [], []

    def scan(ident, *_):
        def suite():
            en_cours.append(ident)
            assert lache.wait(10)
        return suite

    async def jouer():
        async with anyio.create_task_group() as groupe:
            for n in range(3):
                groupe.start_soon(lecture_pieces.lire_en_fond, f"org{n}", scan, f"scan{n}", "", "")
            with anyio.fail_after(5):
                while not en_cours:
                    await anyio.sleep(0.01)
                await lecture_pieces.lire_en_fond("org9", lambda ident, *_: lues.append(ident), "native", "", "")
            assert (lues, len(en_cours)) == (["native"], 1)
            assert lecture_pieces.prendre(["scan0", "scan1", "scan2"]) == set()       # à personne d'autre jusqu'à la fin
            lache.set()
    anyio.run(jouer)
    assert sorted(en_cours) == ["scan0", "scan1", "scan2"] and lecture_pieces.prendre(["scan0"]) == {"scan0"}
    lecture_pieces.rendre(["scan0"])


def test_une_lecture_oubliee_reprend_jusqu_a_la_reconnaissance(client, db_session, test_org, disque, tesseract):
    """L'API a redémarré au milieu d'un scan : l'écran relance la pièce, qui n'a encore rien écrit."""
    _ao(db_session, test_org.id)
    (disque / PID).mkdir()
    (disque / PID / "RC.pdf").write_bytes(pdf_numerise([LONGUE]))
    _piece(db_session, "rc")
    assert client.get(f"/api/projects/{PID}/extraction-status").json()["ready"] is False
    _attendre()
    assert client.get(f"/api/projects/{PID}/extraction-status").json()["ready"] is True and "REGLEMENT" in _lue(db_session).extracted_text


@pytest.mark.parametrize("pages, dit", [([4], "page 4"), ([1, 2, 3], "pages 1 à 3"), ([2, 7, 8, 9, 12], "pages 2, 7 à 9 et 12"),
                                        (list(range(1, 40, 2)), "pages 1, 3, 5, 7, 9, 11 et suivantes")])
def test_les_pages_se_disent_par_plages(pages, dit):
    assert pieces_numerisees._plages(pages) == dit
    assert len(f"{RECONNU} (pas de texte reconnu {pieces_numerisees._plages([p * 1000 for p in pages])})") <= 300
