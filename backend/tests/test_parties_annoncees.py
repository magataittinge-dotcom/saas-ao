"""Ce que l'acheteur demande de trouver dans le mémoire (services/parties_annoncees.py) : liste annoncée ou cadre joint.

Le mémoire suit ce plan : une rubrique oubliée peut faire rejeter l'offre, une rubrique inventée la rend hors sujet. Les textes
(tests/annonces_memoire.py) sont inventés."""
import io
import itertools
import re
import time

import pytest

from services import parties_annoncees as pa
from services.document_processor import texte_docx
from services.listes_texte import Texte, intitule_de_groupe, places_a_remplir, reperes, sans_etiquette, titre_et_consigne
from tests.annonces_memoire import ANNONCES, CADRES, PHRASES_SANS_CONTENU, SILENCES
from tests.cadre_fabrique import CADRE_A_CHAMPS, ENVIRONNEMENT, INVITE, PLACE, TECHNIQUE, cadre, cadre_par_critere, en_champs_word


def _lus(texte: str) -> list[str]:
    return [p["libelle"] for p in pa.extraire_parties_attendues([{"texte": texte, "source": {}}])]


def _listes(texte: str, cadre: bool = False, source: dict | None = None) -> list[dict]:
    return pa.listes_du_memoire([{"texte": texte, "source": source or {"document": "RC.pdf"}, "cadre": cadre}])


@pytest.mark.parametrize("phrase, attendues", [
    ("décrire la gestion et la traçabilité des déchets, la réduction des nuisances, la maîtrise des consommations et le suivi",
     ["La gestion et la traçabilité des déchets", "La réduction des nuisances", "La maîtrise des consommations et le suivi"]),
    ("Présenter les qualifications, compétences et disponibilité des équipes", ["Les qualifications", "Compétences et disponibilité des équipes"]),
    ("détailler modes opératoires, encadrement, phasage", ["Modes opératoires", "Encadrement", "Phasage"])])
def test_le_verbe_qui_ouvre_la_phrase_et_le_mot_sans_complement_ne_font_pas_une_partie(phrase, attendues):
    assert _lus(f"Mémoire technique, rubrique 5 : {phrase}.") == attendues


# ── La liste annoncée ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("texte, attendues", [x[1:] for x in ANNONCES], ids=[x[0] for x in ANNONCES])
def test_la_liste_annoncee_est_lue_en_entier_et_rien_d_autre(texte, attendues):
    assert _lus(texte) == (attendues or [])


@pytest.mark.parametrize("texte", [x[1] for x in SILENCES], ids=[x[0] for x in SILENCES])
def test_ce_qui_n_est_pas_le_contenu_du_memoire_ne_donne_rien(texte):
    assert _lus(texte) == []


METIER = ["Les moyens humains affectés au chantier", "Les moyens matériels", "La méthodologie d'exécution", "Le planning détaillé"]


@pytest.mark.parametrize("phrase", PHRASES_SANS_CONTENU)
def test_une_phrase_qui_parle_du_memoire_sans_dire_son_contenu_ne_donne_rien(phrase):
    """« Le mémoire technique sera noté selon les critères suivants : » : la liste qui suit parle bien du métier, mais ce n'est
    pas le plan du mémoire."""
    listes = ("\n- " + " ;\n- ".join(METIER) + ".\n", "\n" + "\n".join(f"{i}. {m}" for i, m in enumerate(METIER, 1)) + "\n",
              " " + " ; ".join(METIER) + ".\n", "\n" + "\n".join(METIER) + "\n")
    for avant, liste in itertools.product(("", "ARTICLE 5 – CONTENU DES OFFRES\nLe candidat remet :\n• "), listes):
        assert _lus(f"{avant}{phrase}{liste}ARTICLE 6 – SUITE\n") == []


ANNONCES_SURES = ["Le mémoire technique comprendra :", "Un mémoire technique dans lequel le candidat précisera :",
                  "5.2 – Mémoire technique\nLe candidat y développera les thèmes suivants :", "Trame à respecter pour le mémoire technique :",
                  "Le mémoire technique, qui sera noté sur 60 points, comprendra :", "Un mémoire technique.\nA ce document seront joints :"]
REPERES = {"tiret": "- ", "rond": "• ", "Wingdings": "\uf0d8 ", "o": "o ", "tiret seul sur sa ligne": "-\n ", "1.": "{n}. ", "1 –": "{n} – ",
           "1°": "{n}° ", "a)": "{a}) ", "I.": "{i}. ", "chapitre": "Chapitre {n} : "}
SUITES = ["", "ARTICLE 6 – JUGEMENT DES OFFRES\n- Prix : 60 %\n- Valeur technique : 40 %\n", "6. JUGEMENT DES OFFRES\n6.1 Critères\n",
          "Les documents sont rédigés en français et signés par une personne habilitée à engager l'entreprise.\n- point 1\n- point 2\n",
          "Pièces de la candidature :\n- DC1 ;\n- DC2 ;\n"]


@pytest.mark.parametrize("repere", REPERES.values(), ids=REPERES)
def test_toutes_les_mises_en_page_et_ce_qui_suit_la_liste(repere):
    corps = "\n".join(repere.format(n=i, a="abcd"[i - 1], i=("I", "II", "III", "IV")[i - 1]) + m for i, m in enumerate(METIER, 1))
    for annonce, suite in itertools.product(ANNONCES_SURES, SUITES):
        assert _lus(f"{annonce}\n{corps}\n{suite}") == METIER, (annonce, suite)


@pytest.mark.parametrize("suite", ["5. Délai d'exécution des travaux\nIl est de 4 mois.\n", "3. EXÉCUTION DES TRAVAUX\nLe délai est de 4 mois.\n"],
                         ids=["numéro qui ne suit pas", "titre en capitales"])
def test_l_article_suivant_n_est_pas_un_element_de_la_liste(suite):
    assert _lus(f"Le mémoire technique comprendra :\n1. Les moyens humains\n2. La méthodologie\n{suite}") == ["Les moyens humains", "La méthodologie"]


def test_la_liste_des_pieces_de_l_offre_reprend_apres_celle_du_memoire():
    t = ("Pièces à remettre :\n1. L'acte d'engagement ;\n2. Un mémoire technique comprenant :\n1) les moyens humains ;\n2) la méthodologie ;\n"
         "3. Un phasage des travaux ;\n4. La DPGF.\n")
    assert _lus(t) == ["Les moyens humains", "La méthodologie"]


def test_une_liste_de_tirets_dans_une_liste_de_tirets_apres_un_saut_de_page():
    """Vu sur un vrai règlement : l'annonce finit sa page, ses éléments ont le même tiret que les pièces de l'offre, qui reprennent ensuite.
    Rien n'en était lu, et le plan ne suivait pas ce que l'acheteur demande."""
    pieces = "Contenu de l'offre :\n- L’acte d’engagement ;\n- La DPGF ;\n- Le mémoire technique comprenant à minima les éléments suivants :\n"
    elements = "- la méthodologie par nature de travaux ;\n- les moyens humains : organigramme, CV ;\n- le planning détaillé ;\n"
    suite = "- Les fiches techniques des principaux matériaux ;\n- L’attestation de visite signée.\n"
    attendues = ["La méthodologie par nature de travaux", "Les moyens humains", "Le planning détaillé"]
    for page in ("", "\n\n11\n", "\n\n\nPage 11 sur 20\n\n"):
        assert _lus(pieces + page + elements + suite) == attendues, page
    # une phrase entre l'annonce et des tirets n'est pas un pied de page
    assert _lus(pieces + "Le candidat peut aussi remettre un dossier plus complet s'il le souhaite.\n" + elements + suite) == []


def test_une_abreviation_ne_finit_pas_la_phrase():
    assert _lus("Le mémoire technique, de 10 p. maxi, comprendra :\n- les moyens humains ;\n- le planning.\n") == ["Les moyens humains", "Le planning"]


def test_une_piece_de_l_offre_ou_un_prix_ne_devient_jamais_une_partie_du_memoire():
    """Frontière chiffrage : ni la DPGF, ni un prix, ni une signature."""
    t = ("Le mémoire technique comprendra :\n- les moyens humains ;\n- la décomposition du prix global ;\n- la méthodologie ;\n- le planning ;\n"
         "- la gestion des déchets ;\n- date et signature.\nArticle 7")
    assert _lus(t) == ["Les moyens humains", "La méthodologie", "Le planning", "La gestion des déchets"]
    # autant de pièces que de parties : c'est la liste des pièces de l'offre
    assert _lus("Le mémoire technique comprendra :\n- les moyens humains ;\n- la DPGF ;\n- le planning ;\n- l'acte d'engagement.\nArticle 7") == []


# ── Le cadre de mémoire ───────────────────────────────────────────────────────

@pytest.mark.parametrize("texte, attendues", [x[1:] for x in CADRES], ids=[x[0] for x in CADRES])
def test_les_rubriques_du_cadre_dans_l_ordre_de_l_acheteur(texte, attendues):
    """Celles du premier niveau, puis leurs sous-rubriques numérotées ; un champ à signer ou une identité n'en est pas une."""
    premieres = [titre for numero, titre in attendues if not re.search(r"\.", numero)]
    listes = _listes(texte, cadre=True)
    if len(premieres) < 2:
        assert listes == []
        return
    assert [liste["cadre"] for liste in listes] == [True]
    assert [p["libelle"] for p in listes[0]["parties"]] == premieres
    sous = {p["libelle"]: [(s["numero"], s["libelle"]) for s in p["sous"]] for p in listes[0]["parties"]}
    for numero, titre in attendues:
        if numero.count(".") == 1:
            parent = next(t for n, t in attendues if n == numero.split(".")[0])
            assert (numero, titre) in sous[parent]


REPONSES_ANNONCEES = (
    "CADRE DE RÉPONSE\nRaison sociale\nLe nombre de pages est limité à 4 pages recto.\nCritère\tComplément\n1. Prix (55 %)\tNote maximale x moins-disant\n"
    "A compléter dans les documents financiers  Joindre un devis détaillé\n2. Valeur technique (40 %)\nRéponse à détailler par sous-critère :\n"
    "- Sous-critère 1 - Pertinence de la méthode sur le chantier (30 pts)\nChaque entreprise présente la note envisagée.\n"
    "- La méthode en site occupé,\n- L’information des occupants,\nRéponse du candidat :\n"
    "- Sous-critère n°2 - Qualité des matériaux (10 pts)\n- Mise en œuvre des finitions,\n- Réglage des installations.\nRéponse du candidat :\n"
    "3. Démarche environnementale (5 %)\nDétails des actions de l'entreprise pour un chantier propre.\nRéponse du candidat :\n")


def test_chaque_reponse_du_candidat_est_un_chapitre_celui_du_titre_note_au_dessus():
    """Des puces, puis « 3. Démarche environnementale » sans puce : sans la règle, neuf chapitres à plat et le troisième critère oublié."""
    parties = _listes(REPONSES_ANNONCEES, cadre=True)[0]["parties"]
    assert [p["libelle"] for p in parties] == ["Pertinence de la méthode sur le chantier", "Qualité des matériaux", "Démarche environnementale"]
    assert [[s["libelle"].rstrip(",.") for s in p["sous"]] for p in parties] == [
        ["La méthode en site occupé", "L’information des occupants"], ["Mise en œuvre des finitions", "Réglage des installations"], []]
    t = Texte(REPONSES_ANNONCEES)
    assert pa.rubriques_du_cadre(t)[0].texte == ["Chaque entreprise présente la note envisagée."]


@pytest.mark.parametrize("blancs, parts", [
    ("- Délai pour remettre le chiffrage (en jours ouvrables) :\n…………………\n- Délai pour une intervention urgente :\n…………………\n",
     ["Délai pour remettre le chiffrage (en jours ouvrables)", "Délai pour une intervention urgente"]),
    ("Le calendrier est celui du bon de commande.\n", None)], ids=["des-blancs-a-remplir", "rien-a-remplir"])
def test_un_critere_dont_le_cadre_ne_laisse_que_des_blancs(blancs, parts):
    """Après la dernière « Réponse du candidat », les délais notés 15 % : sans la règle, aucun chapitre ne les portait."""
    texte = f"{REPONSES_ANNONCEES}Pertinence des délais d'exécution (15 %)\nLes candidats proposeront les délais suivants :\n{blancs}"
    parties = _listes(texte, cadre=True)[0]["parties"]
    assert len(parties) == (4 if parts else 3)
    if parts:
        assert parties[-1]["libelle"] == "Pertinence des délais d'exécution"
        assert [s["libelle"].rstrip(" :") for s in parties[-1]["sous"]] == parts


def test_ce_que_l_acheteur_attend_dans_la_case_d_a_cote():
    """« Méthodologie (20 pts) ⇥ Le candidat détaillera ses moyens… » : sans la règle, la case d'à côté entrait dans le titre, et le troisième
    critère, sous le deuxième."""
    texte = ("Critère\tComplément\n2. Valeur technique (25 %)\tValeur technique\nRéponse à détailler par sous-critère :\n"
             "- Méthodologie d'intervention (20 pts)\tLe candidat détaillera ses moyens humains.\nRéponse du candidat :\n"
             "- Organisation et gestion du SAV (5 pts)\tLe candidat indiquera son organisation.\nRéponse du candidat :\n"
             "3. Démarche de développement durable (5 %)\tGestion des déchets.\nRéponse du candidat :\n")
    parties = _listes(texte, cadre=True)[0]["parties"]
    assert [(p["libelle"], p["details"], p["source"]["extrait"]) for p in parties] == [
        ("Méthodologie d'intervention", "Le candidat détaillera ses moyens humains.", "- Méthodologie d'intervention (20 pts)"),
        ("Organisation et gestion du SAV", "Le candidat indiquera son organisation.", "- Organisation et gestion du SAV (5 pts)"),
        ("Démarche de développement durable", "Gestion des déchets.", "3. Démarche de développement durable (5 %)")]


GRILLE = [("ARTICLE", "CRITERES", "POINTS DEVELOPPES PAR LE CANDIDAT", "POINTS"),
          ("2. VALEUR TECHNIQUE (/30) Documents de référence : mémoire.", "2.1. Principes d’intervention Notation : très bien : 6 ; non : 0", "", "6"),
          ("", "2.2. Moyens humains Moyens humains adaptés au projet Notation : oui : 6 ; non : 0", "", "6"),
          ("", "2.3. Sécurité du chantier : prévention Mesures de prévention propres au lot", "", "2"),
          ("", "2.4. Sécurité du chantier : CSPS Coordination avec le CSPS", "", "2"),
          ("3. VALEUR ENVIRONNEMENTALE (/10)", "3.1. PASSIF Note motivation (1 A4 maximum) : compétences", "", "6")]


def _grille(rangees) -> str:
    return "CADRE DE REPONSE DU MEMOIRE TECHNIQUE\nLot : ……\n" + "\n".join("\t".join(c for c in r if c) for r in rangees) + "\n"


def test_une_grille_dont_une_colonne_attend_le_candidat_fait_un_chapitre_par_rangee():
    """Martigné : quatre colonnes, la réponse entre le sous-critère et ses points. Rien n'y était lu, et le mémoire suivait un autre cadre."""
    parties = _listes(_grille(GRILLE), cadre=True)[0]["parties"]
    assert [(p["numero"], p["libelle"]) for p in parties] == [
        ("2.1", "Principes d’intervention"), ("2.2", "Moyens humains"), ("2.3", "Sécurité du chantier : prévention"), ("2.4", "Sécurité du chantier : CSPS"), ("3.1", "Passif")]
    assert parties[1]["details"] == "Moyens humains adaptés au projet Notation : oui : 6 ; non : 0" and "(1 A4 maximum)" in parties[4]["details"]


@pytest.mark.parametrize("rangees", [
    [("ARTICLE", "CRITERES", "NOTATION", "POINTS"), *GRILLE[1:]],                                   # aucune colonne pour le candidat
    [GRILLE[0], *((a, b, "Réponse de l'entreprise", d) for a, b, _, d in GRILLE[1:])],             # déjà écrite
    GRILLE[:2],                                                                                      # une seule rangée
    [GRILLE[0], *((a, b.replace("2.", "- "), c, d) for a, b, c, d in GRILLE[1:5])],                # sans numéro, on ne sait pas où commence la case
])
def test_une_grille_qui_n_attend_rien_ne_donne_pas_de_chapitre(rangees):
    t = Texte(_grille(rangees))
    assert pa._rangees_notees(t, list(t.lignes(0, len(t.brut)))) == []


def test_chaque_champ_de_word_repond_a_son_libelle_sous_le_titre_en_capitales():
    """Ville : le mode d'emploi du cadre faisait le premier chapitre, et le grand titre prenait les réponses de son premier sous-critère."""
    (liste,) = _listes(texte_docx(cadre(*CADRE_A_CHAMPS, preparer=en_champs_word)), cadre=True)
    assert [(p["libelle"], [s["libelle"] for s in p["sous"]]) for p in liste["parties"]] == [
        ("Entretien des plantations", ["Organisation, planning", "Arrosage"]), ("Pollution du milieu", ["Air", "Sols et eaux"]), ("Déchets du chantier", [])]
    assert liste["parties"][1]["details"] == "Dire ce qui protège les sols.\n- Air :\n- Sols et eaux :"


@pytest.mark.parametrize("lignes", [
    ("Nom :", INVITE, "ENTRETIEN", "Arrosage :", INVITE, "DÉCHETS", "Tri :", INVITE), ("ENTRETIEN", "Arrosage :", INVITE, INVITE, "DÉCHETS", "Tri :", INVITE),
    ("ENTRETIEN", "Arrosage :", INVITE, "Tri :", INVITE)])
def test_un_champ_sans_titre_ou_sans_libelle_laisse_la_lecture_habituelle(lignes):
    t = Texte("\n".join(lignes))
    assert pa._libelles_a_repondre(t, t.lignes(0, len(t.brut))) == []


def test_une_reponse_sans_titre_note_laisse_la_lecture_habituelle():
    """Une des réponses n'a pas de titre à elle : on ne sait pas ce qu'elle attend, la règle se tait."""
    sans = REPONSES_ANNONCEES.replace("3. Démarche environnementale (5 %)", "3. Démarche environnementale")
    seule = REPONSES_ANNONCEES.split("- Sous-critère n°2")[0]
    for texte in (sans, seule):
        t = Texte(texte)
        assert pa._reponses_annoncees(t, list(t.lignes(0, len(texte)))) == []


def test_un_cadre_dont_l_acheteur_a_retire_des_rubriques():
    parties = _listes("1. Moyens humains\n3. Méthodologie\n6. Planning\n", cadre=True)[0]["parties"]
    assert [(p["numero"], p["libelle"]) for p in parties] == [("1", "Moyens humains"), ("3", "Méthodologie"), ("6", "Planning")]


EN_TABLEAU = (
    "CADRE DU MEMOIRE TECHNIQUE\nSon absence rend l'offre irrégulière.\nRéférence\tCritères\n2\tValeur technique (40 Points)\n"
    "2\t1\tMoyens humains et matériels affectés au marché (15 points)\nOrganigramme de l'équipe\nNombre de personnes affectées au marché\n"
    "2\t2\tOrganisation et gestion des interventions y compris les urgences (25 points)\nPrise en charge des commandes, devis et factures\n"
    "Référence\tCritères\n3\tDEVELOPPEMENT DURABLE\n3\t1\tVolet environnemental (5 points)\nSeules les actions du marché sont notées\n"
    "3\t2\tPerformance sociale (5 points)\nSeules les actions du marché sont notées\n")


def test_un_cadre_en_tableau_qui_reprend_les_numeros_du_reglement():
    """Un numéro par case (« 2 | 1 | Moyens humains » est le 2.1), et la première rubrique est la 2 : la 1 du règlement est le prix."""
    valeur, durable = _listes(EN_TABLEAU, cadre=True)[0]["parties"]
    assert [(p["numero"], p["libelle"]) for p in (valeur, durable)] == [("2", "Valeur technique"), ("3", "Développement durable")]
    assert [(s["numero"], s["libelle"]) for s in valeur["sous"]] == [
        ("2.1", "Moyens humains et matériels affectés au marché"), ("2.2", "Organisation et gestion des interventions y compris les urgences")]
    assert [(s["numero"], s["libelle"]) for s in durable["sous"]] == [("3.1", "Volet environnemental"), ("3.2", "Performance sociale")]
    assert valeur["sous"][0]["details"] == "Organigramme de l'équipe\nNombre de personnes affectées au marché"
    assert valeur["sous"][1]["details"] == "Prise en charge des commandes, devis et factures"          # sans l'en-tête du tableau suivant


def test_les_consignes_numerotees_en_tete_ne_sont_pas_le_cadre():
    t = ("Consignes de remplissage\n1. Décrire la méthode réellement prévue sur le chantier\n2. Joindre les fiches techniques des matériaux\n\n"
         "RUBRIQUES\n1. Moyens humains\n2. Moyens matériels\n3. Méthodologie\n4. Planning\n")
    assert [p["libelle"] for p in _listes(t, cadre=True)[0]["parties"]] == ["Moyens humains", "Moyens matériels", "Méthodologie", "Planning"]


SARDINE = CADRES[0][1]


@pytest.mark.parametrize("rubrique", [
    "Modalités d'intervention en site occupé", "Recours à la sous-traitance", "Attribution des tâches au sein de l'équipe", "Critères de choix des matériaux",
    "Nom et CV du conducteur de travaux", "Coordonnées de l'interlocuteur unique", "Identification du responsable de chantier",
    "Identité des intervenants et qualifications", "Adresse de l'agence qui suivra le chantier", "Le candidat décrira son organisation",
    "Pouvoir intervenir en urgence sur le chantier"])
def test_un_mot_de_formulaire_ne_cache_pas_une_rubrique_du_metier(rubrique):
    assert _lus(f"Le mémoire technique comprendra :\n- {rubrique} ;\n- les moyens matériels ;\n- le planning.\n")[0] == rubrique


@pytest.mark.parametrize("cadre, texte", [
    (True, "CADRE DE MÉMOIRE\nSous-critère 1 : Moyens humains (20 points)\nLe candidat présente l'équipe.\nSous-critère n° 2 – Méthodologie (30 points)\n"
           "Sous-critère 3 : Planning\n"),
    (False, "Le mémoire technique suivra le plan suivant :\nCritère 1 : Moyens humains\nCritère 2 : Méthodologie\nCritère 3 : Planning\nArticle 7 - Négociation\n"),
    (False, "Le mémoire technique comprendra :\n- Sous-critère 1 : moyens humains ;\n- Sous-critère 2 : méthodologie ;\n- Partie C : planning.\n")])
def test_une_rubrique_numerotee_comme_un_critere_a_le_titre_du_critere(cadre, texte):
    [liste] = _listes(texte, cadre=cadre)
    assert [p["libelle"] for p in liste["parties"]] == ["Moyens humains", "Méthodologie", "Planning"]
    assert [p["numero"] for p in liste["parties"]] == (["", "", ""] if "\n- " in texte else ["1", "2", "3"])


@pytest.mark.parametrize("cadre, debut", [(True, "CADRE DE MÉMOIRE"), (False, "Le mémoire technique suivra le plan suivant :")])
def test_les_sous_criteres_numerotes_a_deux_niveaux_se_suivent(cadre, debut):
    [liste] = _listes(f"{debut}\nSous-critère 1.1 : Moyens humains (20 points)\nSous-critère 1.2 : Méthodologie\nSous-critère 1.3 : Planning\n", cadre=cadre)
    assert [(p["numero"], p["libelle"]) for p in liste["parties"]] == [("1.1", "Moyens humains"), ("1.2", "Méthodologie"), ("1.3", "Planning")]


@pytest.mark.parametrize("titre, attendu", [
    ("Sous-critère 2 : Moyens humains", "Moyens humains"), ("Critère n° 1.2 – Planning", "Planning"), ("Chapitre IV. Délais", "Délais"),
    ("Moyens humains", "Moyens humains"), ("Critère 1", "Critère 1"), ("Partie prenante du chantier", "Partie prenante du chantier")])
def test_un_titre_sans_son_etiquette(titre, attendu):
    assert sans_etiquette(titre) == attendu


@pytest.mark.parametrize("champ", [
    "Modalités de remise des plis", "Voies de recours", "Recours contentieux", "Attribution du marché", "Critères de jugement des offres", "Nom du candidat",
    "Coordonnées du candidat", "Identification du candidat", "Identité du candidat", "Adresse du siège", "Pouvoir du signataire", "Candidat :", "Critère prix"])
def test_un_champ_a_remplir_ou_la_suite_du_reglement_n_est_pas_une_rubrique(champ):
    cadre = f"CADRE DE MÉMOIRE\n1. {champ}\n2. Moyens humains\n3. Planning des travaux\n4. Gestion des déchets\n"
    [liste] = _listes(cadre, cadre=True)
    assert [p["numero"] for p in liste["parties"]] == ["2", "3", "4"]


def test_les_consignes_de_l_acheteur_sont_gardees_pas_les_champs_a_remplir():
    [liste] = _listes(
        "CADRE DE MÉMOIRE\n1. Moyens humains\nLe candidat présente l'équipe dédiée.\nCandidat :\nLe candidat détaillera les dispositions retenues.\n"
        "Le mémoire technique précisera les habilitations.\nRéponse du candidat :\nSignature du candidat\nPrix : 40 %\n1.1 Encadrement\n"
        "L'entreprise donne le nom du suppléant.\n1.2 Ouvriers\n2. Planning\n", cadre=True)
    humains = liste["parties"][0]
    assert humains["details"].splitlines() == [
        "Le candidat présente l'équipe dédiée.", "Le candidat détaillera les dispositions retenues.", "Le mémoire technique précisera les habilitations.",
        "- Encadrement", "L'entreprise donne le nom du suppléant.", "- Ouvriers"]
    assert [s["details"] for s in humains["sous"]] == ["L'entreprise donne le nom du suppléant.", ""]


def test_un_titre_trop_long_est_donne_entier_dans_ce_que_l_acheteur_demande():
    longue = ("La présentation d'une liste de travaux exécutés ou en cours sur des projets similaires, indiquant le montant, la date et le "
              "destinataire public ou privé, ainsi que la nature des ouvrages")
    a_peine = ("La description des moyens humains et matériels affectés au chantier, de leur organisation, de leur planification, de leur "
               "remplacement en cas d'absence et de l'encadrement")
    [liste] = _listes(f"Le mémoire technique comprendra :\n- {longue} ;\n- {a_peine} ;\n- les délais ;\n"
                      "- la méthodologie. Elle est propre au chantier et au site.\n")
    references, humains, delais, methode = liste["parties"]
    assert references["libelle"].endswith("…") and references["details"] == longue
    assert humains["libelle"].endswith("et de…") and humains["details"] == a_peine
    assert delais["details"] == ""
    assert (methode["libelle"], methode["details"]) == ("La méthodologie", "la méthodologie. Elle est propre au chantier et au site.")


def test_une_rubrique_garde_ce_que_l_acheteur_ecrit_dessous():
    mode, moyens, planning = _listes(SARDINE, cadre=True)[0]["parties"]
    assert mode["details"].split("\n")[0].startswith("L’entreprise exposera son mode opératoire")
    assert [s["libelle"] for s in mode["sous"]] == ["Analyse des contraintes et difficultés du site", "Analyse du calendrier prévisionnel",
                                                    "Analyse des risques pour la sécurité du chantier et réponses apportées"]
    assert (mode["numero"], {s["numero"] for s in mode["sous"]}) == ("1", {""})             # des tirets, sans numéro
    assert "- Analyse du calendrier prévisionnel" in mode["details"].split("\n")
    assert moyens["sous"] == [] and "nombre de compagnons" in moyens["details"]
    assert "réduire le délai" in planning["details"]


def test_le_troisieme_niveau_du_cadre_est_dit_sous_sa_sous_rubrique():
    moyens = _listes(CADRES[1][1], cadre=True)[0]["parties"][0]
    assert [s["libelle"] for s in moyens["sous"]] == ["Moyens humains", "Moyens en matériel employés sur le chantier",
                                                      "Moyens apportés par les sous-traitants (le cas échéant)"]
    assert "- Organigramme avec le rôle de chacun" in moyens["sous"][0]["details"]
    assert "Chef de chantier :" in moyens["sous"][0]["details"] and "Liste du matériel" not in moyens["sous"][0]["details"]


# ── Ce qui sert à l'écran et au plan ──────────────────────────────────────────

def test_chaque_liste_est_rendue_a_part_celle_du_memoire_reconnue():
    """Un règlement peut demander une note à part : le plan du mémoire est donné par la liste du mémoire."""
    t = ("Une note environnementale décrira :\n- le tri des déchets ;\n- la limitation des nuisances.\n\n"
         "Le mémoire technique comprendra :\n- les moyens humains ;\n- la méthodologie ;\n- le planning.\nArticle 7")
    note, memoire = _listes(t)
    assert (note["memoire"], memoire["memoire"]) == (False, True)
    assert [p["libelle"] for p in memoire["parties"]] == ["Les moyens humains", "La méthodologie", "Le planning"]
    assert not note["cadre"] and not memoire["cadre"]


@pytest.mark.parametrize("annonce, jointes", [
    ("Un mémoire technique sur les dispositions prises.\nÀ ce document seront joints :", True),
    ("Un mémoire technique, auquel l'entreprise joindra :", True),
    ("Au mémoire technique seront joints :", True),
    ("Les documents suivants seront joints au mémoire technique :", True),
    ("Un mémoire technique, joint à l'offre, qui comprendra :", False),
    ("Un mémoire technique sera joint à l'offre. Il précisera :", False),
    ("Le candidat joindra un mémoire technique comprenant :", False),
    ("Un mémoire technique qui comprendra, selon le cadre joint :", False),
    ("Un mémoire technique sera remis. Il comprendra, joint à l'offre :", False),
    ("Un mémoire technique sera remis. Il comprendra, joints :", True),
])
def test_des_documents_a_joindre_ne_sont_pas_les_parties_du_memoire(annonce, jointes):
    """Ils se disent à part. Un dessin est une pièce que l'entreprise fournit : le mémoire ne le rédige pas."""
    liste, = _listes(f"{annonce}\n- des plans d'ensemble ;\n- un plan de circulation ;\n- une note de sécurité ;\n- le planning.\nArticle 7")
    assert liste["jointes"] is jointes
    libelles = ["Des plans d'ensemble", "Un plan de circulation", "Une note de sécurité", "Le planning"]
    assert [p["libelle"] for p in liste["parties"]] == libelles[jointes:]


def test_les_parties_dites_deux_fois_ne_comptent_qu_une_fois_a_la_suite():
    t = "Le mémoire technique comprendra :\n- les moyens humains ;\n- le planning.\nArticle 7"
    deux = [{"texte": t, "source": {"document": "RC.pdf"}}, {"texte": t.replace("planning", "phasage"), "source": {"document": "Additif.pdf"}}]
    parties = pa.extraire_parties_attendues(deux)
    assert [(p["libelle"], p["source"]["document"]) for p in parties] == [
        ("Les moyens humains", "RC.pdf"), ("Le planning", "RC.pdf"), ("Le phasage", "Additif.pdf")]
    assert [len(liste["parties"]) for liste in pa.listes_du_memoire(deux)] == [2, 2]      # chaque liste reste entière


def test_identifiants_stables_et_distincts_d_une_sous_rubrique_a_l_autre():
    cadre = "CADRE DE MEMOIRE\n1. Méthodologie\n1.1 Organisation\n1.2 Phasage\n2. Moyens humains\n2.1 Organisation\n2.2 Encadrement\n"
    parties = _listes(cadre, cadre=True)[0]["parties"]
    ids = [x["id"] for p in parties for x in (p, *p["sous"])]
    assert len(set(ids)) == 6 and all(re.fullmatch(r"att_[0-9a-f]{10}", i) for i in ids)
    assert ids == [x["id"] for p in _listes(cadre.replace("1. Méthodologie", "1) METHODOLOGIE"), cadre=True)[0]["parties"] for x in (p, *p["sous"])]


def test_l_extrait_retrouve_la_rubrique_dans_la_piece():
    """« Voir dans le dossier » surligne ce passage : il n'est écrit qu'une fois dans la pièce, et il finit par la rubrique."""
    t = ("ARTICLE 5\nLe mémoire technique comprendra :\n- les moyens humains ;\n- la méthodologie de réalisation des travaux ;\n- le planning.\n"
         "ARTICLE 6 – Jugement\nLes moyens humains sont notés sur 20, le planning sur 10.\n")
    humains, methodo, planning = _listes(t)[0]["parties"]
    assert methodo["source"] == {"document": "RC.pdf", "extrait": "- la méthodologie de réalisation des travaux ;"}
    assert humains["source"]["extrait"].endswith("- les moyens humains ;")          # écrit deux fois : l'annonce lève le doute
    assert "Le mémoire technique comprendra" in humains["source"]["extrait"]
    for p in (humains, methodo, planning):
        flux = re.sub(r"[\W_]+", "", p["source"]["extrait"].lower())
        assert re.sub(r"[\W_]+", "", t.lower()).count(flux) == 1 and len(flux) >= 12


def test_un_passage_trop_long_ou_introuvable_n_est_pas_donne():
    t = "Le mémoire technique, " + "établi avec soin, " * 60 + "comprendra : le délai ; le phasage. Le délai et le phasage sont notés."
    parties = _listes(t)
    assert all(len(p["source"]["extrait"]) <= pa.MAX_EXTRAIT for liste in parties for p in liste["parties"])


def test_un_titre_en_capitales_retrouve_ses_accents_et_garde_ses_sigles():
    assert pa.libelle("2. MOYENS HUMAINS, QUALITE ET SECURITE DES EQUIPES (20 POINTS)".removeprefix("2. ")) == (
        "Moyens humains, qualité et sécurité des équipes")
    assert pa.libelle("PPSPS ET GESTION DES DECHETS") == "PPSPS et gestion des déchets"
    assert pa.libelle("les moyens humains, etc.") == "Les moyens humains"
    for longueur in ("(2 pages maximum)", ": 5 pages au plus", "– 1 page A3 maxi", "(deux pages max. – 10 points)", "(10 points) - 2 pages",
                     "en 3 pages recto verso", ", limités à 4 pages", "(maximum 3 pages, hors annexes)"):
        assert pa.libelle(f"Moyens humains {longueur}") == "Moyens humains", longueur
    assert pa.libelle("Mise en page") == "Mise en page"
    assert pa.libelle("b) le planning : ") == "Le planning"


@pytest.mark.parametrize("cadre", [False, True], ids=["annonce", "cadre"])
@pytest.mark.parametrize("motif", [
    "mémoire technique ::::::::: ", "le mémoire technique comprendra ", "Mémoire technique :\n", "mémoire technique (((((((( a, b ",
    "Le mémoire technique comprendra :\n- la méthodologie ;\n- le planning.\n", "1. moyens humains\n", "1.1 Moyens humains\n1.1.1 Moyens matériels\n",
    "MOYENS HUMAINS DU CHANTIER\n", "mémoire technique devra a a a a a a a ", "-", " ", "\n", "mémoire" + " " * 2000])
def test_un_texte_piege_est_lu_vite(motif, cadre):
    """L'API lit le plan à chaque affichage : un texte de 300 000 caractères fait pour ralentir ne la bloque pas."""
    texte = "Le mémoire technique comprendra :\n" + (motif * (300_000 // len(motif) + 1))[:300_000]
    debut = time.perf_counter()
    _listes(texte, cadre=cadre)
    assert time.perf_counter() - debut < 5


def test_un_texte_vide_ou_absent():
    assert pa.listes_du_memoire([{"texte": "", "source": {}}, {"texte": None}, {"texte": "", "cadre": True}]) == []
    assert not Texte("").unique(0, 0)


# ── Un cadre sans numéro, ou dont les numéros recommencent ─────────────────────────

NOTE_PAR_TITRE = """Cadre de réponse technique
Les entreprises devront compléter ce mémoire (2 pages maximum sans les annexes)
Valeur technique de l'offre (40 points) :
Typologie d'intervention / moyens (5 points)
• moyens humains affectés au chantier (avec CV)
• moyens techniques envisagés
Qualité d'intervention / matériaux (15 points)
• présentation de la méthodologie envisagée
• fiches techniques des produits
Calendrier prévisionnel (20 points)
planning détaillé envisagé, avec le phasage des travaux et les plans de circulation
"""


def test_un_cadre_dont_les_titres_portent_leurs_points():
    """Vu : les puces étaient prises pour les chapitres, et le sous-critère le plus noté, sans puce, disparaissait du plan."""
    [liste] = _listes(NOTE_PAR_TITRE, cadre=True)
    assert [(p["libelle"], [x["libelle"] for x in p["sous"]]) for p in liste["parties"]] == [
        ("Typologie d'intervention / moyens", ["Moyens humains affectés au chantier (avec CV)", "Moyens techniques envisagés"]),
        ("Qualité d'intervention / matériaux", ["Présentation de la méthodologie envisagée", "Fiches techniques des produits"]),
        ("Calendrier prévisionnel", [])]
    assert liste["parties"][2]["details"].startswith("planning détaillé envisagé")


def test_le_prix_note_parmi_les_titres_n_est_pas_du_memoire():
    texte = NOTE_PAR_TITRE + "Prix des prestations (60 points)\nVoir la DPGF\n"
    [liste] = _listes(texte, cadre=True)
    assert [p["libelle"] for p in liste["parties"]][-1] == "Calendrier prévisionnel" and "DPGF" not in liste["parties"][-1]["details"]


def test_un_cadre_numerote_garde_ses_numeros_meme_si_des_lignes_portent_des_points():
    texte = "1. Moyens humains\nEncadrement (5 points)\nOuvriers (5 points)\n2. Méthodologie\n3. Planning\n"
    assert [p["libelle"] for p in _listes(texte, cadre=True)[0]["parties"]] == ["Moyens humains", "Méthodologie", "Planning"]


SOMMAIRE = """2 généralités :
1- La propreté du chantier
2- L'information des riverains
5 thématiques abordées (une page maximum par thème) :
1- Limiter les nuisances (acoustiques et visuelles)
2- Gérer les déchets
3- Limiter la consommation d'eau
4- Limiter la pollution des sols
5- Respect de la faune et la flore
"""
CORPS = """Généralités :
1- La propreté du chantier :
Par exemple favoriser le covoiturage
2- L'information des riverains :
Thématiques :
1 - Méthodologie de votre entreprise pour limiter les nuisances (acoustiques et visuelles)
2- Méthodologie de votre entreprise pour gérer les déchets :
Compléter le schéma d'organisation et de gestion des déchets
3- Méthodologie de votre entreprise pour limiter la consommation d'eau :
4- Méthodologie de votre entreprise pour limiter la pollution des sols :
5- Méthodologie mise en place pour protéger la faune et la flore :
"""
RUBRIQUES = ["La propreté du chantier", "L'information des riverains", "Méthodologie de votre entreprise pour limiter les nuisances (acoustiques et visuelles)",
             "Méthodologie de votre entreprise pour gérer les déchets", "Méthodologie de votre entreprise pour limiter la consommation d'eau",
             "Méthodologie de votre entreprise pour limiter la pollution des sols", "Méthodologie mise en place pour protéger la faune et la flore"]


@pytest.mark.parametrize("ligne, suivante, dit", [
    ("Thématiques :", "1 - Nuisances", True), ("Thématiques :", "1. Nuisances", True),
    ("Thématiques :", "3 - Eau", False), ("Thématiques :", "- Eau", False), ("Thématiques :", "Eau", False), ("Thématiques", "1 - Nuisances", False),
    ("2- L'information des riverains :", "1 - Nuisances", False), ("Décrire ci-après " + "toutes les mesures prises, " * 6 + "à savoir :", "1 - Eau", False),
])
def test_un_intitule_de_groupe(ligne, suivante, dit):
    assert intitule_de_groupe(ligne, reperes(suivante)[0]) is dit


@pytest.mark.parametrize("texte", [CORPS, SOMMAIRE + CORPS], ids=["sans sommaire", "avec sommaire"])
def test_un_cadre_dont_les_numeros_recommencent_sous_chaque_intitule(texte):
    """Vu : « La propreté du chantier » rangée sous « Respect de la faune et la flore », et les titres du sommaire pris pour ceux à remplir."""
    [liste] = _listes(texte, cadre=True)
    assert [p["libelle"] for p in liste["parties"]] == RUBRIQUES
    assert not any(p["sous"] for p in liste["parties"])
    assert [p["details"] for p in liste["parties"]][:2] == ["Par exemple favoriser le covoiturage", ""]


def test_des_listes_numerotees_sous_les_rubriques_en_restent_les_sous_listes():
    texte = ("1. Moyens humains\nL'entreprise précisera :\n1) l'encadrement du chantier\n2) les ouvriers et leurs qualifications\n"
             "2. Méthodologie\nElle décrira :\n1) le phasage\n2) la sécurité des travaux\n3. Planning\nIl dira :\n1) les délais\n2) l'organisation\n")
    parties = _listes(texte, cadre=True)[0]["parties"]
    assert [p["libelle"] for p in parties] == ["Moyens humains", "Méthodologie", "Planning"]


# ── Un cadre à deux colonnes : la question, et la case de la réponse ──────────────

# Deux critères en chiffres romains, des numéros qui recommencent sous chacun, et la case sous chaque numéro. Saisi en petites capitales.
PAR_CRITERE = """MEMOIRE TECHNIQUE
L'entreprise devra le compléter.
I/ Valeur technique/20
1. Moyens humains et materiels affectes au chantier (NOTE/4)
Il s'agit de connaître les dispositions prises.
- Organigramme de l'équipe
- Matériels les plus adaptés
MOYENS HUMAINS ET MATERIELS : (NOTE/4)
[Cadre à remplir par l'entreprise)
2. Dispositions arretees par l'entreprise pour garantir la qualite des prestations a realiser et le respect des delais d'execution
- Procédés d'exécution envisagés
- Autres…
[Cadre à remplir par l'entreprise]
II/ Démarche environnementale/20
1 Politique environnementAle de l'entreprise (NOTE/4)
- Formation du personnel
Dispositions en matière d'environnement : (note /4) – [Cadre à remplir par l'entreprise]
2. dispositions arretees par l'entreprise pour diminuer les nuisances (NOTE/4)
- Bruit : appareils, heures d'utilisation
[Cadre à remplir par l'entreprise]
3. Prévention et élimination des déchets (note/4)
[Cadre à remplir par l'entreprise]
"""


def test_la_case_sous_chaque_numero_fait_le_chapitre_meme_quand_les_numeros_recommencent():
    """Vu sur un vrai cadre noté sur 40 : les cinq rubriques de la « Démarche environnementale », 20 points, n'étaient pas dans le plan."""
    def lues(texte):
        return [(p["numero"], p["libelle"], [s["libelle"] for s in p["sous"]]) for p in _listes(texte, cadre=True)[0]["parties"]]
    assert lues(PAR_CRITERE) == [
        ("I.1", "Moyens humains et matériels affectés au chantier", ["Organigramme de l'équipe", "Matériels les plus adaptés"]),
        ("I.2", "Dispositions arrêtées par l'entreprise pour garantir la qualité des prestations à réaliser et le respect des délais d'exécution",
         ["Procédés d'exécution envisagés"]),
        ("II.1", "Politique environnementale de l'entreprise", ["Formation du personnel"]),
        ("II.2", "Dispositions arrêtées par l'entreprise pour diminuer les nuisances", ["Bruit"]), ("II.3", "Prévention et élimination des déchets", [])]
    assert [numero for numero, *_ in lues(PAR_CRITERE[:PAR_CRITERE.index("II/")])] == ["1", "2"]      # un seul groupe : rien ne recommence
    sans_case = PAR_CRITERE.replace("[Cadre à remplir par l'entreprise", "[Voir la notice")
    assert [numero for numero, *_ in lues(sans_case)][:2] != ["I.1", "I.2"]


def test_toutes_les_precisions_necessaires_n_est_pas_une_partie():
    """Vu : le plan avait une partie « Toutes les précisions nécessaires, pour traduire son savoir-faire »."""
    phrase = ("Le mémoire technique sera complété avec soin, le candidat apportant toutes les précisions nécessaires, pour traduire son savoir-faire et la bonne "
              "compréhension de la prestation à réaliser et ses contraintes.")
    assert _lus(phrase) and not any("précisions" in dit for dit in _lus(phrase))
    assert pa._hors_memoire("Informations utiles") and not pa._hors_memoire("Informations utiles sur la sécurité du chantier")


@pytest.mark.parametrize("ecrit, place", [
    ("Moyens : [Cadre à remplir par l'entreprise)", "[Cadre à remplir par l'entreprise)"), ("Délai (à compléter] en jours", "(à compléter]"),
    ("Délai (en jours, à compléter)", None), ("[À compléter par l'entreprise", None)])
def test_la_place_a_remplir_se_lit_meme_fermee_de_travers(ecrit, place):
    assert [ecrit[debut:fin] for debut, fin in places_a_remplir(ecrit)] == ([place] if place else [])


@pytest.mark.parametrize("dit, titre", [
    ("Moyens pour garantir la sante et la securité du chantier", "Moyens pour garantir la santé et la sécurité du chantier"),
    ("Véhicules que l'entreprise utilise a proximité", "Véhicules que l'entreprise utilise a proximité"),
    ("Délais proposes et materiels utilises", "Délais proposés et matériels utilisés"), ("PowerPoint de la Sécurité", "PowerPoint de la Sécurité"),
    ("RECEPTION ET LEVEE DES RESERVES", "Réception et levée des réserves"), ("Securite, puis levée des réserves", "Sécurité, puis levée des réserves")])
def test_un_titre_repasse_en_minuscules_retrouve_ses_accents(dit, titre):
    assert pa.libelle(dit) == titre


def _parties_du_word(octets: bytes) -> list[dict]:
    [liste] = pa.listes_du_memoire([{"texte": texte_docx(io.BytesIO(octets)), "source": {}, "cadre": True}])
    return liste["parties"]


@pytest.mark.parametrize("place", [PLACE, "", "A COMPLETER PAR LE CANDIDAT", "<à renseigner>", "(partie à compléter)"])
def test_chaque_sous_critere_est_un_chapitre_et_chaque_rangee_une_question(place):
    parties = _parties_du_word(cadre_par_critere(*TECHNIQUE, place=place))
    assert [(p["numero"], p["libelle"]) for p in parties] == [
        ("2.1", "Méthodologie et organisation du chantier"), ("2.2", "Moyens humains et matériels affectés au chantier")]
    assert [[(s["libelle"], s["details"], s["case"]) for s in p["sous"]] for p in parties] == [
        [("Phasage et installation", "Décrire l'ordre des interventions et les zones de stockage.", True),
         ("Modes opératoires", "Décrire les méthodes retenues pour chaque ouvrage.", True)],
        [("Encadrement et interlocuteurs", "Indiquer les fonctions et la présence de l'encadrement.", True),
         ("Matériels mobilisés", "Lister les matériels et leur usage.", True)]]
    dites = "\n".join(p["details"] for p in parties)
    for redite in ("ENTREPRISE", "Cadre de réponse", "CRITÈRE", "Opération", "Annexes associées", "À compléter", "RENSEIGNER"):
        assert redite not in dites, redite                      # l'en-tête de chaque page, les champs et les places


def test_une_rangee_sans_consigne_est_une_question():
    parties = _parties_du_word(cadre_par_critere(*ENVIRONNEMENT))
    assert [(s["libelle"], s["details"]) for s in parties[0]["sous"]] == [("Identification et tri", ""), ("Filières de valorisation", "")]


def test_un_tableau_seul_donne_ses_rangees():
    parties = _parties_du_word(cadre("Note méthodologique", [("Rubriques", "Réponse du candidat"), ("Moyens humains", PLACE), ("Planning du chantier", PLACE)]))
    assert [(p["libelle"], p["case"]) for p in parties] == [("Moyens humains", True), ("Planning du chantier", True)]


def test_les_champs_de_l_entreprise_ne_sont_pas_des_questions():
    en_tete = [("Nom du candidat", PLACE), ("Adresse", PLACE), ("N° SIRET", PLACE)]
    parties = _parties_du_word(cadre(en_tete, "1. Moyens humains", "Décrire l'équipe.", "2. Méthodologie", "Décrire les phases."))
    assert [p["libelle"] for p in parties] == ["Moyens humains", "Méthodologie"] and not any(p["sous"] for p in parties)


@pytest.mark.parametrize("texte, places", [
    ("LOT : [À compléter par l'entreprise]", ["[À compléter par l'entreprise]"]),
    ("Nom : <à renseigner> Prénom : (à préciser)", ["<à renseigner>", "(à préciser)"]),
    ("Fichier : [À compléter ou indiquer « Sans objet »]", ["[À compléter ou indiquer « Sans objet »]"]),
    ("Le cadre est à compléter par le candidat.", []), ("[Voir l'annexe à compléter]", []), ("Une réponse (à compléter si besoin [1", []),
])
def test_les_places_que_l_acheteur_laisse(texte, places):
    assert [texte[a:b] for a, b in places_a_remplir(texte)] == places


@pytest.mark.parametrize("case, titre, consigne", [
    ("Modes opératoires Décrire les méthodes", "Modes opératoires", "Décrire les méthodes"),
    ("Planning détaillé Présentez les tâches", "Planning détaillé", "Présentez les tâches"),
    ("Moyens à décrire dans le mémoire", "Moyens à décrire dans le mémoire", ""), ("Décrire les moyens", "Décrire les moyens", ""),
    ("Note de l'entreprise. Décrire les moyens", "Note de l'entreprise. Décrire les moyens", ""),
])
def test_la_consigne_collee_au_titre(case, titre, consigne):
    assert titre_et_consigne(case) == (titre, consigne)


@pytest.mark.parametrize("motif", ["[à compléter ", "(a remplir", "Moyens\t[À compléter]\n", "Sous critère 2.1    10 points\nMoyens\t[À compléter]\n",
                                   "Thèmes\tRéponse du candidat\nMoyens humains\n", "Moyens Décrire "])
def test_un_tableau_piege_est_lu_vite(motif):
    debut = time.process_time()
    pa.listes_du_memoire([{"texte": "Thèmes\tRéponse du candidat\n" + motif * (400_000 // len(motif)), "source": {}, "cadre": True}])
    assert time.process_time() - debut < 3


# ── Une demande sous la demande, une incise, une énumération en « à la » ─────────

OFFRE = """3.2 Offre
L'offre du soumissionnaire comporte les pièces suivantes :
▪ L'attestation de visite du site
▪ Un mémoire technique présentant l'organisation, la méthodologie et les moyens
prévus pour réaliser les travaux avec indication, le cas échéant, des prestations
que le soumissionnaire envisage de sous-traiter
o Les entreprises devront notamment préciser :
▪ Leur méthodologie d'intervention sur les charpentes existantes.
▪ La gestion des accès et des zones de chantier.
▪ Les modalités de coordination entre les trois lots.
Les réponses devront être cohérentes avec le CCTP, notamment :
o Tri sélectif des déchets.
▪ Un planning détaillé respectant le délai global.
▪ Une note environnementale : présentant les dispositions relatives à la gestion des
déchets, à la réduction des nuisances et au choix des matériaux.
4 Sélection des candidatures
"""


def test_la_liste_annoncee_sous_la_puce_du_memoire():
    memoire, note = _listes(OFFRE)
    assert [p["libelle"] for p in memoire["parties"]] == [
        "Leur méthodologie d'intervention sur les charpentes existantes", "La gestion des accès et des zones de chantier",
        "Les modalités de coordination entre les trois lots"]
    assert (memoire["memoire"], memoire["plan"], memoire["partielle"]) == (True, True, True)       # « notamment »
    assert [p["libelle"] for p in note["parties"]] == ["Gestion des déchets", "Réduction des nuisances", "Choix des matériaux"]
    assert (note["memoire"], note["plan"]) == (False, False)
    entiere = OFFRE.replace("devront notamment préciser", "devront préciser")
    assert _listes(entiere)[0]["partielle"] is False
    directe = "Le mémoire technique précisera {}:\n- la méthodologie ;\n- les moyens humains.\nArticle 7"
    assert [_listes(directe.format(mot))[0]["partielle"] for mot in ("", "notamment ")] == [False, True]


@pytest.mark.parametrize("phrase, elements", [
    ("présentant l'organisation, la méthodologie et les moyens mis en œuvre avec indication, le cas échéant, des prestations sous-traitées.",
     ["L'organisation", "La méthodologie", "Les moyens mis en œuvre avec indication, le cas échéant, des prestations sous-traitées"]),
    ("comprenant la méthodologie, les moyens humains et, le cas échéant, le planning.", ["La méthodologie", "Les moyens humains", "Le planning"]),
    ("comprenant la méthodologie, les moyens humains et le cas échéant les notes de calcul.", ["La méthodologie", "Les moyens humains", "Les notes de calcul"]),
])
def test_le_cas_echeant_n_est_pas_une_partie(phrase, elements):
    [liste] = _listes(f"Le candidat remet un mémoire technique {phrase}\n\nArticle 7")
    assert [p["libelle"] for p in liste["parties"]] == elements and liste["partielle"]


def test_une_puce_qui_commence_par_le_cas_echeant():
    [liste] = _listes("Le mémoire technique comprendra :\n- la méthodologie ;\n- le planning ;\n- Le cas échéant, le rôle des sous-traitants.\nArticle 7")
    assert [p["libelle"] for p in liste["parties"]] == ["La méthodologie", "Le planning", "Le rôle des sous-traitants"] and not liste["partielle"]


@pytest.mark.parametrize("texte, elements", [
    ("*Le mémoire technique, en plus d’une présentation de la société, indiquera :\n1 - Les moyens humains : ceux du chantier.\n"
     "2 - La méthodologie : par tâche.\n3 - Le planning.\n", ["Les moyens humains", "La méthodologie", "Le planning", "Présentation de la société"]),
    ("Le mémoire technique, outre la présentation générale de l'entreprise, comportera :\n- les moyens humains ;\n- la méthodologie.\n",
     ["Présentation générale de l'entreprise", "Les moyens humains", "La méthodologie"]),
    ("Le mémoire technique, en plus de l'acte d'engagement, comportera :\n- les moyens humains ;\n- la méthodologie.\n",
     ["Les moyens humains", "La méthodologie"]),
])
def test_la_presentation_de_la_societe_dite_avant_la_liste(texte, elements):
    """Une liste numérotée garde les numéros de l'acheteur : la présentation vient après."""
    assert _lus(texte) == elements


# ── Le mémoire environnemental demandé par le cahier des clauses ──────────────

A_PART = ("11 - Développement durable\nL'entreprise détaillera dans un mémoire environnemental, sa démarche en termes de développement \n"
          "durable, la composition et la provenance des matériaux, ainsi que les moyens mis en place pour le traitement \ndes déchets. "
          "Il sera également indiqué la durabilité des équipements (durée de vie), la réparabilité des \néquipements.\n12 - Réception\n")


def test_un_memoire_environnemental_dit_dans_une_phrase_et_dans_celle_qui_suit():
    [liste] = _listes(A_PART)
    assert [p["libelle"] for p in liste["parties"]] == [
        "Sa démarche en termes de développement durable", "La composition et la provenance des matériaux",
        "Les moyens mis en place pour le traitement des déchets", "La durabilité des équipements (durée de vie)",
        "La réparabilité des équipements"]
    assert (liste["plan"], liste["memoire"], liste["partielle"]) == (False, False, True)       # une note à part ne donne pas le plan du mémoire


@pytest.mark.parametrize("phrase, elements", [
    ("les moyens humains, le tri, la collecte et l'évacuation des déchets, le planning.",
     ["Les moyens humains", "Le tri, la collecte et l'évacuation des déchets", "Le planning"]),
    ("les moyens humains, le planning et la gestion des déchets.", ["Les moyens humains", "Le planning", "La gestion des déchets"]),
    ("les mesures prévues pour le tri, l’évacuation et la traçabilité des déchets, la réduction des nuisances et la limitation des consommations "
     "et des transports, ainsi que les caractéristiques \nenvironnementales des produits proposés.",
     ["Les mesures prévues pour le tri, l’évacuation et la traçabilité des déchets", "La réduction des nuisances",
      "La limitation des consommations et des transports", "Les caractéristiques environnementales des produits proposés"]),
    ("la gestion des déchets, des fiches techniques et le planning.", ["La gestion des déchets", "Des fiches techniques", "Le planning"]),
    ("la méthodologie du chantier et des moyens humains, ainsi que le planning.", ["La méthodologie du chantier", "Des moyens humains", "Le planning"]),
    ("la méthodologie et le planning. Le candidat précisera également la provenance des enrobés.",
     ["La méthodologie", "Le planning", "La provenance des enrobés"]),
    ("la méthodologie et le planning. Il sera également remis l'attestation d'assurance, le bordereau des prix.", ["La méthodologie", "Le planning"]),
    ("la méthodologie et le planning. Le candidat précisera également la provenance des enrobés", ["La méthodologie", "Le planning"]),
])
def test_un_nom_sans_complement_reste_avec_la_suite_et_la_phrase_d_apres_complete(phrase, elements):
    assert _lus(f"Le mémoire technique précisera {phrase}") == elements


# ── Un cadre dont chaque titre dit ses points et ses pages, sans parenthèses ──

CADRE_POINTS_ET_PAGES = """Cadre de mémoire technique
Lots 03–05–07
VALEUR TECHNIQUE
Qualité des produits et matériaux – 10 points :
Description précise de la nature des ouvrages et de la qualité des matériaux
- Renseignements techniques portés dans l'offre (fiches techniques des matériaux)
- Tableau de synthèse des références de matériaux
TABLEAU ANNEXE MATERIAUX à compléter
Moyens humains et matériels affectés au chantier – 5 points : (3 pages maximum hors CV)
L’entreprise apportera notamment les justifications suivantes :
- Effectifs affectés à l’opération
- Les moyens matériels proposés pour cette opération
………………………………………………………………………………
VALEUR ENVIRONNEMENTALE

Prévention, gestion (tri) et valorisation des déchets sur chantier - 5 points (2 pages maximum)
………………………………………………………………………………
………………………………………………………………………………
Gestion et prévention des nuisances\xa0- 5 points (3 pages maximum)
Moyens mis en place pour minimiser les nuisances pour le voisinage (poussière, bruit, stockage…)
………………………………………………………………………………
"""


def test_un_cadre_dont_les_titres_disent_leurs_points_apres_un_tiret():
    """Vu sur un vrai marché de 18 lots : seules les puces étaient lues. Deux parties notées sans puce, dix points, n'étaient pas au plan."""
    [liste] = _listes(CADRE_POINTS_ET_PAGES, cadre=True)
    assert [(p["libelle"], len(p["sous"])) for p in liste["parties"]] == [
        ("Qualité des produits et matériaux", 2), ("Moyens humains et matériels affectés au chantier", 2),
        ("Prévention, gestion (tri) et valorisation des déchets sur chantier", 0), ("Gestion et prévention des nuisances", 0)]
    assert not [p for p in liste["parties"] for d in (p, *p["sous"]) if "…………" in str(d["details"]) or "ENVIRONNEMENTALE" in str(d["details"])]


def test_leurs_limites_de_pages_se_lisent_par_chapitre():
    from services.limite_pages import limite_par_chapitre
    from services.plan_chapitres import titre_court
    [liste] = _listes(CADRE_POINTS_ET_PAGES, cadre=True)
    limite = limite_par_chapitre(liste["parties"], lambda titre: titre_court(titre, exact=True))
    assert [(f["nom"][:12], f["pages"]) for f in limite["fichiers"]] == [("Moyens humai", 3), ("Prévention, ", 2), ("Gestion et p", 3)]


@pytest.mark.parametrize("titre, parties", [
    ("Prévention, gestion (tri) et valorisation des déchets", {"partie_b.dechets"}), ("Gestion et prévention des nuisances", {"partie_b.environnement"}),
    ("Prévention des risques et des nuisances", {"partie_b.securite", "partie_b.environnement"}), ("Plan de prévention", {"partie_b.securite"}),
    ("Prévention, hygiène et sécurité", {"partie_b.securite"}),
])
def test_prevenir_des_dechets_n_est_pas_la_securite(titre, parties):
    from services.sujets_memoire import sujets
    assert {s.principale for s in sujets(titre)} == parties


def test_un_nom_qui_vient_apres_concernant_se_lit_en_entier():
    """« Moyens spécifiques proposés concernant » : le chapitre s'arrêtait là, sans dire quoi."""
    [liste] = _listes("Un mémoire justificatif détaillant notamment les éléments suivants :\n- Installation de chantier : clôture, zones de stockage.\n"
                      "- Moyens spécifiques concernant : la Propreté, la Sécurité et l’Hygiène du chantier : matériel et procédure\nenvisagés, gestion des déchets.\n"
                      "- Choix des matériaux proposés.\nArticle 8")
    assert [(p["libelle"], p["details"]) for p in liste["parties"]] == [
        ("Installation de chantier", "clôture, zones de stockage."),
        ("Moyens spécifiques concernant la Propreté, la Sécurité et l’Hygiène du chantier", "matériel et procédure envisagés, gestion des déchets."),
        ("Choix des matériaux proposés", "")]


@pytest.mark.parametrize("objet, lue", [("le contenu de la variante", False), ("le contenu des PSE", False), ("les choix de l'entreprise", True)])
def test_ce_que_veut_le_dossier_d_une_variante_n_est_pas_le_plan(objet, lue):
    texte = (f"- Le mémoire technique dans lequel le candidat détaillera tous les éléments techniques permettant de valider {objet} "
             "(fiches techniques des matériaux et produits mis en œuvre et les schémas de principe et détails de mise en œuvre).\nArticle 7")
    assert bool(_listes(texte)) is lue


def test_un_chapitre_pour_chaque_option_n_est_pas_une_liste_du_plan():
    assert _listes("Ajouter un chapitre spécifique à chaque PSE dans le mémoire technique comprenant : les fiches techniques des matériaux, les schémas de principe "
                   "et les moyens humains.\nArticle 7") == []


_AGREMENT = (":\n- des bordures et pavés, un mois avant leur pose ;\n- des graves traitées (mémoire justificatif comportant : formulation, origine des matériaux, "
             "moyens de contrôle, méthodologie de mise en œuvre)\n5.4. Points d'arrêt")


@pytest.mark.parametrize("annonce, lue", [
    ("L'entrepreneur présentera au maître d'œuvre, un mois avant la mise en\nœuvre des produits, ce qui concerne l'agrément ", False),
    ("L'entrepreneur fournit, pendant la période de préparation, les dossiers ", False),
    ("Le candidat joint à son offre, comme il le ferait avant la mise en œuvre des produits, les pièces ", True), ("L'entreprise remet les pièces ", True)])
def test_le_memoire_d_un_produit_a_agreer_n_est_pas_celui_de_l_offre(annonce, lue):
    """Pays d'Iroise : le dossier d'agrément d'un enrobé, demandé au chantier, ajoutait « Liant » et « Classe de centrale » au plan du mémoire."""
    assert bool(_lus(f"5.3. Agrément des produits\n{annonce}{_AGREMENT}")) is lue


_GRILLE = "Critères\tPondération\n1-Prix\t50 pts\n2-Valeur technique\t40 pts\n2.1- Moyens humains affectés\t30 pts\n2.2- Méthodologie des travaux\t9 pts\n" \
          "2.3- Respect du nombre de pages\t1 pt\n3-Valeur environnementale\t10 pts\n3.1- Gestion des déchets\t10 pts\n"


def test_les_cases_du_cadre_plutot_que_la_grille_qui_les_annonce():
    """Les chapitres de la grille, les rubriques telles que l'acheteur les fait remplir : avec leurs consignes, sans le critère de forme."""
    [lue] = _listes(_GRILLE + "2.1 - Indiquer les moyens humains\nPrécisez les habilitations.\n2.2 - Préciser la méthodologie\n3.1 - Gestion des déchets\nMesures du SOSED ?\n", cadre=True)
    assert [(p["numero"], p["libelle"], [(s["numero"], s["libelle"]) for s in p["sous"]]) for p in lue["parties"]] == [
        ("2", "Valeur technique", [("2.1", "Indiquer les moyens humains"), ("2.2", "Préciser la méthodologie")]),
        ("3", "Valeur environnementale", [("3.1", "Gestion des déchets")])]
    assert [s["details"].split("\n")[-1] for p in lue["parties"] for s in p["sous"]] == ["Précisez les habilitations.", "", "Mesures du SOSED ?"]


@pytest.mark.parametrize("plus_bas", ["", "2.1 - Adresse du siège\n2.2 - Date et signature\n", "2.1 - Indiquer les moyens humains\n"])
def test_une_grille_que_rien_ne_reprend_reste_le_plan(plus_bas):
    """Rien dessous, d'autres sujets sous les mêmes numéros, ou un seul sur trois."""
    [lue] = _listes(_GRILLE + plus_bas, cadre=True)
    assert [s["numero"] for p in lue["parties"] for s in p["sous"]][:3] == ["2.1", "2.2", "3.1"]
    assert lue["parties"][0]["sous"][0]["libelle"] == "Moyens humains affectés"


_TETE_DE_CADRE = "Extension du groupe scolaire du Port\n– Site de la Criée à Portville\n\nCADRE DE MEMOIRE {}\n\nLe candidat répond directement sur le document.\n"


def test_un_cadre_range_par_sous_criteres_notes_suit_les_sous_criteres():
    """Brest : « Sous- critère n° 1 (5 points) : … », le barème devant le titre ; le plan suivait les puces écrites dessous, et le lieu de
    l'opération, sous un tiret en tête, en était la première rubrique."""
    [lue] = _listes(_TETE_DE_CADRE.format("TECHNIQUE") +
                    "Sous- critère n° 1 (5 points) : Qualité de la présentation de l’offre\n- Le cadre de DPGF sera remis rempli ;\n- Le présent cadre de mémoire sera remis renseigné\n"
                    "Sous-critère n° 2 (15 points) : Les moyens humains et matériels\n- Organigramme du chantier\n- Engins et échafaudages\n"
                    "Sous-critère n° 3 (25 points)\xa0: Méthodologie\n- Modes opératoires\n- Phasage en site occupé\n", cadre=True)
    assert [(p["numero"], p["libelle"]) for p in lue["parties"]] == [
        ("1", "Qualité de la présentation de l’offre"), ("2", "Les moyens humains et matériels"), ("3", "Méthodologie")]
    assert lue["parties"][1]["details"] == "- Organigramme du chantier\n- Engins et échafaudages"
    assert [[s["libelle"] for s in p["sous"]] for p in lue["parties"]][:2] == [[], ["Organigramme du chantier", "Engins et échafaudages"]]     # « sera remis renseigné » : rien à y écrire


def test_le_lieu_de_l_operation_au_dessus_du_titre_n_est_pas_une_rubrique():
    puces = ["les catégories de déchets rencontrées", "les modalités de tri sur le chantier", "les filières de recyclage"]
    [lue] = _listes(_TETE_DE_CADRE.format("ENVIRONNEMENTAL") + "La réponse doit préciser :\n" + "".join(f"- {p}\n" for p in puces), cadre=True)
    assert [p["libelle"].lower() for p in lue["parties"]] == puces


@pytest.mark.parametrize("brut, titre", [
    ("(15 points) : Les moyens humains", "Les moyens humains"), ("(25 pts) Méthodologie", "Méthodologie"),
    ("Performance environnementale (5 points) : gestion des déchets", "Performance environnementale : gestion des déchets"),
    ("Contrôle (3 points d'arrêt) : support", "Contrôle (3 points d'arrêt) : support")])
def test_le_bareme_n_est_pas_dans_le_titre(brut, titre):
    assert pa.libelle(brut) == titre


def test_les_exemples_d_une_rubrique_redits_par_l_analyse_ne_sont_pas_des_rubriques():
    """Morlaix : « … (prélèvements, mise en œuvre, surplus, réemploi, déchets) », les mots de l'IA sur une rubrique du règlement, ouvraient les
    parties « Prélèvements » et « Surplus »."""
    rubrique = "Mesures prises sur le chantier pour la protection de l’environnement"
    reglement = {"texte": f"Le mémoire technique comprendra :\n- Méthodologie d’exécution ;\n- {rubrique} ;\n- Planning d’intervention.\n",
                 "source": {"type": "champ", "document": "RC.pdf", "page": None}}
    relevee = {"texte": "Décrire dans le mémoire les mesures de protection de l'environnement (prélèvements, surplus, réemploi, déchets).",
               "source": {"type": "exigence", "id": "1", "document": "RC.pdf", "page": 8, "extrait": f"{rubrique} ;"}}
    assert [len(l["parties"]) for l in pa.listes_du_memoire([reglement, relevee])] == [3]
    ailleurs = {**relevee, "source": {**relevee["source"], "document": "CCAP.pdf"}}
    autre_passage = {**relevee, "source": {**relevee["source"], "extrait": "Le mémoire dira les prélèvements, les surplus, le réemploi et les déchets"}}
    for garde in (ailleurs, autre_passage):
        assert [len(l["parties"]) for l in pa.listes_du_memoire([reglement, garde])] == [3, 4], "ce que la pièce n'a pas déjà dit reste demandé"


_SIX_POINTS = "Le mémoire technique comprendra :\n1. Méthodologie d'exécution ;\n2. Matériel proposé ;\n3. Planning d'intervention.\n"


def test_l_article_suivant_n_est_pas_sous_le_dernier_point():
    """Morlaix : après le point « 6. » de l'article 6.1, l'article « 6.2 - Visites sur site » (et le téléphone à appeler) passait pour sa sous-rubrique."""
    [lue] = _listes(_SIX_POINTS + "Les fiches techniques des produits proposés par le candidat Non\n\n\nLe candidat déclare ses sous-traitants dans son offre.\n\n"
                    "3.2 - Visites sur site\nLa visite est recommandée.\nContact :\nUne personne, 02 00 00 00 00\n")
    assert [(p["libelle"], p["details"], p["sous"]) for p in lue["parties"]][-1] == ("Planning d'intervention", "", [])


def test_l_article_suivant_termine_la_liste_sans_rangee_signee():
    [lue] = _listes(_SIX_POINTS + "3.2 - Visites sur site\nLa visite est recommandée.\n")
    assert (lue["parties"][-1]["details"], lue["parties"][-1]["sous"]) == ("", [])


def test_des_sous_numeros_dans_l_ordre_restent_sous_leur_point():
    [lue] = _listes(_SIX_POINTS + "3.1 Planning des approvisionnements\n3.2 Planning des travaux\n")
    assert [s["libelle"] for s in lue["parties"][-1]["sous"]] == ["Planning des approvisionnements", "Planning des travaux"]
    [lue] = _listes(_SIX_POINTS + "3.1 Planning des approvisionnements\n3.3 Planning des travaux\n")
    assert len(lue["parties"][-1]["sous"]) == 2, "un sous-numéro sauté, la liste continue"
    [lue] = _listes(_SIX_POINTS + "Il dira aussi :\n- les délais de commande, oui ou non tenus\n")
    assert "délais de commande" in str(lue["parties"][-1]), "une phrase qui dit « oui ou non » n'est pas une rangée du tableau des pièces"


CCTP_ET_SA_LISTE = ("14. Mémoire technique\nL'entreprise joindra un mémoire technique à son offre.\nLe mémoire technique devra notamment préciser :\n"
                    "- la compréhension du projet et des contraintes d'exécution ;\n- l'organisation générale du chantier ;\n- les moyens humains affectés à l'opération.\n")


@pytest.mark.parametrize("piece, resume, extrait, attendus", [
    ("CCTP.pdf", "compréhension du projet, organisation du chantier, moyens humains", "Le mémoire technique devra notamment préciser :",
     ["La compréhension du projet et des contraintes d'exécution", "L'organisation générale du chantier", "Les moyens humains affectés à l'opération"]),
    # le règlement écrit la même phrase, devant une autre liste
    ("RC.pdf", "références de chantiers, planning détaillé, gestion des déchets", "Le mémoire technique devra notamment préciser :", 6),
    # l'IA en a lu davantage que la pièce n'en donne ici : sa liste reste
    ("CCTP.pdf", "compréhension du projet, organisation du chantier, moyens humains, références de chantiers", "Le mémoire technique devra notamment préciser :", 7),
    # elle cite une autre phrase
    ("CCTP.pdf", "références de chantiers, planning détaillé, gestion des déchets", "Le mémoire technique comprendra aussi trois volets :", 6)])
def test_la_liste_que_l_ia_resume_n_est_pas_demandee_deux_fois(piece, resume, extrait, attendus):
    """Le plan avait deux chapitres « Compréhension du projet », l'un des mots de l'IA, l'autre de ceux de l'acheteur."""
    listes = pa.listes_du_memoire([
        {"texte": f"Le mémoire technique doit préciser : {resume}.", "source": {"type": "exigence", "id": "e1", "document": piece, "page": 10, "extrait": extrait}},
        {"texte": CCTP_ET_SA_LISTE, "plan": False, "source": {"type": "champ", "document": "CCTP.pdf", "page": None}}])
    libelles = [p["libelle"] for liste in listes for p in liste["parties"]]
    assert (libelles if isinstance(attendus, list) else len(libelles)) == attendus


@pytest.mark.parametrize("phrase, attendus", [
    # la phrase a dit ce qu'elle demande : les puces d'après sont les articles suivants du contrat
    ("Le titulaire indiquera les zones de dépôt provisoire des déblais en excédent dans son mémoire \ntechnique", 0),
    ("Le titulaire précisera l'organisation suivante dans son mémoire technique", 3),
    ("Contenu du mémoire technique", 3)])
def test_les_articles_du_contrat_ne_sont_pas_des_chapitres(phrase, attendus):
    texte = f"■ Lieux de dépôt des déblais :\n{phrase}\n ■ Organisation du chantier :\n ■ Provenance des matériaux et produits :\n ■ Suivi de chantier :\n"
    listes = pa.listes_du_memoire([{"texte": texte, "plan": False, "source": {"type": "champ", "document": "CCAP.pdf", "page": None}}])
    assert sum(len(liste["parties"]) for liste in listes) == attendus


def test_un_renvoi_a_l_article_n_est_pas_une_liste():
    """Un tableau des pièces de l'offre : « Mémoire technique contenant les éléments fixés à l'article 4 », et les rangées d'après."""
    texte = ("Document Descriptif\nMémoire technique Mémoire technique contenant les éléments fixés à l’article 4 pour l'appréciation de \nla valeur technique\n"
             "Planning Planning\nSchéma Organisationnel de Gestion \net d'Elimination des Déchets \n(SOGED)\nSchéma Organisationnel de Gestion et d'Elimination des Déchets (SOGED)\n")
    assert pa.listes_du_memoire([{"texte": texte, "source": {"type": "champ", "document": "RC.pdf", "page": None}}]) == []
