"""Références « particulier » (migration 0031) : initiales par défaut sur les fiches et dans le mémoire, nom complet
seulement si l'entreprise l'a coché (RGPD, décision du 1er/11)."""
import io
import zipfile
from pathlib import Path
from types import SimpleNamespace

from alembic.config import Config
from alembic.script import ScriptDirectory
from docx import Document

from models.memoire import MemoireTechnique
from models.project import Project
from models.reference import Reference
from routers.memoire import build_project_memoire_docx
from services import plan_fiches, plan_memoire
from services.nom_client import initiales, nom_client_affiche
from tests import capture_memoire
from tests import fiches_fabrique as fab

BACKEND = Path(__file__).resolve().parent.parent


def test_0031_suit_0030_une_seule_head_et_colonne_non_nulle_par_defaut_faux():
    script = ScriptDirectory.from_config(Config(str(BACKEND / "alembic.ini")))
    assert script.get_revision("0031").down_revision == "0030"
    assert len(script.get_heads()) == 1
    col = Reference.__table__.c["client_nom_complet"]
    assert not col.nullable and col.server_default is not None


def test_initiales_gardent_civilites_et_traits_d_union():
    assert initiales("Mme Dubois") == "Mme D."
    assert initiales("Jean-Pierre Martin") == "J.-P. M."
    assert initiales("M. Ali Ben Salah") == "M. A. B. S."
    assert initiales("  Dupont ") == "D."


def test_nom_affiche_initiales_sauf_accord_et_clients_non_particuliers_inchanges():
    assert nom_client_affiche("Mme Dubois", "particulier", False) == "Mme D."
    assert nom_client_affiche("Mme Dubois", "particulier", None) == "Mme D."
    assert nom_client_affiche("Mme Dubois", "particulier", True) == "Mme Dubois"
    assert nom_client_affiche("Ville de Reims", "public", False) == "Ville de Reims"
    assert nom_client_affiche("Sablier SAS", None, False) == "Sablier SAS"
    assert nom_client_affiche(None, "particulier", False) == ""


def _reference(**surcharges):
    base = dict(fab.champs_reference(0), maitre_ouvrage="Mme Dubois", client_type="particulier",
                client_adresse="4 rue des Roses, 51100 Reims", mode_intervention="direct", description="Extension",
                maitre_oeuvre=None, statut="gagné", is_reference=True, client_nom_complet=False)
    base.update(surcharges)
    return SimpleNamespace(**base)


def test_fiche_references_initiales_par_defaut_nom_complet_si_coche(db_session):
    org = fab.creer_entreprise(db_session, org_id="org-nom-client")
    lignes = fab.donnees(db_session, org, "certifications", references=[_reference()])["references"]["lignes"]
    assert lignes[0]["client"] == "Mme D." and lignes[0]["particulier"] is True
    assert lignes[0]["client_adresse"] == "4 rue des Roses, 51100 Reims"
    coche = fab.donnees(db_session, org, "certifications", references=[_reference(client_nom_complet=True)])
    assert coche["references"]["lignes"][0]["client"] == "Mme Dubois"
    # Le compte des donneurs d'ordre ne change pas avec l'affichage.
    deux = fab.donnees(db_session, org, "certifications", references=[_reference(), _reference(client_nom_complet=True)])
    assert deux["references"]["total"]["donneurs_ordre"] == 1


def _texte_envoye(requetes: list[dict]) -> str:
    return "\n".join(b["text"] for r in requetes for b in [*r["system"], *r["messages"][0]["content"]])


def test_un_particulier_part_au_modele_par_ses_initiales_meme_choisi_dans_le_plan(monkeypatch):
    """Coché dans la fiche d'une partie, son nom complet partait au modèle, qui l'écrivait dans le mémoire."""
    def envoye(reference) -> str:
        plan = plan_memoire.proposer([], [])
        next(p for p in plan if p["cle"] == "partie_a.references")["fiche"]["references"] = ["r1"]
        plan = plan_memoire.valider(plan)
        lignes = plan_fiches.pour_generation(plan, plan_memoire.rattacher_criteres(plan, []), plan_fiches.Moyens([reference]))
        _, requetes = capture_memoire.capturer(monkeypatch, plan=lignes, references=[reference])
        return _texte_envoye(requetes)

    texte = envoye(_reference(id="r1"))
    assert "Références à mettre en avant :\n    - " in texte and "Mme D." in texte and "Dubois" not in texte
    assert "Mme Dubois" in envoye(_reference(id="r1", client_nom_complet=True))


def test_un_particulier_est_ecrit_par_ses_initiales_dans_le_word_du_memoire(db_session, test_org):
    """Le tableau des références du mémoire remis à l'acheteur, toutes références de l'entreprise comprises."""
    db_session.add(Project(id="ao-nom-client", organization_id=test_org.id, name="AO"))
    champs = dict(organization_id=test_org.id, intitule="Extension de maison", annee=2024, client_type="particulier")
    db_session.add_all([
        Reference(id="r-sans", maitre_ouvrage="Mme Dubois", **champs),
        Reference(id="r-avec", maitre_ouvrage="M. Lenoir", client_nom_complet=True, **champs),
        Reference(id="r-ville", organization_id=test_org.id, intitule="École", maitre_ouvrage="Ville de Reims",
                  client_type="public"),
    ])
    db_session.commit()
    memoire = MemoireTechnique(project_id="ao-nom-client", content_json={"partie_a": {"references": "Nos chantiers."}},
                               variables={})
    mot = build_project_memoire_docx(db_session.get(Project, "ao-nom-client"), memoire, test_org, db_session, carte=False)
    texte = "\n".join(c.text for t in Document(io.BytesIO(mot)).tables for ligne in t.rows for c in ligne.cells)
    assert "Mme D." in texte and "M. Lenoir" in texte and "Ville de Reims" in texte
    assert "Dubois" not in zipfile.ZipFile(io.BytesIO(mot)).read("word/document.xml").decode()


# ─── Textes abrégés sur les fiches : la coupure se voit toujours (« … »), décision du 1er/11 ───

def test_court_signale_toujours_la_coupure_par_points_de_suspension():
    from services import fiches_donnees as fd
    assert fd._court("Court.", 20) == "Court."
    phrase = "Première phrase assez longue. Seconde phrase. Troisième phrase qui dépasse la limite."
    coupe = fd._court(phrase, 45)
    assert coupe == "Première phrase assez longue …"   # coupé à la fin de phrase, point remplacé par la marque
    sans_phrase = fd._court("mot " * 40, 30)
    assert sans_phrase.endswith(" …") and len(sans_phrase) <= 32
    assert not fd._court("a. " * 5, 100).endswith("…")


def test_validite_sur_fiche_valable_tant_que_non_echue():
    from datetime import date, timedelta
    from services import fiches_donnees as fd
    jour = date(2026, 11, 1)
    assert fd._validite(None, jour) == "À confirmer"
    assert fd._validite(jour + timedelta(days=20), jour) == "valable jusqu'au 21/11/2026"
    assert fd._validite(jour + timedelta(days=1), jour) == "valable jusqu'au 02/11/2026"
    assert fd._validite(jour - timedelta(days=1), jour) == "À renouveler (échue le 31/10/2026)"
