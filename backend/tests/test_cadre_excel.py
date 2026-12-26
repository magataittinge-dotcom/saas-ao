"""Le cadre de réponse que l'acheteur donne en Excel (« CRT ») : chaque question reçoit le renvoi à la partie du mémoire qui la traite,
et rien d'autre ne change dans son fichier. Cadres inventés, de la même forme que ceux des universités et des départements."""
import io
import zipfile

import pytest
from openpyxl import load_workbook
from openpyxl.packaging.custom import StringProperty
from openpyxl.styles import Alignment, Font
from openpyxl.worksheet.datavalidation import DataValidation
from pypdf import PdfReader, PdfWriter
from pypdf.generic import Fit

from services import cadre_excel, pdf_export
from services.cadre_rempli import CadreIllisible, CadreInadapte
from services.docx_sommaire import pages_des_parties
from services.libreoffice_isole import convertir_en_pdf
from services.structure_memoire import chapitres_du_memoire
from tests.cadre_fabrique import A_COMPLETER, CANDIDAT, CRT, HUMAINS, LOT, METHODE, NOM, contenu, tableur
from tests.pdf_fabrique import pdf_texte
from tests.test_marque_ia import _verifier_word as _verifier_marque

LIBELLES = {HUMAINS: "Moyens humains et matériels", METHODE: "Méthodologie d'exécution"}
FICHIER = "03_Memoire_technique.pdf"
PAGES = {"1. Moyens humains et matériels": (3, 5), "1.1 Équipe dédiée": (3, 3), "1.2 Matériel du chantier": (4, 5),
         "2. Méthodologie d'exécution": (6, 9)}
reel = pytest.mark.skipif(not pdf_export.soffice_available(), reason="LibreOffice absent de cet environnement")


def remplir(cadre: bytes, memoire: dict | None = None, *, lot: str | None = LOT, fichier: str = FICHIER, pages=PAGES) -> bytes:
    return cadre_excel.remplir(cadre, memoire or contenu(), libelles=LIBELLES, lot=lot, candidat=CANDIDAT, memoire=fichier, pages=pages)


def cases(octets: bytes, onglet: str | None = None) -> list[tuple]:
    classeur = load_workbook(io.BytesIO(octets))
    return [tuple(c or "" for c in rangee) for rangee in classeur[onglet or classeur.sheetnames[0]].iter_rows(values_only=True)]


def renvoi(ou: str) -> str:
    return f"Voir le mémoire technique, fichier « {FICHIER} », {ou}."


def restantes(cadre: bytes, memoire: dict | None = None) -> tuple[int, list[str]]:
    return cadre_excel.verifier(cadre, memoire or contenu(), libelles=LIBELLES, lot=LOT)


# ── Chaque question reçoit son renvoi ────────────────────────────────────────

def test_chaque_question_renvoie_a_la_partie_et_aux_pages_qui_la_traitent():
    apres = cases(remplir(tableur()))
    assert [r[2] for r in apres[4:]] == [renvoi("partie 1.1, page 3"), renvoi("partie 1.2, pages 4 et 5"), renvoi("partie 2, pages 6 à 9")]
    assert apres[1][1] == NOM
    reste = [[c for i, c in enumerate(r) if (n, i) not in {(1, 1), (4, 2), (5, 2), (6, 2)}] for n, r in enumerate(apres)]
    assert reste == [[c for i, c in enumerate((*r, "", "", "")[:4]) if (n, i) not in {(1, 1), (4, 2), (5, 2), (6, 2)}] for n, r in enumerate(CRT)]
    assert restantes(tableur()) == (3, [])


def test_les_sous_titres_de_la_partie_disent_ce_qu_on_y_lit():
    memoire = contenu()
    memoire["partie_c"]["methodologie"] = "### Préparation\n\nTexte.\n\n#### Piquetage\n\nTexte.\n\n### Gros œuvre :\n\nTexte."
    assert cases(remplir(tableur(), memoire))[6][2] == renvoi("partie 2, pages 6 à 9") + "\nPoints traités : Préparation ; Gros œuvre."
    memoire["partie_c"]["methodologie"] = "\n\n".join(f"### Phase {n}\n\nTexte." for n in range(1, 17))
    assert cases(remplir(tableur(), memoire))[6][2].endswith("Principaux points traités : " + " ; ".join(f"Phase {n}" for n in range(1, 15)) + ".")


def test_un_memoire_remis_en_word_se_cite_sans_pages():
    assert cases(remplir(tableur(), fichier="Memoire.docx", pages={}))[4][2] == "Voir le mémoire technique, fichier « Memoire.docx », partie 1.1."


def test_un_cadre_qui_ne_demande_que_le_chapitre():
    cadre = tableur([CRT[2], ("1", "Moyens humains et matériels", A_COMPLETER, ""), CRT[6]])
    assert cases(remplir(cadre))[1][2] == renvoi("partie 1, pages 3 à 5") + "\nPoints traités : 1.1 Équipe dédiée ; 1.2 Matériel du chantier."


def test_une_partie_que_le_cadre_ne_demande_pas_se_dit_avec_sa_voisine():
    sans_materiel, sans_equipe = tableur([*CRT[:5], CRT[6]]), tableur([*CRT[:4], *CRT[5:]])
    assert cases(remplir(sans_materiel))[4][2] == (
        renvoi("partie 1.1, page 3") + "\nVoir aussi : partie 1.2 « Matériel du chantier », pages 4 et 5.")
    assert cases(remplir(sans_equipe))[4][2] == renvoi("partie 1.2, pages 4 et 5") + "\nVoir aussi : partie 1.1 « Équipe dédiée », page 3."


def test_un_chapitre_que_le_cadre_n_a_pas_se_dit_sous_son_titre():
    sans_methode = cases(remplir(tableur(CRT[:6])))
    assert sans_methode[5][2].endswith("\nVoir aussi : partie 2 « Méthodologie d'exécution », pages 6 à 9.")


def test_une_question_ecrite_dans_un_tableau_de_criteres_avant_les_reponses():
    """La grille des critères redit les questions : c'est à la fin, là où l'on répond, qu'on écrit."""
    criteres = [("", q, "", "10 points") for q in ("Équipe dédiée", "Matériel du chantier", "Méthodologie d'exécution")]
    apres = cases(remplir(tableur([("", "Critère", "Réponse", "Points"), *criteres, *CRT[2:]])))
    assert [r[2] for r in apres[1:4]] == ["", "", ""] and all(r[2].startswith("Voir le mémoire") for r in apres[6:9])


@pytest.mark.parametrize("en_tetes, colonne", [
    (("Question", "Réponse du candidat", "Analyse de l'acheteur"), 1), (("Question", "Barème de notation", "Commentaires"), 2),
    (("Question", "Nombre de points", "Page du mémoire"), 2), (("Question", "", ""), 1)])
def test_la_reponse_va_sous_son_en_tete_jamais_sous_celui_de_la_note(en_tetes, colonne):
    questions = [("Équipe dédiée", "", ""), ("Matériel du chantier", "", ""), ("Méthodologie d'exécution", "", "")]

    def larges(classeur):
        for c in "ABC":
            classeur["CRT"].column_dimensions[c].width = 40
    apres = cases(remplir(tableur([en_tetes, *questions], preparer=larges)))
    assert [[i for i, c in enumerate(r) if c.startswith("Voir")] for r in apres[1:]] == [[colonne]] * 3


def test_la_reponse_sous_la_question_quand_l_acheteur_y_laisse_une_rangee():
    questions = ("Équipe dédiée", "Matériel du chantier", "Méthodologie d'exécution")
    apres = cases(remplir(tableur([rangee for q in questions for rangee in ((q,), (A_COMPLETER,))])))
    assert [r[0].startswith("Voir") for r in apres] == [False, True] * 3


def test_une_case_fusionnee_recoit_la_reponse_dans_sa_premiere_case():
    def fusionner(classeur):
        for r in (5, 6, 7):
            classeur["CRT"].merge_cells(f"C{r}:F{r}")
    octets = remplir(tableur([(*r[:3],) for r in CRT], preparer=fusionner))
    assert all(r[2].startswith("Voir") and not any(r[3:]) for r in cases(octets)[4:])
    assert {str(p) for p in load_workbook(io.BytesIO(octets))["CRT"].merged_cells.ranges} == {"C5:F5", "C6:F6", "C7:F7"}


def test_seul_l_onglet_du_lot_est_rempli():
    onglets = {"titre": "Lot 2", "Lot 1": CRT, "Consignes": [("Un onglet par lot",)]}
    octets = remplir(tableur(**onglets))
    assert cases(octets, "Lot 1") == cases(tableur(), "CRT") and cases(octets, "Lot 2")[4][2].startswith("Voir")


def test_un_onglet_masque_ne_sert_pas():
    def masquer(classeur):
        classeur["Modèle"].sheet_state = "hidden"
    octets = remplir(tableur(**{"Modèle": CRT}, preparer=masquer))
    assert cases(octets, "CRT")[4][2].startswith("Voir") and cases(octets, "Modèle")[4][2] == A_COMPLETER


# ── Ce qui reste à l'entreprise ──────────────────────────────────────────────

def test_les_questions_sans_reponse_dans_le_memoire_restent_a_l_entreprise():
    cadre = tableur([*CRT, ("3", "Certifications de l'entreprise", A_COMPLETER, ""), ("4", "Délai de levée des réserves (jours)", "", ""),
                     ("", "Signature du candidat", A_COMPLETER, "")])
    assert restantes(cadre) == (3, ["3 Certifications de l'entreprise", "4 Délai de levée des réserves (jours)"])
    assert [r[2] for r in cases(remplir(cadre))[7:9]] == [A_COMPLETER, ""]


def test_une_formule_ou_une_liste_de_choix_ne_recoit_pas_une_phrase():
    def fermer(classeur):
        feuille = classeur["CRT"]
        feuille["C4"], feuille["C5"] = "=C5", '=IF(D5="","","ok")'
        choix = DataValidation(type="list", formula1='"Oui,Non"')
        choix.add("C6:C6")
        feuille["C6"] = None
        feuille.add_data_validation(choix)
    cadre = tableur([(*r[:3],) for r in CRT], preparer=fermer)
    apres = cases(remplir(cadre))
    assert apres[4][2] == '=IF(D5="","","ok")' and apres[5][2] == "" and apres[6][2].startswith("Voir")
    assert "partie 1.1 « Équipe dédiée », page 3 ; partie 1.2" in apres[6][2]
    assert restantes(cadre) == (1, ["1.2 Matériel du chantier"])


def test_un_chapitre_repond_pour_ses_questions_quand_leurs_cases_sont_fermees():
    def calculer(classeur):
        classeur["CRT"]["C5"] = classeur["CRT"]["C6"] = "=C4"
    apres = cases(remplir(tableur(preparer=calculer)))
    assert apres[3][2].startswith(renvoi("partie 1, pages 3 à 5")) and apres[4][2] == "=C4"


# ── Son fichier reste le sien ─────────────────────────────────────────────────

def test_la_reponse_se_lit_en_entier_et_sans_le_rouge_de_la_case_a_completer():
    def centrer(classeur):
        for r in (5, 6, 7):
            classeur["CRT"].cell(r, 3).alignment = Alignment(horizontal="center", vertical="center")
    memoire = contenu()
    memoire["partie_a"]["organigramme"] = "\n\n".join(f"### Une réponse assez longue numéro {n}\n\nTexte." for n in range(10))
    feuille = load_workbook(io.BytesIO(remplir(tableur(preparer=centrer), memoire)))["CRT"]
    reponse, titre, en_tete = feuille["C5"], feuille["A1"], feuille["B5"]
    assert (reponse.font.name, reponse.font.sz, reponse.font.b, reponse.font.color) == ("Arial", 10, False, None)
    assert (reponse.alignment.wrap_text, reponse.alignment.horizontal, reponse.alignment.vertical) == (True, "left", "center")
    assert feuille.row_dimensions[5].height > 80 and feuille.row_dimensions[4].height is None
    assert not titre.alignment.wrap_text and not en_tete.alignment.wrap_text


def test_formules_protection_et_macros_partent_telles_quelles():
    def preparer(classeur):
        feuille = classeur["CRT"]
        feuille["D9"] = "=SUM(D5:D7)"
        feuille["B9"].font = Font(color="FFFF0000", bold=True)
        feuille.protection.sheet = True
        feuille.protection.password = "essai"
    avant = zipfile.ZipFile(io.BytesIO(tableur(preparer=preparer)))
    sortie = io.BytesIO()
    with zipfile.ZipFile(sortie, "w") as z:
        for nom in avant.namelist():
            z.writestr(nom, avant.read(nom))
        z.writestr("xl/vbaProject.bin", b"des macros")
    octets = remplir(sortie.getvalue())
    apres = zipfile.ZipFile(io.BytesIO(octets))
    changees = {n for n in apres.namelist() if n not in avant.namelist() or apres.read(n) != avant.read(n)}
    assert changees == {"xl/worksheets/sheet1.xml", "xl/styles.xml", "[Content_Types].xml", "_rels/.rels", "docProps/custom.xml", "xl/vbaProject.bin"}
    assert apres.read("xl/vbaProject.bin") == b"des macros"
    feuille = load_workbook(io.BytesIO(octets))["CRT"]
    assert feuille["D9"].value == "=SUM(D5:D7)" and feuille.protection.sheet and feuille["B9"].font.color.rgb == "FFFF0000"


def test_un_titre_qui_ressemble_a_une_formule_reste_du_texte():
    memoire = contenu()
    memoire["partie_c"]["methodologie"] = '### =HYPERLINK("http://exemple.test")\n\nTexte.'
    octets = remplir(tableur(), memoire)
    assert "<f>" not in zipfile.ZipFile(io.BytesIO(octets)).read("xl/worksheets/sheet1.xml").decode()
    assert load_workbook(io.BytesIO(octets))["CRT"]["C7"].data_type != "f"


def test_le_fichier_porte_la_marque_du_texte_redige_par_une_ia():
    _verifier_marque(remplir(tableur()))
    _verifier_marque(remplir(tableur(preparer=lambda c: c.custom_doc_props.append(StringProperty(name="Référence", value="2026-01")))))


@reel
def test_libreoffice_ouvre_le_cadre_rempli(tmp_path):
    fichier = tmp_path / "cadre.xlsx"
    fichier.write_bytes(remplir(tableur()))
    assert "partie 1.1, page 3" in " ".join("".join(p.extract_text() for p in PdfReader(io.BytesIO(convertir_en_pdf(fichier, ".xlsx"))).pages).split())


# ── Quand Synorix ne remplit pas ──────────────────────────────────────────────

@pytest.mark.parametrize("octets", [b"PK", b"", b"un texte", tableur()[:900]], ids=["PK", "vide", "texte", "coupe"])
def test_un_fichier_qui_ne_s_ouvre_pas(octets):
    with pytest.raises(CadreIllisible):
        remplir(octets)


def test_un_classeur_demesure_n_est_pas_ouvert(monkeypatch):
    monkeypatch.setattr(cadre_excel, "_DECOMPRESSE_MAX", 100)
    with pytest.raises(CadreIllisible):
        remplir(tableur())
    monkeypatch.undo()
    monkeypatch.setattr(cadre_excel, "_RANGEES_MAX", 3)
    with pytest.raises(CadreInadapte):
        remplir(tableur())


def test_un_cadre_qui_demande_autre_chose_ou_un_memoire_au_plan_habituel():
    with pytest.raises(CadreInadapte):
        remplir(tableur([("Question", "Réponse"), ("Chiffre d'affaires", A_COMPLETER)]))
    with pytest.raises(CadreInadapte):
        remplir(tableur([(*r[:2], "Déjà écrit", "") for r in CRT]))
    with pytest.raises(CadreInadapte):                      # la seule case libre est celle de la note
        remplir(tableur([("Question", "", "Note de l'acheteur"), *((r[1], "Déjà écrit", "") for r in CRT[3:])], preparer=_note_large))
    memoire = contenu()
    for partie in memoire["_plan"]["parties"]:
        partie["chapitre"] = None
    with pytest.raises(CadreInadapte):
        remplir(tableur(), memoire)


def _note_large(classeur):
    classeur["CRT"].column_dimensions["B"].width = classeur["CRT"].column_dimensions["C"].width = 40


@pytest.mark.parametrize("cadre, reglement, admis", [
    ("Le candidat peut renvoyer à son mémoire technique.", "", True),
    ("Indiquer les numéros de pages du mémoire", "", True), ("N° de page", "", True), ("Références précises du mémoire", "", True),
    ("Réponse du candidat", "", False),                                          # il ne dit pas l'accepter
    ("Les renvois à un autre document ne seront pas pris en compte.", "", False),
    ("Tout renvoi au mémoire sera considéré comme non rempli.", "", False), ("Répondre dans le cadre, sans renvoi à une annexe.", "", False),
    ("Renvoi au mémoire possible (n° de page).", "Le CRT est complété intégralement ; aucun renvoi n'est accepté.", False),
    ("Renvoi au mémoire possible (n° de page).", "Le mémoire ne dépasse pas 30 pages.", True),
])
def test_le_renvoi_au_memoire_doit_etre_prevu_et_n_etre_refuse_nulle_part(cadre, reglement, admis):
    assert cadre_excel.renvois_admis(cadre, reglement, None) is admis


# ── Les pages, dans le PDF remis ──────────────────────────────────────────────

def test_les_pages_de_chaque_partie_viennent_des_signets_du_pdf():
    titres = [t for c in chapitres_du_memoire(contenu()) for t in (c.titre, *(s.intitule for s in c.sections)) if t]
    assert cadre_excel.parties_du_memoire(contenu()) == titres
    pdf = PdfWriter(clone_from=io.BytesIO(pdf_texte([f"Page {n}" for n in range(1, 8)])))
    chapitre = None
    for titre, page, haut in zip(titres, (2, 2, 3, 6), (780, 600, 400, 780)):
        signet = pdf.add_outline_item(titre, page - 1, parent=chapitre if titre.startswith("1.") else None, fit=Fit.xyz(left=50, top=haut))
        chapitre = chapitre or signet
    sortie = io.BytesIO()
    pdf.write(sortie)
    pdf = sortie.getvalue()
    # Le chapitre 2 ouvre la page 6 : le chapitre 1 finit à la 5. La partie 1.2 commence au milieu de la 3 : la 1.1 y finit.
    assert pages_des_parties(pdf, titres) == dict(zip(titres, ((2, 5), (2, 3), (3, 5), (6, 7))))
    assert pages_des_parties(pdf, ["Un titre absent"]) == {} == pages_des_parties(b"abime", titres)
