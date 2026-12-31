"""L'attestation de visite mise en annexe du règlement (services/page_annexe.py) : la ligne de la pièce le dit, sa page se télécharge seule.
Vu sur deux règlements réels sur treize : Synorix disait de la demander au maître d'ouvrage. Textes inventés, de même forme."""
import pytest

from models.compliance_item import ComplianceItem
from models.project import ProjectDocument
from services import pdf_lecture
from services.formulaires_acheteur import pages_en_annexe
from services.page_annexe import attestation_de_visite, page_de_l_attestation
from services.titre_de_piece import PAGE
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


# ── Un cadre à compléter, en annexe du règlement ─────────────────────────────

PAE = "Plan d'actions environnementale (PAE)"
GARDE_PAE = ("Halle_Travaux CCAP\nMARCHE PUBLIC DE TRAVAUX\nREGLEMENT DE LA CONSULTATION\nANNEXE – PLAN D’ACTIONS ENVIRONNEMENTALES (PAE)\n"
             "Les entreprises produiront ce plan.\nCadre à compléter par les candidats.")
REGLEMENT = [
    "Règlement de la consultation\nSommaire\nARTICLE 7. Renseignements ....... 3\nANNEXE RC - PLAN D’ACTION ENVIRONNEMENTALE (PAE)........ 4",
    "4.1.2 Offre\nL'acte d'engagement, cadre ci-joint à compléter.\nLe Plan d’Actions Environnementale (PAE), cadre en annexe du RC, sous peine de la note de 0.",
    GARDE_PAE, "ANNEXE RC - PLAN D’ACTION ENVIRONNEMENTALE (PAE)\nClauses liées aux déchets", "Moyens mis en oeuvre pour limiter les nuisances",
    "ANNEXE 2\nPlan d'accès au site\nParking à droite",
]


@pytest.mark.parametrize("nom, pages, attendu", [
    (PAE, REGLEMENT, range(2, 5)), ("PAE", REGLEMENT, range(2, 5)), (PAE, REGLEMENT[:5], range(2, 5)),
    (PAE, REGLEMENT[:2], None),                                                          # annoncé au sommaire, demandé à l'article : pas là
    ("Plan d'accès au site", REGLEMENT, None),                                           # l'annexe se lit, elle ne se remplit pas
    ("Fiches techniques des matériaux", REGLEMENT, None), ("Attestation", REGLEMENT, None),
    ("Engagement d'insertion", ["RC", "Annexe 3\nEngagement d’insertion\nJe soussigné, m'engage"], range(1, 2)),
    (PAE, ["RC", "ANNEXE 1 – PLAN D’ACTIONS ENVIRONNEMENTALES (PAE)\nLe titulaire remet ce plan au maître d'ouvrage."], None),
])
def test_les_pages_du_formulaire_dans_le_reglement(nom, pages, attendu):
    assert pages_en_annexe(nom, PAGE.join(pages)) == attendu


def test_le_cadre_en_annexe_se_telecharge_seul_et_la_ligne_se_remplit(client, ao, test_org, tmp_path):  # noqa: F811
    """Vu sur un vrai marché de l'État : le cadre imposé, dont l'absence vaut zéro sur le critère, n'était qu'aux pages 21 à 26 du
    règlement ; la ligne disait de choisir une pièce au coffre-fort."""
    ao.query(ProjectDocument).filter_by(project_id=AO, type="rc").delete()
    (tmp_path / "RC.pdf").write_bytes(pdf_texte([p.replace("’", "'").replace("–", "-") for p in REGLEMENT]))
    ao.add(ProjectDocument(id="reglement", project_id=AO, type="rc", file_name="Règlement.pdf", file_url="/uploads/RC.pdf", related_lots=["all"],
                           extracted_text=PAGE.join(REGLEMENT)))
    for n, nom in enumerate((PAE, "Fiches techniques des matériaux")):
        ao.add(ComplianceItem(id=f"autre{n}", project_id=AO, exigence_text=f"Joindre : {nom}", category="offre", priority="obligatoire", status="non_couvert",
                              lot="_commun", source_excerpt=nom, piece={"type": "autre", "nom": nom, "quand": "depot", "si": None}))
    ao.commit()
    _refaire(ao, test_org)
    lignes = {l["details"]: l for l in _lignes(client, "autre")}
    cadre, fiches = lignes[PAE], lignes["Fiches techniques des matériaux"]
    assert [(l["document_group"], l["modele_annexe"]) for l in (cadre, fiches)] == [("completer", "Règlement.pdf"), ("fournir", None)]
    recu = _modele(client, cadre)
    assert recu.status_code == 200 and "Plan%20d%27actions%20environnementale" in recu.headers["content-disposition"]
    textes = pdf_lecture.lire_pages(recu.content)
    assert len(textes) == 3 and "PLAN D'ACTIONS ENVIRONNEMENTALES" in textes[0] and "nuisances" in textes[2]
    assert _modele(client, fiches).status_code == 404
