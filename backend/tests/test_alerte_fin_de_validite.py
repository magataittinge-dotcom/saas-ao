"""Pièces du coffre-fort en fin de validité : annoncées 30 jours avant, d'après la date saisie ou celle que donne l'émission.

Un Kbis (3 mois), une attestation URSSAF ou fiscale (6 mois) se datent par leur émission. Seule la date de fin saisie était
lue : ces pièces passaient leur fin sans alerte, ni dans l'application, ni par e-mail.
"""
from datetime import datetime, timedelta

from models.notification import Notification
from services.heure_paris import aujourdhui
from tests.test_pieces_du_coffre_pretes import _il_y_a, _piece, uploads  # noqa: F401


def _alertes(db):
    from services.notifications import run_daily_scan
    run_daily_scan(db)
    return {n.dedup_key.split(":")[1]: n for n in db.query(Notification).filter(Notification.type == "doc_expiring")}


def test_un_kbis_est_annonce_avant_ses_trois_mois(db_session, test_org, uploads):
    from services.vault_classifier import effective_expiry_date

    _piece(db_session, uploads, test_org.id, "kbis", "kbis", status="valid", issued_date=_il_y_a(80))
    _piece(db_session, uploads, test_org.id, "effectifs", "effectifs", status="valid", issued_date=_il_y_a(350))
    _piece(db_session, uploads, test_org.id, "urssaf", "urssaf", status="valid", issued_date=_il_y_a(20))       # loin de sa fin
    _piece(db_session, uploads, test_org.id, "fiscal", "fiscal", status="valid", issued_date=_il_y_a(300))      # finie
    _piece(db_session, uploads, test_org.id, "decennale", "decennale", issued_date=_il_y_a(350))                # rien à en déduire
    _piece(db_session, uploads, test_org.id, "supprime", "kbis", issued_date=_il_y_a(80), deleted_at=datetime.utcnow())
    _piece(db_session, uploads, test_org.id, "date_saisie", "cibtp", issued_date=_il_y_a(170),
           expiry_date=aujourdhui() + timedelta(days=200))      # la date saisie prime

    alertes = _alertes(db_session)
    assert set(alertes) == {"kbis", "effectifs"}
    fin = effective_expiry_date("kbis", None, _il_y_a(80))
    assert alertes["kbis"].titre == f"kbis.pdf aura 3 mois le {fin:%d/%m/%Y}"
    assert "effectifs.pdf aura un an le " in alertes["effectifs"].titre
    assert "coffre-fort aura 3 mois" in alertes["kbis"].corps and "un plus récent" in alertes["kbis"].corps
    assert {i: n.id for i, n in _alertes(db_session).items()} == {i: n.id for i, n in alertes.items()}, "une seule fois"


def test_le_dernier_jour_compte_encore(db_session, test_org, uploads):
    _piece(db_session, uploads, test_org.id, "dernier_jour", "decennale", expiry_date=aujourdhui())
    _piece(db_session, uploads, test_org.id, "trente_jours", "decennale", expiry_date=aujourdhui() + timedelta(days=30))
    _piece(db_session, uploads, test_org.id, "trente_et_un", "decennale", expiry_date=aujourdhui() + timedelta(days=31))
    _piece(db_session, uploads, test_org.id, "hier", "decennale", expiry_date=_il_y_a(1))
    assert set(_alertes(db_session)) == {"dernier_jour", "trente_jours"}


def test_la_liste_des_fins_proches_lit_les_memes_dates(client, db_session, test_org, uploads):
    _piece(db_session, uploads, test_org.id, "kbis", "kbis", issued_date=_il_y_a(80))
    _piece(db_session, uploads, test_org.id, "fiscal", "fiscal", expiry_date=_il_y_a(2))
    _piece(db_session, uploads, test_org.id, "urssaf", "urssaf", issued_date=_il_y_a(20))
    _piece(db_session, uploads, test_org.id, "rib", "rib")
    corps = client.get("/api/documents/expiring-soon").json()
    assert [(d["id"], d["status"]) for d in corps["items"]] == [("fiscal", "expired"), ("kbis", "expiring_soon")]
