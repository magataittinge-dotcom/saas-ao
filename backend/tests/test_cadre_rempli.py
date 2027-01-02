"""Le mémoire écrit dans le Word de l'acheteur : chaque partie à sa place, rien de l'acheteur retiré, sinon la mise en page habituelle."""
import io
import zipfile

import pytest
from docx import Document
from docx.enum.text import WD_BREAK
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Pt, RGBColor, Twips
from PIL import Image

from services import cadre_acheteur
from services import cadre_rempli as cr
from services.caracteres import HABITUELS, Caracteres
from services.document_processor import texte_docx
from services.docx_greffe import Greffe
from services.libreoffice_isole import convertir_en_pdf, soffice_available
from services.parties_annoncees import listes_du_memoire
from services.pdf_lecture import dessins
from tests.cadre_fabrique import (
    ADRESSE, CADRE_A_CHAMPS, CANDIDAT, EFFECTIF, HUMAINS, INVITE, LOT, MATERIEL, METHODE, NOM, PLACE, SIRET, TECHNIQUE, cadre, cadre_par_critere, contenu,
    en_champs_word, lu, memoire_pour,
)

LIBELLES = {HUMAINS: "Moyens humains et matériels", METHODE: "Méthodologie d'exécution"}
UN, DEUX = "Moyens humains et matériels", "Méthodologie d'exécution"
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
        "CADRE DE MÉMOIRE", CARTE, "Notre engagement.", "1. Moyens humains et matériels", "Décrire l'équipe.",
        "2. Méthodologie d'exécution :", "Page à dater."]


@pytest.mark.parametrize("du_tableau, de_la_case, attendu", [
    (None, None, {"top": "80", "bottom": "80"}), (0, None, {"top": "80", "left": "108", "bottom": "80", "right": "108"}),
    (120, None, {"top": "80", "bottom": "80"}), (120, 0, {"left": "108", "right": "108"}), (0, 120, {"left": "120", "right": "120"})])
def test_la_reponse_ne_touche_pas_les_filets(du_tableau, de_la_case, attendu):
    """Un .rtf converti met les marges de ses tableaux à zéro : les puces de la réponse tombaient sur le filet de gauche."""
    doc = Document(io.BytesIO(cadre("CADRE DE MÉMOIRE", "1. Moyens humains et matériels", [("",)], "2. Méthodologie d'exécution :", [("",)])))
    for tableau in doc.tables:
        for ou, nom, twips in ((tableau._tbl.tblPr, "tblCellMar", du_tableau), (tableau.cell(0, 0)._tc.get_or_add_tcPr(), "tcMar", de_la_case)):
            if twips is not None:
                ou.append(parse_xml(f'<w:{nom} {nsdecls("w")}><w:left w:w="{twips}" w:type="dxa"/><w:right w:w="{twips}" w:type="dxa"/></w:{nom}>'))
    octets = io.BytesIO()
    doc.save(octets)
    for tableau in Document(io.BytesIO(remplir(octets.getvalue()))).tables[:2]:
        marges = tableau.cell(0, 0)._tc.tcPr.find(qn("w:tcMar"))
        assert [(m.tag.split("}")[1], m.get(qn("w:w"))) for m in marges] == list(attendu.items())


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


def test_la_reponse_prend_la_place_du_champ_de_word_sous_son_libelle():
    """L'invite s'en va, le titre du critère suivant et l'engagement à signer restent sous la réponse qui les précède."""
    fichier = cadre(*CADRE_A_CHAMPS, preparer=en_champs_word)
    (liste,) = listes_du_memoire([{"texte": texte_docx(fichier), "source": {}, "cadre": True}])
    rendu = remplir(fichier, memoire_pour(liste), libelles={p["id"]: p["libelle"] for p in liste["parties"]})
    lignes = [ligne for ligne in texte_docx(rendu).split("\n") if ligne]
    debut = lignes.index("VALEUR TECHNIQUE")
    assert lignes[debut - 1] == "Notre engagement."
    assert not any("Notre engagement" in "".join(t.text for t in champ.iter(qn("w:t"))) for champ in Document(io.BytesIO(rendu)).element.body.iter(qn("w:sdt")))
    assert INVITE not in lignes and [x for x in lignes[debut:] if not x.startswith("Réponse à")] == [x for x in CADRE_A_CHAMPS[4:] if x != INVITE]
    for libelle, reponse in (("Organisation, planning :", "Organisation, planning"), ("Arrosage :", "Arrosage"), ("Air :", "Air"), ("Sols et eaux :", "Sols et eaux"),
                             ("DÉCHETS DU CHANTIER", "Déchets du chantier")):
        assert lignes[lignes.index(libelle) + 1] == f"Réponse à {reponse}."


def test_une_partie_que_le_cadre_n_a_pas_suit_la_precedente_avec_son_titre():
    lignes = lu(remplir(cadre("1. Moyens humains et matériels", "1.1 Équipe dédiée", [("",)], "2. Méthodologie d'exécution", [("",)])))
    equipe = [ligne[0] for ligne in lignes if isinstance(ligne, list)][0]
    assert equipe.index(EFFECTIF) < equipe.index("Matériel du chantier") < equipe.index(MATERIEL)


# « Titre, puis un encadré : la consigne sur sa première rangée, la réponse dans la seconde » ; « une question, une case pour un nombre »
_ENCADRE = [("Décrire les moyens",), ("¶¶",)]


def _etroite(question: str):
    """Une case de quatre centimètres à droite de la question."""
    def poser(doc) -> None:
        for tableau in doc.tables:
            if len(tableau.columns) == 2:
                for colonne, largeur in zip(tableau._tbl.tblGrid.findall(qn("w:gridCol")), ("8046", "2298")):
                    colonne.set(qn("w:w"), largeur)
    return [(question, "")], poser


def test_la_reponse_va_dans_la_rangee_vide_sous_les_consignes_de_l_encadre():
    lignes = lu(remplir(cadre("1. Moyens humains et matériels", "1.1 Équipe dédiée", _ENCADRE, "1.2 Matériel du chantier", _ENCADRE,
                              "2. Méthodologie d'exécution", _ENCADRE)))
    encadres = [ligne[0] for ligne in lignes if isinstance(ligne, list)]
    assert encadres[::2] == ["Décrire les moyens"] * 3
    assert encadres[1].strip() == EFFECTIF and encadres[3].strip() == MATERIEL and encadres[5].startswith("Nous suivons")


# « Un titre, deux questions, chacune son encadré » : la question sur la première rangée, ou juste au-dessus.
_DEUX_ENCADRES = {
    "dedans": ([("Effectif prévu et encadrement",), ("",)], "", [("Engins et outillage mis en œuvre (préciser le nombre et le type)",), ("",)]),
    "au-dessus": ("Effectif prévu et encadrement :", [("",)], "Engins et outillage mis en œuvre (préciser le nombre et le type) :", [("",)]),
}
_EQUIPE = "Six compagnons, un chef d'équipe."


@pytest.mark.parametrize("forme", _DEUX_ENCADRES)
@pytest.mark.parametrize("texte, premier, second", [
    (f"{_EQUIPE}\n\n## Engins et outillage\n\nDeux mini-pelles.\n\n### Entretien\n\nChaque mois.\n\n## Remplacements\n\nSous deux jours.",
     [_EQUIPE, "Remplacements", "Sous deux jours."], ["Engins et outillage", "Deux mini-pelles.", "Entretien", "Chaque mois."]),
    (f"{_EQUIPE}\n\n## Encadrement de l'effectif et des engins\n\nUn conducteur.", [_EQUIPE, "Encadrement de l'effectif et des engins", "Un conducteur."], [cr.CI_DESSUS]),
    (f"{_EQUIPE}\n\nDeux mini-pelles, avec leurs engins.", [_EQUIPE, "Deux mini-pelles, avec leurs engins."], [cr.CI_DESSUS])])
def test_deux_encadres_sous_un_titre_se_partagent_sa_reponse(forme, texte, premier, second):
    """Pays d'Iroise : « Mesures prévues pour la sécurité des agents », puis « Moyens mis en œuvre pour la signalisation » ; le second restait vide."""
    memoire = contenu(partie_a={"organigramme": texte})
    lignes = lu(remplir(cadre("1. Moyens humains et matériels", "1.1 Équipe dédiée", *_DEUX_ENCADRES[forme], "1.2 Matériel du chantier", [("",)],
                              "2. Méthodologie d'exécution", [("",)]), memoire))
    cases = [[l for l in ligne[0].split("\n") if l.strip()] for ligne in lignes if isinstance(ligne, list)]
    cases = [c for c in cases if c and not c[0].startswith(("Effectif prévu", "Engins et outillage mis"))]
    assert cases[:2] == [premier, second] and cases[2] == [MATERIEL]


def test_un_dessin_suit_la_reponse_pas_le_second_encadre():
    """La carte et les dessins viennent à la fin de la partie : sous son dernier titre, mais pour elle toute entière."""
    encadres = [(cr._racines_precises(question), None) for question in ("Effectif prévu", "Engins et outillage")]
    titre = cr.md.Titre(2, [cr.md.Segment("Engins et outillage")])
    assert [list(cr._qui_repondent([titre, cr.exporteur.CARTE], encadres, rang)) for rang in (0, 1)] == [[cr.exporteur.CARTE], [titre]]


def test_un_tableau_a_remplir_ligne_par_ligne_n_est_pas_un_encadre():
    """Deux colonnes, ou plusieurs rangées vides : des noms, des dates… La réponse vient dessous."""
    for tableau in ([("Nom", "Fonction"), ("", "")], [("Nom",), ("",), ("",)]):
        lignes = lu(remplir(cadre("1. Moyens humains et matériels", tableau, "2. Méthodologie d'exécution", [("",)])))
        assert lignes[1 + lignes.index(list(tableau[0]))] == list(tableau[1])
        assert rang(lignes, EFFECTIF) > lignes.index(list(tableau[0])) + 1


def test_une_case_trop_etroite_renvoie_a_la_reponse_juste_dessous():
    tableau, etroite = _etroite("Nombre de personnes prévues")
    lignes = lu(remplir(cadre("1. Moyens humains et matériels", "1.1 Équipe dédiée", tableau, "1.2 Matériel du chantier",
                              "Le matériel du chantier est aussi à chiffrer au devis.", "2. Méthodologie d'exécution", [("",)], preparer=etroite)))
    case = lignes.index(["Nombre de personnes prévues", "Voir ci-dessous"])
    assert lignes[case - 1:case + 2] == ["1.1 Équipe dédiée", ["Nombre de personnes prévues", "Voir ci-dessous"], EFFECTIF]
    # sans place à elle, la partie suivante répond sous sa consigne, qui redit le titre
    assert rang(lignes, "1.2 Matériel") < rang(lignes, "à chiffrer au devis") < rang(lignes, MATERIEL) < rang(lignes, "2. Méthodologie")
    assert lignes.count("Matériel du chantier") == 0


def test_plusieurs_petites_cases_dans_un_tableau_restent_a_remplir():
    """« Effectif », « Encadrement »… : chacune attend son nombre, aucune n'est la question entière."""
    _, etroite = _etroite("")
    tableau = [("Effectif", ""), ("Encadrement", "")]
    lignes = lu(remplir(cadre("1. Moyens humains et matériels", tableau, "2. Méthodologie d'exécution", [("",)], preparer=etroite)))
    assert [list(r) for r in tableau] == lignes[lignes.index(["Effectif", ""]):][:2]


def test_la_case_du_titre_lui_meme_renvoie_aussi_dessous():
    tableau, etroite = _etroite("Équipe dédiée")
    lignes = lu(remplir(cadre("1. Moyens humains et matériels", tableau, "1.2 Matériel du chantier", [("",)], "2. Méthodologie d'exécution", [("",)],
                              preparer=etroite)))
    case = lignes.index(["Équipe dédiée", "Voir ci-dessous"])
    assert lignes[case + 1] == EFFECTIF


def test_des_titres_a_la_suite_puis_un_seul_encadre_recoivent_le_chapitre_entier():
    lignes = lu(remplir(cadre("1. Moyens humains et matériels", "1.1 Équipe dédiée", "1.2 Matériel du chantier", [("",)], "2. Méthodologie d'exécution", [("",)])))
    encadre = [ligne[0] for ligne in lignes if isinstance(ligne, list)][0]
    assert encadre.index("Équipe dédiée") < encadre.index(EFFECTIF) < encadre.index("Matériel du chantier") < encadre.index(MATERIEL)


@pytest.mark.parametrize("ecarte", ["3. Offre variante", "3. Offre variante : à remplir si elle est proposée"])
def test_la_reponse_s_arrete_au_titre_que_le_memoire_laisse_de_cote(ecarte):
    libelles = {**LIBELLES, "variante": "Offre variante"}
    lignes = lu(remplir(cadre("1. Moyens humains et matériels", [("",)], "2. Méthodologie d'exécution", "Précisez vos phases.", ecarte, "À remplir en cas de variante."),
                        libelles=libelles))
    assert rang(lignes, "Précisez") < rang(lignes, "Nous suivons") < rang(lignes, "3. Offre variante")


def test_un_titre_laisse_de_cote_entre_deux_chapitres_garde_sa_place():
    libelles = {HUMAINS: LIBELLES[HUMAINS], "visite": "Visite du site", METHODE: LIBELLES[METHODE]}
    lignes = lu(remplir(cadre("Visite du site", "1. Moyens humains et matériels", "Précisez l'équipe.", "2. Visite du site", "Date de la visite :",
                              "3. Méthodologie d'exécution", [("",)]), libelles=libelles))
    assert rang(lignes, "Précisez") < rang(lignes, EFFECTIF) < rang(lignes, MATERIEL) < rang(lignes, "2. Visite")


def test_la_case_du_lot_se_coche_dans_la_liste_en_tete_du_cadre():
    lots = ("Lot correspondant à ce mémoire :", "☐ Lot n° 1 : Gros œuvre", "☐ Lot n° 2 : Maçonnerie", "☐ Lot n° 12 : Peinture")
    chapitres = ("1. Moyens humains et matériels", [("",)], "2. Méthodologie d'exécution", [("",)])
    lignes = lu(remplir(cadre(*lots, *chapitres)))
    assert lignes[:4] == [lots[0], lots[1], "☒ Lot n° 2 : Maçonnerie", lots[3]]
    # la même liste dans une partie à remplir ne nous regarde pas : elle dit autre chose
    assert lots[2] in lu(remplir(cadre(*chapitres[:2], *lots, *chapitres[2:])))


def _renvois(*blocs) -> list[str]:
    """Ce que devient « voir 1, 1.1, 1.2 et 2 » dans ce cadre."""
    memoire = contenu()
    memoire["partie_a"]["organigramme"] = "Voir partie 1, partie 1.1, partie 1.2 et partie 2."
    return next(l for l in "\n".join(l if isinstance(l, str) else "\n".join(l) for l in lu(remplir(cadre(*blocs), memoire))).split("\n") if "Voir partie" in l)


def test_un_renvoi_garde_son_numero_quand_le_cadre_l_imprime_sinon_il_dit_le_titre():
    """Vu sur un vrai dossier : « la suppléance est détaillée en 2.1 », et le 2.1 de l'acheteur est la méthode."""
    vide = [("",)]
    assert _renvois("1. Moyens humains et matériels", "1.1 Équipe dédiée", vide, "1.2) Matériel du chantier", vide, "2 - Méthodologie d'exécution", vide) == (
        "Voir partie 1, partie 1.1, partie 1.2 et partie 2.")
    dits = ("Voir partie « Moyens humains et matériels », partie « Équipe dédiée », partie « Matériel du chantier » et partie « Méthodologie d'exécution ».")
    assert _renvois("2.1 Moyens humains et matériels", "Équipe dédiée", vide, "Matériel du chantier", vide, "II.2 Méthodologie d'exécution", vide) == dits
    # une partie que le cadre n'a pas s'écrit sous son titre, avec son numéro quand le chapitre a le sien
    assert "partie 1.2 et" in _renvois("1. Moyens humains et matériels", "Équipe dédiée", vide, "Méthodologie d'exécution", vide)
    assert "partie « Matériel du chantier » et" in _renvois("Moyens humains et matériels", "Équipe dédiée", vide, "Méthodologie d'exécution", vide)


@pytest.mark.parametrize("titres, sous_titres", [
    (("1. Moyens humains et matériels", "2. Méthodologie d'exécution"), ["1.1 Équipe dédiée", "1.2 Matériel du chantier"]),
    (("Moyens humains et matériels (5 points)", "Méthodologie d'exécution (15 points)"), ["Équipe dédiée", "Matériel du chantier"]),
    (("2.1 Moyens humains et matériels", "2.2 Méthodologie d'exécution"), ["Équipe dédiée", "Matériel du chantier"]),     # ses numéros, pas les nôtres
    (("- Sous-critère n°1 - Moyens humains et matériels (30 pts)", "- Sous-critère n° 2 - Méthodologie d'exécution (10 pts)"),
     ["1.1 Équipe dédiée", "1.2 Matériel du chantier"]),
])
def test_nos_sous_titres_n_ont_de_numero_que_sous_un_chapitre_qui_a_le_sien(titres, sous_titres):
    lignes = lu(remplir(cadre(titres[0], "", titres[1], "")))
    assert [l for l in lignes if isinstance(l, str) and l.endswith(("Équipe dédiée", "Matériel du chantier"))] == sous_titres


@pytest.mark.parametrize("mots, titre", [(3, False), (60, False), (61, True)])
def test_un_preambule_bref_vient_sans_titre_a_nous(mots, titre):
    lignes = lu(remplir(cadre("1. Moyens humains et matériels", "", "2. Méthodologie d'exécution", ""), contenu(preambule=" ".join(["Engagement"] * mots))))
    assert ("Préambule" in lignes) is titre and rang(lignes, "Engagement Engagement") < rang(lignes, "1. Moyens")


@pytest.mark.parametrize("suivant, avant_l_intitule", [("1 - Méthodologie d'exécution", True), ("2 - Méthodologie d'exécution", False)])
def test_la_reponse_ne_s_ecrit_pas_sous_l_intitule_du_groupe_suivant(suivant, avant_l_intitule):
    """Vu sur un vrai cadre : « Généralités : » 1 et 2, « Thématiques : » 1 à 5, et la réponse du 2 sous « Thématiques : »."""
    lignes = lu(remplir(cadre("Généralités :", "1 - Moyens humains et matériels", "", "Thématiques :", "", suivant, "")))
    assert (rang(lignes, MATERIEL) < rang(lignes, "Thématiques")) is avant_l_intitule
    assert rang(lignes, "Thématiques") < rang(lignes, suivant) < rang(lignes, "Nous suivons trois phases.")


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


def test_les_puces_ecrites_dans_la_case_du_titre_n_ont_qu_une_reponse():
    """« Sous-critère 1, ses consignes, ses puces » dans une seule case, « Réponse du candidat : » dessous : le titre du chapitre ne se
    retrouvait plus, et le mémoire partait hors du cadre de l'acheteur."""
    lignes = lu(remplir(cadre([("Critère",), ("- Sous-critère 1 - Moyens humains et matériels (30 pts)¶Décrire.¶- Équipe dédiée,¶- Matériel du chantier",),
                               ("Réponse du candidat :¶¶",), ("2. Méthodologie d'exécution (5 %)¶Décrire les phases.",), ("Réponse du candidat :¶¶",)])))
    titre, equipe, materiel, methode, phases = (rang(lignes, x) for x in ("Sous-critère 1", EFFECTIF, MATERIEL, "2. Méthodologie", "Nous suivons trois phases."))
    assert titre < equipe == materiel < methode < phases
    assert "1.1 Équipe dédiée" in "\n".join(lignes[equipe]) and "1.2 Matériel du chantier" in "\n".join(lignes[equipe])


@pytest.mark.parametrize("nouvelle_page", [False, True])        # vrai : le mémoire ne s'exportait plus, la puce partie se retirait deux fois
def test_la_puce_vide_qui_finissait_la_liste_de_l_acheteur_ne_reste_pas_sous_la_reponse(nouvelle_page):
    puce = f'<w:p {nsdecls("w")}><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr></w:pPr>%s</w:p>'
    doc = Document(io.BytesIO(cadre("1. Moyens humains et matériels", "2. Méthodologie d'exécution")))
    un = next(p for p in doc.paragraphs if p.text.startswith("1."))._p
    for texte in ("", "<w:r><w:t>Propositions</w:t></w:r>", "<w:r><w:t>Encadrement</w:t></w:r>"):           # posées à l'envers
        un.addnext(parse_xml(puce % texte))
    doc.paragraphs[-1].paragraph_format.page_break_before = nouvelle_page
    sortie = io.BytesIO()
    doc.save(sortie)
    ecrit = Document(io.BytesIO(remplir(sortie.getvalue())))
    textes = [p.text for p in ecrit.paragraphs]
    assert textes.index("Encadrement") < textes.index("Propositions") < next(i for i, t in enumerate(textes) if EFFECTIF in t)
    assert [p.text for p in ecrit.paragraphs if p._p.pPr is not None and p._p.pPr.numPr is not None and not p.text.strip()] == []


def test_un_grand_titre_lie_aux_proprietes_du_fichier_reste_celui_de_l_acheteur():
    """Ville : deux grands titres étaient dans les champs « Titre » et « Objet » ; les nôtres s'écrivaient à leur place, en-têtes compris."""
    lien = f'<w:dataBinding {nsdecls("w")} w:xpath="/ns1:coreProperties[1]/ns0:%s[1]" w:storeItemID="{{6C3C8BC8-F283-45AE-878A-BAB7291924A1}}"/>'
    page = f'<w:dataBinding {nsdecls("w")} w:xpath="/ns0:CoverPageProperties[1]/ns0:Abstract[1]" w:storeItemID="{{55AF091B-3C7A-41E3-B477-F2FDAA23CFDA}}"/>'

    def lier(doc):
        en_champs_word(doc)
        (titre,) = [x for x in doc.element.body.iter(qn("w:sdt")) if "ENVIRONNEMENTALE" in "".join(t.text for t in x.iter(qn("w:t")))]
        en_tete = doc.sections[0].header
        en_tete.paragraphs[0].text = "VALEUR ENVIRONNEMENTALE"
        for ou, ou_lie in ((titre, "subject"), (en_tete._element, "title")):
            if ou is not titre:
                champ = parse_xml(f'<w:sdt {nsdecls("w")}><w:sdtPr/><w:sdtContent/></w:sdt>')
                p = ou[0]
                p.addprevious(champ)
                champ[1].append(p)
                ou = champ
            ou.find(qn("w:sdtPr")).append(parse_xml(lien % ou_lie))
        doc.element.body.find(f".//{qn('w:sdtPr')}").append(parse_xml(page))
    fichier = cadre(*CADRE_A_CHAMPS, preparer=lier)
    (liste,) = listes_du_memoire([{"texte": texte_docx(fichier), "source": {}, "cadre": True}])
    ecrit = Document(io.BytesIO(remplir(fichier, memoire_pour(liste), libelles={p["id"]: p["libelle"] for p in liste["parties"]})))
    restes = [x.get(qn("w:xpath")) for ou in (ecrit.element, ecrit.sections[0].header._element) for x in ou.iter(qn("w:dataBinding"))]
    assert restes == ["/ns0:CoverPageProperties[1]/ns0:Abstract[1]"] and ecrit.core_properties.author == NOM


# ── Se nommer ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("consigne, dit", [
    ("Insérer le nom de l'Entreprise", NOM), ("Indiquer ici la raison sociale du candidat", NOM),
    ("Insérer le nom de la personne à joindre", "Insérer le nom de la personne à joindre")])
def test_la_consigne_qui_attend_le_nom_sur_la_couverture_lui_laisse_la_place(consigne, dit):
    def en_champ(doc):
        doc.paragraphs[1].runs[0].text = INVITE
        en_champs_word(doc)
        next(t for t in doc.element.body.iter(qn("w:t")) if t.text == INVITE).text = consigne
    ecrit = Document(io.BytesIO(remplir(cadre("CADRE DE MÉMOIRE", "x", UN, [("",)], DEUX, [("",)], preparer=en_champ))))
    textes = ["".join(t.text for t in p.iter(qn("w:t"))) for p in ecrit.element.body.iter(qn("w:p"))]
    assert dit in textes and any(t.startswith("Candidat") for t in textes) == (dit != NOM)
    assert (next(ecrit.element.body.iter(qn("w:showingPlcHdr")), None) is None) == (dit == NOM)


@pytest.mark.parametrize("libelle, dit", [
    ("REPRESENTANT", True), ("Représentant légal", True), ("Nom du représentant", True), ("Nom et qualité du représentant de l'entreprise", True),
    ("Représentant du maître d'ouvrage", False), ("Représentant du personnel", False), ("Nom du représentant de la commune", False)])
def test_le_representant_de_l_entreprise_se_nomme_en_tete(libelle, dit):
    fichier = cadre("Nom du candidat : ………", f"{libelle} : ", *TITRES)
    lignes = lu(remplir(fichier, candidat=[*CANDIDAT, ("representant", "Alix Exemple, gérante")]))
    assert (f"{libelle} : Alix Exemple, gérante" in [" ".join(x.split()) for x in lignes if isinstance(x, str)]) is dit
    assert not any("Alix" in str(x) for x in lu(remplir(fichier, candidat=[*CANDIDAT, ("representant", "")])))      # inconnu : à la main


def test_l_entreprise_se_nomme_la_ou_le_cadre_le_demande():
    lignes = lu(remplir(cadre("Nom du candidat : ………………", [("Lot n°", ""), ("Intitulé du lot", ""), ("N° SIRET", "")],
                              "Moyens humains et matériels", [("",)], "Méthodologie d'exécution", [("",)])))
    assert f"Nom du candidat : {NOM}" in lignes
    assert [["Lot n°", "2"], ["Intitulé du lot", "Maçonnerie"], ["N° SIRET", SIRET]] == [x for x in lignes if isinstance(x, list)][:3]
    assert not any(isinstance(x, str) and x.startswith("Candidat :") for x in lignes)


TITRES = ("Moyens humains et matériels", [("",)], "Méthodologie d'exécution", [("",)])


@pytest.mark.parametrize("morceaux", [("Nom de l’entreprise", "\u00a0:", "…", "………. ", "…………..", ".."), ("Nom de l’entreprise :", " ………", ".", " "),
                                      ("Nom de l’entreprise : ……………….",)])
def test_les_pointilles_coupes_en_morceaux_s_en_vont_tous(morceaux):
    """Word coupe une ligne de points où il veut : deux points restaient devant le nom, « Nom de l’entreprise :.. Maçonnerie Exemple »."""
    def en_morceaux(doc):
        p = next(p for p in doc.paragraphs if p.text == "LE NOM")
        p.runs[0].text = ""
        for morceau in morceaux:
            p.add_run(morceau)

    lignes = lu(remplir(cadre("LE NOM", *TITRES, preparer=en_morceaux)))
    assert f"Nom de l’entreprise : {NOM}" in [" ".join(x.split()) for x in lignes if isinstance(x, str)]


@pytest.mark.parametrize("libelle, dit", [
    ("Nombre de salarié.e.s dans l’entreprise", True), ("Nombre de salariés de l'entreprise", True), ("Effectif total de l'entreprise", False),
    ("Nombre de salariés", True), ("Nombre de salariés affectés au chantier", False), ("Nombre de salariés en insertion", False), ("Nombre de salariées", True)])
def test_l_effectif_declare_s_ecrit_la_ou_le_cadre_le_demande(libelle, dit):
    fichier = cadre("Nom du candidat : ………", f"{libelle} : ………………", *TITRES)
    lignes = [" ".join(x.split()) for x in lu(remplir(fichier, candidat=[*CANDIDAT, ("effectif", "14")])) if isinstance(x, str)]
    assert (f"{libelle} : 14" in lignes) is dit
    assert not any(x.endswith(" 14") for x in lu(remplir(fichier, candidat=[*CANDIDAT, ("effectif", "")])) if isinstance(x, str))


@pytest.mark.parametrize("libelle, dit", [
    ("N° et intitulé du lot", "2 — Maçonnerie"), ("Numéro et désignation du lot concerné", "2 — Maçonnerie"), ("Intitulé et n° du lot :", "2 — Maçonnerie"),
    ("Lot (n° et intitulé)", "2 — Maçonnerie"), ("Lot concerné", "2 — Maçonnerie"), ("Lot n°", "2"), ("Désignation du lot", "Maçonnerie"),
    ("Nombre de lots", ""), ("Lot concerné par la variante", ""), ("Intitulé et n° du lot de repli", ""), ("N° et date du lot", "")])
def test_la_case_du_lot_dit_son_numero_son_intitule_ou_les_deux(libelle, dit):
    lignes = lu(remplir(cadre([("Nom de la société", "")], "", [(libelle, "")], *TITRES)))
    assert [x for x in lignes if isinstance(x, list)][:2] == [["Nom de la société", NOM], [libelle, dit]]


@pytest.mark.parametrize("dessus, dit", [([("Identification du candidat", "")], f"Nom : {NOM}"), ("Identification de l'entreprise", f"Nom : {NOM}"),
                                         ("Signataire de l'offre", "Nom :")])
def test_le_nom_demande_sous_l_identification_du_candidat_est_celui_de_l_entreprise(dessus, dit):
    lignes = lu(remplir(cadre(dessus, "", "Nom :", *TITRES)))
    assert [l for l in lignes if l[:3] == "Nom"] == [dit]
    assert any(l == CARTE for l in lignes) is (dit == "Nom :")


@pytest.mark.parametrize("libelle, large, dit", [
    ("LE CADRE DE RÉPONSE CONCERNE LE LOT*", 850, "2"), ("LE CADRE DE RÉPONSE CONCERNE LE LOT*", 4000, "2 — Maçonnerie"),
    ("Lot n°", 850, "2"), ("Nom du candidat", 850, NOM)])
def test_dans_une_petite_case_le_lot_se_dit_par_son_numero(libelle, large, dit):
    """Une case d'un centimètre et demi : l'intitulé du lot y prenait onze lignes et repoussait la page de garde."""
    def etroite(doc):
        doc.tables[0].cell(0, 1).width = Twips(large)

    assert [x for x in lu(remplir(cadre([(libelle, "")], *TITRES, preparer=etroite))) if isinstance(x, list)][0] == [libelle, dit]


def test_l_adresse_suit_le_nom_sur_les_lignes_de_points():
    lignes = lu(remplir(cadre("Entreprise :\t……", "\t……", "\t……", "\t……", *TITRES)))
    assert lignes[:4] == [f"Entreprise :\t{NOM}", "\t1 rue de l'Essai", "\t44000 Ville", f"\tSIRET {SIRET}"]          # une tabulation, pas d'espace en plus
    # Il demande l'adresse ailleurs, ou rien n'est à remplir sous le nom : chaque ligne garde ce qu'elle a.
    lignes = lu(remplir(cadre("Entreprise : ……", "……", "Adresse : ……", *TITRES)))
    assert lignes[:3] == [f"Entreprise : {NOM}", "……", f"Adresse : {ADRESSE}"]
    assert lu(remplir(cadre("Entreprise : ……", "", "Contexte", *TITRES)))[:3] == [f"Entreprise : {NOM}", "", "Contexte"]
    sans = lu(remplir(cadre("Entreprise : ……", "……", *TITRES), candidat=[("nom", NOM), ("adresse", ""), ("siret", "")]))
    assert sans[:2] == [f"Entreprise : {NOM}", "……"]


def _pied(doc, *lignes, pages=False):
    """Le pied de page d'un acheteur ; `pages` : la dernière ligne finit par « ⇥⇥⇥⇥⇥⇥⇥⇥⇥⇥ » et le numéro de la page."""
    pied = doc.sections[0].footer
    pied.is_linked_to_previous = False
    for ligne in lignes:
        p = pied.add_paragraph(ligne)
    if pages:
        for _ in range(10):
            p.runs[0].add_tab()
        champ = OxmlElement("w:fldSimple")
        champ.set(qn("w:instr"), "PAGE")
        p._p.append(champ)


def test_le_pied_que_l_acheteur_repete_dit_le_lot_et_l_entreprise():
    octets = remplir(cadre(*TITRES, preparer=lambda doc: _pied(doc, "SCI INVENTÉE - Rue du Marché", "Offre pour le lot : ", "Entreprise :", pages=True)))
    doc = Document(io.BytesIO(octets))
    _, acheteur, lot, entreprise = doc.sections[0].footer.paragraphs
    assert (acheteur.text, lot.text) == ("SCI INVENTÉE - Rue du Marché", "Offre pour le lot : 2 — Maçonnerie")
    # Le nom devant le numéro de la page, à la place des tabulations qu'il couvre : le numéro ne passe pas à la ligne.
    assert entreprise.text.rstrip("\t") == f"Entreprise : {NOM}" and 5 <= entreprise.text.count("\t") < 10
    assert entreprise._p[-1].tag == qn("w:fldSimple")
    assert lu(octets)[0] == CARTE                                                                       # le pied ne présente pas le candidat


def test_un_en_tete_de_page_se_remplit_aussi_et_un_pied_sans_champ_reste():
    def preparer(doc):
        doc.sections[0].header.paragraphs[0].text = "Lot n° : ……"
        _pied(doc, "Le candidat remet son offre par voie électronique : profil d'acheteur")
    doc = Document(io.BytesIO(remplir(cadre(*TITRES, preparer=preparer))))
    assert doc.sections[0].header.paragraphs[0].text == "Lot n° : 2"
    assert doc.sections[0].footer.paragraphs[-1].text == "Le candidat remet son offre par voie électronique : profil d'acheteur"


def test_un_nom_deja_ecrit_reste():
    lignes = lu(remplir(cadre([("Nom du candidat", "Déjà rempli")], "Moyens humains et matériels", [("",)], "Méthodologie d'exécution", [("",)])))
    assert ["Nom du candidat", "Déjà rempli"] in lignes and CARTE in lignes


def test_sans_raison_sociale_le_mot_a_completer_le_dit():
    lignes = lu(remplir(cadre("Moyens humains et matériels", [("",)], "Méthodologie d'exécution", [("",)]), candidat=[("nom", "")], lot=None))
    assert lignes[0].startswith("Candidat : ") and "raison sociale" in lignes[0]


# ── Un cadre à deux colonnes, « [À compléter par l'entreprise] » ──────────────────

def _a_remplir(octets: bytes) -> tuple[dict, dict]:
    """Son mémoire, et le titre entier de chacun de ses chapitres."""
    [liste] = listes_du_memoire([{"texte": texte_docx(io.BytesIO(octets)), "source": {}, "cadre": True}])
    return memoire_pour(liste), cadre_acheteur._libelles(liste["parties"])


def test_les_reponses_suivent_la_police_que_l_acheteur_impose():
    """« 2 pages recto, police Arial 10 » : ses réponses partaient en Calibri 11. Ce qu'il a écrit, lui, ne change pas."""
    memoire = contenu(partie_c={"materiels": "Une nacelle.\n\n| Engin | Nombre |\n|---|---|\n| Nacelle | 2 |", "methodologie": "### Phasage\n\nDeux phases."})
    fichier = cadre(*(t for titre in LIBELLES.values() for t in (titre, "", "")))
    habituel, impose = (Document(io.BytesIO(remplir(fichier, memoire, caracteres=c))) for c in (HABITUELS, Caracteres("Arial", 10, 10)))

    def dits(doc, balise):
        racines = [doc.element.body, *(s.element for s in doc.styles if s.name.startswith("Réponse"))]
        return {e.get(qn(f"w:{'ascii' if balise == 'rFonts' else 'val'}")) for racine in racines for e in racine.iter(qn(f"w:{balise}"))} - {None}

    assert "Calibri" in dits(habituel, "rFonts") and "22" in dits(habituel, "sz")
    assert dits(impose, "rFonts") == {"Arial"} and "20" in dits(impose, "sz") and min(map(int, dits(impose, "sz"))) == 20
    assert [s.font.name for s in impose.styles if s.name == "Normal"] == [s.font.name for s in habituel.styles if s.name == "Normal"]


def _rempli(octets: bytes, **plus) -> list:
    memoire, libelles = _a_remplir(octets)
    return lu(remplir(octets, memoire, libelles=libelles, **plus))


@pytest.mark.parametrize("saut", ["¶", "\n", " "], ids=["deux paragraphes", "un saut de ligne", "à la suite"])
def test_chaque_question_recoit_sa_reponse_dans_sa_case(saut):
    fiche = (2, "Valeur technique", *((points, sujet, *((saut.join(q),) for q in questions)) for points, sujet, *questions in TECHNIQUE[2:]))
    rangees = [l for l in _rempli(cadre_par_critere(*fiche)) if isinstance(l, list) and l[1] != "À RENSEIGNER PAR L’ENTREPRISE"]
    assert [r[1] for r in rangees] == [f"Réponse à {t}." for t in ("Phasage et installation", "Modes opératoires", "Encadrement et interlocuteurs",
                                                                   "Matériels mobilisés")]
    assert all("Décrire" in r[0] or "Indiquer" in r[0] or "Lister" in r[0] for r in rangees)


def test_l_en_tete_se_remplit_a_chaque_page_et_le_preambule_ouvre_le_premier_chapitre():
    lignes = _rempli(cadre_par_critere(*TECHNIQUE), annexes=["Planning.pdf", "Certificats.pdf"])
    assert lignes.count(f"ENTREPRISE : {NOM}") == 2 and lignes.count("LOT : 2 — Maçonnerie") == 2
    engagement = rang(lignes, "Notre engagement.")
    assert lignes[engagement + 1] == "" and engagement == rang(lignes, "Sous critère 2.1") - 2          # au-dessus du numéro, pas entre lui et son titre
    assert [l.rpartition(" : ")[2] for l in lignes if "Annexes associées" in l] == ["Planning.pdf, Certificats.pdf"] * 2
    assert "Annexes associées à ce sous-critère — nom du fichier et pages : Sans objet" in _rempli(cadre_par_critere(*TECHNIQUE))
    assert not any("À compléter" in "".join(l) for l in lignes)


# ── La grille des critères rappelée en tête, les mêmes numéros plus bas ─────────────

GRILLE = [("Critères", "Pondération"), ("1-Prix des prestations", "50 pts"), ("2-Valeur technique", "40 pts"),
          ("2.1- Moyens humains et qualification du personnel affecté au chantier", "15 pts"),
          ("2.2- Indication des délais plafonds (cumulés en semaines) entre la demande du maître d'ouvrage et l'envoi du devis, puis le début des travaux", "15 pts"),
          ("2.3- Méthodologie du repérage des réseaux", "9 pts"), ("2.4- Respect nombre de page du cadre", "1 pt"),
          ("3-Valeur environnementale", "10 pts"), ("3.1- Gestion des déchets du chantier et réduction des émissions de gaz à effet de serre", "10 pts")]


def _rappelee(bord: str | None = None, **plus) -> bytes:
    def bandeau(titre):
        return [(titre, "")] if bord else [(titre,)]

    def etroit(doc):
        for tableau in doc.tables[1:]:
            colonnes = tableau._tbl.tblGrid.findall(qn("w:gridCol"))
            for colonne, largeur in zip(colonnes, ("9000", bord or "0")) if len(colonnes) == 2 else ():
                colonne.set(qn("w:w"), largeur)
            tableau.cell(0, 0).paragraphs[0].add_run().add_break(WD_BREAK.PAGE)          # Word ne tourne pas la page dans une case

    return cadre("CADRE DE MÉMOIRE TECHNIQUE", "Rappel des critères de jugement des offres :", GRILLE,
                 bandeau("2.1 - Indiquer les moyens humains et la qualification du personnel envisagé pour les différents chantiers"), "", "", "",
                 bandeau(GRILLE[4][0].replace("2.2-", "2.2 -")), "Délai plafond entre la demande et le devis", "", "",
                 bandeau("2.3 - Préciser la méthodologie du repérage des réseaux"), "", "", "",
                 bandeau(GRILLE[8][0].replace("3.1-", "3.1 -")), "Mesures prévues dans le SOSED ?", "", "", "", preparer=etroit, **plus)


@pytest.mark.parametrize("bord", [None, "285"], ids=["un bandeau", "un bandeau à deux cases"])
def test_les_reponses_vont_dans_les_cases_et_non_dans_le_rappel_des_criteres(bord):
    """Fougères : chaque réponse s'écrivait sous la grille, et les cases que l'acheteur lit restaient vides."""
    lignes = _rempli(_rappelee(bord))
    grille = lignes.index(["Critères", "Pondération"])
    assert [list(r) for r in GRILLE] == lignes[grille:grille + len(GRILLE)]
    apres = [l if isinstance(l, str) else l[0].strip() for l in lignes[grille + len(GRILLE):] if "".join(l).strip()]
    assert apres == [CARTE, "Notre engagement.",
                     "2.1 - Indiquer les moyens humains et la qualification du personnel envisagé pour les différents chantiers",
                     "Réponse à Indiquer les moyens humains et la qualification du personnel envisagé pour les différents chantiers.",
                     GRILLE[4][0].replace("2.2-", "2.2 -"), "Délai plafond entre la demande et le devis", "Réponse à Indication des délais plafonds.",
                     "2.3 - Préciser la méthodologie du repérage des réseaux", "Réponse à Préciser la méthodologie du repérage des réseaux.",
                     GRILLE[8][0].replace("3.1-", "3.1 -"), "Mesures prévues dans le SOSED ?",
                     "Réponse à Valeur environnementale."]
    assert not any("Voir ci-dessous" in "".join(l) for l in lignes)


def test_la_case_du_premier_chapitre_n_est_pas_un_rappel_de_ceux_d_apres():
    lignes = _rempli(cadre("1. Planning prévisionnel", [("",)], "2. Méthodologie d'exécution", "2.1 Phasage des travaux", [("",)],
                           "2.2 Repérage des réseaux", [("",)]))
    assert ["Réponse à" in l[0] for l in lignes if isinstance(l, list)] == [True] * 3


def test_un_titre_raccourci_se_retrouve_dans_celui_du_cadre_sans_son_numero():
    court = "Dispositions prises pour assurer la continuité des circulations"
    long = f"{court} piétonnes, cyclables et automobiles pendant toute la durée des travaux, de jour comme de nuit, y compris le week-end"
    lignes = lu(remplir(cadre("1. Moyens humains et matériels", [("",)], long, [("",)]), libelles={**LIBELLES, METHODE: court}))
    assert "Nous suivons trois phases." in [l for l in lignes if isinstance(l, list)][1][0]
    with pytest.raises(cr.CadreInadapte):
        remplir(cadre("1. Moyens humains et matériels", [("",)], f"Méthodologie d'exécution et {long}", [("",)]))


def test_un_saut_de_page_dans_une_case_n_est_pas_une_ligne():
    doc = Document(io.BytesIO(cadre("Dehors", [("Dedans",)])))
    for p in (doc.paragraphs[0], doc.tables[0].cell(0, 0).paragraphs[0]):
        p.add_run().add_break(WD_BREAK.PAGE)
    assert [cr._en_lignes(p._p) for p in (doc.paragraphs[0], doc.tables[0].cell(0, 0).paragraphs[0])] == ["Dehors\n", "Dedans"]


def test_une_grille_qui_est_le_cadre_lui_meme_recoit_les_reponses():
    """Les mêmes titres, sans rien plus bas : le tableau est bien celui à remplir."""
    lignes = _rempli(cadre([("2-Valeur technique", "40 pts"), ("2.1- Moyens humains du chantier", "20 pts"), ("", ""),
                            ("2.2- Méthodologie des travaux", "20 pts"), ("", "")]))
    assert rang(lignes, "2.1- Moyens") < rang(lignes, "Réponse à Effectifs dédiés au chantier.") < rang(lignes, "2.2- Méthodologie") < rang(lignes, "Réponse à Méthodologie des travaux.")


def test_la_place_ecrite_en_plusieurs_morceaux_cede_la_sienne_sans_son_gris_ni_son_italique():
    def en_morceaux(doc):
        p = next(p for p in doc.paragraphs if p.text.startswith("ENTREPRISE"))
        p.runs[0].text = "ENTREPRISE : "
        for bout in ("[À compl", "éter par ", "l'entreprise]", " (en capitales)"):
            morceau = p.add_run(bout)
            morceau.italic, morceau.bold, morceau.font.color.rgb = True, True, RGBColor(0x99, 0x99, 0x99)
    fichier = cadre_par_critere(*TECHNIQUE, preparer=en_morceaux)
    memoire, libelles = _a_remplir(fichier)
    rempli = Document(io.BytesIO(remplir(fichier, memoire, libelles=libelles)))
    ligne = next(p for p in rempli.paragraphs if p.text.startswith("ENTREPRISE"))
    assert ligne.text == f"ENTREPRISE : {NOM} (en capitales)"
    ecrit, suite = next(r for r in ligne.runs if r.text == NOM), ligne.runs[-1]
    assert (ecrit.italic, ecrit.bold, ecrit.font.color.rgb) == (None, True, None) and suite.italic and suite.font.color.rgb


def test_ce_que_le_memoire_ne_remplit_pas_se_dit_avec_les_mots_de_l_acheteur():
    def deux_champs(doc):
        premier = doc.paragraphs[2]
        premier.insert_paragraph_before(f"Effectif moyen annuel : {PLACE}")
        premier.insert_paragraph_before("Le cadre est à compléter par le candidat.")
    fichier = cadre_par_critere(*TECHNIQUE, preparer=deux_champs)
    memoire, libelles = _a_remplir(fichier)
    verifier = lambda memoire, **plus: cr.verifier(fichier, memoire, libelles=libelles, **plus)          # noqa: E731
    assert verifier(memoire, candidat=CANDIDAT, lot=LOT) == ["Effectif moyen annuel"]
    assert verifier(memoire) == ["Effectif moyen annuel", "ENTREPRISE", "LOT"]
    cle = next(p for p in memoire["_plan"]["parties"] if p["titre"] == "Modes opératoires")
    memoire[cle["partie"]][cle["sous_cle"]] = ""
    assert verifier(memoire, candidat=CANDIDAT, lot=LOT) == ["Effectif moyen annuel", "Modes opératoires"]
    lignes = lu(remplir(fichier, memoire, libelles=libelles))
    assert lignes[rang(lignes, "Modes opératoires")][1] == PLACE and f"Effectif moyen annuel : {PLACE}" in lignes      # rien d'effacé sans réponse


def test_une_place_seule_se_dit_par_la_ligne_du_dessus():
    fichier = cadre("Votre assurance", "", PLACE, "1. Moyens humains et matériels", [("",)], "2. Méthodologie d'exécution", [("",)])
    assert cr.verifier(fichier, contenu(), libelles=LIBELLES) == ["Votre assurance"]


def test_la_place_seule_sous_un_titre_s_en_va_avec_la_reponse():
    fichier = cadre("Moyens humains et matériels", "Décrire l'équipe.", PLACE, "Méthodologie d'exécution", PLACE)
    lignes = lu(remplir(fichier))
    assert cr.verifier(fichier, contenu(), libelles=LIBELLES) == []
    assert PLACE not in lignes and rang(lignes, "Décrire l'équipe.") < rang(lignes, EFFECTIF) < rang(lignes, "Méthodologie") < rang(lignes, "trois phases")


def test_un_titre_suivi_d_un_deux_points_et_de_son_detail_se_retrouve():
    titre = "2. Méthodologie d'exécution : installation du chantier, phasage, modes opératoires, contrôles et réception des ouvrages"
    lignes = lu(remplir(cadre("1. Moyens humains et matériels", [("",)], titre, [("",)])))
    assert rang(lignes, titre) < rang(lignes, "Nous suivons trois phases.")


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


def test_les_pages_de_pointilles_laissees_pour_ecrire_s_en_vont_et_la_page_tourne_encore():
    def un_saut(doc):
        doc.paragraphs[2].add_run().add_break(WD_BREAK.PAGE)
    points = "………… " * 40
    fichier = Document(io.BytesIO(remplir(cadre(UN, "Décrire l'équipe.", points, DEUX, points, points, "", "Page à dater : ………", preparer=un_saut))))
    textes = [p.text.replace("\u00a0", " ") for p in fichier.paragraphs]
    assert [t for t in textes if "…" in t] == ["Page à dater : ………"], "un champ garde ses points"
    suite = [textes.index(t) for t in ("Décrire l'équipe.", EFFECTIF, MATERIEL, DEUX, "Nous suivons trois phases.", "Page à dater : ………")]
    assert suite == sorted(suite) and _tournent(fichier) == [DEUX]


@pytest.mark.parametrize("dessus, attendu", [
    (["", "VALEUR ENVIRONNEMENTALE"], [MATERIEL, "VALEUR ENVIRONNEMENTALE", DEUX]),              # le titre du groupe suivant
    (["…………………………", "VALEUR ENVIRONNEMENTALE", ""], [MATERIEL, "VALEUR ENVIRONNEMENTALE", DEUX]),
    (["JOINDRE LE PLANNING"], ["JOINDRE LE PLANNING", MATERIEL, DEUX]),                           # une consigne, à la suite des autres
    (["", "A COMPLETER PAR LE CANDIDAT"], ["A COMPLETER PAR LE CANDIDAT", MATERIEL, DEUX]),
])
def test_un_chapitre_ne_s_ecrit_pas_sous_l_intitule_du_groupe_suivant(dessus, attendu):
    lignes = lu(remplir(cadre(UN, "Décrire l'équipe.", *dessus, DEUX)))
    assert [x for x in lignes if x in attendu] == attendu


def test_l_intitule_du_groupe_tourne_la_page_avec_son_chapitre():
    def tournent(*blocs, **plus) -> list[str]:
        return [p.text for p in _paragraphes(UN, "Décrire l'équipe.", *blocs, DEUX, en_haut=(METHODE,), **plus) if p.paragraph_format.page_break_before]

    assert tournent("", "VALEUR ENVIRONNEMENTALE") == ["VALEUR ENVIRONNEMENTALE"]
    assert tournent("", "VALEUR ENVIRONNEMENTALE", preparer=lambda doc: doc.paragraphs[2].add_run().add_break(WD_BREAK.PAGE)) == [
        "VALEUR ENVIRONNEMENTALE"]


def test_aucune_ligne_vide_ne_finit_le_document():
    assert _paragraphes(UN, "", DEUX, "………… " * 40, "", "")[-1].text != ""
    assert [p.text for p in _paragraphes(UN, "", DEUX, "", "Signature du candidat", "", "")[-3:]] == ["Signature du candidat", "", ""]


def _tournent(fichier) -> list[str]:
    """Les lignes qui commencent leur page ; aucun saut ne reste seul sur la sienne."""
    assert next(fichier.element.body.iter(qn("w:br")), None) is None
    return [p.text for p in fichier.paragraphs if p.paragraph_format.page_break_before]


def test_le_saut_de_page_de_l_acheteur_sous_une_reponse_passe_au_titre_suivant():
    def un_saut(doc):
        doc.paragraphs[3].add_run().add_break(WD_BREAK.PAGE)
    fichier = Document(io.BytesIO(remplir(cadre("Moyens humains et matériels", "Décrire l'équipe.", "", "", "Méthodologie d'exécution",
                                                preparer=un_saut))))
    textes = [p.text for p in fichier.paragraphs]
    suite = [textes.index(t) for t in ("Décrire l'équipe.", EFFECTIF, MATERIEL, "Méthodologie d'exécution", "Nous suivons trois phases.")]
    assert suite == sorted(suite) and _tournent(fichier) == [DEUX]


def _paragraphes(*blocs, en_haut=(), preparer=None) -> list:
    return Document(io.BytesIO(remplir(cadre(*blocs, preparer=preparer), en_haut=en_haut))).paragraphs


def test_un_chapitre_limite_commence_sa_page_le_preambule_avec_le_premier():
    def tournent(*blocs, **plus) -> list[str]:
        return [p.text.replace("\u00a0", " ") for p in _paragraphes(*blocs, en_haut=(HUMAINS, METHODE), **plus) if p.paragraph_format.page_break_before]

    assert tournent("Garde", UN, "", "", DEUX) == [CARTE, DEUX]                                  # il ouvre par le nom et le préambule
    assert tournent(UN, DEUX) == [DEUX]                                                          # en haut du fichier
    assert tournent("Garde", UN, "", DEUX, preparer=lambda doc: doc.paragraphs[2].add_run().add_break(WD_BREAK.PAGE)) == [CARTE, DEUX]


def test_le_saut_que_l_acheteur_met_avant_son_premier_titre_passe_avant_le_preambule():
    lus = _paragraphes("Garde", UN, DEUX, preparer=lambda doc: setattr(doc.paragraphs[1].paragraph_format, "page_break_before", True))
    assert [p.text.replace("\u00a0", " ") for p in lus if p.paragraph_format.page_break_before] == [CARTE]


def test_aucune_ligne_vide_ne_precede_un_chapitre_qui_commence_sa_page():
    def avant(**plus) -> str:
        textes = [p.text for p in _paragraphes(UN, "", DEUX, **plus)]
        return textes[textes.index(DEUX) - 1]

    assert (avant(), avant(en_haut=(METHODE,))) == ("", MATERIEL)


def test_l_image_au_dessus_d_un_titre_reste_avec_lui():
    """Vu : une petite image à côté de chaque thème, posée dans le paragraphe d'avant ; elle finissait seule en bas de la page précédente."""
    image = io.BytesIO()
    Image.new("RGB", (8, 8)).save(image, "PNG")
    for dessine in (True, False):
        lus = _paragraphes(UN, INVITE, "", DEUX, preparer=lambda doc: dessine and doc.paragraphs[2].add_run().add_picture(io.BytesIO(image.getvalue())))
        avant = lus[next(n for n, p in enumerate(lus) if p.text == DEUX) - 1]
        assert bool(avant.paragraph_format.keep_with_next) is dessine


def test_un_titre_reste_avec_sa_reponse_et_loin_de_celle_d_avant():
    def deux(*blocs) -> tuple:
        lus = _paragraphes(*blocs)
        n = next(n for n, p in enumerate(lus) if p.text == DEUX)
        assert all(p.paragraph_format.keep_with_next for p in lus if p.text in (UN, DEUX))
        return lus[n - 1].text, lus[n - 1].paragraph_format.space_after

    assert deux(UN, DEUX) == (MATERIEL, Pt(cr.AIR))
    assert deux(UN, "", DEUX) == ("", None)


@pytest.mark.skipif(not soffice_available(), reason="LibreOffice absent de cet environnement")
def test_nos_tableaux_gardent_leurs_marges_dans_un_cadre_fait_avec_pages():
    """Ses valeurs par défaut portent une bordure et un cadre de paragraphe vides : dans le PDF, le texte touchait les traits du tableau."""
    def comme_pages(doc):
        defauts = doc.styles.element.find(f".//{qn('w:pPrDefault')}/{qn('w:pPr')}")
        for enfant in reversed(parse_xml(f'''<w:pPr {nsdecls("w")}><w:framePr w:w="0" w:h="0" w:vSpace="0" w:hSpace="0" w:xAlign="left" w:y="0"
                w:hRule="exact" w:vAnchor="margin"/><w:pBdr><w:top w:val="nil"/><w:left w:val="nil"/><w:bottom w:val="nil"/><w:right w:val="nil"/></w:pBdr></w:pPr>''')):
            defauts.insert(0, enfant)
    memoire = contenu()
    memoire["partie_c"]["methodologie"] = "| Engin | Nombre |\n|---|---|\n| Mini-pelle | 2 |\n| Compacteur | 1 |"
    octets = remplir(cadre("Moyens humains et matériels", "", "Méthodologie d'exécution", "", preparer=comme_pages), memoire)
    [page, *_] = dessins(convertir_en_pdf(octets), 5, 2.5)
    [mot] = [m for m in page.mots if m.texte == "Compacteur"]
    bord = max(t.gauche for t in page.traits if t.haut <= mot.milieu <= t.bas and t.gauche <= mot.gauche + 1)
    assert mot.gauche - bord > 3                                           # 4,5 points, soit les 90 twips du tableau


def test_un_tableau_qui_ne_dit_pas_ses_marges_garde_son_style():
    [tableau] = Greffe(Document(), Document()).ecrire(lambda doc: doc.add_table(1, 1, style="Table Grid"), 16)
    assert tableau.find(f".//{qn('w:tblStyle')}") is not None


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
