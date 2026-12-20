"""Suite des tranches 1d et 2d — la dépense d'IA d'un compte supprimé continue de compter dans les plafonds du jour.

Trou trouvé à la relecture du 20/12 : un compte gratuit se supprime tout de suite (`services/resiliation_compte.py`), et
la suppression efface ses lignes `couts_ia` (`services/suppression_compte.py`, toute table qui porte
`organization_id`). Sa dépense sortait donc des sommes de `budget_ia.depense_plateforme_24h` : utiliser son AO offert
puis supprimer son compte remettait à zéro le plafond des essais (30 €) et celui de la plateforme (150 €).

Désormais, à la suppression, les lignes de dépense de l'organisation qui comptent encore (réel des 24 dernières
heures + réservations vivantes, donc aussi le travail encore en cours) sont recopiées dans `depenses_ia_anonymes` : un
montant, « gratuite ou non », une date. Aucun identifiant. Elles comptent jusqu'à leurs 24 h dans les deux plafonds,
puis sont effacées (à la suppression suivante ou au passage quotidien : 48 h au plus).
"""
import os
from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException

from models.depense_ia_anonyme import DepenseIAAnonyme
from models.depot_entreprise import CoutIA
from models.organization import Organization
from services import budget_ia
from services.suppression_compte import supprimer_organisation


@pytest.fixture(autouse=True)
def _defauts(monkeypatch):
    for nom in ("BUDGET_IA_JOUR_EUR", "BUDGET_IA_PLATEFORME_JOUR_EUR", "BUDGET_IA_ESSAIS_JOUR_EUR",
                "BUDGET_IA_RESERVATION_MINUTES"):
        monkeypatch.delenv(nom, raising=False)


def _org(db, oid, plan="free"):
    db.add(Organization(id=oid, name="", plan=plan))
    db.commit()


def _depense(db, oid, eur, il_y_a=timedelta(hours=1), usage="analyse"):
    db.add(CoutIA(organization_id=oid, usage=usage, modele="m", cout_usd=0.0, cout_eur=eur,
                  created_at=datetime.utcnow() - il_y_a))
    db.commit()


def _supprimer(db, oid):
    supprimer_organisation(db, oid)
    db.commit()
    db.expire_all()


def _anonymes(db):
    db.expire_all()
    return db.query(DepenseIAAnonyme).order_by(DepenseIAAnonyme.created_at).all()


def test_compte_gratuit_supprime_sa_depense_compte_encore_dans_les_essais(db_session):
    for oid in ("g1", "g2", "g3"):
        _org(db_session, oid)
    _depense(db_session, "g1", 29.5)
    _supprimer(db_session, "g1")
    assert db_session.get(Organization, "g1") is None
    assert db_session.query(CoutIA).filter(CoutIA.organization_id == "g1").count() == 0
    assert budget_ia.depense_plateforme_24h(db_session, gratuites_seulement=True) == pytest.approx(29.5)
    budget_ia.verifier(db_session, "g2")                      # 29,5 € < 30 € : passe encore
    _depense(db_session, "g2", 0.5)                           # 30 € atteints, dont 29,5 € d'un compte disparu
    with pytest.raises(HTTPException) as e:
        budget_ia.verifier(db_session, "g3")
    assert e.value.status_code == 429 and e.value.detail == budget_ia.MSG_ESSAIS


def test_par_la_vraie_suppression_de_compte(db_session, tmp_path):
    """Le chemin réel : `resiliation_compte.executer_suppression` (une transaction, puis fichiers, puis Clerk)."""
    from services import resiliation_compte
    _org(db_session, "g1")
    _depense(db_session, "g1", 2.3)
    resiliation_compte.executer_suppression(db_session, "g1", racine=tmp_path)
    lignes = _anonymes(db_session)
    assert [(round(l.cout_eur, 2), l.gratuite) for l in lignes] == [(2.3, True)]


def test_compte_supprime_sa_depense_compte_encore_dans_la_plateforme(db_session):
    for oid in ("p1", "p2", "p3", "p4"):
        _org(db_session, oid, "pro")
    _depense(db_session, "p1", 59.0)
    _supprimer(db_session, "p1")
    _depense(db_session, "p2", 59.0)
    _depense(db_session, "p3", 31.0)
    budget_ia.verifier(db_session, "p4")                      # 149 € < 150 €
    _depense(db_session, "p3", 1.0)
    with pytest.raises(HTTPException) as e:
        budget_ia.verifier(db_session, "p4")
    assert e.value.detail == budget_ia.MSG_PLATEFORME
    # Une organisation payante supprimée ne pèse pas sur le plafond des essais.
    assert budget_ia.depense_plateforme_24h(db_session, gratuites_seulement=True) == 0.0
    lignes = _anonymes(db_session)
    assert len(lignes) == 1 and lignes[0].gratuite is False


def test_le_travail_en_cours_compte_par_sa_reservation(db_session):
    """Lancer son analyse puis supprimer son compte : le coût réel ne sera jamais inscrit (l'organisation n'existe
    plus), la réservation vivante le représente."""
    _org(db_session, "g1")
    _depense(db_session, "g1", 3.0, il_y_a=timedelta(minutes=5), usage=budget_ia.USAGE_RESERVATION)
    _supprimer(db_session, "g1")
    assert budget_ia.depense_plateforme_24h(db_session, gratuites_seulement=True) == pytest.approx(3.0)


def test_rien_a_garder_aucune_ligne(db_session):
    _org(db_session, "g1")
    _depense(db_session, "g1", 5.0, il_y_a=timedelta(hours=30))                                 # hors fenêtre
    _depense(db_session, "g1", 3.0, il_y_a=timedelta(hours=3), usage=budget_ia.USAGE_RESERVATION)  # expirée
    _supprimer(db_session, "g1")
    assert _anonymes(db_session) == []


def test_la_ligne_anonyme_cesse_de_compter_apres_24_h_et_s_efface_a_la_suppression_suivante(db_session):
    db_session.add(DepenseIAAnonyme(cout_eur=7.0, gratuite=True, created_at=datetime.utcnow() - timedelta(hours=23)))
    db_session.add(DepenseIAAnonyme(cout_eur=20.0, gratuite=True, created_at=datetime.utcnow() - timedelta(hours=25)))
    db_session.commit()
    assert budget_ia.depense_plateforme_24h(db_session) == pytest.approx(7.0)
    assert budget_ia.depense_plateforme_24h(db_session, gratuites_seulement=True) == pytest.approx(7.0)
    _org(db_session, "g1")
    _depense(db_session, "g1", 1.0)
    _supprimer(db_session, "g1")
    assert sorted(round(l.cout_eur, 2) for l in _anonymes(db_session)) == [1.0, 7.0]


def test_le_passage_quotidien_efface_ce_qui_ne_compte_plus(db_session):
    """Sans aucune suppression de compte pendant des jours, la tâche quotidienne des suppressions programmées
    (`tasks.suppression_comptes`) efface quand même : aucune ligne ne vit plus de 48 h."""
    from services import resiliation_compte
    db_session.add(DepenseIAAnonyme(cout_eur=7.0, gratuite=False, created_at=datetime.utcnow() - timedelta(hours=23)))
    db_session.add(DepenseIAAnonyme(cout_eur=20.0, gratuite=True, created_at=datetime.utcnow() - timedelta(hours=25)))
    db_session.commit()
    assert resiliation_compte.executer_suppressions_echues(db_session) == 0
    assert [round(l.cout_eur, 2) for l in _anonymes(db_session)] == [7.0]


def test_chaque_depense_garde_sa_date_la_reservation_prend_celle_du_jour(db_session):
    """Une dépense d'il y a 20 h sort des plafonds dans 4 h, compte supprimé ou non. Le travail en cours (réservation
    vivante) compte 24 h à partir de la suppression : son coût réel ne sera jamais inscrit."""
    _org(db_session, "g1")
    _depense(db_session, "g1", 2.0, il_y_a=timedelta(hours=20))
    _depense(db_session, "g1", 0.5, il_y_a=timedelta(hours=2))
    _depense(db_session, "g1", 3.0, il_y_a=timedelta(minutes=30), usage=budget_ia.USAGE_RESERVATION)
    _depense(db_session, "g1", 0.0, il_y_a=timedelta(hours=1))                    # ligne à 0 € : rien à garder
    avant = datetime.utcnow()
    _supprimer(db_session, "g1")
    lignes = {round(l.cout_eur, 2): l.created_at for l in _anonymes(db_session)}
    assert set(lignes) == {2.0, 0.5, 3.0}
    assert abs((avant - lignes[2.0]) - timedelta(hours=20)) < timedelta(minutes=1)
    assert abs((avant - lignes[0.5]) - timedelta(hours=2)) < timedelta(minutes=1)
    assert abs(lignes[3.0] - avant) < timedelta(minutes=1)
    assert budget_ia.depense_plateforme_24h(db_session, gratuites_seulement=True) == pytest.approx(5.5)


def test_un_echec_de_la_conservation_n_empeche_pas_la_suppression(db_session, monkeypatch, caplog):
    """Le droit à l'oubli passe avant le plafond : la suppression va au bout, l'échec est écrit en alerte."""
    _org(db_session, "g1")
    _org(db_session, "g2")
    _depense(db_session, "g1", 4.0)
    _depense(db_session, "g2", 6.0)

    def panne(db, org_id):
        db.add(DepenseIAAnonyme(cout_eur=99.0, gratuite=True))      # écrit avant la panne : défait par le point de reprise
        db.flush()
        raise RuntimeError("panne simulée")
    monkeypatch.setattr(budget_ia, "garder_depense_anonyme", panne)
    with caplog.at_level("ERROR"):
        _supprimer(db_session, "g1")
    assert db_session.get(Organization, "g1") is None
    assert db_session.query(CoutIA).filter(CoutIA.organization_id == "g1").count() == 0
    assert _anonymes(db_session) == []
    assert budget_ia.depense_24h(db_session, "g2") == pytest.approx(6.0)
    assert any("ALERTE suppression du compte" in r.getMessage() for r in caplog.records)


def test_aucun_identifiant_dans_la_table():
    colonnes = set(DepenseIAAnonyme.__table__.c.keys())
    assert colonnes == {"id", "cout_eur", "gratuite", "created_at"}
    assert not DepenseIAAnonyme.__table__.foreign_keys


def test_les_autres_organisations_ne_sont_pas_touchees(db_session):
    _org(db_session, "g1")
    _org(db_session, "g2")
    _depense(db_session, "g1", 4.0)
    _depense(db_session, "g2", 6.0)
    _supprimer(db_session, "g1")
    assert budget_ia.depense_24h(db_session, "g2") == pytest.approx(6.0)
    assert budget_ia.depense_plateforme_24h(db_session) == pytest.approx(10.0)


def test_sur_postgres_cles_etrangeres_controlees(monkeypatch):
    """Le même parcours sur PostgreSQL (clés étrangères contrôlées, vrai point de reprise), si `SYNORIX_TEST_PG_URL`
    désigne une base jetable : la dépense est gardée ; puis, conservation en panne, la suppression passe quand même."""
    url = os.environ.get("SYNORIX_TEST_PG_URL")
    if not url:
        pytest.skip("SYNORIX_TEST_PG_URL non posée (base Postgres jetable)")
    import models  # noqa: F401 — toutes les tables enregistrées
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from database import Base
    moteur = create_engine(url)
    Base.metadata.drop_all(bind=moteur)
    Base.metadata.create_all(bind=moteur)
    db = sessionmaker(bind=moteur)()
    try:
        for oid in ("g1", "g2", "g3"):
            _org(db, oid)
        _depense(db, "g1", 2.3)
        _depense(db, "g1", 3.0, il_y_a=timedelta(minutes=5), usage=budget_ia.USAGE_RESERVATION)
        _depense(db, "g2", 1.0)
        _depense(db, "g3", 0.7)
        _supprimer(db, "g1")
        assert db.get(Organization, "g1") is None
        assert db.query(CoutIA).filter(CoutIA.organization_id == "g1").count() == 0
        assert budget_ia.depense_plateforme_24h(db, gratuites_seulement=True) == pytest.approx(7.0)
        assert sorted(round(l.cout_eur, 2) for l in _anonymes(db)) == [2.3, 3.0]

        def panne(session, org_id):
            session.add(DepenseIAAnonyme(cout_eur=99.0, gratuite=True))
            session.flush()
            raise RuntimeError("panne simulée")
        monkeypatch.setattr(budget_ia, "garder_depense_anonyme", panne)
        _supprimer(db, "g2")
        assert db.get(Organization, "g2") is None
        assert sorted(round(l.cout_eur, 2) for l in _anonymes(db)) == [2.3, 3.0]
        assert budget_ia.depense_plateforme_24h(db) == pytest.approx(6.0)
    finally:
        db.close()
        Base.metadata.drop_all(bind=moteur)
        moteur.dispose()
