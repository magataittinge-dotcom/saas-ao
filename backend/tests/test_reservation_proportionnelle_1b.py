"""Tranche 1b — la réservation de budget d'une analyse est proportionnelle à son volume.

`exiger_budget_ia` réserve le forfait (3 €) avant le corps de la route ; `trigger_analysis` porte ensuite cette
réservation à `max(forfait, appels pondérés × BUDGET_IA_COUT_APPEL_ANALYSE_EUR)` (`budget_ia.ajuster_reservation`),
sous le même verrou, AVANT le créneau et toute consommation d'unité.

Prouvé ici :
1. petit dossier : la réservation reste au forfait ; gros dossier (80 appels) : 8 € vivants pendant le run, puis plus
   aucune réservation (réglée par le coût réel) ;
2. à 55 € dépensés : le forfait passe, l'ajustement à 8 € → 429, aucune unité, statut inchangé, aucune réservation
   vivante, aucun appel ;
3. filet coupé (0) : aucun refus ; coût par appel réglable ;
4. la fonction ne baisse jamais une réservation et ignore une référence absente.
Aucun appel réel (faux client du SDK)."""
import threading
from datetime import date, datetime

import pytest
from services.ai import modeles
from fastapi import HTTPException

from models.depot_entreprise import CoutIA
from models.project import Project, ProjectDocument
from models.quota_consumption import QuotaConsumption
from services import budget_ia, couts_ia
from services.ai import dce_analyzer
from tests.test_couts_ia_c03_client_simule import FauxClient, _attendre, _projet, client_simule  # noqa: F401

MSG = "Plafond du jour atteint. Il se remet à zéro demain."


@pytest.fixture(autouse=True)
def _plafonds_communs_coupes(monkeypatch):
    """Budget PAR organisation (organisation de test gratuite, plus de 30 € dépensés) : plafonds communs de la plateforme
    et des essais (audit 1d, 2d) coupés ici, testés dans test_plafonds_plateforme_essais_1d_2d.py."""
    monkeypatch.setenv("BUDGET_IA_PLATEFORME_JOUR_EUR", "0")
    monkeypatch.setenv("BUDGET_IA_ESSAIS_JOUR_EUR", "0")


@pytest.fixture(autouse=True)
def _reglages_par_defaut(monkeypatch):
    for nom in ("ANALYSE_TRANCHES_PAR_UNITE", "ANALYSE_COEF_RELECTURE", "ANALYSE_APPELS_MAX_PAR_LANCEMENT",
                "BUDGET_IA_COUT_APPEL_ANALYSE_EUR", "BUDGET_IA_FORFAIT_ANALYSE_EUR", "BUDGET_IA_JOUR_EUR"):
        monkeypatch.delenv(nom, raising=False)


def _reservations(db, org_id):
    db.expire_all()
    return db.query(CoutIA).filter(CoutIA.organization_id == org_id, CoutIA.usage == "reservation").all()


def _depense(db, org_id, eur):
    db.add(CoutIA(organization_id=org_id, usage="import_memoire", modele=modeles.modele_pour("MODELE_ANALYSE_FIN"),
                  cout_usd=eur, cout_eur=eur))
    db.commit()


def _projet_a_appels(db, org_id, pid, par_passe):
    """Un lot ; le faux découpage rend `par_passe` tranches par texte : passe 1 + lot = 2 × par_passe appels."""
    db.add(Project(id=pid, organization_id=org_id, name="X", deadline=date.today(),
                   lots_detectes=[{"id": "lot1", "nom": "Lot 01"}]))
    db.add(ProjectDocument(project_id=pid, type="rc", file_url="x", file_name="rc.pdf",
                           extracted_text="Règlement inventé pour le test. " * 40))
    db.add(ProjectDocument(project_id=pid, type="cctp", file_url="x", file_name="cctp lot 01.pdf",
                           extracted_text="CCTP inventé du lot 1. " * 40, related_lots=["1"]))
    db.commit()


def _decoupe(monkeypatch, n):
    monkeypatch.setattr(dce_analyzer, "_build_call_texts", lambda t: [f"{t} [{i}]" for i in range(n)])


def _lancer(client, pid, cout=None):
    corps = {"lots": ["lot1"]}
    if cout is not None:
        corps["cout_confirme"] = cout
    return client.post(f"/api/projects/{pid}/analyze", json=corps)


def _lignes_unites(db, org_id):
    db.expire_all()
    return db.query(QuotaConsumption).filter(QuotaConsumption.organization_id == org_id).all()


def _statut(db, pid):
    db.expire_all()
    return db.get(Project, pid).processing_status


def _bloquer_premier_appel(faux):
    """Le premier appel au modèle attend : la réservation du run reste observable. Rend (arrivee, feu)."""
    arrivee, feu = threading.Event(), threading.Event()
    vrai = faux._stream

    def stream(**params):
        arrivee.set()
        feu.wait(30)
        return vrai(**params)
    faux.messages.stream = stream
    return arrivee, feu


# ── 1. Le lancement ─────────────────────────────────────────────────────────────────────────────

def test_petit_dossier_la_reservation_reste_au_forfait(client, db_session, test_org, client_simule):
    _projet(db_session, test_org.id, "p-petit")        # 9 appels : 0,9 € < 3 €
    arrivee, feu = _bloquer_premier_appel(client_simule)
    try:
        assert client.post("/api/projects/p-petit/analyze", json={"lots": ["lot1", "lot2"]}).status_code == 200
        assert arrivee.wait(30)
        assert [r.cout_eur for r in _reservations(db_session, test_org.id)] == [3.0]
    finally:
        feu.set()
        _attendre()


def test_gros_dossier_reservation_de_8_euros_pendant_le_run_puis_reglee(client, db_session, test_org, client_simule,
                                                                         monkeypatch):
    _decoupe(monkeypatch, 40)                         # passe 1 : 40 appels + lot 1 : 40 appels = 80 pondérés
    _projet_a_appels(db_session, test_org.id, "p-gros", 40)
    est = client.post("/api/projects/p-gros/analyze/estimation", json={"lots": ["lot1"]}).json()
    assert est["appels"] == 80
    arrivee, feu = _bloquer_premier_appel(client_simule)
    try:
        r = _lancer(client, "p-gros", cout=est["unites"])
        assert r.status_code == 200, r.text
        assert arrivee.wait(30)
        vivantes = _reservations(db_session, test_org.id)
        assert len(vivantes) == 1 and vivantes[0].cout_eur == pytest.approx(8.0)
        assert vivantes[0].reference.startswith("analyse:p-gros:")
    finally:
        feu.set()
        _attendre()
    assert _reservations(db_session, test_org.id) == []          # réglée par le coût réel, comme aujourd'hui


def test_cout_par_appel_reglable(client, db_session, test_org, client_simule, monkeypatch):
    monkeypatch.setenv("BUDGET_IA_COUT_APPEL_ANALYSE_EUR", "0.2")
    _decoupe(monkeypatch, 40)
    _projet_a_appels(db_session, test_org.id, "p-reglage", 40)
    est = client.post("/api/projects/p-reglage/analyze/estimation", json={"lots": ["lot1"]}).json()
    arrivee, feu = _bloquer_premier_appel(client_simule)
    try:
        assert _lancer(client, "p-reglage", cout=est["unites"]).status_code == 200
        assert arrivee.wait(30)
        assert [r.cout_eur for r in _reservations(db_session, test_org.id)] == [pytest.approx(16.0)]
    finally:
        feu.set()
        _attendre()


# ── 2. Le refus ─────────────────────────────────────────────────────────────────────────────────

def test_a_55_euros_le_forfait_passe_mais_l_ajustement_a_8_euros_refuse(client, db_session, test_org, client_simule,
                                                                          monkeypatch):
    _decoupe(monkeypatch, 40)
    _projet_a_appels(db_session, test_org.id, "p-refus", 40)
    est = client.post("/api/projects/p-refus/analyze/estimation", json={"lots": ["lot1"]}).json()
    _depense(db_session, test_org.id, 55.0)
    r = _lancer(client, "p-refus", cout=est["unites"])
    assert r.status_code == 429 and r.json()["detail"] == MSG
    assert _lignes_unites(db_session, test_org.id) == []
    assert _statut(db_session, "p-refus") is None
    assert _reservations(db_session, test_org.id) == []          # rendue par le mécanisme des routes refusées
    assert client_simule.appels == []


def test_a_55_euros_un_petit_dossier_passe_encore(client, db_session, test_org, client_simule):
    _depense(db_session, test_org.id, 55.0)
    _projet(db_session, test_org.id, "p-petit55")
    assert client.post("/api/projects/p-petit55/analyze", json={"lots": ["lot1", "lot2"]}).status_code == 200
    _attendre()


def test_filet_coupe_aucun_refus_aucune_reservation(client, db_session, test_org, client_simule, monkeypatch):
    monkeypatch.setenv("BUDGET_IA_JOUR_EUR", "0")
    _decoupe(monkeypatch, 40)
    _projet_a_appels(db_session, test_org.id, "p-coupe", 40)
    est = client.post("/api/projects/p-coupe/analyze/estimation", json={"lots": ["lot1"]}).json()
    _depense(db_session, test_org.id, 500.0)
    assert _lancer(client, "p-coupe", cout=est["unites"]).status_code == 200
    _attendre()
    assert _reservations(db_session, test_org.id) == []


# ── 3. La fonction ──────────────────────────────────────────────────────────────────────────────

def _poser(db, org_id, ref, eur):
    db.add(CoutIA(organization_id=org_id, usage="reservation", modele="analyse", cout_usd=0.0, cout_eur=eur,
                  reference=ref))
    db.commit()


def test_ajuster_monte_la_reservation(db_session, test_org):
    _poser(db_session, test_org.id, "analyse:p:a", 3.0)
    budget_ia.ajuster_reservation(db_session, test_org.id, "analyse:p:a", 8.0)
    assert [r.cout_eur for r in _reservations(db_session, test_org.id)] == [8.0]


def test_ajuster_ne_baisse_jamais(db_session, test_org):
    _poser(db_session, test_org.id, "analyse:p:a", 3.0)
    budget_ia.ajuster_reservation(db_session, test_org.id, "analyse:p:a", 1.0)
    budget_ia.ajuster_reservation(db_session, test_org.id, "analyse:p:a", 3.0)
    assert [r.cout_eur for r in _reservations(db_session, test_org.id)] == [3.0]


def test_ajuster_ignore_une_reference_absente(db_session, test_org):
    budget_ia.ajuster_reservation(db_session, test_org.id, None, 8.0)
    budget_ia.ajuster_reservation(db_session, test_org.id, "analyse:inconnue:x", 8.0)
    assert _reservations(db_session, test_org.id) == []


def test_ajuster_refuse_en_429_et_laisse_la_reservation_inchangee(db_session, test_org):
    _depense(db_session, test_org.id, 55.0)
    _poser(db_session, test_org.id, "analyse:p:a", 3.0)
    with pytest.raises(HTTPException) as e:
        budget_ia.ajuster_reservation(db_session, test_org.id, "analyse:p:a", 8.0)
    assert e.value.status_code == 429 and e.value.detail == MSG
    assert [r.cout_eur for r in _reservations(db_session, test_org.id)] == [3.0]


def test_ajuster_compte_la_reservation_une_seule_fois(db_session, test_org):
    """52 € dépensés + 3 € réservés = 55 ; porter à 8 € fait 60 (52 + 8) : pas au-delà du budget, donc accepté."""
    _depense(db_session, test_org.id, 52.0)
    _poser(db_session, test_org.id, "analyse:p:a", 3.0)
    budget_ia.ajuster_reservation(db_session, test_org.id, "analyse:p:a", 8.0)
    assert [r.cout_eur for r in _reservations(db_session, test_org.id)] == [8.0]


def test_ajuster_filet_coupe_ne_fait_rien(db_session, test_org, monkeypatch):
    monkeypatch.setenv("BUDGET_IA_JOUR_EUR", "0")
    _poser(db_session, test_org.id, "analyse:p:a", 3.0)
    budget_ia.ajuster_reservation(db_session, test_org.id, "analyse:p:a", 800.0)
    assert [r.cout_eur for r in _reservations(db_session, test_org.id)] == [3.0]


def test_cout_par_appel_defaut_et_reglage(monkeypatch):
    assert budget_ia.cout_appel_analyse() == pytest.approx(0.10)
    monkeypatch.setenv("BUDGET_IA_COUT_APPEL_ANALYSE_EUR", "0.25")
    assert budget_ia.cout_appel_analyse() == pytest.approx(0.25)
