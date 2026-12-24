"""
Tests C12 — workflow DPGF complet + confirmations de signature.

  • Dépôt d'un tableau de prix rempli (DPGF, BPU, DQE) : contrôlé dans sa forme,
    le rapport suit la ligne ; une ligne sans prix le laisse « À relire ».
  • Confirmation « Je confirme avoir signé » persistée et reflétée dans le
    score — demandée pour DC1, DC2, DUME et AE seulement si l'extrait du RC
    l'exige (F32144, F32106 ; AE signé à l'attribution), toujours pour la
    déclaration sur l'honneur (cf. test_signature_formulaires).
"""
import io

import pytest
from openpyxl import Workbook

import routers.candidature as candidature_mod
from models.checklist_item import ChecklistItem
from models.project import Project, ProjectDocument
from tests.pdf_fabrique import pdf_texte


@pytest.fixture(autouse=True)
def no_rate_limit(monkeypatch):
    monkeypatch.setattr(candidature_mod.limiter, "enabled", False, raising=False)


@pytest.fixture
def patched_uploads(tmp_path, monkeypatch):
    monkeypatch.setattr(candidature_mod, "UPLOADS_ROOT", tmp_path)
    return tmp_path


def _dpgf_xlsx(rows) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.append(["Désignation", "Unité", "Quantité", "Prix unitaire HT", "Total HT"])
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _setup_template_item(db, org_id, pid="proj-c12", template_type="dpgf_template"):
    p = Project(id=pid, organization_id=org_id, name=f"AO {pid}")
    db.add(p)
    template = ProjectDocument(
        project_id=pid, type=template_type,
        file_url=f"/uploads/projects/{pid}/dce/template.xlsx",
        file_name="DPGF_lot2.xlsx",
    )
    db.add(template)
    db.flush()
    item = ChecklistItem(
        project_id=pid, document_type_required=template_type,
        source_kind="dce_template", template_project_doc_id=template.id,
        status="manquant",
    )
    db.add(item)
    db.commit()
    return p, item


def _upload_completed(client, pid, item_id, content: bytes, filename="DPGF_rempli.xlsx"):
    return client.post(
        f"/api/projects/{pid}/checklist/{item_id}/upload-completed",
        files={"file": (filename, content, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )


# ─── DPGF : validation au re-upload ──────────────────────────────────────────

def test_filled_dpgf_gives_present(client, db_session, test_org, patched_uploads):
    p, item = _setup_template_item(db_session, test_org.id)
    content = _dpgf_xlsx([
        ["Échafaudage", "m²", 120, 18.5, 2220.0],
        ["Enduit monocouche", "m²", 350, 42.0, 14700.0],
    ])

    resp = _upload_completed(client, p.id, item.id, content)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert (body["status"], body["motif"]) == ("present", None)
    assert body["tableau"] == {"valid": True, "warnings": [], "notes": [], "total_ht": 16920.0,
                               "nb_lignes": 2, "nb_lignes_remplies": 2, "nb_lignes_vides": 0}


@pytest.mark.parametrize("type_", ["dpgf_template", "bpu_template", "dqe_template"])
def test_chaque_tableau_de_prix_est_controle(client, db_session, test_org, patched_uploads, type_):
    """Un bordereau ou un détail estimatif se déposait « Rempli et vérifié » sans que rien n'ait été lu."""
    p, item = _setup_template_item(db_session, test_org.id, pid=f"proj-{type_[:3]}", template_type=type_)
    trame = _dpgf_xlsx([["Échafaudage", "m²", 120, None, None], ["Enduit monocouche", "m²", 350, None, None]])
    assert _upload_completed(client, p.id, item.id, trame).json()["a_relire"] is True

    lue = next(l for l in client.get(f"/api/projects/{p.id}/checklist").json() if l["id"] == item.id)
    assert lue["motif"] == "Aucun prix dans ce tableau : ce fichier est peut-être la trame de l'acheteur, pas votre version remplie"
    assert (lue["tableau"]["nb_lignes"], lue["tableau"]["nb_lignes_vides"]) == (2, 2)


def test_dpgf_with_empty_lines_gives_warning_with_detail(
    client, db_session, test_org, patched_uploads,
):
    p, item = _setup_template_item(db_session, test_org.id)
    content = _dpgf_xlsx([
        ["Échafaudage", "m²", 120, 18.5, 2220.0],
        ["Enduit monocouche", "m²", 350, None, None],   # prix manquant
        ["Nettoyage", "m²", 350, None, None],           # prix manquant
    ])

    resp = _upload_completed(client, p.id, item.id, content)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "warning"
    assert body["motif"] == "2 lignes sans prix : ligne 3 (Enduit monocouche), ligne 4 (Nettoyage)"


def test_un_tableau_de_prix_en_pdf_garde_son_controle_d_identite(client, db_session, test_org, patched_uploads):
    """Les prix d'un PDF ne sont pas vérifiés, et l'écran le dit ; son texte doit toujours porter l'entreprise."""
    p, item = _setup_template_item(db_session, test_org.id)
    sienne = _upload_completed(client, p.id, item.id, pdf_texte(["DPGF", "Synorix Test BTP", "Total HT 16 920,00"]), "DPGF.pdf").json()
    assert (sienne["status"], sienne["motif"], sienne["tableau"]["nb_lignes"]) == ("present", None, 0)
    assert "la forme n'est pas vérifiée" in sienne["tableau"]["notes"][0]
    autre = _upload_completed(client, p.id, item.id, pdf_texte(["DPGF", "Une autre raison sociale", "Total HT 1,00"]), "DPGF.pdf").json()
    assert (autre["status"], autre["tableau"]["valid"]) == ("warning", True) and autre["motif"]


def test_non_dpgf_template_untouched_by_checker(client, db_session, test_org, patched_uploads):
    """Un DC1 complété ne passe pas par le contrôle DPGF."""
    p, item = _setup_template_item(db_session, test_org.id, pid="proj-c12b", template_type="dc1_template")

    # B7 : un PDF rempli n'est « prêt » que s'il porte la raison sociale (ou le SIRET) du profil.
    pdf = pdf_texte(["DC1 — Lettre de candidature", "Candidat : Synorix Test BTP"])
    resp = _upload_completed(client, p.id, item.id, pdf, filename="DC1_signe.pdf")
    assert resp.status_code == 200
    assert resp.json()["status"] == "present"


# ─── Confirmations de signature ──────────────────────────────────────────────

def test_signature_confirmation_persists(client, db_session, test_org, patched_uploads):
    p, item = _setup_template_item(db_session, test_org.id, pid="proj-c12c", template_type="acte_engagement_template")

    resp = client.patch(
        f"/api/projects/{p.id}/checklist/{item.id}",
        json={"signature_confirmed": True},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["signature_confirmed"] is True

    db_session.expire_all()
    assert db_session.query(ChecklistItem).filter(
        ChecklistItem.id == item.id,
    ).first().signature_confirmed is True


def test_score_ae_non_signe_conforme_sauf_si_le_rc_l_exige(db_session, test_org):
    """L'AE se signe à l'attribution (ATTRI1, R17445) : sans exigence du RC,
    il compte conforme sans la case ; si l'extrait du RC l'exige, la case
    reste demandée."""
    from services.ai.checklist_matcher import conformity_score

    class _Item:
        def __init__(self, status, doc_type="urssaf", signed=False, kind="vault", extrait=None):
            self.status = status
            self.document_type_required = doc_type
            self.signature_confirmed = signed
            self.source_kind = kind
            self.source_in_rc = extrait

    exige = "L'acte d'engagement sera daté et signé par le candidat."
    items = [
        _Item("present"),                                                    # vault ✓
        _Item("present", "acte_engagement_template", kind="dce_template"),   # AE, rien au RC ✓
        _Item("present", "acte_engagement_template", kind="dce_template", extrait=exige),  # ✗
        _Item("present", "dc1_template", signed=True, kind="dce_template"),  # DC1 ✓
    ]
    assert conformity_score(items) == {"conformes": 3, "total": 4}


def test_score_counts_unsigned_declaration_honneur_as_non_conforme(db_session, test_org):
    """Audit #4 — la case « signé » était affichée au front pour la
    déclaration sur l'honneur mais le score backend ne l'exigeait pas."""
    from services.ai.checklist_matcher import conformity_score

    class _Item:
        def __init__(self, status, doc_type="urssaf", signed=False, kind="vault"):
            self.status = status
            self.document_type_required = doc_type
            self.signature_confirmed = signed
            self.source_kind = kind

    items = [
        _Item("present", "declaration_honneur", signed=False, kind="dce_template"),
        _Item("present", "declaration_honneur", signed=True, kind="dce_template"),
    ]
    # Non signée → non conforme ; signée → conforme.
    assert conformity_score(items) == {"conformes": 1, "total": 2}


def test_score_dc2_signature_seulement_si_le_rc_l_exige(db_session, test_org):
    """DC2 : la réglementation n'impose pas la signature (F32144, F32106) ;
    la case n'est demandée que si l'extrait du RC l'exige."""
    from services.ai.checklist_matcher import conformity_score

    class _Item:
        def __init__(self, status, doc_type="urssaf", signed=False, kind="vault", extrait=None):
            self.status = status
            self.document_type_required = doc_type
            self.signature_confirmed = signed
            self.source_kind = kind
            self.source_in_rc = extrait

    exige = "Le formulaire DC2 dûment complété et signé."
    items = [
        _Item("present", "dc2_template", signed=False, kind="dce_template"),                  # ✓
        _Item("present", "dc2_template", signed=False, kind="dce_template", extrait=exige),   # ✗
        _Item("present", "dc2_template", signed=True, kind="dce_template", extrait=exige),    # ✓
    ]
    assert conformity_score(items) == {"conformes": 2, "total": 3}
