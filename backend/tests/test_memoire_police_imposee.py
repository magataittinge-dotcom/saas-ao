"""Le mémoire écrit dans la police et la taille que l'acheteur impose (``services/caracteres.py``) : le Word, le compte des pages, l'écran.
Textes inventés."""
import io
import zipfile
from concurrent.futures import ThreadPoolExecutor

import pytest
from docx import Document
from docx.oxml.ns import qn

from models.project import TYPE_ADDITIF, Project, ProjectDocument
from services import memoire_markdown as md
from services.caracteres import HABITUELS, Caracteres
from services.docx_exporter import _largeurs_colonnes, bandeau, build_memoire_docx
from services.pages_memoire import pages_du_memoire
from services.pdf_export import convertir_en_pdf, soffice_available
from services.pdf_lecture import lire_pages
from services.visuels.texte import largeur
from tests.test_memoire_court import LONG, QUI, _court
from tests.test_memoire_limite_de_pages import ECRIT, PID, _dossier
from tests.test_pages_memoire import _dessins, _memoire

ARIAL, TIMES = Caracteres("Arial", 10.0, 9.0), Caracteres("Times New Roman", 12.0)
# (graine, police) : les pages relevées dans leurs PDF ; en Calibri 11, 14 pour la 87 et 15 pour la 94. 91 : un tableau y finit au ras d'une
# page, devant le planning couché.
COMPTES = {(87, ARIAL): 13, (94, ARIAL): 13, (87, TIMES): 15, (91, Caracteres("Arial", 11.0)): 18}


def _corps_ecrits(word: bytes) -> tuple[set[str], list[float], list[float]]:
    """(les polices nommées, les tailles de la page de garde, celles du reste)."""
    doc = Document(io.BytesIO(word))
    with zipfile.ZipFile(io.BytesIO(word)) as z:
        noms = {n for n in ("Calibri", "Arial", "Times New Roman") for f in z.namelist()
                if f.startswith("word/") and f.endswith(".xml") and "theme" not in f and "fontTable" not in f and f'"{n}"'.encode() in z.read(f)}
    garde, reste, devant = [], [], True
    for p in doc.element.body.iter(qn("w:p")):
        devant = devant and "Sommaire" not in "".join(t.text or "" for t in p.iter(qn("w:t")))
        (garde if devant else reste).extend(int(s.get(qn("w:val"))) / 2 for s in p.iter(qn("w:sz")))
    return noms, garde, reste


def test_le_word_suit_la_police_et_la_taille_partout_sauf_les_tailles_de_la_garde():
    avant, apres = (_corps_ecrits(build_memoire_docx(_memoire(87), **QUI, visuels=_dessins(87, _memoire(87)), caracteres=c)) for c in (HABITUELS, ARIAL))
    assert (avant[0], apres[0]) == ({"Calibri"}, {"Arial"})
    assert avant[1] == apres[1] and max(avant[1]) > 20
    assert [ARIAL.taille(t) for t in avant[2]] == apres[2] and min(apres[2]) == 9 < 9.5 <= max(apres[2])
    styles = Document(io.BytesIO(build_memoire_docx(ECRIT, **QUI, caracteres=ARIAL))).styles
    assert [styles[n].font.size.pt for n in ("Normal", "Heading 1")] == [10, 14.5]


def test_sans_demande_rien_ne_change():
    un = Caracteres("Calibri", 11.0, 0.0, {"document": "RC.pdf"})
    polices = [_corps_ecrits(build_memoire_docx(ECRIT, **QUI, caracteres=c)) for c in (HABITUELS, un)]
    assert polices[0] == polices[1]


@pytest.mark.skipif(not soffice_available(), reason="LibreOffice absent de cet environnement")
def test_les_pages_comptees_sont_celles_du_pdf():
    def pages(cas) -> int:
        contenu = _memoire(cas[0])
        return len(lire_pages(convertir_en_pdf(build_memoire_docx(contenu, **QUI, visuels=_dessins(cas[0], contenu), caracteres=cas[1]))))

    with ThreadPoolExecutor(3) as fils:
        assert dict(zip(COMPTES, fils.map(pages, COMPTES))) == COMPTES


def test_les_pages_comptees():
    comptes = {(graine, c): pages_du_memoire(_memoire(graine), visuels=_dessins(graine, _memoire(graine), images=False), caracteres=c).total
               for graine, c in COMPTES}
    assert comptes == COMPTES
    courts = [pages_du_memoire(_court(211), sommaire=False, bandeau=bandeau(**LONG), caracteres=c).total for c in (HABITUELS, ARIAL, TIMES)]
    assert courts == [6, 5, 6]


def test_un_mot_d_arial_n_est_pas_coupe_dans_sa_colonne():
    long = "Une phrase assez longue pour prendre toute la place qu'on lui laisse"
    tableau = md.Tableau([[md.Segment(t)] for t in ("Q", *"ABCDE")], [[[md.Segment(t)] for t in ("Commandement", *[long] * 5)]])
    onze = Caracteres("Arial", 11.0)
    place = _largeurs_colonnes(tableau, caracteres=onze)[0] * 72 / 2.54 - 9
    assert largeur("Commandement", onze.taille(9.5), True, "Arial") <= place


def _demander(client, db_session, org, phrase: str, additif: str = "") -> dict:
    _dossier(db_session, org.id, f"Le mémoire technique est {phrase}.\n", contenu=ECRIT)
    if additif:
        db_session.add(ProjectDocument(id="additif", project_id=PID, type=TYPE_ADDITIF, file_url="", file_name="Additif 1.pdf", extracted_text=additif))
    db_session.get(Project, PID).maitre_ouvrage = "Ville de Clairval"
    db_session.commit()
    return client.get(f"/api/projects/{PID}/export/memoire-info").json()


def test_l_ecran_le_dit_et_le_word_le_suit(client, db_session, test_org):
    info = _demander(client, db_session, test_org, "limité à 20 pages, en police Arial, taille 9 ou 10")
    assert (info["caracteres"]["police"], info["caracteres"]["corps"]) == ("Arial", 10)
    assert "police Arial, taille 9 ou 10" in info["caracteres"]["source"]["extrait"] and info["caracteres"]["source"]["document"]
    word = client.get(f"/api/projects/{PID}/memoire/export-docx").content
    assert _corps_ecrits(word)[0] == {"Arial"}


def test_un_additif_change_la_police(client, db_session, test_org):
    info = _demander(client, db_session, test_org, "écrit en Arial 10", "Le mémoire technique est écrit en Times New Roman, taille 12.")
    assert (info["caracteres"]["police"], info["caracteres"]["corps"], info["caracteres"]["source"]["document"]) == ("Times New Roman", 12, "Additif 1.pdf")


def test_sans_demande_l_ecran_n_en_dit_rien(client, db_session, test_org):
    assert _demander(client, db_session, test_org, "limité à 20 pages")["caracteres"] is None
