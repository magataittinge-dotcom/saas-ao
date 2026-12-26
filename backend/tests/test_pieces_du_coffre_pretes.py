"""Pièces du coffre-fort : prêtes quand elles le sont, et ce qui part dans le dossier est dit.

  • Une pièce sans date de fin par nature (RIB, pouvoir, organigramme…) restait « Date de validité à confirmer » pour toujours.
  • Une pièce que la typologie ne connaît pas (« Certificat Bâtiment Durable »), choisie par l'entreprise, aussi : aucun geste
    ne pouvait la rendre prête.
  • Une pièce à confirmer partait dans le ZIP pendant que l'écran disait le contraire.
"""
import io
import re
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from models.checklist_item import ChecklistItem
from models.compliance_item import ComplianceItem
from models.document import DOCUMENT_TYPES, Document
from models.project import Project
from services.heure_paris import aujourdhui

PID = "ao-pieces-pretes"
SANS_DATE = ["rib", "pouvoir", "declaration_honneur", "dume", "organigramme_doc", "attestation_travaux"]
# La date de fin est écrite sur la pièce.
A_DATE_DE_FIN = {"decennale", "rc_civile", "trc", "dommages_ouvrage", "qualibat", "rge", "caces", "amiante_ss4"}


def _il_y_a(jours):
    return aujourdhui() - timedelta(days=jours)


@pytest.fixture
def uploads(tmp_path, monkeypatch):
    import routers.export as export_mod
    import services.file_storage as fs_mod
    monkeypatch.setattr(fs_mod, "UPLOADS_ROOT", tmp_path)
    monkeypatch.setattr(export_mod, "UPLOADS_ROOT", tmp_path)
    return tmp_path


def _piece(db, uploads, org_id, id_, type_, *, category="documents_legaux", status="unverified", **dates):
    fichier = uploads / f"organizations/{org_id}/vault/{id_}.pdf"
    fichier.parent.mkdir(parents=True, exist_ok=True)
    fichier.write_bytes(b"%PDF-1.4 inventee")
    db.add(Document(id=id_, organization_id=org_id, type=type_, category=category, status=status, file_name=f"{id_}.pdf",
                    file_url=f"/uploads/organizations/{org_id}/vault/{id_}.pdf", uploaded_at=datetime.utcnow(), **dates))
    db.commit()


def _ligne(db, id_, type_, document_id=None, status="manquant"):
    if db.get(Project, PID) is None:
        db.add(Project(id=PID, organization_id="org-test-1", name="AO Grèbes"))
    db.add(ChecklistItem(id=id_, project_id=PID, document_type_required=type_, source_kind="vault", document_group="fournir",
                         linked_document_id=document_id, status=status, details=f"Pièce {id_}"))
    db.commit()


def _lire(client, chemin="checklist"):
    r = client.get(f"/api/projects/{PID}/{chemin}")
    assert r.status_code == 200, r.text
    corps = r.json()
    return {i["id"]: i for i in (corps if isinstance(corps, list) else corps["checklist_items"])}


def _noms_du_zip(client):
    r = client.get(f"/api/projects/{PID}/export/zip")
    assert r.status_code == 200, r.text
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        return [n.rsplit("/", 1)[-1] for n in z.namelist() if not n.endswith("/")]


# ── La règle ─────────────────────────────────────────────────────────────────

def test_chaque_type_de_piece_a_sa_regle_de_date():
    """Un type ajouté au coffre-fort dit comment il se date : jamais « à confirmer » faute d'y avoir pensé."""
    from services.vault_classifier import TYPES_SANS_DATE_DE_FIN, VALIDITY_MONTHS_BY_TYPE

    assert TYPES_SANS_DATE_DE_FIN == set(SANS_DATE)
    familles = [TYPES_SANS_DATE_DE_FIN, set(VALIDITY_MONTHS_BY_TYPE), A_DATE_DE_FIN, {"autre"}]
    assert sorted(t for famille in familles for t in famille) == sorted(DOCUMENT_TYPES)


@pytest.mark.parametrize("type_", SANS_DATE)
def test_une_piece_sans_date_de_fin_est_prete_des_qu_elle_est_reconnue(type_):
    from services.vault_classifier import compute_document_status

    assert compute_document_status(type_, None) == "valid"
    # une date saisie quand même compte : un pouvoir donné jusqu'à un jour précis
    assert compute_document_status(type_, _il_y_a(1)) == "expired"
    assert compute_document_status(type_, aujourdhui() + timedelta(days=10)) == "expiring_soon"


@pytest.mark.parametrize("type_", ["chiffre_affaires", "effectifs"])
def test_une_declaration_annuelle_se_refait_chaque_annee(type_):
    """Trois derniers exercices, trois dernières années (arrêté du 22 mars 2019, art. 2 et 3) : celle de l'an passé ne va plus."""
    from services.vault_classifier import compute_document_status, effective_expiry_date

    assert compute_document_status(type_, None) == "unverified"
    assert compute_document_status(type_, None, issued_date=_il_y_a(60)) == "valid"
    assert compute_document_status(type_, None, issued_date=_il_y_a(400)) == "expired"
    assert effective_expiry_date(type_, None, date(2026, 3, 15)) == date(2027, 3, 15)


def test_une_piece_deja_au_coffre_devient_prete_sans_attendre_la_nuit(client, db_session, test_org, uploads):
    _piece(db_session, uploads, test_org.id, "rib", "rib")
    _piece(db_session, uploads, test_org.id, "decennale", "decennale")
    _piece(db_session, uploads, test_org.id, "scan", "autre", category="unclassified", status="unclassified")
    _piece(db_session, uploads, test_org.id, "rangee", "autre", category="autres", status="unclassified")
    lus = {d["id"]: d["status"] for d in client.get("/api/documents").json()}
    assert lus == {"rib": "valid", "decennale": "unverified", "scan": "unclassified", "rangee": "valid"}

    from services.expiry_checker import refresh_organization_statuses
    refresh_organization_statuses(test_org.id, db_session)
    db_session.expire_all()
    assert {d.id: d.status for d in db_session.query(Document)} == lus, "le passage de nuit écrit la même chose"


# ── La ligne d'un dossier ────────────────────────────────────────────────────

def test_un_rib_du_coffre_est_pret_dans_le_dossier(client, db_session, test_org, uploads):
    _piece(db_session, uploads, test_org.id, "rib", "rib")
    db_session.add(Project(id=PID, organization_id=test_org.id, name="AO Grèbes"))
    db_session.add(ComplianceItem(project_id=PID, exigence_text="Joindre un relevé d'identité bancaire", category="candidature",
                                  priority="obligatoire", status="non_couvert", lot="_commun"))
    db_session.commit()
    from services.checklist_builder import generate_checklist_from_db
    generate_checklist_from_db(db_session, PID, test_org.id)

    (ligne,) = _lire(client).values()
    assert (ligne["document_type_required"], ligne["linked_document_id"], ligne["status"]) == ("rib", "rib", "present")
    assert ligne["jointe"] is True and ligne["valable_jusqu_au"] is None


def test_une_piece_que_synorix_ne_connait_pas_est_prete_une_fois_choisie(client, db_session, test_org, uploads):
    _piece(db_session, uploads, test_org.id, "certificat", "autre", category="unclassified", status="unclassified")
    _ligne(db_session, "l-certificat", "autre")
    _ligne(db_session, "l-pouvoir", "pouvoir")
    _ligne(db_session, "l-materiel", "moyens_materiels")        # une déclaration de matériel n'a pas de date de fin
    _ligne(db_session, "l-urssaf", "urssaf")

    for ligne, attendu in (("l-certificat", "present"), ("l-pouvoir", "present"), ("l-materiel", "present"), ("l-urssaf", "warning")):
        r = client.put(f"/api/projects/{PID}/checklist/{ligne}/link", json={"document_id": "certificat"})
        assert r.status_code == 200 and r.json()["status"] == attendu, (ligne, r.text)
    # relue, refusée puis reprise : la réponse est la même
    assert {i: l["status"] for i, l in _lire(client).items()} == {
        "l-certificat": "present", "l-pouvoir": "present", "l-materiel": "present", "l-urssaf": "warning"}
    for non in (True, False):
        r = client.post(f"/api/projects/{PID}/checklist/l-certificat/non-concerne", json={"non_concerne": non})
    assert r.json()["status"] == "present"


def test_une_piece_inconnue_dont_la_date_est_passee_ne_part_pas(client, db_session, test_org, uploads):
    _piece(db_session, uploads, test_org.id, "certificat", "autre", category="unclassified", status="unclassified",
           expiry_date=_il_y_a(1))
    _ligne(db_session, "l-certificat", "autre", "certificat", "present")
    ligne = _lire(client)["l-certificat"]
    assert ligne["status"] == "expire" and ligne["jointe"] is False
    assert ligne["valable_jusqu_au"] == _il_y_a(1).isoformat()


@pytest.mark.parametrize("ecran", ["checklist", "export/detail"])
def test_une_piece_a_confirmer_part_et_l_ecran_le_dit(client, db_session, test_org, uploads, ecran):
    _piece(db_session, uploads, test_org.id, "decennale", "decennale", category="assurances")
    _piece(db_session, uploads, test_org.id, "fiscale", "fiscal", expiry_date=_il_y_a(3))
    _ligne(db_session, "l-decennale", "decennale", "decennale", "warning")
    _ligne(db_session, "l-fiscale", "fiscal", "fiscale", "expire")
    lignes = _lire(client, ecran)

    assert _noms_du_zip(client) == ["01_decennale.pdf"]
    assert {i: (l["status"], l["jointe"], l["piece_nom"]) for i, l in lignes.items()} == {
        "l-decennale": ("warning", True, "decennale.pdf"), "l-fiscale": ("expire", False, None)}


# ── Dates : saisies, effacées, déduites ──────────────────────────────────────

def test_le_coffre_dit_la_date_de_fin_qu_il_surveille(client, db_session, test_org, uploads):
    _piece(db_session, uploads, test_org.id, "kbis", "kbis", issued_date=date(2026, 1, 31))
    _piece(db_session, uploads, test_org.id, "urssaf", "urssaf", issued_date=_il_y_a(10), expiry_date=date(2027, 6, 1))
    _piece(db_session, uploads, test_org.id, "decennale", "decennale", issued_date=_il_y_a(10))
    lus = {d["id"]: d["valable_jusqu_au"] for d in client.get("/api/documents").json()}
    assert lus == {"kbis": "2026-04-30", "urssaf": "2027-06-01", "decennale": None}


def test_une_date_saisie_par_erreur_s_efface(client, db_session, test_org, uploads):
    _piece(db_session, uploads, test_org.id, "rib", "rib", status="expired", issued_date=_il_y_a(5), expiry_date=_il_y_a(1))
    r = client.patch("/api/documents/rib", json={"expiry_date": None})
    assert r.status_code == 200, r.text
    assert (r.json()["status"], r.json()["expiry_date"]) == ("valid", None)
    assert r.json()["issued_date"] == _il_y_a(5).isoformat(), "ce qui n'est pas envoyé ne change pas"


@pytest.mark.parametrize("dates, refus", [
    ({"issued_date": "2026-05-04", "expiry_date": "2026-05-03"}, "vient avant sa date d’émission"),
    ({"expiry_date": "2026-01-31"}, "vient avant sa date d’émission"),          # contre l'émission déjà connue
    ({"issued_date": "2062-05-04", "expiry_date": None}, "dans le futur"),
])
def test_une_date_impossible_est_refusee_et_rien_ne_change(client, db_session, test_org, uploads, dates, refus):
    _piece(db_session, uploads, test_org.id, "attestation", "decennale", issued_date=date(2026, 2, 1), expiry_date=date(2027, 1, 31))
    r = client.patch("/api/documents/attestation", json={"type": "trc", **dates})
    assert r.status_code == 422 and refus in r.json()["detail"], r.text
    (piece,) = client.get("/api/documents").json()
    assert (piece["type"], piece["issued_date"], piece["expiry_date"]) == ("decennale", "2026-02-01", "2027-01-31")


def test_une_date_impossible_est_refusee_avant_tout_depot(client, db_session, test_org, uploads):
    r = client.post("/api/documents", files={"file": ("kbis.pdf", b"%PDF-1.4 inventee", "application/pdf")},
                    data={"type": "kbis", "issued_date": (aujourdhui() + timedelta(days=2)).isoformat()})
    assert r.status_code == 422 and "dans le futur" in r.json()["detail"], r.text
    assert client.get("/api/documents").json() == [] and not list(uploads.rglob("*.pdf"))


def test_le_type_d_une_piece_se_corrige_meme_si_ses_dates_d_avant_se_contredisent(client, db_session, test_org, uploads):
    _piece(db_session, uploads, test_org.id, "vieille", "decennale", issued_date=date(2026, 2, 1), expiry_date=date(2026, 1, 31))
    assert client.patch("/api/documents/vieille", json={"type": "rc_civile"}).json()["type"] == "rc_civile"


# ── L'interface dit les mêmes règles ─────────────────────────────────────────

def test_l_interface_range_et_date_les_pieces_comme_le_serveur():
    """Pendant serveur de frontend/src/lib/vault.ts : les types de chaque rubrique, ceux qui n'ont pas de date de fin, les durées
    comptées depuis l'émission, et les types qui répondent à une pièce demandée."""
    from services.checklist_builder import _VAULT_TYPES_FOR
    from services.vault_classifier import TYPE_TO_CATEGORY, TYPES_SANS_DATE_DE_FIN, VALIDITY_MONTHS_BY_TYPE

    ts = (Path(__file__).resolve().parents[2] / "frontend/src/lib/vault.ts").read_text(encoding="utf-8")
    rubriques = re.search(r"CATEGORY_TYPES: [^=]*= \{(.*?)\n\}", ts, re.S)[1]
    front = {t: rubrique for rubrique, types in re.findall(r"(\w+): \[([^]]*)\]", rubriques) for t in re.findall(r"'(\w+)'", types)}
    assert front == TYPE_TO_CATEGORY and set(front) == set(DOCUMENT_TYPES)
    mois = re.search(r"MOIS_DE_VALIDITE: [^=]*= \{([^}]*)\}", ts)[1]
    assert {t: int(n) for t, n in re.findall(r"(\w+): (\d+)", mois)} == VALIDITY_MONTHS_BY_TYPE
    assert set(re.findall(r"'(\w+)'", re.search(r"SANS_DATE_DE_FIN: [^=]*= \[([^]]*)\]", ts)[1])) == TYPES_SANS_DATE_DE_FIN
    demande, plusieurs = re.search(r"demande === '(\w+)' \? \[([^]]*)\] : \[demande\]", ts).groups()
    assert {t: v for t, v in _VAULT_TYPES_FOR.items() if v != [t]} == {demande: re.findall(r"'(\w+)'", plusieurs)}
