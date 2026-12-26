"""Un dossier de marché tel qu'il arrive : avis de publicité, déclaration de sous-traitance, listes pour information et plans
dessinés. Rien n'y reste « à classer », rien n'y est réclamé à tort. Pièces et textes inventés."""
import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext

from models.checklist_item import ChecklistItem
from models.compliance_item import ComplianceItem
from models.project import DCE_TEMPLATE_TYPES, TYPES_SANS_TEXTE, Project, ProjectDocument
from services.checklist_builder import generate_checklist_from_db
from services.document_processor import SANS_TEXTE
from services.lot_detector import detect_all_lots
from services.tableur_formules import avertissement_formules
from tests.test_purge_ao_audit_9 import moteur  # noqa: F401 (la fixture)

SERVEUR = Path(__file__).resolve().parents[1]
PID = "ao-types"


@pytest.fixture
def ao(client, db_session, test_org):
    db_session.add(Project(id=PID, organization_id=test_org.id, name="AO", processing_status="ready"))
    db_session.commit()
    return db_session


def _piece(nom, type_, texte="", avis=None):
    return ProjectDocument(id=nom, project_id=PID, type=type_, file_name=nom, file_url=f"/uploads/{nom}", extracted_text=texte,
                           extraction_warning=avis)


# ─── Un plan dessiné n'a pas de texte ────────────────────────────────────────

def test_seules_les_pieces_dont_le_texte_compte_sont_a_redeposer(client, ao):
    """« Aucun texte lisible… déposez une version lisible » s'affichait pour chaque plan d'architecte."""
    abime = "Ce fichier est endommagé."
    ao.add_all([_piece(f"{type_}.pdf", type_, avis=SANS_TEXTE) for type_ in sorted(TYPES_SANS_TEXTE)])
    ao.add_all([_piece("CCTP scanné.pdf", "cctp", avis=SANS_TEXTE), _piece("AE scanné.pdf", "acte_engagement_template", avis=SANS_TEXTE),
                _piece("Plan abîmé.pdf", "plan", avis=abime), _piece("Annexe.pdf", "autre", avis=SANS_TEXTE), _piece("RC.pdf", "rc", "Règlement")])
    ao.commit()
    etat = client.get(f"/api/projects/{PID}/extraction-status").json()
    assert [(w["file_name"], w["warning"], w["analysee"]) for w in etat["warnings"]] == [      # d'un plan, l'analyse ne tire aucune exigence
        ("AE scanné.pdf", SANS_TEXTE, True), ("Annexe.pdf", SANS_TEXTE, True), ("CCTP scanné.pdf", SANS_TEXTE, True), ("Plan abîmé.pdf", abime, False)]
    assert (etat["ready"], etat["total"]) == (True, len(TYPES_SANS_TEXTE) + 5)


def test_le_tableau_de_prix_vierge_de_l_acheteur_n_est_pas_dit_illisible(client, ao):
    """Ses calculs attendent les prix : « Synorix n'a pas pu en lire le texte » faisait redéposer un fichier entièrement lu."""
    formules, long = avertissement_formules(14), "Tableur très long : les 50 000 premières lignes de chaque feuille sont lues"
    partie = "Document numérisé en partie : pas de texte à lire page 4"
    ao.add_all([_piece("DPGF.xlsx", "dpgf_template", "Lot", formules), _piece("DQE.ods", "dqe_template", "Lot", avertissement_formules(1)),
                _piece("BPU.ods", "bpu_template", "Lot", f"{formules} — {long}"), _piece("Débits.xlsx", "autre", "Débits", formules),
                _piece("Bordereau.pdf", "bpu_template", avis=SANS_TEXTE),
                _piece("Réponse du concessionnaire.pdf", "dt", "Réseaux", partie), _piece("CCTP.pdf", "cctp", "Clauses", partie)])
    ao.commit()
    etat = client.get(f"/api/projects/{PID}/extraction-status").json()
    assert [w["file_name"] for w in etat["warnings"]] == ["BPU.ods", "Bordereau.pdf", "CCTP.pdf", "Débits.xlsx"]


# ─── La déclaration de sous-traitance de l'acheteur ──────────────────────────

def test_la_declaration_de_sous_traitance_de_l_acheteur_est_celle_a_remplir(client, ao, test_org):
    ao.add(ComplianceItem(id="e", project_id=PID, exigence_text="Fournir la déclaration de sous-traitance (DC4)", category="offre",
                          priority="obligatoire", status="non_couvert", lot="_commun"))
    ao.commit()
    generate_checklist_from_db(ao, PID, test_org.id)
    [ligne] = client.get(f"/api/projects/{PID}/checklist").json()
    assert (ligne["document_type_required"], ligne["template_project_doc_id"], ligne["obligation"]) == ("dc4_template", None, "si_concerne")

    ao.add(_piece("Annexe sous-traitance.pdf", "autre"))
    ao.commit()
    trame = f"/api/projects/{PID}/documents/Annexe sous-traitance.pdf"
    assert client.patch(trame, json={"type": "dc4_template"}).status_code == 200        # la liste suit le dossier
    [suivie] = client.get(f"/api/projects/{PID}/checklist").json()
    assert (suivie["id"], suivie["template_project_doc_id"], suivie["obligation"]) == (ligne["id"], "Annexe sous-traitance.pdf", "si_concerne")


def test_les_types_du_depot_se_choisissent(client, ao):
    ao.add(_piece("Document.pdf", "autre"))
    ao.commit()
    for type_ in ("avis", "information", "dc4_template"):
        reponse = client.patch(f"/api/projects/{PID}/documents/Document.pdf", json={"type": type_})
        assert (reponse.status_code, reponse.json()["type"]) == (200, type_)
    assert "dc4_template" in DCE_TEMPLATE_TYPES and "avis" not in DCE_TEMPLATE_TYPES


# ─── Les lots d'un avis de publicité ─────────────────────────────────────────

@pytest.mark.parametrize("type_, attendu", [("avis", 3), ("information", 3), ("autre", 3), ("notice", 0)])
def test_un_avis_ou_une_liste_disent_les_lots(type_, attendu):
    texte = "Travaux de l'école\nLot 01 : Gros œuvre\nLot 02 : Charpente\nLot 03 : Plomberie\n"
    assert len(detect_all_lots([_piece("Document.pdf", type_, texte)])) == attendu


# ─── La migration ────────────────────────────────────────────────────────────

def test_la_migration_0053_accepte_les_trois_types(moteur):  # noqa: F811
    spec = importlib.util.spec_from_file_location("m0053", SERVEUR / "alembic/versions/0053_types_du_depot.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)

    def jouer(fonction):
        with moteur.begin() as c, Operations.context(MigrationContext.configure(c)):
            fonction()

    def deposer(id_, type_):
        with moteur.begin() as c:
            c.execute(sa.insert(ProjectDocument.__table__).values(id=id_, project_id="p", type=type_, file_url="x", file_name="x"))

    def lire(table, colonne):
        with moteur.connect() as c:
            return dict(c.execute(sa.select(table.c.id, table.c[colonne])).all())
    pieces, lignes = ProjectDocument.__table__, ChecklistItem.__table__
    with moteur.begin() as c:
        c.execute(sa.text("INSERT INTO organizations (id, name, plan, billing_provider, billing_country, siret_verified, trial_granted) "
                          "VALUES ('o', 'O', 'free', 'stripe', 'FR', false, true)"))
        c.execute(sa.text("INSERT INTO projects (id, organization_id, name, status) VALUES ('p', 'o', 'AO', 'en_cours')"))
        for id_, type_ in (("l1", "dc4_template"), ("l2", "dc1_template")):
            c.execute(sa.insert(lignes).values(id=id_, project_id="p", document_type_required=type_, source_kind="dce_template", status="manquant"))
    for id_, type_ in (("a", "avis"), ("b", "information"), ("c", "dc4_template"), ("d", "additif")):       # le modèle les accepte
        deposer(id_, type_)
    jouer(m.downgrade), jouer(m.downgrade)                                              # idempotent
    assert lire(pieces, "type") == {"a": "autre", "b": "autre", "c": "autre", "d": "additif"}
    assert lire(lignes, "document_type_required") == {"l1": "dc4", "l2": "dc1_template"}
    for refuse in ("avis", "information", "dc4_template"):
        with pytest.raises(sa.exc.IntegrityError):
            deposer("e", refuse)
    jouer(m.upgrade), jouer(m.upgrade)
    deposer("e", "avis"), deposer("f", "information"), deposer("g", "dc4_template"), deposer("h", "ccp")
    assert lire(pieces, "type") == {"a": "autre", "b": "autre", "c": "autre", "d": "additif", "e": "avis", "f": "information",
                                    "g": "dc4_template", "h": "ccp"}
    assert lire(lignes, "document_type_required") == {"l1": "dc4_template", "l2": "dc1_template"}
    with pytest.raises(sa.exc.IntegrityError):
        deposer("i", "inconnu")
