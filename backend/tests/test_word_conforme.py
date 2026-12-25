"""Chaque Word que le produit remet range ses propriétés comme le format le demande, sans en écrire une deux fois.

Le schéma officiel (``wml.xsd``) n'est pas dans le dépôt : ces fichiers lui ont été confrontés à l'écriture de ce test (aucune erreur) ;
ici, l'ordre relevé dans le schéma et l'absence de doublon."""
import io
import re
import zipfile

import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from lxml import etree

from services import word_conforme
from services.docx_exporter import build_memoire_docx
from services.visuels import references
from tests.test_fiches_generation import _docx, _logo_png, entreprise  # noqa: F401  (fixture)
from tests.test_visuels_moyens_references import REFS

TEXTE = "### Phasage\n\nNos **moyens**.\n\n- un\n  - deux\n\n| Phase | Durée |\n|---|---|\n| Dépose | 2 semaines |\n| Pose | 3 semaines |\n"
CONTENEURS = ("pPr", "tblPr", "tcPr", "trPr", "tblBorders", "tcBorders", "tblCellMar", "tcMar", "pBdr")


def _memoire():
    return build_memoire_docx({"preambule": TEXTE, "partie_a": {"references": TEXTE}, "partie_c": {"methodologie": TEXTE}}, "Façades", "Entreprise",
                              visuels=[references.construire(REFS, "#1E40AF")], logo_image=_logo_png(), org_address="1 rue Haute")


def _mal_ranges(octets: bytes) -> list[str]:
    fautes = []
    with zipfile.ZipFile(io.BytesIO(octets)) as paquet:
        for nom in paquet.namelist():
            if not re.fullmatch(r"word/[a-z]+\d*\.xml", nom):
                continue
            racine = etree.fromstring(paquet.read(nom))
            for conteneur in CONTENEURS:
                for element in racine.iter(qn(f"w:{conteneur}")):
                    noms = [e.tag for e in element]
                    ordre = word_conforme._RANGS.get(element.tag)
                    if len(set(noms)) != len(noms) or ordre and [ordre[n] for n in noms] != sorted(ordre[n] for n in noms):
                        fautes.append(f"{nom} : {conteneur} {[n.split('}')[1] for n in noms]}")
    return sorted(set(fautes))


@pytest.mark.parametrize("rubrique", ["identite", "moyens", "certifications"])
def test_les_fiches_sont_rangees(db_session, entreprise, rubrique):  # noqa: F811
    assert _mal_ranges(_docx(db_session, entreprise, rubrique, logo=_logo_png())[0]) == []


def test_le_memoire_est_range():
    octets = _memoire()
    assert _mal_ranges(octets) == []
    assert len(Document(io.BytesIO(octets)).tables) == 3


def test_une_propriete_ajoutee_en_dernier_reprend_sa_place():
    doc = Document()
    p = doc.add_paragraph("a")
    p.alignment = 1
    p._p.get_or_add_pPr().extend([OxmlElement("w:pBdr"), OxmlElement("w:keepNext")])
    doc.sections[0].header.paragraphs[0]._p.get_or_add_pPr().extend([OxmlElement("w:jc"), OxmlElement("w:pBdr")])
    relu = Document(io.BytesIO(word_conforme.enregistrer(doc)))
    assert [e.tag for e in relu.paragraphs[0]._p.pPr] == [qn("w:keepNext"), qn("w:pBdr"), qn("w:jc")]
    assert [e.tag for e in relu.sections[0].header.paragraphs[0]._p.pPr][-2:] == [qn("w:pBdr"), qn("w:jc")]
    assert relu.settings.element.find(qn("w:zoom")).get(qn("w:percent")) == "100"
