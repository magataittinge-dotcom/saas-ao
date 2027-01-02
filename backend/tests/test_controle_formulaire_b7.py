"""B7 — un formulaire rempli, en PDF ou dans un format de traitement de texte, ne compte plus « prêt » sans contrôle.

Règle (fonction pure ``services.controle_formulaire.controle_formulaire_rempli``) : le texte lu dans le fichier déposé
doit contenir la raison sociale OU le SIRET du profil ; sinon la ligne passe « À relire » (statut ``warning``, et
pourquoi dans ``motif``). Un scan sans texte : « À relire » aussi. Jamais bloquant : le fichier part dans le ZIP.
Fichiers et entreprises inventés."""
import io

import docx
import pytest

from models.checklist_item import ChecklistItem
from models.project import Project, ProjectDocument
from services import extraction_processus
from services.controle_formulaire import controle_formulaire_rempli
from services.pdfium_processus import TravailPdfiumEchoue
from tests import odt_fabrique
from tests.pdf_fabrique import pdf_texte
from tests.word97_fabrique import word97

MOTS_INTERDITS = ("manquant", "incomplet", "absent")


def _motif_propre(motif):
    assert motif and all(m not in motif.lower() for m in MOTS_INTERDITS)
    assert "!" not in motif
    return motif


# ─── Règle pure ──────────────────────────────────────────────────────────────

def test_la_raison_sociale_suffit_casse_et_accents_compris():
    texte = "Formulaire DC1\nNom commercial et dénomination sociale : MAÇONNERIE DU BOCAGE\nAdresse : 1 rue X"
    assert controle_formulaire_rempli(texte, raison_sociale="Maçonnerie du Bocage", siret=None) is None


def test_la_forme_juridique_ne_compte_pas():
    texte = "Candidat : Maçonnerie du Bocage, 12 rue des Lilas"
    assert controle_formulaire_rempli(texte, raison_sociale="SARL Maçonnerie du Bocage", siret=None) is None


def test_le_siret_suffit_meme_ecrit_par_groupes():
    texte = "Numéro SIRET : 123 456 789 00012\nDénomination : Autre nom"
    assert controle_formulaire_rempli(texte, raison_sociale="Bocage", siret="12345678900012") is None
    texte_points = "SIRET 123.456.789.00012"
    assert controle_formulaire_rempli(texte_points, raison_sociale="", siret="12345678900012") is None


def test_un_mot_isole_ne_vaut_pas_la_raison_sociale():
    # « bocage » apparaît, mais pas « Maçonnerie du Bocage » en entier
    texte = "Le chantier est situé dans le bocage normand. SIRET : 987 654 321 00098"
    motif = controle_formulaire_rempli(texte, raison_sociale="Maçonnerie du Bocage", siret="12345678900012")
    assert "ni votre raison sociale ni votre SIRET" in _motif_propre(motif)


def test_le_siret_d_une_autre_entreprise_ne_compte_pas():
    texte = "Dénomination : Toiture Martin\nSIRET : 111 222 333 00044"
    motif = controle_formulaire_rempli(texte, raison_sociale="Maçonnerie du Bocage", siret="12345678900012")
    assert motif is not None


def test_un_scan_sans_texte_est_a_relire():
    motif = controle_formulaire_rempli("   \n ", raison_sociale="Maçonnerie du Bocage", siret="12345678900012")
    assert "texte" in _motif_propre(motif).lower()
    motif2 = controle_formulaire_rempli("", raison_sociale="", siret=None)
    assert motif2 == motif


def test_un_profil_sans_raison_sociale_ni_siret_ne_permet_pas_le_controle():
    motif = controle_formulaire_rempli("Dénomination : Maçonnerie du Bocage", raison_sociale="", siret=None)
    assert "Mon entreprise" in _motif_propre(motif)


# ─── Dépôt réel d'un formulaire rempli ───────────────────────────────────────

@pytest.fixture
def uploads(tmp_path, monkeypatch):
    import routers.candidature as candidature
    monkeypatch.setattr(candidature, "UPLOADS_ROOT", tmp_path)
    return tmp_path


def _ligne(db, org_id, pid="p-b7"):
    db.add(Project(id=pid, organization_id=org_id, name="AO B7"))
    db.add(ProjectDocument(id=f"{pid}-tpl", project_id=pid, type="dc1_template",
                           file_url="/uploads/dc1.pdf", file_name="DC1.pdf"))
    db.add(ChecklistItem(id=f"{pid}-l", project_id=pid, document_type_required="dc1_template",
                         source_kind="dce_template", template_project_doc_id=f"{pid}-tpl", status="manquant"))
    db.commit()
    return f"/api/projects/{pid}/checklist/{pid}-l/upload-completed"


def _deposer(client, url, octets, nom="DC1_rempli.pdf"):
    return client.post(url, files={"file": (nom, octets, "application/pdf")})


def test_un_formulaire_au_nom_de_l_entreprise_est_pret(client, db_session, test_org, uploads):
    url = _ligne(db_session, test_org.id)
    r = _deposer(client, url, pdf_texte(["DC1 — Lettre de candidature", "Candidat : SYNORIX TEST BTP"]))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "present"
    assert r.json()["a_relire"] is False


def test_un_formulaire_d_une_autre_entreprise_est_a_relire(client, db_session, test_org, uploads):
    url = _ligne(db_session, test_org.id)
    r = _deposer(client, url, pdf_texte(["DC1 — Lettre de candidature\nCandidat : Toiture Martin"]))
    assert r.status_code == 200, r.text
    corps = r.json()
    assert corps["status"] == "warning" and corps["a_relire"] is True
    assert _motif_propre(corps["motif"]) and corps["depot_nom"] == "DC1_rempli.pdf"
    # la pièce reste déposée : elle part dans le dossier, rien n'est bloqué
    assert corps["completed_project_doc_id"]
    ligne = [l for l in client.get("/api/projects/p-b7/checklist").json() if l["id"] == "p-b7-l"][0]
    assert ligne["a_relire"] is True


def test_un_bordereau_word_complete_se_compare_a_celui_de_l_acheteur(client, db_session, test_org, uploads):
    url = _ligne(db_session, test_org.id)
    prix = [f"Prix {n}. Ce prix rémunère au mètre cube la fourniture et la pose de l'ouvrage numéro {n}." for n in range(1, 9)]
    prix += ["Le responsable qualité sera rattaché à la direction de la qualité"]
    modele, ligne = db_session.get(ProjectDocument, "p-b7-tpl"), db_session.get(ChecklistItem, "p-b7-l")
    modele.type = ligne.document_type_required = "bpu_template"
    modele.extracted_text = "\n".join(prix)
    db_session.commit()

    def depose(lignes):
        document, sortie = docx.Document(), io.BytesIO()
        for texte in lignes:
            document.add_paragraph(texte)
        document.save(sortie)
        corps = _deposer(client, url, sortie.getvalue(), "BPU.docx").json()
        return corps["status"], corps["motif"]

    assert depose([*prix, "Le mètre cube : 120,00 € HT"]) == ("present", None)
    assert depose(prix)[0] == "warning" and "encore le modèle de l’acheteur" in depose(prix)[1]


QUESTIONNAIRE = ("MIEUX VOUS CONNAITRE\nA joindre dans l'offre du candidat\nCitez au moins une mesure mise en place au sein de l'équipe\n"
                 "Mesure n°1\nMesure n°2\nAvez-vous obtenu un label ?\nOUI* NON *")


def _motif(texte, trame=QUESTIONNAIRE, connu=False):
    return controle_formulaire_rempli(texte, raison_sociale="Synorix Test BTP", siret=None, trame=trame, connu=connu)


def test_un_questionnaire_sans_place_pour_le_nom_ne_l_attend_pas():
    """Vu : trois mesures à citer et un label, nulle part le nom de l'entreprise ; rempli, il restait « À relire » faute de ce nom."""
    rempli = QUESTIONNAIRE.replace("Mesure n°1", "Mesure n°1 : référent nommé, annonces d'emploi relues")
    assert _motif(rempli) is None
    for place in ("Raison sociale", "Nom du candidat", "Entreprise : ", "Cachet et signature", "N° SIRET"):
        assert "ni votre raison sociale" in _motif(f"{rempli}\n{place}", f"{QUESTIONNAIRE}\n{place}"), place
    assert "ni votre raison sociale" in _motif(rempli, connu=True)          # un DC2 dont les cases sont des images
    assert "ni votre raison sociale" in _motif(rempli, trame="")            # un modèle qui ne se lit pas ne dit rien


def test_le_modele_depose_tel_quel_se_dit():
    for connu in (True, False):
        assert _motif(f"  {QUESTIONNAIRE}\n\n", connu=connu) == "Ce fichier est encore le modèle de l’acheteur, rien n’y est écrit : remplissez-le, puis déposez-le de nouveau."


def test_le_modele_vierge_depose_sur_sa_ligne_est_a_remplir(client, db_session, test_org, uploads):
    url = _ligne(db_session, test_org.id)
    db_session.get(ProjectDocument, "p-b7-tpl").extracted_text = "DC1 : lettre de candidature\nA - Acheteur\nD - Candidat"
    db_session.commit()
    vierge = _deposer(client, url, pdf_texte(["DC1 : lettre de candidature\nA - Acheteur\nD - Candidat"])).json()
    assert vierge["a_relire"] is True and "encore le modèle" in vierge["motif"]


def test_un_scan_sans_texte_est_a_relire_au_depot(client, db_session, test_org, uploads):
    url = _ligne(db_session, test_org.id)
    r = _deposer(client, url, pdf_texte(["", ""]), nom="DC1_scan.pdf")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "warning" and r.json()["a_relire"] is True


def _docx(candidat):
    document = docx.Document()
    document.add_paragraph("DC1 : lettre de candidature")
    document.add_table(1, 2).rows[0].cells[1].text = candidat
    flux = io.BytesIO()
    document.save(flux)
    return flux.getvalue()


_WORD = {"DC1.docx": _docx, "DC1.doc": lambda candidat: word97(f"DC1 : lettre de candidature\rD - Candidat\x07{candidat}\x07\x1d"),
         "DC1.odt": lambda candidat: odt_fabrique.odt(odt_fabrique.paragraphe("DC1 : lettre de candidature")
                                                      + odt_fabrique.tableau(["D - Candidat", candidat]))}


@pytest.mark.parametrize("nom", _WORD)
def test_un_formulaire_rempli_dans_un_traitement_de_texte_se_controle_aussi(client, db_session, test_org, uploads, nom):
    """Le DC1 du ministère se remplit en Word : au nom d'une autre entreprise, il passait « prêt »."""
    url = _ligne(db_session, test_org.id)
    r = _deposer(client, url, _WORD[nom]("Synorix Test BTP"), nom=nom)
    assert r.status_code == 200 and (r.json()["status"], r.json()["a_relire"]) == ("present", False), r.text
    r = _deposer(client, url, _WORD[nom]("Toiture Martin"), nom=nom)
    assert r.json()["a_relire"] is True and "ni votre raison sociale" in _motif_propre(r.json()["motif"])
    r = _deposer(client, url, _docx("") if nom.endswith("docx") else word97("") if nom.endswith("doc") else odt_fabrique.odt(""), nom=nom)
    assert r.json()["a_relire"] is True


@pytest.mark.parametrize("nom", ["DC1.pdf", "DC1.docx"])
@pytest.mark.parametrize("raison", ["delai", "memoire", "attente"])
def test_un_formulaire_que_le_serveur_n_a_pas_pu_ouvrir_se_depose_quand_meme(client, db_session, test_org, uploads, monkeypatch, nom, raison):
    demandes = []

    def en_panne(*a, **k):
        demandes.append(a)
        raise TravailPdfiumEchoue(raison)
    monkeypatch.setattr(extraction_processus, "pages_du_fichier", en_panne)
    r = _deposer(client, _ligne(db_session, test_org.id), _docx("x") if nom.endswith("docx") else pdf_texte(["x"]), nom=nom)
    assert r.status_code == 200 and r.json()["a_relire"] is True
    assert _motif_propre(r.json()["motif"]).startswith("Synorix n’a pas pu ouvrir ce fichier")
    [(chemin, _nom, pages, attente)] = demandes                 # jamais relu
    assert chemin.is_relative_to(uploads) and (pages, attente) == (30, 30)


def test_un_tableur_n_est_pas_concerne(client, db_session, test_org, uploads):
    """Le contrôle B7 ne vise pas les tableurs ; la DPGF tableur garde son propre contrôle."""
    import io
    import openpyxl
    url = _ligne(db_session, test_org.id)
    wb = openpyxl.Workbook()
    wb.active["A1"] = "Annexe"
    tampon = io.BytesIO()
    wb.save(tampon)
    r = client.post(url, files={"file": ("annexe.xlsx", tampon.getvalue(),
                                         "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "present"


def test_le_controle_lit_le_profil_de_l_organisation_qui_depose(client, db_session, test_org, uploads):
    """Cloisonnement : un formulaire au nom et au SIRET d'une AUTRE organisation de la base reste « À relire »."""
    from models.organization import Organization
    db_session.add(Organization(id="org-b7-autre", name="Toiture Martin", siret="11122233300044",
                                siret_verified=True))
    db_session.commit()
    url = _ligne(db_session, test_org.id)
    r = _deposer(client, url, pdf_texte(["DC1\nCandidat : Toiture Martin\nSIRET : 111 222 333 00044"]))
    assert r.status_code == 200, r.text
    assert r.json()["a_relire"] is True


def test_l_export_dit_a_relire_et_le_formulaire_part_dans_le_dossier(client, db_session, test_org, uploads, monkeypatch):
    """L'écran Export lit la même ligne que Pièces : « À relire » (pas « Date de validité à confirmer ») et le motif à part ;
    le formulaire déposé figure dans ce que le ZIP contient (B7 n'est jamais bloquant)."""
    import routers.export as export
    monkeypatch.setattr(export, "UPLOADS_ROOT", uploads)
    url = _ligne(db_session, test_org.id)
    assert _deposer(client, url, pdf_texte(["DC1\nCandidat : Toiture Martin"])).status_code == 200
    r = client.get("/api/projects/p-b7/export/detail")
    assert r.status_code == 200, r.text
    ligne = [l for l in r.json()["checklist_items"] if l["id"] == "p-b7-l"][0]
    assert ligne["a_relire"] is True and ligne["status"] == "warning"
    assert ligne["document_type_required"] == "dc1_template"
    complet = db_session.get(ChecklistItem, "p-b7-l").completed_project_doc_id
    assert complet and any(p["document_projet_id"] == complet for p in r.json()["pieces_zip"])


def test_l_export_ne_dit_pas_a_relire_un_formulaire_au_nom_de_l_entreprise(client, db_session, test_org, uploads, monkeypatch):
    import routers.export as export
    monkeypatch.setattr(export, "UPLOADS_ROOT", uploads)
    url = _ligne(db_session, test_org.id)
    assert _deposer(client, url, pdf_texte(["DC1\nCandidat : SYNORIX TEST BTP"])).status_code == 200
    ligne = [l for l in client.get("/api/projects/p-b7/export/detail").json()["checklist_items"] if l["id"] == "p-b7-l"][0]
    assert ligne["a_relire"] is False and ligne["jointe"] is True


def test_bout_en_bout_un_formulaire_a_relire_dans_pieces_l_export_et_le_zip(client, db_session, test_org, uploads, monkeypatch):
    """Le cas du contrôle de bout en bout (E2E-CONTROLE § 4) : une pièce du coffre prête, un formulaire déposé que le
    contrôle classe « À relire ». Pièces et Export lisent la même règle (schemas.compliance.formulaire_a_relire) et le
    même motif ; l'Export ne le range pas « Date de validité à confirmer » (``a_relire``) et le dit ``jointe`` ; le ZIP
    réel le contient, dans 01_Candidature, après la pièce du coffre (ordre du RC, puis formulaires remplis)."""
    import io
    import zipfile
    from datetime import date, timedelta
    import routers.export as export
    from models.document import Document
    monkeypatch.setattr(export, "UPLOADS_ROOT", uploads)
    url = _ligne(db_session, test_org.id)
    kbis = uploads / "organizations" / test_org.id / "vault" / "kbis.pdf"
    kbis.parent.mkdir(parents=True, exist_ok=True)
    kbis.write_bytes(b"%PDF-1.4 kbis")
    db_session.add(Document(id="b7-kbis", organization_id=test_org.id, type="kbis", status="valid", category="autres",
                            file_name="kbis.pdf", file_url=f"/uploads/organizations/{test_org.id}/vault/kbis.pdf",
                            expiry_date=date.today() + timedelta(days=90)))
    db_session.add(ChecklistItem(id="p-b7-kbis", project_id="p-b7", document_type_required="kbis", source_kind="vault",
                                 linked_document_id="b7-kbis", status="present", rc_position=0))
    db_session.get(ChecklistItem, "p-b7-l").rc_position = 1
    db_session.commit()

    # avant le dépôt : ni Pièces ni l'Export ne disent « À relire »
    avant = [l for l in client.get("/api/projects/p-b7/export/detail").json()["checklist_items"] if l["id"] == "p-b7-l"][0]
    assert avant["a_relire"] is False

    r = _deposer(client, url, pdf_texte(["DC1 — Lettre de candidature\nCandidat : Toiture Martin"]), nom="DC1_autre.pdf")
    assert r.status_code == 200, r.text
    pieces = {l["id"]: l for l in client.get("/api/projects/p-b7/checklist").json()}
    detail = client.get("/api/projects/p-b7/export/detail").json()
    export_lignes = {l["id"]: l for l in detail["checklist_items"]}

    # même règle, même motif sur les deux écrans
    for id_ in ("p-b7-l", "p-b7-kbis"):
        assert export_lignes[id_]["a_relire"] == pieces[id_]["a_relire"]
    ligne = export_lignes["p-b7-l"]
    assert ligne["a_relire"] is True and ligne["jointe"] is True and ligne["status"] == "warning"
    assert ligne["document_type_required"] == "dc1_template" and ligne["source_kind"] == "dce_template"
    for champ in ("details", "motif", "depot_nom"):
        assert ligne[champ] == pieces["p-b7-l"][champ]
    assert _motif_propre(ligne["motif"]) and ligne["depot_nom"] == "DC1_autre.pdf"
    assert export_lignes["p-b7-kbis"]["jointe"] is True and export_lignes["p-b7-kbis"]["a_relire"] is False

    # ce que l'écran annonce = ce que le ZIP contient : le formulaire part, après la pièce du coffre
    complet = db_session.get(ChecklistItem, "p-b7-l").completed_project_doc_id
    annonce = [(p["dossier"], p["nom"]) for p in detail["pieces_zip"] if p["dossier"] == "01_Candidature"]
    assert [n for _, n in annonce] == ["01_kbis.pdf", "02_DC1_autre.pdf"], annonce
    assert any(p["document_projet_id"] == complet for p in detail["pieces_zip"])
    z = client.get("/api/projects/p-b7/export/zip")
    assert z.status_code == 200, z.text
    with zipfile.ZipFile(io.BytesIO(z.content)) as archive:
        noms = [n.split("/", 1)[1] for n in archive.namelist() if not n.endswith("/")]
        contenu = archive.read(next(n for n in archive.namelist() if n.endswith("01_Candidature/02_DC1_autre.pdf")))
    assert "01_Candidature/01_kbis.pdf" in noms and "01_Candidature/02_DC1_autre.pdf" in noms
    assert contenu.startswith(b"%PDF")
