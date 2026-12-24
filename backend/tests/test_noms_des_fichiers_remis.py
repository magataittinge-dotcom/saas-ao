"""Les noms du dossier remis à l'acheteur : courts, et jamais deux fois le même.

L'objet d'un avis va jusqu'à 500 caractères ; il nommait l'archive, le dossier qu'elle contient et le mémoire. Au-delà de 150 pour un
chemin, des plateformes de dépôt refusent le fichier : « Avant de déposer » le signalait pour chaque pièce, sans que le client y
puisse rien. Et deux pièces de même nom dans un dossier n'en font qu'une une fois l'archive ouverte."""
import io
import zipfile
from datetime import datetime

import pytest

from models.checklist_item import ChecklistItem
from models.document import Document
from models.memoire import MemoireTechnique
from models.project import Project, ProjectDocument
from services import heure_paris
from services.export_naming import apply_convention, nom_de_la_reponse, nom_propre
from tests.test_zip_rc_order import RC_WITH_CONVENTION, workspace  # noqa: F401

AO = "ao-noms"
OBJET = ("Réhabilitation lourde et extension de la salle des fêtes communale, du préau et des locaux associatifs, mise en accessibilité et "
         "rénovation énergétique " * 4)[:500]
LOT = "Lot 03 — Menuiseries extérieures aluminium – Occultations – Serrurerie – Métallerie – Garde-corps et escaliers extérieurs"


@pytest.fixture
def remettre(client, db_session, test_org, workspace, monkeypatch):  # noqa: F811
    """Le dossier d'un AO : les pièces du coffre liées à la liste, les formulaires de l'offre, les annexes. Rend l'archive."""
    monkeypatch.setattr("routers.export.soffice_available", lambda: False)

    def fichier(nom):
        chemin = workspace / f"{len(list(workspace.iterdir()))}.pdf"
        chemin.write_bytes(b"%PDF-1.4 " + nom.encode())
        return f"/uploads/{chemin.name}"

    def coffre(nom):
        piece = Document(organization_id=test_org.id, type="autre", category="autres", file_url=fichier(nom), file_name=nom, status="valid")
        db_session.add(piece)
        db_session.flush()
        return piece.id

    def agir(nom=OBJET, lot=LOT, pieces=(), offre=(), annexes=(), rc=""):
        db_session.add(Project(id=AO, organization_id=test_org.id, name=nom, selected_lot="lot3" if lot else None, selected_lot_name=lot))
        db_session.flush()
        db_session.add(ProjectDocument(project_id=AO, type="rc", file_url="/uploads/rc.pdf", file_name="RC.pdf", extracted_text=rc))
        for rang, piece in enumerate(pieces):
            db_session.add(ChecklistItem(project_id=AO, document_type_required="autre", source_kind="vault", status="present",
                                         linked_document_id=coffre(piece), rc_position=rang))
        for type_, rempli in zip(("dpgf_template", "bpu_template", "dqe_template"), offre):
            depose = ProjectDocument(project_id=AO, type=type_, file_url=fichier(rempli), file_name=rempli, is_user_completed=True)
            db_session.add(depose)
            db_session.flush()
            db_session.add(ChecklistItem(project_id=AO, document_type_required=type_, source_kind="dce_template", status="present",
                                         completed_project_doc_id=depose.id))
        db_session.add(MemoireTechnique(project_id=AO, lot="lot3" if lot else "", version=1, content_json={"preambule": "Texte."},
                                        variables={"annexe_document_ids": [coffre(a) for a in annexes]}))
        db_session.commit()
        reponse = client.get(f"/api/projects/{AO}/export/zip")
        assert reponse.status_code == 200, reponse.text
        nom_archive = reponse.headers["content-disposition"].split('"')[1]
        return nom_archive, zipfile.ZipFile(io.BytesIO(reponse.content))
    return agir


# ─── Dans l'archive ──────────────────────────────────────────────────────────

def test_aucun_chemin_ne_depasse_ce_que_les_plateformes_acceptent(client, remettre):
    long = "Attestation d'assurance de responsabilité décennale et civile professionnelle de l'entreprise pour l'exercice en cours " * 2
    nom, archive = remettre(pieces=[f"{long}.pdf", "Kbis.pdf"], offre=[f"{long}.pdf"], annexes=[f"{long}.pdf", f"{long}.pdf"])
    chemins = archive.namelist()
    assert len(chemins) == 6 and max(map(len, chemins)) <= 150, chemins
    [racine] = {c.split("/")[0] for c in chemins}
    assert nom == f"{racine}.zip"
    assert racine.startswith("Reponse_AO_Rehabilitation_lourde") and "_Lot_03_" in racine
    assert any(c.endswith("/01_Candidature/01_Attestation_d_assurance_de_responsabilite_decennale.pdf") for c in chemins), chemins
    controle = client.get(f"/api/projects/{AO}/export/controle-fichiers").json()
    assert [l for l in controle["lignes"] if l["type"] in ("chemin", "nom")] == []


def test_deux_pieces_ne_portent_jamais_le_meme_nom(remettre):
    """Windows et macOS ne distinguent pas les majuscules : « photos.pdf » y effaçait « Photos.pdf »."""
    _nom, archive = remettre(offre=["Mémoire technique.docx"], annexes=["Photos.pdf", "photos.pdf", "Photos_2.pdf", "Photos.pdf"])
    chemins = archive.namelist()
    assert len({c.lower() for c in chemins}) == len(chemins) == 6, chemins
    contenus = sorted(archive.read(c).decode() for c in chemins if "/3_ANNEXES/" in c)
    assert contenus == sorted(f"%PDF-1.4 {n}" for n in ("Photos.pdf", "photos.pdf", "Photos_2.pdf", "Photos.pdf"))


def test_un_formulaire_nomme_comme_le_memoire_ne_l_efface_pas(remettre, monkeypatch):
    """Conversion en PDF prévue puis refusée : le mémoire part en Word, sous le nom que le plan lui a donné."""
    from services.pdf_export import PdfConversionError

    def refus(*_):
        raise PdfConversionError("occupé")
    monkeypatch.setattr("routers.export.soffice_available", lambda: True)
    monkeypatch.setattr("routers.export.docx_to_pdf", refus)
    _nom, archive = remettre(offre=["Mémoire_technique.pdf"])
    assert sorted(c.split("/")[-1] for c in archive.namelist()) == ["Memoire_technique.pdf", "Memoire_technique_2.docx"]


def test_l_archive_refaite_ne_se_melange_pas_avec_la_premiere(client, remettre, monkeypatch):
    """Même nom, même dossier à l'intérieur : une pièce remplacée entre-temps y restait à côté de la nouvelle."""
    instants = iter([datetime(2026, 12, 24, 9, 5), datetime(2026, 12, 24, 14, 12)])
    monkeypatch.setattr("routers.export.maintenant", lambda: next(instants).replace(tzinfo=heure_paris.PARIS))
    premiere, _archive = remettre(nom="Salle des fêtes")
    seconde = client.get(f"/api/projects/{AO}/export/zip").headers["content-disposition"].split('"')[1]
    assert (premiere, seconde) == ("Reponse_AO_Salle_des_fetes_Lot_03_20261224_09h05.zip", "Reponse_AO_Salle_des_fetes_Lot_03_20261224_14h12.zip")


def test_la_convention_du_reglement_garde_le_nom_de_la_piece(remettre, db_session, test_org):
    test_org.name = "Société de construction et de rénovation du littoral atlantique"
    _nom, archive = remettre(rc=RC_WITH_CONVENTION, pieces=["Attestation de vigilance URSSAF du premier semestre.pdf"])
    [piece] = [c.split("/")[-1] for c in archive.namelist() if "/01_Candidature/" in c]
    assert piece == "01_lot3_Societe_de_construction_Attestation_de_vigilance.pdf"


def test_un_lot_sans_numero_dit_son_nom_a_l_acheteur(client, remettre, db_session):
    """« lot_sheet_menuiseries » est notre identifiant, tiré d'un onglet du tableau de prix."""
    remettre(rc=RC_WITH_CONVENTION, pieces=["Kbis.pdf"], lot="Menuiseries")
    db_session.query(Project).update({"selected_lot": "lot_sheet_menuiseries"})
    db_session.commit()
    noms = zipfile.ZipFile(io.BytesIO(client.get(f"/api/projects/{AO}/export/zip").content)).namelist()
    assert [n.split("/")[-1] for n in noms if "Kbis" in n] == ["01_Menuiseries_Synorix_Test_BTP_Kbis.pdf"]


# ─── Le nom de l'archive et celui du mémoire ─────────────────────────────────

@pytest.mark.parametrize("marche,lot,lot_id,attendu", [
    ("École", "Lot 01 — Gros œuvre", "lot1", "Reponse_AO_Ecole_Lot_01_Gros_oeuvre_J"),
    ("École", None, None, "Reponse_AO_Ecole_J"),
    # trop long : le lot est dit par son numéro, puis le nom du marché s'arrête après un mot
    ("Réfection de la toiture de l'école", LOT, "lot3", "Reponse_AO_Refection_de_la_toiture_de_l_ecole_Lot_03_J"),
    (OBJET, LOT, "lot3", "Reponse_AO_Rehabilitation_lourde_et_extension_Lot_03_J"),
    (OBJET, "Lots 3 et 4 — Menuiseries extérieures", "lot3", "Reponse_AO_Rehabilitation_lourde_et_extension_Lots_3_et_4_J"),
    (OBJET, "Menuiseries, nom donné par le client", "lot3", "Reponse_AO_Rehabilitation_lourde_et_extension_Lot_3_J"),
    (OBJET, "Lot 7.1 — Carrelage", "lot7a", "Reponse_AO_Rehabilitation_lourde_et_extension_Lot_7.1_J"),
    (OBJET, "Menuiseries extérieures aluminium", "lot_sheet_menuiseries_exterieu", "Reponse_AO_Rehabilitation_lourde_Menuiseries_exterieures_J"),
    (OBJET, None, None, "Reponse_AO_Rehabilitation_lourde_et_extension_de_la_salle_J"),
    ("X" * 500, None, None, "Reponse_AO_" + "X" * 51 + "_J"),
])
def test_le_nom_de_la_reponse(marche, lot, lot_id, attendu):
    nom = nom_de_la_reponse("Reponse_AO", marche, lot, lot_id, fin="J", maximum=64)
    assert nom == attendu and len(nom) <= 64


def test_deux_lots_n_ont_jamais_le_meme_nom():
    noms = {nom_de_la_reponse("Reponse_AO", OBJET, f"Lot {n:02} — Menuiseries extérieures aluminium", f"lot{n}", maximum=64) for n in range(1, 20)}
    assert len(noms) == 19


@pytest.mark.parametrize("texte,maximum,attendu", [
    ("Mémoire de l’entreprise (v2)", 40, "Memoire_de_l_entreprise_v2"),
    ("Mémoire de l’entreprise (v2)", 14, "Memoire"),                                # jamais « Memoire_de_l »
    ("attestation-vigilance-urssaf-2026.12.24", 30, "attestation-vigilance-urssaf"),
    ("KBIS_" + "x" * 80, 40, "KBIS_" + "x" * 35),                                   # un seul mot : coupé faute de mieux
    ("???", 40, "document"),
])
def test_un_nom_s_arrete_apres_un_mot(texte, maximum, attendu):
    assert nom_propre(texte, maximum) == attendu


@pytest.mark.parametrize("modele", ["{lot}_{entreprise}_{piece}", "{piece}_{entreprise}_{lot}", "{entreprise}_{piece}"])
def test_une_convention_tient_dans_la_place(modele):
    nom = apply_convention(modele, lot="lot_sheet_menuiseries_exterieu", entreprise="Entreprise " * 9, piece="Certificat Qualibat " * 9, maximum=55)
    assert len(nom) <= 55 and "Certificat" in nom and "Entreprise" in nom
