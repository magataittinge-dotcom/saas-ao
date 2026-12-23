"""Durées de conservation à l'âge (politique de confidentialité, § 4) : journal d'audit, notifications, registre des AO
offerts, images d'aperçu. Avant : « Audit log : 24 mois » était annoncé aux clients, et rien ne l'effaçait jamais."""
from __future__ import annotations

import os
import time
from datetime import datetime, timedelta

import pytest
from sqlalchemy.orm import sessionmaker

from models.audit_log import AuditLog
from models.essai_consomme import EssaiConsomme
from models.notification import Notification
from models.organization import Organization
from models.project import Project
from services import durees_conservation as durees
from services import notifications
from tests.test_purge_ao_audit_9 import moteur  # noqa: F401 — SQLite puis PostgreSQL, clés contrôlées

MAINTENANT = datetime(2028, 12, 22, 12, 0, 0)
ORG = "org-durees"


@pytest.fixture
def db(moteur):  # noqa: F811
    session = sessionmaker(bind=moteur)()
    session.add(Organization(id=ORG, name="Entreprise d'essai"))
    session.commit()
    try:
        yield session
    finally:
        session.close()


def _semer(db, ages):
    """Une ligne de chaque sorte par âge (en jours) ; l'âge sert d'identifiant."""
    for age in ages:
        quand = MAINTENANT - timedelta(days=age)
        db.add_all([AuditLog(id=f"a{age}", organization_id=ORG, action="login", created_at=quand),
                    Notification(id=f"n{age}", organization_id=ORG, type="memoire_ready", titre="Prêt", created_at=quand),
                    EssaiConsomme(empreinte=f"e{age}", consomme_le=quand)])
    db.commit()


def _restent(db):
    db.expire_all()
    return ({int(x.id[1:]) for x in db.query(AuditLog)}, {int(x.id[1:]) for x in db.query(Notification)},
            {int(x.empreinte[1:]) for x in db.query(EssaiConsomme)})


def test_chaque_sorte_de_ligne_part_a_son_age_et_pas_avant(db):
    ages = {0, 364, 365, 366, 729, 730, 731, 1094, 1095, 1096}
    _semer(db, ages)
    bilan = durees.appliquer(db, MAINTENANT)
    audit, notifs, essais = _restent(db)
    assert audit == {a for a in ages if a <= 730}                 # 24 mois
    assert notifs == {a for a in ages if a <= 365}                # 12 mois
    assert essais == {a for a in ages if a <= 1095}               # 3 ans
    assert bilan == {"journal_d_audit": 4, "notifications": 7, "registre_des_essais": 1}
    assert durees.appliquer(db, MAINTENANT) == {"journal_d_audit": 0, "notifications": 0, "registre_des_essais": 0}


def test_les_durees_annoncees_en_mois_ne_sont_jamais_depassees():
    """24 mois font 730 ou 731 jours, 12 mois 365 ou 366, 3 ans 1095 ou 1096 : on tient le plus court."""
    assert [r.duree.days for r in durees.REGLES] == [24 * 365 // 12, 365, 3 * 365]
    assert durees.APERCUS_JOURS == 30


def test_un_grand_nombre_de_lignes_part_par_lots_valides_un_a_un(db, moteur):  # noqa: F811
    """Le journal peut compter des millions de lignes : un refus au troisième lot garde les deux premiers."""
    db.add_all([AuditLog(id=f"v{i}", organization_id=ORG, action="login", created_at=MAINTENANT - timedelta(days=800))
                for i in range(25)])
    db.commit()
    vrai, vus = db.commit, []

    def commit():
        vrai()
        with sessionmaker(bind=moteur)() as autre:
            vus.append(autre.query(AuditLog).count())
        if len(vus) == 2:
            raise RuntimeError("la base refuse")
    db.commit = commit
    with pytest.raises(RuntimeError):
        durees.effacer(db, durees.REGLES[0], MAINTENANT, par_lot=10)
    db.commit = vrai
    assert vus == [15, 5]
    assert durees.effacer(db, durees.REGLES[0], MAINTENANT, par_lot=10) == 5
    db.add_all([AuditLog(id=f"w{i}", organization_id=ORG, action="login", created_at=MAINTENANT - timedelta(days=800))
                for i in range(20)])
    db.commit()
    assert durees.effacer(db, durees.REGLES[0], MAINTENANT, par_lot=10) == 20      # multiple exact du lot


def test_une_relance_ne_repart_jamais_tant_que_l_ao_existe(db, monkeypatch):
    """« Déposé il y a 30 jours, avez-vous eu un retour ? » ne part qu'une fois, et c'est sa ligne qui le retient."""
    envoyes = []
    monkeypatch.setattr(notifications, "_smtp_configured", lambda: False)
    deux_ans = datetime.utcnow() - timedelta(days=730)
    db.add_all([Project(id="ao", organization_id=ORG, name="AO déposé", status="soumis", updated_at=deux_ans),
                Project(id="corbeille", organization_id=ORG, name="AO", status="soumis", updated_at=deux_ans,
                        deleted_at=datetime.utcnow())])
    db.commit()
    assert notifications.run_daily_scan(db) == 1
    db.add_all([Notification(id="purge", organization_id=ORG, type="relance_30j", titre="x",
                             dedup_key="relance_30j:ao-deja-purge"),
                Notification(id="poubelle", organization_id=ORG, type="relance_30j", titre="x",
                             dedup_key="relance_30j:corbeille"),
                Notification(id="autre", organization_id=ORG, type="deadline_j3", titre="x", dedup_key="deadline_j3:ao")])
    db.query(Notification).update({"created_at": deux_ans})
    db.commit()
    assert durees.appliquer(db)["notifications"] == 2
    assert {n.dedup_key for n in db.query(Notification)} == {"relance_30j:ao", "relance_30j:corbeille"}
    assert notifications.run_daily_scan(db) == 0 and envoyes == []


# ─── Les images d'aperçu ──────────────────────────────────────────────────────

def test_une_image_que_personne_n_a_revue_est_effacee(tmp_path, monkeypatch):
    from services import cache_apercus, fiches_rendu
    dce = cache_apercus.CacheApercus(tmp_path / "dce", 10_000)
    fiches = cache_apercus.CacheApercus(tmp_path / "fiches", 10_000)
    monkeypatch.setattr(cache_apercus, "_defaut", dce)
    monkeypatch.setattr(fiches_rendu, "_cache", fiches)
    jour = 86_400
    for cache in (dce, fiches):
        for cle, age in (("aa1", 31), ("aa2", 29), ("bb1", 400), ("bb2", 0)):
            cache.ecrire(cle, b"image")
            os.utime(cache._chemin(cle), (time.time() - age * jour,) * 2)
    os.utime(dce._chemin("bb1"), (time.time() - 40 * jour,) * 2)
    assert dce.lire("bb1") == b"image"                            # relue : elle reste
    assert durees.oublier_les_apercus() == 3
    assert [dce.existe(c) for c in ("aa1", "aa2", "bb1", "bb2")] == [False, True, True, True]
    assert [fiches.existe(c) for c in ("aa1", "aa2", "bb1", "bb2")] == [False, True, False, True]
    assert dce.ecrire("cc1", b"x") and dce._total == 16           # le total repart juste


def test_l_oubli_ne_touche_a_rien_d_autre_et_survit_a_un_refus(tmp_path, monkeypatch):
    from services import cache_apercus
    cache = cache_apercus.CacheApercus(tmp_path / "c", 10_000)
    for cle in ("aa1", "aa2"):
        cache.ecrire(cle, b"image")
    intrus = tmp_path / "c" / "aa" / "note.txt"
    intrus.write_text("autre chose")
    for chemin in (cache._chemin("aa1"), cache._chemin("aa2"), intrus):
        os.utime(chemin, (0, 0))
    vrai = os.unlink

    def refus(chemin, *a, **k):
        if str(chemin).endswith("aa1.webp"):
            raise PermissionError(13, "refus")
        return vrai(chemin, *a, **k)
    monkeypatch.setattr(os, "unlink", refus)
    assert cache.oublier(30) == 1
    assert cache.existe("aa1") and not cache.existe("aa2") and intrus.exists()
    assert cache_apercus.CacheApercus(tmp_path / "absent", 10).oublier(30) == 0


# ─── Le passage quotidien ─────────────────────────────────────────────────────

def test_un_echec_n_empeche_pas_les_durees_suivantes(db_session, test_org, tmp_path, monkeypatch, caplog):
    from services import cache_apercus, fiches_rendu, purge_ao, purge_corbeille
    from tasks import celery_app
    monkeypatch.setattr(purge_ao, "_racine_uploads", lambda: tmp_path)
    monkeypatch.setattr(cache_apercus, "_defaut", cache_apercus.CacheApercus(tmp_path / "dce", 10_000))
    monkeypatch.setattr(fiches_rendu, "_cache", cache_apercus.CacheApercus(tmp_path / "fiches", 10_000))
    db_session.add(AuditLog(id="vieille", organization_id=test_org.id, action="login",
                            created_at=datetime.utcnow() - timedelta(days=731)))
    db_session.commit()

    def refus(db):
        raise RuntimeError("SELECT secret FROM documents")
    monkeypatch.setattr(purge_corbeille, "purger_corbeille", refus)
    resultats = celery_app.tasks["tasks.conservation.appliquer_les_durees"]()
    assert resultats["corbeille"] is None and resultats["apercus"] == 0
    assert resultats["lignes_anciennes"]["journal_d_audit"] == 1
    assert "« corbeille » en échec (RuntimeError" in caplog.text and "secret" not in caplog.text
    db_session.expire_all()
    assert db_session.get(AuditLog, "vieille") is None
