"""Un sous-critère que le règlement détaille point par point (services/sous_criteres_ecrits.py). Textes inventés, de la forme d'un vrai règlement."""
import time

import pytest

from services.sous_criteres_ecrits import detailler

REGLEMENT = """La note sera obtenue à partir de :
o les moyens humains et matériels : 15 points.
o les conditions d’exécution des ouvrages : 45 points
▪ Compréhension des besoins : 9 points
▪ Analyse des contraintes
du site occupé : 9 points
▪ Pertinence des solutions techniques : 18 points
Page 12 sur 13
▪ Organisation du chantier : 9 points
o la liste des fabricants : 20 points
o la santé, la sécurité et les déchets : 20 points"""


def _criteres(*sous) -> list[dict]:
    return [{"nom": "Prix", "poids": 40, "sous_criteres": []}, {"nom": "Valeur technique", "poids": 60, "sous_criteres": [{"nom": n, "poids": p} for n, p in sous]}]


LUS = (("Moyens humains et matériels", 15), ("Conditions d'exécution des ouvrages", 45), ("Liste des fabricants", 20), ("Santé, sécurité et déchets", 20))
DETAIL = [("Compréhension des besoins", 9), ("Analyse des contraintes du site occupé", 9), ("Pertinence des solutions techniques", 18), ("Organisation du chantier", 9)]


def _sous(texte: str, *lus) -> list[tuple]:
    return [(s["nom"], s["poids"]) for s in detailler(_criteres(*(lus or LUS)), [texte])[1]["sous_criteres"]]


def test_le_detail_prend_la_place_de_la_ligne_qui_le_coiffe():
    """Les autres ne bougent pas, et le total reste le même."""
    rendus = _sous(REGLEMENT)
    assert rendus == [LUS[0], *DETAIL, *LUS[2:]] and sum(p for _, p in rendus) == 100


@pytest.mark.parametrize("texte", [
    REGLEMENT.replace("chantier : 9", "chantier : 8"), REGLEMENT.replace("chantier : 9", "chantier : 12"),     # le compte n'y est pas
    "o les conditions d’exécution des ouvrages : 36 points\n▪ Besoins : 18 points\n▪ Chantier : 18 points",     # une autre note que la sienne
    "o les conditions d’exécution des ouvrages : 45 points\n▪ Organisation du chantier : 45 points",             # un seul point n'est pas un détail
    REGLEMENT.replace("▪", "o"),                                                                  # la même puce : ceux d'à côté
    REGLEMENT.replace("▪ ", ""),                                                                  # sans puce, rien ne dit qui coiffe qui
    REGLEMENT.replace("▪ Organisation", "- Organisation"),                                        # deux puces
    REGLEMENT.replace("▪ Organisation du chantier", "▪ Total"), REGLEMENT.replace("45 points", "40 points"), "", "o les conditions d’exécution des ouvrages : 45 points"])
def test_dans_le_doute_la_ligne_reste(texte):
    assert _sous(texte) == list(LUS)


def test_les_voisins_dont_les_points_font_le_compte_ne_sont_pas_son_detail():
    """« Moyens : 20 », puis « Planning : 10, Sécurité : 10 » : trois sous-critères de même rang, que l'analyse a tous lus."""
    texte = "2. Moyens : 20 points\na) Planning des travaux : 10 points\na) Sécurité du site : 10 points"
    assert _sous(texte, ("Moyens", 20), ("Planning des travaux", 10), ("Sécurité du site", 10)) == [("Moyens", 20), ("Planning des travaux", 10), ("Sécurité du site", 10)]


def test_une_numerotation_dit_la_profondeur():
    texte = "2.1 Méthodologie (sur 30 pts)\n2.1.1 Phasage : 10 pts\n2.1.2 Modes opératoires : 12,5 pts\n2.1.3 Contrôles : 7,5 pts\n2.2 Moyens : 30 pts"
    assert _sous(texte, ("Méthodologie", 30), ("Moyens", 30)) == [("Phasage", 10), ("Modes opératoires", 12.5), ("Contrôles", 7.5), ("Moyens", 30)]


def test_l_analyse_range_le_detail(db_session, test_org):
    """Les critères de l'AO le portent dès que le dossier est lu : le plan du mémoire et l'écran « Décider » en partent."""
    from models.project import Project, ProjectDocument
    from routers.analysis import _ranger_commun
    db_session.add(Project(id="ao", organization_id=test_org.id, name="AO"))
    db_session.add(ProjectDocument(id="rc", project_id="ao", type="rc", file_name="RC.pdf", file_url="/uploads/RC.pdf", related_lots=["all"], extracted_text=REGLEMENT))
    db_session.commit()
    _ranger_commun(db_session, "ao", test_org.id, [], _criteres(*LUS), {}, None)
    db_session.expire_all()
    assert [s["nom"] for s in db_session.get(Project, "ao").criteres_jugement[1]["sous_criteres"]][1:5] == [nom for nom, _ in DETAIL]


def test_ce_que_l_analyse_rend_de_travers_ne_fait_rien_tomber():
    for criteres in (None, [], "texte", [None, {"nom": "Prix"}, {"nom": "Technique", "poids": 60, "sous_criteres": [None, {"nom": None, "poids": 45}, {"nom": "x", "poids": "45"}]}]):
        assert detailler(criteres, [REGLEMENT]) == criteres


def test_un_texte_hors_norme_se_lit_vite():
    debut = time.monotonic()
    for texte in ("▪ " * 50_000, "a" * 200_000, "9 points " * 20_000, "\n".join(["o les conditions d'exécution des ouvrages : 45 points"] * 3_000)):
        assert _sous(texte) == list(LUS)
    assert time.monotonic() - debut < 5
