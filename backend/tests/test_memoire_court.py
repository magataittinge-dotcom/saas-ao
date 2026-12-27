"""Un mémoire limité à six pages : un bandeau à la place de la page de garde, pas de sommaire, et le compte des pages qui le suit.
Textes inventés."""
import io
import random
from concurrent.futures import ThreadPoolExecutor

import pytest
from docx import Document
from docx.oxml.ns import qn

from models.project import Project
from services import pdf_export
from services.docx_exporter import bandeau, build_memoire_docx
from services.limite_pages import Presentation, presentation
from services.pages_memoire import pages_du_memoire
from services.pdf_export import convertir_en_pdf, soffice_available
from services.pdf_lecture import lire_pages
from tests.test_memoire_limite_de_pages import ECRIT, PID, _dossier
from tests.test_pages_memoire import _memoire
from tests.test_word_sommaire import _pages_de, _sauts

QUI = {"project_name": "École des Tilleuls", "org_name": "Marchal Façades", "lot_name": "Lot 06 : Maçonnerie", "maitre_ouvrage": "Ville de Clairval",
       "org_address": "12 rue des Tilleuls, 49000 Angers", "org_siret": "12345678900011"}
LONG = {**QUI, "objet_marche": "Restauration des façades et des couvertures de l'ancien logis, reprise des maçonneries en pierre de taille et des "
                               "enduits à la chaux, consolidation des fondations et drainage périphérique du bâtiment principal"}
COURT = {"garde": False, "sommaire": False}


def _limite(pages, *sans):
    return {"pages": pages, "sans": list(sans)}


@pytest.mark.parametrize("limite, attendue", [
    (None, (True, True)), (_limite(7), (True, True)), (_limite(6), (False, False)), (_limite(3), (False, False)),
    (_limite(3, "garde"), (True, False)),                 # « hors page de garde » : elle ne prend la place de rien
    (_limite(3, "garde", "sommaire"), (True, True)),
])
def test_devant_un_texte_tres_court_il_ne_reste_que_ce_que_l_acheteur_ne_compte_pas(limite, attendue):
    assert presentation(limite) == Presentation(*attendue)


def _ouvrir(contenu=ECRIT, qui=QUI, **plus):
    return Document(io.BytesIO(build_memoire_docx(contenu, **qui, **plus)))


def test_le_bandeau_dit_ce_que_dirait_la_page_de_garde():
    doc = _ouvrir(**COURT)
    tete = [p.text for p in doc.paragraphs[:5]]
    assert tete[:3] == ["Mémoire technique · Maître d'ouvrage\u00a0: Ville de Clairval", "École des Tilleuls", "Lot 06\u00a0: Maçonnerie"]
    assert tete[3].startswith("Marchal Façades · 12 rue des Tilleuls, 49000 Angers · SIRET\u00a012345678900011 · ") and tete[4] == "Préambule"
    assert doc.paragraphs[3]._p.pPr.find(qn("w:pBdr")) is not None and doc.paragraphs[2]._p.pPr.find(qn("w:pBdr")) is None
    assert not [p for p in doc.paragraphs if p.text == "Sommaire" or p.style.name.startswith("TOC") or p.paragraph_format.page_break_before]


def test_la_premiere_page_porte_du_texte_elle_est_numerotee():
    numerotee = ["PAGE" in s.first_page_footer._element.xml for s in (_ouvrir(**COURT).sections[0], _ouvrir().sections[0])]
    assert numerotee == [True, False]


def test_le_bandeau_sans_acheteur_ni_lot_ni_raison_sociale():
    lignes = bandeau("École", "")
    assert [ligne.texte for ligne in lignes][:2] == ["Mémoire technique", "École"] and len(lignes) == 3
    assert "À compléter" in _ouvrir(qui={"project_name": "École", "org_name": ""}, **COURT).paragraphs[2].text
    # un objet long s'écrit plus petit
    assert bandeau(**LONG)[1].taille < bandeau(**QUI)[1].taille


def test_la_page_de_garde_que_l_acheteur_ne_compte_pas_est_suivie_du_texte():
    doc = _ouvrir(sommaire=False)
    ouvrent = [p.text for p in doc.paragraphs if p.paragraph_format.page_break_before]
    assert ouvrent == ["Préambule"] and not [p for p in doc.paragraphs if p.text == "Sommaire"]


def _court(graine: int) -> dict:
    """D'une à six pages : une ou deux sections par partie d'un mémoire tiré au sort."""
    r = random.Random(graine)
    return {partie: dict(list(sections.items())[:r.randint(0, 2)]) if isinstance(sections, dict) else sections
            for partie, sections in _memoire(graine).items()}


# (graine, bandeau) : les pages relevées dans leurs PDF.
COMPTES = {(203, "court"): 1, (208, "court"): 3, (211, "long"): 6, (219, "garde"): 6}


def _mise_en_page(genre: str) -> tuple[dict, dict]:
    return (LONG if genre == "long" else QUI), ({"sommaire": False} if genre == "garde" else COURT)


@pytest.mark.skipif(not soffice_available(), reason="LibreOffice absent de cet environnement")
def test_les_pages_comptees_sont_celles_du_pdf():
    def pages(cas) -> int:
        qui, plus = _mise_en_page(cas[1])
        return len(lire_pages(convertir_en_pdf(build_memoire_docx(_court(cas[0]), **qui, **plus))))

    with ThreadPoolExecutor(3) as fils:
        assert dict(zip(COMPTES, fils.map(pages, COMPTES))) == COMPTES


def test_les_pages_comptees():
    comptes = {}
    for cas in COMPTES:
        qui, plus = _mise_en_page(cas[1])
        comptes[cas] = pages_du_memoire(_court(cas[0]), sommaire=False, bandeau=() if cas[1] == "garde" else bandeau(**qui))
    assert {cas: pages.total for cas, pages in comptes.items()} == COMPTES
    assert comptes[208, "court"].comptees() == comptes[208, "court"].comptees(["garde", "sommaire"]) == 3      # rien à en retirer
    assert (comptes[219, "garde"].comptees(), comptes[219, "garde"].comptees(["garde"])) == (6, 5)


def test_un_titre_laisse_seul_en_bas_de_page_se_reprend_aussi_sans_sommaire(monkeypatch):
    word = build_memoire_docx(ECRIT, **QUI, **COURT)
    seul = [p.text for p in Document(io.BytesIO(word)).paragraphs if p.style.name == "Heading 2"][-1]
    suite, faites = iter([_pages_de(word, seul, devant=1), _pages_de(word, devant=1)]), []
    monkeypatch.setattr(pdf_export, "_convertir", lambda docx, timeout=None: faites.append(docx) or next(suite))
    pdf_export.docx_to_pdf(word)
    assert len(faites) == 2 and _sauts(faites[1]) == [seul]
    # le Word remis n'a aucun numéro à écrire : LibreOffice n'est pas appelé
    monkeypatch.setattr(pdf_export, "soffice_available", lambda: True)
    monkeypatch.setattr(pdf_export, "convertir_en_pdf", lambda *a, **k: pytest.fail("conversion inutile"))
    assert pdf_export.docx_numerote(word) == word


@pytest.mark.parametrize("phrase, retires, tete, pages", [
    ("limité à 3 pages", ["la page de garde", "le sommaire"], "Mémoire technique · Maître d'ouvrage\u00a0: Ville de Clairval", (1, 1)),
    ("limité à 3 pages hors page de garde", ["le sommaire"], "Mémoire technique", (2, 1)),
    ("limité à 12 pages", [], "Mémoire technique", (3, 3)),
])
def test_le_word_l_ecran_et_le_compte_disent_la_meme_chose(client, db_session, test_org, phrase, retires, tete, pages):
    _dossier(db_session, test_org.id, f"Le mémoire technique est {phrase}.\n", contenu=ECRIT)
    db_session.get(Project, PID).maitre_ouvrage = "Ville de Clairval"
    db_session.commit()
    info = client.get(f"/api/projects/{PID}/export/memoire-info").json()
    assert (info["dessins_retires"], (info["pages"], info["pages_comptees"]), info["depassement"]) == (retires, pages, None)
    word = client.get(f"/api/projects/{PID}/memoire/export-docx")
    textes = [p.text for p in Document(io.BytesIO(word.content)).paragraphs if p.text]
    assert tete in textes[:4] and ("Sommaire" in textes) == ("le sommaire" not in retires)


@pytest.mark.parametrize("qui, mots, puces", [(QUI, 5, 29), (QUI, 12, 20), (LONG, 5, 27), (LONG, 9, 22)])
def test_au_bas_de_la_premiere_page_le_bandeau_et_son_trait_comptent(qui, mots, puces):
    """Une ligne de plus passe à la page suivante : relevé dans les PDF."""
    def pages(n: int) -> int:
        contenu = {"partie_c": {"effectifs": "Un mot.\n\n" * mots + "- un\n" * n}}
        return pages_du_memoire(contenu, sommaire=False, bandeau=bandeau(**qui)).total
    assert (pages(puces), pages(puces + 1)) == (1, 2)
