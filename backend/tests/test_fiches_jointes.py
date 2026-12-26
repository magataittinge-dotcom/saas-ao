"""La fiche de « Mon entreprise » jointe à un dossier en un geste.

Le règlement demande les effectifs, le matériel, le chiffre d'affaires, les travaux déjà faits. Le profil les a : la liste demandait
quand même un fichier à fabriquer soi-même, à télécharger puis à redéposer."""
from datetime import timedelta

import pytest

from models.audit_log import AuditLog
from models.checklist_item import ChecklistItem
from models.document import Document
from models.memoire_config import MemoireConfig
from models.organization import Organization
from models.reference import Reference
from services import fiches_jointes
from services.heure_paris import aujourdhui
from tests.test_pieces_du_coffre_pretes import PID, _ligne, _lire, _noms_du_zip, _piece, uploads  # noqa: F401

ORG = "org-test-1"


@pytest.fixture
def pdfs(monkeypatch):
    """Le texte de chaque fiche fabriquée : LibreOffice est joué par `test_la_vraie_fiche…`."""
    from services import fiches_rendu
    faits = []

    def fabriquer(format_, donnees, *_):
        faits.append(donnees)
        return b"%PDF-1.7 fiche " + str(len(faits)).encode(), "application/pdf"
    monkeypatch.setattr(fiches_rendu, "fabriquer", fabriquer)
    return faits


@pytest.fixture
def profil(db_session, test_org):
    cfg = MemoireConfig(organization_id=ORG, effectifs_par_categorie=[{"categorie": "ouvrier", "effectif": 9}],
                        materiel_liste=[{"quantite": 2, "designation": "Mini-pelle 5 t"}],
                        chiffre_affaires=[{"annee": "2025", "montant": "1 640 000", "effectif_moyen": 12},
                                          {"annee": "2024", "montant": "1 420 000", "effectif_moyen": 11}])
    db_session.add_all([cfg, Reference(organization_id=ORG, intitule="Rue des Grèbes", maitre_ouvrage="Commune de Valdoie",
                                       annee=2025, is_reference=True)])
    db_session.commit()
    return cfg


def _joindre(client, ligne, statut=200, ao=PID):
    r = client.post(f"/api/projects/{ao}/checklist/{ligne}/fiche")
    assert r.status_code == statut, r.text
    return r.json()


def _fiches(db):
    db.expire_all()
    return db.query(Document).filter(Document.organization_id == ORG).order_by(Document.uploaded_at).all()


@pytest.mark.parametrize("type_, rubrique, type_coffre", [
    ("effectifs", "moyens", "effectifs"), ("moyens_materiels", "moyens", "effectifs"),
    ("chiffre_affaires", "identite", "chiffre_affaires"), ("attestation_travaux", "references_certifications", "attestation_travaux"),
])
def test_la_fiche_repond_a_la_piece_et_part_dans_le_dossier(client, db_session, uploads, pdfs, profil, type_, rubrique, type_coffre):  # noqa: F811
    _ligne(db_session, "l1", type_)
    jointe = _joindre(client, "l1")
    (fiche,) = _fiches(db_session)
    assert jointe["linked_document_id"] == fiche.id and jointe["status"] == "present"
    assert (fiche.type, fiche.issued_date) == (type_coffre, aujourdhui()) and fiche.file_name == f"Fiche_entreprise_{rubrique}_Synorix_Test_BTP.pdf"
    assert (uploads / fiche.file_url.removeprefix("/uploads/")).read_bytes().startswith(b"%PDF")
    lue = _lire(client)["l1"]
    assert lue["jointe"] and lue["piece_nom"] == fiche.file_name and lue["depose_le"]
    assert any("Fiche_entreprise" in n for n in _noms_du_zip(client))
    assert db_session.query(AuditLog).filter_by(action="vault.fiche", target_id=fiche.id).count() == 1


def test_une_seule_fiche_tant_que_le_profil_ne_change_pas(client, db_session, uploads, pdfs, profil):  # noqa: F811
    _ligne(db_session, "l1", "effectifs")
    _joindre(client, "l1")
    _joindre(client, "l1")
    assert len(pdfs) == 1 and len(_fiches(db_session)) == 1
    db_session.get(MemoireConfig, profil.id).effectifs_par_categorie = [{"categorie": "ouvrier", "effectif": 14}]
    db_session.commit()
    _joindre(client, "l1")
    ancienne, nouvelle = _fiches(db_session)
    assert len(pdfs) == 2 and _lire(client)["l1"]["linked_document_id"] == nouvelle.id != ancienne.id


def test_une_fiche_a_la_corbeille_ne_ressert_pas(client, db_session, uploads, pdfs, profil):  # noqa: F811
    _ligne(db_session, "l1", "effectifs")
    _joindre(client, "l1")
    (jetee,) = _fiches(db_session)
    assert client.delete(f"/api/documents/{jetee.id}").status_code == 204
    _joindre(client, "l1")
    assert len(pdfs) == 2 and _lire(client)["l1"]["linked_document_id"] != jetee.id


def test_la_meme_fiche_couvre_les_effectifs_et_le_materiel_sans_toucher_au_choix_du_client(client, db_session, uploads, pdfs, profil):  # noqa: F811
    _piece(db_session, uploads, ORG, "liste-materiel", "autre", category="unclassified", status="unclassified")
    for id_, type_, lie in (("eff", "effectifs", None), ("mat", "moyens_materiels", None), ("mat2", "moyens_materiels", "liste-materiel"),
                            ("ca", "chiffre_affaires", None), ("trav", "attestation_travaux", None)):
        _ligne(db_session, id_, type_, lie, status="present" if lie else "manquant")
    _ligne(db_session, "nc", "moyens_materiels", status="non_applicable")
    db_session.get(ChecklistItem, "mat2").depose_le = db_session.get(Document, "liste-materiel").uploaded_at
    db_session.commit()
    fiche = _joindre(client, "eff")["linked_document_id"]
    lignes = _lire(client)
    assert {i: l["linked_document_id"] for i, l in lignes.items()} == {
        "eff": fiche, "mat": fiche, "mat2": "liste-materiel", "ca": None, "trav": None, "nc": None}
    assert lignes["mat"]["jointe"] and lignes["nc"]["status"] == "non_applicable"
    # le profil change : la fiche refaite prend la place de l'ancienne partout où elle était
    db_session.get(MemoireConfig, profil.id).materiel_liste = [{"quantite": 3, "designation": "Compacteur"}]
    db_session.commit()
    refaite = _joindre(client, "mat")["linked_document_id"]
    lignes = _lire(client)
    assert refaite != fiche and lignes["eff"]["linked_document_id"] == refaite and lignes["mat2"]["linked_document_id"] == "liste-materiel"


def test_la_piece_choisie_avant_laisse_sa_place_et_sa_signature(client, db_session, uploads, pdfs, profil):  # noqa: F811
    _piece(db_session, uploads, ORG, "ma-liste", "effectifs", issued_date=aujourdhui() - timedelta(days=9))
    _ligne(db_session, "l1", "effectifs", "ma-liste", status="present")
    db_session.get(ChecklistItem, "l1").signature_confirmed = True
    db_session.commit()
    jointe = _joindre(client, "l1")
    assert jointe["linked_document_id"] != "ma-liste" and not jointe["signature_confirmed"]


@pytest.mark.parametrize("type_, mot", [("effectifs", "effectifs"), ("moyens_materiels", "matériel"),
                                        ("chiffre_affaires", "chiffre d’affaires"), ("attestation_travaux", "chantiers")])
def test_un_profil_qui_ne_dit_rien_du_sujet_ne_donne_pas_de_fiche(client, db_session, test_org, uploads, pdfs, type_, mot):  # noqa: F811
    from models.team_member import TeamMember
    db_session.add_all([TeamMember(organization_id=ORG, name="Camille Lambert", role="Conduite de travaux"),
                        MemoireConfig(organization_id=ORG, gestion_securite="PPSPS pour chaque chantier.")])
    db_session.get(Organization, ORG).effectif_tranche = "10 à 19 salariés"
    _ligne(db_session, "l1", type_)
    detail = _joindre(client, "l1", 409)["detail"]
    assert mot in detail and "Mon entreprise" in detail
    assert not pdfs and not _fiches(db_session)


def test_le_materiel_absent_du_profil_ne_se_dit_pas_joint_avec_les_effectifs(client, db_session, uploads, pdfs, profil):  # noqa: F811
    db_session.get(MemoireConfig, profil.id).materiel_liste = []
    _ligne(db_session, "eff", "effectifs")
    _ligne(db_session, "mat", "moyens_materiels")
    _joindre(client, "eff")
    assert _lire(client)["mat"]["linked_document_id"] is None


def test_une_piece_sans_fiche_ou_a_remplir_est_refusee(client, db_session, uploads, pdfs, profil):  # noqa: F811
    _ligne(db_session, "kbis", "kbis")
    _ligne(db_session, "form", "effectifs")
    db_session.get(ChecklistItem, "form").source_kind = "dce_template"
    db_session.commit()
    for ligne in ("kbis", "form"):
        assert "joignez votre fichier" in _joindre(client, ligne, 400)["detail"]
    _joindre(client, "inconnue", 404)


def test_le_dossier_d_une_autre_entreprise_reste_ferme(client, db_session, uploads, pdfs, profil):  # noqa: F811
    from models.project import Project
    db_session.add_all([Organization(id="org-b", name="Autre"), Project(id="ao-b", organization_id="org-b", name="AO B")])
    db_session.flush()
    db_session.add(ChecklistItem(id="lb", project_id="ao-b", document_type_required="effectifs", source_kind="vault", document_group="fournir",
                                 status="manquant", details="Effectifs"))
    db_session.commit()
    _joindre(client, "lb", 404, ao="ao-b")
    _joindre(client, "lb", 404)
    assert not pdfs and not _fiches(db_session)


def test_la_fiche_d_une_autre_entreprise_ne_ressert_jamais(client, db_session, uploads, pdfs, profil):  # noqa: F811
    _ligne(db_session, "l1", "effectifs")
    _joindre(client, "l1")
    (fiche,) = _fiches(db_session)
    db_session.add(Organization(id="org-b", name="Autre"))
    db_session.flush()
    fiche.organization_id = "org-b"
    db_session.commit()
    _joindre(client, "l1")
    assert len(pdfs) == 2


def test_l_espace_plein_et_la_conversion_en_echec_ne_laissent_rien(client, db_session, uploads, pdfs, profil, monkeypatch):  # noqa: F811
    from services import fiches_rendu, stockage
    from services.libreoffice_isole import PdfConversionError
    _ligne(db_session, "l1", "effectifs")
    monkeypatch.setattr(stockage, "quota_octets", lambda plan: 5)
    assert "espace de stockage" in _joindre(client, "l1", 413)["detail"]

    def echec(*_):
        raise PdfConversionError("Le PDF n’a pas pu être produit. Réessayez dans un instant.")
    monkeypatch.setattr(fiches_rendu, "fabriquer", echec)
    assert "Réessayez" in _joindre(client, "l1", 503)["detail"]
    assert not _fiches(db_session) and not list(uploads.rglob("*.pdf")) and _lire(client)["l1"]["status"] == "manquant"


def test_la_vraie_fiche_porte_les_effectifs_moyens_demandes(client, db_session, uploads, profil):  # noqa: F811
    """« les effectifs moyens annuels du candidat pour les trois dernières années » : dans la fiche, année par année."""
    from services.libreoffice_isole import soffice_available
    if not soffice_available():
        pytest.skip("LibreOffice absent")
    import io

    from pypdf import PdfReader
    _ligne(db_session, "l1", "effectifs")
    _joindre(client, "l1")
    (fiche,) = _fiches(db_session)
    pdf = (uploads / fiche.file_url.removeprefix("/uploads/")).read_bytes()
    texte = " ".join("\n".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf)).pages).split())
    assert "Effectif moyen 2025" in texte and "Effectif moyen 2024" in texte and "Mini-pelle 5 t" in texte
    assert fiches_jointes.FICHES["effectifs"].type_document == fiche.type


def test_l_ecran_propose_les_memes_fiches_que_le_serveur():
    import re
    from pathlib import Path
    source = (Path(__file__).parents[2] / "frontend/src/lib/fichesDuDossier.ts").read_text(encoding="utf-8")
    bloc = source[source.index("const FICHES"):]
    ecran = {t: r or "moyens" for t, r in re.findall(r"^  (\w+): (?:MOYENS|\{ rubrique: '(\w+)')", bloc, re.M)}
    assert ecran == {t: f.rubrique for t, f in fiches_jointes.FICHES.items()}
