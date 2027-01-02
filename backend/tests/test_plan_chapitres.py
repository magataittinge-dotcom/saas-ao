"""Le plan du mémoire suit celui de l'acheteur : ses rubriques en chapitres, dans son ordre et sous ses titres. Textes inventés."""
import io

import pytest

from schemas.plan_memoire import PlanMemoireIn
from services import plan_chapitres as pc
from services import plan_memoire as pm
from services.document_processor import texte_docx
from services.notes_remises import du_memoire
from services.parties_annoncees import listes_du_memoire, parties_des_listes, une_demande
from services.sujets_memoire import sujets
from tests.annonces_memoire import ANNONCES, CADRES
from tests.cadre_fabrique import ENVIRONNEMENT, TECHNIQUE, cadre, cadre_par_critere

CADRE = CADRES[0][1]                  # trois rubriques, la première avec trois analyses en tirets
CANEVAS = CADRES[1][1]                # cinq rubriques, sous-rubriques numérotées
REGLEMENT = ("Le mémoire technique comprendra :\n- les moyens humains affectés au chantier ;\n- la méthodologie ;\n"
             "- le planning.\nArticle 7. Jugement")


def _listes(texte, cadre=False, **plus):
    return listes_du_memoire([{"texte": texte, "source": {"document": "Cadre.docx" if cadre else "RC.pdf"}, "cadre": cadre, **plus}])


def _chapitres(plan):
    """{identifiant: titre} des chapitres du mémoire : ceux dont une partie au moins est gardée."""
    return pm.chapitres_du_plan([p for p in plan if not p["retiree"]])


def _gardees(plan):
    """[(titre du chapitre, [(clé, titre) de ses parties gardées])]"""
    return [(titre, [(p["cle"], p["titre"]) for p in plan if p["chapitre"]["id"] == i and not p["retiree"]])
            for i, titre in _chapitres(plan).items()]


# ── De quoi parle une rubrique ────────────────────────────────────────────────

@pytest.mark.parametrize("titre, cles", [
    ("Les moyens humains et matériels affectés au chantier", ["partie_c.effectifs", "partie_c.materiels"]),
    ("Moyens matériels et humains", ["partie_c.materiels", "partie_c.effectifs"]),                    # dans l'ordre du titre
    ("Moyens", ["partie_c.effectifs", "partie_c.materiels"]),
    ("Moyens apportés par les sous-traitants", ["partie_a.fournisseurs"]),
    ("Moyens mis en œuvre pour la sécurité", ["partie_b.securite"]),
    ("Hygiène et sécurité des ouvriers", ["partie_b.securite"]),
    ("Nombre de salariés affectés à chaque tâche", ["partie_c.effectifs"]),
    ("Organigramme avec le rôle de chacun", ["partie_a.organigramme", "partie_a.roles_missions"]),
    ("Mode opératoire et organisation du chantier", ["partie_c.methodologie", "partie_b.demarrage"]),
    ("Les moyens réservés à l'exécution des travaux", ["partie_c.effectifs", "partie_c.materiels"]),   # pas de méthode ici
    ("Provenance des matériaux", ["partie_a.fournisseurs"]),
    ("Les références des fournisseurs correspondants", ["partie_a.fournisseurs"]),
    ("Références similaires", ["partie_a.references"]),
    ("Réception et levée des réserves", ["partie_c.gpa"]),
    ("Procédés et moyens d'exécution envisagés", ["partie_c.methodologie", "partie_c.materiels"]),
    ("Phasage des interventions", ["partie_c.methodologie"]),
    ("Organisation et gestion des interventions y compris les urgences", ["partie_c.methodologie"]),    # un marché d'entretien
    ("Prise en charge des bons de commande", ["partie_c.methodologie"]),
    ("Organisation et gestion du SAV", ["partie_c.gpa"]), ("Organisation pour assurer la garantie de parfait achèvement", ["partie_c.gpa"]),
    ("Organisation du chantier et SAV", ["partie_b.demarrage", "partie_c.gpa"]),
    ("Gestion des déchets", ["partie_b.dechets"]),
    ("Coordination inter-entreprises", ["partie_b.interlocuteur"]),
    ("Bonne tenue et propreté du chantier", ["partie_b.dechets"]),
    # ce que l'acheteur veut savoir est après « pour »
    ("Méthodologie de votre entreprise pour gérer les déchets", ["partie_b.dechets"]),
    ("Dispositions mises en place pour limiter la pollution des sols", ["partie_c.mesures_environnementales"]),
    ("Mesures prises pour protéger la faune", ["partie_c.mesures_environnementales"]),
    ("Méthodologie retenue pour atteindre les objectifs", ["partie_c.methodologie"]),                 # rien de plus précis après
    ("Méthodologie d'exécution des travaux pour tenir les délais", ["partie_c.methodologie", "partie_c.delai"]),
    ("Références de chantiers de complexité équivalente", ["partie_a.references"]),
    ("Références de complexité équivalente", ["partie_a.references"]),
    # le candidat lui-même : ce que ses clients attestent ; ni la qualité d'un ouvrage, ni les CV de ses équipes
    ("Qualité du candidat et capacité professionnelle : attestations de clients de parfaite exécution pour les mêmes missions", ["partie_a.references"]),
    ("Certificats de capacité", ["partie_a.references"]), ("Références du candidat", ["partie_a.references"]),
    ("Expérience du candidat sur des opérations similaires", ["partie_a.references"]),
    ("Expériences démontrées sur CV des personnes affectées aux projets et des sous-traitants", ["partie_a.roles_missions"]),
    ("Expérience des compagnons", ["partie_c.effectifs"]), ("Fournisseurs et sous-traitants", ["partie_a.fournisseurs"]),
    # « qualité » de la réponse : la note, pas le contrôle des ouvrages
    ("Qualité et pertinence de la méthodologie", ["partie_c.methodologie"]),
    ("Qualité des moyens matériels", ["partie_c.materiels"]),
    ("Qualité environnementale des engins et véhicules", ["partie_c.mesures_environnementales", "partie_c.materiels", "partie_a.vehicules"]),
    # les équipements que l'entreprise pose et laisse, ou les siens
    ("Valeur technique des équipements mis en œuvre", ["partie_a.fournisseurs"]),
    ("Caractéristiques techniques des équipements", ["partie_a.fournisseurs"]),
    ("Liste des équipements installés", ["partie_a.fournisseurs"]),
    ("Équipements installés sur le chantier", ["partie_c.materiels"]),
    ("Équipements de chantier", ["partie_c.materiels"]),
    ("Moyens et équipements mis en œuvre", ["partie_c.effectifs", "partie_c.materiels"]),
    ("Qualité des ouvrages", ["partie_b.qualite_ouvrages"]),
    ("Qualité et sécurité", ["partie_b.qualite_ouvrages", "partie_b.securite"]),
    ("Historique de l'entreprise", ["partie_a.historique"]),
    ("Protection du monument historique", []),
    ("Moyens prévus pour réaliser les travaux", ["partie_c.effectifs", "partie_c.materiels"]),
    ("Moyens prévus pour la protection des existants", []),
    ("Un dispositif de suivi connecté du chantier", []),
    ("Analyse des contraintes et difficultés du site occupé", []),
    ("Variantes", []),
    ("La durabilité des équipements (durée de vie prévue)", []),
    ("Réparabilité des équipements", []),
    ("La durée de disponibilité des pièces de rechange", []),
    ("Durée des travaux", ["partie_c.delai"]),
    ("Préparation des supports", []), ("Préparation superficielle des sols", []), ("Préparation du chantier", ["partie_b.demarrage"]),
    ("La période de préparation", ["partie_b.demarrage"]),
    ("Pertinence de matériaux ou procédés à faible impact environnemental", ["partie_a.fournisseurs", "partie_c.mesures_environnementales"]),
    ("Exécution des travaux dans le respect de l'environnement", ["partie_c.mesures_environnementales"]),
    ("Procédés d'exécution", ["partie_c.methodologie"]), ("Exécution des travaux", ["partie_c.methodologie"]),
    ("Garantie des fournitures", ["partie_a.fournisseurs"]), ("Garantie de parfait achèvement", ["partie_c.gpa"]),
    # le chantier, pas la flotte ; les produits, pas les chantiers passés ni les engins
    ("Stationnement véhicules", []), ("Circulation des véhicules", []), ("Matériel et véhicules", ["partie_c.materiels", "partie_a.vehicules"]),
    ("Références, caractéristiques et provenance des plantations, fournitures, équipement", ["partie_a.fournisseurs"]),
    ("Références et matériel", ["partie_a.references", "partie_c.materiels"]),
])
def test_de_quoi_parle_une_rubrique(titre, cles):
    assert [s.principale for s in sujets(titre)] == cles


def test_deux_mots_pour_un_meme_sujet_gardent_le_plus_large():
    for titre in ("Effectifs et moyens humains", "Moyens humains et effectifs"):
        assert [s.gardees for s in sujets(titre)] == [("partie_a.organigramme", "partie_a.roles_missions", "partie_c.effectifs")]


def test_de_deux_chapitres_sur_un_sujet_celui_qui_en_parle_le_mieux_le_prend():
    """Vu : la partie « Traitement des déchets » allait à « La propreté du chantier », qui vient d'abord, et « Gérer les déchets » n'avait
    ni ses consignes ni ses fiches."""
    texte = ("1- La propreté du chantier et les accès\n2- L'information des riverains\n3- Méthodologie de votre entreprise pour limiter les nuisances\n"
             "4- Méthodologie de votre entreprise pour gérer les déchets\n5- Planning\n")
    gardees = dict(_gardees(pc.proposer([], _listes(texte, cadre=True))))
    assert [cle for cle, _titre in gardees["Méthodologie de votre entreprise pour gérer les déchets"]] == ["partie_b.dechets"]
    assert [cle for cle, _titre in gardees["Méthodologie de votre entreprise pour limiter les nuisances"]] == ["partie_b.environnement"]
    [(cle, _titre)] = gardees["La propreté du chantier et les accès"]
    assert ".ajout_" in cle


def test_l_organisation_d_un_chantier_dit_aussi_qui_le_fait():
    """Critère réel, 15 % de la note : « Le mode opératoire et l'organisation ». Le mémoire n'y disait rien de l'équipe."""
    def cles(texte: str) -> dict[str, list[str]]:
        return {titre: [cle for cle, _nom in parties] for titre, parties in _gardees(pc.proposer([], _listes(texte, cadre=True)))}

    seule = cles("1. Mode opératoire et organisation\n2. Planning\n3. Traitement des déchets\n")
    assert seule["Mode opératoire et organisation"] == ["partie_c.methodologie", "partie_b.demarrage", "partie_c.effectifs"]
    a_cote = cles("1. Mode opératoire et organisation\n2. Moyens humains\n3. Planning\n")
    assert "partie_c.effectifs" not in a_cote["Mode opératoire et organisation"] and "partie_c.effectifs" in a_cote["Moyens humains"]


def test_a_mots_egaux_le_premier_chapitre_garde_le_sujet():
    texte = "1. Moyens humains\n2. Encadrement et personnel\n3. Planning\n"
    gardees = dict(_gardees(pc.proposer([], _listes(texte, cadre=True))))
    assert "partie_c.effectifs" in [cle for cle, _titre in gardees["Moyens humains"]]


# ── Titres ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("libelle, titre", [
    ("Les moyens humains", "Moyens humains"),
    ("L'organigramme du chantier", "Organigramme du chantier"),
    ("Les moyens humains (compris organigramme et compétences) et matériels spécifiquement dédiés au chantier pour assurer le bon déroulement des…",
     "Moyens humains et matériels spécifiquement dédiés au chantier"),
    ("La complétude du plan d’action environnementale", "Plan d’action environnementale"),
    ("Les moyens humains affectés au chantier", "Moyens humains affectés au chantier"),
    ("Des indications concernant la provenance des principales fournitures et, éventuellement, les coordonnées des fabricants",
     "Provenance des principales fournitures"),
    ("La documentation comprenant éventuellement des photos et description des fournitures que le fournisseur se propose de…",
     "Documentation comprenant éventuellement des photos et description des fournitures"),
    ("Une note indiquant les principales mesures prévues pour la sécurité", "Principales mesures prévues pour la sécurité"),
    ("La présentation d'une liste de chantiers comparables", "Liste de chantiers comparables"),
    ("La présentation des équipes", "Présentation des équipes"),
    ("Un programme d'exécution des ouvrages indiquant de façon sommaire la durée prévisionnelle des différentes phases du…",
     "Programme d'exécution des ouvrages"),
    ("Des plans d'ensemble", "Plans d'ensemble"),
    ("Le planning détaillé par phase, avec chemin critique, cadences, effectifs par tâche et interfaces avec les…", "Planning détaillé par phase"),
    ("Un organigramme des personnes affectées au chantier avec leur CV, indiquant leur qualification, expérience sur des…",
     "Organigramme des personnes affectées au chantier avec leur CV"),
    ("Les données de traçabilité des déchets mentionnant les destinations, natures et tonnages de tout le lot", "Données de traçabilité des déchets"),
    ("La qualité des outils et des données qui seront transmises à l'acheteur pour suivre les résultats des actions", "Qualité des outils et des données"),
    ("Le candidat précisera les moyens humains", "Moyens humains"),
    ("L'entreprise devra obligatoirement joindre un planning détaillé", "Planning détaillé"),
    ("Le candidat fournit une note sur la gestion des déchets", "Gestion des déchets"),
    ("L'entreprise et ses moyens", "Entreprise et ses moyens"),
    ("La composition et la provenance des matériaux", "Composition et provenance des matériaux"),
    ("Le tri, la collecte et l’évacuation des déchets", "Tri, collecte et évacuation des déchets"),
    ("La méthodologie et le planning", "Méthodologie et planning"),
    ("La réponse à ses contraintes", "Réponse aux contraintes"),
    ("La gestion de ses déchets", "Gestion des déchets"),
    ("La réparabilité des équipements (indiquer la durée de disponibilité des pièces de rechange)", "Réparabilité des équipements"),
    ("Le planning (détaillé)", "Planning (détaillé)"),
    # une énumération entre parenthèses, au milieu de la phrase ou coupée avant sa fin
    ("Une note détaillant les moyens humains (nombre, rôle, compétences, expériences…) et matériels prévus pour la…", "Moyens humains et matériels"),
    ("Une note détaillant les moyens humains (nombre, rôle, compétences, expériences, formations, habilitations, ancienneté…",
     "Moyens humains"),
    ("Les moyens prévus pour la protection des existants", "Moyens prévus pour la protection des existants"),
    ("Décrire la gestion des accès", "Gestion des accès"),
    # Plérin : deux titres en un ; un tiret dans un titre de longueur ordinaire y reste
    ("Méthodologie – organisation pour la réalisation des prestations - Phasage à préciser en lien avec les contraintes de la route",
     "Méthodologie – organisation pour la réalisation des prestations"),
    ("Moyens humains et matériels affectés à la prestation en phase réalisation pour respect des délais contractuels",
     "Moyens humains et matériels affectés à la prestation en phase réalisation"),
    ("Organisation du chantier - Phasage des interventions - Coordination inter-entreprises",
     "Organisation du chantier - Phasage des interventions - Coordination inter-entreprises"),
])
def test_une_phrase_du_reglement_devient_un_titre(libelle, titre):
    assert pc.titre_court(libelle) == titre


def test_les_titres_du_cadre_sont_gardes_mot_pour_mot():
    for libelle in ("Les moyens humains", "Planning des travaux (tenue ou réduction des délais)",
                    "Moyens mis en œuvre, par l'entreprise et ses sous-traitants, pour la santé et la sécurité sur le chantier"):
        assert pc.titre_court(libelle, exact=True) == libelle
    coupe = "La gestion des déchets du chantier, leur tri, leur évacuation et la traçabilité assurée par les bordereaux BSDD et…"
    assert pc.titre_court(coupe, exact=True) == "La gestion des déchets du chantier, leur tri"     # jamais « … » dans le mémoire


# ── La liste qui donne le plan ────────────────────────────────────────────────

def test_le_cadre_joint_l_emporte_sur_le_reglement():
    listes = _listes(REGLEMENT) + _listes(CADRE, cadre=True)
    assert pc.liste_du_plan(listes) is listes[1]
    assert pc.liste_du_plan(listes[:1]) is listes[0]


def test_une_piece_technique_ne_donne_pas_le_plan():
    assert pc.liste_du_plan(_listes(REGLEMENT, plan=False)) is None
    assert pc.proposer([], _listes(REGLEMENT, plan=False)) is None


def test_la_liste_du_memoire_passe_avant_celle_d_une_note():
    note = "Une note {} comprendra :\n- le tri des déchets ;\n- les nuisances ;\n- le transport des matériaux.\nArticle 3"
    listes = _listes(note.format("technique")) + _listes(REGLEMENT)
    assert [l["memoire"] for l in listes] == [False, True]
    assert pc.liste_du_plan(listes) is listes[1]
    assert pc.liste_du_plan(listes[:1]) is listes[0]                   # « note technique » : le mémoire sous un autre nom
    a_part = _listes(note.format("environnementale"))
    assert pc.liste_du_plan(a_part) is None                             # elle ne dit rien du reste du mémoire
    assert "Le tri des déchets" in [p["libelle"] for p in parties_des_listes(a_part)]


NOTE = ("Une note environnementale comprendra :\n- les données de traçabilité des déchets mentionnant les destinations, natures et tonnages de l'ensemble du lot ;\n"
        "- les émissions de gaz à effet de serre liées au transport ;\n- la qualité des outils et des données qui seront transmises à l'acheteur pour suivre les "
        "résultats des actions.\nArticle 3")


def test_une_note_a_remettre_a_part_a_son_chapitre():
    """Éparpillés dans les chapitres du mémoire (les émissions avec les moyens humains), ses points ne feraient pas une note : elle s'en tire."""
    parties = pc.proposer([], _listes(REGLEMENT) + _listes(NOTE))
    chapitres = dict(_gardees(parties))
    assert list(chapitres)[-1] == "Note environnementale" and chapitres["Note environnementale"] == [
        ("partie_b.dechets", "Données de traçabilité des déchets"), ("partie_c.mesures_environnementales", "Émissions de gaz à effet de serre liées au transport"),
        (next(cle for cle, _t in chapitres["Note environnementale"] if "ajout_" in cle), "Qualité des outils et des données")]      # pas « Qualité des ouvrages »
    assert PlanMemoireIn(parties=[{k: p[k] for k in ("cle", "titre", "retiree", "attendue", "chapitre")} for p in parties])       # l'écran le renvoie tel quel
    ecrit = {"_plan": {"parties": [{"partie": p["cle"].split(".")[0], "sous_cle": p["cle"].split(".")[1], "titre": p["titre"], "chapitre": {**p["chapitre"], "numero": "1"},
                                    "numero": str(n)} for n, p in enumerate(parties) if not p["retiree"]]}}
    for p in ecrit["_plan"]["parties"]:
        ecrit.setdefault(p["partie"], {})[p["sous_cle"]] = f"Texte de {p['sous_cle']}."
    note = du_memoire(ecrit, "Note environnementale")
    assert [p["titre"] for p in note["_plan"]["parties"]] == [titre for _cle, titre in chapitres["Note environnementale"]]


@pytest.mark.parametrize("suite, details", [
    ("■ Remise des offres électroniques :\nLes candidats doivent satisfaire aux prérequis du profil d'acheteur.", ""),
    ("■ Outils de relevé :\nUn tableau par chantier.", "- Outils de relevé :\nUn tableau par chantier.")])
def test_l_article_qui_suit_la_liste_n_est_pas_un_detail_de_son_dernier_point(suite, details):
    texte = f"La note environnementale indiquera :\n- la gestion des déchets ;\n- le bilan des émissions de gaz à effet de serre ;\n- la qualité des données\n{suite}\n"
    assert [p["details"] for p in _listes(texte)[0]["parties"]] == ["", "", details]


@pytest.mark.parametrize("liste", [
    {"texte": "Le mémoire technique comprendra :\n- les moyens humains ;\n- la méthodologie ;\n- la gestion des déchets et de l'environnement.\nArticle 7"},
    {"texte": "1. Moyens humains\nVos équipes.\n2. Méthodologie\nVotre méthode.\n3. Planning\n", "cadre": True}])
def test_le_memoire_qui_parle_deja_d_environnement_ou_le_cadre_impose_range_ses_points(liste):
    """Le même sujet n'a pas deux chapitres, et rien ne s'ajoute au cadre de l'acheteur."""
    parties = pc.proposer([], _listes(liste["texte"], cadre=liste.get("cadre", False)) + _listes(NOTE))
    assert "Note environnementale" not in dict(_gardees(parties))
    assert {"partie_b.dechets", "partie_c.mesures_environnementales"} <= {p["cle"] for p in parties if not p["retiree"]}


def test_deux_rubriques_font_un_cadre_mais_pas_un_plan_de_reglement():
    deux = "1. Moyens humains\nVos équipes.\n2. Méthodologie\nVotre méthode."
    assert len(_chapitres(pc.proposer([], _listes(deux, cadre=True)))) == 2
    phrase = "Le mémoire technique comprendra :\n- les moyens humains ;\n- la méthodologie.\nArticle 7"
    assert len(_listes(phrase)[0]["parties"]) == 2 and pc.proposer([], _listes(phrase)) is None


# ── Le rangement ──────────────────────────────────────────────────────────────

def test_les_rubriques_du_cadre_dans_son_ordre_avec_ses_titres():
    assert _gardees(pc.proposer([], _listes(CADRE, cadre=True))) == [
        ("Mode opératoire et conduite du chantier", [
            ("partie_c.methodologie", "Mode opératoire et conduite du chantier"),                 # l'introduction du chapitre
            ("partie_c.ajout_1", "Analyse des contraintes et difficultés du site"),
            # « Délai de travaux » est réservée au chapitre « Planning » : l'analyse prend sa jumelle
            ("partie_b.respect_planning", "Analyse du calendrier prévisionnel"),
            ("partie_b.securite", "Analyse des risques pour la sécurité du chantier et réponses apportées"),
            ("partie_b.demarrage", "Démarrage du chantier")]),
        ("Moyens humains et matériel", [
            ("partie_a.organigramme", "Organigramme"), ("partie_a.roles_missions", "Rôles et missions de l'équipe d'encadrement"),
            ("partie_c.effectifs", "Effectifs dédiés au chantier"), ("partie_c.materiels", "Matériels dédiés")]),
        ("Planning des travaux (tenue ou réduction des délais)", [
            ("partie_c.delai", "Planning des travaux (tenue ou réduction des délais)")])]


def test_les_sous_rubriques_numerotees_deviennent_les_parties():
    moyens, contraintes, sante, dechets, nuisances = _gardees(pc.proposer([], _listes(CANEVAS, cadre=True)))
    assert moyens[1] == [("partie_c.effectifs", "Moyens humains"), ("partie_c.materiels", "Moyens en matériel employés sur le chantier"),
                         ("partie_a.fournisseurs", "Moyens apportés par les sous-traitants (le cas échéant)")]
    assert [titre for _cle, titre in contraintes[1]][1] == "Dispositions prises pour lever la contrainte"
    assert sante[1] == [("partie_b.demarrage", "Installation de chantier"), ("partie_b.securite", "Hygiène et sécurité des ouvriers")]
    assert [cle for cle, _titre in dechets[1]] == ["partie_b.dechets", "partie_b.ajout_3"]          # une partie du modèle ne sert qu'une fois
    assert nuisances[1] == [("partie_b.environnement", "Nuisances")]


@pytest.mark.parametrize("nom, texte, cadre", [*((n, t, True) for n, t, _l in CADRES), *((n, t, False) for n, t, _l in ANNONCES)],
                         ids=[x[0] for x in (*CADRES, *ANNONCES)])
def test_tout_plan_de_l_acheteur_est_entier(nom, texte, cadre):
    listes = _listes(texte, cadre=cadre)
    plan = pc.proposer([], listes)
    liste = pc.liste_du_plan(listes)
    if liste is None:
        assert plan is None
        return
    assert list(_chapitres(plan)) == [p["id"] for p in liste["parties"]]                 # ses rubriques, dans son ordre
    assert all(parties for _titre, parties in _gardees(plan))                                      # aucune n'est vide
    modele = [p["cle"] for p in plan if ".ajout_" not in p["cle"]]
    assert sorted(modele) == sorted(p["cle"] for p in pm.parties_de_base())                        # le modèle entier, une fois
    assert len(plan) <= 50 and pm.valider(plan) == plan
    titres = [t for _c, parties in _gardees(plan) for _cle, t in parties]
    assert not any(t.endswith("…") for t in [*titres, *_chapitres(plan).values()])


def test_un_tres_grand_cadre_garde_un_plan_lisible():
    themes = ("Moyens humains", "Moyens matériels", "Méthodologie", "Planning", "Sécurité", "Déchets", "Nuisances", "Qualité")
    cadre = "\n".join(f"{i}. {themes[i % 8]} volet {i}\n" + "\n".join(f"{i}.{j} Phasage de la zone {i} {j}" for j in range(1, 11))
                      for i in range(1, 21))
    listes = _listes(cadre, cadre=True)
    assert len(listes[0]["parties"]) == 20 and len(listes[0]["parties"][0]["sous"]) == 10
    plan = pc.proposer([], listes)
    assert len(_chapitres(plan)) == 20 and len(plan) <= 50


def test_dix_chapitres_et_leurs_puces_restent_des_parties():
    """Vu sur un vrai cadre : dix chapitres et vingt-cinq puces, dans les quarante pages permises."""
    themes = ("Moyens humains", "Moyens matériels", "Méthodologie", "Planning", "Sécurité", "Déchets", "Nuisances", "Qualité", "Réception", "Garantie")
    cadre = "\n".join(f"{i}. {theme}\n" + "\n".join(f"- {theme} de la zone {lettre}" for lettre in ("nord", "sud") + ("est",) * (i < 5))
                      for i, theme in enumerate(themes, 1))
    parties = _listes(cadre, cadre=True)[0]["parties"]
    assert len(parties) + sum(len(p["sous"]) for p in parties) == 34
    assert len(pc._sous_rubriques(parties)) == 10


def test_un_cadre_et_un_cahier_des_charges_bavards_laissent_de_la_place_a_l_entreprise():
    """Sans plafond, la proposition dépassait les 60 parties d'un plan et la page ne s'affichait plus."""
    zorglubs = ("quantique", "astral", "inversé", "liquide", "sonore", "optique", "polaire", "nomade", "lunaire", "tellurique", "discret",
                "continu", "ternaire", "cubique", "flottant", "dormant", "mobile", "pivotant", "creux", "fractal")
    cadre = "".join(f"{i}. Zorglub {z}\nMoyens et délais du zorglub.\n" for i, z in enumerate(zorglubs, 1))
    cctp = "Le mémoire technique comprendra :\n" + "".join(f"- le {z[::-1]} ;\n" for z in zorglubs) + "- le planning.\nArticle 2"
    listes = _listes(cadre.replace("Zorglub quantique", "Méthodologie"), cadre=True) + _listes(cctp, plan=False)
    assert [len(l["parties"]) for l in listes] == [20, 21]
    assert len(pc.proposer([], listes)) == 50


def test_deux_rubriques_coupees_au_meme_endroit_gardent_des_titres_differents():
    moyens = "les moyens humains de l'entreprise, avec leur qualification et leur présence sur le site"
    listes = _listes(f"Le mémoire technique comprendra :\n- {moyens} pendant les travaux ;\n- {moyens} après la réception ;\n- le planning.\n")
    titres = list(_chapitres(pc.proposer([], listes)).values())
    assert titres[0] == "Moyens humains de l'entreprise" and len(set(titres)) == 3


LIVRER = ("Le mémoire technique comprendra :\n- les modalités de passation des commandes ;\n- les modalités de prise en compte d'une demande de SAV, du délai de remplacement d'un "
          "article dégradé ;\n- la documentation et la description des fournitures ;\n- le délai de livraison des fournitures ;\n"
          "- la politique de l'entreprise en matière de promotion de l'égalité professionnelle femme-homme.\nArticle 7")


def test_une_partie_qu_aucun_chapitre_n_appelle_ouvrirait_le_sien_a_la_fin():
    """Vu sur un règlement qui ne demande que des fournitures : l'organigramme était proposé « dans » leur documentation."""
    plan = pc.proposer([], _listes(LIVRER))
    ou = {p["cle"]: p["chapitre"]["titre"] for p in plan if p["retiree"]}
    assert [ou[f"partie_a.{cle}"] for cle in ("organigramme", "historique", "references")] == ["Présentation de l’entreprise"] * 3
    assert (ou["partie_b.securite"], ou["partie_c.effectifs"]) == ("Conduite du chantier", "Méthodologie et moyens")
    assert ou["partie_a.vehicules"] == "Délai de livraison des fournitures"                     # un mot en commun
    assert list(pm.chapitres_du_plan(plan))[-3:] == ["chap_1", "chap_2", "chap_3"] and len(_chapitres(plan)) == 5
    # le cadre à remplir garde ses seuls chapitres
    assert not any(i.startswith("chap_") for i in pm.chapitres_du_plan(pc.proposer([], _listes(CADRE, cadre=True))))


def test_les_sous_criteres_d_un_marche_de_fournitures_vont_a_leurs_chapitres():
    """« La durée de garantie » n'est pas le délai du chantier, « livraison des fournitures » ne présente pas les fournitures, et deux « considérations » se
    ressemblent par ce seul mot."""
    criteres = [*_notes("Fiches techniques des articles", "Cohérence du planning avec celui du dossier", "Modalités SAV pendant la durée de garantie des articles"),
                {"nom": "Considérations environnementales", "poids": 5}, {"nom": "Considérations sociales", "poids": 5}]
    plan = pc.proposer(criteres, _listes(LIVRER))
    vue = pm.vue(plan, criteres, parties_des_listes(_listes(LIVRER)), None)
    servis = {p["chapitre"]["titre"].split(" ")[0]: [s["nom"].split(" ")[0] + " " + s["nom"].split(" ")[-1] for s in p["sous_criteres"]] for p in vue["parties"] if not p["retiree"]}
    assert vue["a_couvrir"] == []
    assert servis == {"Modalités": ["Modalités articles"], "Documentation": ["Fiches articles"], "Délai": ["Cohérence dossier"],
                      "Politique": ["Considérations sociales"], "Considérations": ["Considérations environnementales"]}
    assert "partie_b.respect_planning" not in {p["cle"] for p in plan if not p["retiree"]}       # un article remplacé n'est pas un planning


def test_une_partie_se_range_dans_le_chapitre_du_meme_sujet_sinon_des_memes_mots():
    cadre = "1. Moyens humains\nVos équipes.\n2. Démarche environnementale\n3. Contraintes du site occupé\n4. Méthodologie\n"
    cctp = "Le mémoire technique comprendra :\n- la gestion des déchets ;\n- un plan de circulation des usagers du site ;\n- le phasage.\nArticle 2"
    chapitres = dict(_gardees(pc.proposer([], _listes(cadre, cadre=True) + _listes(cctp, plan=False))))
    assert "partie_b.dechets" in [cle for cle, _t in chapitres["Démarche environnementale"]]
    assert [t for _c, t in chapitres["Contraintes du site occupé"]] == ["Contraintes du site occupé", "Plan de circulation des usagers du site"]


def _notes(*sous, critere="Valeur technique"):
    return [{"nom": critere, "poids": max(60, 10 * len(sous)), "sous_criteres": [{"nom": nom, "poids": 10} for nom in sous]}, {"nom": "Prix des prestations", "poids": 40}]


def test_un_sous_critere_que_la_liste_du_reglement_ne_dit_pas_a_son_chapitre():
    criteres = _notes("Gestion des déchets", "Planning", "Références", "Un zorglub quantique")
    avant = _gardees(pc.proposer([], _listes(REGLEMENT)))
    plan = pc.proposer(criteres, _listes(REGLEMENT))
    chapitres = _gardees(plan)
    assert chapitres[:3] == avant                                                        # « Planning » a déjà son chapitre
    assert chapitres[3:] == [("Gestion des déchets", [("partie_b.dechets", "Gestion des déchets")]),
                             ("Références", [("partie_a.references", "Références")]),
                             ("Zorglub quantique", [("partie_c.ajout_1", "Zorglub quantique")])]
    assert pm.rattacher_criteres(plan, criteres)["a_couvrir"] == []
    # deux sous-critères que la même partie sert n'en gardent qu'une
    deux = _gardees(pc.proposer(_notes("Gestion des déchets", "Recyclage des déchets"), _listes(REGLEMENT)))
    assert deux[:3] == avant and [t for t, _p in deux[3:]] == ["Gestion des déchets"]


@pytest.mark.parametrize("fichiers, critere, servis", [
    (("26-032 CRT.odt", "26-032 PAE.odt"), "Valeur environnementale de l'offre (PAE)", 3),
    (("Annexe 1.docx", "Cadre performance environnementale.docx"), "Performance environnementale", 3),
    (("CADRE TECHNIQUE.docx", "CADRE ENVIRONNEMENTAL.docx"), "Performance environnementale – gestion des déchets de chantier", 3),      # un mot, et lui seul l'a
    (("CADRE ENVIRONNEMENT 1.docx", "CADRE ENVIRONNEMENT 2.docx"), "Performance environnementale – gestion des déchets de chantier", 2),
    (("26-032 CRT.odt", "Annexe 2.odt"), "Valeur environnementale de l'offre (PAE)", 1),                 # rien ne dit que c'est ce cadre
    (("CRT et PAE.odt", "PAE bis.odt"), "Valeur environnementale de l'offre (PAE)", 1),                  # ni lequel
    (("26-032 CRT.odt", "26-032 PAE.odt"), "Gestion des déchets (PAE)", 1),                              # un chapitre porte son nom
    (("26-032 CRT.odt", "26-032 PAE.odt"), "Zorglub quantique (PAE)", 3),                                # et aucune partie de plus
])
def test_un_critere_qui_note_tout_un_cadre_va_a_tous_ses_chapitres(fichiers, critere, servis):
    technique = "1. Moyens humains\n2. Méthodologie\n3. Planning\n"
    environnement = "1. L'information des riverains\n2. Gestion des déchets\n3. Protection de l'environnement\n"
    listes = listes_du_memoire([{"texte": texte, "source": {"type": "cadre", "id": nom, "document": nom, "page": None}, "cadre": True, "groupe": 1}
                                for nom, texte in zip(fichiers, (technique, environnement))])
    suivie = {**listes[0], "parties": parties_des_listes(listes)}
    criteres = [{"nom": critere, "poids": 10}, {"nom": "Prix", "poids": 90}]
    plan = pc.proposer(criteres, [suivie])
    assert not any("ajout" in p["cle"] and p["attendue"] is None for p in plan)
    par_partie = pm.rattacher_criteres(plan, criteres, suivie["parties"])["par_partie"]
    assert len({p["chapitre"]["titre"] for p in plan if p["cle"] in par_partie}) == servis
    assert {p["cle"] for p in pm.vue(plan, criteres, suivie["parties"], None)["parties"] if p["sous_criteres"]} == set(par_partie)


def test_un_critere_ne_va_pas_a_tout_le_plan_quand_l_acheteur_ne_donne_qu_un_cadre():
    """Ni la liste du règlement, ni un cadre seul ne sont « le cadre » d'un critère."""
    criteres = [{"nom": "Valeur environnementale de l'offre (PAE)", "poids": 10}, {"nom": "Prix", "poids": 90}]
    [suivie] = _listes("1. Moyens humains\n2. Gestion des déchets\n3. Protection de l'environnement\n", cadre=True)
    suivie["parties"] = [{**p, "source": {"type": "cadre", "document": "PAE.odt"}} for p in suivie["parties"]]
    plan = pc.proposer(criteres, [suivie])
    d_un_cadre = pm.rattacher_criteres(plan, criteres, suivie["parties"])["par_partie"]
    ailleurs = [{**p, "source": {"type": type_, "document": "PAE.pdf"}} for p in suivie["parties"][:1] for type_ in ("rc", "cadre")]
    ailleurs[1]["source"]["document"] = "CRT.odt"
    assert len(d_un_cadre) == 1 and pm.rattacher_criteres(plan, criteres, ailleurs)["par_partie"] == d_un_cadre


def test_ce_qui_suit_les_deux_points_dit_lequel_des_deux_chapitres():
    """Martigné : deux sous-critères de sécurité, deux rangées au cadre ; chaque chapitre servait les deux, et le mémoire se répétait."""
    [suivie] = _listes("1. Sécurité du chantier – prévention\n2. Sécurité du chantier – CSPS\n3. Moyens humains\n", cadre=True)
    criteres = _notes("Sécurité du chantier : mesures de prévention propres au lot", "Sécurité du chantier : coordination avec le CSPS", "Sécurité du chantier : accueil")
    plan = pc.proposer(criteres, [suivie])
    titres = {p["cle"]: p["chapitre"]["titre"] for p in plan}
    servis = {titres[cle]: [f["nom"].partition(" : ")[2] for f in fiches] for cle, fiches in pm.rattacher_criteres(plan, criteres, suivie["parties"])["par_partie"].items()}
    assert servis == {"Sécurité du chantier – prévention": ["mesures de prévention propres au lot", "accueil"],
                      "Sécurité du chantier – CSPS": ["coordination avec le CSPS", "accueil"]}           # « accueil » ne dit pas lequel : les deux


def test_un_sous_critere_va_au_chapitre_dont_la_demande_l_ecrit():
    """« Optimisation du transport des matériaux » allait aux fiches techniques des matériaux, seule partie qui parle de matériaux."""
    listes = _listes("Le mémoire technique comprendra :\n- les moyens humains ;\n- les dispositions environnementales : optimisation du transport des "
                     "matériaux, tri et évacuation des déchets ;\n- les fiches techniques des matériaux : granit, béton.\nArticle 7")
    criteres = _notes("Optimisation du transport des matériaux", "Gestion des déchets", "Qualité des matériaux")
    plan, attendues = pc.proposer(criteres, listes), parties_des_listes(listes)
    chapitre = {p["cle"]: p["chapitre"]["titre"] for p in plan}
    servis = {f["nom"]: {chapitre[cle] for cle, fiches in pm.rattacher_criteres(plan, criteres, attendues)["par_partie"].items() if f in fiches}
              for fiches in pm.rattacher_criteres(plan, criteres, attendues)["par_partie"].values() for f in fiches}
    assert servis == {"Optimisation du transport des matériaux": {"Dispositions environnementales"}, "Gestion des déchets": {"Dispositions environnementales"},
                      "Qualité des matériaux": {"Fiches techniques des matériaux"}}
    # le sujet du critère a déjà ses parties dans ce chapitre : elles le gardent, toutes
    listes = _listes("Le mémoire technique comprendra :\n- les moyens du chantier : moyens humains affectés, encadrement, matériels ;\n- la méthodologie "
                     "d'exécution ;\n- les dispositions environnementales.\nArticle 7")
    criteres = _notes("Moyens humains affectés", "Méthodologie")
    servent = pm.rattacher_criteres(pc.proposer(criteres, listes), criteres, parties_des_listes(listes))["par_partie"]
    assert {cle for cle, fiches in servent.items() if fiches[0]["nom"] == "Moyens humains affectés"} == {
        "partie_a.organigramme", "partie_a.roles_missions", "partie_c.effectifs"}


def test_un_sous_critere_du_sujet_d_un_chapitre_y_garde_sa_partie():
    """Les fournitures vont avec le chapitre du matériel : pas de chapitre de plus, et une seule partie pour les deux sous-critères."""
    plan = _gardees(pc.proposer(_notes("Présentation des fournisseurs", "Rôle des sous-traitants"), _listes(
        "Le mémoire technique comprendra :\n- les matériels et engins ;\n- la sécurité ;\n- le planning.\nArticle 7")))
    assert [t for t, _p in plan] == ["Matériels et engins", "Sécurité", "Planning"]
    assert [cle for cle, _t in plan[0][1]] == ["partie_c.materiels", "partie_a.fournisseurs"]


def test_chaque_sujet_d_un_sous_critere_a_sa_partie():
    """« Servi » par l'équipe, le sous-critère note aussi le matériel et les références ; « qualité » y dit la note, pas les ouvrages."""
    criteres = _notes("Qualité et adéquation des moyens humains et matériels dédiés, références de complexité équivalente",
                      "Qualité et pertinence de la méthodologie", "Méthodologie pour respecter le planning prévisionnel")
    demande = "Le mémoire technique comprendra :\n- l'organisation de l'équipe ;\n- la méthodologie ;\n- l'environnement.\nArticle 7"
    cles = [cle for _t, parties in _gardees(pc.proposer(criteres, _listes(demande))) for cle, _titre in parties]
    assert {"partie_c.effectifs", "partie_c.materiels", "partie_a.references", "partie_c.delai"} <= set(cles)
    assert "partie_b.qualite_ouvrages" not in cles


CHANTIER = ("Le mémoire technique comprendra :\n- les matériels, engins et équipements ;\n- l'équipe et les encadrements prévus ;\n"
            "- l'installation de chantier ;\n- les moyens spécifiques proposés concernant la Propreté, la Sécurité et l'Hygiène du chantier de rénovation.\nArticle 7")


def test_un_sujet_note_dont_aucun_chapitre_ne_parle_a_le_sien():
    """Vingt points pour la méthodologie : « servie » par les effectifs « dédiés au chantier », elle finissait sous « Matériels, engins et équipements »."""
    note = "Méthodologie de réalisation des travaux, procédés d'exécution et techniques de mise en œuvre"
    plan = _gardees(pc.proposer(_notes("Organisation générale, moyens humains, matériels prévus", note), _listes(CHANTIER)))
    assert ("Méthodologie de réalisation des travaux", [("partie_c.methodologie", "Méthodologie de réalisation des travaux")]) in plan


def test_un_chapitre_trop_long_se_titre_par_ce_qu_il_concerne():
    assert [t for t, _p in _gardees(pc.proposer([], _listes(CHANTIER)))][-1] == "Propreté, Sécurité et Hygiène du chantier de rénovation"
    entier = "Dispositions arrêtées par l'entreprise pour garantir la qualité des prestations à réaliser et le respect des délais d'exécution"
    assert pc.titre_court(entier, exact=True) == entier                                         # coupé à « pour garantir », il ne disait plus lesquelles
    assert pc.titre_court("les moyens concernant la sécurité") == "Moyens concernant la sécurité"                # assez court : ses mots


def test_un_chapitre_specifique_a_chaque_option(monkeypatch):
    """« Ajouter un chapitre spécifique à chaque PSE dans le mémoire » : le sien, à la suite de ceux de l'acheteur."""
    option = une_demande("Option 1 : Luminaires", [], {"document": "RC.pdf", "extrait": "un chapitre spécifique à chaque PSE"}, chapitre=True)
    dernier, parties = _gardees(pc.proposer(_notes("Méthodologie de réalisation des travaux"), [*_listes(CHANTIER), option]))[-1]
    assert dernier == "Option 1 : Luminaires" and [titre for _cle, titre in parties] == ["Option 1 : Luminaires"]
    dans_le_cadre = _gardees(pc.proposer([], [*_listes("1. Moyens humains\n2. Méthodologie\n3. Planning\n", cadre=True), option]))
    assert "Option 1 : Luminaires" not in [t for t, _p in dans_le_cadre] and "Option 1 : Luminaires" in str(dans_le_cadre)      # un cadre imposé le reçoit
    monkeypatch.setattr(pc, "MAX_CHAPITRES", 4)
    plein = _gardees(pc.proposer([], [*_listes(CHANTIER), option]))
    assert len(plein) == 4 and "Option 1 : Luminaires" in str(plein)               # plus de place : dans le chapitre le plus proche


def test_la_methode_de_gestion_des_dechets_parle_des_dechets():
    demande = "Le mémoire technique précisera :\n- la quantité de déchets ;\n- la méthode de gestion des déchets.\nArticle 2"
    plan = [p["cle"] for p in pc.proposer([], _listes(CHANTIER) + _listes(demande, plan=False)) if not p["retiree"]]
    assert "partie_b.dechets" in plan and "partie_c.methodologie" not in plan


def test_un_mot_seul_ne_nomme_pas_une_partie_plus_large():
    demande = "Le mémoire technique précisera :\n- le bruit ;\n- les références.\nArticle 2"
    titres = {p["cle"]: p["titre"] for p in pc.proposer([], _listes(CHANTIER) + _listes(demande, plan=False)) if not p["retiree"]}
    assert titres["partie_b.environnement"] == "Environnement" and titres["partie_a.references"] == "Références"


def test_deux_sujets_jumeaux_d_un_sous_critere_n_ont_qu_une_partie():
    demande = "Le mémoire technique comprendra :\n- l'organisation de l'équipe ;\n- la méthodologie ;\n- le planning.\nArticle 7"
    cles = [cle for _t, parties in _gardees(pc.proposer(_notes("Méthodologie, nuisances et environnement"), _listes(demande)))
            for cle, _titre in parties]
    assert "partie_b.environnement" in cles and "partie_c.mesures_environnementales" not in cles


def test_un_sujet_que_dit_deja_le_titre_d_une_partie_n_en_recoit_pas_une_autre():
    canevas = "1. Dispositif retenu\n1.1 Moyens humains et matériels\n1.2 Références\n2. La méthodologie\n3. L'environnement\n"
    liste = [{**l, "cadre": False, "memoire": True} for l in _listes(canevas, cadre=True)]
    cles = [cle for _t, parties in _gardees(pc.proposer(_notes("Moyens humains et matériels, références"), liste)) for cle, _titre in parties]
    assert "partie_c.effectifs" in cles and "partie_c.materiels" not in cles


def test_un_cadre_impose_garde_ses_seules_cases():
    criteres = _notes("Moyens humains et matériels, références équivalentes")
    cadre = _listes("1. Moyens humains\n2. Méthodologie\n3. Planning\n", cadre=True)
    assert "partie_a.references" not in [cle for _t, parties in _gardees(pc.proposer(criteres, cadre)) for cle, _titre in parties]


_DES_VARIANTES = pytest.mark.parametrize(("dessous", "retiree"), [
    ("A remplir uniquement si une offre variante est proposée", True), ("(à compléter en cas de variante)", True), ("Seulement si vous proposez une variante.", True),
    ("Si une variante est proposée, le candidat en décrit les essais, les délais et la mise en œuvre, lot par lot, fiches techniques à l'appui", False),
    ("Caractéristiques de la variante", False)])


@_DES_VARIANTES
def test_une_sous_rubrique_pour_la_seule_variante_reste_hors_du_plan_sans_son_chapitre(dessous, retiree):
    canevas = f"1. Moyens humains\n1.1 Encadrement\n1.2 Équipe de l'offre variante\n{dessous}\n2. Gestion des déchets\n"
    plan = {p["titre"]: p["retiree"] for p in pc.proposer(None, _listes(canevas, cadre=True))}
    [variante] = [valeur for titre, valeur in plan.items() if titre.startswith("Équipe de l'offre variante")]
    assert variante is retiree and plan["Encadrement"] is False


@_DES_VARIANTES
def test_une_rubrique_pour_la_seule_variante_reste_hors_du_plan(dessous, retiree):
    """Plougonvelin : « A remplir uniquement si une offre variante est proposée ». Rédigée, elle décrirait une variante que personne ne propose."""
    plan = pc.proposer(None, _listes(f"1. Moyens humains\nEffectif prévu\n2. Présentation d'une offre variante\n{dessous}\n3. Gestion des déchets\n", cadre=True))
    [variante] = [p for p in plan if p["titre"].startswith("Présentation d'une offre variante")]
    assert variante["retiree"] is retiree
    assert [p["titre"] for p in plan if not p["retiree"]].count("Gestion des déchets") == 1


def test_un_cadre_impose_ne_recoit_pas_de_chapitre_de_plus():
    criteres = _notes("Gestion des déchets", "Un zorglub quantique", "Références")
    cadre = "1. Moyens humains\n2. Méthodologie\n3. Planning\n"
    plan = pc.proposer(criteres, _listes(cadre, cadre=True))
    chapitres = dict(_gardees(plan))
    assert list(chapitres) == ["Moyens humains", "Méthodologie", "Planning"]
    assert ("partie_a.references", "Références chantiers") in chapitres["Moyens humains"]
    assert ("partie_c.ajout_1", "Zorglub quantique") in chapitres["Méthodologie"]
    assert pm.rattacher_criteres(plan, criteres)["a_couvrir"] == []
    assert all(p["attendue"] is None for p in plan)                                      # aucune rubrique du cadre ne les demande


# ── Sans cadre ni liste : un chapitre par sous-critère que le règlement note ──

NOTES = ("Expériences et qualifications sur des opérations similaires", "Procédés et moyens d'exécution envisagés", "Constitution de l'équipe",
         "Visite sur site", "Organisation du chantier - Phasage des interventions - Coordination inter-entreprises",
         "Bonne tenue et propreté du chantier", "Hygiène, sécurité et environnement")
A_JOINDRE = ("Au mémoire technique seront joints :\n- un programme d'exécution des ouvrages ;\n"
             "- une note établie suite à la reconnaissance préalable du chantier ;\n- une note sur les mesures de sécurité.\nArticle 7")


def test_un_chapitre_par_sous_critere_note_dans_l_ordre_du_reglement():
    criteres = [*_notes(*NOTES), {"nom": "Délai d'exécution", "poids": 10}]
    listes = [*_listes(A_JOINDRE), pc.liste_des_notes(criteres)]
    assert pc.liste_du_plan(listes) is listes[-1]                                        # des documents à joindre ne font pas un plan
    plan = pc.proposer(criteres, listes)
    chapitres = _gardees(plan)
    assert [t for t, _p in chapitres] == [*NOTES, "Délai d'exécution"]
    cles = [[cle.split(".")[1] for cle, _t in parties] for _t, parties in chapitres]
    assert cles == [["references", "roles_missions"], ["methodologie", "materiels"], ["organigramme", "effectifs"], ["ajout_1"],
                    ["demarrage", "respect_planning", "interlocuteur"], ["dechets"], ["securite", "mesures_environnementales"], ["delai"]]
    vue = pm.vue(plan, criteres, parties_des_listes(listes), None)
    assert vue["a_couvrir"] == [] and vue["resume"]["sous_criteres_servis"] == 8
    # chaque partie sert le sous-critère de son chapitre, que l'écran reconnaît à son identifiant
    for p in vue["parties"]:
        assert p["retiree"] or p["chapitre"]["id"] in {s["id"] for s in p["sous_criteres"]}, p["cle"]
    # ce que le dossier joint au mémoire ne s'ajoute pas : ses sujets y sont
    assert [p["titre"] for p in plan if ".ajout_" in p["cle"]] == ["Visite sur site"]
    demandes = [c["demande"] for c in vue["chapitres"]]
    assert [(d["libelle"], d["poids"], d["source"]["type"]) for d in demandes[:1]] == [(NOTES[0], 10, "critere")]
    ailleurs = [a for p in vue["parties"] for a in p["attendues"] if a["id"] != p["chapitre"]["id"]]
    assert ailleurs and all(a["source"].get("type") != "critere" for a in ailleurs)          # un sous-critère n'est dit que de son chapitre


def test_ce_qui_donne_le_plan_du_plus_imperatif_au_moins():
    notes, joints, annonce, cadre = (pc.liste_des_notes(_notes("Gestion des déchets", "Références", "Planning")), *_listes(A_JOINDRE),
                                     *_listes(REGLEMENT), *_listes(CADRE, cadre=True))
    autre_note = _listes("La note méthodologique précisera :\n- les moyens humains ;\n- la méthodologie ;\n- le planning.\nArticle 7")[0]
    assert joints["jointes"] and not annonce["jointes"] and not autre_note["memoire"]
    ordre = [cadre, annonce, autre_note, notes, joints]
    for i, liste in enumerate(ordre):
        assert pc.liste_du_plan(ordre[i:][::-1]) is liste


@pytest.mark.parametrize("criteres, plan", [
    (_notes("Gestion des déchets", "Références", "Planning"), True),
    (_notes("Gestion des déchets", "Références"), False),                                 # deux chapitres ne font pas un plan
    ([{"nom": n, "poids": 20} for n in ("Moyens humains", "Méthodologie", "Délai", "Prix")], False),       # rien n'est détaillé
    ([*_notes("Gestion des déchets", "Références"), {"nom": "Délai d'exécution", "poids": 10}], True),
    (_notes("Valeur de l'offre", "Note technique", "Qualité", "Références"), False),    # des mots trop généraux pour un chapitre
    (_notes("Prix unitaires", "Coût global", "Références", "Planning"), False),
    ([{"nom": "Valeur technique", "poids": 40}, *_notes("Déchets", "Nuisances", "Énergie", critere="Environnement")], False),     # le mémoire entier est noté
    ([{"nom": "Valeur technique", "poids": 14}, *_notes("Déchets", "Nuisances", "Énergie", critere="Environnement")], True),
    ([{"nom": "Valeur technique"}, *_notes("Déchets", "Nuisances", "Énergie", critere="Environnement")], False),
    (None, False),
])
def test_quand_les_criteres_notes_font_le_plan(criteres, plan):
    liste = pc.liste_des_notes(criteres)
    assert liste["plan"] is plan and (pc.liste_du_plan([liste]) is liste) is plan


def test_les_points_ecrits_entre_parentheses_font_les_parties_du_chapitre():
    """Un règlement de voirie (30e dossier joué) : le sous-critère à 15 points dit ce que l'acheteur y cherche."""
    note = ("Organisation du programme de travaux (reconnaissance du chantier et reportage photographique, identification des contraintes, "
            "méthodologie, planning prévisionnel…)")
    criteres = _notes("Moyens humains et matériel", note, "Gestion des déchets")
    plan = pc.proposer(criteres, [pc.liste_des_notes(criteres)])
    chapitres = dict(_gardees(plan))
    assert [t for _c, t in chapitres["Organisation du programme de travaux"]] == [
        "Reconnaissance du chantier et reportage photographique", "Identification des contraintes", "Méthodologie", "Planning prévisionnel"]
    vue = pm.vue(plan, criteres, parties_des_listes([pc.liste_des_notes(criteres)]), None)
    assert vue["a_couvrir"] == [] and vue["resume"]["sous_criteres_servis"] == 3


@pytest.mark.parametrize("note", [
    "Mesures prises pour limiter les nuisances (bruit, poussières, circulation, propreté)", "Qualité du mémoire technique (matériaux, procédés, mise en œuvre)",
    "Gestion des nuisances (riverains, commerces, écoles)",                               # des exemples, pas des parties
    "Moyens humains et matériels (encadrement, 2 équipes de 4, engins)",                  # un nombre : une consigne
    "Méthodologie (modes opératoires, planning)", "Méthodologie et planning",
    "Organisation (méthodologie, planning, moyens que l'entreprise affecte au chantier et manière dont elle les fait varier d'une phase à l'autre)",   # une phrase
])
def test_une_parenthese_qui_precise_un_mot_ne_fait_pas_de_parties(note):
    assert [p["sous"] for p in pc.liste_des_notes(_notes(note))["parties"]] == [[]]


@pytest.mark.parametrize("note,titre", [
    ("L'entreprise atteste respecter le Planning joint au DCE et / ou raccourcit ses délais", "Respect du Planning joint au DCE"),
    ("Le candidat s'engage à respecter les délais et propose les moyens correspondants", "Respect des délais"),
    ("L'entreprise garantit le respect de la charte de chantier", "Respect de la charte de chantier"),
    ("Le soumissionnaire s'engage au respect de l'environnement", "Respect de l'environnement"),
    ("L'entreprise s'engage sur la disponibilité des effectifs pendant le mois d'août", "Disponibilité des effectifs pendant le mois d'août"),
    ("Les moyens humains et matériels alloués au chantier sont cohérents avec cet engagement", "Moyens humains et matériels alloués au chantier"),
    ("Qualité du mémoire technique (matériaux, procédés, mise en œuvre)", "Matériaux, procédés et mise en œuvre"),
    ("Complétude du dossier technique (Fiches techniques en outre) et cohérences avec les prescriptions du Dossier DCE",
     "Dossier technique et cohérences avec les prescriptions du Dossier DCE"),
    ("Qualité des matériaux", "Qualité des matériaux"), ("Pertinence du phasage et des délais", "Pertinence du phasage et des délais")])
def test_un_sous_critere_ecrit_en_phrase_se_titre_par_ce_qui_est_juge(note, titre):
    """« Planning joint au DCE et / ou raccourcit ses délais », « Moyens humains et matériels alloués au chantier sont cohérents »."""
    assert pc.titre_court(note) == titre


def test_les_mots_qui_precisent_un_sous_critere_ne_font_pas_tout_le_plan():
    """Un règlement de gymnase : « matériaux, procédés, mise en œuvre » passaient pour les trois premiers chapitres du mémoire, devant le
    planning, noté le premier et le plus cher."""
    criteres = [{"nom": "Planning et organisation", "poids": 30, "sous_criteres": [{"nom": "Planning détaillé"}, {"nom": "Moyens humains et matériels"}]},
                {"nom": "Valeur technique", "poids": 25, "sous_criteres": [{"nom": "Qualité du mémoire technique (matériaux, procédés, mise en œuvre)"},
                                                                          {"nom": "Gestion des déchets"}]}]
    texte = ("7.1 Critères\nPlanning et organisation : 30 %\n• Planning détaillé\n• Moyens humains et matériels\nValeur technique : 25 %\n"
             "• Qualité du mémoire technique (matériaux, procédés, mise en œuvre)\n• Gestion des déchets\n")
    textes = [{"texte": texte, "source": {"document": "RC.pdf", "page": 9, "type": "rc"}}]
    notes, annoncees = pc.liste_des_notes(criteres, textes), listes_du_memoire(textes)
    assert annoncees                            # lues comme une liste de parties
    assert pc.liste_du_plan([*annoncees, notes]) is notes
    assert [t for t, _parties in _gardees(pc.proposer(criteres, [*annoncees, notes]))] == [
        "Planning détaillé", "Moyens humains et matériels", "Matériaux, procédés et mise en œuvre", "Gestion des déchets"]


def test_les_memes_mots_sous_deux_criteres_font_deux_chapitres():
    criteres = _notes("Moyens humains", "Planning", critere="Valeur technique") + _notes("Moyens humains", "Déchets", critere="Environnement")
    ids = [p["id"] for p in pc.liste_des_notes(criteres)["parties"]]
    assert len(ids) == len(set(ids)) == 4 and ids == [p["id"] for p in pc.liste_des_notes(criteres)["parties"]]


JUGEMENT = ("ARTICLE 4 – DELAI D'EXECUTION ........ 6\nLe délai d'exécution proposé est de 3 mois.\nLa visite sur site est conseillée.\n"
            "Valeur technique : sur 45\n-\n Sous-critère n° 1 : Visite sur site (4 points)\n"
            " Sous-critère n° 2 : Organisation du chantier - Cohérence et pertinence du phasage des \ninterventions – Coordination (6 points)\n"
            " Sous-critère n° 3 : Note sur l'hygiène, la sécurité et l’environnement (5 points)\n1.4-Fiches techniques des matériaux 5\n"
            "Délai d’exécution: sur 10 (note de 0 à 10)\nLe délai le plus court obtient 10 points.\nVisite sur site")


@pytest.mark.parametrize("nom, extrait", [
    ("Visite sur site", "Sous-critère n° 1 : Visite sur site (4 points)"),
    ("Organisation du chantier - Phasage des interventions - Coordination",                     # abrégé, sur deux lignes
     "Sous-critère n° 2 : Organisation du chantier - Cohérence et pertinence du phasage des\ninterventions – Coordination (6 points)"),
    ("Hygiène, sécurité et environnement", "Sous-critère n° 3 : Note sur l'hygiène, la sécurité et l’environnement (5 points)"),
    ("Fiches techniques des matériaux", "1.4-Fiches techniques des matériaux 5"),
    ("Délai d'exécution", "Délai d’exécution: sur 10 (note de 0 à 10)"),                        # ni le sommaire, ni l'article
    ("Fiches techniques des matériaux biosourcés", "1.4-Fiches techniques des matériaux 5"),   # trois mots sur quatre
    ("Fiches techniques des enduits", ""),                                                     # deux sur trois : un autre critère
    ("Gestion des déchets", ""),
])
def test_ou_le_reglement_note_un_sous_critere(nom, extrait):
    textes = [{"texte": "Rien ici.\nVisite\n", "source": {"type": "champ", "document": "Additif.pdf", "page": None}},
              {"texte": JUGEMENT, "source": {"type": "champ", "document": "RC.pdf", "page": None}}]
    source = pc.liste_des_notes(_notes(nom), textes)["parties"][0]["source"]
    assert source == {"type": "critere", "document": "RC.pdf" if extrait else None, "page": None, "extrait": extrait}


def test_les_points_d_un_sous_critere_ne_passent_pas_a_la_ligne_suivante():
    textes = [{"texte": "- Références (20 points)\n- Planning\n", "source": {"type": "champ", "document": "RC.pdf", "page": None}}]
    parties = pc.liste_des_notes(_notes("Références", "Planning"), textes)["parties"]
    assert [p["source"]["extrait"] for p in parties] == ["- Références (20 points)", "- Planning"]


GRILLE = """Critères Pondération
1- Valeur technique appréciée au travers d'une note méthodologique 40
1.1 Méthodologie d'exécution :
- Méthodologie d'exécution du bâtiment A
- Méthodologie d'exécution du bâtiment B
- Contraintes constatées lors de la visite, pour les lots soumis à la
visite obligatoire (lots 01, 02, 03) : 5 points sur les 20 points
20
1.2 Moyens humains et matériels :
- Personne référente au chantier
- CV de l'équipe chantier
- Matériels employés (bureau et chantier)
10
1.3 Techniques et fiches produits :
- Fiches techniques des produits mis en œuvre
- Projets de références similaires
10
2- Respect du planning d'intervention :
- Transmission du planning d'exécution signé par l'entreprise
- Détail des temps de tâches et liens entre les différentes tâches
10
3- Prix des prestations 40
"""


def test_les_points_que_l_acheteur_note_sous_un_titre_ont_chacun_leur_partie():
    """Le plan ne montrait ni la personne référente, ni les CV, ni les références similaires, trois des points que l'acheteur note."""
    textes = [{"texte": GRILLE, "source": {"type": "champ", "document": "RC.pdf", "page": None}}]
    criteres = _notes("Méthodologie d'exécution (bâtiment A, bâtiment B, contraintes du site)", "Moyens humains et matériels", "Techniques et fiches produits",
                      "Respect du planning d'intervention")
    dits = {p["libelle"]: [s["libelle"] for s in p["sous"]] for p in pc.liste_des_notes(criteres, textes, "lot15")["parties"]}
    assert list(dits.values()) == [
        ["Méthodologie d'exécution du bâtiment A", "Méthodologie d'exécution du bâtiment B"],                       # rien de ce que seuls d'autres lots doivent
        ["Personne référente au chantier", "CV de l'équipe chantier", "Matériels employés (bureau et chantier)"],
        ["Fiches techniques des produits mis en œuvre", "Projets de références similaires"],
        ["Transmission du planning d'exécution signé par l'entreprise", "Détail des temps de tâches et liens entre les différentes tâches"]]
    assert len(pc.liste_des_notes(criteres, textes, "lot2")["parties"][0]["sous"]) == 3
    chapitres = dict(_gardees(pc.proposer(criteres, [pc.liste_des_notes(criteres, textes, "lot15")])))
    assert [titre for _cle, titre in chapitres["Moyens humains et matériels"]] == ["Personne référente au chantier", "CV de l'équipe chantier", "Matériels employés"]
    assert [titre for _cle, titre in chapitres["Respect du planning d'intervention"]][0] == "Planning d'exécution"   # ni « transmission », ni « signé »
    assert pc.liste_des_notes(criteres, textes, "lot15")["parties"][1]["source"]["extrait"] == "1.2 Moyens humains et matériels :"


@pytest.mark.parametrize("texte", [
    "- Moyens humains\n- Qualité\n- Délais\n",                                               # ses voisins
    "Moyens humains\n- Planning\n- Références\n",                                            # notés comme lui
    "Moyens humains\n- Planning (10 points)\n- Délais 5 %\n",                                  # ils ont leurs propres points
    "Moyens humains\n- Sous-critère 2 : les engins\n- Critère prix\n",
    "Moyens humains\nLes offres sont classées.\n- Encadrement\n- Ouvriers\n",                  # une phrase les sépare
])
def test_un_autre_sous_critere_n_est_pas_un_point_de_celui_ci(texte):
    textes = [{"texte": texte, "source": {"type": "champ", "document": "RC.pdf", "page": None}}]
    assert pc.liste_des_notes(_notes("Moyens humains", "Planning", "Références"), textes)["parties"][0]["sous"] == []


def test_ce_que_demande_une_autre_piece_se_range_sans_doublon():
    cctp = ("Le mémoire technique devra comporter :\n- le planning détaillé ;\n- la gestion des déchets ;\n"
            "- un zorglub quantique ;\n- l'affectation des moyens humains.\nArticle 2")
    listes = _listes(REGLEMENT) + _listes(cctp, plan=False)
    plan = pc.proposer([], listes)
    seul = pc.proposer([], listes[:1])
    nouvelles = [p for p in plan if not p["retiree"] and p["cle"] not in {q["cle"] for q in seul if not q["retiree"]}]
    ids = {p["libelle"]: p["id"] for p in listes[1]["parties"]}
    assert {(p["cle"], p["titre"], p["attendue"]) for p in nouvelles} == {
        ("partie_b.dechets", "Gestion des déchets", ids["La gestion des déchets"]),              # dans les mots de l'acheteur
        ("partie_c.ajout_1", "Zorglub quantique", ids["Un zorglub quantique"])}


def test_une_rubrique_deja_dite_en_d_autres_mots_n_est_pas_doublee():
    cadre = "1. Contraintes du site occupé\nDites comment vous les traitez.\n2. Moyens humains\n3. Méthodologie\n"
    reglement = "Le mémoire technique comprendra :\n- les contraintes liées au site occupé ;\n- les moyens humains.\nArticle 7"
    plan = pc.proposer([], _listes(cadre, cadre=True) + _listes(reglement))
    assert [p["titre"] for p in plan if ".ajout_" in p["cle"]] == ["Contraintes du site occupé"]


def test_les_elements_qu_un_critere_regarde_font_les_chapitres():
    """Vu sur un vrai règlement : 30 % de la note sur cinq éléments cités sans points, et le mémoire n'y répondait que par « Méthodologie détaillée ».
    « Évacuation », relevée une seconde fois seule, n'ajoute pas de partie à celle qui la porte déjà."""
    technique = ["Procédés et produits", "Préparation des supports", "Protections", "Organisation des interventions en milieu occupé", "Contrôles de qualité"]
    chantier = ["Déchets et traçabilité", "Nuisances", "Consommations et transports", "Caractéristiques environnementales des produits"]
    criteres = [{"nom": "Prix", "poids": 60, "sous_criteres": []},
                {"nom": "Valeur technique", "poids": 30, "sous_criteres": [{"nom": nom, "poids": None} for nom in technique]},
                {"nom": "Performance environnementale", "poids": 10, "sous_criteres": [{"nom": nom, "poids": None} for nom in chantier]}]
    a_part = _listes("Un mémoire environnemental qui décrit les mesures prévues pour le tri, l’évacuation et la traçabilité des déchets, la réduction des "
                     "nuisances et la limitation des consommations et des transports, ainsi que les caractéristiques environnementales des produits proposés.\n")
    relevee = _listes("Remettre un mémoire environnemental sur les déchets (tri, évacuation, traçabilité).\n")
    assert a_part and [p["libelle"] for l in relevee for p in l["parties"]] == ["Tri", "Évacuation", "Traçabilité"]
    plan = pc.proposer(criteres, [*a_part, *relevee, pc.liste_des_notes(criteres)])
    assert [chapitre for chapitre, _parties in _gardees(plan)] == technique + chantier
    assert dict(_gardees(plan))["Préparation des supports"][0][0].startswith("partie_c.ajout_"), "un travail, pas la préparation du chantier"
    assert dict(_gardees(plan))["Déchets et traçabilité"] == [("partie_b.dechets", "Déchets et traçabilité")]
    assert pm.rattacher_criteres(plan, criteres)["a_couvrir"] == []


OFFRE = """▪ Un mémoire technique présentant l'organisation et la méthodologie
o Les entreprises devront notamment préciser :
▪ Leur méthodologie d'intervention sur les charpentes existantes.
▪ Les moyens de protection des ouvrages anciens et des pierres.
▪ La gestion des accès et des zones de chantier.
▪ Les modalités de coordination entre les trois lots.
▪ Les moyens humains et matériels mobilisés.
4 Sélection des candidatures
"""


def test_les_sous_criteres_notes_l_emportent_sur_une_liste_qui_ne_dit_pas_tout():
    criteres = _notes("Moyens humains et matériels affectés au chantier", "Méthodologie et organisation des travaux",
                      "Protection du monument historique et qualité des interventions", "Gestion des déchets")
    listes = [*_listes(OFFRE), pc.liste_des_notes(criteres)]
    chapitres = dict(_gardees(pc.proposer(criteres, listes)))
    assert list(chapitres) == [s["nom"] for s in criteres[0]["sous_criteres"]]
    # chaque point demandé est dans le chapitre qui en parle, sous les mots de l'acheteur
    assert {"Méthodologie détaillée", "Gestion des accès et des zones de chantier", "Modalités de coordination entre les trois lots"} <= {
        titre for _cle, titre in chapitres["Méthodologie et organisation des travaux"]}
    assert ("partie_c.ajout_1", "Moyens de protection des ouvrages anciens et des pierres") in chapitres["Protection du monument historique et qualité des interventions"]
    assert [titre for _cle, titre in chapitres["Gestion des déchets"]] == ["Gestion des déchets"]
    assert not any(cle == "partie_a.historique" for parties in chapitres.values() for cle, _titre in parties)
    assert "Moyens humains et matériels mobilisés" not in {titre for parties in chapitres.values() for _cle, titre in parties}
    # la même liste, entière : c'est elle qui fait le plan
    entiere = [*_listes(OFFRE.replace("notamment ", "")), listes[-1]]
    assert pc.liste_du_plan(entiere) is entiere[0]
    # et sans sous-critère noté, celle qui ne dit pas tout vaut mieux que rien
    assert pc.liste_du_plan(_listes(OFFRE))["partielle"]


def test_les_mots_du_reglement_passent_devant_ceux_de_l_analyse():
    """Vu au parcours joué par GitHub : l'exigence redite « (méthodologie, moyens, planning) » donnait ses titres au mémoire à la place de
    la phrase du règlement."""
    reglement = "Le candidat remet un mémoire technique présentant la méthodologie, les moyens humains et matériels et le planning."
    redite = {"texte": "Remettre un mémoire technique (méthodologie, moyens, planning)", "source": {"type": "exigence", "id": "e1", "document": "RC.pdf"}}
    ecrite = {"texte": reglement, "source": {"type": "champ", "document": "RC.pdf"}}
    listes = listes_du_memoire([ecrite, redite])
    assert [l["partielle"] for l in listes] == [True, False]
    assert list(_chapitres(pc.proposer([], listes)).values()) == ["Méthodologie", "Moyens humains et matériels", "Planning"]
    # quand le règlement n'en dit rien, ce que l'analyse a relevé fait le plan
    assert pc.liste_du_plan(listes[1:]) is listes[1]


def test_une_demande_de_deux_sujets_ne_donne_pas_son_titre_a_deux_parties():
    cctp = "Le mémoire technique devra comporter :\n- la sécurité et la gestion des déchets ;\n- les références.\nArticle 2"
    plan = pc.proposer([], _listes(REGLEMENT) + _listes(cctp, plan=False))
    titres = {p["cle"]: p["titre"] for p in plan if not p["retiree"]}
    assert (titres["partie_b.securite"], titres["partie_b.dechets"]) == ("Dispositions relatives à la sécurité", "Traitement des déchets")
    assert titres["partie_a.references"] == "Références"


# ── Ce que l'écran en montre, ce que l'entreprise en fait ─────────────────────

def test_le_chapitre_dit_qui_le_demande_et_ou():
    listes = _listes(CADRE, cadre=True) + _listes(REGLEMENT)
    plan = pc.proposer([], listes)
    v = pm.vue(plan, [], parties_des_listes(listes), None)
    assert [c["titre"] for c in v["chapitres"]] == list(pm.chapitres_du_plan(plan).values())
    premier = v["chapitres"][0]["demande"]
    assert premier["source"]["document"] == "Cadre.docx" and "conduite du chantier" in premier["source"]["extrait"]
    parties = {p["cle"]: p for p in v["parties"]}
    assert "Analyse des risques" in parties["partie_b.securite"]["source"]["extrait"]              # sa sous-rubrique
    # le règlement demande aussi les moyens humains et le planning : dit sur les parties qui en traitent
    assert [a["source"]["document"] for a in parties["partie_c.effectifs"]["attendues"]] == ["RC.pdf"]
    assert parties["partie_c.ajout_1"]["attendues"][0]["source"]["document"] == "Cadre.docx"
    assert v["resume"]["parties"] == 10


def test_une_demande_est_dite_sur_la_partie_gardee_qui_la_traite():
    demande = parties_des_listes(_listes("Le mémoire technique comprendra :\n- le planning ;\n- un zorglub.\nArticle 7"))
    for retiree, attendu in (("", "partie_c.delai"), ("partie_c.delai", "partie_b.respect_planning"), ("partie_b.respect_planning", "partie_c.delai")):
        plan = [{**p, "retiree": p["cle"] == retiree} for p in pm.proposer([], [])]
        dites = {p["cle"]: [a["libelle"] for a in p["attendues"]] for p in pm.vue(plan, [], demande, None)["parties"] if p["attendues"]}
        assert dites == {attendu: ["Le planning"]}


def test_un_titre_change_par_l_acheteur_compte_pour_ses_criteres():
    plan = [{**p, "titre": "Tri des zorglubs"} if p["cle"] == "partie_b.dechets" else p for p in pm.proposer([], [])]
    r = pm.rattacher_criteres(plan, [{"nom": "Valeur", "sous_criteres": [{"nom": "Zorglubs triés"}, {"nom": "Gestion des déchets"}]}])
    assert [c["nom"] for c in r["par_partie"]["partie_b.dechets"]] == ["Zorglubs triés", "Gestion des déchets"]


def test_a_couvrir_dit_dans_quel_chapitre_ajouter_la_partie():
    plan = pc.proposer([], _listes(REGLEMENT))
    criteres = [{"nom": "Valeur", "sous_criteres": [{"nom": "Gestion des déchets"}, {"nom": "Zorglub quantique"}, {"nom": "Moyens humains"}]}]
    r = pm.rattacher_criteres(plan, criteres)
    dechets, zorglub = r["a_couvrir"]
    ranges = {p["cle"]: p["chapitre"]["id"] for p in plan}
    assert dechets["chapitre"] == ranges["partie_b.dechets"] and zorglub["chapitre"] == ranges["partie_c.methodologie"]


def test_le_titre_du_chapitre_sert_un_sous_critere_que_ses_parties_ne_disent_pas():
    cadre = "1. Démarche innovante et moyens humains\nVos équipes.\n2. Méthodologie\nVotre méthode."
    plan = pc.proposer([], _listes(cadre, cadre=True))
    r = pm.rattacher_criteres(plan, [{"nom": "Valeur", "sous_criteres": [{"nom": "Innovation innovante"}]}])
    assert r["a_couvrir"] == [] and list(r["par_partie"]) == ["partie_a.organigramme"]              # la première partie du chapitre


def test_un_cadre_decoupe_comme_la_grille_de_notation_sert_chaque_critere_par_son_chapitre_entier():
    """« Contraintes du site » ne servait aucun critère, et la méthode du chantier servait aussi celui des essais."""
    noms = {"methode": "Méthodologie et organisation du chantier : phasage, contraintes du site", "essais": "Méthodologie de mise en service, essais et remise des DOE",
            "impact": "Mesures de réduction de l'impact environnemental du chantier"}
    titres = {"methode": "Méthodologie et organisation du chantier", "essais": "Méthodologie de mise en service, essais, contrôles et remise des DOE",
              "impact": "Mesures mises en œuvre pour réduire l’impact environnemental"}
    parties = {"methode": ["Phasage général", "Contraintes du site"], "essais": ["Mise en service", "Dossiers des ouvrages exécutés"],
               "impact": ["Transports et livraisons", "Poussières et propreté"]}
    plan = [{"cle": f"partie_c.ajout_{i}", "titre": titre, "chapitre": _chap(ch, titres[ch])}
            for i, (ch, titre) in enumerate((ch, t) for ch, liste in parties.items() for t in liste)]
    r = pm.rattacher_criteres(plan, _notes(*noms.values()))
    assert {p["cle"]: [c["nom"] for c in r["par_partie"][p["cle"]]] for p in plan} == {p["cle"]: [noms[p["chapitre"]["id"]]] for p in plan}


def test_un_chapitre_du_nom_du_sous_critere_le_sert_en_entier_meme_en_un_seul_mot():
    (cadre,) = listes_du_memoire([{"texte": "1. Entretien\n- Organisation, planning\n- Moyens humains et matériel\n2. Gestion des déchets\n", "cadre": True,
                                   "source": {"type": "cadre", "id": "c", "document": "Cadre.docx", "page": None}}])
    criteres = [{"nom": "Valeur technique", "poids": 40, "sous_criteres": [{"nom": "Entretien", "poids": 5}, {"nom": "Gestion des déchets", "poids": 5}]}]
    plan = pc.proposer(criteres, [cadre])
    par_partie = pm.rattacher_criteres(plan, criteres, cadre["parties"])["par_partie"]
    assert [(p["titre"], par_partie[p["cle"]][0]["nom"]) for p in plan if not p.get("retiree")] == [
        ("Entretien", "Entretien"), ("Organisation, planning", "Entretien"), ("Moyens humains et matériel", "Entretien"), ("Gestion des déchets", "Gestion des déchets")]


def test_un_critere_a_plusieurs_sujets_ne_tient_pas_dans_le_chapitre_d_un_seul():
    plan = [{"cle": f"partie_c.ajout_{i}", "titre": titre, "chapitre": _chap(str(i), titre)} for i, titre in enumerate(
        ["Gestion et valorisation des déchets", "Fiches des matériaux avec leur provenance", "Maîtrise des nuisances"])]
    nom = "Critère environnemental (gestion et valorisation des déchets, provenance des matériaux, maîtrise des nuisances)"
    assert len(pm.rattacher_criteres(plan, _notes(nom))["par_partie"]) == 3


_CADRE_COMME_LA_GRILLE = """2. Valeur technique
2.1. Moyens humains et qualification du personnel affecté au chantier, y compris sous-traitants et moyens matériels de la société
2.2. Indications concernant la provenance des fournitures, les références des fournisseurs et les fiches techniques des produits
2.3. Organisation de l'entreprise avec la maîtrise d'ouvrage, de la commande à la réception des travaux
2.4. Méthodologie du repérage des réseaux et marquage-piquetage
2.5. Méthodologie de remblaiement des tranchées et contrôle de compactage
2.6. Respect nombre de page du cadre de mémoire technique
3. Valeur environnementale
3.1. Indications concernant la provenance des fournitures de type matériaux recyclables, recyclés ou issus du réemploi et leur adéquation au contenu du projet
3.2. Note sur les moyens mis en œuvre pour assurer la gestion des déchets de chantier, les moyens entrepris par la société pour réduire les émissions
"""
_GRILLE = [
    {"nom": "Valeur technique", "poids": 40, "sous_criteres": [{"nom": nom, "poids": 8} for nom in (
        "Moyens humains et qualification du personnel affecté au chantier, sous-traitants et moyens matériels",
        "Provenance des fournitures, références des fournisseurs et fiches techniques",
        "Organisation de l'entreprise avec la maîtrise d'ouvrage, de la commande à la réception",
        "Méthodologie du repérage des réseaux et marquage-piquetage",
        "Méthodologie de remblaiement des tranchées et contrôle de compactage",
        "Respect nombre de page du cadre de mémoire technique")]},
    {"nom": "Valeur environnementale", "poids": 10, "sous_criteres": [{"nom": nom, "poids": 5} for nom in (
        "Provenance des matériaux recyclables, recyclés ou issus du réemploi et adéquation au projet",
        "Gestion des déchets, réduction des gaz à effet de serre, prévention des pollutions, développement durable")]},
]


def test_chaque_rubrique_d_un_cadre_decoupe_comme_la_grille_ne_sert_que_son_sous_critere():
    """« Moyens humains… et moyens matériels » : sa propre rubrique, pas aussi celle des fournisseurs et celle des déchets. La dernière,
    dont l'acheteur n'a pas repris les mots, se retrouve par le chapitre qui porte le nom du critère."""
    [suivie] = _listes(_CADRE_COMME_LA_GRILLE, cadre=True)
    plan = pc.proposer(_GRILLE, [suivie])
    r = pm.rattacher_criteres(plan, _GRILLE, suivie["parties"])
    notes = [s["nom"] for c in _GRILLE for s in c["sous_criteres"] if "page" not in s["nom"]]
    gardees = [p["cle"] for p in plan if not p["retiree"]]
    assert [[s["nom"] for s in r["par_partie"].get(cle, [])] for cle in gardees] == [[nom] for nom in notes]
    assert (r["total"], r["servis"]) == (7, 7)


def test_une_rubrique_que_le_cadre_ne_connait_plus_se_retrouve_a_son_titre():
    """Le plan validé avant que l'acheteur, ou Synorix, ne redécoupe le cadre : ses repères ont changé, pas ses titres."""
    [suivie] = _listes(_CADRE_COMME_LA_GRILLE, cadre=True)
    plan = [{**p, "attendue": p["attendue"] and f"ancien-{p['attendue']}"} for p in pc.proposer(_GRILLE, [suivie])]
    r = pm.rattacher_criteres(plan, _GRILLE, suivie["parties"])
    methodes = [[s["nom"] for s in noms] for cle, noms in r["par_partie"].items() if any(s["nom"].startswith("Méthodologie du repérage") for s in noms)]
    assert methodes == [["Méthodologie du repérage des réseaux et marquage-piquetage"]]


def test_un_sous_critere_va_d_abord_au_chapitre_qui_porte_le_nom_du_critere():
    liste = ("2. Valeur technique\n2.1. Phasage du chantier\n2.2. Évacuation des gravats et des déchets\n"
             "3. Valeur environnementale\n3.1. Tri, bennes et filières\n3.2. Bruit et poussières\n")
    criteres = [{"nom": "Valeur technique", "poids": 50, "sous_criteres": [{"nom": "Phasage", "poids": 50}]},
                {"nom": "Valeur environnementale", "poids": 10, "sous_criteres": [{"nom": "Gestion des déchets", "poids": 10}]}]
    [suivie] = _listes(liste, cadre=True)
    plan = pc.proposer(criteres, [suivie])
    siennes = [cle for cle, noms in pm.rattacher_criteres(plan, criteres, suivie["parties"])["par_partie"].items() if any("déchets" in s["nom"] for s in noms)]
    assert {p["chapitre"]["titre"] for p in plan if p["cle"] in siennes} == {"Valeur environnementale"}


def test_un_titre_du_cadre_ne_finit_pas_sur_des_points_de_suspension():
    dit = "Indiquer la provenance des fournitures les références des fournisseurs correspondants et les fiches techniques correspondant aux produits et prestations…"
    assert pc.titre_court(dit, exact=True) == dit.removesuffix(" et prestations…")
    assert pc.titre_court("Indiquer la provenance des fournitures et leurs fournisseurs", exact=True) == "Indiquer la provenance des fournitures et leurs fournisseurs"


def test_le_respect_du_nombre_de_pages_n_est_pas_une_partie_a_ecrire():
    [suivie] = _listes(_CADRE_COMME_LA_GRILLE, cadre=True)
    assert [len(p["sous"]) for p in suivie["parties"]] == [5, 2]
    assert not any("page" in p["titre"] for p in pc.proposer(_GRILLE, [suivie]))


@pytest.mark.parametrize("nom,de_forme", [
    ("Respect du nombre de pages maximum", True), ("Le non-respect de la limite de pages", True), ("Nombre de pages", True),
    ("Respect du nombre de pages et qualité de la méthodologie", False), ("Phasage et planning, 20 pages max", False), ("Respect du planning", False)])
def test_une_regle_de_forme_n_est_notee_sur_aucune_partie(nom, de_forme):
    assert bool(pm.rattacher_criteres([], _notes(nom))["total"]) is not de_forme


def test_une_rubrique_ne_prend_pas_le_sujet_par_lequel_commence_la_suivante():
    """Les matériaux recyclés, quand les fournisseurs sont dits plus haut : une partie à elle, et non celle des déchets, qui ferait écrire un
    chapitre « Valeur environnementale » de plus sous le titre."""
    [suivie] = _listes(_CADRE_COMME_LA_GRILLE, cadre=True)
    siennes = [(p["cle"], bool(p["attendue"])) for p in pc.proposer(_GRILLE, [suivie]) if not p["retiree"] and p["chapitre"]["titre"] == "Valeur environnementale"]
    assert siennes == [("partie_c.ajout_1", True), ("partie_c.mesures_environnementales", True)]


@pytest.mark.parametrize("titre,principales", [
    ("Organisation de l'entreprise avec la maîtrise d'ouvrage", ["partie_b.interlocuteur"]),
    ("Organisation de l'entreprise", ["partie_a.historique"]),
    ("Note sur les moyens mis en œuvre pour assurer la gestion des déchets", ["partie_b.dechets"]),
    ("Moyens entrepris par la société pour réduire les émissions de gaz à effet de serre", ["partie_c.mesures_environnementales"]),
    ("Moyens prévus pour réaliser les travaux", ["partie_c.effectifs", "partie_c.materiels"]),
    ("Réduction des gaz à effet de serre", ["partie_c.mesures_environnementales"]),
    ("Émissions sonores du chantier", []),
])
def test_les_moyens_d_une_action_parlent_de_l_action(titre, principales):
    assert [s.principale for s in sujets(titre)] == principales


def test_la_valorisation_des_cee_n_est_pas_celle_des_dechets():
    titres = ["Dispositif de mobilisation et de valorisation CEE", "Tri des déchets"]
    plan = [{"cle": f"partie_c.ajout_{i}", "titre": titre, "chapitre": _chap(str(i), titre)} for i, titre in enumerate(titres)]
    noms = ["Mobilisation et valorisation des CEE", "Gestion, tri et traçabilité des déchets de chantier"]
    par_partie = pm.rattacher_criteres(plan, _notes(*noms))["par_partie"]
    assert [[c["nom"] for c in par_partie[p["cle"]]] for p in plan] == [[noms[0]], [noms[1]]]


def _chap(identifiant, titre="T"):
    return {"id": identifiant, "titre": titre}


def test_un_plan_par_chapitres_est_regroupe_et_verifie():
    a, b, c = (pm._partie(cle, cle, None, _chap(i, t)) for cle, i, t in (
        ("partie_c.delai", "chap_1", " Un  "), ("partie_a.historique", "chap_2", "Deux"), ("partie_b.dechets", "chap_1", "Autre")))
    sortie = pm.valider([a, b, c])
    assert [p["cle"] for p in sortie] == ["partie_c.delai", "partie_b.dechets", "partie_a.historique"]
    assert [p["chapitre"]["titre"] for p in sortie] == ["Un", "Un", "Deux"]                          # un titre par chapitre
    for mauvais in ([a, pm._partie("partie_b.dechets", "D")], [pm._partie("partie_b.dechets", "D", None, _chap("chap_1", "  "))],
                    [pm._partie(f"partie_a.ajout_{i}", "D", None, _chap(f"chap_{i}")) for i in range(1, 32)]):
        with pytest.raises(ValueError):
            pm.valider(mauvais)


def test_un_plan_sans_chapitre_n_en_garde_aucune_trace():
    plan = pm.proposer([], [])
    assert all("chapitre" not in p for p in plan)
    assert pm.valider([{**p, "chapitre": None} for p in plan]) == plan                                # ce que renvoie l'écran


def test_changer_de_plan_garde_les_fiches_et_les_parties_de_l_entreprise():
    habituel = pm.proposer([], [])
    par_cle = {p["cle"]: p for p in habituel}
    par_cle["partie_b.dechets"]["fiche"] = {**pm.FICHE_VIDE, "voulu": "Nos bennes"}
    habituel += [{**pm._partie("partie_c.ajout_1", "Suivi connecté"), "fiche": {**pm.FICHE_VIDE, "voulu": "Une application"}},
                 pm._partie("partie_b.ajout_2", "Drone sur le site occupé"),
                 {**pm._partie("partie_b.ajout_3", "Abandonnée"), "retiree": True}]
    listes = _listes(CADRE, cadre=True)
    plan = pm.reprendre(pc.proposer([], listes), habituel)
    dechets = next(p for p in plan if p["cle"] == "partie_b.dechets")
    assert dechets["fiche"]["voulu"] == "Nos bennes" and not dechets["retiree"]                        # elle a quelque chose à dire
    assert next(p for p in plan if p["cle"] == "partie_a.historique")["retiree"]                       # celle-ci n'avait rien
    ajoutees = {p["titre"]: p for p in plan if ".ajout_" in p["cle"]}
    assert set(ajoutees) == {"Analyse des contraintes et difficultés du site", "Suivi connecté", "Drone sur le site occupé"}
    assert ajoutees["Suivi connecté"]["fiche"]["voulu"] == "Une application"
    assert ajoutees["Drone sur le site occupé"]["chapitre"]["titre"] == "Mode opératoire et conduite du chantier"      # « site »
    assert len({p["cle"] for p in plan}) == len(plan)
    # et retour : la fiche et les deux parties suivent, sans les rubriques de l'acheteur qu'elle n'a pas remplies
    retour = pm.reprendre(pm.proposer([], parties_des_listes(listes)), plan)
    assert next(p for p in retour if p["cle"] == "partie_b.dechets")["fiche"]["voulu"] == "Nos bennes"
    assert {p["titre"] for p in retour if ".ajout_" in p["cle"]} == {"Suivi connecté", "Drone sur le site occupé"}
    assert all("chapitre" not in p for p in retour)


@pytest.mark.parametrize("titre, sujet", [
    ("Fourniture de l’organigramme général de la société", "partie_a.organigramme"), ("Fourniture d'un planning détaillé", "partie_c.delai"),
    ("Production d'un plan d'installation de chantier", "partie_b.demarrage"),
    ("Fourniture des matériaux", "partie_a.fournisseurs"), ("Fourniture de béton", "partie_a.fournisseurs")])
def test_fourniture_d_un_document_ne_parle_pas_des_fournisseurs(titre, sujet):
    """Brest : l'organigramme que le cadre demande recevait les fiches des fournisseurs."""
    assert sujets(titre)[0].principale == sujet


@pytest.mark.parametrize("titre", ["Recyclage des matériaux lors de la déconstruction du mur", "Le réemploi des matériaux", "Évacuation des matériaux"])
def test_recycler_des_materiaux_ne_parle_pas_des_fournisseurs(titre):
    assert "partie_a.fournisseurs" not in {cle for s in sujets(titre) for cle in (s.principale, *s.gardees, *s.jumelles)}


# ── Les pièces de l'offre tirées du mémoire ─────────────────────────────────

SANS_QUALITE = ("Le mémoire technique comprendra :\n- la méthodologie de réalisation ;\n- les moyens humains et matériels ;\n"
                "- le recyclage des matériaux.\nArticle 7. Jugement")


def _rangee(plan, cle):
    """(gardée, titre de son chapitre) de cette partie."""
    return next((not p["retiree"], p["chapitre"]["titre"]) for p in plan if p["cle"] == cle)


def test_la_piece_tiree_du_memoire_garde_sa_partie_au_plan():
    """Plérin : aucun critère ne note la qualité, mais le SOPAQ est exigé dans son fichier ; sans la partie, il sortait vide."""
    listes, cle = _listes(SANS_QUALITE), "partie_b.qualite_ouvrages"
    assert _rangee(pc.proposer([], listes), cle)[0] is False
    assert _rangee(pc.proposer([], listes, ["SOPAQ", "SOGED"]), cle) == (True, "Méthodologie de réalisation")
    assert _rangee(pc.proposer([], listes, ["Sous-détail de prix"]), cle)[0] is False


def test_une_piece_dont_le_plan_parle_deja_n_y_ajoute_rien():
    listes = _listes(SANS_QUALITE)
    assert _gardees(pc.proposer([], listes, ["SOGED"])) == _gardees(pc.proposer([], listes))       # « le recyclage des matériaux » est sa partie


def test_un_cadre_impose_ne_recoit_pas_la_partie():
    listes = _listes(CADRE, cadre=True)
    assert _gardees(pc.proposer([], listes, ["SOPAQ"])) == _gardees(pc.proposer([], listes))


# ── Un cadre par critère ──────────────────────────────────────────────────────────

def _cadre_lu(octets: bytes, nom: str, groupe=(True, False)) -> dict:
    [liste] = listes_du_memoire([{"texte": texte_docx(io.BytesIO(octets)), "source": {"document": nom}, "cadre": True, "groupe": groupe}])
    return liste


def _noms(suivis: list[dict]) -> list[str]:
    return [l["parties"][0]["source"]["document"] for l in suivis]


def test_les_cadres_de_chaque_critere_font_un_seul_plan_dans_l_ordre_de_leurs_numeros():
    technique, environnement = _cadre_lu(cadre_par_critere(*TECHNIQUE), "Annexe 2"), _cadre_lu(cadre_par_critere(*ENVIRONNEMENT), "Annexe 3")
    for ordre in ([technique, environnement], [environnement, technique]):
        assert _noms(pc.cadres_reunis(ordre)) == ["Annexe 2", "Annexe 3"]


def test_un_cadre_par_critere_avec_un_seul_chapitre_chacun():
    listes = [_cadre_lu(cadre([("Question", "Réponse du candidat"), (question, "")]), nom) for question, nom in (("Moyens humains", "A"), ("Planning", "B"))]
    assert _noms(pc.cadres_reunis(listes)) == ["A", "B"]
    assert pc.cadres_reunis(listes[:1]) == [] and pc.cadres_reunis([]) == []


def test_un_cadre_a_cote_vient_en_dernier():
    """Martigné : trois questions sur l'insertion, pour un lot, à côté du cadre technique de tous."""
    action = _cadre_lu(cadre("ACTION D'INSERTION", "1. Accueil du stagiaire", "2. Partenaires de l'emploi", "3. Suivi de l'immersion"), "1. Action.docx")
    technique = _cadre_lu(cadre("- Moyens humains", "- Méthodologie"), "2. Mémoire.docx")
    assert _noms(pc.cadres_reunis([{**action, "a_cote": True}, technique])) == ["2. Mémoire.docx", "1. Action.docx"]


def test_le_memoire_environnemental_vient_apres_le_memoire_technique():
    """Brest : deux cadres sans numéro, l'environnemental lu en premier."""
    environnement = _cadre_lu(cadre("- les catégories de déchets", "- les filières de recyclage"), "Cadre de mémoire environnemental.docx")
    technique = _cadre_lu(cadre("- Moyens humains", "- Méthodologie"), "Cadre de mémoire technique.docx")
    assert _noms(pc.cadres_reunis([environnement, technique])) == _noms(pc.cadres_reunis([technique, environnement])) == [
        "Cadre de mémoire technique.docx", "Cadre de mémoire environnemental.docx"]


@pytest.mark.parametrize("second", [
    lambda: _cadre_lu(cadre_par_critere(*TECHNIQUE), "Le même en PDF"),
    lambda: _cadre_lu(cadre("1. Organisation et méthodologie", "Phases.", "2. Démarche environnementale", "Déchets."), "Une autre version"),
    lambda: _cadre_lu(cadre_par_critere(*ENVIRONNEMENT), "Celui d'un autre lot", (False, False)),
    lambda: _cadre_lu(cadre_par_critere(*ENVIRONNEMENT), "Un tableur", (True, True)),
    lambda: {**_cadre_lu(cadre_par_critere(*ENVIRONNEMENT), "Une pièce technique"), "plan": False},
], ids=["deux formats", "deux versions", "autre lot", "tableur", "hors plan"])
def test_un_cadre_qui_redit_le_premier_ou_n_est_pas_du_meme_groupe_ne_s_ajoute_pas(second):
    assert _noms(pc.cadres_reunis([_cadre_lu(cadre_par_critere(*TECHNIQUE), "Annexe 2"), second()])) == ["Annexe 2"]


def test_un_tableau_a_remplir_donne_ses_questions_et_rien_de_plus():
    """Une introduction n'aurait pas de case."""
    plan = pc.proposer([], [_cadre_lu(cadre_par_critere(*TECHNIQUE), "Annexe 2")])
    gardees = [(p["chapitre"]["titre"], p["titre"]) for p in plan if not p["retiree"]]
    methode, moyens = "Méthodologie et organisation du chantier", "Moyens humains et matériels affectés au chantier"
    assert gardees == [(methode, "Phasage et installation"), (methode, "Modes opératoires"),
                       (moyens, "Encadrement et interlocuteurs"), (moyens, "Matériels mobilisés")]


SIX = ("CADRE DE MÉMOIRE\n1 – Moyens et qualifications des personnels de l'entreprise\n2 – Organisation, méthodologie et moyens dédiés au chantier\n"
       "3 – Calendrier d'exécution et respect des délais\n4 – Qualité des matériaux et matériels proposés\n"
       "5 – Démarche environnementale et engagements RSE\n6 – Maîtrise de la qualité, de la sécurité, des contrôles et de la réception\n")


def _six(*relevees):
    """Le plan proposé avec ce cadre et ces demandes relevées ailleurs : {chapitre: titres de ses parties gardées}, et ce que l'écran dit demandé."""
    listes = [*_listes(SIX, cadre=True), *(l for texte in relevees for l in _listes(texte))]
    plan = pc.proposer([], listes)
    _par_id, dites = pm.demandes(plan, [p for l in listes for p in l["parties"]])
    return {chapitre[:12]: [titre for _cle, titre in parties] for chapitre, parties in _gardees(plan)}, [d["libelle"] for l in dites.values() for d in l]


def test_une_liste_va_au_chapitre_dont_elle_parle():
    """Vu sur un vrai règlement : le DOE et la protection des ouvrages, demandés avec les autocontrôles, étaient rangés dans la méthodologie."""
    qualite, _ = _six("Mémoire technique, rubrique 6 : décrire autocontrôles, essais, non-conformités, prévention, protection des ouvrages, DOE et réception.")
    assert {"Non-conformités", "Protection des ouvrages"} <= set(qualite["Maîtrise de "]) and "Non-conformités" not in qualite["Organisation"]
    dechets, _ = _six("Mémoire technique, rubrique 5 : décrire la gestion et la traçabilité des déchets, la réduction des nuisances, la maîtrise des "
                      "consommations et le suivi.")
    assert {"Gestion et traçabilité des déchets", "Maîtrise des consommations et suivi"} <= set(dechets["Démarche env"])
    assert not {titre for titres in dechets.values() for titre in titres if titre.startswith(("Décrire", "Suivi"))}


def test_une_liste_qui_parle_de_tout_ne_va_a_aucun_chapitre():
    r = pc._Rangement(_listes(SIX, cadre=True)[0])
    demandes = [{"id": str(i), "libelle": x} for i, x in enumerate(("Le planning", "Les déchets", "Les moyens humains", "Les contrôles", "Les accès"))]
    assert r._de_la_liste(demandes) is None and r._de_la_liste([]) is None


def test_gerer_n_est_pas_un_sujet():
    r = pc._Rangement(_listes("Le mémoire technique comprendra :\n- Organisation du chantier et méthodologie ;\n- Gestion des déchets ;\n- Planning.\n")[0])
    demandes = [{"id": x, "libelle": f"Gestion des {x}"} for x in ("accès", "riverains", "livraisons")]
    assert r._de_la_liste(demandes) is None, "la gestion des accès n'est pas une affaire de déchets"


def test_le_reglement_qui_redit_les_chapitres_du_cadre_n_ajoute_rien():
    redites = ["Moyens et qualifications", "Organisation et méthodologie", "Calendrier d'exécution", "Matériaux et matériels", "Démarche environnementale et RSE"]
    texte = "Le mémoire technique comprendra :\n" + "".join(f"- {r} ;\n" for r in redites) + "Article 7. Jugement"
    assert _six(texte) == (_six()[0], []), "chaque chapitre porte déjà cette demande"
    assert _six(texte.replace("Matériaux et matériels", "Garantie des matériaux"))[1] == ["Garantie des matériaux"], "ce que le titre du chapitre ne dit pas reste demandé"


def test_la_methodologie_va_a_la_sous_rubrique_qui_la_demande():
    """« L'organisation et la méthodologie… » sous « Méthodologie et organisation du chantier » : le texte de fond est là, pas en introduction."""
    def cles(*puces):
        texte = "Méthodologie et organisation du chantier – 15 points :\n" + "".join(f"- {p}\n" for p in puces) + "Moyens humains – 5 points :\n"
        plan = pc.proposer([], _listes(texte + "Gestion des déchets – 5 points :\n", cadre=True))
        return [(p["titre"], p["cle"]) for p in plan if not p["retiree"] and p["chapitre"]["titre"].startswith("Méthodologie")]

    organisation = "L'organisation et la méthodologie mises en œuvre afin de réaliser les prestations attendues au CCTP"
    assert (organisation, "partie_c.methodologie") in cles(organisation, "Gestion des interfaces")
    deux = dict(cles(organisation, "Méthodologie d'exécution"))
    assert deux["Méthodologie d'exécution"] == "partie_c.methodologie" and deux[organisation] == "partie_b.demarrage"


@pytest.mark.parametrize("sous_traitance, critere, attendus", [
    ("En cas de sous-traitance, préciser les entreprises", "Qualité des moyens matériels et des matériaux proposés", ["Matériel proposé", "Matériaux proposés"]),
    ("En cas de sous-traitance, préciser les entreprises", "Qualité des moyens matériels et du personnel", ["Matériel proposé"]),
    ("Fournisseurs et sous-traitants", "Qualité des moyens matériels et des matériaux proposés", ["Matériel proposé"]),
    ("Approvisionnements du chantier", "Qualité des moyens matériels et des matériaux proposés", ["Matériel proposé"]),
    ("Provenance des matériaux, sous-traitance", "Qualité des moyens matériels et des matériaux proposés", ["Matériel proposé"])])
def test_des_materiaux_notes_ont_leur_partie(sous_traitance, critere, attendus):
    """Morlaix : 10 % de la note portaient aussi sur « des matériaux proposés », et seule la partie de la sous-traitance tenait ce sujet."""
    texte = f"Le mémoire technique comprendra :\n- Méthodologie d'exécution ;\n- Matériel proposé ;\n- Planning d'intervention ;\n- {sous_traitance}.\n"
    plan = pc.proposer(_notes("Méthodologie", critere), _listes(texte))
    assert [p["titre"] for p in plan if not p["retiree"] and p["chapitre"]["titre"] == "Matériel proposé" and p["cle"] != "partie_c.effectifs"] == attendus
