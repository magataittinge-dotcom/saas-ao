"""« Il reste N jours », « expirée », « ce mois-ci » : le jour compté est celui de Paris, pas celui du serveur (en UTC).

Vu en relisant le banc de bout en bout le 24/12/2026 à 0 h 30 : l'écran disait « Remise dans 39 jours » (navigateur) et « Il
reste 40 jours » (serveur) pour le même appel d'offres.
"""
import time
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

from models.document import Document
from models.notification import Notification
from models.project import Project
from services import heure_paris
from services.cache import org_cache

# Des jours passés : la vraie date ne peut plus tomber dessus et cacher une erreur.
MINUIT_ET_DEMI = datetime(2026, 3, 9, 23, 30, tzinfo=timezone.utc)        # le 10 mars à 0 h 30 à Paris
AOUT = datetime(2026, 7, 31, 22, 30, tzinfo=timezone.utc)                 # le 1er août à 0 h 30, heure d'été


@pytest.fixture(autouse=True)
def serveur_en_temps_universel(monkeypatch):
    """Comme en production ; la suite, elle, tourne à l'heure de Paris (conftest.py)."""
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.fixture
def a(monkeypatch):
    """Met la pendule du produit à un instant donné."""
    def regler(instant):
        class Pendule(datetime):
            @classmethod
            def now(cls, tz=None):
                return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)
        monkeypatch.setattr(heure_paris, "datetime", Pendule)
    return regler


def test_le_jour_et_le_debut_du_mois(a):
    a(MINUIT_ET_DEMI)
    assert heure_paris.aujourdhui() == date(2026, 3, 10)
    assert heure_paris.debut_du_mois() == datetime(2026, 2, 28, 23)       # écrit comme en base : UTC, sans fuseau
    a(AOUT)
    assert heure_paris.aujourdhui() == date(2026, 8, 1)
    assert heure_paris.debut_du_mois() == datetime(2026, 7, 31, 22)
    a(AOUT - timedelta(hours=1))
    assert heure_paris.aujourdhui() == date(2026, 7, 31)
    assert heure_paris.jour_a_paris(datetime(2026, 12, 23, 23, 30)) == date(2026, 12, 24)
    assert heure_paris.jour_a_paris(datetime(2026, 12, 23, 22, 30)) == date(2026, 12, 23)


def test_les_jours_feries():
    """Les mêmes que l'écran (`lib/joursOuvres.ts`)."""
    assert [heure_paris._paques(an) for an in (2024, 2026, 2027, 2038, 2100)] == [
        date(2024, 3, 31), date(2026, 4, 5), date(2027, 3, 28), date(2038, 4, 25), date(2100, 3, 28)]
    fermes = {j for i in range(365) if (j := date(2026, 1, 1) + timedelta(days=i)).weekday() < 5 and not heure_paris.ouvre(j)}
    assert fermes == {date(2026, m, j) for m, j in ((1, 1), (4, 6), (5, 1), (5, 8), (5, 14), (5, 25), (7, 14), (11, 11), (12, 25))}


def test_les_jours_qui_restent(a):
    from services.retroplanning import build_retroplanning
    from services.synorix_score import build_score
    a(MINUIT_ET_DEMI)
    champs = {"date_limite_remise": {"value": {"date": "2026-03-20"}}, "date_limite_questions": {"value": "2026-03-09"}}
    delai = next(c for c in build_score(None, [], [], [], champs, {})["composantes"] if c["id"] == "delai")
    assert delai["explication"].startswith("Il reste 10 jours")
    etapes = {e["id"]: e["passed"] for e in build_retroplanning(champs)}
    assert etapes["questions"] is True and etapes["depot_recommande"] is False


def test_une_attestation_finie_la_veille_ne_part_pas(a):
    from services.expiry_checker import compute_status
    from services.vault_classifier import compute_document_status, is_document_expired
    a(MINUIT_ET_DEMI)
    veille, jour = date(2026, 3, 9), date(2026, 3, 10)
    assert [is_document_expired(Document(type="decennale", expiry_date=d)) for d in (veille, jour)] == [True, False]
    assert [compute_document_status("decennale", d) for d in (veille, jour)] == ["expired", "expiring_soon"]
    assert [compute_status(d) for d in (veille, jour)] == ["expired", "expiring_soon"]


def test_l_alerte_de_remise_part_le_bon_jour(a, db_session, test_org):
    from services.notifications import run_daily_scan
    a(MINUIT_ET_DEMI)
    db_session.add_all([Project(id=f"p-{j}", organization_id=test_org.id, name=f"AO du {j}", status="en_cours",
                                deadline=date(2026, 3, j)) for j in (11, 13, 14)])
    db_session.commit()
    run_daily_scan(db_session)
    assert {(n.type, n.titre) for n in db_session.query(Notification)} == {
        ("deadline_j1", "AO AO du 11 — remise demain"), ("deadline_j3", "AO AO du 13 — remise dans 3 jours")}


def test_depose_ce_mois_ci(a, client, db_session, test_org):
    a(AOUT)
    for i, depose_at in enumerate((datetime(2026, 7, 31, 22, 10), datetime(2026, 7, 31, 21, 50))):   # 1er août 0 h 10 ; 31 juillet 23 h 50
        db_session.add(Project(id=f"p-mois{i}", organization_id=test_org.id, name="AO", status="soumis", depose_at=depose_at))
    db_session.commit()
    org_cache.invalidate(f"dashboard_stats:{test_org.id}")
    assert client.get("/api/dashboard/stats").json()["projects_soumis_ce_mois"] == 1
    org_cache.invalidate(f"dashboard_stats:{test_org.id}")


def test_le_dossier_telecharge_porte_le_jour_et_l_heure_de_paris(a, client, db_session, test_org):
    a(MINUIT_ET_DEMI)
    db_session.add(Project(id="p-zip-paris", organization_id=test_org.id, name="Ecole", status="en_cours", deadline=date(2026, 3, 20)))
    db_session.commit()
    r = client.get("/api/projects/p-zip-paris/export/zip")
    assert r.status_code == 200 and "_20260310_00h30.zip" in r.headers["content-disposition"]


def test_les_fichiers_exportes_portent_l_heure_de_paris():
    from services.export_donnees import _entree
    assert _entree("facture.pdf", instant=MINUIT_ET_DEMI.timestamp()).date_time == (2026, 3, 10, 0, 30, 0)
    assert _entree("ancien.pdf", instant=0).date_time == (1980, 1, 1, 0, 0, 0)


def test_le_quota_annonce_le_jour_de_paris(db_session, test_org, monkeypatch):
    """La période se renouvelle à 23 h 30 UTC : le lendemain à Paris."""
    from services import quota
    test_org.plan = "essentiel"
    monkeypatch.setattr(quota, "_used", lambda *_, **__: 5)
    monkeypatch.setattr(quota, "_next_reset", lambda *_, **__: datetime(2027, 1, 9, 23, 30))
    with pytest.raises(HTTPException) as refus:
        quota.check_quota(db_session, test_org, "analysis")
    assert "le 10/01/2027." in refus.value.detail
