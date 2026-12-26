"""Mes AO compte les pièces d'un dossier comme l'étape Pièces.

La liste ne regardait que les pièces du coffre-fort, à l'état où le dernier passage dans le dossier les avait laissées : un Kbis
bientôt à renouveler y restait « à joindre », une pièce facultative aussi, un DC1 ou un tableau de prix n'y étaient jamais, et une
attestation renouvelée n'y paraissait qu'après avoir rouvert le dossier.
"""
import json
from datetime import date, timedelta
from pathlib import Path

import pytest
from sqlalchemy import event

from database import engine
from models.checklist_item import ChecklistItem
from models.organization import Organization
from models.project import Project, ProjectDocument
from schemas.compliance import ChecklistItemResponse
from services.avancement_ao import etat_de_la_piece
from services.heure_paris import aujourdhui
from tests.test_pieces_du_coffre_pretes import PID, _il_y_a, _ligne, _lire, _piece, uploads  # noqa: F401

CAS = json.loads((Path(__file__).parents[2] / "frontend/tests/statuts-pieces.json").read_text(encoding="utf-8"))
LIGNE = {"document_type_required": "urssaf", "source_kind": "vault", "document_group": "fournir", "status": "manquant", "source_in_rc": None,
         "signature_confirmed": False, "linked_document_id": None, "completed_project_doc_id": None}
LUE = {"obligation": "obligatoire", "phase": "depot", "signature_required": False, "a_relire": False}
RIEN = {"total": 0, "pretes": 0, "a_joindre": 0, "a_renouveler": 0, "a_confirmer": 0, "a_relire": 0, "tableaux_a_remplir": 0, "tableaux_a_relire": 0}


def _jour(texte):
    return date.fromisoformat(texte) if texte else None


def _pieces(client):
    r = client.get("/api/projects")
    assert r.status_code == 200, r.text
    return next(p for p in r.json() if p["id"] == PID)["avancement"]["pieces"]


def _formulaire(db, id_, type_, status, groupe="completer", rc=None, depose=True):
    if depose:
        db.add(ProjectDocument(id=f"d-{id_}", project_id=PID, type="autre", file_name=f"{id_}.pdf", file_url=f"/uploads/{id_}.pdf",
                               is_user_completed=True))
        db.flush()
    db.add(ChecklistItem(id=id_, project_id=PID, document_type_required=type_, source_kind="dce_template", document_group=groupe,
                         completed_project_doc_id=f"d-{id_}" if depose else None, status=status, details=id_, source_in_rc=rc))
    db.commit()


@pytest.mark.parametrize("cas", CAS, ids=lambda c: c["cas"])
def test_la_regle_est_celle_de_l_ecran(cas):
    """Les mêmes cas sont lus par `frontend/tests/statuts-pieces.test.tsx`, qui y applique `statutPiece`."""
    ligne = ChecklistItemResponse(id="l", project_id="p", **{"details": "Pièce", **LIGNE, **cas["ligne"]})
    assert {cle: getattr(ligne, cle) for cle in LUE} == {**LUE, **{c: v for c, v in cas["lue"].items() if c != "jointe"}}
    assert etat_de_la_piece(ligne, _jour(cas.get("fin")), _jour(cas.get("remise"))) == cas["code"]


@pytest.fixture
def dossier(db_session, test_org, uploads):
    """Une pièce de chaque sorte, pour une remise dans 30 jours."""
    db = db_session
    db.add(Project(id=PID, organization_id=test_org.id, name="AO Grèbes", status="en_cours", deadline=aujourdhui() + timedelta(days=30)))
    db.commit()
    _piece(db, uploads, test_org.id, "kbis", "kbis", status="valid", issued_date=_il_y_a(5))
    _piece(db, uploads, test_org.id, "urssaf", "urssaf", status="valid", expiry_date=aujourdhui() + timedelta(days=10))
    _piece(db, uploads, test_org.id, "fiscal", "fiscal", status="valid", expiry_date=_il_y_a(3))
    _piece(db, uploads, test_org.id, "decennale", "decennale")
    for type_ in ("kbis", "urssaf", "fiscal", "decennale", "caces"):
        _ligne(db, f"l-{type_}", type_)
    _formulaire(db, "l-dc1", "dc1_template", "present", rc="Le DC1 daté et signé.")
    _formulaire(db, "l-dc2", "dc2_template", "warning")
    _formulaire(db, "l-dc4", "dc4_template", "manquant", depose=False)
    _formulaire(db, "l-dpgf", "dpgf_template", "manquant", groupe="workflow", depose=False)
    db.add(ChecklistItem(id="l-memoire", project_id=PID, document_type_required="memoire", source_kind="vault", document_group="synorix",
                         status="non_applicable", details="Mémoire technique"))
    db.commit()


def test_chaque_piece_est_comptee_une_fois_a_sa_place(client, dossier):
    # prête : Kbis ; à joindre : CACES ; à renouveler : URSSAF (finit avant la remise), fiscale (passée) ; à confirmer : décennale sans
    # date, DC1 dont la signature est demandée ; à relire : DC2. Le DC4 (si sous-traitance) n'est pas demandé.
    assert _pieces(client) == {**RIEN, "total": 7, "pretes": 1, "a_joindre": 1, "a_renouveler": 2, "a_confirmer": 2, "a_relire": 1,
                               "tableaux_a_remplir": 1}


def test_sans_date_de_remise_une_piece_valable_est_prete(client, db_session, dossier):
    db_session.get(Project, PID).deadline = None
    db_session.commit()
    pieces = _pieces(client)
    assert (pieces["pretes"], pieces["a_renouveler"]) == (2, 1)


def test_la_piece_arrivee_au_coffre_fort_se_compte_sans_rouvrir_le_dossier(client, db_session, test_org, uploads):
    _ligne(db_session, "l-urssaf", "urssaf")
    assert _pieces(client) == {**RIEN, "total": 1, "a_joindre": 1}
    _piece(db_session, uploads, test_org.id, "neuve", "urssaf", status="valid", expiry_date=aujourdhui() + timedelta(days=170))
    assert _pieces(client) == {**RIEN, "total": 1, "pretes": 1}
    db_session.expire_all()
    assert db_session.get(ChecklistItem, "l-urssaf").linked_document_id is None, "la liste lit, elle n'écrit rien"


def test_un_kbis_qui_aura_trois_mois_avant_la_remise_est_a_renouveler(client, db_session, test_org, uploads):
    _piece(db_session, uploads, test_org.id, "kbis", "kbis", status="valid", issued_date=_il_y_a(80))
    _ligne(db_session, "l-kbis", "kbis", "kbis", "present")
    assert _pieces(client) == {**RIEN, "total": 1, "pretes": 1}
    db_session.get(Project, PID).deadline = aujourdhui() + timedelta(days=30)
    db_session.commit()
    assert _pieces(client) == {**RIEN, "total": 1, "a_renouveler": 1}


@pytest.mark.parametrize("statut", ["soumis", "gagné", "perdu", "sans_suite"])
def test_un_dossier_termine_n_a_plus_de_piece_a_reunir(client, db_session, dossier, statut):
    db_session.get(Project, PID).status = statut
    db_session.commit()
    assert _pieces(client) is None


def test_jamais_la_piece_d_une_autre_entreprise(client, db_session, test_org, uploads):
    db_session.add(Organization(id="org-voisine", name="Voisine BTP"))
    db_session.commit()
    _piece(db_session, uploads, "org-voisine", "voisine", "urssaf", status="valid", expiry_date=aujourdhui() + timedelta(days=170))
    _ligne(db_session, "l-urssaf", "urssaf", "voisine", "present")
    assert _pieces(client) == {**RIEN, "total": 1, "a_joindre": 1}


def test_les_seules_pieces_du_lot_ouvert(client, db_session, test_org, uploads):
    _ligne(db_session, "l-commune", "caces")
    for lot in ("lot1", "lot2"):
        _formulaire(db_session, f"l-dpgf-{lot}", "dpgf_template", "manquant", groupe="workflow", depose=False)
        db_session.get(ChecklistItem, f"l-dpgf-{lot}").lot = lot
    db_session.get(Project, PID).selected_lot = "lot2"
    db_session.commit()
    assert _pieces(client) == {**RIEN, "total": 1, "a_joindre": 1, "tableaux_a_remplir": 1}


def test_les_comptes_se_lisent_en_deux_requetes(client, db_session, dossier):
    """Les lignes, puis le coffre-fort : ni requête par ligne, ni texte lu des pièces."""
    vues = []

    def ecouter(conn, cursor, statement, parameters, context, executemany):
        if "checklist_items" in statement or "FROM documents" in statement or "project_documents" in statement:
            vues.append(statement)

    event.listen(engine, "before_cursor_execute", ecouter)
    try:
        _pieces(client)
    finally:
        event.remove(engine, "before_cursor_execute", ecouter)
    assert len(vues) == 2, vues
    assert not any("extracted_text" in v for v in vues)
