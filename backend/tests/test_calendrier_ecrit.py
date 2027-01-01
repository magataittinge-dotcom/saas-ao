"""Le planning que l'entreprise n'a pas saisi, dessiné d'après le calendrier que le mémoire écrit (`services/calendrier_ecrit.py`). Textes inventés.

Le cadre d'un vrai acheteur (décembre 2026) notait « la fourniture d'un planning » sous « L'organisation du chantier et intégration des
contraintes de planning » : onze rangées de semaines s'y suivaient, sans une barre."""
import pytest

from services.calendrier_ecrit import a_dessiner, du_memoire, phases_ecrites
from services.longueur_redaction import dessins_de_trop
from services.structure_memoire import plan_range
from services.visuels.assemblage import PLANNING_ECRIT, construire_visuels

ORGANISATION = "L'organisation du chantier et intégration des contraintes de planning"


def _calendrier(*phases, colonne="Semaines"):
    return "\n".join([f"| Phase | {colonne} |", "|---|---|", *(f"| {nom} | {semaines} |" for nom, semaines in phases)])


TROIS = _calendrier(("Préparation", "S1 à S4"), ("Dépose", "S5 à S8"), ("Repose", "S9 à S30"), ("Commandes", "Avant S9"))
CINQ = _calendrier(*((f"Phase {n}", f"S{n}") for n in range(1, 6)))


def _memoire(**sections):
    """``partie_c__ajout_1=(titre, texte)`` : les sections d'un plan de l'acheteur, chacune dans son chapitre."""
    contenu, parties = {"preambule": "Préambule."}, []
    for n, (cle, (titre, texte)) in enumerate(sections.items(), 1):
        partie, _, sous_cle = cle.partition("__")
        contenu.setdefault(partie, {})[sous_cle] = texte
        parties.append({"partie": partie, "sous_cle": sous_cle, "titre": titre, "chapitre": {"id": f"c{n}", "titre": titre, "numero": str(n)}, "numero": ""})
    return {**contenu, "_plan": plan_range(parties)}


def _lu(contenu):
    lu = du_memoire(contenu)
    return lu and (lu.section, [p["nom"] for p in lu.phases])


def test_le_calendrier_se_lit_la_ou_le_memoire_parle_du_delai():
    demande = _memoire(partie_c__effectifs=("Effectifs", CINQ), partie_b__demarrage=(ORGANISATION, TROIS))
    assert _lu(demande) == ("partie_b.demarrage", ["Préparation", "Dépose", "Repose"])          # « Avant S9 » ne dit pas quand : pas de barre
    assert _lu(_memoire(partie_c__effectifs=("Effectifs", CINQ), partie_b__demarrage=("Organisation du chantier", TROIS))) is None
    # le plus détaillé ; à détail égal, celui du délai
    assert _lu(_memoire(partie_b__demarrage=(ORGANISATION, CINQ), partie_c__delai=("Délai de travaux", TROIS)))[0] == "partie_b.demarrage"
    assert _lu(_memoire(partie_b__demarrage=(ORGANISATION, TROIS), partie_c__delai=("Délai de travaux", TROIS)))[0] == "partie_c.delai"
    for rien in (None, {}, {"partie_c": None}, {"partie_c": {"delai": "Trente semaines."}}):
        assert du_memoire(rien) is None


@pytest.mark.parametrize("colonne, rangees, noms", [
    ("Phase (semaines)", [("Préparation (S1 à S4, mars 2027)", "Constat d'huissier"), ("Tronçon 1 – S5 à S6", "Dépose, pose"), ("S7 à S8 : tronçon 2", "Mêmes opérations")],
     ["Préparation", "Tronçon 1", "tronçon 2"]),
    ("Étapes et semaines", [("S1 à S4", "Préparation"), ("S5 (mars)", "Dépose"), ("Repose, semaines 6 à 8", "Pose")], ["Préparation", "Dépose", "Repose"]),
    ("Semaines de travaux", [("de S1 à S4", "Préparation"), ("le S5", "Dépose"), ("S6 à S8", "Repose")], ["Préparation", "Dépose", "Repose"]),
    ("Semaines", [("S1 à S4 (hors congés)", "Préparation"), ("S5, intempéries comprises", "Dépose"), ("S6", "Repose")], ["Préparation", "Dépose", "Repose"]),
])
def test_une_phase_ecrite_avec_ses_semaines_garde_son_nom(colonne, rangees, noms):
    """Réseau d'assainissement, janvier 2027 : le planning dessiné nommait le deuxième tronçon « Mêmes opérations »."""
    texte = "\n".join([f"| {colonne} | Tâches |", "|---|---|", *(f"| {phase} | {taches} |" for phase, taches in rangees)])
    assert [p["nom"] for p in phases_ecrites(texte)] == noms


def test_un_calendrier_hors_bornes_ne_se_dessine_pas():
    assert du_memoire({"partie_c": {"delai": _calendrier(("A", "S1"), ("B", "S999"))}}) is None


@pytest.mark.parametrize("phases, dessine", [((("A", "S1"), ("B", "S2")), False), ((("A", "S1, puis S5"), ("B", "S2")), False), ((("A", "S1"), ("B", "S2"), ("C", "S3")), True)])
def test_deux_phases_se_disent_trois_se_dessinent(phases, dessine):
    contenu = {"partie_c": {"delai": _calendrier(*phases)}}
    assert du_memoire(contenu) and bool(a_dessiner(contenu)) is dessine


def _plannings(contenu, **variables):
    return [v for v in construire_visuels(variables, None, content_json=contenu, images=False) if "lanning" in v.texte_alt]


def test_le_dessin_suit_le_texte_qui_porte_le_calendrier():
    contenu = _memoire(partie_c__methodologie=("Méthodologie", "Nous déposons."), partie_b__demarrage=(ORGANISATION, TROIS))
    [dessin] = _plannings(contenu)
    assert (dessin.nom, dessin.section, dessin.paysage) == (PLANNING_ECRIT, ("partie_b", "demarrage"), True)
    assert "Repose (S9 à S30, 22 sem.)" in dessin.texte_alt and "Commandes" not in dessin.texte_alt
    assert construire_visuels({}, None, content_json=contenu, images=False, debout=True)[0].paysage is False
    # les phases que l'entreprise a saisies passent avant, à leur place habituelle
    [saisi] = _plannings(contenu, gantt_phases=[{"nom": "Ma phase", "duree_semaines": 4}])
    assert (saisi.nom, saisi.section) == ("gantt", ("partie_c", "methodologie"))


def test_il_part_quand_les_dessins_prennent_trop_de_place_ou_que_le_memoire_est_tres_court():
    def de_trop(pages, **places):
        return list(dessins_de_trop({"pages": pages, "sans": []}, {PLANNING_ECRIT: 0.5, **places}, pages))
    assert (de_trop(20), de_trop(3), de_trop(10, carte=2.4)) == ([], [PLANNING_ECRIT], ["carte"])


@pytest.mark.parametrize("phrase, espacees", [
    ("Ce sont des semaines de travaux non consécutives, placées dans les créneaux du planning enveloppe.", True),
    ("Nos trois interventions ne sont pas continues.", True), ("Ces semaines ne se suivent pas.", True),
    ("Les semaines sont consécutives.", False), ("Nous comptons en semaines. Les phases non consécutives attendent.", False), ("", False)])
def test_des_semaines_non_consecutives_le_disent_sous_le_dessin(phrase, espacees):
    """Morlaix : six semaines réparties de mai à octobre, et un dessin qui disait « S1 = première semaine ; 1 mois = 4,3 semaines »."""
    [dessin] = _plannings(_memoire(partie_c__delai=("Planning", f"{TROIS}\n\n{phrase}")))
    assert ("de travaux, non consécutives" in dessin.svg, "non consécutives" in dessin.texte_alt) == (espacees, espacees)
    assert ("1 mois = 4,3 semaines" in dessin.svg, "Mois 1" in dessin.svg) == (not espacees, not espacees), "des mois ne se comptent que sur des semaines qui se suivent"


def test_un_dessin_sans_mois_n_explique_pas_le_mois():
    [dessin] = _plannings(_memoire(partie_c__delai=("Planning", CINQ)))
    assert "S1 = première semaine." in dessin.svg and "mois" not in dessin.svg
