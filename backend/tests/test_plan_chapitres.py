"""Le plan du mémoire suit celui de l'acheteur : ses rubriques en chapitres, dans son ordre et sous ses titres. Textes inventés."""
import pytest

from services import plan_chapitres as pc
from services import plan_memoire as pm
from services.parties_annoncees import listes_du_memoire, parties_des_listes
from services.sujets_memoire import sujets
from tests.annonces_memoire import ANNONCES, CADRES

CADRE = CADRES[0][1]                  # trois rubriques, la première avec trois analyses en tirets
CANEVAS = CADRES[1][1]                # cinq rubriques, sous-rubriques numérotées
REGLEMENT = ("Le mémoire technique comprendra :\n- les moyens humains affectés au chantier ;\n- la méthodologie ;\n"
             "- le planning.\nArticle 7. Jugement")


def _listes(texte, cadre=False, **plus):
    return listes_du_memoire([{"texte": texte, "source": {"document": "Cadre.docx" if cadre else "RC.pdf"}, "cadre": cadre, **plus}])


def _gardees(plan):
    """[(titre du chapitre, [(clé, titre) de ses parties gardées])]"""
    return [(titre, [(p["cle"], p["titre"]) for p in plan if p["chapitre"]["id"] == i and not p["retiree"]])
            for i, titre in pm.chapitres_du_plan(plan).items()]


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
    ("Un dispositif de suivi connecté du chantier", []),
    ("Analyse des contraintes et difficultés du site occupé", []),
    ("Variantes", []),
])
def test_de_quoi_parle_une_rubrique(titre, cles):
    assert [s.principale for s in sujets(titre)] == cles


def test_deux_mots_pour_un_meme_sujet_gardent_le_plus_large():
    for titre in ("Effectifs et moyens humains", "Moyens humains et effectifs"):
        assert [s.gardees for s in sujets(titre)] == [("partie_a.organigramme", "partie_a.roles_missions", "partie_c.effectifs")]


# ── Titres ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("libelle, titre", [
    ("Les moyens humains", "Moyens humains"),
    ("L'organigramme du chantier", "Organigramme du chantier"),
    ("Des indications concernant la provenance des principales fournitures et, éventuellement, les coordonnées des fabricants",
     "Provenance des principales fournitures"),
    ("Une note indiquant les principales mesures prévues pour la sécurité", "Principales mesures prévues pour la sécurité"),
    ("La présentation d'une liste de chantiers comparables", "Liste de chantiers comparables"),
    ("La présentation des équipes", "Présentation des équipes"),
    ("Un programme d'exécution des ouvrages indiquant de façon sommaire la durée prévisionnelle des différentes phases du…",
     "Programme d'exécution des ouvrages"),
    ("Des plans d'ensemble", "Plans d'ensemble"),
    ("Le candidat précisera les moyens humains", "Moyens humains"),
    ("L'entreprise devra obligatoirement joindre un planning détaillé", "Planning détaillé"),
    ("Le candidat fournit une note sur la gestion des déchets", "Gestion des déchets"),
    ("L'entreprise et ses moyens", "Entreprise et ses moyens"),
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
    note = "Une note environnementale comprendra :\n- le tri des déchets ;\n- les nuisances ;\n- le transport des matériaux.\nArticle 3"
    listes = _listes(note) + _listes(REGLEMENT)
    assert [l["memoire"] for l in listes] == [False, True]
    assert pc.liste_du_plan(listes) is listes[1]
    assert pc.liste_du_plan(listes[:1]) is listes[0]                   # « note technique » : le mémoire sous un autre nom


def test_deux_rubriques_font_un_cadre_mais_pas_un_plan_de_reglement():
    deux = "1. Moyens humains\nVos équipes.\n2. Méthodologie\nVotre méthode."
    assert len(pm.chapitres_du_plan(pc.proposer([], _listes(deux, cadre=True)))) == 2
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
    assert list(pm.chapitres_du_plan(plan)) == [p["id"] for p in liste["parties"]]                 # ses rubriques, dans son ordre
    assert all(parties for _titre, parties in _gardees(plan))                                      # aucune n'est vide
    modele = [p["cle"] for p in plan if ".ajout_" not in p["cle"]]
    assert sorted(modele) == sorted(p["cle"] for p in pm.parties_de_base())                        # le modèle entier, une fois
    assert len(plan) <= 50 and pm.valider(plan) == plan
    titres = [t for _c, parties in _gardees(plan) for _cle, t in parties]
    assert not any(t.endswith("…") for t in [*titres, *pm.chapitres_du_plan(plan).values()])


def test_un_tres_grand_cadre_garde_un_plan_lisible():
    themes = ("Moyens humains", "Moyens matériels", "Méthodologie", "Planning", "Sécurité", "Déchets", "Nuisances", "Qualité")
    cadre = "\n".join(f"{i}. {themes[i % 8]} volet {i}\n" + "\n".join(f"{i}.{j} Phasage de la zone {i} {j}" for j in range(1, 11))
                      for i in range(1, 21))
    listes = _listes(cadre, cadre=True)
    assert len(listes[0]["parties"]) == 20 and len(listes[0]["parties"][0]["sous"]) == 10
    plan = pc.proposer([], listes)
    assert len(pm.chapitres_du_plan(plan)) == 20 and len(plan) <= 50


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
    titres = list(pm.chapitres_du_plan(pc.proposer([], listes)).values())
    assert titres[0] == "Moyens humains de l'entreprise" and len(set(titres)) == 3


def test_une_partie_se_range_dans_le_chapitre_du_meme_sujet_sinon_des_memes_mots():
    cadre = "1. Moyens humains\nVos équipes.\n2. Démarche environnementale\n3. Contraintes du site occupé\n4. Méthodologie\n"
    cctp = "Le mémoire technique comprendra :\n- la gestion des déchets ;\n- un plan de circulation des usagers du site ;\n- le phasage.\nArticle 2"
    chapitres = dict(_gardees(pc.proposer([], _listes(cadre, cadre=True) + _listes(cctp, plan=False))))
    assert "partie_b.dechets" in [cle for cle, _t in chapitres["Démarche environnementale"]]
    assert [t for _c, t in chapitres["Contraintes du site occupé"]] == ["Contraintes du site occupé", "Plan de circulation des usagers du site"]


def test_un_sous_critere_que_rien_ne_sert_garde_sa_partie_dans_le_chapitre_le_plus_proche():
    criteres = [{"nom": "Valeur technique", "poids": 60, "sous_criteres": [
        {"nom": "Gestion des déchets", "poids": 20}, {"nom": "Planning", "poids": 20}, {"nom": "Références", "poids": 20}]},
        {"nom": "Prix des prestations", "poids": 40}]
    avant = {cle for _t, parties in _gardees(pc.proposer([], _listes(REGLEMENT))) for cle, _titre in parties}
    plan = pc.proposer(criteres, _listes(REGLEMENT))
    chapitres = dict(_gardees(plan))
    gardees = {cle for parties in chapitres.values() for cle, _titre in parties}
    assert gardees - avant == {"partie_b.dechets", "partie_a.references"}               # « Planning » a déjà son chapitre
    assert ("partie_a.references", "Références chantiers") in chapitres["Moyens humains affectés au chantier"]
    assert pm.rattacher_criteres(plan, criteres)["a_couvrir"] == []
    # deux sous-critères que la même partie sert n'en gardent qu'une
    deux = [{"nom": "Valeur", "sous_criteres": [{"nom": "Gestion des déchets"}, {"nom": "Recyclage des déchets"}]}]
    assert {p["cle"] for p in pc.proposer(deux, _listes(REGLEMENT)) if not p["retiree"]} - avant == {"partie_b.dechets"}


def test_ce_que_demande_une_autre_piece_se_range_sans_doublon():
    cctp = ("Le mémoire technique devra comporter :\n- le planning détaillé ;\n- la gestion des déchets ;\n"
            "- un zorglub quantique ;\n- l'affectation des moyens humains.\nArticle 2")
    listes = _listes(REGLEMENT) + _listes(cctp, plan=False)
    plan = pc.proposer([], listes)
    seul = pc.proposer([], listes[:1])
    nouvelles = [p for p in plan if not p["retiree"] and p["cle"] not in {q["cle"] for q in seul if not q["retiree"]}]
    ids = {p["libelle"]: p["id"] for p in listes[1]["parties"]}
    assert {(p["cle"], p["titre"], p["attendue"]) for p in nouvelles} == {
        ("partie_b.dechets", "Traitement des déchets", ids["La gestion des déchets"]),
        ("partie_c.ajout_1", "Zorglub quantique", ids["Un zorglub quantique"])}


def test_une_rubrique_deja_dite_en_d_autres_mots_n_est_pas_doublee():
    cadre = "1. Contraintes du site occupé\nDites comment vous les traitez.\n2. Moyens humains\n3. Méthodologie\n"
    reglement = "Le mémoire technique comprendra :\n- les contraintes liées au site occupé ;\n- les moyens humains.\nArticle 7"
    plan = pc.proposer([], _listes(cadre, cadre=True) + _listes(reglement))
    assert [p["titre"] for p in plan if ".ajout_" in p["cle"]] == ["Contraintes du site occupé"]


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
