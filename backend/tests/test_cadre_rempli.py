"""Le mémoire écrit dans le Word de l'acheteur : chaque partie à sa place, rien de l'acheteur retiré, sinon la mise en page habituelle."""
import io
import zipfile

import pytest
from docx import Document
from docx.enum.text import WD_BREAK
from docx.oxml.ns import qn
from docx.shared import Pt

from services import cadre_rempli as cr
from tests.cadre_fabrique import (
    ADRESSE, CANDIDAT, EFFECTIF, HUMAINS, LOT, MATERIEL, METHODE, NOM, SIRET, cadre, contenu, lu,
)

LIBELLES = {HUMAINS: "Moyens humains et matériels", METHODE: "Méthodologie d'exécution"}
CARTE = f"Candidat : {NOM}, {ADRESSE}, SIRET {SIRET}, {LOT}"


def remplir(fichier: bytes, memoire=None, **plus) -> bytes:
    return cr.remplir(fichier, memoire or contenu(), **{"libelles": LIBELLES, "candidat": CANDIDAT, "lot": LOT, "titre": "Marché inventé",
                                                        "org_name": NOM, **plus})


def rang(lignes: list, texte: str) -> int:
    """La première ligne qui porte ce texte."""
    return next(i for i, ligne in enumerate(lignes) if texte in (ligne if isinstance(ligne, str) else "\n".join(ligne)))


# ── Où s'écrit chaque partie ──────────────────────────────────────────────────────

def test_l_encadre_vide_sous_chaque_titre_recoit_le_chapitre():
    lignes = lu(remplir(cadre("CADRE DE MÉMOIRE", "1. Moyens humains et matériels", "Décrire l'équipe.", [("",)],
                              "2. Méthodologie d'exécution :", [("",)], "Page à dater.")))
    (humains,), (methode,) = [ligne for ligne in lignes if isinstance(ligne, list)]
    assert EFFECTIF in humains and MATERIEL in humains and "Nous suivons trois phases." not in humains
    assert "Nous suivons trois phases." in methode and "Piquetage" in methode
    assert [ligne for ligne in lignes if isinstance(ligne, str) and ligne] == [
        "CADRE DE MÉMOIRE", CARTE, "Préambule", "Notre engagement.", "1. Moyens humains et matériels", "Décrire l'équipe.",
        "2. Méthodologie d'exécution :", "Page à dater."]


def test_les_titres_sont_dans_un_tableau_une_rangee_s_ajoute_apres_les_consignes():
    lignes = lu(remplir(cadre([("1", "Moyens humains et matériels (20 points)"), ("", "Effectif, encadrement, matériel."),
                               ("2", "Méthodologie d'exécution (30 points)"), ("", "Phases du chantier.")])))
    rangees = [ligne for ligne in lignes if isinstance(ligne, list)]
    assert [len(r) for r in rangees] == [2, 2, 1, 2, 2, 1]
    assert rangees[1][1] == "Effectif, encadrement, matériel." and EFFECTIF in rangees[2][0] and "Nous suivons" in rangees[5][0]


def test_la_case_vide_a_cote_du_titre_est_la_place():
    lignes = lu(remplir(cadre([("Moyens humains et matériels", ""), ("Méthodologie d'exécution", "")])))
    assert [[bool(c) for c in r] for r in lignes if isinstance(r, list)] == [[True, True], [True, True]]
    assert EFFECTIF in lignes[rang(lignes, EFFECTIF)][1]


def test_sans_place_le_texte_suit_les_consignes_avant_le_titre_suivant():
    lignes = lu(remplir(cadre("I - Moyens humains et matériels", "Le candidat décrit son équipe.", "II - Méthodologie d'exécution",
                              "Le candidat décrit ses phases.", "Fait à                le", "Signature du candidat")))
    suite = [rang(lignes, t) for t in ("I - Moyens", "Le candidat décrit son équipe.", EFFECTIF, MATERIEL, "II - Méthodologie",
                                       "Le candidat décrit ses phases.", "Nous suivons trois phases.", "Fait à", "Signature du candidat")]
    assert suite == sorted(suite)


def test_un_sommaire_et_une_grille_redisent_les_titres_avant_les_parties():
    lignes = lu(remplir(cadre("Sommaire", "Moyens humains et matériels 2", "Méthodologie d'exécution 3",
                              [("Moyens humains et matériels", "20 points"), ("Méthodologie d'exécution", "30 points")],
                              "Moyens humains et matériels", [("",)], "Méthodologie d'exécution", [("",)])))
    assert [ligne for ligne in lignes if isinstance(ligne, list)][:2] == [
        ["Moyens humains et matériels", "20 points"], ["Méthodologie d'exécution", "30 points"]]
    assert rang(lignes, EFFECTIF) > rang(lignes, "Notre engagement.") > rang(lignes, "20 points")


def test_chaque_partie_a_sa_place_quand_le_cadre_en_laisse_une_a_chacune():
    lignes = lu(remplir(cadre("1. Moyens humains et matériels", "1.1 Équipe dédiée", [("",)], "1.2 Matériel du chantier", [("",)],
                              "2. Méthodologie d'exécution", [("",)])))
    equipe, materiel, methode = [ligne[0] for ligne in lignes if isinstance(ligne, list)]
    assert equipe.strip() == EFFECTIF and materiel.strip() == MATERIEL and methode.startswith("Nous suivons")


def test_une_partie_que_le_cadre_n_a_pas_suit_la_precedente_avec_son_titre():
    lignes = lu(remplir(cadre("1. Moyens humains et matériels", "1.1 Équipe dédiée", [("",)], "2. Méthodologie d'exécution", [("",)])))
    equipe = [ligne[0] for ligne in lignes if isinstance(ligne, list)][0]
    assert equipe.index(EFFECTIF) < equipe.index("Matériel du chantier") < equipe.index(MATERIEL)


@pytest.mark.parametrize("blocs", [
    ("1. Moyens humains et matériels", [("",)]),                                                        # la méthode n'y est pas
    ("Le candidat décrit, à sa convenance et sans plan imposé, les moyens humains et matériels qu'il affecte à ce chantier pour toute sa durée.",
     "Il décrit ensuite la méthodologie d'exécution, corps d'état par corps d'état, et tout ce qui aide à juger de son offre."),
    ([("Moyens humains et matériels",)], [("Méthodologie d'exécution",)]),                              # une liste de titres, nulle place
])
def test_un_chapitre_sans_place_le_cadre_ne_convient_pas(blocs):
    fichier = cadre(*blocs)
    with pytest.raises(cr.CadreInadapte):
        remplir(fichier)
    with pytest.raises(cr.CadreInadapte):
        cr.verifier(fichier, contenu(), libelles=LIBELLES)


def test_un_chapitre_sans_texte_n_a_pas_besoin_de_place():
    seul = contenu(partie_c={"materiels": MATERIEL, "methodologie": ""})
    cr.verifier(cadre("Moyens humains et matériels", [("",)]), seul, libelles=LIBELLES)


@pytest.mark.parametrize("ligne, se_signe", [
    ("Fait à ………………, le ………………", True), ("A ………………, le ………………", True), ("Date et signature du candidat :", True),
    ("Cachet de l'entreprise", True), ("Le candidat,", True), ("Nom, prénom et qualité du signataire", True), ("Lu et approuvé", True),
    ("Le candidat décrit ses phases.", False), ("Date de démarrage envisagée", False), ("Nom du candidat", False), ("", False),
])
def test_ce_qui_se_signe_reste_a_la_fin(ligne, se_signe):
    assert cr.se_signe(cr.cle_de(ligne)) is se_signe


# ── Se nommer ─────────────────────────────────────────────────────────────────────

def test_l_entreprise_se_nomme_la_ou_le_cadre_le_demande():
    lignes = lu(remplir(cadre("Nom du candidat : ………………", [("Lot n°", ""), ("Intitulé du lot", ""), ("N° SIRET", "")],
                              "Moyens humains et matériels", [("",)], "Méthodologie d'exécution", [("",)])))
    assert f"Nom du candidat : {NOM}" in lignes
    assert [["Lot n°", "2"], ["Intitulé du lot", "Maçonnerie"], ["N° SIRET", SIRET]] == [x for x in lignes if isinstance(x, list)][:3]
    assert not any(isinstance(x, str) and x.startswith("Candidat :") for x in lignes)


def test_un_nom_deja_ecrit_reste():
    lignes = lu(remplir(cadre([("Nom du candidat", "Déjà rempli")], "Moyens humains et matériels", [("",)], "Méthodologie d'exécution", [("",)])))
    assert ["Nom du candidat", "Déjà rempli"] in lignes and CARTE in lignes


def test_sans_raison_sociale_le_mot_a_completer_le_dit():
    lignes = lu(remplir(cadre("Moyens humains et matériels", [("",)], "Méthodologie d'exécution", [("",)]), candidat=[("nom", "")], lot=None))
    assert lignes[0].startswith("Candidat : ") and "raison sociale" in lignes[0]


# ── Le fichier de l'acheteur reste le sien ────────────────────────────────────────

BOITES = ("Moyens humains et matériels", [("",)], "Méthodologie d'exécution", [("",)])


def test_les_styles_de_l_acheteur_ne_changent_pas_les_notres_portent_un_autre_nom():
    def en_courier(doc):
        doc.styles["Normal"].font.name, doc.styles["Normal"].font.size = "Courier New", Pt(14)
    rempli = Document(io.BytesIO(remplir(cadre(*BOITES, preparer=en_courier))))
    assert (rempli.styles["Normal"].font.name, rempli.styles["Normal"].font.size) == ("Courier New", Pt(14))
    texte = next(p for p in rempli.tables[0].cell(0, 0).paragraphs if p.text == EFFECTIF)
    assert texte.style.name.startswith("Réponse") and texte.style.element.get(qn("w:default")) is None
    noms = [s.name for s in rempli.styles]
    idents = [s.style_id for s in rempli.styles]
    assert len(noms) == len(set(noms)) and len(idents) == len(set(idents))
    connus = set(idents)
    assert {e.get(qn("w:val")) for e in rempli.element.iter(qn("w:pStyle"), qn("w:rStyle"), qn("w:tblStyle"))} <= connus


def test_les_listes_de_l_acheteur_et_les_notres_ne_se_melangent_pas():
    def une_liste(doc):
        doc.paragraphs[0].insert_paragraph_before("À lire", style="List Number")
    avant = cadre(*BOITES, preparer=une_liste)
    apres = Document(io.BytesIO(remplir(avant)))
    racine = apres.part.numbering_part.element
    definis = [n.get(qn("w:numId")) for n in racine.findall(qn("w:num"))]
    deja = {n.get(qn("w:numId")) for n in Document(io.BytesIO(avant)).part.numbering_part.element.findall(qn("w:num"))}
    methode = apres.tables[1].cell(0, 0)._tc
    ecrits = {e.get(qn("w:val")) for e in methode.iter(qn("w:numId"))}
    assert len(definis) == len(set(definis)) and ecrits and ecrits <= set(definis) and not ecrits & deja


def test_un_cadre_sans_liste_ni_numerotation_en_recoit_une():
    def sans(doc):
        lien = next(i for i, r in doc.part.rels.items() if r.reltype.endswith("/numbering"))
        del doc.part.rels[lien]
    fichier = remplir(cadre(*BOITES, preparer=sans))
    assert Document(io.BytesIO(fichier)).part.numbering_part.element.findall(qn("w:num"))


def test_seules_les_lignes_laissees_pour_ecrire_s_en_vont():
    lignes = lu(remplir(cadre("Consignes de l'acheteur", "", "Moyens humains et matériels", "", "", "", "", "Méthodologie d'exécution",
                              "", "..........", "", "☐ Je joins un planning", "€", "", "", "Signature du candidat", "", "", "______")))
    assert [x for x in lignes if x in ("Consignes de l'acheteur", "☐ Je joins un planning", "€")] == [
        "Consignes de l'acheteur", "☐ Je joins un planning", "€"]
    parties = lignes[rang(lignes, "Moyens humains et matériels"):rang(lignes, "Signature du candidat")]
    assert not any(a == b == "" for a, b in zip(parties, parties[1:]))
    assert lignes[-4:] == ["Signature du candidat", "", "", "______"]        # la place de la signature


def test_un_saut_de_page_de_l_acheteur_reste_apres_la_reponse():
    def un_saut(doc):
        doc.paragraphs[3].add_run().add_break(WD_BREAK.PAGE)
    fichier = Document(io.BytesIO(remplir(cadre("Moyens humains et matériels", "Décrire l'équipe.", "", "", "Méthodologie d'exécution",
                                                preparer=un_saut))))
    textes = ["[saut]" if next(p._p.iter(qn("w:br")), None) is not None else p.text for p in fichier.paragraphs]
    suite = [textes.index(t) for t in ("Décrire l'équipe.", EFFECTIF, MATERIEL, "[saut]", "Méthodologie d'exécution", "Nous suivons trois phases.")]
    assert suite == sorted(suite) and textes.count("[saut]") == 1


def test_les_proprietes_disent_le_marche_et_la_marque_ia_pas_le_modele_de_l_acheteur():
    def signe(doc):
        doc.core_properties.author, doc.core_properties.title = "Service achats", "Modèle 2019"
    fichier = remplir(cadre(*BOITES, preparer=signe))
    proprietes = Document(io.BytesIO(fichier)).core_properties
    assert NOM in proprietes.author and "Marché inventé" in proprietes.title
    with zipfile.ZipFile(io.BytesIO(fichier)) as archive:
        noms = archive.namelist()
        assert len(noms) == len(set(noms)) and b"compositeSynthetic" in archive.read("docProps/custom.xml")


def test_un_cadre_ecrit_par_libreoffice_ne_garde_qu_une_fiche_de_proprietes():
    """Il range ses propriétés sous un autre type de lien : le fichier rendu en portait deux du même nom, et ne se convertissait plus."""
    sortie = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(cadre(*BOITES))) as avant, zipfile.ZipFile(sortie, "w") as apres:
        for nom in avant.namelist():
            octets = avant.read(nom)
            if nom == "_rels/.rels":
                assert b"package/2006/relationships/metadata/core-properties" in octets
                octets = octets.replace(b"package/2006/relationships/metadata/core-properties",
                                        b"officedocument/2006/relationships/metadata/core-properties")
            apres.writestr(nom, octets)
    with zipfile.ZipFile(io.BytesIO(remplir(sortie.getvalue()))) as archive:
        assert archive.namelist().count("docProps/core.xml") == 1 and "Marché inventé" in archive.read("docProps/core.xml").decode()


# ── Un fichier qui ne s'ouvre pas ─────────────────────────────────────────────────

def _bombe() -> bytes:
    """Un cadre qui s'ouvre, avec une pièce de 61 Mo une fois dépliée."""
    sortie = io.BytesIO(cadre(*BOITES))
    with zipfile.ZipFile(sortie, "a", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/media/image1.bmp", b"0" * (61 * 1024 * 1024))
    return sortie.getvalue()


@pytest.mark.parametrize("fichier", [b"", b"pas une archive", cadre("x")[:900], _bombe()], ids=["vide", "texte", "coupé", "démesuré"])
def test_un_fichier_illisible_se_dit(fichier):
    with pytest.raises(cr.CadreIllisible):
        remplir(fichier)
