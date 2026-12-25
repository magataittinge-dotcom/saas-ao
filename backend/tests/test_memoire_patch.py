"""1.8 — Enregistrement du mémoire depuis l'éditeur : un mémoire complet est
enregistré tel quel ; un envoi partiel ou abîmé est refusé (422) et le mémoire
en base reste intact."""
from models.memoire import MemoireTechnique
from models.project import Project

PID = "proj-patch-memoire"

CONTENU = {
    "preambule": "Préambule.\n\n### Sous-titre",
    "partie_a": {"implantation": "Reims.", "references": "## 10. Références chantiers\n---"},
    "partie_b": {"dechets": "Tri sélectif.\n\n### Gestion de l'Environnement"},
    "partie_c": {"delai": "4 mois.\n\n"},
    "_generation_meta": {"warnings": []},
}


def _make(db, org_id):
    db.add(Project(id=PID, organization_id=org_id, name="AO patch", current_step=5))
    db.add(MemoireTechnique(project_id=PID, content_json=CONTENU, version=1))
    db.commit()


def _en_base(db):
    db.expire_all()
    return db.query(MemoireTechnique).filter(MemoireTechnique.project_id == PID).first().content_json


def test_patch_saves_content_exactly(client, db_session, test_org):
    _make(db_session, test_org.id)
    nouveau = {**CONTENU, "partie_b": {"dechets": "Tri sélectif, trois bennes."}}
    resp = client.patch(f"/api/projects/{PID}/memoire", json={"content_json": nouveau})
    assert resp.status_code == 200, resp.text
    assert _en_base(db_session) == nouveau


def test_patch_refuses_partial_content_and_keeps_memoire(client, db_session, test_org):
    _make(db_session, test_org.id)
    partiel = {"preambule": "Seulement le préambule."}
    resp = client.patch(f"/api/projects/{PID}/memoire", json={"content_json": partiel})
    assert resp.status_code == 422
    assert _en_base(db_session) == CONTENU


def test_patch_refuse_un_memoire_demesure(client, db_session, test_org):
    """Le relire, en compter les pages et l'écrire en Word se fait dans l'API : où que soit le texte, un million de caractères au plus."""
    _make(db_session, test_org.id)
    long = "é" * 999_000
    assert client.patch(f"/api/projects/{PID}/memoire", json={"content_json": {**CONTENU, "preambule": long}}).status_code == 200
    for abime in ({**CONTENU, "preambule": long * 2}, {**CONTENU, "autre": {long: long}}, {**CONTENU, "partie_a": {str(k): "a" * 9 for k in range(60_000)}}):
        assert client.patch(f"/api/projects/{PID}/memoire", json={"content_json": abime}).status_code == 422
    assert _en_base(db_session)["preambule"] == long


def test_patch_refuses_malformed_content(client, db_session, test_org):
    _make(db_session, test_org.id)
    for abime in ("texte brut", {**CONTENU, "preambule": 3}, {**CONTENU, "partie_a": {"implantation": None}},
                  {**CONTENU, "partie_c": ["liste"]}):
        resp = client.patch(f"/api/projects/{PID}/memoire", json={"content_json": abime})
        assert resp.status_code == 422, abime
    assert _en_base(db_session) == CONTENU
