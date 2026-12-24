"""Une pièce renouvelée au coffre-fort : l'ancienne n'est plus « à renouveler », nulle part.

Le client déposait sa nouvelle attestation URSSAF ; l'ancienne restait comptée en rouge sur l'Accueil, annoncée dans la cloche
et par e-mail, jusqu'à ce qu'il pense à la supprimer.
"""
from datetime import datetime, timedelta

import pytest

from models.document import Document
from models.notification import Notification
from models.organization import Organization
from services.heure_paris import aujourdhui
from services.vault_classifier import TYPES_SANS_DATE_DE_FIN, VALIDITY_MONTHS_BY_TYPE, remplacees
from tests.test_pieces_du_coffre_pretes import A_DATE_DE_FIN, _il_y_a, _piece, uploads  # noqa: F401

SE_SUIVENT = sorted(VALIDITY_MONTHS_BY_TYPE)
ASSURANCES = ["decennale", "rc_civile"]
UNE_PAR_OBJET = sorted((A_DATE_DE_FIN - set(ASSURANCES)) | TYPES_SANS_DATE_DE_FIN | {"autre"})


def _dans(jours):
    return aujourdhui() + timedelta(days=jours)


def _doc(id_, type_, fin=None, **kw):
    return Document(id=id_, type=type_, expiry_date=fin, uploaded_at=kw.pop("uploaded_at", datetime(2026, 1, 1)), **kw)


# ── La règle ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("type_", SE_SUIVENT)
def test_la_plus_recente_des_attestations_remplace_les_autres(type_):
    passee, bientot, neuve = _doc("passee", type_, _il_y_a(40)), _doc("bientot", type_, _dans(12)), _doc("neuve", type_, _dans(150))
    assert remplacees([bientot, neuve, passee]) == {"passee", "bientot"}
    assert remplacees([bientot, passee]) == {"passee"}, "la dernière reste à renouveler, même proche de sa fin"
    assert remplacees([passee]) == set()


def test_la_date_d_emission_suffit_a_dire_laquelle_suit():
    ancien, neuf = _doc("ancien", "kbis", issued_date=_il_y_a(100)), _doc("neuf", "kbis", issued_date=_il_y_a(3))
    assert remplacees([neuf, ancien]) == {"ancien"}


@pytest.mark.parametrize("type_", ASSURANCES)
def test_deux_contrats_d_assurance_peuvent_courir_ensemble(type_):
    """Deux activités, deux assureurs : celui qui s'achève s'annonce, même si l'autre dure. Une fois passé, l'autre suffit."""
    assert remplacees([_doc("a", type_, _dans(12)), _doc("b", type_, _dans(300))]) == set()
    assert remplacees([_doc("a", type_, _il_y_a(1)), _doc("b", type_, _dans(300))]) == {"a"}
    assert remplacees([_doc("a", type_, _il_y_a(400)), _doc("b", type_, _il_y_a(35))]) == set(), "aucun ne vaut : les deux le disent"


@pytest.mark.parametrize("type_", UNE_PAR_OBJET)
def test_un_caces_ou_une_qualification_n_en_remplace_pas_un_autre(type_):
    """Une pièce par personne, par métier ou par chantier : la suivante n'est pas la même."""
    assert remplacees([_doc("a", type_, _il_y_a(3)), _doc("b", type_, _dans(300))]) == set()


def test_une_piece_sans_date_ne_remplace_rien_et_n_est_pas_remplacee():
    sans_date, passee = _doc("sans_date", "urssaf"), _doc("passee", "urssaf", _il_y_a(3))
    assert remplacees([sans_date, passee]) == set()
    assert remplacees([sans_date, passee, _doc("neuve", "urssaf", _dans(90))]) == {"passee"}


def test_le_meme_fichier_depose_deux_fois_ne_compte_qu_une_fois():
    premier = _doc("z_premier", "urssaf", _il_y_a(3), uploaded_at=datetime(2026, 3, 1))
    second = _doc("a_second", "urssaf", _il_y_a(3), uploaded_at=datetime(2026, 3, 2))
    assert remplacees([second, premier]) == remplacees([premier, second]) == {"z_premier"}
    ensemble = [_doc("a", "urssaf", _dans(3)), _doc("b", "urssaf", _dans(3))]
    assert len(remplacees(ensemble)) == 1, "déposées au même instant : jamais les deux"


def test_une_piece_de_la_corbeille_ne_remplace_rien():
    jetee = _doc("jetee", "urssaf", _dans(150), deleted_at=datetime.utcnow())
    assert remplacees([jetee, _doc("passee", "urssaf", _il_y_a(3))]) == set()


# ── Les écrans et les alertes ────────────────────────────────────────────────

@pytest.fixture
def coffre(db_session, test_org, uploads):
    """Une URSSAF passée et son Kbis bientôt trop vieux, tous deux renouvelés ; une attestation fiscale passée, elle, à refaire."""
    from services.cache import org_cache
    org_cache.clear()
    _piece(db_session, uploads, test_org.id, "urssaf_passee", "urssaf", status="expired", expiry_date=_il_y_a(20))
    _piece(db_session, uploads, test_org.id, "urssaf_neuve", "urssaf", status="valid", expiry_date=_dans(160))
    _piece(db_session, uploads, test_org.id, "kbis_vieux", "kbis", status="valid", issued_date=_il_y_a(80))
    _piece(db_session, uploads, test_org.id, "kbis_neuf", "kbis", status="valid", issued_date=_il_y_a(2))
    _piece(db_session, uploads, test_org.id, "fiscal_passee", "fiscal", status="expired", expiry_date=_il_y_a(5))
    yield
    org_cache.clear()


def test_le_coffre_fort_dit_quelles_pieces_sont_remplacees(client, coffre):
    lus = {d["id"]: d["remplacee"] for d in client.get("/api/documents").json()}
    assert lus == {"urssaf_passee": True, "urssaf_neuve": False, "kbis_vieux": True, "kbis_neuf": False, "fiscal_passee": False}


def test_l_accueil_ne_compte_plus_une_piece_remplacee(client, coffre):
    stats = client.get("/api/dashboard/stats").json()
    assert (stats["documents_expires"], stats["documents_expirant_bientot"]) == (1, 0)
    assert [d["id"] for d in client.get("/api/documents/expiring-soon").json()["items"]] == ["fiscal_passee"]


def test_l_accueil_suit_le_coffre_fort_sans_attendre(client, db_session, test_org, uploads, coffre):
    """Les compteurs étaient gardés une minute : de retour du coffre-fort, l'Accueil réclamait encore la pièce déposée."""
    assert client.get("/api/dashboard/stats").json()["documents_expires"] == 1
    _piece(db_session, uploads, test_org.id, "fiscal_neuve", "fiscal", status="valid", expiry_date=_dans(170))
    assert client.get("/api/dashboard/stats").json()["documents_expires"] == 0


def test_une_piece_remplacee_n_est_plus_annoncee(client, db_session, test_org, uploads, coffre):
    from services.notifications import run_daily_scan
    _piece(db_session, uploads, test_org.id, "rc_bientot", "rc_civile", status="valid", expiry_date=_dans(9))
    _piece(db_session, uploads, test_org.id, "rc_autre_contrat", "rc_civile", status="valid", expiry_date=_dans(200))
    run_daily_scan(db_session)
    assert {n.dedup_key.split(":")[1] for n in db_session.query(Notification).filter_by(type="doc_expiring")} == {"rc_bientot"}


def test_la_piece_d_une_autre_entreprise_ne_remplace_rien(client, db_session, test_org, uploads):
    from services.cache import org_cache
    from services.notifications import run_daily_scan
    org_cache.clear()
    db_session.add(Organization(id="org-voisine", name="Voisine BTP"))
    db_session.commit()
    _piece(db_session, uploads, test_org.id, "kbis_bientot", "kbis", status="valid", issued_date=_il_y_a(80))
    _piece(db_session, uploads, test_org.id, "urssaf_passee", "urssaf", status="expired", expiry_date=_il_y_a(20))
    for type_ in ("kbis", "urssaf"):
        _piece(db_session, uploads, "org-voisine", f"{type_}_voisine", type_, status="valid", expiry_date=_dans(170))
    _piece(db_session, uploads, "org-voisine", "kbis_voisine_bientot", "kbis", status="valid", issued_date=_il_y_a(85))

    assert {d["id"]: d["remplacee"] for d in client.get("/api/documents").json()} == {"kbis_bientot": False, "urssaf_passee": False}
    stats = client.get("/api/dashboard/stats").json()
    assert (stats["documents_expires"], stats["documents_expirant_bientot"]) == (1, 1)
    run_daily_scan(db_session)
    assert [n.dedup_key.split(":")[1] for n in db_session.query(Notification).filter_by(type="doc_expiring")] == ["kbis_bientot"]
    org_cache.clear()
