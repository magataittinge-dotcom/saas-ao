"""La forme du marché (`services/forme_marche.py`) : accord-cadre à bons de commande, tranches. Textes inventés."""
import time
from types import SimpleNamespace

import pytest

from models.project import TYPE_AE
from services import forme_marche
from services.critical_fields import build_critical_fields

ENTRETIEN = (
    "SOMMAIRE\n1.2 Forme : accord-cadre à bons de commande .......... 4\n\n"
    "1.2 - Forme du marché\nLe maître d'ouvrage a décidé de recourir à un accord-cadre exécuté par l'émission de bons de commande.\n"
    "Les présents accords–cadres ne font l'objet d'aucun minimum mais d'un maximum pour chaque lot à\nsavoir :\nPage : 4 / 15\n"
    "LOT 1: COURANT FORT 400 000 € HT\nLOT 2: PLOMBERIE 85 000,50 € HT\n"
    "2.1 - Durée du marché\nChaque lot donnera lieu à un accord-cadre conclu pour une période d'un an à compter de sa date de prise d'effet\n"
    "et reconductible annuellement trois (3) fois sans que sa durée totale n'excède quatre (4) ans. Une avance est accordée au-dessus de 50 000 euros HT.\n")


def _piece(texte, type_="rc", nom="RC.pdf"):
    return SimpleNamespace(type=type_, file_name=nom, extracted_text=texte, uploaded_at=None, id=nom)


def _lu(texte):
    return forme_marche.du_dossier([_piece(texte)])[0]


def test_un_accord_cadre_dit_sa_duree_ses_reconductions_et_le_maximum_de_chaque_lot():
    lu, source = forme_marche.du_dossier([_piece(ENTRETIEN)])
    assert lu == {"forme": "bons_de_commande", "duree": "1 an", "reconductible": True, "reconductions": 3, "duree_totale": "4 ans",
                  "maximums": {"lot1": "400 000 € HT", "lot2": "85 000,50 € HT"}, "sans_minimum": True, "minimum": None}
    assert source["document"] == "RC.pdf"
    assert source["excerpt"].startswith("Chaque lot donnera lieu à un accord-cadre conclu pour une période d'un an") and "quatre (4) ans" in source["excerpt"]


@pytest.mark.parametrize("texte, attendu", [
    ("L'accord-cadre à bons de commande est conclu pour une durée de 48 mois. Montant maximum annuel : 1 200 000,00 € HT.",
     {"duree": "48 mois", "reconductible": False, "maximum": "1 200 000 € HT par an", "sans_minimum": False}),
    ("Marché à bons de commande, minimum de 20 000 € HT et maximum de 90 000 € HT.", {"minimum": "20 000 € HT", "maximum": "90 000 € HT"}),
    # « durée maximale de reconduction » n'est pas la durée totale, et rien ne dit combien de fois
    ("L'accord-cadre s'exécute par bons de commande. Il est conclu pour une période initiale de 12 mois et reconduit tacitement par périodes "
     "successives d'un an, pour une durée maximale de reconduction de 3 ans.",
     {"duree": "12 mois", "reconductible": True, "reconductions": None, "duree_totale": None}),
    ("Accord-cadre à bons de commande. Durée : 1 an. Nombre de reconductions : 2. Durée totale : 3 ans.", {"duree": "1 an", "reconductions": 2}),
    ("L'accord-cadre donne lieu à la conclusion de marchés subséquents.", {"forme": "marches_subsequents", "duree": None}),
    ("Type de contrat  Accord-cadre à marchés subséquents\nStructure   2 lots\n  Durée      36 Mois\nVariation des prix   révisables", {"duree": "36 mois", "reconductible": False}),
    ("Accord-cadre à marchés subséquents. La durée de validité de l'accord-cadre est de trois (3) ans à compter de sa notification.", {"duree": "3 ans", "reconductible": False}),
    ("Accord-cadre à marchés subséquents. La durée de validité des offres est de 4 mois. La durée du marché subséquent est de 2 mois.", {"duree": None}),
    # ce que peuvent devenir les marchés à venir n'est pas la forme de celui-ci
    ("Un accord-cadre à marchés subséquents. Ils pourront prendre la forme d'un accord-cadre à bons de commande. L'avance se calcule sur le montant minimum en cas de "
     "marché subséquent à bons de commande.", {"forme": "marches_subsequents"}),
    ("Accord-cadre à marchés subséquents. En cas d'absence de réponse non justifiée aux marchés subséquents, le titulaire encourt une pénalité de 250 €.\n",
     {"penalite_sans_reponse": "250 €"}),
    ("Accord-cadre à marchés subséquents. En cas d'absence de réponse à un ordre de service, pénalité de 250 € par jour de retard.", {"penalite_sans_reponse": None}),
    ("Accord-cadre à bons de commande. En cas d'absence de réponse au devis, une pénalité de 250 € est due.", {"penalite_sans_reponse": None}),
    # Pays d'Iroise : le jour où il finit, et chaque montant à son propre mot
    ("L'accord-cadre à bons de commande commencera à sa notification. Quelle que soit la date de commencement, il se terminera le 31 décembre 2027. "
     "Il est reconductible trois fois pour une année.\nLes montants minimum et maximum sont les suivants :\n- Montant minimum annuel : 25 000 € HT\n"
     "- Montant maximum annuel : 35 000 € HT\n- Montant minimum total : 100 000 € HT\n- Montant maximum total : 140 000 € HT",
     {"duree": "jusqu’au 31 décembre 2027", "reconductible": True, "reconductions": 3, "duree_totale": None, "minimum": "25 000 € HT par an",
      "maximum": "35 000 € HT par an"}),
    ("Accord-cadre à bons de commande. Les montants minimum et maximum sont les suivants :\n- Montant maximum : 35 000 € HT\n- Montant minimum : 25 000 € HT",
     {"minimum": "25 000 € HT", "maximum": "35 000 € HT"}),
    # la case d'un tableau récapitulatif, puis deux en-têtes au-dessus de deux montants
    ("Type de contrat Accord-cadre à bons de commande avec un montant minimum et \nun montant maximum annuels\nDurée \n3 ans renouvelable 1 fois pour 1 an pour une durée totale de 4 ans\n"
     "Le montant pour la période initiale est défini comme suit : \nMontant minimum HT sur 3 ans Montant maximum \nHT sur 3 ans \n50 000.00 € 500 000,00 € \n"
     "Le montant pour la période de reconduction est défini comme suit : \nMontant minimum HT sur 1 an Montant maximum \nHT sur 1 an \n17 000.00 € 200 000,00 €",
     {"duree": "3 ans", "reconductible": True, "reconductions": 1, "duree_totale": "4 ans", "minimum": "50 000 € HT sur 3 ans", "maximum": "500 000 € HT sur 3 ans"}),
    ("Accord-cadre à bons de commande. Montant minimum HT sur 1 an | Montant maximum sur 24 mois\n17 000,50 € | 200 000 €", {"minimum": "17 000,50 € HT par an", "maximum": "200 000 € sur 24 mois"}),
    ("Accord-cadre à bons de commande. Une avance est versée lorsque le montant minimum de l'accord-cadre est supérieur à 50 000 € HT.", {"minimum": None, "sans_minimum": False}),
    ("Accord-cadre à bons de commande, reconductible une fois. Il prend fin au 30/06/2027.", {"duree": "jusqu’au 30/06/2027", "reconductions": 1}),
])
def test_les_facons_de_l_ecrire(texte, attendu):
    lu = _lu(texte)
    assert {k: lu.get(k) for k in attendu} == attendu


@pytest.mark.parametrize("texte", [
    "4.3 Montants (accord-cadre à bons de\ncommande)\nSans objet.",
    "4.3 INDICATION DES QUANTITES ACCORD-CADRE A BONS DE COMMANDE 16",
    "Le marché n'est pas un accord-cadre à bons de commande.",
    "Le montant des pénalités ne peut excéder 10 % du montant total hors taxes du marché, de la tranche considérée ou du bon de commande.",
    "La plateforme suit la facturation des travaux, des honoraires, des services ou des marchés à bons de commande.",
    "Les pénalités s'appliquent aux montants fermes du marché (tranches fermes, périodes reconduites, bons de commande notifiés).",
    "TYPE DE MARCHE\nLe présent marché constitue un marché ordinaire.\nLe terme de marché vaut pour les accords-cadres à bons de commande.",
    "Forme du contrat\nMarché ordinaire\nL'accord-cadre à bons de commande est défini à l'article R. 2162-13.",
    "Il s'agit d'un marché simple à prix global. Facturation : le marché, puis les bons de commande.",
    "Le présent marché de travaux est conclu pour une durée de 6 mois.",
    "3-2 Tranches conditionnelles\nSans objet.", "Les travaux ne comportent qu'une tranche.", "",
])
def test_un_marche_ordinaire_ne_dit_rien(texte):
    assert forme_marche.du_dossier([_piece(texte)]) == (None, None)


def test_deux_montants_sur_la_ligne_d_un_lot_ne_donnent_pas_son_maximum():
    """Un minimum et un maximum, dans un ordre qu'aucun mot ne dit."""
    lu = _lu("Accord-cadre à bons de commande, avec un minimum et un maximum par lot :\nLot 1 Peinture 10 000 € HT 90 000 € HT\nLot 2 Sols 5 000 € HT 40 000 € HT\n")
    assert "maximums" not in lu and "maximum" not in lu


def test_le_reglement_dit_un_marche_ordinaire_le_ccap_ne_le_contredit_plus():
    cite = _piece("Chaque accord-cadre à bons de commande de l'établissement suit ces clauses.", "ccap", "CCAP.pdf")
    assert forme_marche.du_dossier([cite])[0]["forme"] == "bons_de_commande"
    assert forme_marche.du_dossier([_piece("Le présent marché constitue un marché ordinaire."), cite]) == (None, None)
    assert forme_marche.pour_la_redaction([_piece("Le présent marché constitue un marché ordinaire."), cite]) == ""


@pytest.mark.parametrize("texte", [
    "Forme du marché : ☐ Marché ordinaire ☒ Accord-cadre à bons de commande.",
    "Le marché n'est pas un marché ordinaire. L'accord-cadre à bons de commande dure un an.",
    "Le contrat est un marché ordinaire ou un accord-cadre à bons de commande, selon le lot.",
])
def test_une_case_a_cocher_ou_un_choix_ne_disent_pas_un_marche_ordinaire(texte):
    assert _lu(texte)["forme"] == "bons_de_commande"


def test_un_marche_ordinaire_garde_ses_tranches():
    assert _lu("Il s'agit d'un marché ordinaire. Il comporte une tranche ferme et deux tranches optionnelles.") == {"forme": "tranches", "optionnelles": 2}


TABLEAU = ("Les travaux comportent les tranches optionnelles sur les lots suivants :\nNuméro de la tranche\noptionnelle\nLots\nconcernés Intitulé\n"
           "Tranche optionnelle 1 Lots 4 et 5\nReprise de la façade\nTranche optionnelle n° 2 | Lot 4, 5 et 12\nReprise complète")


@pytest.mark.parametrize("texte, lot, attendu", [
    (TABLEAU, "lot5", {"forme": "tranches", "optionnelles": 2}), (TABLEAU, "lot12", {"forme": "tranches", "optionnelles": 1}),
    (TABLEAU, "lot5a", {"forme": "tranches", "optionnelles": 2}),
    (TABLEAU, "lot6", None),                                                              # les autres lots n'en ont pas
    (TABLEAU, None, {"forme": "tranches", "optionnelles": None}), (TABLEAU, "all", {"forme": "tranches", "optionnelles": None}),
    ("Le marché comporte une tranche ferme et 2 tranches optionnelles.\n" + TABLEAU, "lot12", {"forme": "tranches", "optionnelles": 1}),
    ("Une tranche optionnelle technique, déclinée en tranches optionnelles sur 3 lots (n°3, 4 et 9), a pour objectif la salle de soins.", "lot9",
     {"forme": "tranches", "optionnelles": None}),
    ("Une tranche optionnelle technique, déclinée en tranches optionnelles sur 3 lots (n°3, 4 et 9), a pour objectif la salle de soins.", "lot5", None),
    (TABLEAU + "\nTranche optionnelle 3 : les abords.", "lot6", None),                     # de quel lot ? rien n'est dit
    ("Il comporte une tranche ferme et 3 tranches optionnelles.\n" + TABLEAU + "\nTranche optionnelle 3 : les abords.", "lot6",
     {"forme": "tranches", "optionnelles": 3}),
    ("Tranche optionnelle 1 lots 4 et 5a : façade.", "lot4", {"forme": "tranches", "optionnelles": 1}),
])
def test_les_tranches_de_chaque_lot(texte, lot, attendu):
    champ = dict(zip(("value", "source"), forme_marche.du_dossier([_piece(texte)])))
    lu = forme_marche.du_lot(champ, lot)
    assert lu["value"] == attendu and bool(lu["source"]) == bool(attendu)


def test_la_redaction_ne_parle_de_tranches_qu_aux_lots_qui_en_ont():
    pieces = [_piece(TABLEAU)]
    assert "une tranche ferme et 2 tranches optionnelles" in forme_marche.pour_la_redaction(pieces, "lot4")
    assert forme_marche.pour_la_redaction(pieces, "lot6") == "" and "des tranches optionnelles" in forme_marche.pour_la_redaction(pieces)


def test_les_tranches():
    lu, source = forme_marche.du_dossier([_piece("2-4-2-Tranches\nL'opération se décompose en une tranche ferme et 3 tranches optionnelles :\n- Tranche ferme : salle 101")])
    assert lu == {"forme": "tranches", "optionnelles": 3}
    assert source["excerpt"] == "L'opération se décompose en une tranche ferme et 3 tranches optionnelles :"
    assert _lu("Le présent marché de travaux comporte les deux (2) tranches optionnelles suivantes :\n• TO1 : le laboratoire ;") == {"forme": "tranches", "optionnelles": 2}
    assert _lu("Le marché ne comporte pas de tranches optionnelles. Les 2 tranches optionnelles d'un autre marché.") is None


@pytest.mark.parametrize("suite, extrait", [
    ("pour une durée totale de 4 ans \n" + "Délais d'exécution précisés dans les bons de commande adressés à \nl'entreprise pour chaque opération \n" * 4, "3 ans renouvelable 1 fois pour 1 an"),
    ("Variation des prix\nArticle 7.2 du CCAP\nPrix révisables\n", "Accord-cadre à bons de commande Durée 3 ans renouvelable 1 fois pour 1 an Variation des prix Article 7.2 du CCAP Prix révisables"),
])
def test_la_source_d_une_case_est_sa_ligne(suite, extrait):
    """Un tableau récapitulatif n'a pas de points : la phrase courait jusqu'au dernier article cité plus bas, et perdait la durée en route."""
    lu, source = forme_marche.du_dossier([_piece(f"Accord-cadre à bons de commande\nDurée\n3 ans renouvelable 1 fois pour 1 an\n{suite}")])
    assert (lu["duree"], source["excerpt"]) == ("3 ans", extrait)


def test_le_reglement_d_abord_et_jamais_le_formulaire_national():
    ccap = _piece("Le marché à bons de commande est conclu pour une durée de 2 ans.", "ccap", "CCAP.pdf")
    ae = _piece("Acte d'engagement : pour conclure un marché ou un accord-cadre à bons de commande.", TYPE_AE, "ATTRI1.pdf")
    assert forme_marche.du_dossier([ae]) == (None, None)
    assert forme_marche.du_dossier([ccap, ae, _piece("Travaux en lots.")])[1]["document"] == "CCAP.pdf"
    assert forme_marche.du_dossier([ccap, _piece(ENTRETIEN)])[1]["document"] == "RC.pdf"


PEINTURE = ("Durée maximale de l’accord-cadre : quatre ans, reconductions comprises.\n\n3.3 Forme du marché\nL’accord-cadre est multi-attributaire et "
            "s’exécute par la conclusion de marchés subséquents. Il est conclu sans minimum et avec un maximum de 900 000 € HT sur sa durée totale, "
            "reconductions comprises, pour l’ensemble des titulaires.\nL’accord-cadre est conclu pour une période initiale de douze mois à compter de "
            "sa notification. Il est reconductible tacitement trois fois pour douze mois.\n")


def test_la_duree_maximale_n_est_pas_la_periode_ferme():
    lu = _lu(PEINTURE + "L’accord-cadre est attribué à trois opérateurs économiques au maximum, sous réserve d’un nombre suffisant de candidats.")
    assert (lu["duree"], lu["reconductions"], lu["duree_totale"]) == ("12 mois", 3, "4 ans")
    assert (lu["plusieurs"], lu["titulaires"], lu["maximum"]) == (True, 3, "900 000 € HT")
    assert "12 mois reconductible 3 fois (4 ans au plus)" in forme_marche.pour_la_redaction([_piece(PEINTURE)])


@pytest.mark.parametrize("phrase, attendu", [
    ("Nombre maximal de titulaires : 3.", (True, 3)),
    ("Il est conclu avec un maximum de quatre (4) titulaires.", (True, 4)),
    ("Il sera passé avec 5 attributaires au plus.", (True, 5)),
    ("Il est multi-attributaire.", (True, None)),
    ("Il est mono-attributaire.", (None, None)),
    ("Il est attribué à un opérateur économique.", (None, None)),
    ("Nombre maximal de titulaires : 1.", (None, None)),
    ("Il n’est pas multi-attributaire.", (None, None)),
    ("Les entreprises titulaires des 3 lots se coordonnent.", (None, None)),
])
def test_combien_d_entreprises_l_accord_cadre_retient(phrase, attendu):
    lu = _lu(f"L’accord-cadre s’exécute par des marchés subséquents. {phrase}")
    assert (lu.get("plusieurs"), lu.get("titulaires")) == attendu


def test_l_ecran_recoit_le_maximum_du_lot_ouvert():
    champ = build_critical_fields({}, [], [_piece(ENTRETIEN)])["forme_marche"]
    du_lot = forme_marche.du_lot(champ, "lot2")
    assert du_lot["value"]["maximum"] == "85 000,50 € HT" and du_lot["value"]["maximum_du_lot"] and "maximums" not in du_lot["value"]
    assert "maximum" not in forme_marche.du_lot(champ, "lot7")["value"] and du_lot["source"] == champ["source"]
    assert "maximums" in champ["value"]                                                       # ce qui est rangé garde tous les lots
    vide = build_critical_fields({}, [], [_piece("Rien.")])["forme_marche"]
    assert vide == {"value": None, "source": None} == forme_marche.du_lot(vide, "lot1")


def test_la_redaction_sait_que_les_travaux_se_commandent_un_par_un():
    dite = forme_marche.pour_la_redaction([_piece(ENTRETIEN)])
    assert dite.startswith("FORME DU MARCHÉ : accord-cadre à bons de commande, 1 an reconductible 3 fois (4 ans au plus). Les travaux se commandent un par un")
    assert "Jamais de calendrier en semaines" in dite and "€" not in dite                       # jamais un montant dans le mémoire
    sans_duree = forme_marche.pour_la_redaction([_piece("Le présent accord-cadre donne lieu à des marchés subséquents.")])
    assert sans_duree.startswith("FORME DU MARCHÉ : accord-cadre à marchés subséquents. Chaque besoin donne lieu à un marché de plus")
    tranches = "L'opération comprend une tranche ferme et {} :\n- Tranche ferme : salle 101"
    assert "une tranche ferme et 3 tranches optionnelles. Seule" in forme_marche.pour_la_redaction([_piece(tranches.format("3 tranches optionnelles"))])
    assert "une tranche ferme et 1 tranche optionnelle. Seule" in forme_marche.pour_la_redaction([_piece(tranches.format("une tranche optionnelle"))])
    assert forme_marche.pour_la_redaction([_piece("Marché de travaux en six lots.")]) == ""


@pytest.mark.parametrize("motif", ["accord-cadre ", "accord-cadre à bons de commande sans objet ", "marché reconductible durée de ", "maximum pour chaque lot ",
                                   "lot 1 100 000 ", "conclu pour une durée ", "tranche ferme et 3 tranches ",
                                   "attribué à trois ", "nombre maximal de titulaires ", "durée maximale de "])
def test_un_texte_enorme_se_lit_vite(motif):
    debut = time.thread_time()
    _lu("accord-cadre à bons de commande. " + motif * (1_000_000 // len(motif)))
    assert time.thread_time() - debut < 5


def test_ce_que_la_premiere_piece_ne_dit_pas_la_suivante_le_dit():
    """Le cahier technique nomme la forme, le contrat l'engage : sa durée, ses montants."""
    nomme = _piece("Les prestations de l'accord-cadre à bons de commande sont décrites ici.", "ccp", "Cahier des charges.pdf")
    contrat = _piece("Accord-cadre à bons de commande conclu pour une durée de 12 mois, multi-attributaires. Minimum de 20 000 € HT et maximum de 90 000 € HT.",
                     "ccap", "Contrat.doc")
    lu, source = forme_marche.du_dossier([nomme, contrat])
    assert lu == {"forme": "bons_de_commande", "duree": "12 mois", "minimum": "20 000 € HT", "maximum": "90 000 € HT", "sans_minimum": False, "plusieurs": True,
                  "titulaires": None, "reconductible": False}
    assert source["document"] == "Contrat.doc"
    assert "accord-cadre à bons de commande, 12 mois." in forme_marche.pour_la_redaction([nomme, contrat])
    muette = _piece("Les bons de commande de l'accord-cadre à bons de commande sont numérotés.", "ccap", "Annexe.pdf")
    montants = _piece("Accord-cadre à bons de commande. Maximum de 90 000 € HT.", "ccap", "Contrat.doc")
    assert forme_marche.du_dossier([nomme, montants, muette])[1]["document"] == "Contrat.doc"       # qui n'apprend rien n'est pas la source
    reconductible = _piece("Accord-cadre à bons de commande. Il se termine le 31 décembre 2027. Il est reconductible trois fois.", "ccap", "Contrat.doc")
    assert "accord-cadre à bons de commande, jusqu’au 31 décembre 2027 reconductible 3 fois." in forme_marche.pour_la_redaction([nomme, reconductible])


def test_ce_que_le_reglement_dit_la_suivante_ne_le_change_pas():
    reglement = _piece("Accord-cadre à bons de commande conclu pour une durée de 48 mois, sans minimum.")
    contrat = _piece("Accord-cadre à bons de commande conclu pour une durée de 12 mois. Minimum de 20 000 € HT et maximum de 90 000 € HT.", "ccap", "CCAP.pdf")
    subsequents = _piece("L'accord-cadre donne lieu à des marchés subséquents. Maximum de 70 000 € HT.", "ccap", "Autre.pdf")
    lu, source = forme_marche.du_dossier([reglement, subsequents, contrat])
    assert (lu["duree"], lu["sans_minimum"], lu["minimum"], lu["maximum"], source["document"]) == ("48 mois", True, None, "90 000 € HT", "RC.pdf")


ACCORD = "L'accord-cadre avec minimum et maximum s'exécute par l'émission de bons de commande. Il est conclu pour une durée de 4 ans."
PAR_LOT = ("Le montant total des prestations est défini comme suit :\nPour le lot n°01 - Quartiers nord\nPériode\tMinimum HT\tMaximum HT\n"
           "1\t1 000,00 €\t30 000,00 €\n2\t1 000,00 €\t40 000,00 €\nTotal\t2 000,00 €\t70 000,00 €\nPour le lot n°02 – Quartiers sud\n"
           "Période\tMinimum HT\tMaximum HT\n1\t500,00 €\t55 000,50 €\nTotal\t500,00 €\t55 000,50 €\n6 - Durée\n")


def _au_lot(pieces, lot):
    return forme_marche.du_lot({"value": forme_marche.du_dossier(pieces)[0]}, lot)["value"]


def test_les_montants_que_seul_l_acte_d_engagement_chiffre():
    acte = _piece(PAR_LOT, "acte_engagement_template", "AE.docx")
    pieces = [_piece(ACCORD, "ccap", "CCAP.pdf"), acte]
    assert _au_lot(pieces, "lot1") == {"forme": "bons_de_commande", "duree": "4 ans", "reconductible": False, "sans_minimum": False, "montants_acte": True,
                                       "minimum": "2 000 € HT", "maximum": "70 000 € HT", "maximum_du_lot": True}
    assert (_au_lot(pieces, "lot2")["minimum"], _au_lot(pieces, "lot2")["maximum"]) == ("500 € HT", "55 000,50 € HT")
    assert not {"maximum", "maximums", "minimums"} & _au_lot(pieces, "lot3").keys()
    assert forme_marche.du_dossier(pieces)[1]["document"] == "CCAP.pdf"                      # la durée, elle, est au CCAP
    chiffre = _piece(ACCORD + " Le montant maximum est de 90 000 € HT.", "ccap", "CCAP.pdf")
    assert _au_lot([chiffre, acte], "lot1")["maximum"] == "90 000 € HT"                       # il l'écrit déjà : l'acte ne le change pas
    assert forme_marche.du_dossier([acte]) == (None, None)                                   # à lui seul, il ne dit pas la forme
    un_par_lot = [_piece(f"Période | Minimum HT | Maximum HT\n1 | 1 000,00 € | {n}0 000,00 €\n", "acte_engagement_template", f"AE {n}.docx") for n in (1, 2)]
    assert "maximum" not in forme_marche.du_dossier([_piece(ACCORD, "ccap"), *un_par_lot])[0]      # lequel vaut pour le lot ouvert ?
    assert forme_marche.du_dossier([_piece(ACCORD, "ccap"), un_par_lot[0], un_par_lot[0]])[0]["maximum"] == "10 000 € HT"


TRANCHES_DE_COMMANDE = ("Le titulaire devra appliquer un rabais sur le montant du devis, comme suit :\n"
                        "2ème tranche - Opérations comprises entre 50 000.01€ HT et 100 000.00€ HT : un rabais de 5% (cinq pour cent)\n"
                        "3ème tranche - Opérations comprises entre 100 000.01€ HT et 180 000.00€ HT : un rabais de 10% (dix pour cent).\n")
CINQ_PUIS_DIX = [{"de": "50 000,01 €", "a": "100 000 € HT", "taux": "5 %"}, {"de": "100 000,01 €", "a": "180 000 € HT", "taux": "10 %"}]


def test_le_rabais_impose_selon_le_montant_de_la_commande():
    """Vu : écrit dans le seul acte d'engagement d'un accord-cadre, nulle part à l'écran ; l'entreprise le découvrait à sa première grosse commande."""
    acte = _piece(TRANCHES_DE_COMMANDE, "acte_engagement_template", "AE.docx")
    lu = _au_lot([_piece(ACCORD, "ccap", "CCAP.pdf"), acte], "lot1")
    assert (lu["rabais"], lu["rabais_piece"]) == (CINQ_PUIS_DIX, "acte_engagement_template")
    assert _au_lot([_piece(f"{ACCORD}\n{TRANCHES_DE_COMMANDE}", "ccap"), acte], "lot1")["rabais_piece"] == "ccap"
    autre = _piece(TRANCHES_DE_COMMANDE.replace("10%", "12%"), "acte_engagement_template", "AE lot 2.docx")
    assert "rabais" not in _au_lot([_piece(ACCORD, "ccap"), acte, autre], "lot1")           # deux actes, deux rabais : lequel est le sien ?
    assert forme_marche.du_dossier([_piece("Le présent marché est un marché ordinaire.", "ccap"), acte]) == (None, None)


@pytest.mark.parametrize("phrase, attendu", [
    ("Une remise de 3 % s'applique à toute commande supérieure à 20 000 € HT.", [{"de": "20 000 € HT", "a": None, "taux": "3 %"}]),
    ("Pour les bons de commande au-delà de 15.000,00 euros TTC, une réduction de 2,5 % est appliquée.", [{"de": "15 000 € TTC", "a": None, "taux": "2,5 %"}]),
    ("Devis compris entre 1 000 € et 5 000 € : remise de 2 %.", [{"de": "1 000 €", "a": "5 000 €", "taux": "2 %"}]),
    ("Le candidat peut proposer une remise de 3 % pour toute commande supérieure à 20 000 € HT.", []),
    ("Aucune remise de 3 % n'est appliquée aux commandes supérieures à 20 000 € HT.", []),
    ("Une remise de 3 % s'applique aux factures d'un montant supérieur à 20 000 € HT.", []),
    ("Commande supérieure à 20 000 € : rabais de 3 %.\nCommande supérieure à 20 000 € : rabais de 4 %.", []),
])
def test_un_rabais_impose_et_rien_d_autre(phrase, attendu):
    assert _lu(f"{ACCORD}\n{phrase}\n").get("rabais", []) == attendu


@pytest.mark.parametrize("tableau, attendu", [
    ("Période Minimum HT Maximum HT\n1 1 000,00 € 30 000,00 €\nTotal 1 000,00 € 30 000,00 €", {"minimum": "1 000 € HT", "maximum": "30 000 € HT", "sans_minimum": False}),
    ("Période | Minimum HT | Maximum HT\n1 | 0,00 € | 30 000,00 €", {"minimum": None, "maximum": "30 000 € HT", "sans_minimum": True}),
    ("Lot(s) | Minimum TTC | Maximum TTC\n01 | 1 000,00 € | 30 000,00 €\n02 | 2 000,00 € | 60 000,00 €",
     {"minimums": {"lot1": "1 000 € TTC", "lot2": "2 000 € TTC"}, "maximums": {"lot1": "30 000 € TTC", "lot2": "60 000 € TTC"}, "minimum": None}),
    ("Lot | Minimum HT | Maximum HT\n01 | 1 000,00 € | 30 000,00 €\nTotal | 1 000,00 € | 30 000,00 €", {"maximums": {"lot1": "30 000 € HT"}}),
])
def test_deux_colonnes_un_minimum_et_un_maximum(tableau, attendu):
    lu = _lu(f"{ACCORD}\n{tableau}\n")
    assert {cle: lu.get(cle) for cle in attendu} == attendu and "montants_acte" not in lu


@pytest.mark.parametrize("tableau", [
    "Période | Minimum HT | Maximum HT\n1 | 1 000,00 € | 30 000,00 €\n2 | 1 000,00 € | 40 000,00 €\n",                                  # sans total
    "Période | Minimum HT | Maximum HT\n1 | 1 000,00 € | 30 000,00 €\nPériode | Minimum HT | Maximum HT\n1 | 1 000,00 € | 40 000,00 €\n",   # lequel ?
    "Période | Minimum HT | Maximum HT\n1 | 1 000,00 € | 30 000,00 €\nPour le lot 2 :\nPériode | Minimum HT | Maximum HT\n1 | 5 000 € | 7 000 €\n",
    "Période | Minimum HT | Maximum HT\nà compléter\n",
])
def test_deux_colonnes_au_moindre_doute_rien(tableau):
    lu = _lu(f"{ACCORD}\n{tableau}")
    assert not lu.keys() & {"maximum", "maximums", "minimums"} and lu["minimum"] is None


MIXTE = ("La consultation est décomposée en 3 lots :\nLot Lot n°1 - Ateliers - montant maximum 120 000,00 € HT\n12 mois\n"
         "Lot Lot n°2 - Logements - Agence des Pins - montant maximum \n90 000,00 € HT\nLot Lot n°3 - Logements - Agence du Lac - montant \nmaximum 45 000,00 € HT\n"
         "Durée 12 mois – 3 reconductions soit 48 mois\nForme des prix Révisables\n"
         "L'accord-cadre avec maximum est passé en application du Code de la commande publique.\nL’accord-cadre avec maximum mono-attributaire, mixte :\n"
         "- Bons de commande pour les prix du BPU. \n- Marché subséquent pour les prix hors BPU (devis).\n")


def test_un_accord_cadre_mixte_dit_le_maximum_de_chaque_lot_et_ce_qui_passe_par_un_devis():
    """Il n'était pas reconnu : ni sa durée, ni ses reconductions, ni son maximum ne se lisaient nulle part."""
    lu, source = forme_marche.du_dossier([_piece(MIXTE)])
    assert lu == {"forme": "bons_de_commande", "duree": "12 mois", "reconductible": True, "reconductions": 3, "duree_totale": "48 mois",
                  "maximums": {"lot1": "120 000 € HT", "lot2": "90 000 € HT", "lot3": "45 000 € HT"}, "sans_minimum": False, "minimum": None,
                  "hors_bordereau": True}
    assert source["excerpt"].startswith("Durée 12 mois – 3 reconductions soit 48 mois")
    assert forme_marche.du_lot({"value": lu, "source": source}, "lot2")["value"]["maximum"] == "90 000 € HT"
    contredit = _lu(MIXTE + "Lot n°2 - Logements - montant maximum 80 000,00 € HT\n")
    assert not contredit.keys() & {"maximum", "maximums"}, "deux maximums pour un lot : lequel ?"


def test_ce_que_le_cahier_dit_hors_du_bordereau_complete_le_reglement():
    reglement = _piece("Accord-cadre à bons de commande conclu pour une durée de 12 mois.")
    cahier = _piece("Accord-cadre à bons de commande. Les prestations non prévues au BPU feront l’objet de marchés subséquents.", "ccap", "CCAP.pdf")
    lu, source = forme_marche.du_dossier([reglement, cahier])
    assert lu["hors_bordereau"] is True and source["document"] == "RC.pdf"
    assert "hors_bordereau" not in _lu("Accord-cadre à bons de commande, sans marchés subséquents.")
