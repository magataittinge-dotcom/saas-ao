"""Un tableau de prix à remplir, quand l'acheteur en demande un sans donner de trame : ses lignes viennent du cahier des charges du lot.

Les textes sont inventés, de la forme de vrais cahiers des charges de petites communes."""
from types import SimpleNamespace

import pytest

from services.ai.dtu_autorises import LotCible
from services.tableau_vierge import LIGNES_MAX, lignes_du_cahier, lignes_du_lot, options_non_decrites

CAHIER = """COMMUNE DE SAINT-EXEMPLE
LOT 1
VOIRIE ET RESEAUX
CHAPITRE 1 - GENERALITES
1. Objet du marché
Le présent cahier décrit les travaux.
2. Normes et règlements
Les travaux respectent les normes.
CHAPITRE 2 - DESCRIPTION DES OUVRAGES
1. Travaux préparatoires
1.1. Installation de chantier
L'entreprise installe une base de vie de 12 m².
1.2. Dépose des bordures
Dépose et évacuation.
2. Revêtements
2.1. Généralités
Les revêtements sont choisis avec le maître d'œuvre.
2.1.1. Échantillons
Trois échantillons.
2.2. Béton désactivé
Surface indicative : 1 110 m²
Épaisseur : 15 cm
2.3. Pavés en granit
Surface indicative : 45,5 m2
Surface : 12 m2 au droit de l'entrée
2.3.1. Mise en œuvre
Pose au mortier.
2.4. Option : bande de guidage
Linéaire : 30 ml
3. Espaces verts
Fourniture de la terre et des plantations.
"""
LOT1 = LotCible("1", "Voirie et réseaux", (("2", "Menuiserie"), ("3", "Peinture")))


def _piece(texte, lots=("lot1",), type_="cctp", nom="cctp.pdf"):
    return SimpleNamespace(file_name=nom, type=type_, extracted_text=texte, related_lots=list(lots), file_url="", id=nom, uploaded_at=None)


def _titres(lignes):
    return [ligne.titre for ligne in lignes]


def test_les_ouvrages_du_cahier_dans_son_ordre_et_avec_ses_mots():
    lignes = lignes_du_cahier(CAHIER, "1")
    assert [(ligne.numero, ligne.titre, ligne.section) for ligne in lignes] == [
        ("1", "Travaux préparatoires", True), ("1.1", "Installation de chantier", False), ("1.2", "Dépose des bordures", False),
        ("2", "Revêtements", True), ("2.2", "Béton désactivé", False), ("2.3", "Pavés en granit", False),
        ("2.4", "Option : bande de guidage", False), ("3", "Espaces verts", False)]


def test_une_quantite_seulement_si_l_article_n_en_dit_qu_une():
    dites = {ligne.numero: (ligne.quantite, ligne.unite) for ligne in lignes_du_cahier(CAHIER, "1")}
    assert dites["2.2"] == (1110.0, "m²")
    assert dites["2.3"] == (None, None)          # 45,5 m² et 12 m² : laquelle ?
    assert dites["1.1"] == (None, None)          # « une base de vie de 12 m² » n'est pas une quantité à chiffrer
    assert dites["2.4"] == (30.0, "ml")


def test_une_option_se_dit_option():
    assert [ligne.numero for ligne in lignes_du_cahier(CAHIER, "1") if ligne.option] == ["2.4"]


def test_sans_chapitre_qui_decrit_les_ouvrages_rien():
    assert lignes_du_cahier(CAHIER.replace("DESCRIPTION DES OUVRAGES", "DISPOSITIONS DIVERSES"), "1") == []


def test_les_lignes_du_sommaire_ne_comptent_pas():
    sommaire = """SOMMAIRE
CHAPITRE 2 - DESCRIPTION DES OUVRAGES ........ 4
1. Travaux préparatoires ........ 4
1.1. Installation de chantier ........ 4
2. Revêtements ........ 5
"""
    assert lignes_du_cahier(sommaire + CAHIER, "1") == lignes_du_cahier(CAHIER, "1")


def test_un_titre_qui_va_a_la_ligne_est_repris_entier():
    long = CAHIER.replace("2.2. Béton désactivé\n", "2.2. Béton désactivé de teinte ocre, à granulats roulés du pays,\ncompris joints et reprises\n")
    assert "Béton désactivé de teinte ocre, à granulats roulés du pays, compris joints et reprises" in _titres(lignes_du_cahier(long, "1"))


def test_le_meme_chapitre_lot_apres_lot_ne_dit_pas_lequel_est_le_notre():
    """Un cahier de tous les lots, dont les titres ne nomment aucun lot."""
    assert lignes_du_cahier(CAHIER + CAHIER[CAHIER.index("CHAPITRE 2"):], "1") == []


def test_le_chapitre_d_un_autre_lot_est_laisse():
    deux = CAHIER.replace("DESCRIPTION DES OUVRAGES", "DESCRIPTION DES OUVRAGES - LOT 1") + """CHAPITRE 3 - DESCRIPTION DES OUVRAGES - LOT 2
1. Portes
2. Fenêtres
3. Volets
4. Garde-corps
"""
    assert "Portes" not in _titres(lignes_du_cahier(deux, "1")) and "Béton désactivé" in _titres(lignes_du_cahier(deux, "1"))


def test_le_cahier_du_lot_passe_avant_celui_de_tous():
    tous = CAHIER.replace("Béton désactivé", "Béton balayé")
    lignes = lignes_du_lot([_piece(tous, lots=(), nom="commun.pdf"), _piece(CAHIER)], LOT1)
    assert "Béton désactivé" in _titres(lignes) and "Béton balayé" not in _titres(lignes)


def test_deux_cahiers_de_tous_ne_donnent_rien():
    """Peut-être ceux d'autres lots, mal rangés : le tableau sort avec des lignes vides."""
    un, autre = _piece(CAHIER, lots=(), nom="a.pdf"), _piece(CAHIER.replace("granit", "calcaire"), lots=(), nom="b.pdf")
    assert lignes_du_lot([un], LOT1) and lignes_du_lot([un, autre], LOT1) == []


@pytest.mark.parametrize("type_", ["ccap", "rc", "notice", "dpgf_template"])
def test_seul_un_cahier_des_charges_donne_des_lignes(type_):
    assert lignes_du_lot([_piece(CAHIER, type_=type_)], LOT1) == []


def test_trop_peu_ou_trop_de_lignes_ne_font_pas_un_tableau():
    peu = "CHAPITRE 2 - DESCRIPTION DES OUVRAGES\n1. Portes\nA.\n2. Fenêtres\nB.\n3. Volets\nC.\n"
    assert len(lignes_du_cahier(peu)) == 3 and lignes_du_lot([_piece(peu)], LOT1) == []
    trop = "CHAPITRE 2 - DESCRIPTION DES OUVRAGES\n" + "".join(
        f"{a}.{b} Ouvrage {a} {b}\nFourniture et pose, compris toutes sujétions de mise à niveau et de raccordement aux ouvrages voisins.\n"
        for a in range(1, 20) for b in range(1, 18))
    assert len(lignes_du_cahier(trop)) > LIGNES_MAX and lignes_du_lot([_piece(trop)], LOT1) == []


def test_un_cahier_de_tous_dont_le_titre_du_lot_est_seul_sur_sa_ligne():
    """« LOT 1 », et son nom dessous : seul son chapitre compte."""
    remplissage = "Le titulaire doit tous les travaux nécessaires au parfait achèvement de son ouvrage.\n" * 20
    lot2 = "LOT 2\nMENUISERIE\nCHAPITRE 2 - DESCRIPTION DES OUVRAGES\n1. Portes\nA.\n2. Fenêtres\nB.\n3. Volets\nC.\n4. Garde-corps\nD.\n" + remplissage
    lignes = lignes_du_lot([_piece(CAHIER + remplissage + lot2, lots=())], LOT1)
    assert "Béton désactivé" in _titres(lignes) and "Portes" not in _titres(lignes)


def test_une_option_du_reglement_deja_decrite_ne_revient_pas():
    lignes = lignes_du_cahier(CAHIER, "1")
    dites = ["Option : Bande de guidage", "PSE 1 : Pose de la bande de guidage", "Option : Enrobé de synthèse", "Option : Enrobé de synthèse"]
    assert options_non_decrites(lignes, dites) == ["Option : Enrobé de synthèse"]
    assert options_non_decrites([], ["Option : Béton désactivé"]) == ["Option : Béton désactivé"]


def test_une_option_du_reglement_reste_quand_seul_un_ouvrage_de_base_lui_ressemble():
    """« Béton désactivé » est de base au cahier : l'option du règlement qui porte ce nom se chiffre à part."""
    assert options_non_decrites(lignes_du_cahier(CAHIER, "1"), ["Option : Béton désactivé"]) == ["Option : Béton désactivé"]


SANS_TITRE = """LOT 1 VOIRIE ET RESEAUX
2 bis, rue de l'Exemple
1. GENERALITES
1.1 Objet du marché
Le présent cahier.
2. TRAVAUX DE TERRASSEMENT
2.1 Limites de prestations
Hors démolitions.
2.2 Décapage
Surface : 300 m²
2.3 Remblais
Matériaux du site.
3. COMPTE PRORATA
Selon la norme.
4. MOBILIER
4.1 Bancs
En bois.
4.2 Corbeilles
En acier.
5. PRESTATION(S) SUPPLEMENTAIRE(S) EVENTUELLE(S)
5.1 Arceaux pour vélos
En acier.
"""


def test_le_cahier_d_un_seul_lot_sans_chapitre_de_description_donne_tout_sauf_les_generalites():
    lignes = lignes_du_lot([_piece(SANS_TITRE)], LOT1)
    assert [(ligne.numero, ligne.section, ligne.option) for ligne in lignes] == [
        ("2", True, False), ("2.2", False, False), ("2.3", False, False), ("4", True, False), ("4.1", False, False), ("4.2", False, False),
        ("5", True, True), ("5.1", False, True)]
    assert lignes_du_lot([_piece(SANS_TITRE, lots=())], LOT1) == []            # d'un cahier de tous, rien ne dit que ces articles sont du lot


def test_par_chapitres_celui_des_generalites_est_laisse_entier():
    texte = "CHAPITRE 1 - GENERALITES\n1. Hygiène\nA.\n2. Accès\nB.\nCHAPITRE 2 - VOIRIE\n1. Bordures\nC.\n2. Enrobés\nD.\nCHAPITRE 3 - MOBILIER\n1. Bancs\nE.\n2. Bornes\nF.\n"
    assert _titres(lignes_du_lot([_piece(texte)], LOT1)) == ["VOIRIE", "Bordures", "Enrobés", "MOBILIER", "Bancs", "Bornes"]


def test_le_chapitre_des_limites_de_prestations_ne_decrit_pas_les_ouvrages():
    texte = SANS_TITRE.replace("3. COMPTE PRORATA", "3. DESCRIPTION DES LIMITES DE PRESTATIONS\n3.1 Électricité\nHors lot.")
    assert _titres(lignes_du_lot([_piece(texte)], LOT1))[:2] == ["TRAVAUX DE TERRASSEMENT", "Décapage"]


def test_les_memes_articles_deux_fois_ne_disent_pas_lesquels_chiffrer():
    """Un cahier par bâtiment, l'un après l'autre : les siens, ou ceux des deux ?"""
    assert lignes_du_lot([_piece(SANS_TITRE + SANS_TITRE)], LOT1) == []


def test_les_particularites_du_projet_ne_sont_pas_des_ouvrages():
    texte = ("2. PARTICULARITES DU PROJET\n2.1 SITUATION CLIMATIQUE\nZone H2.\n2.2 ACCESSIBILITE AUX PERSONNES HANDICAPEES\nArrêté du 24 décembre 2015.\n"
             "3. PORTES\n3.1 CLASSEMENT DU PROJET\nHabitation.\n3.2 Porte palière\nEn bois.\n3.3 Portes des gaines\nRévision.\n3.4 Cylindres\nSur organigramme.\n"
             "3.5 Trappes\nEn bois.\n")
    assert [ligne.titre for ligne in lignes_du_lot([_piece(texte)], LOT1)] == ["PORTES", "Porte palière", "Portes des gaines", "Cylindres", "Trappes"]


def test_la_liste_de_ce_que_l_entreprise_doit_n_est_pas_celle_des_ouvrages():
    """Un cahier sans titres numérotés, dont seule la liste du plan de retrait ou des prestations comprises l'est."""
    liste = ["Les matériaux concernés", "Les notices de poste prévues à l'article R. 4412-39 du code du travail et leurs mises à jour",
             "L'amenée, l'établissement et l'enlèvement de tous engins de levage, étais et échafaudages", "Deux visites de chaque logement seront prévues",
             "Un rapport d'essais", "Le nettoyage"]
    texte = "CCTP\n" + "".join(f"{n}. {dit}\nSelon le dossier.\n" for n, dit in enumerate(liste, 1))
    assert lignes_du_lot([_piece(texte)], LOT1) == []
    courts = texte.replace(liste[1], "Les bordures").replace(liste[2], "Les enrobés")          # une phrase sur six : des titres
    assert [ligne.numero for ligne in lignes_du_lot([_piece(courts)], LOT1)] == ["1", "2", "3", "4", "5", "6"]


def test_un_sommaire_qui_ecrit_le_mot_page_n_est_pas_repris():
    """Le titre du sommaire, « MOBILIER ......... Page 14 », tenait lieu de celui du chapitre, et ses articles disparaissaient."""
    titres = ["2. TERRASSEMENT", "2.1 Décapage", "2.2 Remblais", "3. MOBILIER", "3.1 Bancs", "3.2 Corbeilles"]
    sommaire = "".join(f"{titre}{'.' * 60} Page {n}\n" for n, titre in enumerate([titres[0], titres[3], "4. PLANTATIONS"], 13))
    texte = f"CCTP\nSOMMAIRE\n{sommaire}" + "".join(f"{titre}\n{'Fourniture et pose, compris toutes sujétions. ' * 3}\n" for titre in titres)
    assert [f"{'.' if l.section else ''}{l.numero} {l.titre}" for l in lignes_du_lot([_piece(texte)], LOT1)] == [
        ".2 TERRASSEMENT", "2.1 Décapage", "2.2 Remblais", ".3 MOBILIER", "3.1 Bancs", "3.2 Corbeilles"]
