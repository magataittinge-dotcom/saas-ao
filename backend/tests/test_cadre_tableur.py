"""Le cadre de réponse en tableur, du dossier au fichier remis : sa ligne dans la liste des pièces, le fichier rempli dans l'archive, et
le même à télécharger seul. L'entreprise peut toujours déposer le sien. Données inventées."""
import io
import zipfile
from unittest.mock import patch

import pytest
from openpyxl import load_workbook

from models.checklist_item import ChecklistItem
from models.compliance_item import ComplianceItem
from models.memoire import MemoireTechnique
from models.organization import Organization
from models.project import Project, ProjectDocument
from routers import export
from services import file_storage
from services.checklist_builder import generate_checklist_from_db
from services.libreoffice_isole import PdfConversionError
from services.pdf_export import soffice_available
from tests.cadre_fabrique import A_COMPLETER, CRT, cadre, contenu, tableur

AO = "ao-crt"
URL = f"/api/projects/{AO}"
NOM = "Annexe 1 - CRT (Lot 2).xlsx"
CONSIGNE = "Le candidat remplit ce cadre ou y indique les renvois à son mémoire."
REGLEMENT = "Règlement de la consultation. Le candidat remet le cadre de réponse technique de l'annexe 1."
reel = pytest.mark.skipif(not soffice_available(), reason="LibreOffice absent de cet environnement")


@pytest.fixture
def ao(client, db_session, test_org, tmp_path, monkeypatch):
    """Un AO analysé. `ao.piece(…)` y range une pièce, `ao.memoire()` y pose le mémoire rédigé, `ao.ligne()` lit la ligne du cadre."""
    for module in (export, file_storage):
        monkeypatch.setattr(module, "UPLOADS_ROOT", tmp_path)
    monkeypatch.setattr("routers.candidature.UPLOADS_ROOT", tmp_path)
    monkeypatch.setattr("routers.memoire.generate_location_map", lambda *a, **k: (None, None))
    db_session.add(Project(id=AO, organization_id=test_org.id, name="Groupe scolaire inventé", processing_status="ready", current_step=5,
                           selected_lot="lot2", selected_lot_name="Lot 2 : Maçonnerie", critical_fields={"lot2": {}},
                           lots_detectes=[{"id": "lot1", "nom": "Lot 1 : Peinture"}, {"id": "lot2", "nom": "Lot 2 : Maçonnerie"}]))
    db_session.flush()
    for id_, texte, extrait, nom in (("ex-memoire", "Remettre un mémoire technique", "5.1 un mémoire technique", "Mémoire technique"),
                                     ("ex-crt", "Remettre le cadre de réponse technique", "le cadre de réponse technique (CRT) en annexe 1", "Cadre de réponse")):
        db_session.add(ComplianceItem(id=id_, project_id=AO, exigence_text=texte, category="offre", priority="obligatoire", status="non_couvert",
                                      lot="_commun", source_document="RC.pdf", source_page=9, source_excerpt=extrait,
                                      piece={"type": "memoire_technique", "nom": nom, "quand": "depot", "si": None}))
    db_session.commit()

    class Ao:
        db = db_session

        def piece(self, nom=NOM, octets=None, *, type_="cadre_reponse", texte=None, lots=("all",)):
            (tmp_path / nom).write_bytes(tableur() if octets is None else octets)
            db_session.add(ProjectDocument(id=nom, project_id=AO, type=type_, file_url=f"/uploads/{nom}", file_name=nom, related_lots=list(lots),
                                           extracted_text=texte or "\n".join([CONSIGNE, *(t for r in CRT for t in r if t)])))
            db_session.commit()
            generate_checklist_from_db(db_session, AO, test_org.id)

        def memoire(self, **plus):
            db_session.add(MemoireTechnique(id="mt", project_id=AO, lot="lot2", content_json=contenu(**plus), version=1))
            db_session.commit()

        def lignes(self) -> list[dict]:
            return [l for l in _lire("/checklist") if l["document_type_required"] == "cadre_reponse"]

        def ligne(self) -> dict:
            [ligne] = self.lignes()
            return ligne

    def _lire(chemin):
        r = client.get(URL + chemin)
        assert r.status_code == 200, r.text
        return r.json()
    ao = Ao()
    ao.lire = _lire
    return ao


@pytest.fixture
def pdf(monkeypatch):
    """`pdf()` : la conversion du mémoire rend un PDF dont chaque partie tient sur les pages dites ; `pdf(raison)` : elle échoue."""
    def regler(raison=None):
        def convertir(docx):
            if raison:
                raise PdfConversionError("LibreOffice est occupé.", raison)
            return b"%PDF-1.7"
        monkeypatch.setattr(export, "docx_to_pdf", convertir)
    monkeypatch.setattr(export, "soffice_available", lambda: True)
    monkeypatch.setattr(export, "pages_des_parties", lambda octets, titres: {t: (3 + n, 4 + n) for n, t in enumerate(titres)})
    regler()
    return regler


def archive(client) -> tuple[dict[str, bytes], str]:
    r = client.get(f"{URL}/export/zip")
    assert r.status_code == 200, r.text
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        return {n.split("/", 1)[1]: z.read(n) for n in z.namelist()}, r.headers["X-Export-Warnings"]


def reponses(octets: bytes) -> list[str]:
    return [r[2] or "" for r in load_workbook(io.BytesIO(octets))["CRT"].iter_rows(min_row=5, max_row=7, values_only=True)]


# ── Sa ligne ──────────────────────────────────────────────────────────────────

def test_avant_la_redaction_le_cadre_est_un_jalon_comme_le_memoire(ao):
    ao.piece()
    ligne = ao.ligne()
    assert (ligne["document_group"], ligne["status"], ligne["details"], ligne["cadre"]) == ("synorix", "non_applicable", "Cadre de réponse", None)
    assert (ligne["source_in_rc"], ligne["source_document"], ligne["source_page"]) == ("le cadre de réponse technique (CRT) en annexe 1", "RC.pdf", 9)
    types = [l["document_type_required"] for l in ao.lire("/checklist")]
    assert types.index("cadre_reponse") == types.index("memoire_technique") + 1


def test_le_memoire_ecrit_le_cadre_est_pret_et_joint(ao):
    ao.piece()
    ao.memoire()
    ligne = ao.ligne()
    assert (ligne["document_group"], ligne["status"], ligne["jointe"], ligne["cadre"]) == ("completer", "present", True, {"remplies": 3, "restantes": []})


def test_des_questions_sans_reponse_laissent_le_cadre_a_l_entreprise(client, ao, pdf):
    ao.piece(octets=tableur([*CRT, ("3", "Certifications", A_COMPLETER, "")]))
    ao.memoire()
    ligne = ao.ligne()
    assert (ligne["status"], ligne["jointe"], ligne["cadre"]) == ("manquant", False, {"remplies": 3, "restantes": ["3 Certifications"]})
    fichiers, avertissements = archive(client)
    assert not any(n.endswith(".xlsx") for n in fichiers)
    r = client.get(f"{URL}/export/cadre/{ligne['id']}")        # prérempli : elle le complète, puis le dépose
    assert r.status_code == 200 and all(t.startswith("Voir") for t in reponses(r.content))


@pytest.mark.parametrize("nom, octets, texte, reglement", [
    ("CRT.xls", None, None, None), ("CRT.xlsx", b"PK", None, None), ("CRT.xlsx", None, "Cadre de réponse. Réponse du candidat", None),
    ("CRT.xlsx", None, None, "Les renvois au mémoire ne sont pas acceptés dans le cadre de réponse."),
    ("CRT.xlsx", tableur([("Question", "Réponse"), ("Chiffre d'affaires", A_COMPLETER)]), None, None),
], ids=["ancien Excel", "abîmé", "renvois non prévus", "renvois refusés par le règlement", "autres questions"])
def test_un_cadre_que_synorix_ne_remplit_pas_reste_a_completer(client, ao, pdf, nom, octets, texte, reglement):
    if reglement:
        ao.piece("RC.pdf", b"%PDF", type_="rc", texte=reglement)
    ao.piece(nom, octets, texte=texte)
    ao.memoire()
    ligne = ao.ligne()
    assert (ligne["document_group"], ligne["status"], ligne["cadre"], ligne["template_project_doc_id"]) == ("completer", "manquant", None, nom)
    r = client.get(f"{URL}/export/cadre/{ligne['id']}")
    assert r.status_code == 409 and "déposez-la remplie" in r.json()["detail"]


def test_un_cadre_en_word_est_le_memoire_il_n_a_pas_de_ligne(ao):
    ao.piece("Cadre.docx", cadre("Moyens humains et matériels", [("",)]))
    assert ao.lignes() == []


def test_un_cadre_par_lot_seul_celui_du_lot_ouvert_est_demande(ao):
    ao.piece("CRT lot 1.xlsx", lots=("1",))
    ao.piece("CRT lot 2.xlsx", lots=("2",))
    assert ao.ligne()["template_project_doc_id"] == "CRT lot 2.xlsx"
    ao.piece("CRT commun.xlsx")
    assert {l["details"] for l in ao.lignes()} == {"Cadre de réponse"}


def test_deux_cadres_du_meme_perimetre_se_disent_par_leur_nom(client, ao, test_org):
    ao.piece("CRT technique.xlsx")
    ao.piece("CRT environnement.xlsx")
    lignes = {l["details"]: l["id"] for l in ao.lignes()}
    assert set(lignes) == {"Cadre de réponse : CRT technique", "Cadre de réponse : CRT environnement"}
    for nom, id_ in lignes.items():
        client.post(f"{URL}/checklist/{id_}/upload-completed", files={"file": (f"{nom[-8:]}.xlsx", io.BytesIO(tableur()), "application/octet-stream")})
    generate_checklist_from_db(ao.db, AO, test_org.id)      # chacun garde le sien
    assert all(l["depot_nom"] == f"{l['details'][-8:]}.xlsx" for l in ao.lignes())


def test_un_dossier_deja_remis_ne_change_plus(ao):
    ao.piece()
    ao.memoire()
    assert ao.ligne()["status"] == "present"
    ao.db.query(MemoireTechnique).delete()
    ao.db.get(Project, AO).status = "soumis"
    ao.db.commit()
    assert ao.ligne()["status"] == "present"


# ── Les gestes de l'entreprise ────────────────────────────────────────────────

def test_le_cadre_depose_par_l_entreprise_part_a_la_place(client, ao, pdf):
    ao.piece()
    ao.memoire()
    sien = tableur([(*r[:2], "Ma réponse", "") for r in CRT])
    r = client.post(f"{URL}/checklist/{ao.ligne()['id']}/upload-completed",
                    files={"file": ("CRT rempli.xlsx", io.BytesIO(sien), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert r.status_code == 200, r.text
    ligne = ao.ligne()
    assert (ligne["jointe"], ligne["cadre"], ligne["depot_nom"]) == (True, None, "CRT rempli.xlsx")
    [cadre_remis] = [o for n, o in archive(client)[0].items() if n.endswith(".xlsx")]
    assert reponses(cadre_remis) == ["Ma réponse"] * 3
    assert client.delete(f"{URL}/documents/{ligne['completed_project_doc_id']}").status_code == 204
    assert ao.ligne()["cadre"] == {"remplies": 3, "restantes": []}


def test_non_concerne_tient_apres_la_redaction_et_se_reprend(client, ao, pdf, test_org):
    ao.piece()
    ao.memoire()
    assert client.post(f"{URL}/checklist/{ao.ligne()['id']}/non-concerne", json={"non_concerne": True}).status_code == 200
    generate_checklist_from_db(ao.db, AO, test_org.id)
    assert ao.ligne()["status"] == "non_applicable" and not any(n.endswith(".xlsx") for n in archive(client)[0])


def test_la_liste_refaite_ne_prend_pas_le_jalon_pour_un_choix(ao, test_org):
    ao.piece()
    ao.lire("/checklist")
    ao.memoire()
    generate_checklist_from_db(ao.db, AO, test_org.id)
    assert ao.ligne()["status"] == "present"


# ── Dans l'archive, et seul ───────────────────────────────────────────────────

def test_l_archive_porte_le_cadre_rempli_sous_le_nom_de_l_acheteur(client, ao, pdf):
    ao.piece()
    ao.memoire()
    fichiers, _ = archive(client)
    nom = "02_Offre/02_Annexe_1_-_CRT_Lot_2.xlsx"
    assert sorted(fichiers) == ["02_Offre/01_Memoire_technique.pdf", nom]
    assert reponses(fichiers[nom])[0] == "Voir le mémoire technique, fichier « 01_Memoire_technique.pdf », partie 1.1, pages 4 et 5."
    [annonce] = [p for p in ao.lire("/export/detail")["pieces_zip"] if p["genre"] == "cadre"]
    assert f"02_Offre/{annonce['nom']}" == nom
    r = client.get(f"{URL}/export/cadre/{ao.ligne()['id']}")
    assert r.status_code == 200 and reponses(r.content) == reponses(fichiers[nom])
    assert "Annexe%201%20-%20CRT" in r.headers["Content-Disposition"] and r.headers["Content-Type"].endswith("spreadsheetml.sheet")


def test_sans_pdf_le_cadre_cite_le_word_et_seul_il_attend(client, ao, pdf):
    ao.piece()
    ao.memoire()
    pdf("attente")
    fichiers, _ = archive(client)
    [memoire] = [n.split("/")[1] for n in fichiers if n.endswith(".docx")]
    [rempli] = [o for n, o in fichiers.items() if n.endswith(".xlsx")]
    assert reponses(rempli)[0] == f"Voir le mémoire technique, fichier « {memoire} », partie 1.1."
    r = client.get(f"{URL}/export/cadre/{ao.ligne()['id']}")
    assert r.status_code == 503 and int(r.headers["Retry-After"]) > 0


def test_un_cadre_qui_ne_se_remplit_plus_ne_part_pas_vide(client, ao, pdf):
    ao.piece()
    ao.memoire()
    with patch("services.cadre_excel.remplir", side_effect=export.CadreInadapte("essai")):
        fichiers, avertissements = archive(client)
    assert not any(n.endswith(".xlsx") for n in fichiers) and "remplir et" in avertissements


@reel
def test_les_pages_du_cadre_sont_celles_du_memoire_remis(client, ao):
    from pypdf import PdfReader
    ao.piece()
    ao.memoire()
    fichiers, _ = archive(client)
    [memoire] = [o for n, o in fichiers.items() if n.endswith(".pdf")]
    [rempli] = [o for n, o in fichiers.items() if n.endswith(".xlsx")]
    page = next(n for n, p in enumerate(PdfReader(io.BytesIO(memoire)).pages, 1) if "trois phases" in p.extract_text())
    assert reponses(rempli)[2].split(", ")[-1].startswith(f"page {page}.")


# ── Isolement ─────────────────────────────────────────────────────────────────

def test_le_cadre_d_une_autre_organisation_reste_inconnu(client, ao):
    ao.piece()
    ao.memoire()
    id_ = ao.ligne()["id"]
    ao.db.add(Organization(id="org-voisine", name="Voisine"))
    ao.db.get(Project, AO).organization_id = "org-voisine"
    ao.db.commit()
    assert client.get(f"{URL}/export/cadre/{id_}").status_code == 404


def test_une_ligne_d_un_autre_ao_ou_d_une_autre_piece_n_est_pas_un_cadre(client, ao, test_org):
    ao.piece()
    ao.memoire()
    ao.db.add(Project(id="ao-voisin", organization_id=test_org.id, name="Autre AO", processing_status="ready"))
    ao.db.flush()
    ao.db.add(ChecklistItem(id="ligne-voisine", project_id="ao-voisin", document_type_required="cadre_reponse", details="Cadre", status="present"))
    ao.db.commit()
    [memoire] = [l["id"] for l in ao.lire("/checklist") if l["document_type_required"] == "memoire_technique"]
    for id_ in ("ligne-voisine", memoire, "absente"):
        assert client.get(f"{URL}/export/cadre/{id_}").status_code == 404


def test_sans_memoire_le_cadre_ne_se_telecharge_pas(client, ao):
    ao.piece()
    r = client.get(f"{URL}/export/cadre/{ao.ligne()['id']}")
    assert r.status_code == 409 and "mémoire" in r.json()["detail"]
