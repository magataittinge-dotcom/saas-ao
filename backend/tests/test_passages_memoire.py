"""Où un mémoire parle-t-il de ceci ? (``services/passages_memoire.py``), et quelles exigences lui posent la question
(``services/exigences_memoire.py``). Exigences et mémoire inventés, de même forme que ceux d'un vrai règlement : l'essai du 25/12 disait
« Traitée » une validité d'offre de six mois, prouvée par « une période de préparation d'un mois et demi »."""
import pytest

from services.exigences_memoire import A_COUVRIR, A_VERIFIER, ABORDEE, est_contenu_technique, relier_exigences, resume
from services.passages_memoire import Memoire, de_meme_famille, mots_du_sujet
from services.relecture_memoire import relire_memoire

MEMOIRE = {
    "preambule": "Maçonnerie du Bocage répond au lot 2 : planning, sécurité, déchets, ventilation des locaux, tout est décrit.",
    "partie_a": {
        "organigramme": "Un conducteur de travaux dirige le chantier.\nUn chef d'équipe encadre quatre compagnons maçons.",
        "materiel": "Une mini-pelle et une bétonnière sont affectées au chantier.\n| Étais | 80 | Coffrages |",
    },
    "partie_b": {
        "demarrage": "**Actions pendant la période de préparation d'un mois et demi :**\n- commandes à long délai ;\n- installation du chantier.",
        "respect_planning": "### Dix semaines de travaux\nLe planning tient les jalons des autres lots.\nLes intempéries sont suivies chaque lundi.",
        "dechets": "Les gravats sont triés dans deux bennes.\nChaque évacuation a son bordereau.",
        "securite": "Les fouilles sont blindées au-delà de 1,30 m.\nHabilitation : [À COMPLÉTER : formation du personnel au risque amiante].",
    },
    "partie_c": {
        "methodologie": "### Nos interventions en site occupé\nLes découpes bruyantes se font pendant les vacances.\n### Dallages\n"
                        "Le dallage est coulé en deux phases.\nUne pièce de service reste ouverte aux agents.\n### Plancher\n"
                        "Le plancher repose sur des étais selon le plan de pose.\nLes essais du béton sont consignés.",
        "delai": "Dix semaines, de septembre à novembre.",
    },
}


def _dit(texte, contenu=MEMOIRE):
    [ligne] = relier_exigences(contenu, [{"id": "e", "texte": texte, "categorie": "offre", "source": {"type": "exigence", "id": "e"}}])
    return ligne


# ── Ce qui n'a rien à faire dans la liste ──────────────────────────────────────

@pytest.mark.parametrize("texte", [
    "Maintenir l'offre valable 6 mois à compter de la date limite de remise des offres",
    "Les offres ont une durée de validité de 180 jours.",
    "Maintenir son offre pendant quatre mois.",
    "Rédiger le mémoire technique sur le cadre fourni par l'acheteur.",
    "Utiliser exclusivement le cadre de réponse joint au dossier.",
    "Le mémoire technique est établi selon la trame imposée.",
    "Rédiger l'offre en langue française.",
    "Les documents sont rédigés en français.",
    "Les variantes ne sont pas autorisées.",
    "Remettre une offre par lot.",
    "Le candidat peut répondre à un ou plusieurs lots.",
    "Transmettre les documents par voie dématérialisée.",
    "Une visite du site est obligatoire avant la remise de l'offre.",
    "Déclarer les sous-traitants au moment de l'offre.",
    "Indiquer les prestations dont la sous-traitance est envisagée.",
    "En cas de groupement, le mandataire est solidaire.",
    "Joindre le cahier des clauses techniques, sans modification.",
    "Un mémoire technique justificatif des dispositions que le candidat se propose d'adopter pour l'exécution du contrat.",
    "Remettre un mémoire technique, support du jugement de la valeur technique (35 %).",
    "Remettre un mémoire technique, sur la base duquel la valeur technique est jugée (55 points).",
    "Obtenir au moins 20 points sur 45 à la valeur technique, toute note inférieure étant éliminatoire.",
    "Remettre le cadre de réponse technique (CRT) complété, sous peine de rejet de l'offre.",
])
def test_une_regle_de_la_consultation_n_est_pas_un_contenu_a_ecrire(texte):
    assert not est_contenu_technique({"texte": texte, "categorie": "offre", "source": {"id": "e"}})


@pytest.mark.parametrize("texte", [
    "Dispositions prises dans le cadre du chantier en site occupé",
    "Présenter la coordination avec les autres lots",
    "Sur le cadre fourni, le candidat détaillera le tri des déchets.",
    "Note méthodologique sur le tri des déchets",
    "Compte rendu de la visite et contraintes relevées sur le site",
    "Organisation retenue pour la sous-traitance des fondations spéciales",
    "Remettre une note sur le support des couches de base",
])
def test_une_demande_de_contenu_reste_dans_la_liste(texte):
    assert est_contenu_technique({"texte": texte, "categorie": "offre", "source": {"id": "e"}})


# ── Aborder, s'approcher, ne rien dire ─────────────────────────────────────────

@pytest.mark.parametrize("texte, statut, ancre", [
    ("Modalités de tri et d'évacuation des gravats", ABORDEE, "sec-dechets"),
    ("Traitement des déchets", ABORDEE, "sec-dechets"),                                    # le titre de la section le dit
    ("Le calendrier prévisionnel d'exécution", A_VERIFIER, "sec-respect_planning"),        # « planning », mais rien de prévisionnel
    ("Délai d'exécution", ABORDEE, "sec-delai"),                                           # sa section, pas « commandes à long délai »
    ("Dispositions en site occupé", ABORDEE, "sec-methodologie"),
    ("Mode opératoire proposé pour le déroulement de l'opération", ABORDEE, "sec-methodologie"),
    ("Étaiement des planchers", ABORDEE, "sec-methodologie"),
    # comment la demande est jugée, ce qu'elle vaut : pas ce dont le mémoire doit parler
    ("Présenter un planning cohérent montrant sa prise en compte et son appropriation (50 % de la valeur technique)", ABORDEE, "sec-respect_planning"),
    ("Démontrer la pertinence du tri des déchets (sous-critère 2, 15 points)", ABORDEE, "sec-dechets"),
    ("Mise en service et essais des installations de ventilation", A_COUVRIR, None),       # quatre mots, dispersés dans le mémoire
    ("Bilan carbone et part de matériaux biosourcés", A_COUVRIR, None),
    ("Nettoyage quotidien", A_COUVRIR, None),
])
def test_ce_que_dit_le_rapprochement(texte, statut, ancre):
    ligne = _dit(texte)
    assert ligne["statut"] == statut
    if statut != A_COUVRIR:
        assert ligne["ancre"] == ancre and ligne["extrait"]


def test_un_passage_a_completer_n_aborde_rien():
    assert _dit("Formation du personnel au risque amiante")["statut"] == A_COUVRIR
    ecrit = {"partie_b": {"securite": "Formation du personnel au risque amiante : deux compagnons en 2025."}}
    assert _dit("Formation du personnel au risque amiante", ecrit)["statut"] == ABORDEE
    refaire = {"partie_b": {"securite": "[SECTION À RÉGÉNÉRER : formation du personnel au risque amiante]"}}
    assert _dit("Formation du personnel au risque amiante", refaire)["statut"] == A_COUVRIR


def test_un_titre_qui_dit_le_sujet_mene_a_son_premier_paragraphe():
    ligne = _dit("Dispositions en site occupé")
    assert (ligne["paragraphe"], ligne["extrait"]) == (0, "Nos interventions en site occupé")
    chapitre = {"id": "c1", "numero": "2", "titre": "Moyens humains et matériels"}
    acheteur = {"_plan": {"parties": [{"partie": "partie_a", "sous_cle": "organigramme", "titre": "Équipe", "numero": "2.1", "chapitre": chapitre},
                                      {"partie": "partie_c", "sous_cle": "delai", "titre": "Délai", "numero": "2.2", "chapitre": chapitre}]},
                "partie_a": {"organigramme": "Trois niveaux.\nDeux chefs."}, "partie_c": {"delai": "Dix semaines."}}
    ligne = _dit("Moyens humains et matériels affectés à l'opération", acheteur)
    assert (ligne["statut"], ligne["section"], ligne["extrait"]) == (ABORDEE, "2.1 Équipe", "Trois niveaux.")


def test_le_titre_d_une_partie_habituelle_ne_dit_le_sujet_d_aucune_section():
    assert _dit("Mode opératoire", {"partie_c": {"delai": "Dix semaines."}})["statut"] == A_COUVRIR        # « Partie C — Méthodologie »


def test_des_mots_disperses_dans_une_longue_section_n_abordent_rien():
    """Trois pages de méthodologie contiennent la moitié de n'importe quelle phrase."""
    section = "\n".join(f"### Ouvrage {i}\nTexte {mot} du chantier." for i, mot in enumerate(("fissures", "enduits", "façades", "chaux", "reprises")))
    assert _dit("Traitement des fissures et reprise des enduits de façade à la chaux", {"partie_c": {"methodologie": section}})["statut"] == A_COUVRIR
    ensemble = {"partie_c": {"methodologie": "### Façades\n- fissures ouvertes ;\n- enduits à la chaux ;\n- reprises au droit des appuis."}}
    assert _dit("Traitement des fissures et reprise des enduits de façade à la chaux", ensemble)["statut"] == ABORDEE
    en_partie = {"partie_c": {"methodologie": "### Façades\n- fissures ouvertes ;\n- enduits au ciment."}}
    assert _dit("Traitement des fissures et reprise des enduits de façade à la chaux", en_partie)["statut"] == A_VERIFIER


def test_un_paragraphe_se_lit_sous_son_intertitre():
    contenu = {"partie_c": {"methodologie": "### Dallages\nPréparation du support.\nJoints sciés le lendemain.\n### Plancher\nPose à la grue."}}
    ligne = _dit("Joints des dallages", contenu)
    assert (ligne["statut"], ligne["paragraphe"]) == (ABORDEE, 2)


def test_un_mot_de_chaque_page_pese_moins_qu_un_mot_jamais_ecrit():
    contenu = {"partie_c": {"methodologie": "\n".join(f"### Ouvrage {i}\nCoffrage et béton de l'ouvrage {i}." for i in range(20))}}
    assert _dit("Béton et coffrage biosourcés", contenu)["statut"] == A_VERIFIER          # deux mots sur trois, mais pas celui qui compte
    assert _dit("Béton et coffrage de l'ouvrage", contenu)["statut"] == ABORDEE


def test_un_seul_mot_ecrit_une_seule_fois_est_a_verifier():
    ligne = _dit("Bordereaux")
    assert (ligne["statut"], ligne["ancre"]) == (A_VERIFIER, "sec-dechets")


def test_le_preambule_ne_sert_qu_a_defaut():
    ligne = _dit("Ventilation des locaux")
    assert (ligne["statut"], ligne["ancre"]) == (ABORDEE, "preambule")
    assert _dit("Planning et jalons")["ancre"] == "sec-respect_planning"


def test_a_couvrir_mene_a_la_section_la_plus_proche_s_il_y_en_a_une():
    ligne = _dit("Mise en service et essais des installations de ventilation, relevés de débits et équilibrage")
    assert ligne["statut"] == A_COUVRIR and ligne["ancre"] and ligne["section"] and ligne["extrait"] is None
    # la section qui attend l'information plutôt que celle qui en écrit un mot
    ligne = _dit("Formation des personnels affectés au risque amiante")
    assert (ligne["statut"], ligne["ancre"], ligne["extrait"]) == (A_COUVRIR, "sec-securite", None)
    assert _dit("Bilan carbone")["ancre"] is None and _dit("Bilan carbone", {})["ancre"] is None


@pytest.mark.parametrize("a, b, vrai", [
    ("evacu", "evacuat", True), ("etai", "etaieme", True), ("coul", "coulag", True), ("tri", "trie", True), ("plan", "planche", False),
    ("part", "partici", False), ("mode", "modern", False), ("sol", "solidai", False), ("dechet", "dechet", True), ("bruit", "poussie", False),
])
def test_les_mots_d_une_meme_famille(a, b, vrai):
    assert de_meme_famille(a, b) is vrai and de_meme_famille(b, a) is vrai


# ── Une exigence qui cite plusieurs sujets ─────────────────────────────────────

def test_les_sujets_entre_parentheses_se_lisent_un_par_un():
    ligne = _dit("Rédiger le mémoire technique sur le cadre fourni (mode opératoire, tri des déchets, bilan carbone)")
    assert [(e["texte"], e["statut"]) for e in ligne["elements"]] == [
        ("mode opératoire", ABORDEE), ("tri des déchets", ABORDEE), ("bilan carbone", A_COUVRIR)]
    assert ligne["statut"] == A_COUVRIR


def test_une_phrase_qui_cite_trois_sujets_se_decoupe_si_rien_ne_les_reunit():
    ligne = _dit("Le mémoire, sur le cadre fourni, détaillera le tri des déchets, les délais d'exécution et le bilan carbone")
    assert [e["texte"] for e in ligne["elements"]] == ["le tri des déchets", "les délais d'exécution", "le bilan carbone"]
    assert [e["statut"] for e in ligne["elements"]] == [ABORDEE, ABORDEE, A_COUVRIR] and ligne["statut"] == A_COUVRIR
    ensemble = {"partie_b": {"dechets": "Le tri des gravats, leur évacuation en benne et le bordereau de suivi."}}
    assert _dit("Le tri des gravats, l'évacuation en benne et le bordereau", ensemble)["elements"] == []


def test_le_compte_dit_les_trois_etats():
    assert resume([{"statut": s} for s in (ABORDEE, ABORDEE, A_VERIFIER, A_COUVRIR)]) == {
        "lignes": [{"statut": s} for s in (ABORDEE, ABORDEE, A_VERIFIER, A_COUVRIR)], "abordees": 2, "a_verifier": 1, "a_couvrir": 1}


# ── Les sous-critères passent par la même lecture ──────────────────────────────

def test_les_sous_criteres_du_reglement():
    criteres = [{"nom": "Valeur technique", "sous_criteres": [{"nom": n} for n in (
        "Mode opératoire proposé pour le déroulement de l'opération", "Le calendrier prévisionnel d'exécution", "Bilan carbone", "Bilan carbone :",
        "Valeur technique de l'offre")]}]
    lignes = relire_memoire(MEMOIRE, criteres=criteres).lignes
    assert [(x["libelle"], x["texte"], x["ancre"]) for x in lignes if x["type"] == "sous_critere"] == [
        ("À vérifier", "Le calendrier prévisionnel d'exécution", "sec-respect_planning"), ("À couvrir", "Bilan carbone", "preambule")]


def test_les_mots_du_sujet():
    assert mots_du_sujet("Le candidat précisera les modalités d'exécution de l'opération.") == frozenset()
    assert mots_du_sujet("Note méthodologique sur le tri des déchets") == {"tri", "dechet"}
    assert "methodo" in mots_du_sujet("Méthodologie d'intervention")
    assert Memoire(None).cherche({"tri"}) == (None, False, None) and Memoire(MEMOIRE).cherche(frozenset()) == (None, False, None)

