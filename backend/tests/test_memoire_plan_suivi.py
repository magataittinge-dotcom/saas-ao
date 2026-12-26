"""B3 — le plan suivi dans le reste de l'application : lecture au moment de rédiger, « Refaire », export Word, relecture,
rattachement des sous-critères. Aucun appel réel ; données inventées."""
import io
import json
import threading
from datetime import datetime

import pytest
from docx import Document

from models.memoire import MemoireTechnique
from models.memoire_config import MemoireConfig
from models.organization import Organization
from models.plan_memoire import PlanMemoire
from models.project import Project, ProjectDocument
from models.qualification import Qualification
from models.reference import Reference
from models.team_member import TeamMember
from services import plan_memoire as pm
from services.docx_exporter import build_memoire_docx, compter_passages_a_completer
from services.memoire_criteres import rattacher
from services.plan_fiches import pour_generation
from services.relecture_memoire import relire_memoire, sections_du_memoire
from services.structure_memoire import plan_range

PID = "proj-suivi"
PLAN_SUIVI = {"parties": [
    {"partie": "partie_a", "sous_cle": "historique", "titre": "Notre histoire"},
    {"partie": "partie_a", "sous_cle": "implantation", "titre": "Où nous sommes"},
    {"partie": "partie_b", "sous_cle": "dechets", "titre": "Gestion des déchets de chantier"},
    {"partie": "partie_c", "sous_cle": "ajout_1", "titre": "Suivi de chantier connecté"},
]}
CONTENU = {
    "preambule": "Préambule.",
    "partie_a": {"historique": "Fondée en 1999.", "implantation": "Caen."},
    "partie_b": {"dechets": "Tri sur site et benne dédiée."},
    "partie_c": {"ajout_1": "Tablettes et relevés quotidiens [À COMPLÉTER : outil]."},
    "_plan": PLAN_SUIVI,
}


def _lignes_word(contenu):
    return [p.text for p in Document(io.BytesIO(build_memoire_docx(contenu, "Chantier fictif", "Entreprise fictive"))).paragraphs]


def test_export_word_suit_le_plan_titres_ordre_et_parties_ajoutees():
    texte = _lignes_word(CONTENU)
    titres = [t for t in texte if t[:2] in ("1.", "2.", "3.")]
    assert "1. Notre histoire" in titres and "2. Où nous sommes" in titres      # ordre du plan, renumérotées
    assert "1. Gestion des déchets de chantier" in titres
    assert "1. Suivi de chantier connecté" in titres
    assert not any("Qualité des ouvrages" in t or "Implantation géographique" in t for t in texte)
    assert texte.index("1. Notre histoire") < texte.index("2. Où nous sommes")


def test_export_sans_plan_inchange():
    sans = {k: v for k, v in CONTENU.items() if k != "_plan"}
    sans["partie_c"] = {"delai": "Quatre mois."}
    texte = _lignes_word(sans)
    assert "1. Implantation géographique" in texte and "2. Historique" in texte and "7. Délai de travaux" in texte


def test_passages_a_completer_comptes_aussi_dans_une_partie_ajoutee():
    assert compter_passages_a_completer(CONTENU) == 1


def test_relecture_nomme_les_sections_du_plan():
    secs = sections_du_memoire(CONTENU)
    titres = [s.titre for s in secs]
    assert "Partie C · Suivi de chantier connecté" in titres and "Partie B · Gestion des déchets de chantier" in titres
    r = relire_memoire(CONTENU, criteres=[{"nom": "Valeur", "poids": 100, "sous_criteres": [
        {"nom": "Gestion et valorisation des déchets", "poids": 100}]}])
    assert r.en_dict()["lignes"] == [] or all("section" in l for l in r.en_dict()["lignes"])
    a_completer = [l for l in r.en_dict()["lignes"] if l["type"] == "a_completer"]
    assert a_completer and a_completer[0]["section"] == "Partie C · Suivi de chantier connecté"


def test_rattachement_compte_les_parties_ajoutees_par_leur_titre():
    contenu = {"partie_c": {"ajout_1": "Notre dispositif de suivi connecté suit les relevés connectés du chantier."},
               "_plan": {"parties": [{"partie": "partie_c", "sous_cle": "ajout_1", "titre": "Suivi connecté du chantier"}]}}
    criteres = [{"nom": "Valeur", "poids": 100, "sous_criteres": [{"nom": "Suivi connecté", "poids": 20}]}]
    r = rattacher(contenu, criteres)
    assert r["sous_criteres"][0]["sections"] == ["partie_c.ajout_1"] and r["a_couvrir"] == []


def test_un_memoire_ecrit_sur_un_plan_garde_les_rattachements_du_plan():
    """Vu sur un accord-cadre réel : les deux sous-critères montrés sous la partie 2.1, aucun sous la 2.2, l'inverse du plan validé."""
    chapitre = {"id": "att_0123456789", "titre": "Valeur technique", "numero": "2"}
    moyens = "Moyens humains, techniques et matériels affectés au marché"
    contenu = {"partie_c": {
        "effectifs": "Nos moyens humains : une équipe de 4 ouvriers, son encadrement, son organisation lors des interventions et des urgences.",
        "methodologie": "Organisation des interventions : la méthode, les moyens humains, techniques et matériels mobilisés, la gestion des urgences."},
        "_plan": {"parties": [
            {"partie": "partie_c", "sous_cle": "effectifs", "titre": moyens, "numero": "2.1", "chapitre": chapitre},
            {"partie": "partie_c", "sous_cle": "methodologie", "titre": "Organisation et gestion des interventions y compris les urgences",
             "numero": "2.2", "chapitre": chapitre}]}}
    criteres = [{"nom": "Valeur technique", "poids": 40, "sous_criteres": [
        {"nom": moyens, "poids": 15}, {"nom": "Organisation et gestion des interventions et urgences", "poids": 25}]}]
    plan = [{"cle": f"partie_c.{p['sous_cle']}", "titre": p["titre"], "chapitre": chapitre} for p in contenu["_plan"]["parties"]]
    prevu = {cle: [s["nom"] for s in sous] for cle, sous in pm.rattacher_criteres(plan, criteres)["par_partie"].items()}
    r = rattacher(contenu, criteres)
    assert {s["sections"][0]: [s["nom"]] for s in r["sous_criteres"] if len(s["sections"]) == 1} == prevu
    assert list(prevu) == ["partie_c.effectifs", "partie_c.methodologie"]
    # la partie prévue, réécrite par l'entreprise, ne parle plus du sujet : il redevient « À couvrir »
    contenu["partie_c"]["effectifs"] = "Bonjour."
    assert [c["nom"] for c in rattacher(contenu, criteres)["a_couvrir"]] == [moyens]


CALENDRIER = ("| Semaines | Tâches | Ouvriers |\n|---|---|---|\n| S1 à S3 | Agréments, réseaux, signalisation | 2 |\n"
              "| S4 à S6 | Rabotage, bordures, enrobés | 5 |\n| S7 | Repli, récolement | 3 |")


@pytest.mark.parametrize("texte, traite", [(CALENDRIER, True), ("Bonjour.", False), ("", False)])
def test_une_partie_que_le_plan_destinait_a_un_sous_critere_y_repond_sans_en_redire_les_mots(texte, traite):
    """Vu : un calendrier de vingt semaines, en tableau, et « À couvrir · Calendrier prévisionnel · 20 % »."""
    criteres = [{"nom": "Calendrier prévisionnel", "poids": 20}, {"nom": "Prix", "poids": 80}]
    parties = [{"cle": "partie_c.delai", "titre": "Phases et effectifs", "partie": "partie_c", "retiree": False}]
    fiche = {"nom": "Calendrier prévisionnel", "poids": 20, "critere": "Calendrier prévisionnel"}
    suivi = pour_generation(parties, {"par_partie": {"partie_c.delai": [fiche]}})
    [dit] = rattacher({"partie_c": {"delai": texte}, "_plan": plan_range(suivi)}, criteres)["sous_criteres"]
    assert (dit["traite"], dit["sections"]) == (traite, ["partie_c.delai"] if traite else [])
    # un mémoire d'avant : le plan ne dit pas ce que la partie devait servir
    assert not rattacher({"partie_c": {"delai": texte}, "_plan": {"parties": [{**p, "criteres": None} for p in plan_range(suivi)["parties"]]}},
                         criteres)["sous_criteres"][0]["traite"]


# ── Lecture du plan au moment de rédiger ─────────────────────────────────────

@pytest.fixture(autouse=True)
def _pas_de_limite(monkeypatch):
    import routers.memoire as memoire_mod
    monkeypatch.setattr(memoire_mod.limiter, "enabled", False, raising=False)


def _projet(db, org_id, plan=None, valide=True, avec_refs=True):
    db.get(Organization, org_id).plan = "pro"
    db.add(Project(id=PID, organization_id=org_id, name="AO suivi", selected_lot="lot1", selected_lot_name="Lot 1",
                   current_step=5, status="en_cours", processing_status="ready",
                   criteres_jugement=[{"nom": "Valeur", "poids": 100, "sous_criteres": [
                       {"nom": "Gestion et valorisation des déchets", "poids": 100}]}]))
    db.add(ProjectDocument(project_id=PID, type="rc", file_url="x", file_name="rc.pdf", extracted_text="RC. " * 30))
    db.add(MemoireTechnique(project_id=PID, lot="lot1", version=1, content_json=json.loads(json.dumps(CONTENU)),
                            variables={}, profile_overrides=None))
    if avec_refs:
        db.add(Reference(id="ref-a", organization_id=org_id, intitule="ITE d'une école inventée", maitre_ouvrage="Ville X",
                         annee=2024, is_reference=True))
        db.add(Organization(id="org-autre", name="Autre"))
        db.add(Reference(id="ref-b", organization_id="org-autre", intitule="Chantier secret d'ailleurs", is_reference=True))
    if plan is not None:
        db.add(PlanMemoire(project_id=PID, organization_id=org_id, lot="lot1", parties=plan, version=1,
                           valide_le=datetime.utcnow() if valide else None))
    db.commit()


def _plan_stocke(**fiche_dechets):
    plan = pm.proposer([], [])
    for p in plan:
        if p["cle"] == "partie_b.dechets":
            p["titre"] = "Gestion des déchets de chantier"
            p["fiche"] = {"references": ["ref-a", "ref-b"], "personnes": None, "materiel": None,
                          "voulu": "Insister sur le tri.", **fiche_dechets}
    return pm.valider(plan + [pm._partie("partie_c.ajout_1", "Suivi de chantier connecté")])


def _contexte(db_session):
    from routers.memoire import _lire_contexte_generation
    return _lire_contexte_generation(db_session, PID, "org-test-1", None, "lot1")


def test_pas_de_plan_ou_plan_non_valide_rien_ne_change(db_session, test_org):
    _projet(db_session, test_org.id)
    assert _contexte(db_session)["plan"] is None
    db_session.query(PlanMemoire).delete()
    db_session.add(PlanMemoire(project_id=PID, organization_id=test_org.id, lot="lot1", parties=_plan_stocke(),
                               version=1, valide_le=None))
    db_session.commit()
    assert _contexte(db_session)["plan"] is None


def test_plan_valide_lu_avec_fiches_et_sans_reference_d_une_autre_organisation(db_session, test_org):
    _projet(db_session, test_org.id, plan=_plan_stocke())
    plan = _contexte(db_session)["plan"]
    assert [p["sous_cle"] for p in plan if p["partie"] == "partie_c"][-1] == "ajout_1"
    d = next(p for p in plan if p["sous_cle"] == "dechets")
    assert d["titre"] == "Gestion des déchets de chantier" and d["voulu"] == "Insister sur le tri."
    assert [(c["nom"], c["poids"]) for c in d["criteres"]] == [("Gestion et valorisation des déchets", 100)]
    texte = " ".join(d["lignes"])
    assert "ITE d'une école inventée" in texte and "secret" not in texte
    assert next(p for p in plan if p["sous_cle"] == "ajout_1")["ajout"] is True


def test_plan_d_un_autre_lot_ou_organisation_jamais_lu(db_session, test_org):
    _projet(db_session, test_org.id)
    db_session.add(Organization(id="org-x", name="X"))
    db_session.add(PlanMemoire(project_id=PID, organization_id="org-x", lot="lot1", parties=_plan_stocke(),
                               version=1, valide_le=datetime.utcnow()))
    db_session.add(PlanMemoire(project_id=PID, organization_id=test_org.id, lot="lot9", parties=_plan_stocke(),
                               version=1, valide_le=datetime.utcnow()))
    db_session.commit()
    assert _contexte(db_session)["plan"] is None


# ── « Refaire cette partie » ──────────────────────────────────────────────────

def _joindre():
    for t in threading.enumerate():
        if t.name.startswith("synorix-refaire-"):
            t.join(timeout=30)


def _dans(plan, cle):
    """Ce que le plan passé au générateur dit d'une section."""
    return next(p for p in plan if p["sous_cle"] == cle)


def _faux_refaire(monkeypatch):
    import routers.memoire as memoire_mod
    appels = []

    async def _faux(self, contenu, part, cle, **kwargs):
        appels.append((part, cle, kwargs))
        return "Texte refait.", {"segment": part}
    monkeypatch.setattr(memoire_mod.MemoireGenerator, "refaire_section", _faux)
    return appels


def test_refaire_une_partie_ajoutee_reprend_son_titre_du_plan_suivi(client, db_session, test_org, monkeypatch):
    _projet(db_session, test_org.id)
    appels = _faux_refaire(monkeypatch)
    r = client.post(f"/api/projects/{PID}/memoire/sections/partie_c/ajout_1/refaire")
    assert r.status_code == 200, r.text
    _joindre()
    p = _dans(appels[0][2]["plan"], "ajout_1")
    assert p["titre"] == "Suivi de chantier connecté" and p["ajout"] is True
    db_session.expire_all()
    assert db_session.query(MemoireTechnique).first().content_json["partie_c"]["ajout_1"] == "Texte refait."


def test_refaire_une_partie_inconnue_ou_ajout_absent_du_plan_404(client, db_session, test_org, monkeypatch):
    _projet(db_session, test_org.id)
    _faux_refaire(monkeypatch)
    assert client.post(f"/api/projects/{PID}/memoire/sections/partie_c/ajout_2/refaire").status_code == 404
    assert client.post(f"/api/projects/{PID}/memoire/sections/partie_a/ajout_1/refaire").status_code == 404
    assert client.post(f"/api/projects/{PID}/memoire/sections/partie_c/zzz/refaire").status_code == 404
    # une section du modèle que ce mémoire n'a pas gardée : son texte n'aurait de place nulle part
    assert client.post(f"/api/projects/{PID}/memoire/sections/partie_c/delai/refaire").status_code == 404


def test_refaire_reprend_la_fiche_du_plan_valide(client, db_session, test_org, monkeypatch):
    _projet(db_session, test_org.id, plan=_plan_stocke())
    appels = _faux_refaire(monkeypatch)
    assert client.post(f"/api/projects/{PID}/memoire/sections/partie_b/dechets/refaire").status_code == 200
    _joindre()
    p = _dans(appels[0][2]["plan"], "dechets")
    assert p["voulu"] == "Insister sur le tri." and any("ITE d'une école" in l for l in p["lignes"])


def test_refaire_sans_plan_comme_avant(client, db_session, test_org, monkeypatch):
    """Un mémoire écrit sans plan, un dossier sans plan : rien ne dit une partie de plus que le modèle."""
    _projet(db_session, test_org.id)
    memoire = db_session.query(MemoireTechnique).one()
    memoire.content_json = {k: v for k, v in CONTENU.items() if k != "_plan"}
    db_session.commit()
    appels = _faux_refaire(monkeypatch)
    assert client.post(f"/api/projects/{PID}/memoire/sections/partie_b/dechets/refaire").status_code == 200
    _joindre()
    assert appels[0][2]["plan"] == []


def test_refaire_quand_le_plan_n_est_plus_valide_garde_le_titre_du_memoire(client, db_session, test_org, monkeypatch):
    _projet(db_session, test_org.id)
    appels = _faux_refaire(monkeypatch)
    assert client.post(f"/api/projects/{PID}/memoire/sections/partie_b/dechets/refaire").status_code == 200
    _joindre()
    assert _dans(appels[0][2]["plan"], "dechets") == {
        "partie": "partie_b", "sous_cle": "dechets", "titre": "Gestion des déchets de chantier", "ajout": False}


CHAPITRE = {"id": "att_0000000001", "titre": "Moyens et méthode", "numero": "2"}
PAR_CHAPITRES = {"parties": [
    {"partie": "partie_c", "sous_cle": "ajout_1", "titre": "Suivi de chantier connecté", "numero": "2.1", "chapitre": CHAPITRE},
    {"partie": "partie_b", "sous_cle": "dechets", "titre": "Tri et évacuation", "numero": "2.2", "chapitre": CHAPITRE}]}


def test_refaire_dans_un_memoire_par_chapitres_garde_sa_place(client, db_session, test_org, monkeypatch):
    """Le dossier est revenu depuis au plan habituel : le mémoire garde ses chapitres, la fiche d'aujourd'hui sert quand même."""
    _projet(db_session, test_org.id, plan=_plan_stocke())
    memoire = db_session.query(MemoireTechnique).one()
    memoire.content_json = {**CONTENU, "_plan": PAR_CHAPITRES}
    db_session.commit()
    appels = _faux_refaire(monkeypatch)
    assert client.post(f"/api/projects/{PID}/memoire/sections/partie_b/dechets/refaire").status_code == 200
    _joindre()
    plan = appels[0][2]["plan"]
    assert [(p["numero"], p["titre"], p["chapitre"]["titre"]) for p in plan] == [
        ("2.1", "Suivi de chantier connecté", "Moyens et méthode"), ("2.2", "Tri et évacuation", "Moyens et méthode")]
    assert _dans(plan, "dechets")["voulu"] == "Insister sur le tri."
    db_session.expire_all()
    contenu = db_session.query(MemoireTechnique).one().content_json
    assert contenu["partie_b"]["dechets"] == "Texte refait." and contenu["_plan"] == PAR_CHAPITRES
    # une section que ce mémoire n'a pas
    assert client.post(f"/api/projects/{PID}/memoire/sections/partie_a/historique/refaire").status_code == 404


def test_l_enregistrement_de_l_editeur_ne_remplace_jamais_le_plan_suivi(client, db_session, test_org):
    _projet(db_session, test_org.id)
    corps = json.loads(json.dumps(CONTENU))
    corps["partie_a"]["historique"] = "Texte retouché."
    corps["_plan"] = {"parties": [{"partie": "partie_a", "sous_cle": "historique", "titre": "Titre piégé"}]}
    r = client.patch(f"/api/projects/{PID}/memoire", json={"content_json": corps})
    assert r.status_code == 200, r.text
    db_session.expire_all()
    c = db_session.query(MemoireTechnique).first().content_json
    assert c["partie_a"]["historique"] == "Texte retouché." and c["_plan"] == PLAN_SUIVI
    # mémoire sans plan suivi : un plan envoyé est ignoré
    mem = db_session.query(MemoireTechnique).first()
    sans = {k: v for k, v in mem.content_json.items() if k != "_plan"}
    mem.content_json = sans
    db_session.commit()
    client.patch(f"/api/projects/{PID}/memoire", json={"content_json": {**corps}})
    db_session.expire_all()
    assert "_plan" not in db_session.query(MemoireTechnique).first().content_json


# ── Le job de rédaction : le plan validé part au générateur, sinon rien ──────

def _lancer_la_generation(client, monkeypatch, **corps):
    import routers.memoire as memoire_mod
    monkeypatch.setattr(memoire_mod.limiter, "enabled", False, raising=False)
    recus = {}

    async def _capture(self, **kwargs):
        recus.update(kwargs)
        return {"preambule": "ok", "partie_a": {"historique": "ok"}, "partie_b": {}, "partie_c": {}}

    monkeypatch.setattr(memoire_mod.MemoireGenerator, "generate", _capture)
    r = client.post(f"/api/projects/{PID}/memoire/generate", json=corps)
    assert r.status_code == 200, r.text
    for t in threading.enumerate():
        if t.name.startswith("synorix-memoire-"):
            t.join(timeout=30)
    return recus


def test_le_job_passe_le_plan_valide_au_generateur(client, db_session, test_org, monkeypatch):
    _projet(db_session, test_org.id, plan=_plan_stocke())
    db_session.query(MemoireTechnique).delete()
    db_session.commit()
    recus = _lancer_la_generation(client, monkeypatch)
    assert recus["plan"] is not None
    assert [p["sous_cle"] for p in recus["plan"] if p["partie"] == "partie_c"][-1] == "ajout_1"
    assert any(p["titre"] == "Gestion des déchets de chantier" for p in recus["plan"])


def test_le_job_passe_le_plan_de_l_acheteur_que_personne_n_a_valide(client, db_session, test_org, monkeypatch):
    """Un mémoire hors du cadre demandé peut faire rejeter l'offre : il est suivi sans attendre un clic."""
    _projet(db_session, test_org.id)
    db_session.query(MemoireTechnique).delete()
    db_session.add(ProjectDocument(project_id=PID, type="cadre_reponse", file_url="x", file_name="Cadre.docx",
                                   extracted_text="CADRE DE RÉPONSE\n1 – Mode opératoire\n2 – Moyens humains\n3 – Planning\n"))
    db_session.commit()
    plan = _lancer_la_generation(client, monkeypatch)["plan"]
    assert list(dict.fromkeys((p["chapitre"]["numero"], p["chapitre"]["titre"]) for p in plan)) == [
        ("1", "Mode opératoire"), ("2", "Moyens humains"), ("3", "Planning")]


def test_le_job_sans_plan_valide_n_envoie_aucun_plan(client, db_session, test_org, monkeypatch):
    _projet(db_session, test_org.id, plan=_plan_stocke(), valide=False)
    db_session.query(MemoireTechnique).delete()
    db_session.commit()
    assert _lancer_la_generation(client, monkeypatch)["plan"] is None


# ── Les cases cochées, de l'écran du plan à la rédaction ─────────────────────

def _entreprise(db, org_id):
    """Dix chantiers d'un autre métier, plus récents, deux de celui du lot, et une personne ; une autre entreprise à côté."""
    db.add_all([Reference(id=f"p{i}", organization_id=org_id, intitule=f"École {i}", lot="Peinture", annee=2025) for i in range(10)])
    db.add_all([Reference(id=f"g{i}", organization_id=org_id, intitule=f"Mairie {i}", lot="Gros œuvre", annee=2020 + i) for i in range(2)])
    db.add(TeamMember(id="t1", organization_id=org_id, name="Camille Martin", role="Conductrice de travaux", experience_years=12))
    db.add(Organization(id="org-voisine", name="Voisine"))
    db.add(TeamMember(id="t2", organization_id="org-voisine", name="Espion Discret", role="Conducteur de travaux"))
    db.get(Project, PID).selected_lot_name = "Lot 1 - GROS-ŒUVRE"
    db.commit()


def _preflight(client):
    r = client.get(f"/api/projects/{PID}/memoire/preflight")
    assert r.status_code == 200, r.text
    return [x["id"] for x in r.json()["references"] if x["selected"]], r.json()["references_du_plan"]


def _avec_fiche(cle, **fiche):
    plan = _plan_stocke(references=[])
    next(p for p in plan if p["cle"] == cle)["fiche"].update(fiche)
    return plan


def test_la_redaction_recoit_ce_que_l_ecran_coche(client, db_session, test_org):
    """Un plan validé sans ouvrir une fiche partait vide : une référence sur quatre était citée dans le mémoire."""
    _projet(db_session, test_org.id, plan=_plan_stocke(references=None), avec_refs=False)
    _entreprise(db_session, test_org.id)
    ecran = {p["cle"]: p["propose"] for p in client.get(f"/api/projects/{PID}/plan-memoire").json()["parties"] if not p["retiree"]}
    redaction = {f"{p['partie']}.{p['sous_cle']}": p["lignes"] for p in _contexte(db_session)["plan"]}
    assert ecran.keys() == redaction.keys()
    for cle, propose in ecran.items():
        coches = [c["libelle"] for sorte in propose.values() for c in sorte if c["coche"]]
        assert len([ligne for ligne in redaction[cle] if ligne.startswith("- ")]) == len(coches), cle
        assert all(any(libelle in ligne for ligne in redaction[cle]) for libelle in coches), cle
    assert redaction["partie_a.roles_missions"] == ["Personnes à présenter :", "- Camille Martin, Conductrice de travaux — 12 ans d'expérience"]
    assert redaction["partie_c.methodologie"] == ["Références à mettre en avant :", "- Mairie 1 (2021)", "- Mairie 0 (2020)"]
    assert "Espion" not in str(redaction) + str(ecran)


def test_une_reference_a_la_corbeille_ou_pas_a_citer_n_est_ni_proposee_ni_envoyee(client, db_session, test_org):
    _projet(db_session, test_org.id, plan=_avec_fiche("partie_a.references", references=None), avec_refs=False)
    _entreprise(db_session, test_org.id)
    db_session.get(Reference, "g1").deleted_at = datetime.utcnow()
    db_session.get(Reference, "g0").is_reference = False
    db_session.commit()
    ecran = str(client.get(f"/api/projects/{PID}/plan-memoire").json())
    redaction = str(_contexte(db_session)["plan"])
    assert "École 0" in ecran and "École 0" in redaction
    assert "Mairie" not in ecran + redaction


def test_l_etape_rediger_part_des_references_du_plan(client, db_session, test_org):
    _projet(db_session, test_org.id, plan=_avec_fiche("partie_a.references", references=["p7", "g0"]), avec_refs=False)
    _entreprise(db_session, test_org.id)
    # les deux choisies, et celles que la méthodologie donne en exemple
    assert _preflight(client) == (["g1", "g0", "p7"], True)


def test_l_etape_rediger_sans_partie_references_garde_les_plus_proches_du_lot(client, db_session, test_org):
    plan = _avec_fiche("partie_b.dechets", references=["p9"])
    for p in plan:
        p["retiree"] = p["cle"] == "partie_a.references"
    _projet(db_session, test_org.id, plan=plan, avec_refs=False)
    _entreprise(db_session, test_org.id)
    cochees, du_plan = _preflight(client)
    assert (cochees, du_plan) == (["g1", "g0", "p0", "p1", "p2", "p3", "p4", "p5", "p9"], False)


def test_l_etape_rediger_sans_plan_suivi_comme_avant(client, db_session, test_org):
    """Un plan habituel que personne n'a validé ne sert pas à la rédaction : ses cases non plus."""
    _projet(db_session, test_org.id, plan=_avec_fiche("partie_a.references", references=["p7"]), valide=False, avec_refs=False)
    _entreprise(db_session, test_org.id)
    assert _preflight(client) == (["g1", "g0", "p0", "p1", "p2", "p3", "p4", "p5"], False)
    db_session.query(PlanMemoire).delete()
    db_session.commit()
    assert _preflight(client) == (["g1", "g0", "p0", "p1", "p2", "p3", "p4", "p5"], False)


def test_l_etape_rediger_lit_le_plan_de_l_acheteur_que_personne_n_a_ouvert(client, db_session, test_org):
    _projet(db_session, test_org.id, avec_refs=False)
    _entreprise(db_session, test_org.id)
    db_session.add(ProjectDocument(project_id=PID, type="cadre_reponse", file_url="x", file_name="Cadre.docx",
                                   extracted_text="CADRE DE RÉPONSE\n1 – Références similaires\n2 – Moyens humains\n3 – Planning\n"))
    db_session.commit()
    assert _preflight(client) == (["g1", "g0", "p0", "p1", "p2", "p3", "p4", "p5"], True)


def _refaire(client, db, monkeypatch, partie, cle):
    """Ce que « Refaire » envoie au générateur : (les lignes de la partie, les références, les variables), et le mémoire ensuite."""
    appels = _faux_refaire(monkeypatch)
    r = client.post(f"/api/projects/{PID}/memoire/sections/{partie}/{cle}/refaire")
    assert r.status_code == 200, r.text
    _joindre()
    db.expire_all()
    recus = appels[-1][2]
    return (next(p["lignes"] for p in recus["plan"] if p["sous_cle"] == cle), sorted(r.id for r in recus["references"]), recus["variables"],
            db.query(MemoireTechnique).filter_by(lot="lot1").one())


def test_ce_qu_on_change_a_l_etape_rediger_l_emporte_sur_le_plan(client, db_session, test_org, monkeypatch):
    """Décochée là, une référence du plan ne part pas ; ajoutée là, elle rejoint la partie des références, et elle seule."""
    _projet(db_session, test_org.id, plan=_avec_fiche("partie_a.references", references=["p7", "g0"]), avec_refs=False)
    _entreprise(db_session, test_org.id)
    recus = _lancer_la_generation(client, monkeypatch, reference_ids=["g0", "p1"])
    assert _dans(recus["plan"], "references")["lignes"] == ["Références à mettre en avant :", "- Mairie 0 (2020)", "- École 1 (2025)"]
    assert _dans(recus["plan"], "methodologie")["lignes"] == ["Références à mettre en avant :", "- Mairie 0 (2020)"]
    assert not {"reference_ids", "references_du_plan"} & recus["variables"].keys()
    # « Refaire » garde ce choix : rien n'a changé dans le plan
    lignes, references, variables, memoire = _refaire(client, db_session, monkeypatch, "partie_a", "references")
    assert (lignes[1:], references) == (["- Mairie 0 (2020)", "- École 1 (2025)"], ["g0", "p1"])
    assert not {"reference_ids", "references_du_plan"} & variables.keys()
    assert memoire.variables["reference_ids"] == ["g0", "p1"]


def test_refaire_suit_les_references_cochees_ou_decochees_dans_le_plan_depuis(client, db_session, test_org, monkeypatch):
    """Le mémoire est écrit, une référence y manque : on la coche dans le plan, puis « Refaire ». Elle doit partir, entière."""
    _projet(db_session, test_org.id, plan=_avec_fiche("partie_a.references", references=["p7", "g0", "p3"]), avec_refs=False)
    _entreprise(db_session, test_org.id)
    _lancer_la_generation(client, monkeypatch, reference_ids=["g0", "g1", "p1", "p3"])      # p7 décochée, p1 ajoutée à l'étape « Rédiger »
    ligne = db_session.query(PlanMemoire).filter_by(project_id=PID).one()
    ligne.parties = _avec_fiche("partie_a.references", references=["p7", "g0", "p5"])        # puis, dans le plan : p5 cochée, p3 décochée
    db_session.commit()
    lignes, references, _variables, memoire = _refaire(client, db_session, monkeypatch, "partie_a", "references")
    assert lignes[1:] == ["- Mairie 0 (2020)", "- École 1 (2025)", "- École 5 (2025)"]
    assert references == ["g0", "g1", "p1", "p5"]
    # le tableau des références du Word suit le texte refait
    assert sorted(memoire.variables["reference_ids"]) == ["g0", "g1", "p1", "p5"]
    # une seconde fois, sans nouveau geste : rien ne bouge
    assert _refaire(client, db_session, monkeypatch, "partie_a", "references")[:2] == (lignes, references)


def test_refaire_quand_le_plan_n_est_plus_valide_garde_les_references_du_memoire(client, db_session, test_org, monkeypatch):
    _projet(db_session, test_org.id, plan=_avec_fiche("partie_a.references", references=["p7", "g0"]), avec_refs=False)
    _entreprise(db_session, test_org.id)
    _lancer_la_generation(client, monkeypatch, reference_ids=["g0", "p7"])
    ligne = db_session.query(PlanMemoire).filter_by(project_id=PID).one()
    ligne.valide_le = None
    db_session.commit()
    monkeypatch.setattr("routers.memoire.plan_redige", lambda contenu, plan: [{"partie": "partie_a", "sous_cle": "references", "lignes": plan}])
    plan_suivi, references, _variables, memoire = _refaire(client, db_session, monkeypatch, "partie_a", "references")
    assert (plan_suivi, references) == (None, ["g0", "p7"])
    assert sorted(memoire.variables["references_du_plan"]) == ["g0", "g1", "p7"], "ce que le plan présentait, pour quand il sera revalidé"


# ── Ce que « Mon entreprise » dit en dehors du plan ───────────────────────────

def _materiel(*noms):
    return [{"quantite": 1, "designation": nom, "unite": None, "famille": None} for nom in noms]


def test_un_materiel_decoche_partout_ne_part_ni_a_la_redaction_ni_au_dessin(client, db_session, test_org, monkeypatch):
    """La fiche du plan promet : décoché, rien ne part. Le profil complet, lui, part avec chaque appel."""
    from routers.memoire import _visuels_du_memoire
    plan = pm.valider([{**p, "fiche": {**p["fiche"], "materiel": ["Nacelle articulée"] if p["cle"] == "partie_c.materiels" else []}}
                       for p in pm.proposer([], [])])
    _projet(db_session, test_org.id, plan=plan, avec_refs=False)
    db_session.add(MemoireConfig(organization_id=test_org.id, materiel_liste=_materiel("Nacelle articulée", "Grue à tour", "Échafaudage"),
                                 vehicules_liste=_materiel("Fourgon")))
    db_session.commit()
    profil = client.get(f"/api/projects/{PID}/memoire/preflight").json()["profil"]
    assert (profil["materiel"], profil["vehicules"]) == ("1 × Nacelle articulée", "1 × Fourgon")
    recus = _lancer_la_generation(client, monkeypatch)
    assert sorted(recus["materiel_ecarte"]) == ["Grue à tour", "Échafaudage"]
    assert "materiel_ecarte" not in recus["variables"]
    db_session.expire_all()
    memoire = db_session.query(MemoireTechnique).filter_by(lot="lot1").one()
    assert sorted(memoire.variables["materiel_ecarte"]) == ["Grue à tour", "Échafaudage"]
    memoire.content_json = {"partie_c": {"materiels": "Nos moyens."}}
    [dessin] = _visuels_du_memoire(db_session.get(Project, PID), memoire, db_session, None, images=False)
    assert "Nacelle articulée" in dessin.svg and "Fourgon" in dessin.svg
    assert "Grue" not in dessin.svg and "Échafaudage" not in dessin.svg
    # recoché depuis dans le plan, il repart avec la partie refaite, et le dessin suit
    db_session.query(PlanMemoire).one().parties = pm.valider(pm.proposer([], []))
    db_session.commit()
    _lignes, _references, variables, memoire = _refaire(client, db_session, monkeypatch, "partie_a", "references")
    assert "materiel_ecarte" not in variables and "materiel_ecarte" not in memoire.variables


def test_une_personne_decochee_partout_n_est_pas_dessinee(client, db_session, test_org, monkeypatch):
    from routers.memoire import _visuels_du_memoire
    plan = pm.valider([{**p, "fiche": {**p["fiche"], "personnes": ["t1"]}} for p in pm.proposer([], [])])
    _projet(db_session, test_org.id, plan=plan, avec_refs=False)
    db_session.add_all([TeamMember(id=i, organization_id=test_org.id, name=nom, role="Maçon") for i, nom in (("t1", "Camille Martin"), ("t2", "Alix Petit"))])
    db_session.commit()
    assert "personnes_ecartees" not in _lancer_la_generation(client, monkeypatch, include_organigramme=True, chef_chantier_nom="Lou Bernard")["variables"]
    db_session.expire_all()
    memoire = db_session.query(MemoireTechnique).filter_by(lot="lot1").one()
    assert memoire.variables["personnes_ecartees"] == ["t2"]
    memoire.content_json = {"partie_a": {"organigramme": "Voici l'équipe."}, "partie_c": {"effectifs": "Nos ouvriers."}}
    dessins = _visuels_du_memoire(db_session.get(Project, PID), memoire, db_session, None, images=False)
    assert [d.nom for d in dessins] == ["organigramme", "moyens humains"]
    for dessin in dessins:
        assert "Camille Martin" in dessin.svg and "Lou Bernard" in dessin.svg and "Alix Petit" not in dessin.svg


def test_le_job_passe_les_qualifications_de_l_organisation_et_d_elle_seule(client, db_session, test_org, monkeypatch):
    _projet(db_session, test_org.id)
    db_session.add_all([
        Qualification(organization_id=test_org.id, famille="rge", intitule="RGE façades"),
        Qualification(organization_id=test_org.id, famille="qualification", intitule="Maçonnerie courante"),
        Qualification(organization_id=test_org.id, famille="qualification", intitule="Retirée", deleted_at=datetime.utcnow()),
        Qualification(organization_id="org-autre", famille="qualification", intitule="Secret d'ailleurs")])
    db_session.commit()
    recus = _lancer_la_generation(client, monkeypatch)
    assert [q.intitule for q in recus["qualifications"]] == ["Maçonnerie courante", "RGE façades"]
    assert not recus["materiel_ecarte"]
