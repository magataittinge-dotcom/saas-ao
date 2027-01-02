"""Les pages que fera le cadre de l'acheteur une fois rempli (services/pages_cadre.py), comptées sans l'écrire. Cadres inventés."""
import io
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy

import pytest
from docx.enum.table import WD_ROW_HEIGHT_RULE
from docx.enum.text import WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt
from pypdfium2 import PdfDocument

from services import cadre_rempli as cr
from services.cadre_rempli import CadreIllisible, CadreInadapte
from services.caracteres import HABITUELS, Caracteres
from services.document_processor import texte_docx
from services.libreoffice_isole import convertir_en_pdf, soffice_available
from services.pages_cadre import PagesDesCadres, PagesDuCadre, compteur
from services.parties_annoncees import listes_du_memoire
from services.visuels.modele import Visuel
from tests.cadre_fabrique import CANDIDAT, HUMAINS, LOT, METHODE, TECHNIQUE, cadre, cadre_par_critere, contenu, memoire_pour

LIBELLES = {HUMAINS: "Moyens humains et matériels", METHODE: "Méthodologie d'exécution"}
TITRES = ("1. Moyens humains et matériels", "2. Méthodologie d'exécution")
GARDE = ("Ville inventée", "Cadre de mémoire technique")


def _long(mots: int, **plus) -> dict:
    """Le mémoire de `cadre_fabrique`, chaque partie de ``mots`` mots."""
    texte = "\n\n".join(" ".join(["chantier"] * min(60, mots - i)) for i in range(0, mots, 60))
    return contenu(partie_a={"organigramme": texte}, partie_c={"materiels": texte, "methodologie": texte}, **plus)


def _compter(octets: bytes, contenu: dict, libelles=LIBELLES, **plus) -> PagesDuCadre:
    return compteur(octets, libelles=libelles, candidat=CANDIDAT, lot=LOT, **plus)(contenu)


def _page_apres(rang: int):
    """La page tourne après ce paragraphe."""
    return lambda doc: doc.paragraphs[rang].add_run().add_break(WD_BREAK.PAGE)


def _etroite(doc) -> None:
    """La case de droite du premier tableau ne fait que quatre centimètres."""
    for colonne, largeur in zip(doc.tables[0]._tbl.tblGrid.findall(qn("w:gridCol")), ("8046", "2298")):
        colonne.set(qn("w:w"), largeur)


def _en_colonnes(critere: tuple) -> tuple[bytes, dict, dict]:
    """(un cadre à deux colonnes, ses chapitres, le mémoire qui le suit)."""
    octets = cadre_par_critere(*critere)
    liste = listes_du_memoire([{"texte": texte_docx(io.BytesIO(octets)), "source": {}, "cadre": True}])[0]
    return octets, {p["id"]: p["libelle"] for p in liste["parties"]}, memoire_pour(liste)


# ── Celles du fichier remis ─────────────────────────────────────────────────

def test_le_compte_ne_change_pas_d_une_fois_sur_l_autre():
    """Une ligne de l'acheteur se reconnaît à son objet : relu, il portait parfois le numéro d'un autre, et la ligne sa hauteur."""
    questions = [[(f"Question {n} " + "détail " * (17 * n % 90), "¶".join(["Consigne " * (n % 7 + 1)] * (n % 4 + 1)))] for n in range(60)]
    octets = cadre(TITRES[0], [("",)], *(rangee for question in questions for rangee in (question, "")), TITRES[1], [("",)])
    assert len({_compter(octets, _long(200)) for _ in range(6)}) == 1


@pytest.mark.skipif(not soffice_available(), reason="LibreOffice absent de cet environnement")
def test_ce_sont_celles_du_fichier_rempli_et_converti():
    page = cadre(*GARDE, TITRES[0], "Décrire l'équipe.", "", "", "", TITRES[1], "Décrire les phases.", "", preparer=_page_apres(1))
    cases = cadre(TITRES[0], [("",)], TITRES[1], [("",)])
    octets, libelles, memoire = _en_colonnes(TECHNIQUE)
    for partie in ("partie_a", "partie_b", "partie_c"):
        memoire[partie] = {cle: " ".join(["chantier"] * 300) for cle in memoire[partie]}
    points = "………… " * 900
    a_la_main = cadre(TITRES[0], "Décrire l'équipe.", points, "", "VALEUR ENVIRONNEMENTALE", TITRES[1], points, points, "", preparer=_page_apres(3))
    encadres = cadre(TITRES[0], "1.1 Équipe dédiée", [("Nombre de personnes", "")], "1.2 Matériel du chantier", [("Décrire le matériel",), ("¶¶¶¶¶",)], TITRES[1],
                     [("Décrire les phases",), ("¶¶¶¶¶",)], "3. Offre variante", [("",)], preparer=_etroite)
    avec_variante = {**LIBELLES, "variante": "Offre variante"}
    essais = [(encadres, avec_variante, _long(30)), (encadres, avec_variante, _long(500)), (a_la_main, LIBELLES, _long(30)), (page, LIBELLES, _long(30)), (page, LIBELLES, _long(700)), (cases, LIBELLES, _long(700)), (octets, libelles, memoire)]

    def reelles(essai) -> int:
        octets, libelles, contenu = essai
        return len(PdfDocument(convertir_en_pdf(cr.remplir(octets, contenu, libelles=libelles, candidat=CANDIDAT, lot=LOT, titre="T", org_name="N"))))

    with ThreadPoolExecutor(3) as fils:
        assert [_compter(octets, contenu, libelles).total for octets, libelles, contenu in essais] == list(fils.map(reelles, essais))


def test_l_air_laisse_sous_une_case_etroite_compte(monkeypatch):
    def pages() -> float:
        return _compter(cadre(TITRES[0], [("Nombre de personnes", "")], TITRES[1], [("",)], preparer=_etroite), _long(30)).occupees
    avant = pages()
    monkeypatch.setattr(cr, "SOUS_LA_CASE", cr.SOUS_LA_CASE + 200)
    assert pages() > avant + 0.2


def test_la_page_de_garde_de_l_acheteur_est_a_part():
    apres = cadre(*GARDE, *TITRES, preparer=_page_apres(1))
    avant = cadre(*GARDE, *TITRES, preparer=lambda doc: setattr(doc.paragraphs[2].paragraph_format, "page_break_before", True))
    sans = cadre(*GARDE, *TITRES)
    assert [_compter(octets, _long(30))[:2] for octets in (apres, avant, sans)] == [(1, 1), (1, 1), (0, 1)]
    pages = _compter(apres, _long(30))
    assert (pages.total, pages.comptees(), pages.comptees(("garde", "sommaire"))) == (2, 1, 1)


@pytest.mark.parametrize("tourne, pages", [(True, 2), (False, 1)])
def test_un_saut_entre_deux_rubriques_ouvre_une_page(tourne, pages):
    octets = cadre(*TITRES, preparer=lambda doc: setattr(doc.paragraphs[1].paragraph_format, "page_break_before", tourne))
    assert _compter(octets, _long(30))[:2] == (0, pages)


def test_un_saut_ecrit_dans_une_case_ne_tourne_pas_la_page():
    def saut(doc):
        for tableau in doc.tables:
            tableau.cell(0, 0).paragraphs[0].add_run().add_break(WD_BREAK.PAGE)
    compte, sans = (_compter(cadre([(TITRES[0],)], "", [(TITRES[1],)], "", preparer=p), _long(30)) for p in (saut, None))
    assert compte == sans and compte[:2] == (0, 1)


def test_un_pied_en_tableau_prend_la_hauteur_de_sa_rangee():
    """« Cadre | page | 2 | / | 6 » : cinq cases sur une ligne, et non cinq lignes."""
    def pied(cases):
        def preparer(doc):
            rangee = doc.sections[0].footer.add_table(1, cases, Cm(16)).rows[0]
            for case in rangee.cells:
                case.text = "page"
        return preparer
    un, huit = (_compter(cadre(*TITRES, preparer=pied(n)), _long(3000)).occupees for n in (1, 8))
    assert un == huit


def test_un_chapitre_dont_l_acheteur_compte_les_pages_ouvre_la_sienne():
    octets, long = cadre(*GARDE, *TITRES, preparer=_page_apres(1)), _long(60)
    a_la_suite, en_haut = (_compter(octets, long, en_haut=ids) for ids in ((), (METHODE,)))
    assert (a_la_suite[:2], en_haut[:2]) == ((1, 1), (1, 2))
    assert _compter(octets, long, en_haut=(HUMAINS,)) == a_la_suite                              # il y est déjà


def test_le_premier_chapitre_se_compte_avec_le_preambule_qui_l_ouvre():
    long = _long(100, preambule="Notre réponse. " * 25)
    compter = compteur(cadre(*GARDE, *TITRES), libelles=LIBELLES, candidat=[], lot=LOT, en_haut=(HUMAINS, METHODE))
    seul, court = compter(long, (HUMAINS,)).occupees, compter({**long, "preambule": ""}, (HUMAINS,)).occupees
    assert court + 0.03 < seul < 1
    assert compter(long)[:2] == (1, 2)                                                            # la garde, et une page à chacun


@pytest.mark.skipif(not soffice_available(), reason="LibreOffice absent de cet environnement")
def test_chaque_chapitre_limite_tient_sur_ses_feuilles():
    essais = [(cadre(*GARDE, *TITRES, preparer=saut), en_haut) for saut in (None, _page_apres(1)) for en_haut in ((), (HUMAINS, METHODE))]

    def feuilles(essai) -> list[int]:
        octets, en_haut = essai
        pdf = PdfDocument(convertir_en_pdf(cr.remplir(octets, _long(200, preambule="Notre réponse. " * 25), libelles=LIBELLES, candidat=[], lot=LOT,
                                                      titre="T", org_name="N", en_haut=en_haut)))
        textes = [page.get_textpage().get_text_bounded() for page in pdf]
        assert all(t.strip() for t in textes)                                                     # pas de feuille blanche
        return [next(n for n, t in enumerate(textes) if mots in t) for mots in ("Notre réponse", TITRES[0], TITRES[1])] + [len(textes)]

    with ThreadPoolExecutor(3) as fils:
        assert list(fils.map(feuilles, essais)) == [[0, 0, 1, 2], [1, 1, 3, 4], [1, 1, 2, 3], [1, 1, 3, 4]]


def test_deux_fichiers_s_ajoutent():
    deux = PagesDesCadres((PagesDuCadre(1, 2, 1.4), PagesDuCadre(0, 3, 2.25)))
    assert (deux.garde, deux.total, deux.comptees(), deux.occupees) == (1, 6, 5, pytest.approx(3.65))


# ── Ce que prennent les lignes de l'acheteur ─────────────────────────────────

def _place(*blocs, contenu=None, preparer=None) -> float:
    """La part de page occupée."""
    return _compter(cadre(*blocs, preparer=preparer), contenu or _long(30)).occupees


def test_ses_consignes_prennent_leur_place_et_ses_lignes_vides_une_seule():
    seul = _place(*TITRES)
    assert _place(TITRES[0], "Décrire l'équipe et son encadrement. " * 40, TITRES[1]) > seul + 0.2
    vides = [_place(TITRES[0], "Décrire l'équipe.", *[""] * n, TITRES[1]) for n in (0, 1, 2, 30)]
    assert vides[0] < vides[1] == vides[2] == vides[3]


def test_les_pointilles_pour_ecrire_a_la_main_ne_prennent_plus_de_place():
    def place(*dessous) -> float:
        return _place(TITRES[0], *dessous, TITRES[1], *dessous, contenu=_long(200))

    assert place("………… " * 900) == place("") and place("………… " * 900, "", "______" * 40) == place("")


@pytest.mark.skipif(not soffice_available(), reason="LibreOffice absent de cet environnement")
def test_une_page_pleine_ne_pousse_pas_le_saut_sur_une_feuille_blanche():
    octets = cadre(TITRES[0], "", TITRES[1], preparer=_page_apres(1))

    def blanches(mots: int) -> list[int]:
        pdf = PdfDocument(convertir_en_pdf(cr.remplir(octets, _long(mots), libelles=LIBELLES, candidat=CANDIDAT, lot=LOT, titre="T", org_name="N")))
        return [n for n, page in enumerate(pdf, 1) if not page.get_textpage().get_text_range().strip()]

    with ThreadPoolExecutor(3) as fils:
        assert [n for siennes in fils.map(blanches, range(138, 160, 3)) for n in siennes] == []


def test_l_air_mis_entre_une_reponse_et_le_titre_suivant_se_compte():
    """Sans ligne vide, l'acheteur colle son titre suivant à la réponse : douze points les séparent, que la page n'a plus."""
    def prise(air: int) -> float:
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr("services.cadre_rempli.AIR", air)
            return _place(*TITRES)
    assert prise(0) + 0.01 < prise(12) < prise(24)


def test_un_preambule_bref_n_a_pas_de_titre_a_compter():
    soixante, un_de_plus = (_place(*TITRES, contenu=contenu(preambule=" ".join(["un"] * mots))) for mots in (60, 61))
    assert soixante + 0.05 < un_de_plus            # un titre et ses blancs, plus une ligne


def test_la_taille_dite_par_le_texte_son_style_ou_le_document():
    def en_grand(doc):
        doc.paragraphs[1].runs[0].font.size = Pt(24)

    def par_le_style(doc):
        doc.styles["Normal"].font.size = Pt(24)
        for p in doc.paragraphs[0], doc.paragraphs[2]:
            p.runs[0].font.size = Pt(11)
    blocs = (TITRES[0], "Décrire l'équipe. " * 20, TITRES[1])
    normal, titres, grand = _place(*blocs), _place(*TITRES), _place(*blocs, preparer=en_grand)
    assert grand - titres > 3 * (normal - titres) and _place(*blocs, preparer=par_le_style) == pytest.approx(grand, abs=0.02)


def test_une_rangee_garde_sa_hauteur_hors_des_rubriques_seulement():
    def haute(rang):
        def regler(doc):
            rangee = doc.tables[rang].rows[0]
            rangee.height, rangee.height_rule = Pt(300), WD_ROW_HEIGHT_RULE.AT_LEAST
        return regler
    blocs = ([("Cadre", "Candidat")], TITRES[0], [("",)], TITRES[1], [("",)])
    normal = _place(*blocs)
    assert _place(*blocs, preparer=haute(0)) > normal + 0.35 and _place(*blocs, preparer=haute(1)) == normal


def test_l_en_tete_d_un_tableau_revient_a_chaque_page():
    def qui_revient(doc):
        pr = doc.tables[0].rows[0]._tr.get_or_add_trPr()
        pr.append(OxmlElement("w:tblHeader"))
    blocs = ([("Question ¶" * 8, "Réponse"), ("Moyens humains et matériels", ""), ("Méthodologie d'exécution", "")],)
    long = _long(900)
    fixe, revient = (_place(*blocs, contenu=long, preparer=p) for p in (None, qui_revient))
    assert fixe > 3 and revient > fixe + 0.3


def test_un_en_tete_plus_haut_que_la_marge_pousse_le_texte():
    def haut(doc):
        doc.sections[0].header.paragraphs[0].text = "Référence de la consultation\n" * 25
    assert _place(*TITRES, contenu=_long(300), preparer=haut) > 1.2 * _place(*TITRES, contenu=_long(300))


def test_un_dessin_de_l_entreprise_prend_la_sienne():
    dessin = Visuel(("partie_a", "organigramme"), '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"/>', "Organigramme", "L'équipe")
    octets = cadre(*TITRES)
    assert _compter(octets, _long(30), visuels=[dessin]).occupees > _compter(octets, _long(30)).occupees + 0.5


# ── Un cadre qui ne se remplit pas ───────────────────────────────────────────

def test_un_cadre_illisible_ou_sans_tous_les_chapitres_se_dit():
    with pytest.raises(CadreIllisible):
        compteur(b"pas un Word", libelles=LIBELLES)
    compter = compteur(cadre(TITRES[0]), libelles=LIBELLES)
    with pytest.raises(CadreInadapte):
        compter(contenu())


def test_un_memoire_ne_change_pas_le_compte_du_suivant():
    compter = compteur(cadre(*TITRES), libelles=LIBELLES, candidat=CANDIDAT, lot=LOT)
    court, long = _long(30), _long(900)
    copie = deepcopy(long)
    premier = compter(court)
    assert compter(long).corps > 3 and compter(court) == premier and long == copie


def test_la_police_imposee_change_la_place_que_prennent_les_reponses():
    """Comptées comme le PDF les montre : la petite police ne laisse pas une page de moins à l'écran que dans le fichier."""
    octets, memoire, grande = cadre(*TITRES), _long(900), Caracteres("Arial", 14, 14)
    habituel, compte = (_compter(octets, memoire, caracteres=c).total for c in (HABITUELS, grande))
    fichier = cr.remplir(octets, memoire, libelles=LIBELLES, candidat=CANDIDAT, lot=LOT, titre="T", org_name="N", caracteres=grande)
    assert compte > habituel + 1
    if soffice_available():
        assert 0 <= compte - len(PdfDocument(convertir_en_pdf(fichier))) <= 1          # jamais moins qu'il n'y en a
