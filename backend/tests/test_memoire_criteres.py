"""E1 — rattachement des sous-critères du RC aux parties du mémoire (déterministe, 0 appel IA).

Les critères et les textes ci-dessous sont inventés : aucun texte de DCE."""
import re
from pathlib import Path

import pytest

from models.memoire import MemoireTechnique
from models.organization import Organization
from models.project import Project
from services import memoire_criteres as mc
from services.memoire_criteres import rattacher

TEXTE_VIDE = {"preambule": "", "partie_a": {}, "partie_b": {}, "partie_c": {}}


def _memoire(**sections):
    """Un mémoire inventé : sections = {"partie_a.effectifs": "texte", ...}."""
    contenu = {"preambule": "Présentation.", "partie_a": {}, "partie_b": {}, "partie_c": {}}
    for cle, texte in sections.items():
        part, sous = cle.split(".")
        contenu[part][sous] = texte
    return contenu


def _criteres(*sous, poids=60, nom="Qualité de l'offre technique"):
    return [
        {"nom": "Prix des travaux", "poids": 40, "sous_criteres": []},
        {"nom": nom, "poids": poids, "sous_criteres": [{"nom": n, "poids": p} for n, p in sous]},
    ]


def _par_nom(resultat):
    return {s["nom"]: s for s in resultat["sous_criteres"]}


def test_un_sous_critere_est_rattache_aux_parties_qui_en_parlent():
    contenu = _memoire(**{
        "partie_a.roles_missions": "Le chef de chantier encadre l'équipe humaine affectée au marché.",
        "partie_c.effectifs": "Cinq compagnons et deux ouvriers qualifiés composent l'effectif du chantier.",
        "partie_b.dechets": "Les déchets sont triés en benne.",
    })
    res = rattacher(contenu, _criteres(("Moyens humains mobilisés", 15)))
    s = _par_nom(res)["Moyens humains mobilisés"]
    assert s["poids"] == 15
    assert s["critere"] == "Qualité de l'offre technique"
    assert "partie_a.roles_missions" in s["sections"]
    assert "partie_c.effectifs" in s["sections"]
    assert "partie_b.dechets" not in s["sections"]


def test_un_sous_critere_peut_couvrir_plusieurs_parties():
    contenu = _memoire(**{
        "partie_b.securite": "La prévention des risques et l'hygiène sont suivies chaque jour.",
        "partie_c.hygiene_securite": "Hygiène et sécurité : port des EPI, prévention des accidents.",
        "partie_c.mesures_environnementales": "Mesures environnementales : les nuisances de bruit et de poussière sont limitées.",
    })
    res = rattacher(contenu, _criteres(("Hygiène, sécurité et environnement", 10)))
    s = _par_nom(res)["Hygiène, sécurité et environnement"]
    assert set(s["sections"]) >= {"partie_b.securite", "partie_c.hygiene_securite",
                                  "partie_c.mesures_environnementales"}
    assert s["traite"] is True


def test_accents_casse_et_pluriels_sont_ignores():
    contenu = _memoire(**{"partie_b.dechets": "LES DÉCHET DE CHANTIER SONT TRIÉS ET ÉVACUÉS."})
    res = rattacher(contenu, _criteres(("Gestion des déchets", 5)))
    assert _par_nom(res)["Gestion des déchets"]["sections"] == ["partie_b.dechets"]


def test_un_sous_critere_sans_partie_est_a_couvrir():
    contenu = _memoire(**{"partie_b.dechets": "Les déchets sont triés en benne."})
    res = rattacher(contenu, _criteres(("Moyens humains mobilisés", 15), ("Gestion des déchets", 5)))
    assert [a["nom"] for a in res["a_couvrir"]] == ["Moyens humains mobilisés"]
    a = res["a_couvrir"][0]
    assert a["poids"] == 15 and a["critere"] == "Qualité de l'offre technique"
    assert _par_nom(res)["Moyens humains mobilisés"]["traite"] is False
    assert _par_nom(res)["Gestion des déchets"]["traite"] is True


def test_le_prix_n_entre_jamais_dans_le_rattachement():
    contenu = _memoire(**{"partie_a.activites": "Notre prix est le meilleur, nos coûts sont maîtrisés."})
    criteres = [
        {"nom": "Prix des prestations", "poids": 40, "sous_criteres": [
            {"nom": "Prix global et forfaitaire", "poids": 40}]},
        {"nom": "Valeur technique", "poids": 60, "sous_criteres": [
            {"nom": "Coût de la maintenance", "poids": 10},
            {"nom": "Tarifs des options", "poids": 5},
            {"nom": "Gestion des déchets", "poids": 5}]},
        {"nom": "Valeur économique", "poids": 50},
    ]
    res = rattacher(contenu, criteres)
    noms = {s["nom"] for s in res["sous_criteres"]}
    assert noms == {"Gestion des déchets"}
    assert [a["nom"] for a in res["a_couvrir"]] == ["Gestion des déchets"]


def test_l_ecran_et_le_serveur_reconnaissent_le_prix_aux_memes_mots():
    ts = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "memoireCriteres.ts").read_text(encoding="utf-8")
    assert re.findall(r"'([^']+)'", ts.split("const PRIX = [")[1].split("]")[0]) == list(mc._PRIX)
    assert ts.split("const CHIFFRES_SANS_PRIX = /")[1].split("/g\n")[0] == mc._CHIFFRES_SANS_PRIX.pattern


@pytest.mark.parametrize("nom, prix", [
    ("Expérience du personnel d'encadrement (CV du chef de chantier avec références chiffrées)", False),
    ("Objectifs chiffrés de tri des déchets", False), ("Engagements environnementaux chiffrés", False),
    ("Offre chiffrée", True), ("Cohérence du chiffrage", True), ("Références chiffrées et prix des options", True),
])
def test_des_nombres_ne_sont_pas_un_prix(nom, prix):
    assert mc._est_prix(nom) is prix


def test_un_placeholder_ne_couvre_rien():
    contenu = _memoire(**{"partie_b.dechets": "[SECTION À RÉGÉNÉRER : partie_b.dechets] déchets"})
    res = rattacher(contenu, _criteres(("Gestion des déchets", 5)))
    assert _par_nom(res)["Gestion des déchets"]["traite"] is False


def test_deux_mots_de_l_acheteur_pour_une_meme_chose():
    assert mc._racines_precises("Reconnaissance du chantier") == mc._racines_precises("Visite sur site") - mc._racines("site") != frozenset()
    assert mc._racines_precises("Moyens d'exécution") == frozenset()
    noms = [("Valeur technique", "Visite sur site"), ("VALEUR  TECHNIQUE", "visite, sur site"), ("Environnement", "Visite sur site")]
    ids = [mc.id_du_critere(*n) for n in noms]
    assert ids[0] == ids[1] != ids[2] and all(re.fullmatch(r"att_[0-9a-f]{10}", i) for i in ids)


@pytest.mark.parametrize("nom, general", [
    ("Valeur technique", True), ("Mémoire technique", True), ("Qualité technique de l'offre", True), ("Pertinence de la réponse", True),
    ("Valeur technique appréciée au vu de la méthodologie et du planning", True),       # la pièce sur laquelle on juge n'est pas le sujet
    ("Valeur technique au regard du mémoire justificatif", True), ("Qualité des prestations, jugée sur la base du mémoire", True),
    ("Note méthodologique", False), ("Qualité des ouvrages", False), ("Qualité", False), ("Moyens", False), ("Références", False),
    ("Compréhension du besoin", False), ("Moyens humains appréciés au vu des CV", False), ("Insertion sociale", False),
])
def test_un_critere_general_porte_sur_tout_le_memoire(nom, general):
    assert mc.est_general(nom) is general
    assert mc.unites_precises([{"nom": nom, "poids": 10}]) == ([] if general else [(nom, nom, 10)])
    assert mc.detailles([{"nom": nom, "poids": 10}]) is not general


def test_deux_volets_ne_se_repondent_pas():
    """Vu sur un vrai cadre : « Volet environnemental » passait pour servir aussi le « Volet social »."""
    assert mc._racines("Volet environnemental") == mc._racines("environnementale") and not mc._racines("Volet")
    assert mc._racines("Volets roulants") == mc._racines("roulant")


def test_un_sous_critere_en_mots_courants_se_lit_par_son_sujet():
    contenu = _memoire(**{"partie_c.effectifs": "Huit compagnons.", "partie_a.historique": "Depuis 1990."})
    assert rattacher(contenu, _criteres(("Moyens", 20)))["sous_criteres"][0]["sections"] == ["partie_c.effectifs"]
    assert rattacher(_memoire(**{"partie_a.historique": "Depuis 1990."}), _criteres(("Moyens", 20)))["a_couvrir"][0]["nom"] == "Moyens"


def test_le_chapitre_d_un_sous_critere_lui_repond():
    """Même quand ses parties n'en reprennent pas les mots ; les autres parties, qui les emploient, ne sont pas citées."""
    nom = "Compréhension du besoin"
    chapitre = {"id": mc.id_du_critere("Qualité de l'offre technique", nom), "titre": nom, "numero": "1"}
    contenu = _memoire(**{"partie_c.ajout_1": "Trois classes à livrer.", "partie_c.delai": "Compréhension du besoin et du planning, au besoin."})
    contenu["_plan"] = {"parties": [{"partie": "partie_c", "sous_cle": "ajout_1", "titre": "Enjeux", "chapitre": chapitre, "numero": "1.1"},
                                    {"partie": "partie_c", "sous_cle": "delai", "titre": "Délai", "chapitre": {**chapitre, "id": "chap_2"}, "numero": "2"}]}
    assert rattacher(contenu, _criteres((nom, 20)))["sous_criteres"][0]["sections"] == ["partie_c.ajout_1"]


def test_un_critere_general_sans_detail_n_est_pas_a_couvrir():
    # « Valeur technique » seul : il se lit sur l'ensemble du mémoire, pas dans une partie.
    criteres = [{"nom": "Prix", "poids": 40, "sous_criteres": []},
                {"nom": "Valeur technique", "poids": 60, "sous_criteres": []}]
    res = rattacher(_memoire(**{"partie_a.activites": "Nos activités."}), criteres)
    assert res["sous_criteres"] == [] and res["a_couvrir"] == []


def test_un_critere_precis_sans_sous_critere_est_une_unite():
    criteres = [{"nom": "Prix", "poids": 40, "sous_criteres": []},
                {"nom": "Délai d'exécution", "poids": 20, "sous_criteres": []},
                {"nom": "Valeur technique", "poids": 40, "sous_criteres": []}]
    contenu = _memoire(**{"partie_c.delai": "Le délai de travaux est de quatre mois, calendrier joint."})
    res = rattacher(contenu, criteres)
    s = _par_nom(res)["Délai d'exécution"]
    assert s["poids"] == 20 and s["critere"] == "Délai d'exécution"
    assert "partie_c.delai" in s["sections"]


def _grille(*criteres):
    return [{"nom": nom, "poids": poids, "sous_criteres": [{"nom": f"{nom} {n}", "poids": p} for n, p in enumerate(sous)]} for nom, poids, *sous in criteres]


@pytest.mark.parametrize("grille, attendus", [
    # « 50 % » de la valeur technique, qui en pèse 35 : 17,5 de la note, et l'écran disait « Pèse 50 % de la note »
    ([("Prix", 55), ("Valeur technique", 35, 10, 30, 10, 50), ("Environnement", 10, 50, 50)], [3.5, 10.5, 3.5, 17.5, 5, 5]),
    # cinq notes sur 4, ramenées à 20, pour deux critères qui ne pèsent pas pareil
    ([("Technique", 30, 4, 4, 4, 4, 4), ("Environnement", 10, 4, 4, 4, 4, 4)], [6] * 5 + [2] * 5),
    # le compte y est, à un arrondi près ; un sous-critère manque peut-être ; un poids n'est pas écrit : rien ne change
    ([("Technique", 50, 11.1, 11.1, 16.7, 5.6, 5.6)], [11.1, 11.1, 16.7, 5.6, 5.6]), ([("Technique", 50, 33.4, 16.9)], [33.4, 16.9]),
    ([("Technique", 50, 15, 10, 10, 5)], [15, 10, 10, 5]),
    ([("Technique", 40, 50, None)], [50, None]), ([("Technique", None, 10, 5)], [10, 5]),
])
def test_un_sous_critere_dit_ce_qu_il_pese_dans_la_note_entiere(grille, attendus):
    assert [poids for _critere, _nom, poids in mc._unites(_grille(*grille))] == attendus


def test_ramener_a_la_note_laisse_la_grille_recue():
    grille = _grille(("Technique", 35, 50, 50))
    assert mc.ramenes_a_la_note(grille)[0]["sous_criteres"][0]["poids"] == 17.5
    assert grille == _grille(("Technique", 35, 50, 50)) and mc.ramenes_a_la_note(None) is None and mc.ramenes_a_la_note(["x", {"nom": "Y"}]) == ["x", {"nom": "Y"}]


def test_entrees_absentes_ou_abimees():
    assert rattacher(TEXTE_VIDE, None) == {"sous_criteres": [], "a_couvrir": []}
    assert rattacher(TEXTE_VIDE, []) == {"sous_criteres": [], "a_couvrir": []}
    abime = [None, "x", {"nom": None}, {"nom": "Technique", "poids": "?", "sous_criteres": "non"},
             {"nom": "Technique", "poids": 50, "sous_criteres": [None, {"nom": "Déchets", "poids": None}]}]
    res = rattacher({"partie_a": None}, abime)
    assert isinstance(res["sous_criteres"], list)


def test_un_monument_historique_n_est_pas_l_histoire_de_l_entreprise():
    contenu = _memoire(**{"partie_a.historique": "Créée en 1998, l'entreprise a grandi par l'expérience de ses équipes et leur savoir-faire historique."})
    res = rattacher(contenu, _criteres(("Protection du monument historique", 5), ("Historique et savoir-faire", 5)))
    assert [_par_nom(res)[n]["sections"] != [] for n in ("Protection du monument historique", "Historique et savoir-faire")] == [False, True]


def test_un_mot_courant_ne_rattache_pas_a_tout():
    # « ouvrages » est dans tous les textes de BTP : seul, il ne désigne aucune partie.
    contenu = _memoire(**{"partie_a.historique": "Nous réalisons des ouvrages depuis 1990."})
    res = rattacher(contenu, _criteres(("Gestion des ouvrages", 10)))
    assert _par_nom(res)["Gestion des ouvrages"]["sections"] == []


# ── Route GET /memoire/criteres ───────────────────────────────────────────────

PID = "proj-crit-e1"


def _projet(db, org_id, pid=PID, avec_memoire=True):
    db.add(Project(id=pid, organization_id=org_id, name="AO critères", current_step=5,
                   criteres_jugement=_criteres(("Gestion des déchets", 5), ("Moyens humains mobilisés", 15))))
    if avec_memoire:
        db.add(MemoireTechnique(project_id=pid, version=1, content_json=_memoire(
            **{"partie_b.dechets": "Les déchets sont triés en benne."})))
    db.commit()


def test_route_rend_le_rattachement(client, db_session, test_org):
    _projet(db_session, test_org.id)
    r = client.get(f"/api/projects/{PID}/memoire/criteres")
    assert r.status_code == 200, r.text
    corps = r.json()
    assert [a["nom"] for a in corps["a_couvrir"]] == ["Moyens humains mobilisés"]
    assert _par_nom(corps)["Gestion des déchets"]["sections"] == ["partie_b.dechets"]


def test_route_sans_memoire_200_et_rien_a_rattacher(client, db_session, test_org):
    """RESTES-3 (PERF § 5) — pas encore de mémoire : un état normal, pas une erreur. 200 et des listes vides (rien n'est
    « À couvrir » tant que rien n'est rédigé) : Rédiger lance cette lecture en même temps que le mémoire."""
    _projet(db_session, test_org.id, avec_memoire=False)
    r = client.get(f"/api/projects/{PID}/memoire/criteres")
    assert r.status_code == 200, r.text
    assert r.json() == {"sous_criteres": [], "a_couvrir": []}


def test_route_autre_organisation_404(client, db_session, test_org):
    db_session.add(Organization(id="org-autre", name="Autre BTP"))
    db_session.commit()
    _projet(db_session, "org-autre")
    assert client.get(f"/api/projects/{PID}/memoire/criteres").status_code == 404
