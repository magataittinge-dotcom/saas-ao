"""La file des e-mails de notification (audit de décembre, point 17) : un e-mail part après la transaction de sa
notification, une seule fois, et un serveur d'e-mails injoignable ne le perd pas."""
import smtplib
import threading
from datetime import datetime, timedelta

import pytest
from sqlalchemy.orm import sessionmaker

from models.notification import Notification
from models.organization import Organization
from models.project import Project
from models.user import User
from services import file_emails, notifications
from tests.test_purge_ao_audit_9 import moteur  # noqa: F401 — SQLite puis PostgreSQL, clés contrôlées

CINQ_HEURES = datetime(2026, 3, 10, 5, 0)


@pytest.fixture
def boite(monkeypatch):
    """Ce que le serveur d'e-mails a accepté : (adresses, sujet, texte)."""
    recus: list = []
    monkeypatch.setattr(notifications, "_smtp_configured", lambda: True)
    monkeypatch.setattr(notifications, "_send_email", lambda vers, sujet, texte: recus.append((sorted(vers), sujet, texte)))
    return recus


def _mettre_en_file(db, org_id, type_="memoire_ready", titre="Mémoire prêt", quand=CINQ_HEURES, **champs):
    n = notifications.notify(db, org_id, type_, titre=titre, corps=champs.pop("corps", "Le corps."), send_email=True, **champs)
    n.created_at = n.email_apres = quand
    db.commit()
    return n.id


def _en_file(db) -> dict:
    db.expire_all()
    return {n.id: n.email_apres for n in db.query(Notification) if n.email_apres}


def _sur_postgresql(moteur):  # noqa: F811
    if moteur.dialect.name != "postgresql":
        pytest.skip("SQLite n'a ni verrou de ligne ni vrai point de reprise en tête de transaction : prouvé sur PostgreSQL")
    Session = sessionmaker(bind=moteur)
    with Session() as db:
        for i in range(8):
            db.add(Organization(id=f"org-{i}", name="X"))
            db.flush()
            db.add(User(id=f"u-{i}", email=f"u{i}@example.invalid", name="U", organization_id=f"org-{i}"))
        db.commit()
    return Session


def test_l_e_mail_part_apres_la_transaction_jamais_avec_elle(moteur, boite):  # noqa: F811
    with _sur_postgresql(moteur)() as db:
        notifications.notify(db, "org-0", "memoire_ready", titre="Prêt", send_email=True)
        db.rollback()                                        # la suite de la transaction a échoué
        assert file_emails.passer(db) == {"partis": 0, "remis": 0, "abandonnees": 0}
        notifications.notify(db, "org-0", "memoire_ready", titre="Prêt", send_email=True)
        db.commit()
        assert boite == []
        assert file_emails.passer(db)["partis"] == 1
        assert file_emails.passer(db)["partis"] == 0 and len(boite) == 1
        assert _en_file(db) == {}


def test_un_e_mail_par_entreprise_le_plus_presse_en_tete(db_session, test_user, boite, monkeypatch):
    org = test_user.organization_id
    db_session.add_all([
        User(id="u-2", email="collegue@example.invalid", name="C", organization_id=org, role="member"),
        Organization(id="org-voisine", name="Voisine"),
        User(id="u-3", email="voisin@example.invalid", name="V", organization_id="org-voisine", role="admin"),
        Project(id="ao-1", organization_id=org, name="École"),
    ])
    db_session.commit()
    _mettre_en_file(db_session, org, "doc_expiring", "Kbis expire le 12/04/2026", corps="Pensez à le renouveler.")
    _mettre_en_file(db_session, org, "memoire_ready", "Mémoire prêt", project_id="ao-1")
    _mettre_en_file(db_session, org, "deadline_j1", "AO École — remise demain", project_id="ao-1", corps="Demain à 12h00.")
    _mettre_en_file(db_session, "org-voisine", titre="Pour la voisine")
    assert file_emails.passer(db_session, CINQ_HEURES)["partis"] == 2
    [(vers, sujet, texte)] = [m for m in boite if "voisin@example.invalid" not in m[0]]
    assert vers == ["collegue@example.invalid", "test@example.com"]
    assert sujet == "AO École — remise demain (et 2 autres)"
    assert texte.split("\n\n") == [
        "AO École — remise demain\nDemain à 12h00.\nOuvrir : http://localhost:3000/projects/ao-1",
        "Kbis expire le 12/04/2026\nPensez à le renouveler.\nOuvrir : http://localhost:3000/vault",
        "Mémoire prêt\nLe corps.\nOuvrir : http://localhost:3000/projects/ao-1/memoire"]
    [autre] = [m for m in boite if m[0] == ["voisin@example.invalid"]]
    assert "École" not in autre[1] + autre[2]


def test_un_seul_message_garde_son_titre_en_sujet(db_session, test_user, boite):
    _mettre_en_file(db_session, test_user.organization_id, "export_donnees", "Copie de toutes vos données demandée")
    file_emails.passer(db_session, CINQ_HEURES)
    assert boite == [(["test@example.com"], "Copie de toutes vos données demandée",
                      "Le corps.\nOuvrir : http://localhost:3000/settings")]


def test_serveur_injoignable_puis_revenu_un_seul_e_mail(db_session, test_user, monkeypatch, caplog):
    recus, joignable, sessions = [], [False], []

    def envoyer(vers, *_):
        sessions.append(db_session.in_transaction())
        if not joignable[0]:
            raise ConnectionRefusedError(f"refus pour {vers[0]}")
        recus.append(vers)
    monkeypatch.setattr(notifications, "_smtp_configured", lambda: True)
    monkeypatch.setattr(notifications, "_send_email", envoyer)
    _mettre_en_file(db_session, test_user.organization_id)
    assert file_emails.passer(db_session, CINQ_HEURES) == {"partis": 0, "remis": 1, "abandonnees": 0}
    assert "test@example.com" not in caplog.text and "remis à plus tard" in caplog.text
    joignable[0] = True
    assert file_emails.passer(db_session, CINQ_HEURES + timedelta(minutes=2))["partis"] == 0      # encore réservé
    assert file_emails.passer(db_session, CINQ_HEURES + file_emails.DELAI)["partis"] == 1
    assert file_emails.passer(db_session, CINQ_HEURES + timedelta(hours=1))["partis"] == 0
    assert len(recus) == 1
    assert sessions == [False, False]                        # aucune connexion à la base gardée pendant l'envoi


def test_injoignable_le_passage_s_arrete_refuse_il_continue(db_session, test_user, monkeypatch):
    """Dix secondes d'attente par entreprise si le serveur ne répond pas ; un refus propre à un message n'arrête personne."""
    for i in range(3):
        db_session.add_all([Organization(id=f"org-{i}", name="X"),
                            User(id=f"u-{i}", email=f"u{i}@example.invalid", name="U", organization_id=f"org-{i}")])
    db_session.commit()
    ids = [_mettre_en_file(db_session, f"org-{i}", quand=CINQ_HEURES + timedelta(seconds=i)) for i in range(3)]
    essais, erreur = [], [TimeoutError("trop long")]

    def envoyer(vers, *_):
        essais.append(vers[0])
        if vers == ["u0@example.invalid"]:
            raise erreur[0]
    monkeypatch.setattr(notifications, "_smtp_configured", lambda: True)
    monkeypatch.setattr(notifications, "_send_email", envoyer)
    debut = CINQ_HEURES + timedelta(minutes=1)
    assert file_emails.passer(db_session, debut) == {"partis": 0, "remis": 1, "abandonnees": 0} and len(essais) == 1

    for refus, gardee in ((smtplib.SMTPDataError(451, b"revenez"), True),
                          (smtplib.SMTPRecipientsRefused({"u0@example.invalid": (450, b"plus tard")}), True),
                          (smtplib.SMTPRecipientsRefused({"u0@example.invalid": (550, b"inconnue")}), False)):
        erreur[0] = refus
        for i, n in enumerate(ids):
            db_session.get(Notification, n).email_apres = CINQ_HEURES + timedelta(seconds=i)
        db_session.commit()
        bilan = file_emails.passer(db_session, debut)
        assert (bilan["partis"], bilan["remis"]) == (2, 1 if gardee else 0), refus
        assert set(_en_file(db_session)) == ({ids[0]} if gardee else set()), refus


def test_trop_vieille_pour_etre_utile_elle_ne_part_plus_et_l_exploitant_le_sait(db_session, test_user, boite, caplog):
    vieille = _mettre_en_file(db_session, test_user.organization_id, titre="AO École — remise demain")
    jeune = _mettre_en_file(db_session, test_user.organization_id, titre="Mémoire prêt", quand=CINQ_HEURES + timedelta(hours=3))
    apres = CINQ_HEURES + file_emails.UTILE + timedelta(minutes=1)
    assert file_emails.passer(db_session, apres) == {"partis": 1, "remis": 0, "abandonnees": 1}
    assert [m[1] for m in boite] == ["Mémoire prêt"]
    [ligne] = [r for r in caplog.records if r.levelname == "ERROR"]
    assert ligne.getMessage() == ("ALERTE e-mails : 1 notification(s) jamais envoyée(s) en 12 heures ; elles restent dans l'appli")
    assert db_session.query(Notification).count() == 2 and _en_file(db_session) == {} and vieille != jeune


def test_sans_serveur_d_e_mails_rien_n_est_mis_en_file(db_session, test_user, monkeypatch):
    monkeypatch.setattr(notifications, "_smtp_configured", lambda: False)
    monkeypatch.setattr(notifications, "_send_email", lambda *_: pytest.fail("aucun envoi sans serveur"))
    notifications.notify(db_session, test_user.organization_id, "memoire_ready", titre="Prêt", send_email=True)
    db_session.commit()
    assert _en_file(db_session) == {}
    assert file_emails.passer(db_session) == {"partis": 0, "remis": 0, "abandonnees": 0}


def test_entreprise_sans_adresse_la_file_se_vide(db_session, test_org, boite):
    _mettre_en_file(db_session, test_org.id)
    assert file_emails.passer(db_session, CINQ_HEURES) == {"partis": 0, "remis": 0, "abandonnees": 0}
    assert boite == [] and _en_file(db_session) == {}


def test_deux_passages_a_la_fois_un_seul_e_mail_par_entreprise(moteur, monkeypatch):  # noqa: F811
    """Un passage en retard rattrapé par le suivant : la réservation est validée avant l'envoi."""
    Session = _sur_postgresql(moteur)
    with Session() as db:
        db.add_all(Notification(organization_id=f"org-{i}", type="memoire_ready", titre=f"T{k}", email_apres=CINQ_HEURES,
                                created_at=CINQ_HEURES) for i in range(8) for k in range(3))
        db.commit()
    recus, depart, verrou = [], threading.Barrier(2), threading.Lock()

    def envoyer(vers, sujet, texte):
        with verrou:
            recus.append(vers[0])
    monkeypatch.setattr(notifications, "_smtp_configured", lambda: True)
    monkeypatch.setattr(notifications, "_send_email", envoyer)
    erreurs: list = []

    def passage():
        try:
            with Session() as db:
                depart.wait(timeout=10)
                file_emails.passer(db, CINQ_HEURES)
        except Exception as exc:
            erreurs.append(exc)
    fils = [threading.Thread(target=passage) for _ in range(2)]
    for f in fils:
        f.start()
    for f in fils:
        f.join(timeout=30)
    assert erreurs == []
    assert sorted(recus) == sorted(f"u{i}@example.invalid" for i in range(8))


def test_la_tache_passe_toutes_les_deux_minutes_et_jamais_en_double(monkeypatch):
    from tasks import celery_app
    [entree] = [e for e in celery_app.conf.beat_schedule.values() if e["task"] == "tasks.emails.envoyer"]
    assert entree["options"]["expires"] < entree["schedule"] <= 300
    appels = []
    monkeypatch.setattr(file_emails, "passer", appels.append)
    celery_app.tasks["tasks.emails.envoyer"]()
    assert len(appels) == 1


def test_la_migration_0041_se_defait_et_se_rejoue(moteur):  # noqa: F811
    import importlib.util
    from pathlib import Path

    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    chemin = Path(__file__).resolve().parents[1] / "alembic/versions/0041_file_emails.py"
    spec = importlib.util.spec_from_file_location("m0041", chemin)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)

    def jouer(fonction):
        with moteur.begin() as c, Operations.context(MigrationContext.configure(c)):
            fonction()

    def lire():
        i = sa.inspect(moteur)
        with moteur.begin() as c:
            [ligne] = c.execute(sa.text("SELECT * FROM notifications")).mappings()
        return (dict(ligne), {x["name"] for x in i.get_indexes("notifications")},
                {(f["referred_table"], *f["constrained_columns"]) for f in i.get_foreign_keys("notifications")})
    jouer(m.downgrade), jouer(m.downgrade)                       # idempotent
    with moteur.begin() as c:
        c.execute(sa.text("INSERT INTO organizations (id, name, plan, billing_provider, billing_country, siret_verified, "
                          "trial_granted) VALUES ('o', 'O', 'free', 'stripe', 'FR', false, true)"))
        c.execute(sa.text("INSERT INTO notifications (id, organization_id, type, titre, read, created_at) "
                          "VALUES ('n', 'o', 'memoire_ready', 'Déjà là', false, '2026-03-10 05:00:00')"))
    avant = lire()
    assert not {"project_id", "email_apres"} & set(avant[0]) and ("projects", "project_id") not in avant[2]
    jouer(m.upgrade), jouer(m.upgrade)
    ligne, index, cles = lire()
    assert ligne == {**avant[0], "project_id": None, "email_apres": None}      # aucun e-mail pour les notifications déjà là
    assert index - avant[1] == {m.INDEX_PROJET, m.INDEX_EMAIL} and cles - avant[2] == {("projects", "project_id")}
    jouer(m.downgrade)
    assert lire() == avant
