"""
Tests C23 — infrastructure notifications sobres (in-app + email).

  • Modèle + service d'émission avec dedup_key → idempotence (jamais de
    doublon si le job quotidien tourne 2×).
  • Types V1 : memoire_ready, deadline_j3, deadline_j1, doc_expiring,
    relance_30j.
  • Email SMTP via env vars ; SMTP absent → in-app seul + warning loggé,
    JAMAIS de crash.
"""
from datetime import date, datetime, timedelta

import pytest

from models.document import Document
from models.notification import Notification
from models.project import Project


# ─── Service d'émission + idempotence ────────────────────────────────────────

def test_notify_creates_notification(db_session, test_org):
    from services.notifications import notify

    n = notify(
        db_session, test_org.id, "memoire_ready",
        titre="Votre mémoire est prêt",
        corps="Le mémoire du lot 2 est généré.",
    )
    db_session.commit()
    assert n is not None
    row = db_session.query(Notification).one()
    assert row.type == "memoire_ready"
    assert row.read is False


def test_dedup_key_prevents_duplicates(db_session, test_org):
    from services.notifications import notify

    key = "deadline_j1:proj-1:2026-08-01"
    first = notify(db_session, test_org.id, "deadline_j1", titre="J-1", corps="x", dedup_key=key)
    db_session.commit()
    second = notify(db_session, test_org.id, "deadline_j1", titre="J-1", corps="x", dedup_key=key)
    db_session.commit()

    assert first is not None
    assert second is None
    assert db_session.query(Notification).count() == 1


def test_un_titre_trop_long_est_coupe_pas_refuse(db_session, test_org):
    from services.notifications import notify

    n = notify(db_session, test_org.id, "doc_expiring", titre="Attestation " * 40)
    db_session.commit()
    assert len(n.titre) <= 255 and n.titre.endswith("Attestation…")


def test_unknown_type_rejected(db_session, test_org):
    from services.notifications import notify

    with pytest.raises(ValueError):
        notify(db_session, test_org.id, "marketing_promo", titre="x", corps="y")


# ─── SMTP : dégradation propre ───────────────────────────────────────────────

def test_no_smtp_config_never_crashes(db_session, test_org, caplog):
    """SMTP absent → notification in-app créée, warning loggé, zéro crash."""
    from services.notifications import notify

    with caplog.at_level("WARNING"):
        n = notify(
            db_session, test_org.id, "memoire_ready",
            titre="Prêt", corps="x", send_email=True,
        )
    db_session.commit()
    assert n is not None
    assert any("SMTP" in r.message for r in caplog.records)


def test_smtp_configure_l_e_mail_est_mis_en_file_jamais_envoye_ici(db_session, test_org, test_user, monkeypatch):
    """Il part ensuite, du worker (tests/test_file_emails.py) : ni attente ni panne du serveur d'e-mails pour l'appelant."""
    import services.notifications as notif_mod

    monkeypatch.setattr(notif_mod, "_smtp_configured", lambda: True)
    monkeypatch.setattr(notif_mod, "_send_email", lambda *_: pytest.fail("envoi pendant la transaction"))
    for demande in (True, False):
        n = notif_mod.notify(db_session, test_org.id, "deadline_j1", titre="Remise demain", corps="x", send_email=demande)
        db_session.commit()
        assert (n.email_apres is not None) is demande


def test_une_notification_refusee_ne_coute_rien_a_son_appelant(db_session, test_org, monkeypatch, caplog):
    """Le mémoire est rangé dans la même transaction que sa notification : il ne se perd plus avec elle."""
    from services.notifications import emettre

    db_session.add(Project(id="p-tient", organization_id=test_org.id, name="AO"))
    assert emettre(db_session, test_org.id, "type_inconnu", titre="Secret Dupont") is False
    assert emettre(db_session, test_org.id, "memoire_ready", titre="ok", dedup_key="k" * 300) is False    # refusé par la base
    assert emettre(db_session, test_org.id, "memoire_ready", titre="Prêt", project_id="p-tient") is True
    db_session.commit()
    assert db_session.get(Project, "p-tient") is not None
    assert [n.titre for n in db_session.query(Notification)] == ["Prêt"]
    lignes = [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]
    assert len(lignes) == 2 and all(l.startswith("ALERTE notifications : ") for l in lignes)
    assert "Dupont" not in caplog.text


def test_l_erreur_de_l_appelant_reste_la_sienne(db_session, test_org):
    from sqlalchemy.exc import DataError
    from services.notifications import emettre

    db_session.add(Project(id="p-ko", organization_id=test_org.id, name="a" * 501))
    with pytest.raises(DataError, match="projects.name"):
        emettre(db_session, test_org.id, "memoire_ready", titre="Prêt")


# ─── Scan quotidien : deadlines, docs expirants, relance ─────────────────────

def _project(db, org_id, pid, deadline=None, status="en_cours", updated_days_ago=None):
    p = Project(id=pid, organization_id=org_id, name=f"AO {pid}", status=status, deadline=deadline)
    db.add(p)
    db.commit()
    if updated_days_ago is not None:
        db.query(Project).filter(Project.id == pid).update(
            {"updated_at": datetime.utcnow() - timedelta(days=updated_days_ago)},
        )
        db.commit()
    return p


def test_daily_scan_deadline_j3_and_j1(db_session, test_org):
    from services.notifications import run_daily_scan

    _project(db_session, test_org.id, "p-j3", deadline=date.today() + timedelta(days=3))
    _project(db_session, test_org.id, "p-j1", deadline=date.today() + timedelta(days=1))
    _project(db_session, test_org.id, "p-far", deadline=date.today() + timedelta(days=15))

    run_daily_scan(db_session)

    types = {n.type for n in db_session.query(Notification).all()}
    assert "deadline_j3" in types
    assert "deadline_j1" in types
    bodies = " ".join(n.titre for n in db_session.query(Notification).all())
    assert "p-far" not in bodies


def test_daily_scan_idempotent(db_session, test_org):
    """Le job qui tourne 2× ne crée AUCUN doublon."""
    from services.notifications import run_daily_scan

    _project(db_session, test_org.id, "p-j1b", deadline=date.today() + timedelta(days=1))
    run_daily_scan(db_session)
    count_first = db_session.query(Notification).count()
    run_daily_scan(db_session)
    assert db_session.query(Notification).count() == count_first


def test_daily_scan_doc_expiring(db_session, test_org):
    from services.notifications import run_daily_scan

    db_session.add(Document(
        organization_id=test_org.id, type="urssaf",
        category="attestations_sociales_fiscales",
        file_url="/uploads/x.pdf", file_name="urssaf.pdf",
        expiry_date=date.today() + timedelta(days=10), status="expiring_soon",
    ))
    db_session.commit()

    run_daily_scan(db_session)
    notifs = db_session.query(Notification).filter(Notification.type == "doc_expiring").all()
    assert len(notifs) == 1
    assert "urssaf.pdf" in notifs[0].corps


def test_daily_scan_relance_30j_exactly_once(db_session, test_org):
    from services.notifications import run_daily_scan

    _project(db_session, test_org.id, "p-depose", status="soumis", updated_days_ago=31)
    run_daily_scan(db_session)
    run_daily_scan(db_session)

    notifs = db_session.query(Notification).filter(Notification.type == "relance_30j").all()
    assert len(notifs) == 1
    assert "déposé il y a 30 jours — avez-vous eu un retour ?" in notifs[0].corps
    assert "AO p-depose" in notifs[0].corps


def test_daily_scan_relance_not_before_30j(db_session, test_org):
    from services.notifications import run_daily_scan

    _project(db_session, test_org.id, "p-recent", status="soumis", updated_days_ago=10)
    run_daily_scan(db_session)
    assert db_session.query(Notification).filter(
        Notification.type == "relance_30j",
    ).count() == 0


# ─── Émission memoire_ready à la génération ──────────────────────────────────

# Un objet de marché repris de la veille va jusqu'à 500 caractères ; avec le titre de la notification, plus de 255.
NOMS = pytest.mark.parametrize("nom", ["AO Gueux", ("AO Gueux, lots 1 à 12, " * 30)[:500]], ids=["court", "500"])


@NOMS
def test_memoire_ready_emitted_on_generation(client, db_session, test_org, monkeypatch, nom):
    import routers.memoire as memoire_mod
    from models.project import ProjectDocument

    monkeypatch.setattr(memoire_mod.limiter, "enabled", False, raising=False)

    async def _fake(self, **kwargs):
        return {"preambule": "x", "partie_a": {}, "partie_b": {}, "partie_c": {}}
    monkeypatch.setattr(memoire_mod.MemoireGenerator, "generate", _fake)

    test_org.plan = "pro"
    db_session.add(Project(id="p-notif", organization_id=test_org.id, name=nom))
    db_session.add(ProjectDocument(
        project_id="p-notif", type="rc", file_url="/uploads/x.pdf",
        file_name="rc.pdf", extracted_text="RC " * 30,
    ))
    db_session.commit()

    resp = client.post("/api/projects/p-notif/memoire/generate", json={})
    assert resp.status_code == 200, resp.text
    import threading
    for t in threading.enumerate():
        if t.name.startswith("synorix-memoire-"):
            t.join(timeout=30)

    notifs = db_session.query(Notification).filter(
        Notification.type == "memoire_ready",
    ).all()
    assert len(notifs) == 1
    # Les mots du produit, écrits ici (l'écran ne les corrige plus par expressions régulières)
    assert notifs[0].corps == f"Le mémoire de l’appel d’offres « {nom} » est rédigé. Relisez-le avant l’export."
    assert notifs[0].project_id == "p-notif"
    assert client.get("/api/projects/p-notif/memoire").json()["content_json"]["preambule"] == "x"      # le texte est rangé


@NOMS
def test_analysis_ready_emitted_on_analysis_end(client, db_session, test_org, monkeypatch, nom):
    """Audit #12 — le type « fin d'analyse » n'existait pas : memoire_ready
    avait sa notification, l'analyse (le run le plus long du produit) non."""
    from models.project import Project, ProjectDocument
    from services.ai import dce_analyzer, checklist_matcher

    test_org.plan = "pro"
    db_session.add(Project(id="p-notif-an", organization_id=test_org.id, name=nom))
    db_session.add(ProjectDocument(
        project_id="p-notif-an", type="rc", file_url="x",
        file_name="rc.pdf", extracted_text="RC " * 30,
    ))
    db_session.commit()

    def _ok(self, *a, **kw):
        return {"requirements": [
            {"exigence": "Fournir un Kbis", "source_document": "RC", "source_page": 1,
             "source_excerpt": "x", "category": "candidature", "priority": "obligatoire"}],
            "criteres_jugement": [], "infos_marche": {}}
    monkeypatch.setattr(dce_analyzer.DCEAnalyzer, "_run_pass_chunked", _ok)

    async def _nomatch(self, *a, **kw):
        return []
    monkeypatch.setattr(checklist_matcher.ChecklistMatcher, "match", _nomatch)

    resp = client.post("/api/projects/p-notif-an/analyze")
    assert resp.status_code == 200, resp.text
    import threading
    for t in threading.enumerate():
        if t.name.startswith("synorix-analysis-"):
            t.join(timeout=30)

    notifs = db_session.query(Notification).filter(
        Notification.type == "analysis_ready",
    ).all()
    assert len(notifs) == 1
    assert "AO Gueux" in notifs[0].titre
    assert "1 exigence relevée." in (notifs[0].corps or "")
    assert "extraite" not in (notifs[0].corps or "")


# ─── Endpoints ───────────────────────────────────────────────────────────────

def test_list_and_mark_read(client, db_session, test_org):
    from services.notifications import notify

    notify(db_session, test_org.id, "memoire_ready", titre="A", corps="a")
    notify(db_session, test_org.id, "doc_expiring", titre="B", corps="b")
    db_session.commit()

    resp = client.get("/api/notifications")
    assert resp.status_code == 200
    body = resp.json()
    assert body["unread"] == 2
    assert len(body["items"]) == 2

    nid = body["items"][0]["id"]
    assert client.post(f"/api/notifications/{nid}/read").status_code == 200
    assert client.get("/api/notifications").json()["unread"] == 1

    assert client.post("/api/notifications/read-all").status_code == 200
    assert client.get("/api/notifications").json()["unread"] == 0


def test_notifications_org_isolation(client, db_session, test_org):
    from models.organization import Organization
    from services.notifications import notify

    db_session.add(Organization(id="org-notif-other", name="Autre"))
    db_session.flush()
    notify(db_session, "org-notif-other", "memoire_ready", titre="Secret", corps="x")
    db_session.commit()

    body = client.get("/api/notifications").json()
    assert body["unread"] == 0
    assert all(n["titre"] != "Secret" for n in body["items"])


# ─── La page où elle mène ─────────────────────────────────────────────────────

def test_chaque_notification_mene_a_sa_page(client, db_session, test_org):
    from services.notifications import notify

    db_session.add_all([Project(id="vivant", organization_id=test_org.id, name="A"),
                        Project(id="corbeille", organization_id=test_org.id, name="B", deleted_at=datetime(2026, 3, 1))])
    db_session.commit()
    for type_, pid in (("analysis_ready", "vivant"), ("memoire_ready", "vivant"), ("deadline_j1", "vivant"),
                       ("relance_30j", "vivant"), ("doc_expiring", None), ("export_donnees", None),
                       ("analysis_stopped", "vivant"), ("memoire_stopped", "vivant"),
                       ("memoire_ready", None), ("deadline_j3", "corbeille")):
        notify(db_session, test_org.id, type_, titre=f"{type_} {pid}", project_id=pid)
    db_session.commit()
    items = client.get("/api/notifications").json()["items"]
    assert {i["titre"]: i["lien"] for i in items} == {
        "analysis_ready vivant": "/projects/vivant/analysis", "memoire_ready vivant": "/projects/vivant/memoire",
        "analysis_stopped vivant": "/projects/vivant/analysis", "memoire_stopped vivant": "/projects/vivant/memoire",
        "deadline_j1 vivant": "/projects/vivant", "relance_30j vivant": "/projects/vivant",
        "doc_expiring None": "/vault", "export_donnees None": "/settings",
        "memoire_ready None": None,                          # émise avant la migration 0041
        "deadline_j3 corbeille": None}
