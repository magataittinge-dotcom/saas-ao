"""Les prestations supplémentaires que le règlement impose de chiffrer (`services/prestations_supplementaires.py`). Textes inventés."""
import time
from types import SimpleNamespace

import pytest

from models.project import Project, ProjectDocument
from services import prestations_supplementaires as pse
from services.critical_fields import build_critical_fields
from services.critical_fields_pages import _REQUIS, termes_du_fait
from services.titre_de_piece import PAGE

# Une liste par lot, après une phrase qui oblige : la forme la plus courante.
PAR_LOT = (
    "SOMMAIRE\n1-7. Variantes et prestations supplémentaires obligatoires ........ 4\n\n\n"
    "1-7. Variantes et prestations supplémentaires\nLes variantes ne sont pas autorisées.\nPour chaque lot des prestations supplémentaires sont prévues.\n"
    "Chaque candidat doit obligatoirement chiffrer les prestations\nsupplémentaires suivantes :\nLot 1 : Terrassements\n"
    "-PSE n°1 : Etanchéité du bassin Nord en cas de\nvenue d'eau\n-PSE n°2 : Reprise des bordures\nLot n°2 : Plantations\n"
    "-PSE N°1 : arrosage pendant une année\n-PSE N°2 : clôture provisoire\n"
    "A défaut de réponse, le candidat est éliminé.\n1-8. Visite du site\nLe candidat voit la PSE 9 : Portail sur place.\n")
# Un tableau : le lot en tête de ligne, puis seul dans sa colonne.
EN_TABLEAU = (
    "3.4 Prestations supplémentaires éventuelles\nLes candidats ont l'obligation de faire une proposition pour chacune des prestations supplémentaires "
    "éventuelles suivantes :\nLot PSE Désignation\n03 PSE 1 Tablettes en bois – voir CCTP\nPSE 2 Rideaux de séparation\n04\nPSE 6 Mise en conformité du garde-corps\n"
    "05 PSE 2 Rideaux de séparation\n\nToute offre incomplète est irrégulière.\n3.5 Durée de validité\n120 jours.\n")


def _piece(texte, type_="rc", nom="RC.pdf"):
    return SimpleNamespace(type=type_, file_name=nom, extracted_text=texte, uploaded_at=None, id=nom)


def _lues(texte):
    champ = pse.du_dossier([_piece(texte)])[0]
    return champ and [(p["lot"], p["code"], p["nom"]) for p in champ["prestations"]]


def test_chaque_prestation_garde_son_lot_et_son_nom_entier():
    champ, source = pse.du_dossier([_piece(PAR_LOT)])
    assert [(p["lot"], p["code"], p["nom"]) for p in champ["prestations"]] == [
        ("lot1", "PSE 1", "Etanchéité du bassin Nord en cas de venue d'eau"), ("lot1", "PSE 2", "Reprise des bordures"),
        ("lot2", "PSE 1", "Arrosage pendant une année"), ("lot2", "PSE 2", "Clôture provisoire")]
    assert champ["ecartee"] is True
    assert source == {"document": "RC.pdf", "page": None,
                      "excerpt": "Chaque candidat doit obligatoirement chiffrer les prestations supplémentaires suivantes :"}


def test_un_tableau_dit_le_lot_en_tete_de_ligne_ou_seul_dans_sa_colonne():
    assert _lues(EN_TABLEAU) == [("lot3", "PSE 1", "Tablettes en bois"), ("lot3", "PSE 2", "Rideaux de séparation"),
                                 ("lot4", "PSE 6", "Mise en conformité du garde-corps"), ("lot5", "PSE 2", "Rideaux de séparation")]


def test_un_code_qui_porte_le_lot_reste_entier():
    texte = ("4.2 Prestations supplémentaires éventuelles (PSE)\nLa réponse aux PSE est obligatoire pour chaque candidat.\n"
             "Les PSE sont réparties comme suit :\n Lot      Référence    Désignation de la PSE\n 01       PSE 01-1     Peinture de sol des ateliers\n"
             " 10       PSE 10-1     Enrobés poreux sur les places\n 10       PSE 10-2     Haies et massifs arbustifs\n 10       PSE n° 10.3   Arbres de haute tige\n\n"
             "Chaque PSE est chiffrée à part.\n5. DELAIS\n")
    assert _lues(texte) == [("lot1", "PSE 01-1", "Peinture de sol des ateliers"), ("lot10", "PSE 10-1", "Enrobés poreux sur les places"),
                            ("lot10", "PSE 10-2", "Haies et massifs arbustifs"), ("lot10", "PSE 10.3", "Arbres de haute tige")]
    assert _lues("Le candidat doit répondre à la PSE 02 : un portail, et à la PSE du 12.10.2026.") == [(None, "PSE 2", "Un portail, et à la PSE du 12.10.2026")]


def test_le_lot_ecrit_apres_le_code_est_le_sien():
    assert _lues("5. PRESTATIONS SUPPLEMENTAIRES\nLa consultation comporte une prestation supplémentaire éventuelle obligatoire (PSE) ci-dessous :\n"
                 "PSE 1 : Lot n° 2 : Faux-plafonds et isolation\n6. DELAIS\n") == [("lot2", "PSE 1", "Faux-plafonds et isolation")]


PSE_SANS_NUMERO = """3.4 Prestations supplémentaires éventuelles (PSE)
La consultation permet de réaliser des prestations supplémentaires relatives à :
• Lot 02 : Gros-œuvre
o un support en béton pour la cuve de récupération des
eaux de pluie
• Lot 05 : Menuiseries extérieures
o des stores à lames orientables ;
o l'habillage des tableaux
• Lot 07 : Peinture
• Lot 10 : Électricité
o L'éclairage de l'allée.
Si ces PSE sont retenues, elles le seront à l'attribution du contrat.
Vous devez obligatoirement chiffrer ces PSE dans votre offre, à défaut celle-ci sera irrégulière.
3.5 Variantes
"""


def test_celles_que_le_reglement_nomme_sous_chaque_lot_sans_les_numeroter():
    """Martigné : l'obligation vient après la liste, et aucune prestation n'a de numéro ; l'écran disait « à voir au dossier » sans les nommer."""
    assert _lues(PSE_SANS_NUMERO) == [("lot2", "PSE", "Support en béton pour la cuve de récupération des eaux de pluie"),
                                      ("lot5", "PSE", "Stores à lames orientables"), ("lot5", "PSE", "Habillage des tableaux"), ("lot7", "PSE", None),
                                      ("lot10", "PSE", "Éclairage de l'allée")]


def test_sans_lots_ni_liste_l_obligation_reste_dite():
    assert _lues("Les candidats doivent obligatoirement répondre à la PSE 1 : pose d'un portail.") == [(None, "PSE 1", "Pose d'un portail")]
    champ, _ = pse.du_dossier([_piece("Le candidat est tenu de répondre aux prestations supplémentaires éventuelles décrites au CCTP.")])
    assert champ == {"prestations": [], "ecartee": False}


@pytest.mark.parametrize("texte", [
    "Prestations supplémentaires éventuelles : sans objet. Les candidats doivent remettre une offre.",
    "La consultation ne comporte pas de prestations supplémentaires éventuelles obligatoires pour les candidats.",
    "Les prestations supplémentaires sont laissées à l'initiative du candidat, qui doit alors les chiffrer à part.",
    "Les candidats peuvent librement proposer des prestations supplémentaires, chiffrées obligatoirement à part.",
    "Le titulaire doit exécuter les prestations supplémentaires ou modificatives ordonnées par le maître d'œuvre à l'entreprise.",
    "Les candidats ne sont pas tenus de répondre aux prestations supplémentaires.",
    "La prestation supplémentaire commandée doit être achevée sous dix jours.",
    # la page de garde : l'obligation est celle de la visite
    "Synthèse\nPSE : définies par lot dans les pièces financières, à la lecture de chaque candidat et selon les plans joints au dossier de la "
    "consultation en ligne | Visite : obligatoire",
])
def test_ce_que_le_reglement_n_impose_pas_ne_se_dit_pas(texte):
    assert pse.du_dossier([_piece(texte)]) == (None, None)


EN_TITRE = ("1.6. PSE IMPOSEES ........ 3\n\n1.5. Décomposition en lots\nLes candidats répondent par lot.\n1.6. PSE imposées \nPSE 01-01 : LOT 01 - DECONSTRUCTION\n"
            "Solution de retrait de la résine par encapsulage.\n1.7. Variante entreprise\nSans objet.\n6.1. Critère prix\n"
            "- Si plusieurs variantes imposées sont retenues, le prix sera analysé suivant l'offre de base et les PSE retenues\n")


def test_un_titre_qui_les_impose_suffit_et_le_cahier_d_un_autre_lot_garde_les_siennes():
    """Salle de sports, janvier 2027 : « 1.6. PSE imposées », puis celle du lot 1. Synorix annonçait à tous les lots « Votre offre doit les
    chiffrer », d'après la phrase de la notation."""
    cahier = _piece("PSE 1 : Ouvrant motorisé\nFourniture et pose.", "cctp", "CCTP LOT 10.pdf")
    cahier.related_lots = ["10"]
    champ, source = pse.du_dossier([_piece(EN_TITRE), cahier])
    assert [(p["lot"], p["code"]) for p in champ["prestations"]] == [("lot1", "PSE 01-01"), ("lot10", "PSE 1")]
    assert source["excerpt"] == "PSE 01-01 : LOT 01 - DECONSTRUCTION"
    assert pse.du_lot({"value": champ, "source": source}, "lot2")["value"] is None
    sans_objet = EN_TITRE.replace("PSE 01-01 : LOT 01 - DECONSTRUCTION\nSolution de retrait de la résine par encapsulage.", "Sans objet.")
    assert pse.du_dossier([_piece(sans_objet)]) == (None, None)
    coupee = "Les candidats devront faire une proposition pour chacune des\nprestations supplémentaires imposées\nPSE 1 : Portail\n"
    assert pse.du_dossier([_piece(coupee)])[1]["excerpt"].startswith("Les candidats devront")


AU_CAHIER = "Les candidats doivent impérativement répondre à l'ensemble des prestations supplémentaires éventuelles (PSE) définies dans les C.C.T.P du lot."


def test_celles_que_le_reglement_laisse_au_cahier_du_lot_s_y_lisent():
    """« Votre offre doit les chiffrer », sans dire laquelle : « Option n°1 : Luminaires 600x600 » était au bas du cahier et du tableau de prix."""
    def dites(*cahiers, reglement=AU_CAHIER):
        champ, source = pse.du_dossier([_piece(reglement), *cahiers])
        assert source["document"] == "RC.pdf"
        return [(p["code"], p["nom"], p["lot"]) for p in champ["prestations"]]

    def cahier(texte, *lots, type_="cctp"):
        return SimpleNamespace(**{**vars(_piece(texte, type_, f"{type_}.pdf")), "related_lots": list(lots)})

    cctp = ("5 Descriptif des options ........ 20\n5.1 Option n°1 : Luminaires 60x60 ........ 20\n3.2 Luminaires\nVoir l'option n° 1 : dalles.\n"
            "5.1 Option n°1 : Luminaires 60x60\n\nEn option n° 1, il sera prévu le remplacement.\nPSE 2 – Détection de\nprésence dans les circulations\n")
    prix = cahier("OPTION N°1 : LUMINAIRES\nOPTION N°3 : BORNE\n", "10", type_="dpgf")
    lues = [("Option 1", "Luminaires 60x60", "lot10"), ("PSE 2", "Détection de présence dans les circulations", "lot10")]
    assert dites(cahier(cctp, "10")) == lues and dites(cahier(cctp, "10"), prix) == lues            # le tableau de prix redit les mêmes
    assert dites(prix) == [("Option 1", "LUMINAIRES", "lot10"), ("Option 3", "BORNE", "lot10")]
    assert dites(cahier(cctp, "all"))[0][2] is None and dites(cahier(cctp, "1", "2"))[0][2] is None
    assert dites(cahier("Option retenue : peinture mate.\n", "10")) == []
    sans_points = "PSE n° 01 : Remplacement du sas 10\n3 DESCRIPTION DES OUVRAGES 10\n3.1 PRÉPARATION 10\nPSE n° 01 : Remplacement du sas\n3 DESCRIPTION DES OUVRAGES\n"
    assert dites(cahier(sans_points, "3")) == [("PSE 1", "Remplacement du sas", "lot3")]
    assert ("Option 1", "Luminaires 60x60", "lot10") not in dites(cahier(cctp, "10"), reglement=PAR_LOT)      # le règlement les nomme lui-même
    commun = "PSE suivantes :\nPSE 1 - LOT 02 : Préau de la cour\nPSE 1 - LOT 05 : Préau de la cour\nPSE 2 – Lot n° 4 : Ravalement du pignon\nPSE 3 : Clôture\n"
    assert dites(cahier(commun, "all")) == [("PSE 1", "Préau de la cour", "lot2"), ("PSE 1", "Préau de la cour", "lot5"),
                                            ("PSE 2", "Ravalement du pignon", "lot4"), ("PSE 3", "Clôture", None)]         # le cahier commun dit le lot de chacune


def test_seul_le_reglement_compte_et_le_sommaire_n_est_pas_une_regle():
    assert pse.du_dossier([_piece(PAR_LOT, type_="cctp"), _piece(None), _piece("")]) == (None, None)
    assert pse.du_dossier([_piece("SOMMAIRE\n1-7. Prestations supplémentaires obligatoires pour le candidat ........ 4\n")]) == (None, None)
    assert pse.du_dossier([_piece(PAR_LOT, type_="pieces_reunies", nom="DCE.pdf")])[1]["document"] == "DCE.pdf"


def test_au_lot_ouvert_ses_prestations_et_celles_qui_ne_disent_pas_leur_lot():
    champ, source = pse.du_dossier([_piece(PAR_LOT)])
    dites = {"value": champ, "source": source}
    assert [p["nom"] for p in pse.du_lot(dites, "lot2")["value"]["prestations"]] == ["Arrosage pendant une année", "Clôture provisoire"]
    assert pse.du_lot(dites, "lot2")["value"]["ecartee"] is True and pse.du_lot(dites, "lot2")["source"] == source
    assert pse.du_lot(dites, None) == dites
    assert pse.du_lot(dites, "lot7") == {"value": None, "source": None}
    communes = {"value": {"prestations": [{"code": "PSE 1", "nom": None, "lot": None}], "ecartee": False}, "source": source}
    assert pse.du_lot(communes, "lot7") == communes
    sans_liste = {"value": {"prestations": [], "ecartee": True}, "source": source}
    assert pse.du_lot(sans_liste, "lot7") == sans_liste
    assert pse.du_lot(None, "lot1") is None and pse.du_lot({"value": None, "source": None}, "lot1") == {"value": None, "source": None}


def test_dans_les_champs_critiques_et_sa_page_se_cherche():
    champs = build_critical_fields({}, [], [_piece(PAR_LOT)])
    assert len(champs["prestations_supplementaires"]["value"]["prestations"]) == 4
    assert build_critical_fields({}, [], [_piece("Article 1 : objet.")])["prestations_supplementaires"] == {"value": None, "source": None}
    assert termes_du_fait("prestations_supplementaires", {}) and _REQUIS["prestations_supplementaires"]


def test_l_ecran_recoit_celles_du_lot_ouvert(client, db_session, test_user, test_org):
    db_session.add(Project(id="ao-pse", name="AO", organization_id=test_org.id, status="analyzed", selected_lot="lot1"))
    db_session.add(ProjectDocument(id="rc-pse", project_id="ao-pse", type="rc", file_name="RC.pdf", file_url="/x", extracted_text=PAR_LOT))
    db_session.commit()
    rep = client.get("/api/projects/ao-pse/critical-fields")
    assert rep.status_code == 200
    champ = rep.json()["fields"]["prestations_supplementaires"]
    assert [p["nom"] for p in champ["value"]["prestations"]] == ["Etanchéité du bassin Nord en cas de venue d'eau", "Reprise des bordures"]


@pytest.mark.parametrize("texte, dite", [
    ("Les engagements sont contractuels.\nLe mémoire technique et environnemental précise également les dispositions relatives aux PSE applicables au\n"
     "lot concerné.\nArticle 8", True),
    ("Les modalités d'exécution des prestations supplémentaires et leurs incidences sur les délais sont précisées dans le mémoire technique.", True),
    ("Le mémoire technique ne présente pas les PSE.", False),
    ("Pièces de l'offre :\n- la DPGF détaillée, PSE comprises ;\n- le mémoire technique ;\n- le calendrier détaillé.", False),
    ("Le prix est jugé avec les PSE. La valeur technique est jugée sur le mémoire détaillé.", False),
    ("- Ajouter un chapitre spécifique à chaque PSE dans le mémoire technique dans lequel le candidat détaillera les fiches techniques.", True),
    ("Le mémoire technique comprendra un chapitre propre à chacune des PSE.", True)])
def test_le_reglement_demande_d_en_parler_dans_le_memoire(texte, dite):
    assert bool(pse.dites_au_memoire(texte)) is dite


def test_les_noms_de_celles_du_lot():
    champ = {"value": {"prestations": [{"code": "PSE 10-1", "nom": "Enrobés drainants", "lot": "lot10"}, {"code": "PSE 2", "nom": None, "lot": None},
                                       {"code": "PSE 4-1", "nom": "Volets", "lot": "lot4"}], "ecartee": True}, "source": {}}
    assert pse.noms(champ, "lot10") == ["PSE 10-1 : Enrobés drainants", "PSE 2"]
    champ["value"]["prestations"].pop(1)
    assert pse.noms(champ, "lot3") is None and pse.noms(None, "lot3") == [] == pse.noms({"value": None}, "lot3")


def test_un_tres_long_reglement_se_lit_vite():
    for motif in ("prestations supplémentaires ", "le candidat doit la PSE 1 ", "PSE 1 : a\n", "il doit la PSE 1\n", "PSE " * 30 + "\n"):
        debut = time.perf_counter()
        pse.du_dossier([_piece(motif * (400_000 // len(motif)))])
        pse.dites_au_memoire(("mémoire précise " + motif) * (400_000 // (len(motif) + 16)))
        assert time.perf_counter() - debut < 5, motif


# Des prestations sans numéro à elles : un article de chaque lot les réunit, un titre ou une phrase en porte une.
def _page(lot, texte):
    return f"CCTP TCE\nLOT {lot} {'GROS ŒUVRE' if lot == 2 else 'MENUISERIES' if lot == 3 else 'PLOMBERIE'}\n{texte}\n30/11/2026"


CAHIER_TCE = PAGE.join([
    "CCTP TCE\nSOMMAIRE\n2.6 PRESTATIONS SUPPLEMENTAIRES EVENTUELLES ........ 12\n2.6.1 CAROTTAGES ........ 12\n3.4 PRESTATIONS SUPPLEMENTAIRES EVENTUELLES ........ 20",
    _page(2, "2.5 ENDUITS\nEnduit au mortier.\n2.6 PRESTATIONS SUPPLEMENTAIRES EVENTUELLES (PSE)\n2.6.1 CAROTTAGES\nPercements au diamètre 110.\n5 couches croisées.\n"
             "2.6.1.1 Évacuation\n2.6.2 ISOLATION SOUS PLANCHER\nLaine de 100 mm."),
    _page(2, "2.7 NETTOYAGE\n2.7.1 BENNES"),
    _page(3, "3.4 - Prestations supplémentaires éventuelles :\n3.4.1 – Portes palières\nBlocs-portes.\nEn PSE, l'entrepreneur devra la fourniture de seuils.\n4.1 DIVERS"),
    _page(3, "3.9 VITRAGES\nDouble vitrage."),
    _page(4, "4.12.13. PSE : Contrôle d'accès des locaux vélos\nLecteur de badges."),
    _page(4, "4.13 APPAREILS\nEn P.S.E., l'entrepreneur du présent lot devra la\nfourniture et la pose de douches 90x90. Modèle au choix."),
    _page(4, "4.14 ROBINETS\nL'entreprise proposera en PSE une robinetterie à détection."),
])


def _au_cahier(texte, *lots):
    cahier = SimpleNamespace(**{**vars(_piece(texte, "cctp", "CCTP.pdf")), "related_lots": list(lots)})
    return [(p["lot"], p["code"], p["nom"]) for p in pse.du_dossier([_piece(AU_CAHIER), cahier])[0]["prestations"]]


def test_celles_qu_un_article_du_cahier_reunit_sont_nommees_une_par_une():
    """Vu sur un vrai cahier de treize lots : elles étaient à chiffrer « sous peine de rejet », et l'écran ne pouvait pas dire lesquelles."""
    assert _au_cahier(CAHIER_TCE, "all") == [
        ("lot2", "PSE 2.6.1", "CAROTTAGES"), ("lot2", "PSE 2.6.2", "ISOLATION SOUS PLANCHER"), ("lot3", "PSE 3.4.1", "Portes palières"),
        ("lot4", "PSE 4.12.13", "Contrôle d'accès des locaux vélos")]
    sans_titre = CAHIER_TCE.replace("PSE : Contrôle", "Contrôle")
    assert _au_cahier(sans_titre, "all")[-2:] == [("lot4", "PSE", "Fourniture et la pose de douches 90x90"), ("lot4", "PSE", "Robinetterie à détection")]


def test_le_sommaire_et_les_autres_pieces_n_en_donnent_pas():
    """Le titre du sommaire compterait pour un second article, et un cahier commun n'en nommerait plus aucune ; un rapport n'est pas un cahier."""
    article = "6.6 PSE : Plinthes en bois\nHêtre verni.\n7.1 NETTOYAGE\n"
    sommaire = "6.6 PSE : Plinthes en bois ........ 12\n7.1 NETTOYAGE ........ 13\n"
    assert _au_cahier(sommaire + article, "all") == [(None, "PSE 6.6", "Plinthes en bois")]
    rapport = SimpleNamespace(**{**vars(_piece(article, "autre", "Rapport.pdf")), "related_lots": ["6"]})
    assert pse.du_dossier([_piece(AU_CAHIER), rapport])[0]["prestations"] == []


def test_sans_page_qui_dise_son_lot_seul_un_cahier_d_un_lot_ou_une_prestation_unique_se_lit():
    article = "6.6 PRESTATIONS SUPPLEMENTAIRES EVENTUELLES\n6.6.1 PLINTHES BOIS\n6.6.2 PORTE PALIERE\n7.1 NETTOYAGE\n7.1.1 BENNES\n"
    autre = article.replace("6.", "8.").replace("PLINTHES BOIS", "FAIENCES")
    assert _au_cahier(article, "6") == [("lot6", "PSE 6.6.1", "PLINTHES BOIS"), ("lot6", "PSE 6.6.2", "PORTE PALIERE")]
    assert _au_cahier(article.replace("SUPPLEMENTAIRES", "SUPPLEMANTAIRE"), "6") == _au_cahier(article, "6")              # écrit ainsi dans un vrai cahier
    assert [lot for lot, *_ in _au_cahier(article, "all")] == [None, None]
    assert _au_cahier(article + autre, "all") == []                                 # celles de quel lot ?
    assert _au_cahier("6.6 PRESTATIONS SUPPLEMENTAIRES EVENTUELLES\nSans objet.\n7.1 NETTOYAGE\n7.1.1 BENNES\n", "6") == []
    assert _au_cahier("6.6 Prestations supplémentaires éventuelles décrites au règlement\n6.6.1 BENNES\n", "6") == []


# Une solution de base, et une variante que l'acheteur demande en plus à tous.
EXIGEES = (
    "2.3 - Variantes\n2.3.1 - Variantes à l'initiative du candidat\nLes variantes sont autorisées.\n2.3.2 - Variantes exigées\nLes candidats ont l'obligation de répondre à la "
    "solution de base et devront faire une proposition pour chacune des variantes exigées mentionnées dans le cadre de prix.\nL'absence de ces prestations dans l'offre du "
    "candidat rendra cette dernière irrégulière et imposera son rejet.\nSolution de base : bardage en acier\nVariante exigée : bardage en bois du\npays\n"
    "2.4 - Délai de validité\n120 jours.\n")


def _exigees(texte, type_="rc"):
    champ = pse.variantes_exigees([_piece(texte, type_)])[0]
    return champ and [(p["lot"], p["code"], p["nom"]) for p in champ["prestations"]]


def test_une_variante_exigee_se_dit_comme_une_prestation_imposee():
    """Vu sur un vrai règlement : l'écran ne disait que « Les variantes sont autorisées », et l'offre sans la variante exigée est rejetée."""
    champ, source = pse.variantes_exigees([_piece(EXIGEES)])
    assert champ == {"prestations": [{"code": "Variante exigée", "nom": "Bardage en bois du pays", "lot": None}], "ecartee": True}
    assert source["excerpt"].startswith("Les candidats ont l'obligation de répondre à la solution de base et devront")
    assert pse.du_dossier([_piece(EXIGEES)]) == (None, None)
    assert build_critical_fields({}, [], [_piece(EXIGEES)])["variantes_exigees"]["value"] == champ
    assert termes_du_fait("variantes_exigees", champ) and "variante" in _REQUIS["variantes_exigees"]


def test_chaque_variante_exigee_garde_son_lot_et_son_numero():
    texte = ("3.2 Variantes imposées\nLe candidat doit chiffrer les variantes imposées suivantes :\nLot 1 : Façades\n- Variante imposée n°1 : enduit à la chaux\n"
             "- Variante n° 2 – bardage bois\nLot 2 : Serrurerie\nVariante n°1 : portail motorisé\n3.3 Visite\nVariante : une autre\n")
    assert _exigees(texte) == [("lot1", "Variante 1", "Enduit à la chaux"), ("lot1", "Variante 2", "Bardage bois"), ("lot2", "Variante 1", "Portail motorisé")]


@pytest.mark.parametrize("texte", [
    "2.3 Variantes exigées\nSans objet.\n", "Variantes exigées dans l'offre : sans objet.", "Le marché ne comporte pas de variantes obligatoires.", "L'acheteur n'exige aucune variante. Le candidat doit chiffrer la base.",
    "Les variantes exigées figurent au cadre de prix.", "Les variantes sont autorisées. Le candidat doit chiffrer la solution de base.",
    "2.3 Variantes obligatoires : néant\nLe candidat doit remettre un mémoire technique.\n"])
def test_sans_variante_exigee_rien_n_est_dit(texte):
    assert _exigees(texte) is None


def test_l_ecran_ne_recoit_que_les_variantes_exigees_du_lot_ouvert(db_session, test_org):
    from routers.analysis import _champs_critiques_lus
    texte = "Le candidat doit chiffrer les variantes imposées suivantes :\nLot 1 : Façades\nVariante n°1 : enduit à la chaux\nLot 2 : Serrurerie\nVariante n°1 : portail motorisé\n"
    projet = Project(id="ao-variantes", organization_id=test_org.id, name="AO", selected_lot="lot2", lots_detectes=[{"id": "lot1", "nom": "Lot 1"}, {"id": "lot2", "nom": "Lot 2"}])
    db_session.add(projet)
    db_session.add(ProjectDocument(id="rc-variantes", project_id=projet.id, type="rc", file_url="x", file_name="RC.pdf", extracted_text=texte))
    db_session.commit()
    lues = _champs_critiques_lus(db_session, projet)["variantes_exigees"]["value"]["prestations"]
    assert [p["nom"] for p in lues] == ["Portail motorisé"]


def test_dans_un_tableau_le_libelle_sans_la_colonne_qui_le_decrit():
    texte = ("2.5 Prestations supplémentaires\nLes candidats ont l'obligation de chiffrer les prestations supplémentaires suivantes :\nLot(s)\tCode\tLibellé\tDescription\n"
             "01\tPSE1-1\tCour – en pavés drainants\tDomaine privé : réalisation des zones privatives\n01\tPSE1-2\tMuret\tRéalisation des murets en rive\n02\tPSE2-1\tPortail motorisé\n")
    champ, _ = pse.du_dossier([_piece(texte)])
    assert [(p["lot"], p["code"], p["nom"]) for p in champ["prestations"]] == [
        ("lot1", "PSE 1-1", "Cour – en pavés drainants"), ("lot1", "PSE 1-2", "Muret"), ("lot2", "PSE 2-1", "Portail motorisé")]


# Des options listées sans être imposées : le titre dit « obligatoires », la phrase d'après dit que l'offre vaut sans elles.
OPTIONS = ("3.2 Options obligatoires (PSE)\nDes options sont prévues :\n1. Lot 4 : Volets roulants\n2. Lot 6 : Bancs du vestiaire\n3. Lot n°06 – Miroirs\n"
           "Les options retenues le seront à l’attribution. L’absence de réponse d’un\ncandidat à l’option n’invalide pas son offre.\n3.3 Variantes\n")


def test_les_options_listees_sans_etre_imposees_se_disent_avec_leur_lot():
    champs = build_critical_fields({}, [], [_piece(OPTIONS)], "lot6")
    assert champs["prestations_supplementaires"]["value"] is None
    du_lot = pse.du_lot(champs["options"], "lot6")
    assert du_lot["value"] == {"ecartee": False, "libres": True, "prestations": [
        {"code": "Option 2", "nom": "Bancs du vestiaire", "lot": "lot6"}, {"code": "Option 3", "nom": "Miroirs", "lot": "lot6"}]}
    assert du_lot["source"]["excerpt"].startswith("Des options sont prévues : 1. Lot 4 : Volets roulants 2. Lot 6")
    assert pse.du_lot(champs["options"], "lot5")["value"] is None
    assert _REQUIS["options"] and termes_du_fait("options", du_lot["value"])


# Des options citées dans la liste des pièces de chaque lot, à chiffrer à part : rien ne les disait avant de remplir le tableau de prix.
A_PART = ("4. CONTENU DE L'OFFRE\n4.1 Pièces administratives\n- DC1 signé ;\n4.2 Pièces techniques – Lot 1 : Voirie\n- Mémoire technique ;\n"
          "- Descriptif et chiffrage distinct des options : béton désactivé, enrobé de synthèse\net parking Nord (grave, enrobé).\n"
          "4.3 Pièces techniques – Lot 2 : Éclairage\n- Fiches techniques.\n4.4 Pièces techniques – Lot 3 : Jeux\n"
          "- Chiffrage séparé de l’option Zone 4 (balançoire, portique).\n4.5 Pièces financières (par lot)\n- Devis, options chiffrées à part ;\n")


@pytest.mark.parametrize("lot, noms, source", [
    ("lot1", ["Béton désactivé", "Enrobé de synthèse", "Parking Nord (grave, enrobé)"], "Descriptif et chiffrage distinct des options : béton désactivé"),
    ("lot3", ["Zone 4 (balançoire, portique)"], "Chiffrage séparé de l’option Zone 4"),
])
def test_les_options_a_chiffrer_a_part_se_disent_au_lot_dont_la_liste_les_demande(lot, noms, source):
    options = build_critical_fields({}, [], [_piece(A_PART)], lot)["options"]
    du_lot = pse.du_lot(options, lot)
    assert [(p["code"], p["nom"], p["lot"]) for p in du_lot["value"]["prestations"]] == [("Option", nom, lot) for nom in noms]
    assert du_lot["value"]["libres"] is False and du_lot["source"]["excerpt"].startswith(source)
    assert pse.du_lot(options, "lot2")["value"] is None


@pytest.mark.parametrize("phrase, nom, lot", [
    ("4.2 Pièces de l'offre\n- Chiffrage à part des options : portail.", "Portail", None),
    ("4.2 Lots 1 et 2\n- Chiffrage distinct de l'option portail.", "Portail", None),
    ("- Chiffrage distinct des options : reconduction pour un an.", None, None), ("- Chiffrage distinct des options.", None, None),
    ("- Chiffrage des options : voir le cadre.", None, None),
])
def test_une_option_a_part_sans_lot_vaut_pour_tous_et_le_reste_ne_dit_rien(phrase, nom, lot):
    champ, _ = pse.options_prevues([_piece(phrase)], "lot1")
    assert (champ and champ["prestations"]) == (nom and [{"code": "Option", "nom": nom, "lot": lot}])


def test_une_option_numerotee_sans_lot_vaut_pour_tous_et_le_silence_du_reglement_n_est_pas_un_accord():
    champ, _ = pse.options_prevues([_piece("Les options suivantes sont demandées :\n- Option n° 1 : Portail\n- Option n°2 – Clôture\n\nArticle 4")])
    assert champ == {"ecartee": False, "libres": False, "prestations": [{"code": "Option 1", "nom": "Portail", "lot": None}, {"code": "Option 2", "nom": "Clôture", "lot": None}]}


@pytest.mark.parametrize("texte", [
    "Des options sont prévues :\nOption n° 1 : reconduction du marché pour un an\n",
    "Des options sont prévues :\nle recours à des marchés similaires\n",
    "L'option retenue pour le calcul de l'avance est l'option B du CCAG.\n",
    "Des options sont prévues : voir le CCTP.\nLot 6 : Menuiseries\n",
])
def test_ce_qui_n_est_pas_une_option_a_chiffrer_ne_se_dit_pas(texte):
    assert pse.options_prevues([_piece(texte)]) == (None, None)


LISTE_DES_PSE = """Tous les lots ne comportent qu'une tranche ferme et peuvent comprendre des prestations supplémentaires éventuelles
(PSE) :
Liste des PSE :
- PSE 1 : Lot 12 : Vernissage de l'ensemble des éléments
bois de la cabine
- PSE 2 : Lot 13 : Fourniture de rehausseurs
Chacun des lots fera l'objet d'un marché séparé.
La durée des travaux est de trois mois.
L'offre est établie en euros.
PSE 3 : voir le planning de la maîtrise d'œuvre
"""
CAHIER_QUI_LES_IMPOSE = "0.2.6 PRESTATIONS SUPPLEMENTAIRES EVENTUELLES (PSE)\nLes prestations supplémentaires éventuelles (PSE) doivent obligatoirement être chiffrées sous peine de nullité des offres.\n"
NOMMEES = [{"code": "PSE 1", "nom": "Vernissage de l'ensemble des éléments bois de la cabine", "lot": "lot12"}, {"code": "PSE 2", "nom": "Fourniture de rehausseurs", "lot": "lot13"}]


@pytest.mark.parametrize("type_", ["cctp", "ccap"])
def test_le_reglement_les_liste_et_le_cahier_commun_les_impose(type_):
    """« sous peine de nullité des offres », à la page 9 du cahier commun : le peintre ne voyait pas qu'il doit chiffrer la PSE 1."""
    rc, cahier = _piece(LISTE_DES_PSE), _piece(CAHIER_QUI_LES_IMPOSE, type_, "Cahier.pdf")
    valeur, source = pse.du_dossier([rc, cahier])
    assert valeur == {"prestations": NOMMEES, "ecartee": True}
    assert source["document"] == "Cahier.pdf" and source["excerpt"].endswith("sous peine de nullité des offres.")
    # sans personne pour les imposer, elles se disent quand même : à chiffrer à part
    for pieces in ([rc], [rc, _piece("Les prestations supplémentaires (PSE) ne sont pas obligatoires pour les candidats.", type_, "Cahier.pdf")]):
        assert pse.du_dossier(pieces) == (None, None)
        libres, dite = pse.options_prevues(pieces)
        assert libres == {"prestations": NOMMEES, "ecartee": False, "libres": False}
        assert dite["excerpt"].startswith("Liste des PSE : - PSE 1") and dite["excerpt"].endswith("rehausseurs")
    assert pse.du_dossier([_piece("Aucune liste."), cahier]) == (None, None)        # le cahier seul ne nomme rien


def _cahier(nom, lots, texte):
    return SimpleNamespace(type="cctp", file_name=nom, extracted_text=texte, uploaded_at=None, id=nom, related_lots=lots)


def test_des_pse_au_sigle_de_leur_lot_dans_son_cahier():
    """« PSE VRD1 », « PSE GRO2 » : chaque lot numérote les siennes ; un lot qui n'en a pas ne doit en chiffrer aucune."""
    commun = ("Les PSE (prestations supplémentaires éventuelles) sont obligatoirement à chiffrer dans l'offre, dans le cas contraire celle ci sera \n"
              "considérée comme \"irrégulière\".\n")
    vrd = ("PRESTATIONS SUPPLEMENTAIRES EVENTUELLES - OPTIONS ............................ 27\nPSE VRD1 : Plus-value cheminement en béton désactivé ............ 27\n"
           "PSE VRD2 : Extraction et évacuation de la cuve enterrée (actuellement inertée au \nmortier de fosse) ............................ 27\n\n"
           "PRESTATIONS SUPPLEMENTAIRES EVENTUELLES - OPTIONS\nPSE VRD1 : Plus-value cheminement en béton désactivé en remplacement de l'enrobé \ncoloré\n1 Suppression : Voirie en enrobé\n"
           "PSE VRD2 : Extraction et évacuation de la cuve enterrée\n1 Désaffection\n")
    gros_oeuvre = "PSE GRO2 : Dépose de la couverture et de la charpente de toiture\"\n1 Dépose de la couverture\n"
    pieces = [_piece("2) Prestations supplémentaires éventuelles (options) :\nLes entreprises soumissionnaires doivent répondre obligatoirement aux options prévues au CCTP.\n3) Variante :\n"),
              _cahier("CCTP lot 01.pdf", ["1"], vrd), _cahier("CCTP lot 02.pdf", ["2"], gros_oeuvre), _cahier("CCTP lot 14.pdf", ["14"], "Ventilation simple flux.\n")]
    champ, source = pse.du_dossier(pieces)
    dit = {"value": champ, "source": source}
    assert pse.noms(dit, "lot1") == ["PSE VRD1 : Plus-value cheminement en béton désactivé en remplacement de l'enrobé coloré",
                                     "PSE VRD2 : Extraction et évacuation de la cuve enterrée"]
    assert pse.noms(dit, "lot2") == ["PSE GRO2 : Dépose de la couverture et de la charpente de toiture"]
    assert pse.noms(dit, "lot14") is None
    assert (champ["ecartee"], source["document"]) == (False, "RC.pdf")
    champ, source = pse.du_dossier([*pieces, _cahier("Prescriptions communes.pdf", ["all"], commun)])
    assert (champ["ecartee"], source["document"]) == (True, "Prescriptions communes.pdf") and "irrégulière" in source["excerpt"]
    champ, source = pse.du_dossier([*pieces, _cahier("CCTP lot 03.pdf", ["3"], commun)])          # ce que dit le cahier d'un lot ne vaut pas pour les autres
    assert (champ["ecartee"], source["document"]) == (False, "RC.pdf")
