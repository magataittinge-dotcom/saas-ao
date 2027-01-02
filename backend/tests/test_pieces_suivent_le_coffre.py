"""La liste d'un dossier suit le coffre-fort : une pièce renouvelée prend sa place dans chaque dossier en cours.

Le client déposait sa nouvelle attestation au coffre-fort ; ses dossiers gardaient l'ancienne, « à renouveler » et laissée hors
du ZIP, jusqu'à ce qu'il la remplace à la main, dossier par dossier. Une pièce arrivée après la liste n'y venait jamais seule.
"""
from datetime import datetime, timedelta

import pytest

from models.checklist_item import ChecklistItem
from models.compliance_item import ComplianceItem
from models.document import Document
from models.organization import Organization
from models.project import Project
from services.heure_paris import aujourdhui
from services.vault_classifier import detect_vault_type
from tests.test_pieces_du_coffre_pretes import PID, _il_y_a, _ligne, _lire, _noms_du_zip, _piece, uploads  # noqa: F401


def _dans(jours):
    return aujourdhui() + timedelta(days=jours)


def _choisir(client, ligne, piece):
    r = client.put(f"/api/projects/{PID}/checklist/{ligne}/link", json={"document_id": piece})
    assert r.status_code == 200, r.text


def _etat(client, id_="l-urssaf", chemin="checklist"):
    ligne = _lire(client, chemin)[id_]
    return ligne["linked_document_id"], ligne["status"], ligne["jointe"]


@pytest.fixture
def renouvelee(db_session, test_org, uploads):
    """Une ligne liée d'office à une attestation passée ; la nouvelle vient d'arriver au coffre-fort."""
    _piece(db_session, uploads, test_org.id, "ancienne", "urssaf", status="valid", expiry_date=_il_y_a(1))
    _ligne(db_session, "l-urssaf", "urssaf", "ancienne", "present")
    _piece(db_session, uploads, test_org.id, "neuve", "urssaf", status="valid", expiry_date=_dans(170))
    for piece in db_session.query(Document):
        piece.file_name = f"URSSAF {piece.id}.pdf"
    db_session.commit()


@pytest.mark.parametrize("chemin", ["checklist", "export/detail"])
def test_la_piece_renouvelee_prend_sa_place(client, db_session, renouvelee, chemin):
    assert _etat(client, chemin=chemin) == ("neuve", "present", True)
    db_session.expire_all()
    assert db_session.get(ChecklistItem, "l-urssaf").linked_document_id == "neuve", "gardée, pas seulement affichée"


def test_le_zip_et_son_controle_prennent_la_piece_renouvelee_sans_relire_l_ecran(client, renouvelee):
    noms = _noms_du_zip(client)
    assert any("neuve" in n for n in noms) and not any("ancienne" in n for n in noms), noms
    assert client.get(f"/api/projects/{PID}/export/controle-fichiers").json()["fichiers"] == len(noms)


def test_celle_qui_finit_bientot_laisse_aussi_sa_place(client, db_session, test_org, uploads):
    _piece(db_session, uploads, test_org.id, "bientot", "kbis", status="valid", issued_date=_il_y_a(85))
    _ligne(db_session, "l-kbis", "kbis", "bientot", "present")
    assert _etat(client, "l-kbis") == ("bientot", "expiration_proche", True)
    _piece(db_session, uploads, test_org.id, "neuf", "kbis", status="valid", issued_date=_il_y_a(1))
    assert _etat(client, "l-kbis") == ("neuf", "present", True)


def test_une_ligne_vide_prend_la_piece_deposee_au_coffre_fort(client, db_session, test_org, uploads):
    _ligne(db_session, "l-urssaf", "urssaf")
    _ligne(db_session, "l-qualif", "qualibat_rge")
    _ligne(db_session, "l-autre", "autre")
    assert _etat(client) == (None, "manquant", False)
    _piece(db_session, uploads, test_org.id, "urssaf", "urssaf", status="valid", expiry_date=_dans(100))
    _piece(db_session, uploads, test_org.id, "rge", "rge", status="valid", expiry_date=_dans(100))
    _piece(db_session, uploads, test_org.id, "divers", "autre", category="autres", status="valid")
    assert _etat(client) == ("urssaf", "present", True)
    assert _etat(client, "l-qualif") == ("rge", "present", True)
    assert _etat(client, "l-autre") == (None, "manquant", False), "une pièce que Synorix ne connaît pas se choisit"


def test_une_piece_sans_date_laisse_sa_place_a_une_piece_datee(client, db_session, test_org, uploads):
    _piece(db_session, uploads, test_org.id, "sans_date", "decennale")
    _ligne(db_session, "l-decennale", "decennale", "sans_date", "warning")
    assert _etat(client, "l-decennale") == ("sans_date", "warning", True)
    _piece(db_session, uploads, test_org.id, "datee", "decennale", status="valid", expiry_date=_dans(200))
    assert _etat(client, "l-decennale") == ("datee", "present", True)


def test_une_assurance_encore_valable_reste_a_sa_place(client, db_session, test_org, uploads):
    """En décembre, l'attestation de l'an prochain est déjà là ; celle de cette année est la seule en vigueur."""
    _piece(db_session, uploads, test_org.id, "cette_annee", "decennale", status="valid", expiry_date=_dans(7))
    _ligne(db_session, "l-decennale", "decennale", "cette_annee", "present")
    _piece(db_session, uploads, test_org.id, "l_an_prochain", "decennale", status="valid", expiry_date=_dans(372))
    assert _etat(client, "l-decennale") == ("cette_annee", "expiration_proche", True)


# ── Le choix du client ───────────────────────────────────────────────────────

def test_le_choix_du_client_tient_tant_que_sa_piece_est_valable(client, db_session, test_org, uploads):
    _piece(db_session, uploads, test_org.id, "choisie", "urssaf", status="valid", expiry_date=_dans(20))
    _piece(db_session, uploads, test_org.id, "plus_longue", "urssaf", status="valid", expiry_date=_dans(170))
    _ligne(db_session, "l-urssaf", "urssaf")
    _choisir(client, "l-urssaf", "choisie")
    assert _etat(client) == ("choisie", "expiration_proche", True)

    ligne = db_session.get(ChecklistItem, "l-urssaf")
    ligne.signature_confirmed = True
    db_session.get(Document, "choisie").expiry_date = _il_y_a(1)
    db_session.commit()
    lue = _lire(client)["l-urssaf"]
    assert (lue["linked_document_id"], lue["status"]) == ("plus_longue", "present")
    assert (lue["depose_le"], lue["depose_par"], lue["signature_confirmed"]) == (None, None, False), "la trace était celle de l'autre pièce"


def test_une_piece_supprimee_du_coffre_fort_laisse_sa_place(client, db_session, test_org, uploads):
    _piece(db_session, uploads, test_org.id, "choisie", "urssaf", status="valid", expiry_date=_dans(170))
    _piece(db_session, uploads, test_org.id, "seconde", "urssaf", status="valid", expiry_date=_dans(90))
    _ligne(db_session, "l-urssaf", "urssaf")
    _choisir(client, "l-urssaf", "choisie")
    assert client.delete("/api/documents/choisie").status_code == 204
    assert _etat(client) == ("seconde", "present", True)


def test_actualiser_garde_le_choix_du_client_et_suit_le_coffre_fort(client, db_session, test_org, uploads):
    db_session.add(Project(id=PID, organization_id=test_org.id, name="AO Grèbes"))
    for texte in ("Fournir une attestation de vigilance URSSAF", "Joindre un extrait Kbis de moins de trois mois"):
        db_session.add(ComplianceItem(project_id=PID, exigence_text=texte, category="candidature", priority="obligatoire",
                                      status="non_couvert", lot="_commun"))
    db_session.commit()
    _piece(db_session, uploads, test_org.id, "urssaf_choisie", "urssaf", status="valid", expiry_date=_dans(40))
    _piece(db_session, uploads, test_org.id, "kbis_ancien", "kbis", status="valid", issued_date=_il_y_a(40))
    par_type = {l["document_type_required"]: l for l in _lire(client).values()}
    _choisir(client, par_type["urssaf"]["id"], "urssaf_choisie")
    _piece(db_session, uploads, test_org.id, "urssaf_neuve", "urssaf", status="valid", expiry_date=_dans(170))
    _piece(db_session, uploads, test_org.id, "kbis_neuf", "kbis", status="valid", issued_date=_il_y_a(1))

    assert client.post(f"/api/projects/{PID}/checklist/regenerate").status_code == 200
    db_session.expire_all()
    lignes = {l.document_type_required: l for l in db_session.query(ChecklistItem).filter_by(project_id=PID)}
    assert (lignes["urssaf"].linked_document_id, lignes["kbis"].linked_document_id) == ("urssaf_choisie", "kbis_neuf")
    assert lignes["urssaf"].depose_le is not None and lignes["kbis"].depose_le is None


def test_actualiser_un_dossier_deja_remis_garde_ses_pieces(client, db_session, test_org, uploads):
    db_session.add(Project(id=PID, organization_id=test_org.id, name="AO Grèbes"))
    db_session.add(ComplianceItem(project_id=PID, exigence_text="Joindre un extrait Kbis de moins de trois mois", category="candidature",
                                  priority="obligatoire", status="non_couvert", lot="_commun"))
    db_session.commit()
    _piece(db_session, uploads, test_org.id, "kbis_remis", "kbis", status="valid", issued_date=_il_y_a(40))
    assert [l["linked_document_id"] for l in _lire(client).values() if l["document_type_required"] == "kbis"] == ["kbis_remis"]
    db_session.get(Project, PID).status = "soumis"
    db_session.commit()
    _piece(db_session, uploads, test_org.id, "kbis_neuf", "kbis", status="valid", issued_date=_il_y_a(1))

    assert client.post(f"/api/projects/{PID}/checklist/regenerate").status_code == 200
    db_session.expire_all()
    assert [l.linked_document_id for l in db_session.query(ChecklistItem).filter_by(document_type_required="kbis")] == ["kbis_remis"]


def test_une_piece_de_nouveau_concernee_reprend_celle_du_coffre_fort(client, db_session, test_org, uploads):
    _ligne(db_session, "l-urssaf", "urssaf", status="non_applicable")
    _piece(db_session, uploads, test_org.id, "urssaf", "urssaf", status="valid", expiry_date=_dans(100))
    assert _etat(client) == (None, "non_applicable", False)
    r = client.post(f"/api/projects/{PID}/checklist/l-urssaf/non-concerne", json={"non_concerne": False})
    assert (r.json()["linked_document_id"], r.json()["status"]) == ("urssaf", "present")


# ── Les limites ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("statut", ["soumis", "gagné", "perdu"])
def test_un_dossier_deja_remis_garde_ses_pieces(client, db_session, renouvelee, statut):
    """Ce sont celles qui sont parties chez l'acheteur."""
    db_session.get(Project, PID).status = statut
    db_session.commit()
    assert _etat(client)[0] == "ancienne"
    assert _etat(client, chemin="export/detail")[0] == "ancienne"
    for non_concerne in (True, False):
        r = client.post(f"/api/projects/{PID}/checklist/l-urssaf/non-concerne", json={"non_concerne": non_concerne})
    assert r.json()["linked_document_id"] == "ancienne", "écartée par erreur, puis reprise"


def test_jamais_la_piece_d_une_autre_entreprise(client, db_session, test_org, uploads):
    db_session.add(Organization(id="org-voisine", name="Voisine BTP"))
    db_session.commit()
    _piece(db_session, uploads, "org-voisine", "voisine", "urssaf", status="valid", expiry_date=_dans(170))
    _piece(db_session, uploads, test_org.id, "jetee", "urssaf", status="valid", expiry_date=_dans(170), deleted_at=datetime.utcnow())
    _ligne(db_session, "l-urssaf", "urssaf")
    assert _etat(client) == (None, "manquant", False)
    assert not any("voisine" in n or "jetee" in n for n in _noms_du_zip(client))


# ── Le certificat qui répond à la demande ────────────────────────────────────

@pytest.mark.parametrize("demande, fichier, jointe", [
    ("Certificats de qualification professionnelle", "qualibat.pdf", True),
    ("Certificat QUALIBAT 2181 ou équivalent", "qualibat.pdf", True),
    ("Certifications SS3", "qualibat.pdf", False),                           # Finistère : l'écran Décider la disait demandée, la liste la disait jointe
    ("Certifications SS3", "Certificat amiante sous-section 3.pdf", True),
    ("Habilitations AIPR et CATEC", "qualibat.pdf", False),                  # Le Relecq-Kerhuon
    ("Certificats de qualification FNTP ou équivalents", "qualibat.pdf", False),
    ("Certificats de qualification FNTP ou équivalents", "FNTP 5121.pdf", True),
    ("Certificats de qualification professionnelle et titres d'habilitation électrique", "qualibat.pdf", True),
])
def test_une_qualibat_ne_repond_pas_a_une_autre_habilitation(client, db_session, test_org, uploads, demande, fichier, jointe):
    _piece(db_session, uploads, test_org.id, "certificat", "qualibat", status="valid", expiry_date=_dans(200))
    for deja in ("certificat", None):                                         # liée d'office par une version d'avant, ou pas encore
        _ligne(db_session, f"l-{deja}", "qualibat_rge", deja, "present" if deja else "manquant")
        db_session.get(ChecklistItem, f"l-{deja}").details = demande
    db_session.get(Document, "certificat").file_name = fichier
    db_session.commit()
    attendu = ("certificat", "present", True) if jointe else (None, "manquant", False)
    assert [_etat(client, f"l-{deja}") for deja in ("certificat", None)] == [attendu, attendu]


def test_le_certificat_choisi_par_le_client_reste(client, db_session, test_org, uploads):
    _piece(db_session, uploads, test_org.id, "certificat", "qualibat", status="valid", expiry_date=_dans(200))
    _ligne(db_session, "l-aipr", "qualibat_rge", None, "manquant")
    db_session.get(ChecklistItem, "l-aipr").details = "Habilitations AIPR et CATEC"
    db_session.commit()
    _choisir(client, "l-aipr", "certificat")
    assert _etat(client, "l-aipr") == ("certificat", "present", True)


@pytest.mark.parametrize("fichier, type_", [("Attestation_amiante_SS3.pdf", "autre"), ("amiante_ss3_ss4.pdf", "amiante_ss4"), ("Amiante sous-section 3 et 4.pdf", "amiante_ss4"),
                                            ("amiante.pdf", "amiante_ss4")])
def test_une_attestation_ss3_ne_se_range_pas_en_ss4(fichier, type_):
    assert detect_vault_type(fichier) == type_
