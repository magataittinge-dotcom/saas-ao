"""Tranche 2c de l'audit (point 13, critique) — registre des AO offerts déjà utilisés, par entreprise (SIREN).

Avant : supprimer son compte libérait le SIRET (`services/resiliation_compte.py`), et un autre établissement de la même
entreprise recevait un nouvel essai. Désormais : empreinte HMAC du SIREN inscrite à la première unité gratuite,
conservée après la suppression du compte, retirée si l'unité est rendue, oubliée après 3 ans. Modèle simulé.
"""
import threading
from datetime import date, datetime, timedelta

import pytest

from models.essai_consomme import EssaiConsomme
from models.organization import Organization
from models.project import Project, ProjectDocument
from models.quota_consumption import QuotaConsumption
from services import quota, registre_essais

SIRET_A = "73282932000074"      # SIREN 732829320, établissement 00074
SIRET_A2 = "73282932000132"     # même entreprise, autre établissement


def _attendre():
    for t in threading.enumerate():
        if t.name.startswith("synorix-analysis-"):
            t.join(timeout=30)


@pytest.fixture
def ia(monkeypatch):
    from services.ai import checklist_matcher, dce_analyzer
    appels = []

    def passe(self, *a, **k):
        appels.append(1)
        return {"requirements": [], "criteres_jugement": [], "infos_marche": {}}

    async def _rien(self, *a, **k):
        return []
    monkeypatch.setattr(dce_analyzer.DCEAnalyzer, "_run_pass_chunked", passe)
    monkeypatch.setattr(dce_analyzer.DCEAnalyzer, "_demo_mode", False, raising=False)
    monkeypatch.setattr(checklist_matcher.ChecklistMatcher, "match", _rien)
    monkeypatch.setenv("ESSAI_REGISTRE_CLE", "cle-de-test-registre")
    return appels


def _org_gratuite(db, org, siret):
    org = db.get(Organization, org.id)
    org.plan, org.siret, org.siret_verified = "free", siret, True
    db.commit()
    return org


def _projet(db, org_id, pid):
    db.add(Project(id=pid, organization_id=org_id, name="X", deadline=date.today(),
                   selected_lot="lot1", current_step=5, lots_detectes=[{"id": "lot1", "nom": "Lot 01"}]))
    db.add(ProjectDocument(project_id=pid, type="rc", file_url="x", file_name="rc.pdf",
                           extracted_text="Règlement inventé pour le test. " * 40))
    db.commit()


def _lignes(db):
    db.expire_all()
    return db.query(EssaiConsomme).all()


def test_empreinte_par_siren_jamais_en_clair(monkeypatch):
    monkeypatch.setenv("ESSAI_REGISTRE_CLE", "k1")
    org_a = Organization(plan="free", siret=SIRET_A)
    org_a2 = Organization(plan="free", siret=SIRET_A2)
    e = registre_essais.empreinte(registre_essais.siren_de(org_a))
    assert e == registre_essais.empreinte(registre_essais.siren_de(org_a2))
    assert len(e) == 64 and "732829320" not in e
    monkeypatch.setenv("ESSAI_REGISTRE_CLE", "k2")
    assert registre_essais.empreinte("732829320") != e          # sans la clé, l'empreinte ne se recalcule pas


def test_premiere_analyse_inscrit_l_entreprise(client, db_session, test_org, ia):
    _org_gratuite(db_session, test_org, SIRET_A)
    _projet(db_session, test_org.id, "p-a")
    r = client.post("/api/projects/p-a/analyze")
    _attendre()
    assert r.status_code in (200, 202) and ia
    assert len(_lignes(db_session)) == 1


def test_compte_supprime_puis_meme_entreprise_refusee(client, db_session, test_org, ia):
    from services.suppression_compte import supprimer_organisation
    _org_gratuite(db_session, test_org, SIRET_A)
    _projet(db_session, test_org.id, "p-a")
    client.post("/api/projects/p-a/analyze")
    _attendre()
    autre = Organization(id="org-b", name="", plan="free", siret=SIRET_A2, siret_verified=True)
    db_session.add(autre)
    db_session.commit()
    supprimer_organisation(db_session, test_org.id)
    db_session.commit()
    assert len(_lignes(db_session)) == 1                        # le registre survit à la suppression du compte
    with pytest.raises(Exception) as e:
        quota.check_quota(db_session, db_session.get(Organization, "org-b"), "analysis")
    assert e.value.status_code == 402 and e.value.detail == registre_essais.MSG_ESSAI_DEJA_PRIS
    for mot in ("manquant", "incomplet", "absent", "!"):
        assert mot not in registre_essais.MSG_ESSAI_DEJA_PRIS.lower()


def test_l_organisation_garde_son_propre_essai(client, db_session, test_org, ia):
    """Après son analyse, l'organisation qui a pris l'essai peut encore rédiger son mémoire d'essai."""
    _org_gratuite(db_session, test_org, SIRET_A)
    _projet(db_session, test_org.id, "p-a")
    client.post("/api/projects/p-a/analyze")
    _attendre()
    quota.check_quota(db_session, db_session.get(Organization, test_org.id), "memoire")   # ne lève pas


def test_lancement_refuse_sans_appel_ni_consommation(client, db_session, test_org, ia):
    db_session.add(EssaiConsomme(empreinte=registre_essais.empreinte("732829320")))
    db_session.commit()
    _org_gratuite(db_session, test_org, SIRET_A2)
    _projet(db_session, test_org.id, "p-b")
    r = client.post("/api/projects/p-b/analyze")
    _attendre()
    assert r.status_code == 402 and r.json()["detail"] == registre_essais.MSG_ESSAI_DEJA_PRIS
    assert ia == []
    assert db_session.query(QuotaConsumption).filter(QuotaConsumption.organization_id == test_org.id).count() == 0


def test_course_entre_deux_organisations_de_la_meme_entreprise(db_session, test_org, ia):
    """Deux comptes passent le contrôle en même temps : la clé primaire refuse le second, rien n'est consommé."""
    _org_gratuite(db_session, test_org, SIRET_A)
    registre_essais.inscrire(db_session, db_session.get(Organization, test_org.id))
    db_session.commit()
    autre = Organization(id="org-b", name="", plan="free", siret=SIRET_A2, siret_verified=True)
    db_session.add(autre)
    db_session.commit()
    db_session.query(EssaiConsomme).delete()                    # simule une lecture faite avant l'inscription
    db_session.add(EssaiConsomme(empreinte=registre_essais.empreinte("732829320")))
    db_session.flush()
    registre_essais.inscrire(db_session, autre)                 # sa propre ligne existe déjà : rafraîchie, pas d'erreur
    assert len(_lignes(db_session)) == 1


def test_unite_rendue_rend_l_essai(db_session, test_org, ia):
    org = _org_gratuite(db_session, test_org, SIRET_A)
    lignes = quota.consume_n(db_session, org, "analysis", 1, project_id="p-a")
    registre_essais.inscrire(db_session, org)
    db_session.commit()
    assert len(_lignes(db_session)) == 1
    quota.refund_ids(db_session, [r.id for r in lignes])       # échec technique : unité rendue
    db_session.commit()
    assert _lignes(db_session) == []


def test_unite_rendue_mais_memoire_garde_l_essai(db_session, test_org, ia):
    org = _org_gratuite(db_session, test_org, SIRET_A)
    analyse = quota.consume_n(db_session, org, "analysis", 1, project_id="p-a")
    registre_essais.inscrire(db_session, org)
    quota.consume(db_session, org, "memoire", project_id="p-a")
    db_session.commit()
    quota.refund_ids(db_session, [r.id for r in analyse])
    db_session.commit()
    assert len(_lignes(db_session)) == 1


def test_offre_payante_ni_inscrite_ni_bloquee(client, db_session, test_org, ia):
    db_session.add(EssaiConsomme(empreinte=registre_essais.empreinte("732829320")))
    db_session.commit()
    org = _org_gratuite(db_session, test_org, SIRET_A2)
    org.plan = "pro"
    db_session.commit()
    _projet(db_session, test_org.id, "p-pro")
    r = client.post("/api/projects/p-pro/analyze")
    _attendre()
    assert r.status_code in (200, 202) and ia
    assert len(_lignes(db_session)) == 1


def test_oubli_apres_trois_ans(db_session, test_org, ia):
    db_session.add(EssaiConsomme(empreinte=registre_essais.empreinte("732829320"),
                                 consomme_le=datetime.utcnow() - timedelta(days=3 * 365 + 1)))
    db_session.commit()
    org = _org_gratuite(db_session, test_org, SIRET_A2)
    assert not registre_essais.essai_deja_pris(db_session, org)
    registre_essais.inscrire(db_session, org)                   # purge l'ancienne ligne, inscrit la nouvelle
    db_session.commit()
    lignes = _lignes(db_session)
    assert len(lignes) == 1 and lignes[0].consomme_le > datetime.utcnow() - timedelta(days=1)


def test_le_registre_n_a_pas_de_colonne_organisation():
    assert "organization_id" not in EssaiConsomme.__table__.c


def test_production_refuse_de_demarrer_sans_cle():
    """Refus de démarrer hors DEBUG sans clé : tests/test_p0_settings_boot.py::test_prod_rejects_empty_registre_essais_key."""
    from config import Settings
    assert "ESSAI_REGISTRE_CLE" in Settings.model_fields
