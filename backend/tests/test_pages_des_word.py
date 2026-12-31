"""La page d'une pièce en Word ou LibreOffice : son texte ne la dit pas, l'IA la devine. Elle se cherche dans son PDF, ou ne se dit pas. Textes inventés."""
import io
import zipfile
from pathlib import Path

import docx
import pytest

import routers.projects as projects_mod
from models.project import Project, ProjectDocument
from routers import analysis
from services.ai.excerpt_anchor import resolve_pages
from tests.pdf_fabrique import pdf_texte
from tests.test_depot_pieces_separees import PID, _ao, _attendre, disque, recherches  # noqa: F401

SUITE = "Le présent document fixe les conditions dans lesquelles les entreprises exécutent les travaux du marché. " * 3
CLAUSE = "Une retenue de garantie de cinq pour cent est appliquée sur chaque acompte du titulaire."


def _exigence(document, page, extrait=CLAUSE):
    return {"exigence": "Accepter la retenue", "source_document": document, "source_page": page, "source_excerpt": extrait}


@pytest.mark.parametrize("nom", ["CCAP.docx", "CCAP.DOC", "CCAP.odt", "DPGF.xlsx"])
def test_sans_pdf_la_page_devinee_ne_se_dit_pas(nom):
    lignes = [_exigence(nom, 1), _exigence(nom, 7, None), _exigence("CCAP.pdf", 3)]
    resolve_pages(lignes, {})
    assert [l["source_page"] for l in lignes] == [None, None, 3]


def test_dans_son_pdf_la_page_est_celle_du_passage(tmp_path):
    pdf = tmp_path / "CCAP.pdf"
    pdf.write_bytes(pdf_texte([SUITE, SUITE, f"{SUITE}\n{CLAUSE}"]))
    lignes = [_exigence("CCAP.docx", 1), _exigence("CCAP.docx", 3), _exigence("CCAP.docx", 1, "Un passage que ce document n'écrit nulle part ailleurs.")]
    resolve_pages(lignes, {"CCAP.docx": str(pdf)})
    assert [l["source_page"] for l in lignes] == [3, 3, None]


def _word(texte):
    sortie, document = io.BytesIO(), docx.Document()
    document.add_paragraph(texte)
    document.save(sortie)
    return sortie.getvalue()


def test_les_word_d_une_archive_que_l_analyse_cite_ont_leur_pdf(client, db_session, test_org, disque, monkeypatch):  # noqa: F811
    convertis = []

    def convertir(source, dossier):
        convertis.append(source.suffix)
        (pdf := Path(dossier) / f"{source.stem}.pdf").write_bytes(pdf_texte([SUITE, CLAUSE]))
        return pdf
    monkeypatch.setattr(projects_mod.PdfConverter, "convert_to_pdf", convertir)
    _ao(db_session, test_org.id)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("CCAP.docx", _word(f"CAHIER DES CLAUSES ADMINISTRATIVES PARTICULIERES. {SUITE} {CLAUSE}"))
        z.writestr("Livret d'accueil.docx", _word("Bienvenue sur le site. " * 20))
        z.writestr("CCTP.pdf", pdf_texte([f"CAHIER DES CLAUSES TECHNIQUES PARTICULIERES {SUITE}"]))
    reponse = client.post(f"/api/projects/{PID}/documents", files={"file": ("DCE.zip", archive.getvalue(), "application/zip")})
    assert reponse.status_code == 200, reponse.text
    _attendre()
    db_session.expire_all()
    pieces = {p.file_name: p.pdf_preview_url for p in db_session.query(ProjectDocument)}
    assert convertis == [".docx"] and [nom for nom, pdf in pieces.items() if pdf] == ["CCAP.docx"]
    chemins = analysis._build_anchor_docs(db_session, PID)[1]
    lignes = [_exigence("CCAP.docx", 1)]
    resolve_pages(lignes, chemins)
    assert set(chemins) == {"CCAP.docx", "CCTP.pdf"} and lignes[0]["source_page"] == 2


def test_la_meme_piece_en_word_et_en_pdf_n_est_citee_que_par_son_pdf(client, db_session, test_user, test_org):
    """L'exigence d'un marché réel renvoyait au Word de l'acte, le délai au PDF : deux noms pour une même pièce."""
    db_session.add(Project(id=PID, name="AO", organization_id=test_org.id))
    texte = "ACTE D'ENGAGEMENT\nLe délai d'exécution est de 8 mois à compter de l'ordre de service.\n" * 3
    for nom in ("AE.docx", "AE.pdf"):
        db_session.add(ProjectDocument(id=nom, project_id=PID, file_name=nom, file_url=nom, type="acte_engagement_template", related_lots=["all"],
                                       extracted_text=texte + ("Page 1" if nom.endswith("pdf") else "")))
    db_session.commit()
    assert list(analysis._build_anchor_docs(db_session, PID, "_commun")[0]) == ["AE.pdf"]
