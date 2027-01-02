"""L'attestation d'acceptation du dossier, demandée sans modèle (services/attestation_acceptation.py) : Synorix en prépare la page.
Vu sur deux vrais règlements (janvier 2027) ; textes inventés, de même forme."""
import io

import pytest
from docx import Document

from models.checklist_item import ChecklistItem
from models.compliance_item import ComplianceItem
from models.organization import Organization
from models.project import Project, ProjectDocument
from services.attestation_acceptation import demandee, document
from tests.test_pieces_par_lot import AO, _lignes, _refaire, ao  # noqa: F401

TOUT = "Attestation d'acceptation sans réserve des pièces du DCE"
PHRASE = "Attestation d'acceptation sans aucune réserve de toutes les pièces du dossier DCE : les C.C.A.P., C.C.T.P., le planning et les pièces graphiques."
PIECES = [("rc", "RC.pdf"), ("ccap", "CCAP v2.pdf"), ("cctp", "CCTP lot 1.pdf"), ("plan", "Façades.pdf"), ("diagnostic", "Amiante.pdf")]
SOCIETE = {"nom": "Toits d'Oust", "siret": "111 222 333 00012", "adresse": "1 rue du Lavoir, 56000 Vannes", "signataire": "Camille Exemple", "qualite": "Gérance"}
MARCHE = {"objet": "Réfection de la halle", "acheteur": "Commune de Nulle-Part", "lot": "1", "nom_du_lot": "Couverture"}


@pytest.mark.parametrize("nom, attendu", [
    (TOUT, True), ("Attestation d'acceptation du CCAP", True), ("Attestation d'acceptation du C.C.T.P., des annexes et des plans", True),
    ("Déclaration acceptant les clauses du cahier", True), ("Lettre d'engagement à accepter les documents du marché", True),
    ("Acceptation du sous-traitant et de ses conditions de paiement", False), ("Attestation d'acceptation des conditions de paiement du dossier", False),
    ("Attestation d'assurance", False), ("Attestation de visite des lieux", False), ("", False), (None, False), ("Attestation " + "a" * 100_000, False)])
def test_celle_que_synorix_prepare(nom, attendu):
    assert demandee(nom) is attendu


def _dit(nom, phrase, societe=SOCIETE, pieces=PIECES) -> list[str]:
    return [p.text for p in Document(io.BytesIO(document(nom, phrase, societe, MARCHE, pieces))).paragraphs]


def test_toutes_les_pieces_du_dossier_avec_les_mots_de_la_demande():
    lignes = _dit(TOUT, PHRASE)
    assert lignes[0] == "Attestation d’acceptation sans réserve des pièces du DCE"
    declare = next(l for l in lignes if "atteste" in l)
    assert "Camille Exemple (Gérance), au nom de Toits d" in declare and "toutes les pièces" in declare
    assert "les accepter sans aucune réserve. Ces pièces sont notamment" in declare
    assert [next(f for _, f in PIECES if f in l) for l in lignes if any(f in l for _, f in PIECES)] == [f for _, f in PIECES]
    assert any("Lot" in l and "n° 1 – Couverture" in l.replace("\u00a0", " ") for l in lignes) and not any("ynorix" in l for l in lignes)


def test_un_cahier_unique_n_est_nomme_qu_une_fois():
    lignes = _dit(TOUT.replace("pièces du", "pièces\x0bdu"), PHRASE, pieces=[("ccp", "CCP unique.pdf"), *PIECES[3:]])
    assert sum("CCP unique.pdf" in l for l in lignes) == 1 and lignes[0].endswith("des pièces du DCE")


def test_la_seule_piece_que_la_demande_nomme():
    """« Du CCAP, sans modification » : rien d'autre, et ce que l'entreprise n'a pas donné reste à écrire."""
    lignes = _dit("Attestation d'acceptation du CCAP", "Conformément au présent règlement, une attestation d’acceptation du CCAP sans modification, datée et signée.",
                  {"nom": "Toits d'Oust"})
    assert [f for _, f in PIECES if any(f in l for l in lignes)] == ["CCAP v2.pdf"]
    declare = next(l for l in lignes if "atteste" in l)
    assert "les accepter sans modification" in declare and declare.count("…………") >= 2 and "des pièces suivantes" in declare


def test_des_annexes_et_des_plans_trop_nombreux():
    plans = [("plan", f"Plan {n}.pdf") for n in range(40)]
    lignes = _dit("Attestation d'acceptation du CCTP, des annexes et des plans", None, pieces=[*plans, ("ccp", "CCP.pdf")])
    assert "Plans : 40 fichiers" in [l.replace("\u00a0", " ") for l in lignes] and "Les documents qui leur sont annexés" in lignes
    assert [l for l in lignes if "CCP.pdf" in l] and not any("Plan 1.pdf" in l for l in lignes)
    assert not any("accepter sans" in l for l in lignes)                                            # la demande ne parle d'aucune réserve


def _demander(client, ligne, projet=AO):
    return client.get(f"/api/projects/{projet}/checklist/{ligne}/attestation")


@pytest.fixture
def demande(ao, test_org):  # noqa: F811
    for n, nom in enumerate((TOUT, "Fiches techniques des matériaux")):
        ao.add(ComplianceItem(id=f"autre{n}", project_id=AO, exigence_text=f"Joindre : {nom}", category="offre", priority="obligatoire", status="non_couvert",
                              lot="_commun", source_excerpt=PHRASE if n == 0 else nom, piece={"type": "autre", "nom": nom, "quand": "depot", "si": None}))
    for nom, lots in (("Plan commun.pdf", ["all"]), ("Plan du lot 2.pdf", ["2"])):
        ao.add(ProjectDocument(id=nom, project_id=AO, type="plan", file_name=nom, file_url="/uploads/p.pdf", related_lots=lots))
    ao.commit()
    _refaire(ao, test_org)
    return ao


def test_la_ligne_se_remplit_et_donne_sa_page(client, demande):
    lignes = {l["details"]: l for l in _lignes(client, "autre")}
    attestation, fiches = lignes[TOUT], lignes["Fiches techniques des matériaux"]
    assert [(l["document_group"], l["attestation_preparee"]) for l in (attestation, fiches)] == [("completer", True), ("fournir", False)]
    recu = _demander(client, attestation["id"])
    assert recu.status_code == 200 and recu.headers["content-disposition"].endswith(".docx")
    dit = "\n".join(p.text for p in Document(io.BytesIO(recu.content)).paragraphs)
    assert "Plan commun.pdf" in dit and "Plan du lot 2.pdf" not in dit
    assert _demander(client, fiches["id"]).status_code == _demander(client, "inconnue").status_code == 404


def test_le_modele_de_l_acheteur_passe_avant(client, demande):
    """Sa page est jointe au dossier : Synorix n'en prépare pas une autre."""
    [ligne] = [l["id"] for l in _lignes(client, "autre") if l["details"] == TOUT]
    demande.query(ChecklistItem).filter_by(id=ligne).update({"template_project_doc_id": "AE.docx"})
    demande.commit()
    assert [l["attestation_preparee"] for l in _lignes(client, "autre") if l["id"] == ligne] == [False]
    assert _demander(client, ligne).status_code == 404


def test_celle_d_une_autre_organisation_n_existe_pas(client, demande):
    [ligne] = [l["id"] for l in _lignes(client, "autre") if l["details"] == TOUT]
    demande.add(Organization(id="org-voisine", name="Voisine"))
    demande.add(Project(id="ao-a-moi", organization_id=demande.get(Project, AO).organization_id, name="Le mien"))
    demande.commit()
    assert _demander(client, ligne).status_code == 200
    demande.query(Project).filter_by(id=AO).update({"organization_id": "org-voisine"})
    demande.commit()
    assert [_demander(client, ligne, projet).status_code for projet in (AO, "ao-a-moi")] == [404, 404]
