"""La longueur que l'entreprise donne à son mémoire, à la place de la limite lue dans le dossier : gardée avec le plan du lot, suivie
partout où la limite se lit, et rendue au dossier dès que l'acheteur change la sienne."""
import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from models.memoire import MemoireTechnique
from models.plan_memoire import PlanMemoire
from models.project import Project
from services.limite_pages import choix_en_vigueur, depassement, limite_retenue
from tests.test_plan_memoire_routes import PID, URL, _longueurs, _pas_de_limite, _piece, _projet  # noqa: F401
from tests.test_purge_ao_audit_9 import moteur  # noqa: F401

SOURCE = {"type": "champ", "document": "RC.pdf", "page": None, "extrait": "20 pages maximum, hors page de garde."}
LIMITE = {"pages": 20, "sans": ["garde"], "avec": [], "conseil": False, "precision": "hors page de garde", "source": SOURCE}
CONSEIL = {**LIMITE, "conseil": True}


# ── Le calcul ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("limite, choix", [
    (LIMITE, None),
    (None, None),
    (LIMITE, {"pages": 20, "dossier": 20}),        # redire celle du dossier n'est pas un choix
    (None, {"pages": 0, "dossier": None}),
    (LIMITE, {"pages": 12, "dossier": 25}),        # le dossier a changé depuis : il l'emporte
    (LIMITE, {"pages": 0, "dossier": 25}),
    (LIMITE, {"pages": 12, "dossier": None}),      # il n'en disait aucune, il en dit une
    (None, {"pages": 12, "dossier": 20}),
])
def test_la_limite_du_dossier_est_suivie(limite, choix):
    assert limite_retenue(limite, choix) == limite and choix_en_vigueur(limite, choix) is None


@pytest.mark.parametrize("limite, pages", [(LIMITE, 12), (LIMITE, 30), (CONSEIL, 12), (None, 12), (LIMITE, 1)])
def test_le_choix_de_l_entreprise_l_emporte(limite, pages):
    choix = {"pages": pages, "dossier": limite and 20}
    retenue = limite_retenue(limite, choix)
    assert choix_en_vigueur(limite, choix) == choix
    assert (retenue["pages"], retenue["conseil"], retenue["source"]) == (pages, False, None)
    comptees = {cle: retenue[cle] for cle in ("sans", "avec", "precision")}
    assert comptees == ({cle: LIMITE[cle] for cle in comptees} if limite else {"sans": [], "avec": [], "precision": ""})
    assert depassement(pages, retenue) is None and depassement(pages + 1, retenue).startswith(f"{pages + 1} pages pour {pages} au plus dans votre plan")


def test_ne_retenir_aucune_limite():
    choix = {"pages": 0, "dossier": 20}
    assert limite_retenue(LIMITE, choix) is None and choix_en_vigueur(LIMITE, choix) == choix
    assert depassement(400, limite_retenue(LIMITE, choix)) is None


# ── L'écran du plan ───────────────────────────────────────────────────────────

def _corps(client, **plus) -> dict:
    return {"parties": [{cle: p[cle] for cle in ("cle", "titre", "retiree", "attendue", "chapitre", "fiche")}
                        for p in client.get(URL).json()["parties"]], **plus}


def _longueur(vue: dict) -> tuple:
    """(la limite suivie, sa pièce, celle du dossier, le choix de l'entreprise)."""
    suivie, dossier = vue["limite_pages"], vue["limite_dossier"]
    assert vue["resume"]["limite_pages"] == (suivie and suivie["pages"])
    return suivie and suivie["pages"], suivie and suivie["source"] and suivie["source"]["document"], dossier and dossier["pages"], vue["longueur"]


def test_choisir_sa_longueur_puis_revenir_a_celle_du_dossier(client, db_session, test_org):
    _projet(db_session, test_org.id)
    _piece(db_session, "rc", "RC 2.pdf", "Mémoire technique : 30 pages maximum, hors page de garde.")
    assert _longueur(client.get(URL).json()) == (30, "RC 2.pdf", 30, None)
    assert client.post(URL + "/valider", json=_corps(client)).json()["valide"]

    douze = {"pages": 12, "dossier": 30}
    vue = client.put(URL, json=_corps(client, longueur=douze)).json()
    assert _longueur(vue) == (12, None, 30, douze) and vue["limite_pages"]["precision"] == "hors page de garde"
    assert vue["valide"] and vue["version"] == 1, "la longueur ne remet pas le plan à valider"
    assert _longueur(client.get(URL).json()) == (12, None, 30, douze)
    assert _longueur(client.put(URL, json=_corps(client)).json()) == (12, None, 30, douze), "un envoi qui n'en parle pas ne la change pas"
    assert _longueur(client.post(URL + "/valider").json()) == (12, None, 30, douze)

    sans = {"pages": 0, "dossier": 30}
    assert _longueur(client.put(URL, json=_corps(client, longueur=sans)).json()) == (None, None, 30, sans)
    assert _longueur(client.put(URL, json=_corps(client, longueur=None)).json()) == (30, "RC 2.pdf", 30, None)
    db_session.expire_all()
    assert db_session.query(PlanMemoire).one().longueur is None


def test_la_choisir_quand_rien_n_est_enregistre_et_que_le_dossier_n_en_dit_rien(client, db_session, test_org):
    _projet(db_session, test_org.id)
    assert _longueur(client.get(URL).json()) == (None, None, None, None)
    choix = {"pages": 15, "dossier": None}
    vue = client.post(URL + "/valider", json=_corps(client, longueur=choix)).json()
    assert vue["valide"] and _longueur(vue) == (15, None, None, choix)


def test_une_nouvelle_limite_de_l_acheteur_l_emporte(client, db_session, test_org):
    """Un additif change la limite après le choix : le mémoire suit l'additif, et l'écran le montre."""
    _projet(db_session, test_org.id)
    _piece(db_session, "rc", "RC 2.pdf", "Mémoire technique : 30 pages maximum.")
    client.put(URL, json=_corps(client, longueur={"pages": 40, "dossier": 30}))
    assert _longueur(client.get(URL).json())[0] == 40
    _piece(db_session, "additif", "Additif n°1.pdf", "Le mémoire technique est porté à 20 pages au maximum.")
    assert _longueur(client.get(URL).json()) == (20, "Additif n°1.pdf", 20, None)


def test_un_autre_lot_garde_la_limite_du_dossier(client, db_session, test_org):
    _projet(db_session, test_org.id)
    db_session.query(Project).filter(Project.id == PID).update({
        "lots_detectes": [{"id": "lot1"}, {"id": "lot2"}], "lots_suivis": {"lot2": {"nom": "Lot 2", "etape": 4, "faites": ["3"]}}})
    _piece(db_session, "rc", "RC 2.pdf", "Mémoire technique : 30 pages maximum.")
    client.put(URL, json=_corps(client, longueur={"pages": 12, "dossier": 30}))
    assert [_longueur(client.get(URL + suffixe).json())[0] for suffixe in ("", "?lot=lot1", "?lot=lot2")] == [12, 12, 30]


@pytest.mark.parametrize("longueur", [
    {"pages": 12}, {"dossier": 30}, {"pages": -1, "dossier": 30}, {"pages": 301, "dossier": 30}, {"pages": 12, "dossier": 0},
    {"pages": 12, "dossier": 301}, {"pages": 12.5, "dossier": 30}, {"pages": None, "dossier": 30}, {"pages": 12, "dossier": 30, "source": "RC.pdf"}, 12,
])
def test_une_longueur_mal_formee_est_refusee(client, db_session, test_org, longueur):
    _projet(db_session, test_org.id)
    assert client.put(URL, json=_corps(client, longueur=longueur)).status_code == 422
    assert db_session.query(PlanMemoire).count() == 0


# ── Le mémoire rédigé ─────────────────────────────────────────────────────────

def test_les_ecrans_du_memoire_suivent_le_choix(client, db_session, test_org):
    _projet(db_session, test_org.id)
    _piece(db_session, "rc", "RC 2.pdf", "Mémoire technique : 30 pages maximum, hors page de garde.")
    db_session.add(MemoireTechnique(project_id=PID, lot="lot1", content_json={"preambule": "mot " * 9_000}))
    db_session.commit()
    n = _longueurs(client)[0]["pages_comptees"]
    assert 9 < n < 30

    def suivie() -> tuple:
        rediger, relecture, export = _longueurs(client)
        assert rediger == relecture == export and rediger["limite_dossier"]["pages"] == 30
        return rediger["limite_pages"], rediger["depassement"]
    client.put(URL, json=_corps(client, longueur={"pages": n - 1, "dossier": 30}))
    assert suivie() == ({"pages": n - 1, "conseil": False, "precision": "hors page de garde", "source": None, "chapitres": [], "en_tout": None},
                        f"{n} pages pour {n - 1} au plus dans votre plan, hors page de garde")
    ligne = next(l for l in client.get(f"/api/projects/{PID}/memoire/relecture").json()["lignes"] if l["type"] == "longueur")
    assert ligne["source"] is None
    client.put(URL, json=_corps(client, longueur={"pages": 0, "dossier": 30}))
    assert suivie() == (None, None)
    client.put(URL, json=_corps(client, longueur=None))
    assert suivie()[0]["pages"] == 30


# ── La colonne ────────────────────────────────────────────────────────────────

def test_la_migration_0051_ajoute_puis_retire_la_colonne(moteur):  # noqa: F811
    spec = importlib.util.spec_from_file_location("m0051", Path(__file__).resolve().parents[1] / "alembic/versions/0051_longueur_du_memoire.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)

    def jouer(fonction):
        with moteur.begin() as c, Operations.context(MigrationContext.configure(c)):
            fonction()

    def colonnes():
        return {c["name"]: c["nullable"] for c in sa.inspect(moteur).get_columns("plans_memoire")}
    du_modele = colonnes()
    jouer(m.downgrade), jouer(m.downgrade)
    assert set(du_modele) - set(colonnes()) == {"longueur"}
    jouer(m.upgrade), jouer(m.upgrade)
    assert colonnes() == du_modele and du_modele["longueur"]
