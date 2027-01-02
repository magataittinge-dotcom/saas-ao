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
from services.export_naming import (
    apply_convention, avec_le_lot, detect_naming_convention, longueur_des_noms, lot_dans_les_noms, nom_de_l_archive, nom_de_la_piece,
    nom_de_la_reponse, nom_propre, par_son_sigle, sans_numero,
)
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
            type_, piece = piece if isinstance(piece, tuple) else ("autre", piece)
            db_session.add(ChecklistItem(project_id=AO, document_type_required=type_, source_kind="vault", status="present",
                                         details=None if type_ == "autre" else type_, linked_document_id=coffre(piece), rc_position=rang))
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
    contenus = sorted(archive.read(c).decode() for c in chemins if "/03_Annexes/" in c)
    assert contenus == sorted(f"%PDF-1.4 {n}" for n in ("Photos.pdf", "photos.pdf", "Photos_2.pdf", "Photos.pdf"))


@pytest.mark.parametrize("type_, libelle, fichier, remis", [
    # le nom déposé dit la pièce : il reste
    ("rib", "RIB", "RIB Crédit Agricole", None), ("fiscal", "Attestation de régularité fiscale", "3666-SD 2026", None),
    ("urssaf", "Attestation de vigilance URSSAF", "attestationURSSAF", None), ("dpgf_template", "Décomposition du prix global et forfaitaire (DPGF)", "CDPGF LOT 01 - VRD", None),
    ("attestation_travaux", "Références de travaux (5 dernières années)", "Nos chantiers 2021-2026", None),
    ("autre", "Titres d'études et professionnels des cadres et responsables de travaux", "Titres du conducteur", None),
    ("effectifs", "Déclaration des effectifs", "Effectif moyen 2026", None),
    ("acte_engagement_template", "Acte d'engagement (AE)", "B05 Contrat Lot 6 rempli", None),        # le nom que l'acheteur donne au sien
    # il ne la dit pas : elle prend le sien, court quand elle en a un
    ("rib", "RIB", "scan_0012", "RIB"), ("dc1_template", "Lettre de candidature (DC1), déclaration sur l’honneur comprise", "document(3)", "DC1"),
    ("rc_civile", "Attestation d'assurance RC professionnelle", "Attestation d'assurance 2026", "Attestation d'assurance RC professionnelle"),
    ("decennale", "Attestation d'assurance décennale", "MAAF 2026", "Attestation d'assurance décennale"),
    ("kbis", "Extrait Kbis", "Attributaire", "Extrait Kbis"), ("rib", "RIB", "Attributaire", "RIB"),
    ("autre", "Titres d'études et professionnels des cadres et responsables de travaux", "CV", "Titres d'études et professionnels des cadres et responsables de travaux"),
    # deux lettres ne la disent qu'à celui qui les a écrites ; un sigle connu suffit
    ("chiffre_affaires", "Chiffre d'affaires (3 derniers exercices)", "ca", "Chiffre d'affaires"), ("rc_civile", "Attestation d'assurance RC professionnelle", "RC", "Attestation d'assurance RC professionnelle"),
    ("chiffre_affaires", "Chiffre d'affaires (3 derniers exercices)", "CA 2025", None), ("rib", "RIB", "rib", None),
    # rien ne la nomme mieux que son fichier
    ("autre", None, "scan_0012", None), ("kbis", None, "scan_0012", None), ("autre", "Certificat", "scan_0012", None),
])
def test_un_nom_qui_ne_dit_pas_la_piece_prend_le_sien(type_, libelle, fichier, remis):
    """« Le nom des fichiers doit permettre d'identifier la pièce dont il s'agit » : « 03_scan_0012.pdf » ne dit rien à l'acheteur."""
    assert nom_de_la_piece(type_, libelle, fichier) == (remis or fichier)


@pytest.mark.parametrize("article, rang", [("Article 1.10 — Visite du site", 3), ("Article 3.2 — Candidature", 1), (None, 1)])
def test_l_attestation_de_visite_ferme_la_candidature_sauf_si_la_liste_des_pieces_la_place(client, db_session, remettre, article, rang):
    """Le règlement en parle à l'article de la visite, avant la liste des pièces à remettre : elle passait devant le DC1."""
    remettre(nom="École", lot=None, pieces=["attestation visite.pdf", "DC1.pdf", "Kbis.pdf"])
    visite = db_session.query(ChecklistItem).filter(ChecklistItem.rc_position == 0).one()
    visite.document_type_required, visite.details, visite.source_article = "attestation_visite_template", "Attestation de visite", article
    db_session.commit()
    noms = [p["nom"] for p in client.get(f"/api/projects/{AO}/export/detail").json()["pieces_zip"] if p["dossier"] == "01_Candidature"]
    assert len(noms) == 3 and "isite" in noms[rang - 1], noms


def test_le_dossier_nomme_et_numerote_chaque_piece(client, db_session, remettre):
    """Le mémoire à sa place du règlement ; deux tableaux de prix, un fichier de l'acheteur et un fichier pour deux lignes gardent leur nom."""
    remettre(nom="École", lot=None, pieces=["scan 1.pdf", "scan 2.pdf", "scan 3.pdf"], offre=["a.pdf"], annexes=["scan 4.pdf"])
    lignes = db_session.query(ChecklistItem).order_by(ChecklistItem.rc_position).all()
    prix, un, deux, trois = sorted(lignes, key=lambda ligne: -1 if ligne.rc_position is None else ligne.rc_position)
    un.document_type_required, un.details, un.rc_position, prix.rc_position = "rib", "RIB", 8, 9
    deux.document_type_required, deux.details, trois.linked_document_id, trois.details = "effectifs", "Déclaration des effectifs", deux.linked_document_id, "Matériel"
    db_session.add_all([
        ChecklistItem(project_id=AO, document_type_required="memoire_technique", source_kind="vault", status="non_applicable", document_group="synorix", rc_position=5),
        ProjectDocument(id="cahier", project_id=AO, type="ccap", file_url=prix_url(db_session, prix), file_name="Pièce 4.pdf"),
        ChecklistItem(project_id=AO, document_type_required="cahier", details="Le CCAP", source_kind="dce_template", status="present",
                      template_project_doc_id="cahier", rc_position=7)])
    db_session.commit()

    def noms():
        archive = zipfile.ZipFile(io.BytesIO(client.get(f"/api/projects/{AO}/export/zip").content))
        ecran = [f"{p['dossier']}/{p['nom']}" for p in client.get(f"/api/projects/{AO}/export/detail").json()["pieces_zip"]]
        assert [n.split("/", 1)[1] for n in archive.namelist()] == ecran
        return ecran
    assert noms() == ["01_Candidature/01_scan_2.pdf", "01_Candidature/02_RIB.pdf", "02_Offre/01_Memoire_technique.docx", "02_Offre/02_Piece_4.pdf",
                      "02_Offre/03_DPGF.pdf", "03_Annexes/01_scan_4.pdf"]
    db_session.add(ChecklistItem(project_id=AO, document_type_required="dpgf_template", source_kind="dce_template", status="manquant", details="DPGF : option"))
    db_session.commit()
    assert "02_Offre/03_a.pdf" in noms()
    coffre = db_session.get(Document, deux.linked_document_id)
    coffre.file_url = "/uploads/introuvable.pdf"
    db_session.commit()
    assert noms()[0] == "01_Candidature/01_RIB.pdf", "un fichier introuvable ne prend pas de numéro"


def prix_url(db, ligne):
    return db.get(ProjectDocument, ligne.completed_project_doc_id).file_url


def test_une_piece_ne_porte_qu_un_numero(remettre):
    """L'acheteur numérote ses modèles (« 03 DPGF.xls ») : le tableau rempli se remettait « 02_03_DPGF »."""
    _, archive = remettre(pieces=["02_Références chantiers.pdf"], offre=["03 DPGF.xls"])
    noms = [c.split("/", 1)[1] for c in archive.namelist()]
    assert [n.rsplit(".", 1)[0] for n in noms] == [
        "01_Candidature/01_References_chantiers", "02_Offre/01_DPGF", "02_Offre/02_Memoire_technique"]


@pytest.mark.parametrize("nom, remis", [
    ("01 CCAP valant AE", "CCAP valant AE"), ("03) Attestation", "Attestation"), ("1-DC1", "DC1"), ("02.4 Carnet de détails", "Carnet de détails"),
    # un nombre qui dit la pièce, une année ou une date restent
    ("3 ans de chiffre d'affaires", "3 ans de chiffre d'affaires"), ("5_dernières_années", "5_dernières_années"), ("2026-002 Règlement", "2026-002 Règlement"),
    ("12-10-2026 Kbis", "12-10-2026 Kbis"), ("01a_DPGF", "01a_DPGF"), ("07", "07"), ("DC1", "DC1"),
])
def test_le_numero_du_dossier_recu_s_enleve(nom, remis):
    assert sans_numero(nom) == remis


def test_un_formulaire_nomme_comme_le_memoire_ne_l_efface_pas(remettre, monkeypatch):
    """Conversion en PDF prévue puis refusée : le mémoire part en Word, sous le nom que le plan lui a donné."""
    from services.pdf_export import PdfConversionError

    def refus(*_):
        raise PdfConversionError("occupé")
    monkeypatch.setattr("routers.export.soffice_available", lambda: True)
    monkeypatch.setattr("routers.export.docx_to_pdf", refus)
    _nom, archive = remettre(offre=["Mémoire_technique.pdf"])
    assert sorted(c.split("/")[-1] for c in archive.namelist()) == ["01_DPGF.pdf", "02_Memoire_technique.docx"]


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


EN_LISTE = """L'arborescence à respecter sera limitée à deux dossiers :
1 - La candidature
2 - L'offre
Par dossier la présentation sera la suivante :
• Numérotation du document
• Désignation du document
• Nom de la société
A titre d'exemple
1.1_ DC1_MACONS
Ou
2.1_ Acte Engagement_ MACONS
Le fichier contenant les éléments relatifs à l'offre devra être compressé au format .zip et nommé « xxx-xxx-xxx-
offre.zip », xxx-xxx-xxx correspondant au numéro de siren de l'entreprise candidate.
"""


def test_la_regle_dite_en_liste_et_l_archive_au_siren(client, remettre, db_session, test_org):
    test_org.name, test_org.siret = "Maçons d'Armor", "12345678900012"
    nom, archive = remettre(rc=EN_LISTE, pieces=[("dc1_template", "DC1.pdf"), ("kbis", "Kbis.pdf")], offre=["DPGF.pdf"])
    assert nom == "123-456-789-offre.zip"
    assert [c.split("/", 1)[1] for c in archive.namelist()] == [
        "01_Candidature/1.1_DC1_Macons_d_Armor.pdf", "01_Candidature/1.2_Kbis_Macons_d_Armor.pdf",
        "02_Offre/2.1_DPGF_Macons_d_Armor.pdf", "02_Offre/2.2_Memoire_technique_Macons_d_Armor.docx"]
    detail = client.get(f"/api/projects/{AO}/export/detail").json()
    assert (detail["naming_convention"], detail["naming_archive"]) == ("{piece}_{entreprise}", True)


@pytest.mark.parametrize("texte, attendu", [
    (EN_LISTE, ("{piece}_{entreprise}", True)),
    ("Les fichiers se nomment ainsi :\n- N° du lot\n- Nom du candidat\n- Intitulé de la pièce\nExemple : 01_LOT 2_MACONS_DC1.pdf", ("{lot}_{entreprise}_{piece}", False)),
    ("La page de garde porte :\n- Nom du candidat\n- Intitulé du document\nElle est datée.", None),             # aucun exemple de nom de fichier
    ("- Nom du candidat\n- Numéro du lot\n01_LOT 2_MACONS", None),                                            # la pièce n'y est pas
    ("- Désignation du document\nExemple : 01_DC1_MACONS", None)])
def test_une_regle_de_nommage_en_liste(texte, attendu):
    trouvee = detect_naming_convention(texte)
    assert (trouvee and (trouvee["template"], trouvee["pointe"])) == attendu


@pytest.mark.parametrize("texte, siret, attendu", [
    (EN_LISTE, "123 456 789 00012", "123-456-789-offre"), (EN_LISTE, "", None), (EN_LISTE, None, None),
    ("Un fichier nommé « xxxxxxxxx_pli.zip » où x est le SIREN", "12345678900012", "123456789_pli"),
    ("Un fichier nommé « offre.zip ». Indiquer le numéro de SIREN.", "12345678900012", None),
    ("Un fichier nommé « xxx-xxx-xxx.zip », xxx étant le numéro de la consultation.", "12345678900012", None), ("", "12345678900012", None)])
def test_l_archive_nommee_au_siren(texte, siret, attendu):
    assert nom_de_l_archive(texte, siret) == attendu


def test_l_entreprise_porte_le_meme_nom_sur_toutes_ses_pieces(remettre, test_org):
    test_org.name = "Voirie Exemple, entreprise familiale"
    _nom, archive = remettre(rc=EN_LISTE, pieces=[("kbis", "Kbis.pdf"), "Attestation de vigilance URSSAF du premier semestre.pdf"])
    noms = [c.split("/")[-1] for c in archive.namelist()]
    assert len(noms) == 3 and all(nom.rsplit(".", 1)[0].endswith("_Voirie_Exemple_entreprise") for nom in noms), noms


COURTS = ("3- Libellé et taille des fichiers\nLes libellés de fichier doivent être courts (moins de 30 caractères), ne pas contenir de caractères spéciaux,\n"
          "symboles, accents, apostrophes et être en rapport avec le contenu dudit fichier.\nChaque fichier doit être inférieur à 1 Go.")


@pytest.mark.parametrize("texte, attendu", [
    (COURTS, 30), ("Le nom des fichiers ne dépassera pas 50 caractères.", 50), ("Fichiers nommés sans accent ; intitulé des fichiers : 40\ncaractères maximum", 40),
    ("Poser la question dans le champ, limité à 250 caractères, et ajouter un fichier si nécessaire.", None),
    ("Les noms de fichiers restent courts. Un écran de 8 lignes de 40 caractères affiche les alarmes.", None),
    ("Le nom du fichier porte 3 caractères de lot, soit 10 caractères.", None), ("", None), (None, None)])
def test_la_longueur_que_le_reglement_accorde_aux_noms(texte, attendu):
    assert longueur_des_noms(texte) == attendu


def test_un_reglement_qui_veut_des_noms_courts(client, remettre):
    """Extension comprise. Une pièce au nom trop long prend son nom bref ; les autres s'arrêtent après un mot."""
    _nom, archive = remettre(rc=COURTS, offre=["Décomposition du prix global et forfaitaire.pdf"], annexes=["Fiche technique du bassin de rétention.pdf"], pieces=[
        ("urssaf", "Attestation de vigilance URSSAF du premier semestre.pdf"), ("fiscal", "Attestation DGFIP.pdf"), "Avis technique du CSTB, bassin modulaire.pdf"])
    noms = [c.split("/")[-1] for c in archive.namelist()]
    assert noms == ["01_URSSAF.pdf", "02_Attestation_DGFIP.pdf", "03_Avis_technique.pdf", "01_DPGF.pdf", "02_Memoire_technique.docx", "01_Fiche_technique.pdf"]
    assert client.get(f"/api/projects/{AO}/export/detail").json()["naming_longueur"] == 30


def test_sans_limite_la_piece_garde_son_nom_entier(client, remettre):
    _nom, archive = remettre(pieces=[("urssaf", "Attestation de vigilance URSSAF du premier semestre.pdf")])
    assert archive.namelist()[0].endswith("/01_Attestation_de_vigilance_URSSAF_du_premier_semestre.pdf")
    assert client.get(f"/api/projects/{AO}/export/detail").json()["naming_longueur"] is None


LE_LOT = ("Règles de nommage des fichiers\nLes noms des fichiers transmis par le candidat doivent comporter à minima l'éventuel numéro du lot\nconcerné. "
          "La dénomination des documents est importante.")


@pytest.mark.parametrize("texte, attendu", [
    (LE_LOT, True), ("Le numéro du lot figurera dans le nom de chaque fichier.", True), ("Chaque fichier sera nommé en précisant le n° du lot et la pièce.", True),
    ("Le nom du fichier permet d'identifier la pièce. L'offre porte le numéro du lot.", False), ("Le nom des fichiers ne doit pas comporter le numéro du lot.", False),
    ("Le candidat remet un fichier par lot, au nom de l'entreprise.", False), ("L'enveloppe porte le numéro du lot.", False), ("Le fichier des références précise le numéro du lot.", False), ("", False), (None, False)])
def test_le_reglement_veut_le_lot_dans_les_noms(texte, attendu):
    assert lot_dans_les_noms(texte) is attendu


@pytest.mark.parametrize("piece, lot, nom", [
    ("DC1", "lot10", "Lot10_DC1"), ("DPGF - Lot N°10 ÉLECTRICITÉ", "lot10", "DPGF - Lot N°10 ÉLECTRICITÉ"), ("AE_LOT_10", "lot10", "AE_LOT_10"),
    ("DPGF lot 1", "lot10", "Lot10_DPGF lot 1"), ("DPGF lot 100", "lot10", "Lot10_DPGF lot 100"), ("AE lot 03", "lot3", "AE lot 03"), ("AE", "lot01a", "Lot1A_AE"),
    ("Kbis", None, "Kbis"), ("Kbis", "lot_sheet_menuiseries", "Kbis")])
def test_un_nom_qui_dit_deja_le_lot_reste_le_sien(piece, lot, nom):
    assert avec_le_lot(piece, lot) == nom


def test_le_numero_du_lot_dans_chaque_nom(client, remettre, db_session):
    """Seulement si le marché a des lots : « l'éventuel numéro du lot ». Le nom de l'acheteur qui le dit déjà n'est pas touché."""
    noms = lambda archive: [c.split("/")[-1] for c in archive.namelist()]           # noqa: E731
    _nom, sans_lots = remettre(rc=LE_LOT, offre=["DPGF - Lot N°3.xlsx.pdf"], pieces=[("urssaf", "Attestation URSSAF.pdf")])
    assert noms(sans_lots) == ["01_Attestation_URSSAF.pdf", "01_DPGF_-_Lot_N3.xlsx.pdf", "02_Memoire_technique.docx"]
    assert client.get(f"/api/projects/{AO}/export/detail").json()["naming_lot"] is False
    db_session.query(Project).update({"lots_detectes": [{"id": "lot2", "nom": "Lot 2"}, {"id": "lot3", "nom": "Lot 3"}]})
    db_session.commit()
    archive = zipfile.ZipFile(io.BytesIO(client.get(f"/api/projects/{AO}/export/zip").content))
    assert noms(archive) == ["01_Lot3_Attestation_URSSAF.pdf", "01_DPGF_-_Lot_N3.xlsx.pdf", "02_Lot3_Memoire_technique.docx"]
    assert client.get(f"/api/projects/{AO}/export/detail").json()["naming_lot"] is True


def test_noms_courts_et_convention_ensemble(remettre):
    _nom, archive = remettre(rc=f"{RC_WITH_CONVENTION}\n{COURTS}", pieces=[("urssaf", "Attestation de vigilance URSSAF du premier semestre.pdf")])
    assert [c.split("/")[-1] for c in archive.namelist()] == ["01_lot3_Synorix_URSSAF.pdf", "01_lot3_Synorix_Memoire.docx"]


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


@pytest.mark.parametrize("libelle, nom", [
    ("Schéma d’organisation et de suivi de l’élimination des déchets (SOSED)", "SOSED"), ("Note environnementale (PAE)", "Note environnementale (PAE)"),
    ("Schéma d’organisation et de gestion des déchets du chantier (à joindre)", "Schéma d’organisation et de gestion des déchets du chantier (à joindre)")])
def test_une_note_au_nom_trop_long_se_remet_sous_son_sigle(libelle, nom):
    assert par_son_sigle(libelle) == nom
