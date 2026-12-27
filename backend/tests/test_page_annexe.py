"""L'attestation de visite mise en annexe du règlement (services/page_annexe.py) : la ligne de la pièce le dit, sa page se télécharge seule.
Vu sur deux règlements réels sur treize : Synorix disait de la demander au maître d'ouvrage. Textes inventés, de même forme."""
import pytest

from models.compliance_item import ComplianceItem
from models.project import ProjectDocument
from services import pdf_lecture
from services.page_annexe import attestation_de_visite, page_de_l_attestation
from tests.pdf_fabrique import pdf_texte
from tests.test_pieces_par_lot import AO, _lignes, _refaire, _trames, _visite, ao  # noqa: F401

SOMMAIRE = "Annexes :\nAnnexe 1 - Dépôt électronique\nAnnexe 2 - Attestation de visite\nARTICLE 1. Objet"
ARTICLE = "10.2 Visite du site\nLe candidat fera signer son attestation de visite (annexe 2). Cette attestation de visite devra être jointe à l'offre."
ANNEXE = "ANNEXE 2\nAttestation de visite\nOBJET : Travaux du parking\nJe soussigné, Madame ou Monsieur :\nReprésentant de l'entreprise :\na visité le site"
PAGES = [SOMMAIRE, ARTICLE, ANNEXE]


@pytest.mark.parametrize("texte, attendu", [
    (ANNEXE, True), ("ANNEXE N°3 : ATTESTATION DE VISITE DES LOCAUX\nProcédure n° 12\nJe soussigné ____", True),
    ("CERTIFICAT DE VISITE\nConsultation n° 14\nJe soussigné :\nAtteste que l'entreprise :", True),
    (SOMMAIRE, False), (ARTICLE, False), ("", False),
    ("Annexe 2 : attestation de visite\nARTICLE 1. Objet\n" + "Le candidat remet ses pièces.\n" * 40 + "Je soussigné, déclare", False),             # un autre formulaire
    ("Le candidat joint à son offre l'attestation de visite remise par le maître d'ouvrage lors de la visite du site, signée.\nJe soussigné", False),
    ("Tous les candidats remettent, sous peine de rejet de leur offre et sans exception, l'attestation de visite\nJe soussigné", False),
])
def test_ce_qui_est_l_attestation_a_remplir(texte, attendu):
    assert attestation_de_visite(texte) is attendu


def test_sa_page_seule():
    page = page_de_l_attestation(pdf_texte([*PAGES, "ANNEXE 3\nPlan d'accès"]))
    [texte] = pdf_lecture.lire_pages(page)
    assert "Je soussigné" in texte and "OBJET" in texte
    assert page_de_l_attestation(pdf_texte([SOMMAIRE, ARTICLE])) is None
    with pytest.raises(IndexError):
        pdf_lecture.extraire_pages(page, [0, 1])
    par_lot = page_de_l_attestation(pdf_texte([ARTICLE, ANNEXE, SOMMAIRE, ANNEXE.replace("OBJET", "LOT 2")]))
    assert ["LOT 2" in p for p in pdf_lecture.lire_pages(par_lot)] == [False, True]


def _reglement(db, dossier, texte="\n\n".join(PAGES)):
    db.query(ProjectDocument).filter_by(project_id=AO, type="rc").delete()
    (dossier / "RC.pdf").write_bytes(pdf_texte(PAGES))
    db.add(ProjectDocument(id="reglement", project_id=AO, type="rc", file_name="Règlement.pdf", file_url="/uploads/RC.pdf", related_lots=["all"],
                           extracted_text=texte))
    db.add(ComplianceItem(id="visite", project_id=AO, exigence_text="Joindre l'attestation de visite du site", category="offre", priority="obligatoire",
                          status="non_couvert", lot="_commun", source_excerpt="Cette attestation de visite devra être jointe à l'offre"))
    db.commit()


def _modele(client, ligne):
    return client.get(f"/api/projects/{AO}/checklist/{ligne['id']}/modele")


def test_la_ligne_dit_ou_est_le_formulaire_et_donne_sa_page(client, ao, test_org, tmp_path):  # noqa: F811
    _reglement(ao, tmp_path)
    _refaire(ao, test_org)
    [ligne] = _lignes(client, "attestation_visite_template")
    assert (ligne["modele_annexe"], ligne["template_project_doc_id"]) == ("Règlement.pdf", None)
    detail = client.get(f"/api/projects/{AO}/export/detail").json()["checklist_items"]
    assert [l["modele_annexe"] for l in detail if l["document_type_required"] == "attestation_visite_template"] == ["Règlement.pdf"]

    page = _modele(client, ligne)
    assert (page.status_code, page.headers["content-type"]) == (200, "application/pdf")
    [texte] = pdf_lecture.lire_pages(page.content)
    assert "Je soussigné" in texte
    # une autre pièce n'a pas de page à donner
    assert _modele(client, _lignes(client, "dc1_template")[0]).status_code == 404
    # le fichier n'est plus sur le serveur, ou l'annexe n'y est plus
    (tmp_path / "RC.pdf").write_bytes(pdf_texte([SOMMAIRE, ARTICLE]))
    assert _modele(client, ligne).status_code == 404
    (tmp_path / "RC.pdf").unlink()
    assert _modele(client, ligne).status_code == 404


def test_l_attestation_donnee_a_part_passe_devant(client, ao, test_org, tmp_path):  # noqa: F811
    _reglement(ao, tmp_path)
    _trames(ao, ("Attestation de visite.doc", "attestation_visite_template", ["all"]))
    _refaire(ao, test_org)
    [ligne] = _lignes(client, "attestation_visite_template")
    assert (ligne["modele_annexe"], ligne["template_project_doc_id"]) == (None, "Attestation de visite.doc")


@pytest.mark.parametrize("statut, obligation", [("obligatoire", ["obligatoire"]), ("facultative", ["facultatif"]), ("aucune", [])])
def test_en_annexe_sans_que_rien_ne_la_demande(client, ao, test_org, tmp_path, statut, obligation):  # noqa: F811
    _reglement(ao, tmp_path)
    ao.query(ComplianceItem).filter_by(id="visite").delete()
    _visite(ao, statut)
    _refaire(ao, test_org)
    assert [l["obligation"] for l in _lignes(client, "attestation_visite_template")] == obligation


def test_sans_annexe_la_ligne_ne_dit_rien(client, ao, test_org, tmp_path):  # noqa: F811
    _reglement(ao, tmp_path, texte=f"{SOMMAIRE}\n\n{ARTICLE}")
    _refaire(ao, test_org)
    assert [l["modele_annexe"] for l in _lignes(client, "attestation_visite_template")] == [None]
