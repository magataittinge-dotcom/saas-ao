"""La liste des AO se relit sur chaque page (pastille « Mes AO », recherche, accueil) : elle rend ce que ces écrans montrent, pas le dossier.

Un AO analysé pesait 8 à 10 ko, presque tout en textes que seule sa propre page affiche."""
import pytest

from models.project import Project

QUESTION = "Pourriez-vous préciser la hauteur sous plafond du local technique du rez-de-chaussée ?"
AUTRE = "Pourriez-vous confirmer que l'accès des engins se fait par la rue des Tilleuls ?"
PRIX = "Pourriez-vous préciser le montant du budget alloué aux travaux de peinture ?"
TEXTE = "Clause inventée assez longue pour peser. " * 40


@pytest.fixture
def ao(db_session, test_org):
    def _ao(id_: str, statut: str = "analyzed") -> None:
        db_session.add(Project(
            id=id_, organization_id=test_org.id, name=f"AO {id_}", status=statut, current_step=4, selected_lot="lot1", selected_lot_name="Lot 1 — Gros œuvre",
            lots_detectes=[{"id": "lot1", "nom": "Lot 1 — Gros œuvre", "description_long": TEXTE, "sources": ["rc_text"]}, {"id": "lot2", "nom": "Lot 2 — Peinture"}],
            criteres_jugement=[{"nom": "Prix", "poids": 60, "source": TEXTE}],
            critical_fields={"lot1": {"date_limite": {"value": "2027-03-20", "source": {"document": "RC.pdf"}}}},
            infos_marche={
                "date_limite_reponse": "2027-03-20", "objet": TEXTE, "source_avis": {"id_boamp": "26-1", "url_avis": "https://exemple.fr/avis"},
                "points_a_eclaircir": [{"question": q, "pourquoi": "Deux pièces se contredisent.", "extrait": TEXTE[:200]} for q in (QUESTION, AUTRE, PRIX)],
                "additifs": {"date_limite_reponse": {"source": {"document": "Additif n°1.pdf", "page": 2, "excerpt": TEXTE}, "avant": "2027-03-10"},
                             "objet": {"source": {"document": "Additif n°1.pdf", "excerpt": TEXTE}, "avant": TEXTE}}}))
        db_session.commit()
    return _ao


def test_la_liste_garde_ce_que_ses_ecrans_montrent(client, ao):
    ao("ouvert")
    (ligne,) = client.get("/api/projects").json()
    assert ligne["infos_marche"] == {
        "date_limite_reponse": "2027-03-20", "source_avis": {"id_boamp": "26-1", "url_avis": "https://exemple.fr/avis"},
        "additifs": {"date_limite_reponse": {"source": {"document": "Additif n°1.pdf"}}}}
    assert ligne["lots_detectes"] == [{"id": "lot1", "nom": "Lot 1 — Gros œuvre"}, {"id": "lot2", "nom": "Lot 2 — Peinture"}]
    assert ligne["avancement"]["questions"] == 2                     # celle sur le prix ne se pose jamais
    assert "criteres_jugement" not in ligne and "Clause inventée" not in str(ligne)


def test_le_reste_d_une_ligne_est_celui_de_la_page_de_l_ao(client, ao):
    ao("ouvert")
    (ligne,), page = client.get("/api/projects").json(), client.get("/api/projects/ouvert").json()
    autrement = {"infos_marche", "lots_detectes", "avancement", "depuis_l_analyse", "plan_valide"}
    assert {k: v for k, v in ligne.items() if k not in autrement} == {k: v for k, v in page.items() if k not in autrement | {"criteres_jugement"}}
    assert ligne["dossier_lu"] and ligne["echeance"] and ligne["mes_lots"]
    assert page["criteres_jugement"] and page["infos_marche"]["objet"] == TEXTE and len(page["infos_marche"]["points_a_eclaircir"]) == 2


def test_un_ao_depose_n_a_plus_de_questions_a_poser(client, ao):
    ao("depose", "soumis")
    (ligne,) = client.get("/api/projects").json()
    assert ligne["avancement"]["questions"] is None and ligne["infos_marche"]["source_avis"]


def test_un_ao_a_peine_cree_et_un_dossier_mal_range_ne_cassent_pas_la_liste(client, db_session, test_org):
    db_session.add_all([
        Project(id="neuf", organization_id=test_org.id, name="Neuf", status="brouillon", current_step=1),
        Project(id="abime", organization_id=test_org.id, name="Abîmé", status="en_cours", current_step=1, lots_detectes=["lot1"],
                infos_marche={"additifs": {"date_limite_reponse": {}}, "points_a_eclaircir": None})])
    db_session.commit()
    lignes = {ligne["id"]: ligne for ligne in client.get("/api/projects").json()}
    assert lignes["neuf"]["infos_marche"] is None and lignes["neuf"]["lots_detectes"] is None and lignes["neuf"]["avancement"]["questions"] is None
    assert lignes["abime"]["lots_detectes"] == [] and lignes["abime"]["avancement"]["questions"] is None
