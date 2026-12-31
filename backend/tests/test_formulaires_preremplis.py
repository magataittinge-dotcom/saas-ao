"""Les formulaires Word de l'acheteur, préremplis au téléchargement (`GET /projects/{id}/formulaires/{piece}`)."""
import io

import pytest
from docx import Document

from models.memoire_config import MemoireConfig
from models.organization import Organization
from models.project import Project, ProjectDocument
from services import cadre_acheteur, formulaires_preremplis as fp
from services.libreoffice_isole import PdfConversionError

AO = "ao-formulaires"


def _word(*lignes) -> bytes:
    doc = Document()
    for ligne in lignes:
        doc.add_paragraph(ligne)
    sortie = io.BytesIO()
    doc.save(sortie)
    return sortie.getvalue()


ACTE = _word("Identification du titulaire", "Raison sociale : ………", "SIRET : ………", "Téléphone : ………", "Je soussigné ………")


@pytest.fixture
def poser(db_session, test_org, tmp_path, monkeypatch):
    """Une pièce de l'acheteur, sur le disque ; rend l'adresse de son formulaire."""
    monkeypatch.setattr(cadre_acheteur.file_storage, "UPLOADS_ROOT", tmp_path)
    fp._prerempli.cache_clear()
    cadre_acheteur._converti.cache_clear()
    test_org.siret, test_org.siret_verified, test_org.forme_juridique, test_org.telephone = "12345678200012", True, "SARL", None
    db_session.add(MemoireConfig(organization_id=test_org.id, gerant_nom="Camille Martin", gerant_titre="Gérante"))
    db_session.add(Project(id=AO, organization_id=test_org.id, name="Halle"))
    db_session.commit()

    def faire(nom="Acte d'engagement.docx", type_="acte_engagement_template", octets=ACTE, projet=AO, **plus) -> str:
        fichier = f"{projet}-{len(list(tmp_path.iterdir()))}{nom[nom.rfind('.'):]}"
        (tmp_path / fichier).write_bytes(octets)
        piece = ProjectDocument(id=f"p-{fichier}", project_id=projet, type=type_, file_name=nom, file_url=f"/uploads/{fichier}", extracted_text="", **plus)
        db_session.add(piece)
        db_session.commit()
        return f"/api/projects/{projet}/formulaires/{piece.id}"

    yield faire
    fp._prerempli.cache_clear()
    cadre_acheteur._converti.cache_clear()


def _lignes(octets: bytes) -> list[str]:
    return [p.text for p in Document(io.BytesIO(octets)).paragraphs]


def test_l_ecran_dit_ce_qui_est_ecrit_et_le_fichier_le_porte(client, poser, tmp_path):
    adresse = poser()
    assert client.get(f"{adresse}/apercu").json() == {"remplis": ["raison sociale", "SIRET", "nom du signataire"], "a_renseigner": ["téléphone"]}
    r = client.get(adresse)
    assert r.status_code == 200 and r.headers["content-type"].endswith("wordprocessingml.document")
    assert r.headers["content-disposition"] == "attachment; filename*=UTF-8''Acte%20d%27engagement.docx"
    assert _lignes(r.content) == ["Identification du titulaire", "Raison sociale : Synorix Test BTP", "SIRET : 123 456 782 00012", "Téléphone : ………",
                                  "Je soussigné Camille Martin"]
    assert next(tmp_path.iterdir()).read_bytes() == ACTE                     # l'original de l'acheteur n'a pas changé


def test_un_ccap_qui_vaut_acte_d_engagement_se_preremplit_un_autre_non(client, poser):
    assert client.get(f"{poser('01 CCAP valant AE.docx', 'ccap')}/apercu").json()["remplis"] == ["raison sociale", "SIRET", "nom du signataire"]
    assert client.get(f"{poser('CCAP.docx', 'ccap')}/apercu").json()["remplis"] == []


def test_mon_entreprise_change_le_formulaire_aussi(client, poser, db_session, test_org):
    adresse = poser()
    client.get(f"{adresse}/apercu")
    db_session.query(Organization).filter_by(id=test_org.id).update({"telephone": "02 97 00 00 00"})
    db_session.commit()
    assert client.get(f"{adresse}/apercu").json()["a_renseigner"] == []
    assert "Téléphone : 02 97 00 00 00" in _lignes(client.get(adresse).content)


def test_la_raison_sociale_passe_avant_le_nom_d_usage(client, poser, db_session, test_org):
    adresse = poser()
    db_session.query(MemoireConfig).filter_by(organization_id=test_org.id).update({"nom_entreprise": "Synorix"})
    db_session.commit()
    assert "Raison sociale : Synorix Test BTP" in _lignes(client.get(adresse).content)


def test_une_attestation_de_visite_ne_nomme_que_la_societe(client, poser):
    adresse = poser("Attestation.docx", "attestation_visite_template", _word("Je soussigné ………", "atteste que la société : ………"))
    assert client.get(f"{adresse}/apercu").json()["remplis"] == ["raison sociale"]
    assert _lignes(client.get(adresse).content) == ["Je soussigné ………", "atteste que la société : Synorix Test BTP"]


def test_forme_juridique_inconnue_l_ecran_dit_ce_qui_debloque_le_formulaire(client, poser, db_session, test_org):
    """« engage la société » ou « pour mon propre compte » ? Synorix ne choisit pas à la place de l'entreprise."""
    adresse = poser(octets=_word("B1 - Identification et engagement du titulaire", "☐ s’engage, sur la base de son offre et pour son propre compte ;",
                                 "[Indiquer le nom commercial et la dénomination sociale du soumissionnaire]", "☐ engage la société ……… sur la base de son offre ;"))
    assert client.get(f"{adresse}/apercu").json() == {"remplis": ["raison sociale"], "a_renseigner": []}
    db_session.query(Organization).filter_by(id=test_org.id).update({"forme_juridique": None})
    db_session.commit()
    assert client.get(f"{adresse}/apercu").json() == {"remplis": [], "a_renseigner": ["forme juridique"]}


@pytest.mark.parametrize("nom, type_, plus", [
    ("DC1.pdf", "dc1_template", {}), ("DPGF.xlsx", "dpgf_template", {}), ("DPGF.docx", "dpgf_template", {}), ("CCAP.docx", "ccap", {}),
    ("Cadre.docx", "cadre_reponse", {})])
def test_seul_un_formulaire_word_de_l_acheteur_se_preremplit(client, poser, nom, type_, plus):
    adresse = poser(nom, type_, **plus)
    assert client.get(adresse).status_code == 404
    assert client.get(f"{adresse}/apercu").json() == {"remplis": [], "a_renseigner": []}


def test_le_formulaire_que_l_entreprise_a_rempli_n_est_pas_une_trame(client, poser):
    adresse = poser("AE signé.docx", is_user_completed=True)
    assert [client.get(a).status_code for a in (adresse, f"{adresse}/apercu", f"{adresse}-inconnu/apercu")] == [404, 404, 404]


def test_un_fichier_abime_se_telecharge_tel_quel(client, poser):
    adresse = poser(octets=b"PK\x03\x04 pas un Word")
    assert client.get(f"{adresse}/apercu").json() == {"remplis": [], "a_renseigner": []}
    assert client.get(adresse).status_code == 404


def test_un_ancien_word_passe_par_libreoffice_une_seule_fois(client, poser, monkeypatch):
    lus = []
    monkeypatch.setattr(cadre_acheteur, "convertir_en_docx", lambda chemin, suffixe: lus.append(suffixe) or ACTE)
    adresse = poser("DC2.doc", "dc2_template", b"\xd0\xcf\x11\xe0")
    assert client.get(f"{adresse}/apercu").json()["remplis"]
    assert client.get(adresse).headers["content-disposition"].endswith("DC2.docx")
    assert lus == [".doc"]


def test_libreoffice_occupe_se_dit(client, poser, monkeypatch):
    def occupe(*_):
        raise PdfConversionError("Une autre conversion est en cours.", "attente")
    monkeypatch.setattr(cadre_acheteur, "convertir_en_docx", occupe)
    r = client.get(poser("DC2.odt", "dc2_template", b"PK"))
    assert r.status_code == 503 and r.headers["retry-after"]


def test_le_formulaire_d_une_autre_organisation_n_existe_pas(client, poser, db_session, test_user):
    db_session.add(Organization(id="org-voisine", name="Voisine"))
    db_session.add(Project(id="ao-voisin", organization_id="org-voisine", name="Voisin"))
    db_session.commit()
    ailleurs = poser(projet="ao-voisin")
    piece = ailleurs.rsplit("/", 1)[1]
    ici = f"/api/projects/{AO}/formulaires/{piece}"                          # sa pièce, demandée dans mon appel d'offres
    assert [client.get(a).status_code for a in (ailleurs, f"{ailleurs}/apercu", ici, f"{ici}/apercu")] == [404] * 4


@pytest.mark.parametrize("lignes, attendu", [
    (("3.3 Le présent marché est alloti en 10 lots distincts. Chaque lot constitue un marché attribué à un titulaire.",), "Lot 03 – Couverture"),
    ((), "Lot 03 – Couverture"),
    (("Le présent acte porte sur le lot désigné au règlement.",), None),            # il parle du sien : le doute ne dit rien
    (("Travaux de couverture",), None),                                               # son intitulé y est
    (("Lot n° ………",), None),                                                          # Synorix l'y écrit
])
def test_un_acte_sans_place_pour_le_lot_le_dit(client, poser, db_session, lignes, attendu):
    """Mairie : un seul acte pour dix lots, et nulle part où dire lequel."""
    db_session.query(Project).filter(Project.id == AO).update({"selected_lot": "lot3", "selected_lot_name": "Lot 03 — Couverture"})
    db_session.commit()
    adresse = poser(octets=_word("ACTE D'ENGAGEMENT", *lignes, "Raison sociale : ………"))
    assert client.get(f"{adresse}/apercu").json().get("lot_a_ecrire") == attendu
    autre = poser("Déclaration.docx", "dc2_template", octets=_word("Raison sociale : ………"))
    assert "lot_a_ecrire" not in client.get(f"{autre}/apercu").json()               # seul l'acte engage sur un lot


def test_un_marche_sans_lot_n_a_rien_a_ecrire(client, poser):
    assert "lot_a_ecrire" not in client.get(f"{poser()}/apercu").json()
