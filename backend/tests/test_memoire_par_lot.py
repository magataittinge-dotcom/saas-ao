"""Un mémoire par lot.

La base ne gardait qu'un mémoire par appel d'offres. Rédiger le lot 2 effaçait le mémoire du lot 1, relu et retouché ; et le lot 2
ouvert montrait le mémoire du lot 1, à l'écran comme dans le dossier envoyé à l'acheteur."""
import ast
import importlib.util
import io
import threading
import zipfile
from datetime import datetime
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

import routers.memoire as routes
from models.compliance_item import ComplianceItem
from models.memoire import MemoireTechnique
from models.notification import Notification
from models.plan_memoire import PlanMemoire
from models.project import Project, ProjectDocument
from models.quota_consumption import QuotaConsumption
from services import export_donnees
from services.docx_exporter import build_memoire_docx
from tests.test_fonctions_c1_proposer import faux_modele  # noqa: F401 — retient ce qui part à l'IA, qui n'est jamais appelée
from tests.test_pieces_par_lot import AO, LOTS, _ouvrir, ao  # noqa: F401 — deux lots analysés, le premier ouvert
from tests.test_purge_ao_audit_9 import moteur  # noqa: F401 — une vraie base, clés étrangères tenues

SERVEUR = Path(__file__).resolve().parents[1]
NOMS = {l["id"]: l["nom"] for l in LOTS}


def _contenu(lot: str) -> dict:
    return {"preambule": f"Mémoire du {NOMS[lot]}.", "partie_a": {"implantation": "Rodez."}, "partie_b": {"dechets": "Tri."}, "partie_c": {}}


def _joindre():
    for fil in threading.enumerate():
        if fil.name.startswith(("synorix-memoire-", "synorix-refaire-")):
            fil.join(timeout=30)


@pytest.fixture
def ia(ao, test_org, monkeypatch):  # noqa: F811
    """Rédige sans IA : le texte rendu nomme le lot demandé au générateur. `attente` retient le travail avant qu'il commence,
    `demandes` garde ce que le générateur a reçu."""
    class _IA:
        attente, demandes = threading.Event(), []
    _IA.attente.set()

    async def generer(self, **demande):
        _IA.demandes.append(demande)
        return _contenu(demande["selected_lot"])

    async def refaire(self, contenu, part, cle, **demande):
        _IA.demandes.append(demande)
        return f"Refait pour le {demande['selected_lot_name']}.", {}

    def retenir(travail):
        return lambda *a, **k: _IA.attente.wait(20) and travail(*a, **k)
    monkeypatch.setattr(routes.MemoireGenerator, "generate", generer)
    monkeypatch.setattr(routes.MemoireGenerator, "refaire_section", refaire)
    for travail in ("_run_memoire_job", "_run_refaire_job"):
        monkeypatch.setattr(routes, travail, retenir(getattr(routes, travail)))
    test_org.plan = "pro"
    ao.commit()
    return _IA


@pytest.fixture
def lot1_redige(ao):  # noqa: F811
    """Le mémoire du lot 1 est écrit ; le lot 2 n'a que son analyse."""
    ao.add(MemoireTechnique(project_id=AO, lot="lot1", version=1, content_json=_contenu("lot1")))
    ao.commit()
    return ao


def _rediger(client):
    reponse = client.post(f"/api/projects/{AO}/memoire/generate", json={})
    assert reponse.status_code == 200, reponse.text
    _joindre()


def _preambule(client) -> str:
    reponse = client.get(f"/api/projects/{AO}/memoire")
    assert reponse.status_code == 200, reponse.text
    return reponse.json()["content_json"]["preambule"]


def _memoires(db) -> dict:
    db.expire_all()
    return {m.lot: m.content_json for m in db.query(MemoireTechnique).filter(MemoireTechnique.project_id == AO)}


# ─── Rédiger ─────────────────────────────────────────────────────────────────

def test_l_ecran_et_la_redaction_disent_le_marche_comme_la_page_de_garde(client, lot1_redige, ia):  # noqa: F811
    """« DCE_Neuvic » est le nom du ZIP déposé ; l'acheteur connaît son marché par son objet."""
    projet = lot1_redige.get(Project, AO)
    chemin = f"/api/projects/{AO}/memoire"
    assert client.get(chemin).json()["titre"] == projet.name
    projet.infos_marche = {**(projet.infos_marche or {}), "objet": f"{projet.selected_lot_name} — Réfection de la voirie du bourg"}
    lot1_redige.commit()
    assert client.get(chemin).json()["titre"] == "Réfection de la voirie du bourg"
    _rediger(client)
    assert ia.demandes[-1]["project_name"] == "Réfection de la voirie du bourg"


def test_chaque_lot_garde_son_memoire(client, ao, ia):  # noqa: F811
    _rediger(client)
    _ouvrir(client, "lot2")
    assert client.get(f"/api/projects/{AO}/memoire").status_code == 204, "le lot 2 montre le mémoire du lot 1"
    _rediger(client)
    assert _preambule(client) == "Mémoire du Lot 02 : Façades."
    _ouvrir(client, "lot1")
    assert _preambule(client) == "Mémoire du Lot 01 : Gros œuvre.", "le mémoire du lot 1 est perdu"
    assert sorted(q.lot for q in ao.query(QuotaConsumption).filter_by(kind="memoire")) == ["lot1", "lot2"]


def test_rediger_de_nouveau_un_lot_remplace_le_sien(client, ao, ia):  # noqa: F811
    _rediger(client)
    _rediger(client)
    assert [(m.lot, m.version) for m in ao.query(MemoireTechnique)] == [("lot1", 2)]


@pytest.mark.parametrize("lot", [None, "all"])
def test_un_dossier_sans_lot_n_a_qu_un_memoire(client, ao, ia, monkeypatch, lot):  # noqa: F811
    async def generer(self, **demande):
        return _contenu("lot1")
    monkeypatch.setattr(routes.MemoireGenerator, "generate", generer)
    ao.query(Project).update({"selected_lot": lot, "selected_lot_name": None})
    ao.commit()
    _rediger(client)
    _rediger(client)
    assert [(m.lot, m.version) for m in ao.query(MemoireTechnique)] == [("", 2)]
    assert _preambule(client)


@pytest.mark.parametrize("geste", ["generate", "sections/partie_b/dechets/refaire"])
def test_un_lot_ouvert_pendant_la_redaction_ne_recoit_pas_le_memoire_de_l_autre(client, lot1_redige, ia, geste):
    """Le travail relisait le lot ouvert : le mémoire du lot 1 devenait celui du lot 2, et son unité aussi. L'autre lot s'ouvre ici
    dès le lancement, avant que le travail ait rien lu."""
    db = lot1_redige
    db.add(MemoireTechnique(project_id=AO, lot="lot2", version=1, content_json=_contenu("lot2"), variables={"nb_ouvriers": "9"}))
    db.add_all(ComplianceItem(project_id=AO, lot=lot, exigence_text=f"Planning du {lot}", category="technique", priority="obligatoire",
                              status="non_couvert") for lot in ("lot1", "lot2"))
    db.commit()
    ia.attente.clear()
    assert client.post(f"/api/projects/{AO}/memoire/{geste}", json={}).status_code == 200
    db.query(Project).update({"selected_lot": "lot2", "selected_lot_name": NOMS["lot2"]})
    db.commit()
    ia.attente.set()
    _joindre()
    [demande] = ia.demandes
    assert (demande["selected_lot"], {e.lot for e in demande["compliance_items"]}) == ("lot1", {"_commun", "lot1"})
    assert "nb_ouvriers" not in demande["variables"], "l'équipe du lot 2"
    memoires = _memoires(db)
    assert memoires["lot2"] == _contenu("lot2")
    if geste == "generate":
        assert db.query(MemoireTechnique).filter_by(lot="lot1").one().version == 2
        assert [q.lot for q in db.query(QuotaConsumption).filter_by(kind="memoire")] == ["lot1"]
        assert "Lot 01 : Gros œuvre" in db.query(Notification).filter_by(type="memoire_ready").one().corps
    else:
        assert memoires["lot1"]["partie_b"]["dechets"] == "Refait pour le Lot 01 : Gros œuvre."


# ─── Lire et envoyer ─────────────────────────────────────────────────────────

def test_aucun_ecran_ne_montre_le_memoire_d_un_autre_lot(client, lot1_redige):
    def lire(chemin, attendu=200):
        reponse = client.get(f"/api/projects/{AO}{chemin}")
        assert reponse.status_code == attendu, (chemin, reponse.text)
        return reponse

    def tout_lire(present: bool):
        lire("/memoire", 200 if present else 204)
        assert lire("/export/detail").json()["has_memoire"] is present
        assert (lire("/export/detail").json()["memoire_info"] is not None) is present
        assert lire("/export/summary").json()["has_memoire"] is present
        assert (lire("/export/memoire-info").json() is not None) is present
        assert lire("/export/controle-fichiers").json()["fichiers"] == int(present)
        assert lire("/go-no-go").json()["breakdown"]["memoire"]["score"] == (15 if present else 0)
        [liste] = client.get("/api/projects").json()
        assert (liste["avancement"]["memoire_ecrit_le"] is not None) is present
        lire("/memoire/relecture", 200 if present else 404)
        lire("/export/docx", 200 if present else 404)
        lire("/memoire/export-docx", 200 if present else 404)
        lire("/memoire/export-pdf", 200 if present else 404)
        lire("/memoire/sections/partie_b/dechets/refaire/estimation", 200 if present else 404)
        archive = zipfile.ZipFile(io.BytesIO(lire("/export/zip").content))
        assert any("Memoire_technique" in nom for nom in archive.namelist()) is present

    tout_lire(True)
    _ouvrir(client, "lot2")
    tout_lire(False)


def test_retoucher_ne_touche_que_le_memoire_du_lot_ouvert(client, lot1_redige):
    _ouvrir(client, "lot2")
    base = f"/api/projects/{AO}/memoire"
    assert client.patch(base, json={"content_json": _contenu("lot2")}).status_code == 404
    assert client.put(f"{base}/sections/partie_b/dechets/etat", json={"etat": "a_refaire"}).status_code == 409
    assert client.post(f"{base}/sections/partie_b/dechets/refaire", json={}).status_code == 409
    assert _memoires(lot1_redige) == {"lot1": _contenu("lot1")}


def test_mes_ao_disent_le_plan_du_lot_ouvert(client, ao, test_org):  # noqa: F811
    ao.add(PlanMemoire(project_id=AO, organization_id=test_org.id, lot="lot1", parties=[], valide_le=datetime(2026, 12, 1)))
    ao.commit()

    def valide():
        [ligne] = client.get("/api/projects").json()
        return ligne["avancement"]["plan_valide_le"] is not None
    assert valide()
    _ouvrir(client, "lot2")
    assert not valide()


# ─── Deux personnes, deux lots ───────────────────────────────────────────────

def test_un_texte_s_enregistre_dans_le_lot_ou_il_a_ete_ecrit(client, lot1_redige):
    """Un collègue ouvre le lot 2 pendant que le lot 1 est retouché : le texte du lot 1 remplaçait celui du lot 2."""
    db = lot1_redige
    db.add(MemoireTechnique(project_id=AO, lot="lot2", version=1, content_json=_contenu("lot2")))
    db.commit()
    _ouvrir(client, "lot2")
    base = f"/api/projects/{AO}/memoire"
    assert client.get(f"{base}?lot=lot1").json()["content_json"] == _contenu("lot1"), "l'écran du lot 1 lit le texte du lot 2"
    retouche = {**_contenu("lot1"), "preambule": "Retouché."}
    assert client.patch(f"{base}?lot=lot1", json={"content_json": retouche}).json()["lot"] == "lot1"
    assert client.put(f"{base}/sections/partie_b/dechets/etat?lot=lot1", json={"etat": "a_refaire"}).status_code == 200
    assert _memoires(db) == {"lot1": {**retouche, "_etat_sections": {"partie_b.dechets": "a_refaire"}}, "lot2": _contenu("lot2")}


def test_un_plan_s_enregistre_dans_le_lot_ou_il_a_ete_ecrit(client, ao):  # noqa: F811
    base = f"/api/projects/{AO}/plan-memoire"
    parties = [{"cle": p["cle"], "titre": p["titre"]} for p in client.get(base).json()["parties"]]
    parties[0]["titre"] = "Notre chantier"
    _ouvrir(client, "lot2")
    assert client.put(f"{base}?lot=lot1", json={"parties": parties}).json()["parties"][0]["titre"] == "Notre chantier"
    valide = client.post(f"{base}/valider?lot=lot1").json()
    assert valide["valide"] and valide["parties"][0]["titre"] == "Notre chantier"
    assert [p.lot for p in ao.query(PlanMemoire)] == ["lot1"]
    assert not client.get(base).json()["enregistre"], "le lot 2 ouvert a pris le plan du lot 1"
    assert client.get(f"{base}?lot=lot1").json()["parties"][0]["titre"] == "Notre chantier", "l'écran du lot 1 lit le plan du lot 2"


def test_un_lot_que_l_appel_d_offres_n_a_pas_analyse_est_refuse(client, lot1_redige):
    base = f"/api/projects/{AO}"
    for reponse in (client.get(f"{base}/memoire?lot=lot3"), client.get(f"{base}/plan-memoire?lot=lot3"),
                    client.patch(f"{base}/memoire?lot=lot3", json={"content_json": _contenu("lot3")}),
                    client.put(f"{base}/plan-memoire?lot=lot3", json={"parties": [{"cle": "preambule"}]}),
                    client.post(f"{base}/plan-memoire/valider?lot=lot3")):
        assert reponse.status_code == 404, reponse.text
    assert _memoires(lot1_redige) == {"lot1": _contenu("lot1")} and lot1_redige.query(PlanMemoire).count() == 0


@pytest.mark.parametrize("fonction,chemin,corps", [
    (None, "memoire/rewrite-passage", {"passage": "Nos murs.", "action": "reformuler"}),
    ("RELECTURE_PROPOSER", "memoire/proposer-paragraphe", {"sous_critere": "Gestion des déchets", "ancre": "sec-dechets"}),
    ("REECRIRE_TROIS", "memoire/reecrire-trois", {"passage": "Nos murs.", "action": "reformuler"}),
    ("FICHE_PROPOSEE", "plan-memoire/proposer-voulu", None)])
def test_l_ia_ne_recoit_que_le_lot_de_l_ecran(client, lot1_redige, faux_modele, monkeypatch, fonction, chemin, corps):  # noqa: F811
    """Une phrase du lot 1 reformulée pendant qu'un collègue ouvre le lot 2 : l'IA recevait les normes et les demandes du lot 2."""
    db = lot1_redige
    for lot, dtu, demande in (("1", "20.1", "Trier les déchets du chantier, gravats de démolition"), ("2", "55.2", "Trier les déchets du chantier, chutes de pierre")):
        db.add_all([ProjectDocument(project_id=AO, type="cctp", file_name=f"CCTP lot {lot}.pdf", file_url=f"/uploads/c{lot}", related_lots=[lot],
                                    extracted_text=f"Les travaux respectent le NF DTU {dtu}."),
                    ComplianceItem(project_id=AO, lot=f"lot{lot}", exigence_text=demande, category="technique", priority="obligatoire",
                                   status="non_couvert")])
    db.commit()
    if fonction:
        monkeypatch.setenv(fonction, "1")
    _ouvrir(client, "lot2")
    client.post(f"/api/projects/{AO}/{chemin}?lot=lot1", json=corps)
    [demande] = faux_modele["requetes"][:1]
    envoye = str(demande)
    assert "20.1" in envoye or "gravats" in envoye, envoye
    assert "55.2" not in envoye and "chutes de pierre" not in envoye


@pytest.mark.parametrize("methode,chemin", [
    ("post", "/memoire/generate"), ("post", "/memoire/sections/partie_b/dechets/refaire"), ("get", "/export/zip"),
    ("get", "/export/docx"), ("get", "/memoire/export-docx"), ("get", "/memoire/export-pdf")])
def test_l_ecran_d_un_autre_lot_ne_lance_ni_ne_telecharge_rien(client, lot1_redige, ia, methode, chemin):
    """L'écran montre encore le lot 1, un collègue a ouvert le lot 2 : le dossier du lot 2 partait sous le nom du lot 1."""
    db = lot1_redige
    db.add(MemoireTechnique(project_id=AO, lot="lot2", version=1, content_json=_contenu("lot2")))
    db.commit()
    _ouvrir(client, "lot2")
    corps = {"json": {}} if methode == "post" else {}
    refus = getattr(client, methode)(f"/api/projects/{AO}{chemin}?lot=lot1", **corps)
    assert refus.status_code == 409, refus.text
    assert "Lot 02 : Façades" in refus.json()["detail"]
    db.expire_all()
    assert db.get(Project, AO).processing_status == "ready"
    assert getattr(client, methode)(f"/api/projects/{AO}{chemin}?lot=lot2", **corps).status_code == 200
    _joindre()


# ─── Ce que le client emporte ────────────────────────────────────────────────

def test_le_fichier_du_memoire_porte_le_nom_du_lot(client, lot1_redige):
    """Deux lots, deux fichiers : sous le même nom, l'un se déposait pour l'autre."""
    for chemin in ("/export/docx", "/memoire/export-docx", "/memoire/export-pdf"):
        nom = client.get(f"/api/projects/{AO}{chemin}").headers["content-disposition"]
        assert "Memoire_Technique_AO_Lot_01_Gros_oeuvre." in nom, nom
    lot1_redige.query(Project).update({"name": "Réhabilitation " * 30, "selected_lot_name": "Lot 01 : " + "gros œuvre " * 20})
    lot1_redige.commit()
    assert len(client.get(f"/api/projects/{AO}/export/docx").headers["content-disposition"].split('"')[1]) < 200, "un nom que le disque refuse"
    lot1_redige.query(Project).update({"name": "AO", "selected_lot": None, "selected_lot_name": None})
    lot1_redige.query(MemoireTechnique).update({"lot": ""})
    lot1_redige.commit()
    assert "Memoire_Technique_AO.docx" in client.get(f"/api/projects/{AO}/export/docx").headers["content-disposition"]


def test_mes_donnees_ont_le_memoire_de_chaque_lot(lot1_redige, test_org, monkeypatch):
    db = lot1_redige
    db.add(MemoireTechnique(project_id=AO, lot="lot2", version=1, content_json=_contenu("lot2")))
    db.commit()
    ecrits = []
    monkeypatch.setattr(routes, "build_memoire_docx",
                        lambda **k: ecrits.append((k["lot_name"], k["content_json"]["preambule"])) or build_memoire_docx(**k))
    archive = zipfile.ZipFile(io.BytesIO(b"".join(export_donnees.archive(export_donnees.preparer(db, test_org.id)))))
    assert sorted(n for n in archive.namelist() if n.endswith(".docx")) == [
        f"Appels d'offres/AO/Mémoire technique, {nom}.docx" for nom in ("Lot 01 Gros œuvre", "Lot 02 Façades")]
    assert sorted(ecrits) == [(NOMS["lot1"], "Mémoire du Lot 01 : Gros œuvre."), (NOMS["lot2"], "Mémoire du Lot 02 : Façades.")]


# ─── Un mémoire se cherche par son lot ───────────────────────────────────────

# Ceux qui lisent les mémoires de TOUS les lots, ou celui du lot ouvert de plusieurs appels d'offres d'un coup.
LISENT_PLUSIEURS_LOTS = {"services/lots_suivis.py", "services/avancement_ao.py"}


def test_aucun_autre_code_ne_cherche_un_memoire_sans_son_lot():
    """`filter(MemoireTechnique.project_id == …).first()` rend un mémoire au hasard dès qu'il y a deux lots."""
    trouves = {f"{chemin.relative_to(SERVEUR)}"
               for dossier in ("routers", "services", "tasks") for chemin in (SERVEUR / dossier).rglob("*.py")
               for noeud in ast.walk(ast.parse(chemin.read_text(encoding="utf-8")))
               if isinstance(noeud, ast.Attribute) and noeud.attr == "project_id"
               and isinstance(noeud.value, ast.Name) and noeud.value.id == "MemoireTechnique"}
    assert trouves == LISENT_PLUSIEURS_LOTS


# ─── La migration ────────────────────────────────────────────────────────────

def test_la_migration_0045_donne_son_lot_a_chaque_memoire(moteur):  # noqa: F811
    spec = importlib.util.spec_from_file_location("m0045", SERVEUR / "alembic/versions/0045_un_memoire_par_lot.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)

    def jouer(fonction):
        with moteur.begin() as c, Operations.context(MigrationContext.configure(c)):
            fonction()

    def ecrire(sql, **valeurs):
        with moteur.begin() as c:
            c.execute(sa.text(sql), valeurs)

    jouer(m.downgrade), jouer(m.downgrade)                      # idempotent
    assert "lot" not in {c["name"] for c in sa.inspect(moteur).get_columns("memoires_techniques")}
    #        AO         lot ouvert   unités « mémoire » décomptées, de la plus ancienne à la plus récente
    cas = {"ouvert":   ("lot2",      []),                       # rédigé avant le décompte : le lot ouvert
           "decompte": ("lot2",      ["lot3", "lot1"]),         # rédigé pour le lot 1, puis le lot 2 a été ouvert
           "entier":   (None,        [None]),
           "ancien":   ("all",       ["all"]),
           "entier-puis-lot": ("lot1", [None])}                 # rédigé pour tout le dossier, puis le lot 1 a été ouvert
    ecrire("INSERT INTO organizations (id, name, plan, billing_provider, billing_country, siret_verified, trial_granted) "
           "VALUES ('o', 'O', 'free', 'stripe', 'FR', false, true)")
    for ao_, (lot, unites) in cas.items():
        ecrire("INSERT INTO projects (id, organization_id, name, status, selected_lot) VALUES (:i, 'o', 'AO', 'en_cours', :l)", i=ao_, l=lot)
        ecrire("INSERT INTO memoires_techniques (id, project_id, content_json, version) VALUES (:i, :i, '{\"preambule\": \"x\"}', 1)", i=ao_)
        ecrire("INSERT INTO quota_consumptions (id, organization_id, kind, project_id, lot, created_at) "
               "VALUES (:u, 'o', 'analysis', :i, 'lot9', :d)", u=f"{ao_}-analyse", i=ao_, d=datetime(2026, 12, 30))
        for rang, unite in enumerate(unites):
            ecrire("INSERT INTO quota_consumptions (id, organization_id, kind, project_id, lot, created_at) "
                   "VALUES (:u, 'o', 'memoire', :i, :l, :d)", u=f"{ao_}-{rang}", i=ao_, l=unite, d=datetime(2026, 12, 1 + rang))
    with pytest.raises(sa.exc.IntegrityError, match="(?i)unique"):
        ecrire("INSERT INTO memoires_techniques (id, project_id, content_json, version) VALUES ('double', 'ouvert', '{}', 1)")

    jouer(m.upgrade), jouer(m.upgrade)
    with moteur.connect() as c:
        lots = dict(c.execute(sa.text("SELECT id, lot FROM memoires_techniques")).all())
    assert lots == {"ouvert": "lot2", "decompte": "lot1", "entier": "", "ancien": "", "entier-puis-lot": ""}
    with pytest.raises(sa.exc.IntegrityError, match="(?i)unique"):
        ecrire("INSERT INTO memoires_techniques (id, project_id, content_json, version, lot) VALUES ('double', 'ouvert', '{}', 1, 'lot2')")

    ecrire("INSERT INTO memoires_techniques (id, project_id, content_json, version, lot) VALUES ('second', 'ouvert', '{}', 1, 'lot1')")
    with pytest.raises(RuntimeError, match="plusieurs mémoires"):
        jouer(m.downgrade)                                      # revenir en arrière en effacerait un
    ecrire("DELETE FROM memoires_techniques WHERE id = 'second'")
    jouer(m.downgrade)
    with moteur.connect() as c:
        assert c.execute(sa.text("SELECT count(*) FROM memoires_techniques")).scalar() == len(cas)
    jouer(m.upgrade)
