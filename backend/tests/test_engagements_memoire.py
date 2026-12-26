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
])
def test_ce_que_le_dossier_ou_l_entreprise_donne_n_est_pas_a_confirmer(phrase, source):
    assert _promis(phrase, "Autre pièce.", source) == []


def test_la_meme_valeur_dite_d_autre_chose_ne_la_donne_pas():
    source = "Le titulaire dispose de 48 heures pour accuser réception d'un ordre de service. Le compteur est relevé chaque soir."
    assert _promis("Passage sous 48 heures pour lever les réserves.\nContrôle de la clôture chaque soir.", source) == [
        "Passage sous 48 heures pour lever les réserves.", "Contrôle de la clôture chaque soir."]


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
