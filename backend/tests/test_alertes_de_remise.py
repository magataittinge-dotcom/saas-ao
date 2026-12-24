"""Les alertes de remise (audit de décembre, point 17) : pour tout AO dont la date est connue, saisie ou lue par l'analyse.

Vu le 24/12/2026 : elles ne lisaient que la date saisie, que seule la veille des avis remplit. Un AO dont le client avait
déposé le dossier n'était jamais annoncé. Dates passées : la vraie date ne peut pas cacher une erreur."""
from datetime import date, datetime

import pytest

from models.notification import Notification
from models.organization import Organization
from models.project import Project
from services import notifications
from services.echeance import jour_de, limite_de
from services.heure_paris import PARIS
from tests.test_heure_paris import serveur_en_temps_universel  # noqa: F401 — pour tout ce fichier, comme en production

SIX_HEURES = datetime(2026, 3, 10, 6, 0, tzinfo=PARIS)


def _lu(jour, heure=None, lot="lot5") -> dict:
    return {lot: {"date_limite_remise": {"value": {"date": jour, "heure": heure}, "source": None}}}


@pytest.fixture
def ao(db_session, test_org):
    def creer(pid, org=None, name="École", **champs):
        db_session.add(Project(id=pid, organization_id=org or test_org.id, name=name,
                               **{"status": "analyzed", "selected_lot": "lot5", **champs}))
        db_session.commit()
    return creer


def _alertes(db) -> dict:
    db.expire_all()
    return {n.project_id: (n.type, n.titre, n.corps) for n in db.query(Notification)}


def test_la_date_lue_par_l_analyse_donne_l_alerte_avec_l_heure(db_session, ao):
    ao("lu", critical_fields=_lu("2026-03-13", "14h00"))
    ao("releve", infos_marche={"date_limite_reponse": "2026-03-11"})
    ao("loin", critical_fields=_lu("2026-03-14"))
    ao("autre-lot", critical_fields=_lu("2026-03-12", "9h30", lot="lot1"))     # le règlement vaut pour tous les lots
    ao("inconnue", critical_fields=_lu("courant mars"), infos_marche={"date_limite_reponse": "courant mars"})
    assert notifications.run_daily_scan(db_session, SIX_HEURES) == 3
    assert _alertes(db_session) == {
        "autre-lot": ("deadline_j3", "AO École — remise dans 2 jours",
                      "La date limite de remise des offres de « École » est le 12/03/2026 à 9h30."),
        "lu": ("deadline_j3", "AO École — remise dans 3 jours",
               "La date limite de remise des offres de « École » est le 13/03/2026 à 14h00."),
        "releve": ("deadline_j1", "AO École — remise demain",
                   "La date limite de remise des offres de « École » est demain (11/03/2026). Les plateformes saturent le "
                   "dernier jour : déposez dès que possible.")}


def test_la_date_saisie_l_emporte_sur_celle_du_reglement(db_session, ao):
    ao("reportee", critical_fields=_lu("2026-03-11", "12h00"), deadline=date(2026, 3, 25))
    ao("avancee", critical_fields=_lu("2026-03-25", "12h00"), deadline=date(2026, 3, 12))
    notifications.run_daily_scan(db_session, SIX_HEURES)
    assert {pid: titre for pid, (_, titre, _) in _alertes(db_session).items()} == {"avancee": "AO École — remise dans 2 jours"}


def test_un_passage_manque_se_rattrape_et_rien_ne_part_deux_fois(db_session, ao):
    ao("p", critical_fields=_lu("2026-03-13", "14h00"))
    emis = {jour: notifications.run_daily_scan(db_session, SIX_HEURES.replace(day=jour)) for jour in (9, 11, 11, 12, 13)}
    assert emis == {9: 0, 11: 0, 12: 1, 13: 0}             # le 10 a manqué ; le 11, second passage du même jour : rien
    assert {n.titre for n in db_session.query(Notification)} == {"AO École — remise dans 2 jours", "AO École — remise demain"}


def test_le_jour_meme_seulement_avant_l_heure_limite(db_session, ao):
    ao("midi", critical_fields=_lu("2026-03-10", "12h00"))
    ao("passee", critical_fields=_lu("2026-03-10", "5h30"))
    ao("sans-heure", deadline=date(2026, 3, 10))
    notifications.run_daily_scan(db_session, SIX_HEURES)
    alertes = _alertes(db_session)
    assert set(alertes) == {"midi", "sans-heure"}
    assert alertes["midi"][:2] == ("deadline_j1", "AO École — remise aujourd’hui")
    assert alertes["midi"][2].endswith("est aujourd’hui (10/03/2026 à 12h00). Déposez dès que possible : une offre arrivée "
                                       "après l’heure est éliminée.")


def test_une_date_repoussee_par_l_acheteur_alerte_de_nouveau(db_session, ao):
    ao("p", critical_fields=_lu("2026-03-13"))
    notifications.run_daily_scan(db_session, SIX_HEURES)
    db_session.get(Project, "p").deadline = date(2026, 3, 20)
    db_session.commit()
    assert notifications.run_daily_scan(db_session, SIX_HEURES) == 0
    assert notifications.run_daily_scan(db_session, SIX_HEURES.replace(day=17)) == 1


def test_un_ao_depose_supprime_ou_sans_suite_n_alerte_pas(db_session, ao):
    for statut in ("soumis", "gagné", "perdu", "sans_suite"):
        ao(statut, status=statut, critical_fields=_lu("2026-03-11"), depose_at=datetime(2026, 3, 9))
    ao("corbeille", critical_fields=_lu("2026-03-11"), deleted_at=datetime(2026, 3, 9))
    assert notifications.run_daily_scan(db_session, SIX_HEURES) == 0


def test_des_champs_abimes_n_arretent_pas_le_passage(db_session, ao):
    for i, champs in enumerate(([], "x", {"lot5": "x"}, {"lot5": {"date_limite_remise": "2026-03-11"}},
                                {"lot5": {"date_limite_remise": {"value": "2026-03-11"}}},
                                {"lot5": {"date_limite_remise": {"value": {"date": ["2026-03-11"]}}}})):
        ao(f"abime-{i}", critical_fields=champs, infos_marche=["x"])
    ao("sain", critical_fields=_lu("2026-03-11"))
    assert notifications.run_daily_scan(db_session, SIX_HEURES) == 1


def test_une_notification_refusee_ne_prive_pas_les_autres_entreprises(db_session, ao, monkeypatch, caplog):
    db_session.add(Organization(id="org-voisine", name="Voisine"))
    db_session.commit()
    ao("a-ko", critical_fields=_lu("2026-03-11"), name="Secret")
    ao("b-ok", org="org-voisine", critical_fields=_lu("2026-03-11"))
    vraie = notifications.Notification

    def parfois(**champs):
        return vraie(**{**champs, "type": "t" * 60} if champs["project_id"] == "a-ko" else champs)    # refusé par la base
    monkeypatch.setattr(notifications, "Notification", parfois)
    parfois.id, parfois.dedup_key = vraie.id, vraie.dedup_key
    assert notifications.run_daily_scan(db_session, SIX_HEURES) == 1
    assert [n.organization_id for n in db_session.query(vraie)] == ["org-voisine"]
    assert "Secret" not in caplog.text and "ALERTE notifications" in caplog.text


def test_un_nom_de_500_caracteres_n_arrete_ni_l_alerte_ni_le_passage(db_session, ao):
    nom = ("Travaux de rénovation énergétique du groupe scolaire et de ses annexes, " * 8)[:500]
    ao("long", critical_fields=_lu("2026-03-11"), name=nom)
    ao("court", critical_fields=_lu("2026-03-11"))
    assert notifications.run_daily_scan(db_session, SIX_HEURES) == 2
    _, titre, corps = _alertes(db_session)["long"]
    assert titre.endswith("… — remise demain") and len(titre) < 150 and nom in corps


def test_une_entreprise_en_echec_n_empeche_pas_les_alertes(db_session, ao, monkeypatch, caplog):
    from services import expiry_checker
    from tasks.check_expiry import check_all_expirations
    db_session.add(Organization(id="org-voisine", name="Voisine"))
    db_session.commit()
    vues, passages = [], []

    def parfois(org_id, db):
        vues.append(org_id)
        if len(vues) == 1:
            raise RuntimeError("Dupont")
    monkeypatch.setattr(expiry_checker, "refresh_organization_statuses", parfois)
    monkeypatch.setattr(notifications, "run_daily_scan", lambda db: passages.append(db))
    assert check_all_expirations.apply().successful()
    assert len(vues) == 2 and len(passages) == 1
    assert "ALERTE coffre-fort" in caplog.text and "Dupont" not in caplog.text


@pytest.mark.parametrize("heure,attendue", [("14h00", (14, 0, 0)), ("9h", (9, 0, 0)), (None, (23, 59, 59)),
                                            ("24h00", (23, 59, 59)), ("midi", (23, 59, 59))])
def test_l_instant_limite_est_a_l_heure_de_paris(heure, attendue):
    limite = limite_de({"date": "2026-07-10", "heure": heure})
    assert (limite.hour, limite.minute, limite.second) == attendue and limite.utcoffset().total_seconds() == 7200
    assert jour_de({"date": "2026-07-10"}) == date(2026, 7, 10)
    assert jour_de(None) is None and jour_de({"date": "bientôt"}) is None and limite_de(None) is None
