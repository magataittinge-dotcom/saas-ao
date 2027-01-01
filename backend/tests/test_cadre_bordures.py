"""L'encadré qu'un acheteur trace avec les bordures de ses paragraphes : la réponse s'écrit dedans."""
import io

import pytest
from docx import Document
from docx.enum.text import WD_BREAK
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn

from services import cadre_bordures, cadre_rempli as cr
from tests.cadre_fabrique import CANDIDAT, EFFECTIF, HUMAINS, LOT, MATERIEL, METHODE, NOM, cadre, contenu, lu

LIBELLES = {HUMAINS: "Moyens humains et matériels", METHODE: "Méthodologie d'exécution"}
CADRE = "[Cadre à remplir par l’entreprise]"
VERT = "18B097"


def encadrer(*rangs, cotes=("top", "left", "bottom", "right")):
    """Les bordures de ces paragraphes, par leur rang dans le corps."""
    def preparer(doc):
        for p in (doc.paragraphs[k] for k in rangs):
            p._p.get_or_add_pPr().append(parse_xml(f'<w:pBdr {nsdecls("w")}>' + "".join(
                f'<w:{cote} w:val="single" w:sz="24" w:space="4" w:color="{VERT}"/>' for cote in cotes) + "</w:pBdr>"))
    return preparer


def remplir(fichier: bytes, memoire=None, **plus) -> bytes:
    return cr.remplir(fichier, memoire or contenu(), **{"libelles": LIBELLES, "candidat": CANDIDAT, "lot": LOT, "titre": "Marché inventé",
                                                        "org_name": NOM, **plus})


def verifier(fichier: bytes, memoire=None) -> list[str]:
    return cr.verifier(fichier, memoire or contenu(), libelles=LIBELLES, candidat=CANDIDAT, lot=LOT)


# « I/ », le titre, la consigne, l'encadré qui redit le titre, ses lignes vides ; « II/ », de même, avec des délais à écrire
LIGNES = ["CADRE DU MÉMOIRE", "LOT N° _____-____________________", "I/ Valeur technique/20", "1. Moyens humains et matériels (note /4)", "Décrire l'équipe.",
          f"MOYENS HUMAINS ET MATÉRIELS : (note /4) – {CADRE}", "", "", "",
          "II/ Organisation/20", "1. Méthodologie d'exécution (note /4)", "Décrire les phases.",
          f"Méthodologie d'exécution : (note /4) {CADRE}", "Délais d'intervention (voir le CCAP)", "Intervention urgente : __________",
          "Intervention normale : __________", "", "Dispositions : ", "", ""]
ENCADRES = encadrer(5, 6, 7, 8, *range(12, 20))


def test_la_reponse_s_ecrit_dans_le_filet_de_l_acheteur():
    octets = remplir(cadre(*LIGNES, preparer=ENCADRES))
    lignes = lu(octets)
    humains, equipe, methode, phases = [ligne[0] for ligne in lignes if isinstance(ligne, list)]
    assert humains == "MOYENS HUMAINS ET MATÉRIELS : (note /4)" and EFFECTIF in equipe and MATERIEL in equipe
    assert methode.startswith("Méthodologie d'exécution : (note /4)\nDélais d'intervention") and "Nous suivons trois phases." in phases
    assert "Cadre à remplir" not in str(lignes)
    corps = Document(io.BytesIO(octets)).element.body
    assert not list(corps.iter(qn("w:pBdr")))
    assert [[e.get(qn("w:color")) for e in t.find(f"{qn('w:tblPr')}/{qn('w:tblBorders')}")] for t in corps.findall(qn("w:tbl"))] == [[VERT] * 4] * 2


def test_le_preambule_vient_au_dessus_du_premier_groupe_et_la_reponse_s_arrete_au_second():
    lignes = lu(remplir(cadre(*LIGNES, preparer=ENCADRES)))
    textes = [ligne for ligne in lignes if isinstance(ligne, str) and ligne.strip()]
    assert textes == ["CADRE DU MÉMOIRE", "LOT N° 2 - Maçonnerie", textes[2], "Notre engagement.", "I/ Valeur technique/20",
                      "1. Moyens humains et matériels (note /4)", "Décrire l'équipe.", "II/ Organisation/20",
                      "1. Méthodologie d'exécution (note /4)", "Décrire les phases."]
    assert textes[2].startswith("Candidat : ")


def test_sans_encadre_le_texte_s_arrete_au_dessus_du_second_groupe():
    lignes = lu(remplir(cadre("I/ Valeur technique/20", "1. Moyens humains et matériels", "Décrire l'équipe.", "II/ Organisation/20",
                              "1. Méthodologie d'exécution", "Décrire les phases.")))
    suite = [next(i for i, ligne in enumerate(lignes) if t in ligne) for t in (
        "Notre engagement.", "I/ Valeur", "Décrire l'équipe.", EFFECTIF, MATERIEL, "II/ Organisation", "1. Méthodologie", "Nous suivons")]
    assert suite == sorted(suite)


def test_une_liste_en_lettres_n_est_pas_un_groupe():
    """« B) » finit la consigne du premier chapitre, « C) » celle du second : d'autres lettres les séparent."""
    lignes = lu(remplir(cadre("1. Moyens humains et matériels", "A) L'équipe", "2. Méthodologie d'exécution", "A) Les phases", "B) Les délais")))
    assert next(i for i, l in enumerate(lignes) if EFFECTIF in l) > lignes.index("A) L'équipe")
    lignes = lu(remplir(cadre("A) Annonce", "1. Moyens humains et matériels", "A) L'équipe", "B) Le matériel", "2. Méthodologie d'exécution", "Phases.")))
    assert next(i for i, l in enumerate(lignes) if EFFECTIF in l) > lignes.index("B) Le matériel")
    lignes = lu(remplir(cadre("A) Annonce", "1. Moyens humains et matériels", "L'équipe.", "C) Le matériel", "2. Méthodologie d'exécution", "Phases.")))
    assert next(i for i, l in enumerate(lignes) if EFFECTIF in l) > lignes.index("C) Le matériel")                       # « A) », puis « C) »


@pytest.mark.parametrize("phases, dit", [
    ("Nous suivons.\n\n| Nature | Exemple | Délai |\n|---|---|---|\n| **Intervention urgente** | porte bloquée | sous 24 heures. |\n"
     "| Intervention normale | réglage | [À COMPLÉTER : délai] |", ["sous 24 heures", ""]),
    ("- Intervention urgente : sous 24 heures\n- Intervention normale : passage sous 48 heures ;", ["sous 24 heures", "passage sous 48 heures"]),
    (f"Nous suivons.\n\n**Intervention urgente** : {'une phrase trop longue pour la ligne ' * 3}", ["", ""]),
])
def test_les_blancs_de_l_acheteur_prennent_ce_que_le_memoire_en_dit(phases, dit):
    fichier = cadre(*LIGNES, preparer=ENCADRES)
    memoire = contenu(partie_c={"materiels": MATERIEL, "methodologie": phases})
    cases = next(ligne[0] for ligne in lu(remplir(fichier, memoire)) if isinstance(ligne, list) and "Délais d'intervention" in ligne[0]).split("\n")
    ecrits = [next(c for c in cases if c.startswith(mot)).partition(":")[2].strip() for mot in ("Intervention urgente", "Intervention normale")]
    assert [e.strip("_") for e in ecrits] == dit
    assert verifier(fichier, memoire) == [mot for mot, d in zip(("Intervention urgente", "Intervention normale"), dit) if not d]


def test_un_blanc_a_signer_ou_celui_du_titre_ne_se_dit_pas():
    fichier = cadre("1. Moyens humains et matériels : ……………", "2. Méthodologie d'exécution", "Réponse : ………………", "Date : ……………", "Signature : …………")
    assert verifier(fichier) == []
    fichier = cadre("1. Moyens humains et matériels", "Date et signature : ……………", "Effectif : ……………", "2. Méthodologie d'exécution", "Décrire les phases.")
    assert verifier(fichier) == ["Effectif"]


def test_un_tableau_de_la_reponse_n_y_repete_pas_son_en_tete():
    """Dans une case, LibreOffice le répétait, et le PDF perdait parfois les rangées d'après (`tests/test_tableaux_dans_le_pdf.py`)."""
    memoire = contenu(partie_c={"materiels": MATERIEL, "methodologie": "Nous suivons.\n\n| Phase | Durée |\n|---|---|\n| Dépose | 2 semaines |"})
    corps = Document(io.BytesIO(remplir(cadre(*LIGNES, preparer=ENCADRES), memoire))).element.body
    assert [len(t.findall(qn("w:tr"))) for case in corps.iter(qn("w:tc")) for t in case.findall(qn("w:tbl"))] == [2]
    assert not list(corps.iter(qn("w:tblHeader")))


def test_un_champ_entre_crochets_n_est_pas_la_place_de_la_reponse():
    fichier = cadre("1. Moyens humains et matériels", "Nombre de compagnons : [À compléter]", "Décrire l'équipe.", "2. Méthodologie d'exécution",
                    preparer=encadrer(1))
    assert "Nombre de compagnons : [À compléter]" in lu(remplir(fichier)) and verifier(fichier) == ["Nombre de compagnons"]


@pytest.mark.parametrize("cotes, vides", [(("bottom",), 4), (("top", "left", "bottom", "right"), 1)])
def test_un_trait_ou_un_titre_encadre_reste_comme_il_est(cotes, vides):
    """Un trait sous le titre de la couverture ; un titre dans son filet, et la ligne vide qui le ferme."""
    octets = remplir(cadre("MÉMOIRE", *[""] * vides, "1. Moyens humains et matériels", "2. Méthodologie d'exécution",
                           preparer=encadrer(*range(vides + 1), cotes=cotes)))
    corps = Document(io.BytesIO(octets)).element.body
    assert len(list(corps.iter(qn("w:pBdr")))) == vides + 1 and corps.find(qn("w:tbl")) is None


def test_le_saut_de_page_reste_sous_l_encadre():
    """Dans une case, il ne tournerait rien ; seul entre deux encadrés qui se touchent, il ne les laisse pas se réunir."""
    def preparer(doc):
        encadrer(1, 2, 3, 4)(doc)
        doc.paragraphs[4].add_run().add_break(WD_BREAK.PAGE)
    octets = remplir(cadre("1. Moyens humains et matériels", CADRE, "", "", "", "2. Méthodologie d'exécution", preparer=preparer))
    corps = Document(io.BytesIO(octets)).element.body
    (tableau,) = corps.findall(qn("w:tbl"))
    assert not list(tableau.iter(qn("w:br"))) and len(tableau.findall(qn("w:tr"))) == 1 and not list(corps.iter(qn("w:pBdr")))
    suivant = next(p for p in tableau.itersiblings(qn("w:p")) if cr._texte(p).startswith("2. "))
    assert suivant.pPr.pageBreakBefore_val or any(br.get(qn("w:type")) == "page" for p in tableau.itersiblings(qn("w:p")) for br in p.iter(qn("w:br")))
    doc = Document(io.BytesIO(cadre("Réponse :", CADRE, "", "", "", preparer=preparer)))
    cadre_bordures.en_cases(doc.element.body, lambda _p: 9_000)
    assert not list(doc.element.body.iter(qn("w:pBdr")))                                       # il y traînerait un filet vide


def test_deux_encadres_qui_se_touchent_restent_deux_tableaux():
    def preparer(doc):
        encadrer(0, 1)(doc)
        encadrer(2, 3)(doc)
        for p in doc.paragraphs[2:4]:
            for filet in p._p.pPr.find(qn("w:pBdr")):
                filet.set(qn("w:color"), "FF0000")
    corps = Document(io.BytesIO(remplir(cadre(f"1. Moyens humains et matériels {CADRE}", "", f"2. Méthodologie d'exécution {CADRE}", "", preparer=preparer)))).element.body
    assert [el.tag.rpartition("}")[2] for el in corps if el.tag != qn("w:sectPr")].count("tbl") == 2
    premier, second = corps.findall(qn("w:tbl"))
    assert premier.getnext() is not second


@pytest.mark.parametrize("ecrit, rempli", [
    ("LOT N° ________", "LOT N° 2"), ("Lot n°………", "Lot n° 2"), ("LOT N° ____ - ________", "LOT N° 2 - Maçonnerie"), ("Entreprise ……………", f"Entreprise {NOM}"),
    ("LOT N° ____ du marché", "LOT N° ____ du marché"), ("LOT N° ____ -", "LOT N° 2 -")])
def test_un_champ_sans_deux_points_se_remplit_aussi(ecrit, rempli):
    assert lu(remplir(cadre(ecrit, "1. Moyens humains et matériels", "2. Méthodologie d'exécution")))[0] == rempli
