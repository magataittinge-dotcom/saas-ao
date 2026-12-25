"""Bloc 3 « Le Word dit vrai » — tranche 5 : sommaire en deux passes, titres que LibreOffice laisse seuls en bas de page.

Avant : aucun sommaire dans le Word. Un champ TOC créé par programme n'est pas
rempli par LibreOffice sans interface : il garde son texte provisoire.

Maintenant : le Word porte un champ TOC (résultat en cache, `w:updateFields`
pour que Word le recalcule) ; `docx_to_pdf` convertit une 1re fois, lit la page
de chaque titre dans les signets du PDF, écrit les numéros dans le Word et
convertit une 2e fois, une seule conversion LibreOffice à la fois.

Contenu entièrement inventé.
"""
import io
import itertools
import re
import shutil
import subprocess
import threading
import time
import zipfile

import pytest
from docx import Document
from docx.enum.section import WD_SECTION
from pypdf import PdfReader, PdfWriter

from services import libreoffice_isole, pdf_export
from services.docx_exporter import build_memoire_docx
from services.docx_sommaire import reprendre
from tests.pdf_fabrique import pdf_texte

needs_soffice = pytest.mark.skipif(
    not (shutil.which("soffice") or shutil.which("libreoffice")),
    reason="LibreOffice absent de l'environnement",
)

PARAGRAPHE = ("Nous organisons le chantier fictif par zones successives, avec un point hebdomadaire "
              "et un compte rendu écrit transmis à la maîtrise d'œuvre. ") * 6


def _section(*phrases: str) -> str:
    return "\n\n".join(PARAGRAPHE + p for p in phrases)


CONTENU = {
    "preambule": _section("Engagement un.", "Engagement deux."),
    "partie_a": {
        "implantation": _section("Siège fictif.", "Zone fictive."),
        "historique": _section("Création fictive.", "Évolution fictive.", "Perspectives fictives."),
        "activites": "### Maçonnerie\n" + _section("Gros œuvre.", "Second œuvre."),
    },
    "partie_b": {"demarrage": _section("Réunion fictive.", "Visite fictive.", "Planning fictif.")},
    "partie_c": {
        "methodologie": _section("Étape une.", "Étape deux.", "Étape trois.", "Étape quatre."),
        "effectifs": _section("Équipe fictive.", "Encadrement fictif."),
    },
}


SEUL = "PARTIE B — PRÉSENTATION DE LA PRESTATION"


def _docx() -> bytes:
    return build_memoire_docx(CONTENU, "Chantier fictif", "ENTREPRISE TEST")


def test_le_word_porte_un_champ_toc_avec_une_ligne_par_titre_1_et_2():
    z = zipfile.ZipFile(io.BytesIO(_docx()))
    document = z.read("word/document.xml").decode("utf-8")
    assert 'TOC \\o "1-2"' in document
    assert 'w:dirty="true"' in document
    assert b"<w:updateFields" in z.read("word/settings.xml")
    doc = Document(io.BytesIO(_docx()))
    titres = [p.text for p in doc.paragraphs if p.style.name in ("Heading 1", "Heading 2")]
    lignes = [p.text.split("\t")[0] for p in doc.paragraphs if p.style.name in ("TOC 1", "TOC 2")]
    assert lignes == titres and len(titres) >= 8
    assert lignes[0] == "PRÉAMBULE"
    assert any(p.text == "Sommaire" for p in doc.paragraphs)


def test_un_word_sans_titre_n_a_rien_a_reprendre():
    simple = io.BytesIO()
    Document().save(simple)
    assert reprendre(simple.getvalue(), b"%PDF-1.4 vide") is None


def test_un_pdf_illisible_ne_leve_rien():
    assert reprendre(_docx(), b"pas un pdf") is None


# ─── Un titre laissé seul en bas de page ──────────────────────────────────────

def _pdf(*pages: list[str], signets: list[tuple[str, int]]) -> bytes:
    """Un PDF comme LibreOffice l'écrit : les lignes de chaque page, « Page 2 / 5 » en pied, un signet par titre."""
    pied = len(pages)
    pdf = PdfWriter(clone_from=io.BytesIO(pdf_texte(["\n".join([*lignes, f"Page {k} / {pied}"]) for k, lignes in enumerate(pages, 1)])))
    for titre, page in signets:
        pdf.add_outline_item(titre, page - 1)
    sortie = io.BytesIO()
    pdf.write(sortie)
    return sortie.getvalue()


def _word(*blocs) -> bytes:
    """Un Word : du texte, ou un titre donné par (niveau, texte)."""
    doc = Document()
    for bloc in blocs:
        doc.add_paragraph(bloc) if isinstance(bloc, str) else doc.add_heading(bloc[1], bloc[0])
    sortie = io.BytesIO()
    doc.save(sortie)
    return sortie.getvalue()


def _sauts(word: bytes | None) -> list[str]:
    """Les titres qui ouvrent une page, sans espace au-dessus."""
    return [p.text for p in Document(io.BytesIO(word)).paragraphs
            if p.paragraph_format.page_break_before and p.paragraph_format.space_before == 0]


def _numeros(word: bytes) -> list[str]:
    """Au bout de chaque ligne du sommaire."""
    return [p.text.split("\t")[1] for p in Document(io.BytesIO(word)).paragraphs if p.style.name.startswith("TOC")]


def test_un_titre_laisse_seul_en_bas_de_page_ouvre_la_suivante():
    word = _word("Un texte.", (2, "5. Organigramme"), "L'équipe.", (2, "6. Moyens"), "Les moyens.")
    pdf = _pdf(["Un texte.", "5. Organigramme"], ["L'équipe.", "6. Moyens", "Les moyens."], signets=[("5. Organigramme", 1), ("6. Moyens", 2)])
    assert _sauts(reprendre(word, pdf)) == ["5. Organigramme"]
    assert reprendre(word, pdf, sauts=False) is None                   # le Word remis : Word place lui-même un titre avec son texte


def test_une_suite_de_titres_part_ensemble_et_un_long_titre_se_lit_sur_deux_lignes():
    long = "PARTIE B — PRÉSENTATION DE LA PRESTATION ET DES MOYENS AFFECTÉS AU CHANTIER"
    word = _word("Un texte.", (1, long), (2, "1. Équipe"), (3, "Points d'attention"), "Le texte.")
    pdf = _pdf(["Un texte.", long, "1. Équipe", "Points d'attention"], ["Le texte."],
               signets=[(long, 1), ("1. Équipe", 1), ("Points d'attention", 1)])
    assert _sauts(reprendre(word, pdf)) == [long]
    # le premier titre seul en bas, les autres déjà avec leur texte
    pdf = _pdf(["Un texte.", long[:42], long[42:].strip()], ["1. Équipe", "Points d'attention", "Le texte."],
               signets=[(long, 1), ("1. Équipe", 2), ("Points d'attention", 2)])
    assert _sauts(reprendre(word, pdf)) == [long]


def test_un_seul_titre_a_la_fois():
    """Le premier déplace tout ce qui le suit : le second se juge sur le PDF d'après."""
    word = _word((2, "A"), "Texte a.", (2, "B"), "Texte b.")
    pdf = _pdf(["Avant.", "A"], ["Texte a.", "B"], ["Texte b."], signets=[("A", 1), ("B", 2)])
    repris = reprendre(word, pdf)
    assert _sauts(repris) == ["A"]
    apres = _pdf(["Avant."], ["A", "Texte a.", "B"], ["Texte b."], signets=[("A", 2), ("B", 2)])
    assert _sauts(reprendre(repris, apres)) == ["A", "B"]


def test_un_titre_a_sa_place_ne_bouge_pas():
    word = _word("Hygiène et", (3, "Sécurité"), "Hygiène et", (2, "Fin"))
    # le texte sous le titre finit sur le même mot, seul sur sa ligne ou non
    for fin in (["Port du casque et Sécurité"], ["Port du casque et", "sécurité"], ["Port du casque et", "sécurité."]):
        assert reprendre(word, _pdf(["Hygiène et", "Sécurité", *fin], ["Fin"], signets=[("Sécurité", 1), ("Fin", 2)])) is None
    # rien ne suit le dernier titre
    assert reprendre(word, _pdf(["Sécurité", "Hygiène et", "Fin"], signets=[("Sécurité", 1), ("Fin", 1)])) is None


def test_un_titre_suivi_d_une_page_en_paysage_reste_ou_il_est():
    """Il ferme sa section, le dessin ouvre la suivante : une page de plus ne porterait que le titre."""
    doc = Document(io.BytesIO(_word("Un texte.", (2, "4. Planning"))))
    doc.add_section(WD_SECTION.NEW_PAGE)
    vide = doc.element.body.sectPr.getprevious()
    vide.getprevious().get_or_add_pPr().append(vide.pPr.sectPr)
    vide.getparent().remove(vide)
    doc.add_paragraph("Le planning.")
    sortie = io.BytesIO()
    doc.save(sortie)
    pdf = _pdf(["Un texte.", "4. Planning"], ["Le planning."], signets=[("4. Planning", 1)])
    assert reprendre(sortie.getvalue(), pdf) is None


def _pages_de(word: bytes, seul: str | None = None, devant: int = 2) -> bytes:
    """Un PDF imaginé pour ``word`` : ``devant`` pages, puis une par titre du sommaire, le titre ``seul`` au bas de la page d'avant."""
    titres = [p.text for p in Document(io.BytesIO(word)).paragraphs if p.style.name in ("Heading 1", "Heading 2")]
    pages, signets = [["Garde"] for _ in range(devant)], []
    for titre in titres:
        if titre == seul:
            pages[-1].append(titre)
        signets.append((titre, len(pages) + (titre != seul)))
        pages.append(["Le texte."] if titre == seul else [titre, "Le texte."])
    return _pdf(*pages, signets=signets)


def test_les_numeros_s_ecrivent_une_fois_celui_d_un_titre_seul_est_a_la_page_suivante():
    word = _docx()
    repris = reprendre(word, _pages_de(word))
    n = len(_numeros(word))
    assert _numeros(repris) == [str(k) for k in range(3, 3 + n)]
    assert reprendre(repris, _pages_de(word)) is None                  # rien n'a bougé : pas de conversion de plus
    assert _numeros(reprendre(repris, _pages_de(word, devant=9))) == [str(k) for k in range(10, 10 + n)]
    repris = reprendre(word, _pages_de(word, SEUL))
    assert _numeros(repris) == [str(k) for k in range(3, 3 + n)] and _sauts(repris) == [SEUL]


def test_le_word_remis_a_les_numeros_sans_saut_de_page(monkeypatch):
    """Word garde lui-même un titre avec son texte ; un saut de page y resterait quand l'entreprise retouche son mémoire."""
    word = _docx()
    monkeypatch.setattr(pdf_export, "soffice_available", lambda: True)
    monkeypatch.setattr(pdf_export, "convertir_en_pdf", lambda *a, **k: _pages_de(word, SEUL))
    remis = pdf_export.docx_numerote(word)
    assert _numeros(remis) == [str(k) for k in range(3, 3 + len(_numeros(word)))] and _sauts(remis) == []


def test_le_pdf_est_relu_apres_chaque_conversion(monkeypatch):
    word = _docx()
    juste, avec_un_titre_seul = _pages_de(word), _pages_de(word, SEUL)

    def conversions(*pdfs: bytes) -> int:
        suite, faites = itertools.cycle(pdfs), []
        monkeypatch.setattr(pdf_export, "_convertir", lambda docx, timeout=None: faites.append(docx) or next(suite))
        pdf_export.docx_to_pdf(word)
        return len(faites)

    assert conversions(juste) == 2
    assert conversions(avec_un_titre_seul, juste, juste) == 2
    assert conversions(juste, avec_un_titre_seul, juste) == 3
    assert conversions(avec_un_titre_seul) == 2                        # un saut de page posé ne se pose pas deux fois
    assert conversions(juste, _pages_de(word, devant=3)) == 1 + pdf_export.REPRISES_MAX     # des numéros qui bougent toujours : on s'arrête


@needs_soffice
def test_pdf_sommaire_rempli_titres_et_numeros_justes(tmp_path):
    pdf_octets = pdf_export.docx_to_pdf(_docx())
    chemin = tmp_path / "m.pdf"
    chemin.write_bytes(pdf_octets)
    lecteur = PdfReader(io.BytesIO(pdf_octets))
    assert len(lecteur.pages) >= 6

    def texte(page: int) -> str:
        return subprocess.run(["pdftotext", "-f", str(page), "-l", str(page), "-layout", str(chemin), "-"],
                              capture_output=True, text=True).stdout

    sommaire = texte(2)
    assert "Sommaire" in sommaire
    assert "se remplit" not in sommaire and "F9" not in sommaire        # pas le texte provisoire

    # chaque ligne « Titre ........ N » : N est la page où le titre est réellement
    lignes = [re.match(r"^\s*(.+?)\s*\.{2,}\s*(\d+)\s*$", l) for l in sommaire.splitlines()]
    entrees = [(m.group(1), int(m.group(2))) for m in lignes if m]
    assert len(entrees) >= 8, sommaire
    assert entrees[0] == ("PRÉAMBULE", 3)
    pages_distinctes = {n for _, n in entrees}
    assert len(pages_distinctes) >= 4
    for titre, numero in entrees:
        titres_de_la_page = [l.strip() for l in texte(numero).splitlines()]
        assert titre in titres_de_la_page, f"« {titre} » absent de la page {numero}"


@needs_soffice
def test_une_seule_conversion_libreoffice_a_la_fois(monkeypatch, tmp_path):
    """Deux exports simultanés (VPS 2 vCPU) : les conversions s'enchaînent."""
    actifs, pic = [0], [0]
    verrou = threading.Lock()
    reel = libreoffice_isole._executer

    def surveille(*a, **kw):
        with verrou:
            actifs[0] += 1
            pic[0] = max(pic[0], actifs[0])
        try:
            time.sleep(0.2)
            return reel(*a, **kw)
        finally:
            with verrou:
                actifs[0] -= 1

    monkeypatch.setattr(libreoffice_isole, "_executer", surveille)
    octets = build_memoire_docx({"preambule": "Texte fictif.", "partie_a": {}}, "P", "E")
    fils = [threading.Thread(target=pdf_export.docx_to_pdf, args=(octets,)) for _ in range(3)]
    for f in fils:
        f.start()
    for f in fils:
        f.join(timeout=300)
    assert pic[0] == 1
