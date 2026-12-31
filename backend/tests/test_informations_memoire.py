"""Ce que le mémoire attend de l'entreprise se donne une fois.

Dans un mémoire de voirie, onze informations laissées « [À COMPLÉTER : …] » faisaient vingt-trois passages : le nom du suppléant du chef
de chantier se tapait trois fois, dans trois parties, et une partie refaite le redemandait."""
import pytest

import routers.memoire as routes
from models.memoire import MemoireTechnique
from models.organization import Organization
from models.project import Project
from services.ai.memoire_entreprise import chantier_dit
from services.docx_exporter import compter_passages_a_completer
from services.informations_memoire import attendues, avec_les_reponses, reporter
from services.structure_memoire import A_REGENERER
from services.passages_memoire import sections_du_memoire
from tests.test_memoire_par_lot import _joindre, _ouvrir, ao, ia, lot1_redige  # noqa: F401

SUPPLEANT = "suppléant du chef de chantier"
CONTENU = {
    "preambule": "Notre suppléant : [À COMPLÉTER : suppléant du chef de chantier].",
    "partie_a": {"organigramme": "| Rôle | Nom |\n| --- | --- |\n| Suppléant | [À COMPLÉTER : Suppléant du  chef de chantier.] |",
                 "fournisseurs": "Carrière : [À COMPLÉTER : nom de la carrière]. Voir [À COMPLÉTER]."},
    "partie_b": {"securite": "Le suppléant ([À COMPLÉTER : suppléant du chef de chantier]) relaie. [À COMPLÉTER] et [A COMPLETER]"},
    "partie_c": {},
    "_etat_sections": {"partie_b.securite": "a_refaire"},
}


def test_une_information_demandee_partout_n_est_demandee_qu_une_fois():
    infos = attendues(sections_du_memoire(CONTENU))
    assert [(i.libelle, i.nombre, i.ancres) for i in infos] == [
        (SUPPLEANT, 3, ["preambule", "sec-organigramme", "sec-securite"]),
        ("nom de la carrière", 1, ["sec-fournisseurs"]),
        ("", 1, ["sec-fournisseurs"]),          # rien de précisé : seul l'éditeur peut y répondre
        ("", 2, ["sec-securite"])]
    assert sum(i.nombre for i in infos) == compter_passages_a_completer(CONTENU)


def test_la_reponse_prend_la_place_de_chaque_passage_et_de_rien_d_autre():
    rempli, passages = reporter(CONTENU, {"Suppléant du chef de chantier": "Paul Durand |\n chef d'équipe", "autre chose": "X", "nom de la carrière": "  "})
    dit = "Paul Durand / chef d'équipe"           # une ligne, sans barre : la case du tableau reste une case
    assert rempli["preambule"] == f"Notre suppléant : {dit}."
    assert rempli["partie_a"]["organigramme"].endswith(f"| Suppléant | {dit} |")
    assert rempli["partie_b"]["securite"] == f"Le suppléant ({dit}) relaie. [À COMPLÉTER] et [A COMPLETER]"
    assert rempli["partie_a"]["fournisseurs"] == CONTENU["partie_a"]["fournisseurs"] and rempli["_etat_sections"] == CONTENU["_etat_sections"]
    assert dict(passages) == {SUPPLEANT: 3}
    assert "À COMPLÉTER" in CONTENU["preambule"], "le mémoire reçu n'est pas modifié"


@pytest.mark.parametrize("ligne, remplie", [
    ("- [À COMPLÉTER : sous-traitants envisagés, ou aucun]", "- Sous-traitants envisagés : aucun"),
    ("2. **[À COMPLÉTER : sous-traitants envisagés, ou aucun]**.", "2. **Sous-traitants envisagés : aucun**."),
    ("[À COMPLÉTER : sous-traitants envisagés, ou aucun]", "Sous-traitants envisagés : aucun"),
    ("Le lot est tenu en propre. [À COMPLÉTER : sous-traitants envisagés, ou aucun]", "Le lot est tenu en propre. Sous-traitants envisagés : aucun"),
    # la phrase, la puce ou la case dit déjà de quoi il s'agit
    ("- **Sous-traitance** : [À COMPLÉTER : sous-traitants envisagés, ou aucun]", "- **Sous-traitance** : aucun"),
    ("[À COMPLÉTER : sous-traitants envisagés, ou aucun] n'intervient sur ce lot.", "aucun n'intervient sur ce lot."),
    ("| Sous-traitance | [À COMPLÉTER : sous-traitants envisagés, ou aucun] |", "| Sous-traitance | aucun |"),
])
def test_une_reponse_seule_sur_sa_ligne_dit_de_quoi_elle_parle(ligne, remplie):
    contenu = {"preambule": f"Avant.\n{ligne}\nAprès, la suite."}
    assert reporter(contenu, {"sous-traitants envisagés, ou aucun": "aucun"})[0] == {"preambule": f"Avant.\n{remplie}\nAprès, la suite."}


def test_un_passage_sans_precision_ne_prend_jamais_une_reponse():
    assert reporter({"preambule": "[À COMPLÉTER]"}, {"": "Paul"}) == ({"preambule": "[À COMPLÉTER]"}, {})


@pytest.mark.parametrize("variables, memoire, attendu", [
    ({"delai": "6 semaines"}, None, {"delai": "6 semaines"}),
    ({"delai": "6 semaines"}, MemoireTechnique(variables=None), {"delai": "6 semaines"}),
    ({}, MemoireTechnique(variables={"delai": "8", "informations": {SUPPLEANT: "Paul"}}), {"informations": {SUPPLEANT: "Paul"}})])
def test_une_nouvelle_redaction_reprend_les_reponses_deja_donnees(variables, memoire, attendu):
    assert avec_les_reponses(variables, memoire) == attendu


def test_les_reponses_sont_dites_a_la_redaction():
    assert chantier_dit({"informations": {SUPPLEANT: "Paul"}}) == {"informations données pour ce mémoire": {SUPPLEANT: "Paul"}}


# ── Routes ────────────────────────────────────────────────────────────────────

def _projet(db, org_id, pid="p-info", contenu=CONTENU, variables=None):
    db.add(Project(id=pid, organization_id=org_id, name="AO", selected_lot="lot1", selected_lot_name="Voirie"))
    db.add(MemoireTechnique(project_id=pid, lot="lot1", content_json=contenu, variables=variables))
    db.commit()
    return f"/api/projects/{pid}/memoire"


def _donner(client, chemin, **reponses):
    return client.post(f"{chemin}/informations?lot=lot1", json={"reponses": [{"information": i, "texte": t} for i, t in reponses.items()]})


def test_la_relecture_demande_chaque_information_avec_ses_places(client, db_session, test_org):
    lignes = client.get(f"{_projet(db_session, test_org.id)}/relecture").json()["lignes"]
    a_completer = [ligne for ligne in lignes if ligne["type"] == "a_completer"]
    assert [(ligne["texte"], ligne.get("information"), ligne["nombre"]) for ligne in a_completer] == [
        ("Suppléant du chef de chantier", SUPPLEANT, 3), ("Nom de la carrière", "nom de la carrière", 1), ("1 passage", None, 1), ("2 passages", None, 2)]
    assert [p["ancre"] for p in a_completer[0]["places"]] == ["preambule", "sec-organigramme", "sec-securite"]
    assert all(p["section"] for p in a_completer[0]["places"])


def test_repondre_une_fois_remplit_partout_et_reste_avec_le_memoire(client, db_session, test_org):
    chemin = _projet(db_session, test_org.id, variables={"delai": "6 semaines", "informations": {"assurance": "MAAF"}})
    r = _donner(client, chemin, **{SUPPLEANT: " Paul Durand ", "jamais demandé": "X"})
    assert r.status_code == 200 and r.json() == {"informations": 1, "passages": 3}
    lu = client.get(chemin).json()
    assert lu["content_json"]["partie_b"]["securite"].startswith("Le suppléant (Paul Durand) relaie.")
    assert lu["content_json"]["_etat_sections"] == CONTENU["_etat_sections"]
    assert lu["variables"] == {"delai": "6 semaines", "informations": {"assurance": "MAAF", SUPPLEANT: "Paul Durand"}}
    lignes = client.get(f"{chemin}/relecture").json()["lignes"]
    assert SUPPLEANT not in [ligne.get("information") for ligne in lignes]


@pytest.mark.parametrize("corps", [{}, {"reponses": []}, {"reponses": [{"information": "x", "texte": "  "}]},
                                   {"reponses": [{"information": "", "texte": "x"}]}, {"reponses": [{"information": "x", "texte": "y" * 2001}]},
                                   {"reponses": [{"information": "x" * 301, "texte": "y"}]}, {"reponses": [{"information": "x", "texte": "y"}] * 101}])
def test_une_demande_vide_ou_demesuree_est_refusee(client, db_session, test_org, corps):
    assert client.post(f"{_projet(db_session, test_org.id)}/informations", json=corps).status_code == 422


def test_le_memoire_rempli_ne_depasse_jamais_sa_taille(client, db_session, test_org, monkeypatch):
    monkeypatch.setattr(routes, "MEMOIRE_MAX", 1500)
    chemin = _projet(db_session, test_org.id)
    assert _donner(client, chemin, **{SUPPLEANT: "y" * 400}).status_code == 422
    assert client.get(chemin).json()["content_json"] == CONTENU


def test_le_memoire_d_une_autre_entreprise_ne_se_remplit_pas(client, db_session, test_org):
    db_session.add(Organization(id="org-autre-info", name="Autre"))
    db_session.commit()
    chemin = _projet(db_session, "org-autre-info", "p-autrui")
    assert _donner(client, chemin, **{SUPPLEANT: "Paul"}).status_code == 404
    db_session.expire_all()
    assert db_session.query(MemoireTechnique).filter_by(project_id="p-autrui").one().content_json == CONTENU


def test_sans_memoire_pour_ce_lot_rien_ne_se_remplit(client, db_session, test_org):
    chemin = _projet(db_session, test_org.id)
    assert client.post(f"{chemin}/informations?lot=", json={"reponses": [{"information": SUPPLEANT, "texte": "Paul"}]}).status_code == 404


# ── Rédiger ou refaire après coup ─────────────────────────────────────────────

@pytest.fixture
def repondu(ia, lot1_redige):  # noqa: F811
    memoire = lot1_redige.query(MemoireTechnique).one()
    memoire.variables = {"nb_ouvriers": 4, "informations": {SUPPLEANT: "Paul Durand"}}
    lot1_redige.commit()
    return ia, lot1_redige


def _demande(texte):
    async def ecrire(self, *a, **demande):
        _demande.recu = demande["variables"]
        return texte
    return ecrire


def test_une_partie_refaite_ne_redemande_pas_ce_qui_est_donne(client, repondu, monkeypatch):
    _, db = repondu
    monkeypatch.setattr(routes.MemoireGenerator, "refaire_section", _demande((f"Relais : [À COMPLÉTER : {SUPPLEANT}].", {})))
    chemin = f"/api/projects/{db.query(Project).one().id}/memoire"
    assert client.post(f"{chemin}/sections/partie_b/dechets/refaire?lot=lot1").status_code == 200
    _joindre()
    db.expire_all()
    memoire = db.query(MemoireTechnique).one()
    assert _demande.recu["informations"] == {SUPPLEANT: "Paul Durand"}, "la rédaction reçoit la réponse"
    assert memoire.content_json["partie_b"]["dechets"] == "Relais : Paul Durand."
    assert memoire.variables["informations"] == {SUPPLEANT: "Paul Durand"}


def test_un_memoire_redige_de_nouveau_garde_les_reponses(client, repondu, monkeypatch):
    _, db = repondu
    monkeypatch.setattr(routes.MemoireGenerator, "generate", _demande(
        {"preambule": f"[À COMPLÉTER : {SUPPLEANT}] et [À COMPLÉTER : laboratoire]", "partie_a": {}, "partie_b": {"dechets": "Tri."}, "partie_c": {}}))
    chemin = f"/api/projects/{db.query(Project).one().id}/memoire"
    r = client.post(f"{chemin}/generate?lot=lot1", json={"nb_ouvriers": 5})
    assert r.status_code == 200, r.text
    _joindre()
    db.expire_all()
    memoire = db.query(MemoireTechnique).one()
    assert _demande.recu["informations"] == {SUPPLEANT: "Paul Durand"} and _demande.recu["nb_ouvriers"] == 5
    assert memoire.content_json["preambule"] == "Paul Durand et [À COMPLÉTER : laboratoire]"
    assert memoire.variables["informations"] == {SUPPLEANT: "Paul Durand"} and memoire.version == 2


def test_une_reponse_donnee_pendant_qu_une_partie_se_refait_n_est_pas_perdue(client, repondu, monkeypatch):
    _, db = repondu
    chemin = f"/api/projects/{db.query(Project).one().id}/memoire"
    memoire = db.query(MemoireTechnique).one()
    memoire.content_json = {**memoire.content_json, "preambule": "[À COMPLÉTER : laboratoire]"}
    db.commit()

    async def ecrire(self, *a, **demande):
        assert "laboratoire" not in demande["variables"]["informations"]
        assert _donner(client, chemin, laboratoire="Labo Ouest").json()["passages"] == 1
        return "Refait, analyses par [À COMPLÉTER : laboratoire].", {}
    monkeypatch.setattr(routes.MemoireGenerator, "refaire_section", ecrire)
    assert client.post(f"{chemin}/sections/partie_b/dechets/refaire?lot=lot1").status_code == 200
    _joindre()
    db.expire_all()
    memoire = db.query(MemoireTechnique).one()
    assert memoire.content_json["preambule"] == "Laboratoire : Labo Ouest" and memoire.content_json["partie_b"]["dechets"] == "Refait, analyses par Labo Ouest."
    assert memoire.variables["informations"] == {SUPPLEANT: "Paul Durand", "laboratoire": "Labo Ouest"}


def test_une_partie_que_la_redaction_a_manquee_ne_se_renseigne_pas():
    contenu = {"preambule": "", "partie_b": {"dechets": A_REGENERER}, "partie_c": {"delai": "Le délai est de [À COMPLÉTER : durée]."}}
    assert [i.libelle for i in attendues(sections_du_memoire(contenu))] == ["durée"]
