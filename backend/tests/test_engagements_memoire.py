"""« Vos engagements » : ce que le mémoire promet sans que ni le dossier ni l'entreprise ne le donnent. Textes inventés."""
import time

import pytest

from services.engagements_memoire import AU_PLUS, a_confirmer


def _promis(texte, *sources, section=("partie_b", "securite")):
    return [e["texte"] for e in a_confirmer({section[0]: {section[1]: texte}}, sources)]


@pytest.mark.parametrize("phrase", [
    "Contrôle de la clôture chaque soir.",
    "La clôture est vérifiée tous les soirs par le chef de chantier.",
    "Un nettoyage hebdomadaire des abords est réalisé.",
    "Le chef de chantier est présent quotidiennement.",
    "Un point avec l'établissement a lieu chaque lundi.",
    "Nous balayons la voie deux fois par semaine.",
    "Les accès sont surveillés chaque midi.",
    "Un rapport mensuel est remis au maître d'ouvrage.",
    "Nous intervenons sous 4 heures en cas d'urgence.",
    "Toute réserve est levée dans les dix jours.",
    "Toute réserve est levée en moins de une semaine.",
    "Les tranchées sont refermées chaque jour.",
    "Un interlocuteur joignable 24h/24 et 7j/7.",
    "Au moins 80 % des déchets sont valorisés.",
])
def test_un_delai_une_frequence_ou_un_taux_que_rien_ne_donne(phrase):
    assert _promis(phrase) == _promis(phrase, "Le chantier dure 8 mois. Le site reste occupé.") == [phrase]


@pytest.mark.parametrize("phrase", [
    "Nous organisons le travail quotidien avec les équipes.",                 # rien de promis
    "La sécurité au quotidien est l'affaire de tous.",
    "Les seuils ont une pente de 10 %.",
    "Le chantier dure 10 semaines et mobilise 4 ouvriers.",
    "### Contrôle de la clôture chaque soir",                                      # un titre
    "[À COMPLÉTER : délai d'intervention, par exemple sous 48 heures]",
])
def test_ce_qui_n_engage_pas(phrase):
    assert _promis(phrase) == []


@pytest.mark.parametrize("phrase, source", [
    ("Le PPSPS est remis sous 30 jours au coordonnateur.", "Le PPSPS est remis au coordonnateur dans un délai de trente jours."),
    ("Passage sous 48 heures pendant le parfait achèvement.", '"garantie de parfait achèvement": "passage sous 48 h"'),
    ("Nous évacuons chaque jour nos déchets.", "L'entrepreneur évacue quotidiennement ses déchets."),
    ("Un quart d'heure sécurité a lieu chaque lundi.", "Quart d'heure sécurité hebdomadaire"),
    ("Au moins 70 % des déchets sont valorisés.", "Un taux de valorisation des déchets de 70% est exigé."),
    ("Au moins 82.5 % des déchets sont valorisés.", "Un taux de valorisation des déchets de 82,5 % est exigé."),
    ("Un responsable d'astreinte est joignable 24h/24.", "Responsable d'astreinte joignable 24 h sur 24"),
    ("Un compte rendu mensuel est remis au maître d'œuvre.", "Chaque mois, un compte rendu est remis au maître d'œuvre."),
    # un acte qui se reconnaît seul
    ("Il représente l'entreprise aux réunions de chantier hebdomadaires.", "Les réunions pourront être des réunions de chantier hebdomadaires."),
    ("Présent tous les jours, il dirige une équipe de 5 personnes.", '"postes clés": ["Chef de chantier — Présent tous les jours sur le chantier"]'),
    ("Chef de chantier : présence quotidienne, implantation courante.", "Le chef de chantier est présent tous les jours."),
    ("Il organise le passage sous 48 heures et suit la levée des désordres.", "Interlocuteur unique, passage sous 48 heures."),
    # un PDF coupe ses lignes n'importe où
    ("Les plans de récolement sont remis au plus tard 8 jours avant la réception.", "fournir les plans de récolement, au plus tard 8 \n jours avant la\nréception"),
    ("Essais d'identification deux fois par semaine.", "deux fois par  \nsemaine, par nature de matériaux, les essais d'identification des sols"),
    ("Essais de teneur en eau deux fois par jour.", "- Deux mesures de teneur en eau par jour."),
    # un marché écrit le nombre deux fois
    ("Les plans de réservation sont remis sous 8 jours au gros œuvre.", "remettront dans un délai de 8 (huit) jours au Gros-œuvre les plans des réservations"),
    ("Tout événement est signalé par lettre recommandée sous 15 jours.", "signaler, par lettre recommandée, dans un délai de : QUINZE ( 15.) JOURS, tout événement"),
])
def test_ce_que_le_dossier_ou_l_entreprise_donne_n_est_pas_a_confirmer(phrase, source):
    assert _promis(phrase, "Autre pièce.", source) == []


@pytest.mark.parametrize("phrase, source", [
    ("Un contact téléphonique joignable 24h/24 est communiqué pour la garantie.", "Le contact téléphonique doit être joignable 24h/24h durant la garantie."),
    ("Les réparations notifiées par l'hôpital sont faites sous 24 heures.",
     "L'entrepreneur effectue les réparations qui lui seraient notifiées par l'hôpital dans un délai de 24 (Vingt Quatre ) heures."),
    ("Les plantations sont suivies dans un délai de 24 mois après leur réception.",
     "Garantie des plantations : vingt-quatre (24) mois à compter de la date de réception."),
    ("Les plantations sont suivies dans un délai de 24 mois après leur réception.",
     "Garantie des plantations : vingt quatre mois à compter de la date de réception."),
    ("Un chantier sûr : clôtures provisoires, tranchées refermées chaque jour.",
     "La longueur des tranchées ouvertes est telle qu'elle soit fermée chaque jour."),
    ("Un délai de 18 semaines de travaux, précédé d'une période de préparation.", '"délai": "18 semaines",'),
])
def test_un_nombre_ecrit_deux_fois_ou_un_mot_repris_se_reconnait(phrase, source):
    assert _promis(phrase, source) == []


def test_vingt_quatre_ne_se_lit_pas_quatre():
    assert _promis("Les plantations sont suivies dans un délai de 4 mois après leur réception.",
                   "Garantie des plantations : vingt-quatre (24) mois à compter de la réception.")


def test_une_valeur_sans_sujet_ne_donne_rien():
    assert _promis("Toute réserve est levée sous 8 jours.", '"8 jours",')


def test_une_information_a_completer_ne_laisse_pas_sa_ponctuation():
    assert _promis("Une astreinte répond sous 4 heures : [À COMPLÉTER : nom de l'astreinte]. Fin.") == ["Une astreinte répond sous 4 heures."]


def test_la_meme_valeur_dite_d_autre_chose_ne_la_donne_pas():
    source = "Le titulaire dispose de 48 heures pour accuser réception d'un ordre de service. Le compteur est relevé chaque soir."
    assert _promis("Passage sous 48 heures pour lever les réserves.\nContrôle de la clôture chaque soir.", source) == [
        "Passage sous 48 heures pour lever les réserves.", "Contrôle de la clôture chaque soir."]


@pytest.mark.parametrize("phrase, source", [
    ("Contrôle de la clôture chaque soir.", "Contrôle journalier du béton."),            # on contrôle bien des choses
    ("Le conducteur présente un rapport chaque jour.", "Le chef de chantier est présent tous les jours."),
    ("Une réunion se tient chaque semaine.", "Les réunions sont convoquées par le maître d'œuvre. " + "Le compteur est lu, puis " * 8 + "relevé chaque semaine."),
])
def test_un_mot_commun_ne_suffit_pas(phrase, source):
    assert _promis(phrase, source) == [phrase]


def test_la_phrase_qui_cite_le_dossier_se_retrouve_sur_un_seul_mot():
    source = "Propreté, déchets : chaque entreprise dispose de 24 heures pour exécuter la prestation, sans quoi une pénalité est due."
    cite, dite = "Déchets évacués au plus tard sous 24 heures après demande (CCAP).", "Déchets évacués au plus tard sous 24 heures après demande."
    assert _promis(cite, source) == [] and _promis(dite, source) == [dite]
    assert _promis(cite, "Le compteur est relevé toutes les 24 heures.") == [cite]          # citer ne suffit pas


def test_un_article_cite_vaut_le_nom_de_la_piece():
    source = "4.3.5 L'entrepreneur remplace sous 24 heures ce qui est défectueux sur les tuyaux."
    assert _promis("Les tuyaux abîmés sont repris sous 24 heures (article 4.3.5).", source) == []
    assert _promis("Les tuyaux abîmés sont repris sous 24 heures.", source)


def test_une_phrase_qui_promet_deux_valeurs_ne_se_lit_qu_une_fois():
    phrase = "La clôture est contrôlée chaque soir et les abords sont nettoyés chaque semaine."
    assert _promis(phrase) == [phrase]
    assert _promis(phrase, "La clôture est contrôlée chaque soir.") == [phrase], "l'autre valeur reste à confirmer"


def test_chaque_semaine_ne_donne_pas_chaque_jour():
    for dite, promise in (("chaque semaine", "chaque jour"), ("chaque mois", "chaque semaine"), ("chaque jour", "chaque mois")):
        assert _promis(f"La clôture du chantier est contrôlée {promise}.", f"La clôture du chantier est contrôlée {dite}."), (dite, promise)


def test_une_promesse_repetee_ne_se_dit_qu_une_fois_et_mene_a_la_premiere():
    contenu = {"preambule": "Passage sous 48 heures pour lever les réserves.",
               "partie_c": {"gpa": "- **Réserves** : levées après un passage sous 48 heures.\n- Réponse aux courriers sous 48 heures."}}
    assert [(e["ancre"], e["section"]) for e in a_confirmer(contenu, [])] == [("preambule", "Préambule"), ("sec-gpa", "Partie C · 6. Garantie de parfait achèvement (GPA)")]


def test_une_case_de_tableau_se_dit_avec_son_sujet():
    tableau = "| Risque | Mesure |\n|---|---|\n| Armatures en attente | **Ronde** quotidienne |"
    assert _promis(tableau) == ["Armatures en attente : Ronde quotidienne"]


def test_une_longue_phrase_garde_ce_qui_entoure_la_promesse():
    [dite] = _promis("Pour les ouvrages enterrés " + "et les reprises en sous-œuvre de la façade nord " * 6 + "le chef vérifie les parois chaque matin " + "avec soin " * 30)
    assert "vérifie les parois chaque matin" in dite and dite[:2] == "… " and dite[-2:] == " …" and len(dite) < 200


def test_un_long_dossier_se_lit_vite_et_la_liste_reste_courte():
    noms = ("grue", "nacelle", "benne", "clôture", "échelle", "palissade", "tranchée", "blindage", "regard", "pompe", "portail", "coffret", "hourdis", "poutrelle",
            "banche", "étai", "treillis", "ferraillage", "enduit", "joint", "bardage", "bavette", "gouttière", "chéneau", "solin", "acrotère", "garde-corps",
            "escalier", "palier", "linteau", "appui", "seuil", "longrine", "semelle")
    contenu = {"partie_b": {"securite": "\n".join(f"Contrôle quotidien : {nom}." for nom in noms)}}
    debut = time.perf_counter()
    liste = a_confirmer(contenu, ["Le compteur est relevé chaque jour, sous 30 jours, à 10 %. " * 60_000])
    assert len(liste) == AU_PLUS and time.perf_counter() - debut < 12
    assert a_confirmer(None, []) == a_confirmer({}, ["x"]) == []
