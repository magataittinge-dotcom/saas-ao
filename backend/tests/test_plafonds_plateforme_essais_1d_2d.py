"""Tranches 1d et 2d de l'audit (points 1 et 13) — plafonds quotidiens de la plateforme et des essais gratuits.

1d : la dépense d'IA de TOUTES les organisations sur 24 h glissantes (réel + réservations vivantes) contre
BUDGET_IA_PLATEFORME_JOUR_EUR (150 € ; 0 coupe). Au-delà, plus aucun appel ne part, pour personne.
2d : la même somme restreinte aux organisations en offre gratuite contre BUDGET_IA_ESSAIS_JOUR_EUR (30 € ; 0 coupe).
Au-delà, un compte gratuit est refusé, un compte payant passe. Alerte au journal dans les deux cas, sans donnée perso.
"""
from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException

from models.depot_entreprise import CoutIA
from models.organization import Organization
from services import budget_ia


@pytest.fixture(autouse=True)
def _defauts(monkeypatch):
    for nom in ("BUDGET_IA_JOUR_EUR", "BUDGET_IA_PLATEFORME_JOUR_EUR", "BUDGET_IA_ESSAIS_JOUR_EUR"):
        monkeypatch.delenv(nom, raising=False)


def _org(db, oid, plan):
    db.add(Organization(id=oid, name="", plan=plan))
    db.commit()


def _depense(db, oid, eur, il_y_a=timedelta(hours=1), usage="analyse"):
    db.add(CoutIA(organization_id=oid, usage=usage, modele="m", cout_usd=0.0, cout_eur=eur,
                  created_at=datetime.utcnow() - il_y_a))
    db.commit()


def test_defauts():
    assert budget_ia.budget_plateforme_jour_eur() == 150.0
    assert budget_ia.budget_essais_jour_eur() == 30.0


def test_plateforme_deux_organisations_au_plafond_la_troisieme_refusee(db_session, caplog):
    for oid in ("o1", "o2", "o3"):
        _org(db_session, oid, "pro")
    _depense(db_session, "o1", 55.0)
    _depense(db_session, "o2", 55.0)
    budget_ia.verifier(db_session, "o3")                     # 110 € < 150 € : passe
    _depense(db_session, "o1", 20.0)
    _depense(db_session, "o2", 20.0)                         # 150 € atteints
    with caplog.at_level("WARNING", logger="services.budget_ia"):
        with pytest.raises(HTTPException) as e:
            budget_ia.verifier(db_session, "o3")
    assert e.value.status_code == 429 and e.value.detail == budget_ia.MSG_PLATEFORME
    assert any("plateforme" in r.getMessage().lower() for r in caplog.records)
    assert budget_ia.depasse(db_session, "o3")               # les lectures différées sont reportées aussi


def test_plateforme_compte_les_reservations_vivantes_pas_les_vieilles(db_session):
    _org(db_session, "o1", "pro")
    _org(db_session, "o2", "pro")
    _depense(db_session, "o1", 100.0, il_y_a=timedelta(hours=25))          # hors fenêtre
    _depense(db_session, "o1", 149.0, il_y_a=timedelta(hours=3), usage=budget_ia.USAGE_RESERVATION)  # expirée
    budget_ia.verifier(db_session, "o2")
    _depense(db_session, "o1", 150.0, il_y_a=timedelta(minutes=5), usage=budget_ia.USAGE_RESERVATION)
    with pytest.raises(HTTPException):
        budget_ia.verifier(db_session, "o2")


def test_plateforme_zero_coupe(db_session, monkeypatch):
    monkeypatch.setenv("BUDGET_IA_PLATEFORME_JOUR_EUR", "0")
    monkeypatch.setenv("BUDGET_IA_JOUR_EUR", "0")
    _org(db_session, "o1", "pro")
    _depense(db_session, "o1", 1000.0)
    budget_ia.verifier(db_session, "o1")


def test_essais_au_plafond_un_gratuit_refuse_un_payant_passe(db_session, caplog):
    for oid, plan in (("g1", "free"), ("g2", "free"), ("g3", "free"), ("p1", "pro")):
        _org(db_session, oid, plan)
    _depense(db_session, "g1", 15.0)
    _depense(db_session, "g2", 14.0)
    budget_ia.verifier(db_session, "g3")                     # 29 € < 30 €
    _depense(db_session, "g2", 1.0)                          # 30 € atteints
    with caplog.at_level("WARNING", logger="services.budget_ia"):
        with pytest.raises(HTTPException) as e:
            budget_ia.verifier(db_session, "g3")
    assert e.value.status_code == 429 and e.value.detail == budget_ia.MSG_ESSAIS
    assert any("essais" in r.getMessage().lower() for r in caplog.records)
    budget_ia.verifier(db_session, "p1")                     # payant : pas concerné


def test_la_depense_des_payants_ne_compte_pas_dans_les_essais(db_session):
    _org(db_session, "p1", "pro")
    _org(db_session, "g1", "free")
    _depense(db_session, "p1", 59.0)
    budget_ia.verifier(db_session, "g1")


def test_essais_zero_coupe(db_session, monkeypatch):
    monkeypatch.setenv("BUDGET_IA_ESSAIS_JOUR_EUR", "0")
    _org(db_session, "g1", "free")
    _org(db_session, "g2", "free")
    _depense(db_session, "g1", 50.0)
    budget_ia.verifier(db_session, "g2")


def test_ajuster_reservation_respecte_le_plafond_plateforme(db_session):
    _org(db_session, "o1", "pro")
    _org(db_session, "o2", "pro")
    _depense(db_session, "o1", 59.0)
    _depense(db_session, "o1", 59.0, il_y_a=timedelta(hours=2))
    budget_ia.reserver(db_session, "o2", "analyse", "analyse:p:1")           # 118 + 3 = 121 €
    with pytest.raises(HTTPException) as e:
        budget_ia.ajuster_reservation(db_session, "o2", "analyse:p:1", 40.0)  # 118 + 40 = 158 € > 150 €
    assert e.value.detail == budget_ia.MSG_PLATEFORME
    budget_ia.ajuster_reservation(db_session, "o2", "analyse:p:1", 30.0)      # 148 € : accepté


def test_messages_sobres():
    for msg in (budget_ia.MSG_PLATEFORME, budget_ia.MSG_ESSAIS):
        assert "!" not in msg and not any(m in msg.lower() for m in ("manquant", "incomplet", "absent",
                                                                       "autres entreprises"))
