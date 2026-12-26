"""Deux demandes sur le même dossier, au même moment, ne figent jamais l'API.

L'API tourne dans un seul processus et une seule boucle d'événements. Une route `async` qui garde un verrou de la base pendant
un `await`, et une seconde qui attend ce verrou SUR la boucle : la première ne peut plus finir, la seconde attend sans fin, et
plus personne n'obtient de réponse jusqu'au redémarrage. Lu dans le code, puis reproduit ici sur PostgreSQL avec deux
lancements d'analyse envoyés ensemble pendant la vérification du service d'IA. SQLite n'a pas de verrou de ligne."""
import ast
import asyncio
import logging
import os
import re
import time
from pathlib import Path

import httpx
import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

import database
import routers.analysis as analysis
import routers.candidature as candidature
import routers.export as export
import routers.memoire as memoire
from database import Base, build_engine_kwargs, get_db
from main import app
from models.checklist_item import ChecklistItem
from models.depot_entreprise import CoutIA
from models.memoire import MemoireTechnique
from models.organization import Organization
from models.project import Project, ProjectDocument
from models.quota_consumption import QuotaConsumption
from models.user import User
from routers.auth import get_auth_user, get_auth_user_short
from services import base_occupee, dpgf_checker
from services.ai import api_preflight
from services.document_processor import DocumentProcessor
from services.executeur import figer_le_code_charge, preparer_les_routes

PID, AUTRE = "ao-deux-fois", "ao-voisin"
ATTENTE_IA = 0.5          # durée de la vérification du service d'IA simulée (en vrai : un appel réseau, 15 s au plus)
SILENCE_ADMIS = 0.4       # au-delà, la boucle a attendu la base : personne n'a de réponse pendant ce temps


def _moteur(url):
    """Les réglages de connexion du produit, plus une fin à toute requête : sans l'attente bornée du produit, un test resterait
    pendu au lieu d'échouer."""
    reglages = build_engine_kwargs(url)
    reglages["connect_args"] = {"options": reglages["connect_args"]["options"] + " -c statement_timeout=6000"}
    return create_engine(url, **reglages)


@pytest.fixture(autouse=True, scope="module")
def comme_au_demarrage():
    """L'application est appelée ici sans son cycle de vie : sans ces gestes, le montage des routes et un passage du
    ramasse-miettes comptent comme un silence."""
    preparer_les_routes(app)
    figer_le_code_charge()


@pytest.fixture
def base(monkeypatch, tmp_path):
    """PostgreSQL jetable, attente d'un verrou bornée à 3 s."""
    url = os.environ.get("SYNORIX_TEST_PG_URL")
    if not url:
        pytest.skip("SYNORIX_TEST_PG_URL non posée (base Postgres jetable)")
    monkeypatch.setattr(database, "ATTENTE_VERROU_S", 3)
    moteur = _moteur(url)
    Base.metadata.drop_all(bind=moteur)
    Base.metadata.create_all(bind=moteur)
    Session = sessionmaker(bind=moteur, autocommit=False, autoflush=False)
    monkeypatch.setattr(database, "SessionLocal", Session)

    def _db():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    def _auth(request: Request):
        request.state.rl_key = "org:org-1"
        s = Session()
        try:
            return s.get(User, "u-1")
        finally:
            s.close()

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_auth_user] = _auth
    app.dependency_overrides[get_auth_user_short] = _auth
    for module in (candidature, export):
        monkeypatch.setattr(module, "UPLOADS_ROOT", tmp_path)
    with Session() as s:
        s.add(Organization(id="org-1", name="Entreprise d'essai", plan="essentiel"))
        s.flush()
        s.add_all([User(id="u-1", email="u@exemple.fr", name="U", organization_id="org-1"),
                   Project(id=PID, organization_id="org-1", name="AO"),
                   Project(id=AUTRE, organization_id="org-1", name="Autre AO")])
        s.flush()
        s.add_all([ProjectDocument(id=f"rc-{pid}", project_id=pid, type="rc", file_url="/uploads/rc.pdf", file_name="RC.pdf",
                                   extracted_text="Règlement de la consultation inventé. " * 60) for pid in (PID, AUTRE)])
        s.add(MemoireTechnique(project_id=PID, content_json={
            "preambule": "P", "partie_a": {"implantation": "Texte"}, "partie_b": {}, "partie_c": {}}))
        s.add(ProjectDocument(id="dc1", project_id=PID, type="dc1_template", file_url="/uploads/dc1.pdf", file_name="DC1.pdf", extracted_text=""))
        s.flush()
        s.add(ChecklistItem(id="ligne-dc1", project_id=PID, document_type_required="dc1", source_kind="dce_template",
                            template_project_doc_id="dc1", status="manquant"))
        s.commit()
    yield Session
    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=moteur)
    moteur.dispose()


@pytest.fixture
def ia_lente(base, monkeypatch):
    """Un service d'IA qui répond lentement, et trois travaux de fond remplacés par une note. Pendant l'appel au service,
    la demande ne tient aucune ligne d'AO : elle attendrait ici son propre verrou, sans fin. Celui d'une autre demande, qui
    prend le créneau au même instant, se rend en quelques millisecondes ; `FOR SHARE` : deux vérifications ne se gênent pas."""
    def repondre():
        with base() as s:
            s.execute(text("SET LOCAL lock_timeout = '1s'"))
            s.execute(select(Project.id).with_for_update(read=True)).all()
        time.sleep(ATTENTE_IA)
    monkeypatch.setattr(api_preflight, "_ping", repondre)
    lances = []
    monkeypatch.setattr(analysis, "_run_analysis_job", lambda *a, **k: lances.append("analyse"))
    monkeypatch.setattr(memoire, "_run_memoire_job", lambda *a, **k: lances.append("memoire"))
    monkeypatch.setattr(memoire, "_run_refaire_job", lambda *a, **k: lances.append("refaire"))
    return lances


def _ensemble(*demandes):
    """Envoie les demandes en même temps à l'application, dans une seule boucle comme en production. Rend les codes de
    réponse et le plus long silence de la boucle."""
    async def jouer():
        silence, fini = 0.0, asyncio.Event()

        async def battre():
            nonlocal silence
            while not fini.is_set():
                avant = time.monotonic()
                await asyncio.sleep(0.01)
                silence = max(silence, time.monotonic() - avant - 0.01)

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
                                     base_url="http://essai", timeout=30) as client:
            coeur = asyncio.create_task(battre())
            reponses = await asyncio.gather(*(client.request(methode, chemin, **corps)
                                              for methode, chemin, corps in demandes))
            fini.set()
            await coeur
        return [r.status_code for r in reponses], silence
    return asyncio.run(jouer())


def _analyser(pid=PID):
    return "POST", f"/api/projects/{pid}/analyze", {}


def _rediger(pid=PID):
    return "POST", f"/api/projects/{pid}/memoire/generate", {"json": {}}


REFAIRE = ("POST", f"/api/projects/{PID}/memoire/sections/partie_a/implantation/refaire", {})


@pytest.mark.parametrize("demandes,attendus,lances", [
    ((_analyser(), _analyser()), [200, 409], ["analyse"]),
    ((_analyser(), _analyser(), _analyser()), [200, 409, 409], ["analyse"]),
    ((_rediger(), _rediger()), [200, 409], ["memoire"]),
    ((REFAIRE, REFAIRE), [200, 409], ["refaire"]),
    ((_analyser(), _rediger(), REFAIRE), [200, 409, 409], ["analyse", "memoire", "refaire"]),
], ids=["analyser deux fois", "analyser trois fois", "rédiger deux fois", "refaire deux fois", "analyser, rédiger et refaire"])
def test_deux_lancements_ensemble_ne_figent_pas_l_api(base, ia_lente, demandes, attendus, lances):
    codes, silence = _ensemble(*demandes)
    assert sorted(codes) == attendus
    assert silence < SILENCE_ADMIS, f"la boucle est restée {silence:.1f} s sans répondre à personne"
    assert len(ia_lente) == 1 and ia_lente[0] in lances


@pytest.mark.parametrize("deja,demandes,unite,attendus", [
    (4, (_analyser(), _analyser(AUTRE)), "analysis", [200, 402]),
    (4, (_rediger(), _rediger(AUTRE)), "memoire", [200, 402]),
    (4, (_analyser(), _rediger(AUTRE)), "analysis", [200, 200]),          # deux compteurs distincts
], ids=["deux analyses", "deux mémoires", "une analyse et un mémoire"])
def test_la_derniere_unite_n_est_donnee_qu_une_fois(base, ia_lente, deja, demandes, unite, attendus):
    """Sortis de la boucle, les lancements ne se suivent plus d'eux-mêmes : c'est le verrou de l'organisation qui les range."""
    with base() as s:
        s.add_all([QuotaConsumption(organization_id="org-1", kind=genre, project_id="ancien", lot="")
                   for genre in ("analysis", "memoire") for _ in range(deja)])
        s.commit()
    codes, silence = _ensemble(*demandes)
    assert sorted(codes) == attendus
    assert silence < SILENCE_ADMIS
    with base() as s:
        occupes = s.scalar(select(func.count()).select_from(Project).where(
            Project.processing_status.in_(("analyzing", "generating"))))
    assert occupes == len(ia_lente) == attendus.count(200)


def test_un_service_d_ia_en_panne_ne_laisse_ni_creneau_ni_unite(base, ia_lente, monkeypatch):
    def panne():
        time.sleep(0.1)
        raise RuntimeError("crédit épuisé")
    monkeypatch.setattr(api_preflight, "_ping", panne)
    codes, _ = _ensemble(_analyser(), _rediger(AUTRE), REFAIRE)
    assert codes == [503, 503, 503]
    with base() as s:
        assert set(s.scalars(select(Project.processing_status))) == {None}
        assert s.scalar(select(func.count()).select_from(QuotaConsumption)) == 0
    assert ia_lente == []


@pytest.mark.parametrize("etat,chemin", [
    ("analyzing", f"/api/projects/{PID}/analyze"),
    ("generating", f"/api/projects/{PID}/memoire/generate"),
    ("generating", f"/api/projects/{PID}/memoire/sections/partie_a/implantation/refaire"),
], ids=["analyser", "rédiger", "refaire"])
def test_un_refus_rend_la_base_tout_de_suite(client, db_session, test_org, etat, chemin):
    """Le refus gardait sa transaction ouverte : sa réservation du budget d'IA attendait derrière (30 s sur SQLite), puis
    restait comptée."""
    db_session.get(Organization, test_org.id).plan = "pro"
    db_session.add(Project(id=PID, organization_id=test_org.id, name="AO", processing_status=etat))
    db_session.flush()
    db_session.add_all([
        ProjectDocument(project_id=PID, type="rc", file_url="x", file_name="RC.pdf", extracted_text="Règlement inventé. " * 80),
        MemoireTechnique(project_id=PID, content_json={"partie_a": {"implantation": "Texte"}, "partie_b": {}, "partie_c": {}})])
    db_session.commit()
    debut = time.monotonic()
    assert client.post(chemin, json={}).status_code == 409
    assert time.monotonic() - debut < 5
    assert db_session.scalar(select(func.count()).select_from(CoutIA)) == 0


def test_deux_formulaires_deposes_ensemble_ne_figent_pas_l_api(base, monkeypatch):
    """Le DC1 rempli dont on lit le texte, et le tableau de prix rempli sur l'écran d'export : deux onglets du même AO."""
    def lire(self, *_a, **_k):
        time.sleep(ATTENTE_IA)
        return "Entreprise d'essai", 1, None
    monkeypatch.setattr(DocumentProcessor, "extract_ex", lire)
    monkeypatch.setattr(dpgf_checker, "check_dpgf", lambda chemin, attente_s: {"valid": True, "warnings": [], "nb_lignes_remplies": 0})
    pdf = b"%PDF-1.4\n%%EOF\n"
    codes, silence = _ensemble(
        ("POST", f"/api/projects/{PID}/checklist/ligne-dc1/upload-completed",
         {"files": {"file": ("DC1 rempli.pdf", pdf, "application/pdf")}}),
        ("POST", f"/api/projects/{PID}/dpgf-upload",
         {"files": {"file": ("DPGF remplie.pdf", pdf, "application/pdf")}}))
    assert codes == [200, 200]
    assert silence < SILENCE_ADMIS, f"la boucle est restée {silence:.1f} s sans répondre à personne"
    with base() as s:
        assert s.get(ChecklistItem, "ligne-dc1").completed_project_doc_id
        assert set(s.scalars(select(ProjectDocument.file_name).where(ProjectDocument.is_user_completed))) == {
            "DC1 rempli.pdf", "DPGF remplie.pdf"}


# ── Le filet : aucune attente de verrou n'est sans fin ──────────────────────────────────────────────────────────────

def test_un_verrou_jamais_rendu_donne_une_phrase_et_non_une_attente_sans_fin(base, monkeypatch, caplog):
    monkeypatch.setattr(database, "ATTENTE_VERROU_S", 0.3)
    presse = _moteur(os.environ["SYNORIX_TEST_PG_URL"])
    Session = sessionmaker(bind=presse, autocommit=False, autoflush=False)

    def _db():
        s = Session()
        try:
            yield s
        finally:
            s.close()
    app.dependency_overrides[get_db] = _db
    try:
        with base() as tient:
            tient.execute(text("SELECT id FROM projects WHERE id = :p FOR UPDATE"), {"p": PID})
            with caplog.at_level(logging.ERROR, logger=base_occupee.__name__):
                debut = time.monotonic()
                with pytest.raises(OperationalError) as refus, Session() as s:
                    s.execute(text("UPDATE projects SET name = name WHERE id = :p"), {"p": PID})
                assert time.monotonic() - debut < 2
                assert base_occupee.est_un_verrou_refuse(refus.value)

                async def renommer():
                    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
                    async with httpx.AsyncClient(transport=transport, base_url="http://essai") as client:
                        return await client.patch(f"/api/projects/{PID}", json={"name": "Nouveau nom"})
                reponse = asyncio.run(renommer())
    finally:
        presse.dispose()
    assert reponse.status_code == 503
    assert reponse.json() == {"detail": "Une autre opération est en cours sur ce dossier. Réessayez dans un instant."}
    assert reponse.headers["retry-after"] == "5"
    ligne = next(r for r in caplog.records if r.name == base_occupee.__name__)
    assert "Nouveau nom" not in ligne.getMessage()


def test_une_autre_panne_de_la_base_n_est_pas_prise_pour_un_verrou(client):
    def _db():
        raise OperationalError("SELECT 1", None, Exception("connexion refusée"))
        yield
    app.dependency_overrides[get_db] = _db
    reponse = TestClient(app, raise_server_exceptions=False).get(f"/api/projects/{PID}")
    assert (reponse.status_code, "retry-after" in reponse.headers) == (500, False)


def test_l_attente_d_un_verrou_est_bornee_en_production():
    options = build_engine_kwargs("postgresql://u:p@localhost:5432/db")["connect_args"]["options"]
    borne = int(re.search(r"lock_timeout=(\d+)", options).group(1))
    assert 5_000 <= borne < 60_000      # sous la patience de nginx (60 s) : c'est l'API qui répond, avec sa phrase


# ── La règle, pour les routes à venir ───────────────────────────────────────────────────────────────────────────────

_PREND_UN_VERROU = {"flush", "execute", "with_for_update", "advisory_org_lock"}


def _verrous_sur_la_boucle(source: str) -> list[str]:
    """Appels qui prennent un verrou, écrits directement dans une fonction `async` (hors des fonctions internes, jouées dans un
    fil par `asyncio.to_thread`)."""
    trouves = []
    for f in ast.walk(ast.parse(source)):
        if not isinstance(f, ast.AsyncFunctionDef):
            continue
        a_voir = list(f.body)
        while a_voir:
            n = a_voir.pop()
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                continue
            if isinstance(n, ast.Call):
                nom = n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
                if nom in _PREND_UN_VERROU or any(k.arg == "with_for_update" for k in n.keywords):
                    trouves.append(f"{f.name}, ligne {n.lineno} : {nom}")
            a_voir.extend(ast.iter_child_nodes(n))
    return trouves


def test_aucune_route_asynchrone_ne_prend_un_verrou_sur_la_boucle():
    racine = Path(__file__).resolve().parents[1]
    fichiers = [racine / "main.py", *racine.glob("routers/*.py"), *racine.glob("services/**/*.py")]
    trouves = [f"{f.relative_to(racine)} : {t}" for f in fichiers for t in _verrous_sur_la_boucle(f.read_text(encoding="utf-8"))]
    assert not trouves, ("Une route `async` attendrait la base sur la boucle d'événements, et toute l'API avec elle. Écrivez la "
                         "route en `def`, ou mettez l'écriture dans une fonction jouée par `asyncio.to_thread` :\n"
                         + "\n".join(trouves))


@pytest.mark.parametrize("corps,vus", [
    ("db.execute(q)", 1), ("db.refresh(p, with_for_update=True)", 1), ("quota.advisory_org_lock(db, o)", 1),
    ("db.add(x); db.flush()", 1), ("q.with_for_update().first()", 1), ("db.query(P).first()", 0),
    ("def dans_un_fil():\n        db.flush()\n    await asyncio.to_thread(dans_un_fil)", 0),
])
def test_la_regle_voit_ce_qu_elle_doit_voir(corps, vus):
    assert len(_verrous_sur_la_boucle(f"async def route(db):\n    {corps}\n")) == vus
    assert _verrous_sur_la_boucle(f"def route(db):\n    {corps.replace('await ', '')}\n") == []
