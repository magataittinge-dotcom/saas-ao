"""Un règlement qui n'admet pas Word : les pièces en Word partent en PDF (``services/formats_du_pli.py``). Textes et fichiers inventés."""
import io
import time
import zipfile

import pytest

from models.project import ProjectDocument
from services.formats_du_pli import sans_word, se_convertit
from services.libreoffice_isole import PdfConversionError
from tests.test_photos_en_pdf import _au_coffre
from tests.test_pieces_du_coffre_pretes import PID, _ligne, uploads  # noqa: F401  (uploads : fixture)

PHRASE = "Les formats électroniques dans lesquels les documents peuvent être transmis sont les suivants : .pdf et .xls."


@pytest.mark.parametrize("texte, phrase", [
    (f"Article 5.\n{PHRASE} \t>> Le DQE sera à fournir en xls.", PHRASE),
    ("Formats de fichiers acceptés : PDF, Excel (.xlsx)\nArticle 6", "Formats de fichiers acceptés : PDF, Excel (.xlsx)."),
    ("Les offres sont remises dans l'un des formats suivants :\n- .pdf\n- .xlsx\n- .jpg\nLe pli contient", "Les offres sont remises dans l'un des formats suivants : - .pdf - .xlsx - .jpg."),
])
def test_une_liste_fermee_ou_word_n_est_pas(texte, phrase):
    assert sans_word(texte) == phrase


@pytest.mark.parametrize("texte", [
    "Les formats acceptés pour les documents sont les suivants : pdf, rtf, doc(x), xls(x).", "Formats de fichiers acceptés : .pdf, .doc et .xls.",
    "Les documents sont fournis dans l'un des formats suivants : format Word ; format Excel ; format Acrobat (.pdf).",
    "Formats de fichiers acceptés : .pdf, .xls, etc.", "Formats de fichiers acceptés : (.xls, .pdf...)", "Formats de fichiers acceptés : .pdf, .xls ou tout autre format courant.",
    "Formats de fichiers acceptés :\n- .pdf\n- .xls\n- .docx\n", "Formats de fichiers acceptés : .xls et .zip.",
    "Pour lire les documents, disposer de logiciels aux formats suivants : .pdf et .zip.", "La DPGF est un fichier à remettre aux formats suivants : .pdf et .xls.",
    "Le dossier des ouvrages exécutés (DOE) est remis en fichiers aux formats suivants : .pdf et .dwg.", "Les formats de signature des documents : PDF.", "", None,
])
def test_dans_le_doute_rien_ne_change(texte):
    assert sans_word(texte) is None


def test_un_reglement_demesure_se_lit_vite():
    depart = time.perf_counter()
    sans_word("formats des documents acceptés : " + ".pdf, " * 60_000)
    sans_word("formats des documents acceptés : " * 20_000)
    assert time.perf_counter() - depart < 3


def _word(chemin, *plus):
    with zipfile.ZipFile(chemin, "w") as archive:
        for nom in ("word/document.xml", *plus):
            archive.writestr(nom, "<a/>")
    return chemin


def test_un_word_signe_reste_un_word(tmp_path):
    (tmp_path / "ancien.doc").write_bytes(b"\xd0\xcf\x11\xe0")
    assert se_convertit(_word(tmp_path / "AE.DOCX")) and se_convertit(tmp_path / "ancien.doc")
    assert not se_convertit(_word(tmp_path / "signe.docx", "_xmlsignatures/sig1.xml")) and not se_convertit(_word(tmp_path / "prix.xlsx"))


@pytest.fixture
def dossier(client, db_session, test_org, uploads, monkeypatch, tmp_path):  # noqa: F811
    """Trois pièces du coffre (un Word, un Excel, un Word signé) face à un règlement ; l'appel rend ce que l'écran annonce et ce que l'archive tient."""
    import routers.export as export
    convertis: list[str] = []

    def convertir(entree, extension):
        convertis.append(extension)
        return b"%PDF-1.7 " + entree.read_bytes()[-9:]

    monkeypatch.setattr(export, "soffice_available", lambda: True)
    monkeypatch.setattr(export, "convertir_en_pdf", convertir)
    word, signe = _word(tmp_path / "w.docx").read_bytes(), _word(tmp_path / "s.docx", "_xmlsignatures/sig1.xml").read_bytes()
    for i, (nom, octets) in enumerate((("cv.docx", word), ("moyens.xlsx", b"PK"), ("signe.docx", signe))):
        _au_coffre(db_session, uploads, test_org.id, nom, octets)
        _ligne(db_session, f"ligne-{i}", "autre", nom.split(".")[0], status="present")
    rc = ProjectDocument(id="rc", project_id=PID, type="rc", file_name="RC.pdf", file_url="/uploads/rc.pdf", extracted_text=f"Article 5.\n{PHRASE}\n")
    db_session.add(rc)
    db_session.commit()

    def lire():
        detail = client.get(f"/api/projects/{PID}/export/detail").json()
        reponse = client.get(f"/api/projects/{PID}/export/zip")
        with zipfile.ZipFile(io.BytesIO(reponse.content)) as z:
            contenu = {n.rsplit("-", 1)[1]: z.read(n) for n in z.namelist()}
        return detail, contenu, reponse.headers["X-Export-Warnings"]
    return lire, rc, convertis


def test_dans_le_dossier_le_word_part_en_pdf_et_l_ecran_dit_pourquoi(dossier, db_session):
    lire, rc, convertis = dossier
    detail, contenu, avertis = lire()
    assert set(contenu) == {"0.pdf", "1.xlsx", "2.docx"} and contenu["0.pdf"].startswith(b"%PDF") and convertis == [".docx"]
    assert [p["nom"].rsplit("-", 1)[1] for p in detail["pieces_zip"]] == ["0.pdf", "1.xlsx", "2.docx"]
    assert detail["sans_word"] == PHRASE and "Word" not in avertis
    rc.extracted_text = PHRASE.replace(".xls.", ".docx.")
    db_session.commit()
    detail, contenu, _ = lire()
    assert set(contenu) == {"0.docx", "1.xlsx", "2.docx"} and detail["sans_word"] is None and len(convertis) == 1


def test_la_base_est_rendue_avant_la_conversion(dossier, monkeypatch):
    """LibreOffice prend plusieurs secondes par pièce : la connexion ne l'attend pas."""
    import routers.export as export
    ordre = []
    rendre, convertir = export.rendre_connexion, export.convertir_en_pdf
    monkeypatch.setattr(export, "rendre_connexion", lambda db: (ordre.append("rendue"), rendre(db)))
    monkeypatch.setattr(export, "convertir_en_pdf", lambda *a: (ordre.append("convertie"), convertir(*a))[1])
    dossier[0]()
    assert ordre[:2] == ["rendue", "convertie"]


def test_une_conversion_impossible_laisse_le_word_et_le_dit(dossier, monkeypatch):
    import routers.export as export

    def en_panne(*_):
        raise PdfConversionError("occupé", raison="attente")
    monkeypatch.setattr(export, "convertir_en_pdf", en_panne)
    _, contenu, avertis = dossier[0]()
    assert contenu["0.docx"].startswith(b"PK") and "0.docx : rest" in avertis


def test_l_apercu_deja_converti_ressert(dossier, db_session, uploads):  # noqa: F811
    from models.checklist_item import ChecklistItem
    lire, _, convertis = dossier
    _word(uploads / "ccap.docx")
    (uploads / "ccap.pdf").write_bytes(b"%PDF-1.7 deja la")
    db_session.add(ProjectDocument(id="ae", project_id=PID, type="acte_engagement_template", file_name="AE.docx", is_user_completed=True,
                                   file_url="/uploads/ccap.docx", pdf_preview_url="/uploads/ccap.pdf"))
    ligne = db_session.get(ChecklistItem, "ligne-0")
    ligne.linked_document_id, ligne.completed_project_doc_id = None, "ae"
    db_session.commit()
    _, contenu, _ = lire()
    assert b"%PDF-1.7 deja la" in contenu.values() and not convertis
