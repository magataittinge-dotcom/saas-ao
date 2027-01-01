"""La case où l'acheteur pose plusieurs questions, des lignes vides sous chacune : chaque réponse vient sous la sienne. Cadres inventés."""
import io

import pytest
from docx import Document
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn
from pypdf import PdfReader

from services import cadre_rempli as cr
from services.libreoffice_isole import convertir_en_pdf, soffice_available
from services.pages_cadre import compteur
from tests.cadre_fabrique import CANDIDAT, EFFECTIF, HUMAINS, LOT, MATERIEL, METHODE, NOM, cadre, contenu, lu

LIBELLES = {HUMAINS: "Moyens humains et matériels", METHODE: "Méthodologie d'exécution"}
PHASES = "Nous suivons trois phases."


def remplir(fichier: bytes) -> bytes:
    return cr.remplir(fichier, contenu(), libelles=LIBELLES, candidat=CANDIDAT, lot=LOT, titre="Marché inventé", org_name=NOM)


def tableaux(octets: bytes) -> list[list]:
    """Les rangées de chaque tableau."""
    return [t.findall(qn("w:tr")) for t in Document(io.BytesIO(octets)).element.body.findall(qn("w:tbl"))]


def dit(rangee) -> str:
    return "".join(t.text or "" for t in rangee.iter(qn("w:t")))


DEUX_CRITERES = ([("Sous-critère n° 1 (15 points) : Moyens humains et matériels",), ("- Équipe dédiée (nombre et compétences)¶¶¶¶- Matériel du chantier¶¶¶",)], "",
                 [("Sous-critère n° 2 (25 points) : Méthodologie d'exécution",), ("Décrire les phases.¶¶¶",)])


def test_chaque_question_de_la_case_a_sa_reponse_dessous():
    octets = remplir(cadre(*DEUX_CRITERES))
    lignes = [ligne[0].strip() for ligne in lu(octets) if isinstance(ligne, list)]
    assert lignes[:5] == ["Sous-critère n° 1 (15 points) : Moyens humains et matériels", "- Équipe dédiée (nombre et compétences)", EFFECTIF,
                          "- Matériel du chantier", MATERIEL]
    assert lignes[5].startswith("Sous-critère n° 2") and PHASES in "".join(lignes[6:])


def test_a_l_oeil_la_case_reste_une():
    titre, equipe, reponse, materiel, seconde = tableaux(remplir(cadre(*DEUX_CRITERES)))[0]

    def sans_filet(rangee) -> list[str]:
        filets = rangee.find(f"{qn('w:tc')}/{qn('w:tcPr')}/{qn('w:tcBorders')}")
        return [] if filets is None else [el.tag.rpartition("}")[2] for el in filets if el.get(qn("w:val")) == "nil"]

    assert [sans_filet(r) for r in (titre, equipe, reponse, materiel, seconde)] == [[], ["bottom"], ["top", "bottom"], ["top", "bottom"], ["top"]]


def test_la_question_tient_a_sa_reponse_d_une_page_a_l_autre():
    titre, equipe, reponse, materiel, _ = tableaux(remplir(cadre(*DEUX_CRITERES)))[0]
    solidaire = [any(k.get(qn("w:val")) == "1" for k in r.iter(qn("w:keepNext"))) for r in (titre, equipe, reponse, materiel)]
    assert solidaire == [False, True, False, True]
    # la première rangée d'un tableau, jamais : LibreOffice ne le couperait plus ; ni celle qui porte déjà sa réponse
    en_tete = remplir(cadre([("Moyens humains et matériels",), ("¶¶",)], "", [("Méthodologie d'exécution",), ("¶¶",)]))
    a_cote = remplir(cadre([("Rubrique", "Réponse"), ("Moyens humains et matériels", ""), ("Méthodologie d'exécution", "")]))
    assert not any(k.get(qn("w:val")) == "1" for octets in (en_tete, a_cote) for rangees in tableaux(octets) for r in rangees for k in r.iter(qn("w:keepNext")))


@pytest.mark.skipif(not soffice_available(), reason="LibreOffice absent de cet environnement")
def test_une_longue_reponse_suit_sa_question_sans_laisser_de_page_blanche():
    long = "\n\n".join([" ".join(["chantier"] * 60)] * 12)
    memoire = contenu(partie_a={"organigramme": long}, partie_c={"materiels": long, "methodologie": long})
    for fichier in (cadre(*DEUX_CRITERES), cadre([("Rubrique", "Réponse"), ("Moyens humains et matériels", ""), ("Méthodologie d'exécution", "")])):
        pages = compteur(fichier, libelles=LIBELLES, candidat=CANDIDAT, lot=LOT)(memoire)
        pdf = convertir_en_pdf(cr.remplir(fichier, memoire, libelles=LIBELLES, candidat=CANDIDAT, lot=LOT, titre="Marché inventé", org_name=NOM))
        assert pages.corps == len(PdfReader(io.BytesIO(pdf)).pages) > 2


def test_la_hauteur_de_la_case_et_ses_filets_propres():
    def preparer(doc):
        rangee = doc.tables[0].rows[-1]._tr
        rangee.insert(0, parse_xml(f'<w:trPr {nsdecls("w")}><w:cantSplit/><w:trHeight w:val="6000"/><w:jc w:val="center"/></w:trPr>'))
        rangee.find(qn("w:tc")).get_or_add_tcPr().append(parse_xml(
            f'<w:tcBorders {nsdecls("w")}><w:top w:val="single" w:sz="8"/><w:left w:val="double" w:sz="4"/><w:bottom w:val="single" w:sz="8"/></w:tcBorders>'))

    # au-dessus du premier titre, là où rien ne resserre les rangées : chacune aurait eu la hauteur de la case entière
    rangees = tableaux(remplir(cadre([("Présentation¶¶¶¶Certifications¶¶¶",)], "", *DEUX_CRITERES, preparer=preparer)))[0]
    assert [dit(r) for r in rangees] == ["Présentation", "", "Certifications", ""]
    for rangee in rangees:
        pr = rangee.find(qn("w:trPr"))
        assert [el.tag for el in pr] == [qn("w:jc")]
    filets = [[(el.tag.rpartition("}")[2], el.get(qn("w:val"))) for el in r.iter(qn("w:tcBorders")).__next__()] for r in rangees]
    assert filets[0] == [("top", "single"), ("left", "double"), ("bottom", "nil")]
    assert filets[1] == [("top", "nil"), ("left", "double"), ("bottom", "nil")] and filets[-1] == [("top", "nil"), ("left", "double"), ("bottom", "single")]


@pytest.mark.parametrize("case", [
    "Décrire l'équipe.¶¶Décrire le matériel.¶¶¶",                 # une ligne vide seule sépare deux consignes : une seule place
    "¶¶¶Décrire l'équipe et le matériel.¶¶¶",                     # des blancs au-dessus de la question n'en sont pas une
])
def test_une_case_d_une_seule_question_reste_entiere(case):
    octets = remplir(cadre([("1. Moyens humains et matériels",), (case,)], "", [("2. Méthodologie d'exécution",), ("¶¶",)]))
    rangees = tableaux(octets)[0]
    assert len(rangees) == 3 and "Décrire" in dit(rangees[1]) and EFFECTIF in dit(rangees[2]) and MATERIEL in dit(rangees[2])
    assert not [el for el in rangees[1].iter() if el.get(qn("w:val")) == "nil"]


def test_une_rangee_de_deux_cases_n_est_pas_coupee():
    octets = remplir(cadre("1. Moyens humains et matériels", [("Équipe¶¶¶Matériel¶¶¶", "Observations")], "2. Méthodologie d'exécution", [("¶¶",)]))
    assert [dit(r) for r in tableaux(octets)[0]] == ["ÉquipeMatérielObservations"]


def test_un_titre_raccourci_se_retrouve_au_debut_de_la_ligne_de_l_acheteur():
    cle = cr.cle_de("Fourniture des fiches produits et conformité")
    longue = cr.cle_de("Fourniture des fiches produits et conformité avec le CCTP lorsque l'entreprise propose un matériel différent mais équivalent")
    assert cr._est_le_titre(cle, longue) and not cr._est_le_titre(cle, f"3 {longue}")
    assert not cr._est_le_titre("la duree des travaux", "la duree des travaux est a indiquer dans le contrat ainsi que les delais d intervention")
