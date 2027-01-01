"""Date limite des questions lue dans le RC (sans IA). Textes INVENTÉS — jamais un extrait de DCE réel."""
from datetime import date

import pytest

from services.date_questions import limites_de_visite, trouver_date_questions

REMISE = date(2027, 3, 22)


def _lire(texte, remise=REMISE, nom="RC-demo.pdf"):
    return trouver_date_questions([(nom, texte)], remise)


def test_relative_en_jours_chiffres_calculee_depuis_la_remise():
    r = _lire("Les demandes de renseignements complémentaires doivent parvenir à l'acheteur au plus tard 10 jours avant la date limite de dépôt des plis.")
    assert (r["statut"], r["regle"], r["jours"], r["date"]) == ("trouvee", "relative", 10, "2027-03-12")
    assert r["document"] == "RC-demo.pdf" and "10 jours avant la date limite" in r["extrait"]


def test_relative_en_lettres_avec_chiffres_entre_parentheses():
    r = _lire("Les candidats peuvent poser leurs questions jusqu'à huit (8) jours calendaires avant la date limite de réception des plis.")
    assert (r["statut"], r["jours"], r["date"]) == ("trouvee", 8, "2027-03-14")


def test_relative_au_chiffre_entre_parentheses():
    for dit in ("au plus tard (8) jours", "au plus tard huit (8) jours", "au plus tard 8 jours"):
        r = _lire(f"Les candidats doivent indiquer leurs questions, {dit} avant la date limite de remise des offres, sur la plateforme.")
        assert (r["statut"], r["jours"], r["date"]) == ("trouvee", 8, "2027-03-14"), dit


def test_relative_en_semaines():
    r = _lire("Toute question est posée au plus tard deux semaines avant la date limite de dépôt des plis.")
    assert (r["statut"], r["jours"], r["date"]) == ("trouvee", 14, "2027-03-08")


def test_absolue_numerique_avec_heure():
    r = _lire("Les questions doivent être transmises par la plateforme au plus tard le 12/03/2027 à 12h00.")
    assert (r["statut"], r["regle"], r["date"], r["heure"]) == ("trouvee", "absolue", "2027-03-12", "12h00")


def test_absolue_en_toutes_lettres_avec_premier():
    r = _lire("Toute demande de renseignements complémentaires est adressée avant le 1er mars 2027.", remise=None)
    assert (r["statut"], r["date"]) == ("trouvee", "2027-03-01")


def test_absolue_fixee_au_et_deux_points():
    assert _lire("La date limite de réception des questions est fixée au 5 mars 2027.", remise=None)["date"] == "2027-03-05"
    assert _lire("Date limite des questions : 05/03/2027", remise=None)["date"] == "2027-03-05"


def test_jours_ouvres_ne_sont_pas_calcules_mais_la_phrase_est_gardee():
    r = _lire("Les questions sont posées au plus tard cinq jours ouvrés avant la date limite de dépôt des plis.")
    assert r["statut"] == "a_verifier" and r["date"] is None and r["jours"] == 5
    assert "cinq jours ouvrés" in r["extrait"] and r["motif"]


def test_relative_sans_date_de_remise_connue_reste_a_verifier():
    r = _lire("Les questions sont posées au plus tard 7 jours avant la date limite de dépôt des plis.", remise=None)
    assert r["statut"] == "a_verifier" and r["date"] is None and r["jours"] == 7 and "remise" in r["motif"]


def test_absente_du_reglement():
    r = _lire("Les offres sont remises sur la plateforme de dématérialisation. Elles sont rédigées en français.")
    assert r["statut"] == "a_verifier" and r["date"] is None and r["extrait"] is None and r["document"] is None


def test_le_delai_de_reponse_de_lacheteur_nest_pas_celui_des_questions():
    r = _lire("Les réponses aux questions seront communiquées à tous les candidats six jours au plus tard avant la date limite de dépôt des plis.")
    assert r["regle"] == "reponse_acheteur" and r["date"] == "2027-03-16"   # jamais présentée comme la date limite des questions


def test_une_autre_phrase_ne_compte_pas():
    r = _lire("Les candidats peuvent poser des questions sur la plateforme. La visite a lieu avant le 10/03/2027.", remise=None)
    assert r["statut"] == "a_verifier"


def test_cherche_dans_la_piece_suivante_et_cite_son_nom():
    r = trouver_date_questions([("RC-demo.pdf", "Les offres sont remises par voie électronique."),
                                ("CCAP-demo.pdf", "Les questions parviennent au plus tard 9 jours avant la date limite de dépôt des plis.")], REMISE)
    assert (r["document"], r["date"]) == ("CCAP-demo.pdf", "2027-03-13")


def test_texte_vide_ou_volumineux_ne_plante_pas():
    assert trouver_date_questions([("RC.pdf", ""), ("CCAP.pdf", "[document volumineux — texte non extrait]")], REMISE)["statut"] == "a_verifier"


@pytest.mark.parametrize("texte", ["Les questions au plus tard le 31/02/2027.", "Questions avant le 12/13/2027."])
def test_date_impossible_nest_pas_inventee(texte):
    assert _lire(texte, remise=None)["statut"] == "a_verifier"


# ── Formulation « réponse de l'acheteur N jours avant la remise », sans date propre aux questions (essai réel du 2/11) ──

def test_la_reponse_de_l_acheteur_donne_la_date_jusqu_a_laquelle_poser_ses_questions():
    r = _lire("Les candidats font parvenir en temps utile une demande par le profil d'acheteur ; une réponse leur sera adressée six jours au plus tard avant la date limite de dépôt des plis.")
    assert (r["statut"], r["regle"], r["jours"], r["date"]) == ("trouvee", "reponse_acheteur", 6, "2027-03-16")
    assert "six jours" in r["extrait"] and r["document"] == "RC-demo.pdf"


def test_la_reponse_de_l_acheteur_sans_remise_connue_reste_a_verifier():
    r = _lire("Une réponse sera adressée aux candidats 6 jours avant la date limite de dépôt des plis.", remise=None)
    assert r["statut"] == "a_verifier" and r["regle"] == "reponse_acheteur" and r["jours"] == 6 and r["date"] is None


def test_une_date_propre_aux_questions_l_emporte_sur_le_delai_de_reponse():
    r = _lire("Les questions parviennent au plus tard le 5 mars 2027. Une réponse est adressée six jours avant la date limite de dépôt des plis.", remise=None)
    assert (r["regle"], r["date"]) == ("absolue", "2027-03-05")


# ── Chaque délai dans sa phrase : celui des questions, celui de la réponse, celui d'autre chose (formules inventées, de la forme des règlements) ──

DIX, SIX = ("relative", "2027-03-12", None), ("reponse_acheteur", "2027-03-16", None)
LE_12, LE_12_A_MIDI = ("absolue", "2027-03-12", None), ("absolue", "2027-03-12", "12h00")
OFFRES = "avant la date limite de remise des offres"
FORMULES = {
    "Les candidats souhaitant obtenir tout renseignement doivent poster une question sur la plateforme au plus tard 10 jours \ncalendaires avant la date limite de \n"
    "remise des projets.": DIX,
    # Deux délais dans la même page, ou dans la même phrase
    "Pour tout renseignement, les candidats transmettent \nleur demande sur la plateforme.\nCette demande doit intervenir au plus tard 10 jours avant la date limite de "
    "réception des offres. \nUne réponse sera alors adressée, au plus tard 6 jours avant la date limite de réception des offres.": DIX,
    "Les renseignements complémentaires sur les documents de la consultation seront envoyés aux opérateurs \néconomiques 6 jours calendaires au plus tard avant la "
    "date limite fixée pour la réception des offres, pour \nautant qu'ils en aient fait la demande dix jours calendaires avant cette même date.": DIX,
    f"Les réponses aux questions des candidats seront apportées au plus tard 6 jours {OFFRES}, sous réserve que les questions aient été posées 10 jours avant cette date.": DIX,
    "Date limite de réception des questions 12/03/2027 à 12h00 \nDate limite d’envoi des réponses aux \nquestions 16/03/2027 à 16h00 \n3.Présentation des candidatures": LE_12_A_MIDI,
    "Les questions parviennent au plus tard le 12/03/2027 à 12 h 00 ; les réponses sont transmises au plus tard le 16/03/2027.": LE_12_A_MIDI,
    f"Les questions sont posées au plus tard 10 jours {OFFRES}, soit le 12 mars 2027 à 12h00.": LE_12_A_MIDI,
    f"Avant le 12/03/2027 à 12h00, soit dix jours {OFFRES}, les candidats peuvent poser leurs questions.": LE_12_A_MIDI,
    # Le délai des modifications du dossier, de la visite, des offres, d'un paiement
    "Le pouvoir adjudicateur se réserve le droit d'apporter des modifications de détail au dossier de consultation au plus tard \n10 jours avant la date limite de "
    "réception des offres.": None,
    "6. Renseignements complémentaires\nLe maître d'ouvrage se réserve le droit d'apporter, au plus tard 8 jours avant la date limite fixée pour la réception des offres, "
    "des modifications au dossier.": None,
    "Renseignements complémentaires : Mairie, 1 place du Marché\nDate limite de réception des offres : 20/03/2027 à 12h00": None,
    f"Les demandes de visite sont à adresser au plus tard 10 jours {OFFRES}.": None,
    "La date limite de réception des demandes de participation est fixée au 12/03/2027.": None,
    "Les questions sont posées sur la plateforme. Le dossier est à retirer au plus tard le 10/03/2027.": None,
    "La demande est remise au plus tard 21 jours avant la date de début des travaux.": None,
    "Le titulaire transmet sa demande 10 jours avant la date d'expiration du délai d'exécution, sans incidence sur son offre.": None,
    "Les questions sont transmises au plus tard 2 jours avant la date de visite fixée au dossier de consultation.": None,
    "Les questions du titulaire sont adressées 10 jours avant la fin du mois, avec sa proposition de décompte.": None,
    "Les questions du titulaire parviennent 10 jours avant la date limite de dépôt du projet de décompte.": None,
    "10 jours avant la fin du mois, l'entreprise adresse sa demande de paiement avec sa proposition de décompte.": None,
    "À la demande de l'acheteur, les documents sont transmis avant le 12/03/2027.": None,
    f"Les candidats demandent le mot de passe au plus tard 5 jours {OFFRES}.": None,
    # Un jour qui n'est la limite de rien
    "Toute question relative au présent marché, publié le 12/02/2027, est posée sur la plateforme.": None,
    "Question n° 3 - 12/03/2027\nLa surface est-elle de 300 m² ?": None,
    "Question n° 3 : 12/03/2027\nLa surface est-elle de 300 m² ?": None,
    "Les réponses aux questions seront publiées au plus tard le 16/03/2027.": None,
    # La réponse de l'acheteur, quand le règlement ne dit rien d'autre
    f"Le pouvoir adjudicateur répondra aux demandes reçues en temps utile au plus tard 7 jours {OFFRES}.": ("reponse_acheteur", "2027-03-15", None),
    f"Les réponses aux questions posées par les candidats seront publiées 7 jours {OFFRES}.": ("reponse_acheteur", "2027-03-15", None),
    f"Le pouvoir adjudicateur répondra aux questions posées au plus tard 6 jours {OFFRES}.": SIX,
    f"Les demandes reçues en temps utile feront l'objet d'une réponse au plus tard 6 jours {OFFRES}.": SIX,
    f"Les questions posées et les réponses apportées seront communiquées aux candidats au plus tard 6 jours {OFFRES}.": SIX,
    f"Les renseignements complémentaires sont communiqués aux candidats au plus tard 6 jours {OFFRES}.": SIX,
    f"Les renseignements complémentaires sont, au plus tard six jours {OFFRES}, communiqués aux candidats.": SIX,
    f"L'acheteur transmettra les renseignements complémentaires au plus tard 6 jours {OFFRES}.": SIX,
    f"Au plus tard 6 jours {OFFRES}, les réponses sont mises en ligne pour toutes les questions.": SIX,
    # De qui, de quoi parle la phrase
    f"Il ne sera répondu qu'aux demandes reçues au plus tard 10 jours {OFFRES}.": DIX,
    f"Il sera répondu aux demandes qui seront parvenues au plus tard 10 jours {OFFRES}.": DIX,
    f"Pour obtenir les renseignements qui leur seraient nécessaires, les candidats devront faire parvenir au plus tard 10 jours {OFFRES}, une demande écrite.": DIX,
    f"Les renseignements complémentaires doivent être adressés au pouvoir adjudicateur au plus tard 10 jours {OFFRES}.": ("relative", "2027-03-12", None),
    "Les questions relatives à la remise des offres doivent parvenir au plus tard le 12 mars 2027.": LE_12,
    "Les questions sont posées lors de la visite ou par écrit au plus tard le 12 mars 2027.": LE_12,
    "Les candidats peuvent visiter le site et poser leurs questions lors de la visite ou jusqu'au 12 mars 2027.": LE_12,
    "Les candidats peuvent poser leurs questions, y compris sur la visite, jusqu'au 12 mars 2027.": LE_12,
    "Les candidats ont jusqu'au 12 mars 2027 pour poser leurs questions.": LE_12,
    "Les échanges (questions, demandes de précisions) se font sur la plateforme jusqu'au 12 mars 2027.": LE_12,
    "Date limite d'obtention des renseignements complémentaires : 12/03/2027": LE_12,
    # Sous un titre, dans une liste, dans un tableau
    "8.2 - Demandes de renseignements\n\nAu plus tard le 12 mars 2027 à 12h00, sur la plateforme.": LE_12_A_MIDI,
    "ARTICLE 9 – QUESTIONS\nElles sont à poser sur la plateforme au plus tard le 12 mars 2027 à 12h00.": LE_12_A_MIDI,
    f"Les candidats peuvent poser leurs questions :\n- par la plateforme,\n- au plus tard 10 jours {OFFRES}.": DIX,
    "Calendrier :\n- Visite du site : jusqu'au 05/03/2027\n- Questions : jusqu'au 12/03/2027 à 12h\n- Remise des offres : 22/03/2027 à 12h": LE_12_A_MIDI,
    "Date limite des questions\nVendredi 12 mars 2027 à 12:00\nDate limite de remise des offres\nLundi 22 mars 2027 à 12:00": LE_12_A_MIDI,
    "Date limite des questions\n\n12/03/2027 à 12h00": LE_12_A_MIDI,
    "Questions des candidats\t12/03/2027 à 12h00": LE_12_A_MIDI,
}


@pytest.mark.parametrize("texte", FORMULES)
def test_le_delai_de_sa_phrase(texte):
    lu = _lire(texte)
    assert ((lu["regle"], lu["date"], lu["heure"]) if lu["statut"] == "trouvee" else None) == FORMULES[texte]


@pytest.mark.parametrize("delai", [
    "au plus tard 10 jours avant la date limite de réception des plis", "10 jours au plus tard avant la date et l'heure limites de dépôt des offres", "jusqu’à dix (10) jours avant la "
    "date limite", "au moins 10 (dix) jours calendaires avant la clôture de la consultation", "10 jours calendaires au moins avant l’échéance de dépôt des plis",
    "au plus\ntard 10\njours avant l'expiration du délai\nde remise des offres", "au plus tard le 10ème jour précédant la DLRO", "moins de 240 heures avant la date de clôture",
    "10 jours (calendaires) avant la date limite de dépôt des dossiers", "avant le 12-03-2027", "jusqu'au vendredi 12 mars", "au plus tard, le vendredi 12 mars 2027", "au-delà du 12/03/27",
    "le 12 mars 2027 dernier délai", "le 12.03.2027 à 12h00 au plus tard", "du 15 février au 12 mars 2027 inclus", "passé le 12 mars 2027", "après la date du 12 mars 2027",
    f"au plus tard 10 jours {OFFRES}, soit le 12 mars 2027 à 12h00"])
def test_les_facons_d_ecrire_un_delai(delai):
    assert _lire(f"Aucune question ne sera reçue {delai}.")["date"] == "2027-03-12"


@pytest.mark.parametrize("heure,lue", [(" à 12h00", "12h00"), (", 16 h 30", "16h30"), (" (12h00)", "12h00"), (" – 17:00", "17h00"), (" avant midi", "12h00"), (" à 18 heures, heure de Paris", "18h00"),
                                       (". Remise à 12h00", None), ("", None)])
def test_l_heure_qui_suit_le_jour(heure, lue):
    assert _lire(f"Les questions sont posées jusqu'au 12/03/2027{heure}.")["heure"] == lue


def test_un_jour_ecrit_sans_son_annee():
    assert _lire("Les questions sont posées jusqu'au 28 décembre.", remise=date(2027, 1, 15))["date"] == "2026-12-28"
    assert _lire("Les questions sont posées jusqu'au jeudi 12 mars.")["statut"] == "a_verifier"      # en 2027, c'est un vendredi
    assert _lire("Les questions sont posées jusqu'au 12 mars.", remise=None)["statut"] == "a_verifier"


@pytest.mark.parametrize("jour", ["22/03/2027", "25/03/2027", "12/03/2026"])
def test_un_jour_qui_ne_precede_pas_la_remise_n_est_pas_celui_des_questions(jour):
    assert _lire(f"Les questions sont posées jusqu'au {jour}.")["statut"] == "a_verifier"


def test_de_plusieurs_dates_celle_du_reglement_la_plus_tot():
    dix, huit = (f"Les questions sont posées {n} jours {OFFRES}." for n in (10, 8))
    lire = lambda *textes: trouver_date_questions([(f"{i}.pdf", texte) for i, texte in enumerate(textes)], REMISE)  # noqa: E731
    assert lire(f"{huit}\n\n{dix}")["jours"] == 10
    assert (lire(huit, dix)["document"], lire("Les questions sont posées 5 jours ouvrés avant la date limite.", dix)["document"]) == ("0.pdf", "1.pdf")
    assert (lire("Les questions sont posées 36 heures avant la date limite.")["statut"], lire("Les questions sont posées 48 heures avant la date limite.")["jours"]) == ("a_verifier", 2)
    assert lire(f"Une réponse est adressée 6 jours {OFFRES}.", "Les questions sont posées 5 jours francs avant la date limite.")["regle"] == "relative"


def test_la_date_qu_a_lue_l_ia_ne_compte_que_si_le_texte_l_ecrit():
    ouvert = "Le module d'échange avec l'acheteur est ouvert un mois ; il ferme le vendredi 12 mars 2027 à 17h00."
    lire = lambda texte, jour: trouver_date_questions([("RC.pdf", texte)], REMISE, date(2027, 3, jour))  # noqa: E731
    assert (_lire(ouvert)["statut"], lire(ouvert, 11)["statut"], lire("La visite a lieu avant le 12 mars 2027.", 12)["statut"]) == ("a_verifier",) * 3
    lue = lire(ouvert, 12)
    assert (lue["statut"], lue["date"], lue["heure"], lue["extrait"]) == ("trouvee", "2027-03-12", "17h00", "il ferme le vendredi 12 mars 2027 à 17h00.")
    assert lire(f"Les questions sont posées 8 jours {OFFRES}. {ouvert}", 12)["jours"] == 8


def test_l_extrait_est_la_phrase_entiere():
    phrase = f"Les questions relatives à l’oﬃce de tourisme sont à poser au plus tard 10 jours {OFFRES}, sur la plateforme."
    assert _lire(f"Le proﬁl d’acheteur est gratuit… Voir ci-après. {phrase} Le reste suit.")["extrait"] == phrase
    longue = _lire(f"Les questions {'portant sur le dossier ' * 20}sont posées au plus tard 10 jours {OFFRES} {'par la plateforme ' * 20}.")["extrait"]
    assert "10 jours avant la date limite" in longue and len(longue) < 500 and {longue.split()[0], longue.split()[-1]} <= {"portant", "sur", "le", "dossier", "par", "la", "plateforme"}


# ── Jusqu'à quand la visite se demande, et se fait ───────────────────────────

@pytest.mark.parametrize("texte, attendu", [
    ("Toute demande de visite formulée moins de 8 jours calendaires avant la date limite de remise des offres ne sera pas prise en compte.",
     [{"quoi": "demande", "delai": "8 jours calendaires", "jours": 8}]),
    ("La visite s'effectuera sur rendez-vous. Elle devra être effectuée au plus tard 8 jours avant la date de remise des offres.",
     [{"quoi": "visite", "delai": "8 jours", "jours": 8}]),
    ("L'acheteur se réserve le droit de refuser une demande de visite reçue 2 semaines au plus tard avant la remise des offres.",
     [{"quoi": "demande", "delai": "2 semaines", "jours": 14}]),
    ("Les visites se font au plus tard dix jours ouvrés avant la date limite de remise des offres.", [{"quoi": "visite", "delai": "dix jours ouvrés", "jours": None}]),
    ("Pour la visite, prendre rendez-vous au plus tard le 12/03/2027. Aucune visite ne pourra être effectuée après le lundi 15 mars 2027.",
     [{"quoi": "demande", "date": "2027-03-12"}, {"quoi": "visite", "date": "2027-03-15"}]),
    # combien de temps avant elle il faut prévenir l'acheteur
    ("Les visites ont lieu le 12 mars 2027. Le candidat doit lui transmettre au plus tard trois (3) jours avant la date de la visite une demande d'accès au site.",
     [{"quoi": "annonce", "delai": "3 jours", "jours": 3}]),
    ("L'immatriculation du véhicule sera communiquée au moins 48 h avant la date fixée pour la visite.", [{"quoi": "annonce", "delai": "48 h", "jours": 2}]),
    ("Les entreprises s'inscrivent par courriel deux jours ouvrés avant leur visite.", [{"quoi": "annonce", "delai": "deux jours ouvrés", "jours": None}]),
    ("Les questions sont adressées 3 jours avant la visite.", []),
    ("Le plan d'accès est affiché 3 jours avant la visite.", []),
    # pas une limite de la visite
    ("Aucune visite ne sera organisée avant le 8 mars 2027. Des visites ont lieu du 8 mars 2027 au 12 mars 2027.", []),
    ("La visite aura lieu le 12/03/2027.", []),
    ("Les questions posées lors de la visite sont adressées au plus tard 10 jours avant la date limite de remise des offres.", []),
    ("Après la visite, les questions sont adressées au plus tard 10 jours avant la date limite de remise des offres.", []),
    ("Les échantillons vus pendant la visite sont déposés au plus tard 5 jours avant la date limite de remise des offres.", []),
    ("L'attestation de visite est remise au plus tard 5 jours avant la date limite de remise des offres.", []),
])
def test_jusqu_a_quand_la_visite_se_demande_et_se_fait(texte, attendu):
    assert limites_de_visite([("RC.pdf", texte)], REMISE) == attendu


def test_une_demande_de_visite_n_est_pas_une_question():
    assert _lire("Toute demande de visite se fait au plus tard 15 jours avant la date limite de remise des offres.")["statut"] == "a_verifier"
    assert _lire("Toute demande se fait au plus tard 15 jours avant la date limite de remise des offres.")["jours"] == 15


def test_le_reglement_le_plus_recent_dit_les_limites_de_la_visite():
    ancien, neuf = (f"Les visites se font au plus tard {n} jours avant la date limite de remise des offres." for n in (12, 9))
    assert [li["jours"] for li in limites_de_visite([("V2.pdf", neuf), ("V1.pdf", ancien)], REMISE)] == [9]
    sur_demande = "Toute demande de visite se fait au plus tard 15 jours avant la date limite de remise des offres."
    assert [li["quoi"] for li in limites_de_visite([("V2.pdf", neuf), ("V1.pdf", sur_demande)], REMISE)] == ["visite"], "la version d'avant ne dit plus rien"
    assert limites_de_visite([("V1.pdf", ""), ("V2.pdf", None)], REMISE) == []


def test_la_page_d_un_pdf_se_dit_celle_d_un_word_ne_se_devine_pas():
    texte = "RÈGLEMENT\n\n\nArticle 1\n\n\nLes questions devront parvenir au plus tard 7 jours avant la date limite de remise des offres."
    assert trouver_date_questions([("RC.pdf", texte)], date(2027, 1, 22))["page"] == 3
    assert trouver_date_questions([("RC.docx", texte)], date(2027, 1, 22))["page"] is None
