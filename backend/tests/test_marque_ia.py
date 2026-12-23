"""La marque « contient du texte rédigé par une IA » du mémoire remis (règlement UE 2024/1689, article 50, § 2) : dans le Word et
dans le PDF, par tous les chemins qui le livrent, sans rien changer d'autre au document. L'écran qui la lit a ses propres tests
(`frontend/tests/marque-ia.test.tsx`) ; ici, son expression est relue dans le code et passée sur de vrais exports."""
import io
import logging
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree

import pytest
from docx import Document
from pypdf import PdfReader

from models.memoire import MemoireTechnique
from models.project import Project
from services import pdf_export
from services.docx_exporter import build_memoire_docx
from services.marque_ia import PROPRIETE, VALEUR, marquer_pdf

avec_libreoffice = pytest.mark.skipif(not pdf_export.soffice_available(), reason="LibreOffice absent de l'environnement")

CONTENU = {
    "preambule": "Engagement fictif.",
    "partie_a": {"presentation": "Vingt ans de métier."},
    "partie_b": {},
    "partie_c": {"methodologie": "Méthode fictive.", "effectifs": "| Poste | Nombre |\n|---|---|\n| Maçon | 4 |\n"},
}
ENTREPRISE = "BÂTI & FILS <SARL>"          # des signes que le XML réserve
PROPRIETES = "{http://schemas.openxmlformats.org/officeDocument/2006/custom-properties}"
VALEURS = "{http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes}"

_ecran = (Path(__file__).resolve().parents[2] / "frontend/src/lib/marqueIA.ts").read_text(encoding="utf-8")
MARQUE_DE_L_ECRAN = re.compile(re.search(r"^const MARQUE = /(.+)/$", _ecran, re.M).group(1).replace(r"\/", "/"))


def _word() -> bytes:
    return build_memoire_docx(CONTENU, "x", ENTREPRISE, objet_marche="Réfection « été » & préau", lot_name="Lot 1")


def _piece(octets: bytes, nom: str) -> str:
    return zipfile.ZipFile(io.BytesIO(octets)).read(nom).decode("utf-8")


def _verifier_word(octets: bytes) -> None:
    lignes = list(ElementTree.fromstring(_piece(octets, "docProps/custom.xml")).iter(f"{PROPRIETES}property"))
    assert [(ligne.get("name"), ligne.findtext(f"{VALEURS}lpwstr")) for ligne in lignes] == [(PROPRIETE, VALEUR)]
    assert 'PartName="/docProps/custom.xml"' in _piece(octets, "[Content_Types].xml")
    assert "docProps/custom.xml" in _piece(octets, "_rels/.rels")
    assert MARQUE_DE_L_ECRAN.search(_piece(octets, "docProps/custom.xml"))


def _verifier_pdf(octets: bytes) -> None:
    assert octets.startswith(b"%PDF-1.") and b"/Encrypt" not in octets
    brut = octets.decode("latin-1")               # en clair, là où l'écran et les outils de contrôle la cherchent
    assert len(re.findall(r"/Subtype\s*/XML\b", brut)) == 1 and MARQUE_DE_L_ECRAN.search(brut)
    xmp = ElementTree.fromstring(PdfReader(io.BytesIO(octets)).root_object["/Metadata"].get_object().get_data())
    [valeur] = [e.text for e in xmp.iter() if e.tag == f"{{http://iptc.org/std/Iptc4xmpExt/2008-02-29/}}{PROPRIETE}"]
    assert valeur == VALEUR


def test_le_word_porte_la_marque_et_reste_le_document_de_l_entreprise():
    octets = _word()
    _verifier_word(octets)
    assert Document(io.BytesIO(octets)).core_properties.author == ENTREPRISE
    assert not re.search("synorix|anthropic|claude", _piece(octets, "docProps/custom.xml"), re.I)


@avec_libreoffice
def test_la_marque_passe_la_numerotation_du_sommaire():
    numerote = pdf_export.docx_numerote(octets := _word())
    assert numerote != octets
    _verifier_word(numerote)


@avec_libreoffice
def test_le_pdf_porte_la_marque_et_rien_d_autre_n_a_change(monkeypatch):
    marque = pdf_export.docx_to_pdf(_word())
    _verifier_pdf(marque)
    monkeypatch.setattr(pdf_export, "marquer_pdf", lambda pdf: pdf)
    sans = pdf_export.docx_to_pdf(_word())
    assert not MARQUE_DE_L_ECRAN.search(sans.decode("latin-1"))

    def contenu(pdf: bytes) -> dict:
        lu = PdfReader(io.BytesIO(pdf))
        return {
            "version": pdf[:8], "pages": [p.extract_text() for p in lu.pages], "titre": lu.metadata.title, "auteur": lu.metadata.author,
            "signets": [s.title for s in lu.outline if not isinstance(s, list)], "langue": lu.root_object.get("/Lang"),
            "balisé": lu.root_object["/MarkInfo"].get_object().get("/Marked"),
            "structure": len(lu.root_object["/StructTreeRoot"].get_object()["/K"]),
        }
    avant = contenu(sans)
    assert avant["signets"] and avant["langue"] and avant["balisé"] and avant["auteur"] == ENTREPRISE
    assert contenu(marque) == avant
    xmp = PdfReader(io.BytesIO(marque)).xmp_metadata           # un lecteur y cherche le titre et l'auteur avant tout
    assert (xmp.dc_title["x-default"], xmp.dc_creator) == (avant["titre"], [ENTREPRISE])
    assert not re.search(b"synorix|anthropic|claude", marque, re.I)


def test_un_pdf_que_l_on_ne_sait_pas_marquer_part_quand_meme_et_l_exploitant_le_sait(caplog):
    abime = b"%PDF-1.7\nOffre de Jean Dupont\n%%EOF"
    with caplog.at_level(logging.INFO):
        assert marquer_pdf(abime) == abime
    [ligne] = [e for e in caplog.records if e.name == "services.marque_ia"]
    assert ligne.levelname == "ERROR" and "sans la marque IA" in ligne.getMessage() and "Dupont" not in ligne.getMessage()


@avec_libreoffice
def test_tout_ce_que_le_client_telecharge_porte_la_marque(client, db_session, test_org):
    db_session.add(Project(id="ao-marque", organization_id=test_org.id, name="Préau", selected_lot_name="Lot 1"))
    db_session.add(MemoireTechnique(project_id="ao-marque", content_json=dict(CONTENU)))
    db_session.commit()

    def telecharger(chemin: str) -> bytes:
        reponse = client.get(f"/api/projects/ao-marque/{chemin}")
        assert reponse.status_code == 200, reponse.text
        return reponse.content
    _verifier_word(telecharger("export/docx"))
    _verifier_word(telecharger("memoire/export-docx"))
    _verifier_pdf(telecharger("memoire/export-pdf"))
    with zipfile.ZipFile(io.BytesIO(telecharger("export/zip"))) as dossier:
        [nom] = [n for n in dossier.namelist() if n.endswith("Memoire_technique.pdf")]
        _verifier_pdf(dossier.read(nom))
