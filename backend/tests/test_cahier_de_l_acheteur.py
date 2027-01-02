"""Le CCAP et le CCTP que le règlement range dans les pièces de l'offre : ce sont les fichiers de l'acheteur, déjà dans le dossier.

Vu sur trois vrais règlements : la liste les disait facultatifs, à choisir au coffre-fort, et ils ne partaient pas dans l'archive."""
import pytest

from models.checklist_item import ChecklistItem
from models.compliance_item import ComplianceItem
from models.project import Project, ProjectDocument
from services.avancement_ao import avancements_par_projet
from services.cahiers_acheteur import vaut_acte
from tests.pdf_fabrique import pdf_texte
from tests.test_pieces_par_lot import AO, DPGF, _lignes, _liste, _ouvrir, _pieces_lues, _refaire, _trames, _zip, ao  # noqa: F401

CCAP = "Cahier des clauses administratives particulières (CCAP)"
CCTP = "Cahier des clauses techniques particulières (CCTP)"


def _demander(db, org, *pieces, quand="depot", si=None, lot="_commun"):
    """Les pièces que l'analyse relève dans le règlement : (nom, extrait)."""
    for nom, extrait in pieces:
        db.add(ComplianceItem(project_id=AO, exigence_text=f"Joindre : {nom}", category="offre", priority="obligatoire", lot=lot,
                              status="non_couvert", source_excerpt=extrait, piece={"type": "autre", "nom": nom, "quand": quand, "si": si}))
    db.commit()
    _refaire(db, org)


def _du_dossier(db, tmp_path, *pieces):
    """Les fichiers de l'acheteur, sur le disque : (nom, type, lots)."""
    for nom, _, _ in pieces:
        (tmp_path / nom).write_bytes(f"%PDF-1.4 {nom}".encode())
    _trames(db, *pieces)


def _cahiers(client):
    return [(l["details"], l["piece_nom"], l["status"], l["jointe"]) for l in _lignes(client, "cahier")]


def test_il_part_tel_quel_avec_l_offre(client, ao, test_org, tmp_path):  # noqa: F811
    _du_dossier(ao, tmp_path, ("CCAP.pdf", "ccap", ["all"]), ("CCAP.docx", "ccap", ["all"]), ("CCTP lot 1.pdf", "cctp", ["1"]),
                ("CCTP lot 00.pdf", "cctp", ["all"]), ("CCTP lot 2.pdf", "cctp", ["2"]))
    _demander(ao, test_org, (CCAP, "Le CCAP, cahier ci-joint, à accepter sans modification"), (CCTP, "Le CCTP et ses annexes"))
    prets = [(CCAP, "CCAP.pdf"), (f"{CCTP} : CCTP lot 00", "CCTP lot 00.pdf"), (f"{CCTP} : CCTP lot 1", "CCTP lot 1.pdf")]
    assert _cahiers(client) == [(nom, fichier, "present", True) for nom, fichier in prets]
    assert not any(l["signature_required"] or l["depose_le"] for l in _lignes(client, "cahier"))
    noms, avertissements = _zip(client)
    assert [n for n in noms if "CC" in n] == ["02_Offre/01_CCAP.pdf", "02_Offre/02_CCTP_lot_00.pdf", "02_Offre/03_CCTP_lot_1.pdf"]
    assert not any("CC" in a for a in avertissements)
    contenu = client.get(f"/api/projects/{AO}/export/detail").json()["pieces_zip"]
    assert {p["genre"] for p in contenu if "CC" in p["nom"]} == {"acheteur"}        # pas une pièce que l'entreprise a jointe
    _ouvrir(client, "lot2")
    assert [fichier for _, fichier, _, _ in _cahiers(client)] == ["CCAP.pdf", "CCTP lot 00.pdf", "CCTP lot 2.pdf"]


def test_mes_ao_le_compte_pret(client, ao, test_org, tmp_path):  # noqa: F811
    projet = ao.query(Project).filter_by(id=AO).one()
    avant = avancements_par_projet(ao, test_org.id, [projet])[AO].pieces
    _du_dossier(ao, tmp_path, ("CCAP.pdf", "ccap", ["all"]))
    _demander(ao, test_org, (CCAP, None))
    projet = ao.query(Project).filter_by(id=AO).one()
    apres = avancements_par_projet(ao, test_org.id, [projet])[AO].pieces
    assert (apres.pretes, apres.a_joindre) == (avant.pretes + 1, avant.a_joindre)


def test_rendu_signe_il_se_depose(client, ao, test_org, tmp_path):  # noqa: F811
    _du_dossier(ao, tmp_path, ("CCAP.pdf", "ccap", ["all"]))
    _demander(ao, test_org, ("CCAP daté et signé, avec la mention « Lu et approuvé »", "le CCAP daté et signé"))
    ligne, = _lignes(client, "cahier")
    assert (ligne["status"], ligne["jointe"], ligne["signature_required"]) == ("manquant", False, True)
    assert ligne["template_project_doc_id"] == "CCAP.pdf" and not any("CCAP" in n for n in _zip(client)[0])
    depot = client.post(f"/api/projects/{AO}/checklist/{ligne['id']}/upload-completed",
                        files={"file": ("CCAP signé.pdf", b"%PDF-1.4 scan", "application/pdf")})
    assert depot.status_code == 200, depot.text
    # un cahier signé puis scanné ne nomme pas l'entreprise : il n'est pas « à relire » pour autant
    assert (depot.json()["status"], depot.json()["a_relire"], depot.json()["motif"]) == ("present", False, None)
    assert [n for n in _zip(client)[0] if "CCAP" in n] == ["02_Offre/01_CCAP_signe.pdf"]


def test_la_version_signee_prend_sa_place_puis_la_rend(client, ao, test_org, tmp_path):  # noqa: F811
    _du_dossier(ao, tmp_path, ("CCAP.pdf", "ccap", ["all"]))
    _demander(ao, test_org, (CCAP, None))
    ligne, = _lignes(client, "cahier")
    depot = client.post(f"/api/projects/{AO}/checklist/{ligne['id']}/upload-completed",
                        files={"file": ("CCAP signé.pdf", b"%PDF-1.4 scan", "application/pdf")}).json()
    _refaire(ao, test_org)
    assert _cahiers(client) == [(CCAP, "CCAP signé.pdf", "present", True)]
    assert client.delete(f"/api/projects/{AO}/documents/{depot['completed_project_doc_id']}").status_code == 204
    assert _cahiers(client) == [(CCAP, "CCAP.pdf", "present", True)]
    assert ao.query(ProjectDocument).filter_by(id="CCAP.pdf").count() == 1 and (tmp_path / "CCAP.pdf").exists()


def test_non_concerne_il_reste_hors_du_dossier_et_y_revient(client, ao, test_org, tmp_path):  # noqa: F811
    _du_dossier(ao, tmp_path, ("CCAP.pdf", "ccap", ["all"]))
    _demander(ao, test_org, (CCAP, None))
    ligne, = _lignes(client, "cahier")
    for ecarte, jointe in ((True, False), (False, True)):
        assert client.post(f"/api/projects/{AO}/checklist/{ligne['id']}/non-concerne", json={"non_concerne": ecarte}).status_code == 200
        assert _lignes(client, "cahier")[0]["jointe"] is jointe
        assert any("CCAP" in n for n in _zip(client)[0]) is jointe


def test_chaque_cahier_garde_son_choix(client, ao, test_org, tmp_path):  # noqa: F811
    _du_dossier(ao, tmp_path, ("CCAP.pdf", "ccap", ["all"]), ("CCTP.pdf", "cctp", ["all"]))
    _demander(ao, test_org, (CCAP, None), (CCTP, None))
    assert client.post(f"/api/projects/{AO}/checklist/{_lignes(client, 'cahier')[1]['id']}/non-concerne", json={"non_concerne": True}).status_code == 200
    _refaire(ao, test_org)
    assert [(nom, jointe) for nom, _, _, jointe in _cahiers(client)] == [(CCAP, True), (CCTP, False)]


@pytest.mark.parametrize("quand, si, etat", [("attribution", None, ("attribution", "obligatoire")), ("depot", "au_choix", ("depot", "facultatif"))])
def test_demande_plus_tard_ou_au_choix_il_ne_part_pas(client, ao, test_org, tmp_path, quand, si, etat):  # noqa: F811
    _du_dossier(ao, tmp_path, ("CCAP.pdf", "ccap", ["all"]))
    _demander(ao, test_org, (CCAP, None), quand=quand, si=si)
    ligne, = _lignes(client, "cahier")
    assert (ligne["phase"], ligne["obligation"], ligne["jointe"]) == (*etat, False)


def test_le_dossier_ne_l_a_pas_a_part(client, ao, test_org, tmp_path):  # noqa: F811
    """Réuni avec le règlement dans un seul fichier, ou général : l'acte d'engagement vaut acceptation, sauf s'il doit être signé."""
    _du_dossier(ao, tmp_path, ("CCAP.pdf", "ccap", ["all"]))
    _demander(ao, test_org, (CCTP, None), ("CCAG Travaux", None))
    assert _lignes(client, "cahier") == []
    assert [(l["details"], l["source_kind"], l["obligation"]) for l in _lignes(client, "autre")] == [
        (CCTP, "vault", "facultatif"), ("CCAG Travaux", "vault", "facultatif")]
    _demander(ao, test_org, ("CCTP du lot, paraphé", None))         # la même pièce, demandée plus fort
    assert [(l["details"], l["obligation"]) for l in _lignes(client, "autre")] == [("CCTP du lot, paraphé", "obligatoire"), ("CCAG Travaux", "facultatif")]


def test_un_seul_cahier_pour_les_deux(client, ao, test_org, tmp_path):  # noqa: F811
    _du_dossier(ao, tmp_path, ("CCP.pdf", "ccp", ["all"]))
    _demander(ao, test_org, (CCAP, None), (CCTP, None))
    assert _cahiers(client) == [(CCAP, "CCP.pdf", "present", True), (CCTP, "CCP.pdf", "present", True)]
    assert [n for n in _zip(client)[0] if "CC" in n] == ["02_Offre/01_CCP.pdf"]


def test_le_ccap_retire_du_dossier_quitte_la_liste(client, ao, test_org, tmp_path):  # noqa: F811
    _du_dossier(ao, tmp_path, ("CCAP.pdf", "ccap", ["all"]))
    _demander(ao, test_org, (CCAP, None))
    assert client.delete(f"/api/projects/{AO}/documents/CCAP.pdf").status_code == 204
    _pieces_lues()
    ao.expire_all()
    assert _lignes(client, "cahier") == [] and [l["obligation"] for l in _lignes(client, "autre")] == ["facultatif"]
    assert ao.query(ChecklistItem).filter_by(project_id=AO, template_project_doc_id="CCAP.pdf").count() == 0
    # déposé de nouveau, puis rangé ailleurs par la personne : la liste suit
    depot = client.post(f"/api/projects/{AO}/documents", files={"file": ("CCAP.pdf", pdf_texte(["CCAP du marché"]), "application/pdf")})
    assert depot.status_code == 200, depot.text
    _pieces_lues()
    assert [(fichier, jointe) for _, fichier, _, jointe in _cahiers(client)] == [("CCAP.pdf", True)]
    assert client.patch(f"/api/projects/{AO}/documents/{_lignes(client, 'cahier')[0]['template_project_doc_id']}", json={"type": "autre"}).status_code == 200
    assert _lignes(client, "cahier") == []


def test_un_dossier_sans_demande_garde_sa_liste(client, ao, test_org, tmp_path):  # noqa: F811
    """Un CCAP que personne ne demande n'ajoute aucune ligne."""
    avant = len(_liste(client))
    _du_dossier(ao, tmp_path, ("CCAP.pdf", "ccap", ["all"]))
    _refaire(ao, test_org)
    assert len(_liste(client)) == avant and _lignes(client, "cahier") == []


# ─── Ce que les CCTP demandent avec l'offre, et que le règlement ne cite pas ─────────────────────────────────────────

def _dans_le_cctp(db, org, *pieces, fichier="CCTP lot 1.pdf"):
    """Les pièces que l'analyse relève dans un CCTP du lot 1 : (code, nom, si)."""
    for code, nom, si in pieces:
        db.add(ComplianceItem(project_id=AO, exigence_text=f"Remettre avec l'offre : {nom}", category="technique", priority="obligatoire", lot="lot1",
                              status="non_couvert", source_document=fichier, source_page=4, source_excerpt=f"AVEC L'OFFRE : {nom}",
                              piece={"type": code, "nom": nom, "si": si}))
    db.commit()
    _refaire(db, org)


def test_les_pieces_que_le_cctp_demande_sont_dans_la_liste_du_lot(client, ao, test_org, tmp_path):  # noqa: F811
    """Vu sur trois vrais CCTP sur six : l'entreprise qui ne lit que le règlement les oublie."""
    _dans_le_cctp(ao, test_org, ("autre", "Nomenclature du matériel proposé", None), ("autre", "Notice du matériel équivalent", "autre"),
                  ("dpgf", "DPGF signée", None))
    lues = [(l["details"], l["phase"], l["obligation"]) for l in _lignes(client, "autre")]
    assert lues == [("Nomenclature du matériel proposé", "depot", "obligatoire"), ("Notice du matériel équivalent", "depot", "si_concerne")]
    assert _lignes(client, "autre")[0]["source_in_rc"].startswith("AVEC L'OFFRE") and _lignes(client, "autre")[0]["source_page"] == 4
    assert _lignes(client, "autre")[0]["avec_l_offre"]          # rangée dans 02_Offre, pas avec la candidature
    assert len(_lignes(client, DPGF)) == 1                    # celle du règlement, pas une seconde
    _ouvrir(client, "lot2")
    assert _lignes(client, "autre") == []


def test_un_cctp_qui_se_veut_signe_ne_fait_signer_que_lui(client, ao, test_org, tmp_path):  # noqa: F811
    _du_dossier(ao, tmp_path, ("CCTP lot 00.pdf", "cctp", ["all"]), ("CCTP lot 1.pdf", "cctp", ["1"]))
    _dans_le_cctp(ao, test_org, ("autre", "CCTP dûment accepté et signé", None))
    ligne, = _lignes(client, "cahier")
    assert (ligne["details"], ligne["template_project_doc_id"], ligne["status"]) == ("CCTP dûment accepté et signé", "CCTP lot 1.pdf", "manquant")
    _dans_le_cctp(ao, test_org, ("autre", "CCTP signé", None), fichier="CCTP lot 00.pdf")
    assert [l["template_project_doc_id"] for l in _lignes(client, "cahier")] == ["CCTP lot 00.pdf", "CCTP lot 1.pdf"]


def test_le_reglement_les_veut_tous_et_l_un_se_veut_signe(client, ao, test_org, tmp_path):  # noqa: F811
    _du_dossier(ao, tmp_path, ("CCTP lot 00.pdf", "cctp", ["all"]), ("CCTP lot 1.pdf", "cctp", ["1"]))
    _dans_le_cctp(ao, test_org, ("autre", "CCTP dûment accepté et signé", None))
    _demander(ao, test_org, (CCTP, None))
    assert [l["template_project_doc_id"] for l in _lignes(client, "cahier")] == ["CCTP lot 00.pdf", "CCTP lot 1.pdf"]


# ── « CCAP valant acte d'engagement » : un seul fichier, à compléter et à rendre ─────────────────────────────────────

@pytest.mark.parametrize("nom, texte, attendu", [
    ("01 CCAP valant AE.docx", "", True), ("CCAP-AE.pdf", "", True), ("CCP valant acte d'engagement.pdf", "", True),
    ("Piece 2.docx", "Cahier des Clauses Administratives Particulières\n(C.C.A.P.)\nValant acte d’engagement", True),
    ("CCP.pdf", "C.C.P.\nLe présent document tient lieu de contrat.\nCCP tenant lieu d'acte d'engagement", True),
    ("CCAP.pdf", "Cahier des clauses administratives particulières", False), ("CCAP annexe 1 AE.pdf", "", False),
    ("CCAP.pdf", "C.C.A.P.\nLa signature du candidat vaut acceptation de l'acte d'engagement", False),
    ("CCAP.pdf", "C.C.A.P.\n" + "Les prix sont fermes. " * 100 + "Le devis signé vaut acte d'engagement.", False),
    ("CCAP.pdf", "C.C.A.P.\n" + "Sommaire. " * 200 + "Le présent document qui, signé par l’Acheteur1 et le titulaire, vaut acte\nd'engagement et CCAP.", True),
    ("CONTRAT_LOT10.docx", "CONTRAT\n" + "Sommaire. " * 200 + "Le contrat comprend :\n1. Ce contrat (valant acte d’engagement et CCAP) et ses annexes", True),
    ("CONTRAT_LOT10.docx", "CONTRAT\n" + "Sommaire. " * 200 + "Ce contrat est complété par l'ATTRI1. Elle vaut acte d'engagement.", False),
    ("CCAP.pdf", "C.C.A.P.\n" + "Sommaire. " * 200 + "Le présent document complète le RC. L'ATTRI1 vaut acte d'engagement.", False),
])
def test_un_ccap_dit_quand_il_vaut_acte_d_engagement(nom, texte, attendu):
    assert vaut_acte(nom, texte) is attendu


@pytest.mark.parametrize("reglement, cahiers, attendu", [
    ("Cahier des Clauses\nAdministratives Particulières (CCAP) valant acte d’engagement et ses annexes", ["CCAP.pdf"], "CCAP.pdf"),
    ("Le CCAP, le CCTP. Le devis valant acte d'engagement", ["CCAP.pdf"], None),
    ("Le C.C.A.P. valant acte d'engagement", ["CCAP lot 1.pdf", "CCAP lot 2.pdf"], None),                # lequel ?
])
def test_le_reglement_dit_que_le_ccap_vaut_acte_d_engagement(client, ao, test_org, tmp_path, reglement, cahiers, attendu):  # noqa: F811
    ao.query(ProjectDocument).filter_by(project_id=AO, type="acte_engagement_template").delete()
    ao.query(ProjectDocument).filter(ProjectDocument.project_id == AO, ProjectDocument.type.in_(["rc", "ccap"])).delete()
    _du_dossier(ao, tmp_path, ("RC du marché.pdf", "rc", ["all"]), *((nom, "ccap", ["all"]) for nom in cahiers))
    ao.query(ProjectDocument).filter_by(project_id=AO, file_name="RC du marché.pdf").update({"extracted_text": reglement})
    ao.commit()
    _refaire(ao, test_org)
    trames = {l["template_project_doc_id"] for l in _lignes(client, "acte_engagement_template")} - {None}
    assert [ao.get(ProjectDocument, t).file_name for t in trames] == ([attendu] if attendu else [])


@pytest.mark.parametrize("nom, dit", [("01 CCAP valant AE.docx", "le cahier des clauses administratives"), ("Contrat valant AE et CCAP.doc", "le contrat")])
def test_le_ccap_qui_vaut_acte_d_engagement_est_le_modele_a_completer(client, ao, test_org, tmp_path, nom, dit):  # noqa: F811
    """Vu sur un vrai marché d'hôpital : « 01 CCAP valant AE.docx » était dans le dossier, et la ligne disait « à demander au maître d'ouvrage »."""
    ao.query(ProjectDocument).filter_by(project_id=AO, type="acte_engagement_template").delete()
    _du_dossier(ao, tmp_path, ("CCAP.pdf", "ccap", ["all"]), (nom, "ccap", ["all"]))
    _refaire(ao, test_org)
    (acte,) = _lignes(client, "acte_engagement_template")
    assert acte["details"].endswith(f", {dit} en tient lieu")
    assert ao.get(ProjectDocument, acte["template_project_doc_id"]).file_name == nom
    _du_dossier(ao, tmp_path, ("AE.docx", "acte_engagement_template", ["all"]))              # l'acte à part passe devant
    _refaire(ao, test_org)
    (acte,) = _lignes(client, "acte_engagement_template")
    assert ao.get(ProjectDocument, acte["template_project_doc_id"]).file_name == "AE.docx" and "tient lieu" not in acte["details"]
