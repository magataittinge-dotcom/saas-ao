"""« RC modifié.pdf » déposé à côté de « RC.pdf » : le nom dit la version, et la plus récente l'emporte tant que les deux sont au dossier.

Avant, l'analyse lisait les règlements dans l'ordre du dépôt et gardait le premier qui dit un fait : la date de remise du premier
règlement l'emportait sur celle du règlement modifié. Noms et textes inventés."""
from datetime import date, datetime, timedelta
from types import SimpleNamespace as Faux

import pytest

from models.project import Project, ProjectDocument
from routers import analysis
from services import date_questions, plan_dossier, remise, visite
from services.critical_fields import build_critical_fields, textes_normalises
from services.version_de_piece import plus_recente, recentes_d_abord, version
from tests.test_depot_memes_noms import (  # noqa: F401 — ao : fixture
    CCTP, CCTP_MODIFIE, DOCS, PID, RC, _archive, _contenu, _couples, _pieces, _remplacer, _seule, ao)
from tests.pdf_fabrique import pdf_texte

MODIFIE = pdf_texte(["Règlement de la consultation inventé, modifié"])
LUNDI = datetime(2027, 1, 11, 9)


@pytest.mark.parametrize("nom, piece, rang", [
    ("RC.pdf", "rc.pdf", (0, 0, ())),
    *((nom, "rc.pdf", (0, 1, ())) for nom in (
        "RC modifié.pdf", "RC_MODIF.pdf", "RC mis à jour.pdf", "RC - MAJ.PDF", "RC corrigé.pdf", "RC rectifié.pdf", "RC rectificatif.pdf",
        "RC - Version modifiée.pdf", "Nouveau RC.pdf", "Nouvelle version RC.pdf", "RC nouvelle version.pdf", "RC modifié (1).pdf", "NEW RC.pdf")),
    ("RC modifié le 12-01-2027.pdf", "rc.pdf", (0, 1, (2027, 1, 12))), ("RC modif du 12.01.27.pdf", "rc.pdf", (0, 1, (2027, 1, 12))),
    ("RC modif 2.pdf", "rc.pdf", (0, 2, ())), ("RC modifié n°3.pdf", "rc.pdf", (0, 3, ())),
    ("RC_V2.pdf", "rc.pdf", (2, 0, ())), ("RCv2.pdf", "rc.pdf", (2, 0, ())), ("RC version 10.pdf", "rc.pdf", (10, 0, ())),
    ("Plan façade - indice B.pdf", "plan facade.pdf", (2, 0, ())), ("Plan façade rev3.pdf", "plan facade.pdf", (3, 0, ())),
    ("CCTP V2 modifié - Lot 2.pdf", "cctp lot 2.pdf", (2, 1, ())), ("CCTP - Lot 2.pdf", "cctp lot 2.pdf", (0, 0, ())),
    # ce qui n'est pas une version
    ("Plan nouveau bâtiment.pdf", "plan nouveau batiment.pdf", (0, 0, ())), ("RC2.pdf", "rc2.pdf", (0, 0, ())),
    ("Vue A.pdf", "vue a.pdf", (0, 0, ())), ("Individuel.pdf", "individuel.pdf", (0, 0, ())), ("Plan modifs accès.pdf", "plan modifs acces.pdf", (0, 0, ())),
    ("Modifié.pdf", "modifie.pdf", (0, 0, ())), ("V2.pdf", "v2.pdf", (0, 0, ())), ("", "", (0, 0, ())),
])
def test_le_nom_dit_la_piece_et_sa_version(nom, piece, rang):
    assert version(nom)[:2] == (piece, rang)


@pytest.mark.parametrize("nom, autre, dit", [
    ("RC modifié.pdf", "RC.pdf", True), ("RC.pdf", "RC modifié.pdf", False), ("RC V3.pdf", "RC V2.pdf", True), ("RC V2.pdf", "RC.pdf", True),
    ("RC modifié le 15-01-2027.pdf", "RC modifié le 12-01-2027.pdf", True), ("RC V2 modifié.pdf", "RC V2.pdf", True),
    ("RC modifié.pdf", "CCAP.pdf", None), ("CCTP modifié lot 2.pdf", "CCTP lot 1.pdf", None), ("RC modifié.docx", "RC.pdf", None),
    ("RC modifié.pdf", "RC modifié (2).pdf", None), ("RC (2).pdf", "RC.pdf", None),
    ("RC V1.pdf", "RC modifié.pdf", None), ("RC modifié.pdf", "RC V1.pdf", None),       # rien ne dit lequel a suivi l'autre
])
def test_laquelle_est_la_plus_recente(nom, autre, dit):
    assert plus_recente(nom, autre) is dit


def _piece(nom, jours=0, type_="rc", **plus):
    return Faux(id=nom, file_name=nom, type=type_, uploaded_at=LUNDI + timedelta(days=jours), **plus)


@pytest.mark.parametrize("deposees, lues", [
    ([("RC.pdf", 0), ("RC modifié.pdf", 0)], ["RC modifié.pdf", "RC.pdf"]),
    ([("RC modifié.pdf", 0), ("Règlement.pdf", 3)], ["Règlement.pdf", "RC modifié.pdf"]),       # déposé trois jours plus tard
    ([("RC.pdf", 0), ("RC (2).pdf", 0), ("RC (10).pdf", 0)], ["RC (10).pdf", "RC (2).pdf", "RC.pdf"]),
    ([("RC.pdf", 0), ("Annexe au RC.pdf", 0), ("Avis.pdf", 0)], ["RC.pdf", "Annexe au RC.pdf", "Avis.pdf"]),    # rien ne les départage
])
def test_la_plus_recente_d_abord(deposees, lues):
    assert [p.file_name for p in recentes_d_abord(_piece(*d) for d in deposees)] == lues


# ── Ce que l'analyse et les écrans lisent ────────────────────────────────────

def test_le_reglement_modifie_est_lu_avant_celui_qu_il_corrige():
    """De deux pièces qui disent un même fait, la première lue l'emporte : la remise du règlement modifié, ses critères."""
    texte = {"is_user_completed": False, "related_lots": ["all"], "file_url": ""}
    pieces = [_piece("AE.pdf", type_="acte_engagement_template", extracted_text="Acte", **texte), _piece("RC.pdf", extracted_text="Remise le 12 janvier", **texte),
              _piece("RC modifié.pdf", extracted_text="Remise le 19 janvier", **texte), _piece("CCAP.pdf", type_="ccap", extracted_text="Clauses", **texte)]
    lu, _ = analysis._build_pass1_text(pieces)
    places = [lu.index(nom) for nom in ("RC modifié.pdf", "RC.pdf", "CCAP.pdf", "AE.pdf")]
    assert places == sorted(places)
    assert [doc.file_name for doc, *_ in textes_normalises(pieces, ("ccap", "rc"))] == ["CCAP.pdf", "RC modifié.pdf", "RC.pdf"]


def test_avant_l_analyse_la_remise_et_la_visite_sont_celles_du_reglement_modifie():
    texte = "Règlement de la consultation. Date limite de remise des offres : le {} janvier 2027 à {}h00. Visite obligatoire du site le {} janvier 2027."
    pieces = [_piece("RC.pdf", extracted_text=texte.format(12, 10, 5)), _piece("RC modifié.pdf", extracted_text=texte.format(19, 17, 13))]
    dite, source = remise.du_dossier(pieces)
    assert (dite.jour, dite.heure, source["document"]) == (date(2027, 1, 19), "17h00", "RC modifié.pdf")
    lue = visite.du_dossier(pieces, date(2027, 1, 19))
    assert (lue.jour, lue.source["document"]) == (date(2027, 1, 13), "RC modifié.pdf")


def test_la_date_des_questions_est_celle_du_reglement_modifie(monkeypatch):
    lues = []
    monkeypatch.setattr(date_questions, "trouver_date_questions", lambda pieces, *_: lues.extend(nom for nom, _ in pieces) or {"statut": "absente"})
    build_critical_fields({}, [], [_piece("CCAP.pdf", type_="ccap", extracted_text="a"), _piece("RC.pdf", extracted_text="b"),
                                   _piece("RC V2.pdf", extracted_text="c")])
    assert lues == ["RC V2.pdf", "RC.pdf", "CCAP.pdf"]


def test_le_plan_du_memoire_suit_le_reglement_modifie(db_session, test_org):
    db_session.add(Project(id=PID, organization_id=test_org.id, name="AO"))
    for nom, pages in (("RC.pdf", 20), ("RC modifié.pdf", 30)):
        db_session.add(ProjectDocument(id=f"p{pages}", project_id=PID, type="rc", file_url=f"/uploads/{pages}.pdf", file_name=nom, uploaded_at=LUNDI, related_lots=["all"],
                                       extracted_text=f"Le mémoire technique ne dépassera pas {pages} pages."))
    db_session.commit()
    _, dite = plan_dossier.limites_du_memoire(db_session, db_session.get(Project, PID), "", [])
    assert dite["source"]["document"] == "RC modifié.pdf"


# ── Le dépôt ─────────────────────────────────────────────────────────────────

def test_la_version_modifiee_propose_de_remplacer_l_ancienne(client, db_session, ao):  # noqa: F811
    ancienne = _seule(client, "RC.pdf", RC, "rc")
    nouvelle = _seule(client, "RC modifié.pdf", MODIFIE)
    assert nouvelle["type"] == "rc"
    assert nouvelle["remplacements"] == [{"ancienne": ancienne["id"], "nouvelle": nouvelle["id"], "dit_par_le_nom": True}]
    # une troisième, sous le nom de la seconde : elle remplace les deux
    troisieme = _seule(client, "RC modifié.pdf", CCTP_MODIFIE)
    assert _couples(db_session, troisieme) == [("RC modifié (2).pdf", "RC modifié.pdf"), ("RC modifié (2).pdf", "RC.pdf")]
    client.delete(f"{DOCS}/{troisieme['id']}")
    # déposée après coup, l'ancienne reste l'ancienne
    premiere = _seule(client, "RC (3).pdf", CCTP)
    assert (premiere["id"], nouvelle["id"], True) in [tuple(r.values()) for r in premiere["remplacements"]]


def test_les_deux_versions_dans_la_meme_archive(client, db_session, ao):  # noqa: F811
    """L'acheteur republie tout son dossier, l'ancien règlement compris ; de trois versions, la dernière remplace les deux autres."""
    r = _archive(client, ("RC.pdf", RC), ("RC modifié.pdf", MODIFIE), ("CCTP V1.pdf", CCTP), ("CCTP V2.pdf", CCTP_MODIFIE), ("CCTP V3.pdf", pdf_texte(["v3"])),
                 ("Plan 1.pdf", pdf_texte(["1"])), ("Plan 2.pdf", pdf_texte(["2"])))
    assert _couples(db_session, r) == [("CCTP V3.pdf", "CCTP V1.pdf"), ("CCTP V3.pdf", "CCTP V2.pdf"), ("RC modifié.pdf", "RC.pdf")]
    assert all(remplacement["dit_par_le_nom"] for remplacement in r["remplacements"])
    # les deux gardées, un autre dépôt ne repose pas la question ; l'archive republiée non plus
    assert _seule(client, "Notice.pdf", pdf_texte(["n"]))["remplacements"] == []
    assert _archive(client, ("RC.pdf", RC), ("RC modifié.pdf", MODIFIE))["remplacements"] == []


def test_la_version_modifiee_garde_son_nom_et_reprend_les_sources(client, db_session, ao):  # noqa: F811
    from models.checklist_item import ChecklistItem
    from models.compliance_item import ComplianceItem

    ancienne, nouvelle = _seule(client, "Pièce 3.pdf", RC, "rc"), _seule(client, "Pièce 3 modifiée.pdf", MODIFIE)
    assert nouvelle["type"] != "rc"
    db_session.add(Project(id="autre", organization_id=db_session.get(Project, PID).organization_id, name="Autre"))
    db_session.flush()
    for projet in (PID, "autre"):
        db_session.add_all([ComplianceItem(project_id=projet, exigence_text="Fournir un RIB", source_document=nom) for nom in ("Pièce 3.pdf", "CCAP.pdf")])
        db_session.add(ChecklistItem(project_id=projet, document_type_required="rib", source_kind="vault", status="manquant", source_document="Pièce 3.pdf"))
    db_session.commit()
    assert _remplacer(client, (ancienne["id"], nouvelle["id"])).status_code == 204
    pieces = _pieces(db_session)
    assert {nom: (p.type, _contenu(ao, p)) for nom, p in pieces.items()} == {"Pièce 3 modifiée.pdf": ("rc", MODIFIE)}
    cites = lambda modele, projet: sorted(d for d, in db_session.query(modele.source_document).filter(modele.project_id == projet))   # noqa: E731
    assert cites(ComplianceItem, PID) == ["CCAP.pdf", "Pièce 3 modifiée.pdf"] and cites(ChecklistItem, PID) == ["Pièce 3 modifiée.pdf"]
    assert cites(ComplianceItem, "autre") == ["CCAP.pdf", "Pièce 3.pdf"] and cites(ChecklistItem, "autre") == ["Pièce 3.pdf"]
