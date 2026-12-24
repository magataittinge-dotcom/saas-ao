"""S-17 (audit de sécurité, P2) — corps sans longueur maximale : au-delà de la colonne, Postgres refusait et le client
recevait 500 « Erreur interne » ; les textes du profil, sans borne, partaient dans le prompt du mémoire.

Désormais chaque texte est borné dans le schéma (aligné sur sa colonne ; 20 000 caractères pour les textes du
profil) : 422 avec le champ en cause, jamais 500. Valeurs inventées.

Décembre 2026 : les mêmes longueurs, pour ce que l'IA lit dans un dossier (un maître d'ouvrage de plus de 255 caractères
faisait échouer l'analyse après l'avoir payée), et la liste fermée des textes qu'une route accepte sans borne."""
import pytest
from sqlalchemy import String

from database import Base
from main import app
from models.project import Project, ProjectDocument
from services.texte_libre import abreger


@pytest.fixture
def projet(db_session, test_org):
    db_session.add(Project(id="p-s17", organization_id=test_org.id, name="AO S-17"))
    db_session.commit()


@pytest.mark.parametrize("champ,taille", [("name", 501), ("maitre_ouvrage", 256)])
def test_ao_trop_long_422(client, projet, champ, taille):
    r = client.patch("/api/projects/p-s17", json={champ: "a" * taille})
    assert r.status_code == 422
    assert champ in r.text


def test_creation_d_ao_trop_long_422(client):
    assert client.post("/api/projects", json={"name": "a" * 501}).status_code == 422
    assert client.post("/api/projects", json={"name": "AO", "maitre_ouvrage": "m" * 256}).status_code == 422


def test_ao_a_la_limite_passe(client, projet):
    assert client.patch("/api/projects/p-s17", json={"name": "a" * 500, "maitre_ouvrage": "m" * 255}).status_code == 200


@pytest.mark.parametrize("champ,taille", [
    ("name", 256), ("address", 20_001), ("presentation", 20_001), ("historique", 20_001), ("activites", 20_001),
    ("organigramme", 20_001), ("moyens_informatiques", 20_001), ("vehicules", 20_001), ("materiel", 20_001),
    ("fournisseurs", 20_001),
])
def test_profil_trop_long_422(client, champ, taille):
    r = client.patch("/api/organizations/me", json={champ: "a" * taille})
    assert r.status_code == 422, r.text


def test_profil_a_la_limite_passe(client):
    assert client.patch("/api/organizations/me", json={"presentation": "a" * 20_000}).status_code == 200


@pytest.mark.parametrize("champ,taille", [("name", 256), ("role", 256), ("specialite", 256), ("certifications", 501)])
def test_personne_cle_trop_longue_422(client, champ, taille):
    corps = {"name": "Chef", "role": "Chef de chantier", champ: "a" * taille}
    assert client.post("/api/users/team", json=corps).status_code == 422


def test_inscription_nom_d_entreprise_trop_long_422():
    from pydantic import ValidationError
    from schemas.auth import SyncRequest
    with pytest.raises(ValidationError):
        SyncRequest(organization_name="a" * 256)
    with pytest.raises(ValidationError):
        SyncRequest(siret="1" * 40)
    assert SyncRequest(organization_name="a" * 255).organization_name


# ── Toutes les routes ────────────────────────────────────────────────────────

# Modèle de corps → table où ses textes sont rangés : jamais plus longs que leur colonne.
TABLES = {
    "OrganizationUpdate": "organizations", "TeamMemberCreate": "team_members", "TeamMemberUpdate": "team_members",
    "ReferenceCreate": "references", "ReferenceUpdate": "references", "QualificationCreate": "qualifications",
    "QualificationUpdate": "qualifications", "ProjectCreate": "projects", "ProjectUpdate": "projects",
    "ProjectDocumentUpdate": "project_documents", "DocumentUpdateRequest": "documents",
    "MemoireConfigUpdate": "memoire_configs", "BordereauIn": "fiches_entreprise",
}
# Sans borne au schéma, et pourquoi c'est sans risque.
SANS_BORNE = {
    ("FromProjectDocRequest", "project_doc_id"): "comparé à la base, jamais écrit",
    ("DismissVaultPromptRequest", "project_doc_id"): "comparé à la base, jamais écrit",
    ("QualificationCreate", "document_id"): "doit désigner un document de l'entreprise",
    ("QualificationUpdate", "document_id"): "doit désigner un document de l'entreprise",
    ("LinkVaultDocBody", "document_id"): "doit désigner un document de l'entreprise",
    ("LotRenamePayload", "user_label"): "200 caractères, dans la route",
    ("ChecklistItemPatch", "status"): "liste fermée, dans la route",
    ("ChecklistItemPatch", "details"): "coupé à 500 caractères, dans la route",
    ("StructureTextRequest", "text"): "borné par son validateur",
    ("PassageRewriteRequest", "passage"): "borné par son validateur",
    ("LigneChiffreAffaires", "exercice_debut"): "une date, par son validateur",
    ("LigneChiffreAffaires", "exercice_fin"): "une date, par son validateur",
    ("LigneHabilitation", "valide_jusqu"): "une date, par son validateur",
    ("MemoireConfigUpdate", "departements_intervention"): "des départements connus, par son validateur",
    ("CheckoutRequest", "plan"): "liste fermée, dans la route",
    ("_Choix", "ids"): "comparés à la base, jamais écrits",
    ("_Choix", "lecture_ids"): "comparés à la base, jamais écrits",
    ("PreferencesIn", "departements"): "des départements connus, par son validateur",
    ("PreferencesIn", "derniere_visite"): "une date, par son validateur",
    ("VillePreferences", "departement"): "un département connu, par son validateur",
}


def _textes_acceptes() -> dict:
    """{(modèle, champ): longueur maximale, ou None} pour chaque texte du corps d'une requête JSON, d'après OpenAPI."""
    schema = app.openapi()
    modeles = schema["components"]["schemas"]
    trouves: dict = {}

    def bornes(noeud) -> list:
        """La borne de chaque forme « texte » du nœud ; un texte à liste fermée, à motif ou à format n'en a pas besoin."""
        if noeud.get("type") == "string":
            libre = not {"enum", "const", "pattern", "format"} & noeud.keys()
            return [noeud.get("maxLength")] if libre else []
        sous = [*noeud.get("anyOf", []), *noeud.get("oneOf", []), *([noeud["items"]] if isinstance(noeud.get("items"), dict) else [])]
        return [b for n in sous for b in bornes(n)]

    def visiter(noeud) -> None:
        if isinstance(noeud, dict):
            nom = str(noeud.get("$ref", "")).rpartition("/")[2]
            if nom and nom not in vus:
                vus.add(nom)
                for champ, propriete in modeles[nom].get("properties", {}).items():
                    if (formes := bornes(propriete)):
                        trouves[(nom, champ)] = None if None in formes else max(formes)
                visiter(modeles[nom])
            for valeur in noeud.values():
                visiter(valeur)
        elif isinstance(noeud, list):
            for valeur in noeud:
                visiter(valeur)

    vus: set = set()
    for chemin in schema["paths"].values():
        for methode in chemin.values():
            visiter((methode.get("requestBody") or {}).get("content", {}).get("application/json", {}))
    return trouves


def test_chaque_texte_accepte_par_une_route_est_borne():
    textes = _textes_acceptes()
    assert len(textes) > 80                       # la lecture d'OpenAPI voit bien les corps
    assert {cle for cle, borne in textes.items() if borne is None} == set(SANS_BORNE)


def test_un_texte_accepte_tient_dans_sa_colonne():
    textes, verifies = _textes_acceptes(), 0
    for (modele, champ), borne in textes.items():
        colonne = Base.metadata.tables[TABLES[modele]].columns.get(champ) if modele in TABLES else None
        if colonne is not None and isinstance(colonne.type, String) and colonne.type.length:
            assert borne is not None and borne <= colonne.type.length, f"{modele}.{champ}"
            verifies += 1
    assert verifies > 35


def test_profil_et_redaction_trop_longs_422(client, projet):
    for champ, taille in (("gerant_nom", 256), ("zone_intervention", 501), ("historique", 20_001)):
        assert client.put("/api/memoire-config", json={champ: "a" * taille}).status_code == 422, champ
        r = client.post("/api/projects/p-s17/memoire/generate", json={"profile_overrides": {champ: "a" * taille}})
        assert r.status_code == 422, champ
    assert client.put("/api/memoire-config", json={"postes_cles": [{"poste": "x" * 20_001}]}).status_code == 422
    assert client.put("/api/memoire-config", json={"gerant_nom": "a" * 255, "historique": "a" * 20_000,
                                                   "postes_cles": [{"poste": "Gérant", "nom": "", "role": ""}]}).status_code == 200


def test_reference_trop_longue_422_et_statut_inconnu_422(client):
    corps = {"intitule": "Groupe scolaire"}
    for champ, taille in (("intitule", 501), ("adresse", 501), ("maitre_ouvrage", 256), ("maitre_oeuvre", 256), ("lot", 256)):
        assert client.post("/api/references", json={**corps, champ: "a" * taille}).status_code == 422, champ
    assert client.post("/api/references", json={**corps, "statut": "terminé"}).status_code == 422
    assert client.post("/api/references", json={**corps, "statut": "gagné", "lot": "l" * 255}).status_code == 200


# ── Ce qui est lu dans un dossier : abrégé, jamais refusé ─────────────────────

def test_abreger_coupe_au_mot_et_le_dit():
    assert abreger("  Commune \n de   Gueux ", 40) == "Commune de Gueux"
    assert abreger("Réfection des façades, menuiseries", 24) == "Réfection des façades…"
    assert abreger("a" * 300, 255) == "a" * 254 + "…"
    assert abreger("mot " * 100, 21) == "mot mot mot mot mot…"
    assert abreger(None, 10) == ""
    for longueur in (20, 120, 255):
        assert len(abreger("Groupement de commandes de la communauté de communes " * 12, longueur)) <= longueur


def test_le_nom_d_un_lot_tres_long_est_abrege_pas_refuse(client, projet, db_session):
    nom = "Lot 3 — " + "Menuiseries extérieures aluminium, occultations, serrurerie " * 8
    r = client.post("/api/projects/p-s17/lots/select", json={"lot_id": "lot3", "lot_name": nom})
    assert r.status_code == 200
    assert r.json()["selected_lot_name"].endswith("…") and len(r.json()["selected_lot_name"]) <= 255
    assert client.post("/api/projects/p-s17/lots/select", json={"lot_id": "l" * 51}).status_code == 422


def test_type_de_piece_inconnu_422(client, projet, db_session):
    db_session.add(ProjectDocument(id="d-s17", project_id="p-s17", type="autre", file_url="/uploads/x.pdf", file_name="x.pdf"))
    db_session.commit()
    assert client.patch("/api/projects/p-s17/documents/d-s17", json={"type": "facture"}).status_code == 422
    assert client.patch("/api/projects/p-s17/documents/d-s17", json={"type": "cctp"}).status_code == 200


def test_un_maitre_d_ouvrage_tres_long_ne_fait_plus_echouer_l_analyse(db_session, test_org, projet):
    """Un groupement de trente communes : la base refusait la fin de l'analyse, et chaque relance de même."""
    from routers import analysis
    acheteur = "Groupement de commandes de la communauté de communes : " + ", ".join(f"commune n° {i}" for i in range(1, 31))
    analyse = {"requirements": [{"exigence": "Fournir le DC1"}], "criteres_jugement": [],
               "infos_marche": {"maitre_ouvrage": acheteur}}
    assert analysis._finalize_analysis(db_session, "p-s17", test_org.id, analyse, 1, 1)
    ao = db_session.query(Project).filter(Project.id == "p-s17").one()
    assert (ao.processing_status, ao.infos_marche["maitre_ouvrage"]) == ("ready", acheteur)
    assert ao.maitre_ouvrage.endswith("…") and 200 < len(ao.maitre_ouvrage) <= 255
