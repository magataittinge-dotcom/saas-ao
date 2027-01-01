"""Le métier d'un lot se lit dans son nom, par mots entiers (services/corps_metier.py) : de lui dépendent la méthode de référence que reçoit
la rédaction, l'ordre des références de l'entreprise et les DTU de l'analyse. « ELECTRICITE » contient « ite » : il recevait la méthode des
façades."""
import re
import time
from types import SimpleNamespace

import pytest

from services import corps_metier
from services.ai import dce_analyzer, memoire_generator

FACADES, GROS_OEUVRE, PEINTURE, ELECTRICITE = (
    "01-facades-ite-ravalement.md", "02-gros-oeuvre-maconnerie.md", "03-peinture-revetements.md", "04-electricite.md")
VRD, PLOMBERIE, COUVERTURE, MENUISERIES = (
    "05-vrd.md", "06-plomberie-cvc.md", "07-etancheite-couverture.md", "08-menuiseries-exterieures.md")


# ── Les engins du sol ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("engin", ["Pelle à chenilles 14 t", "Mini-pelle 3,5 t", "Compacteur double bille", "Blindages de tranchée", "Laser de canalisation",
                                   "Chargeuse", "Plaque vibrante", "Porte-engins", "PELLETEUSES"])
def test_un_engin_de_terrassement_ne_sert_pas_un_lot_de_second_oeuvre(engin):
    for lot in ("Menuiseries extérieures", "Lot 02 - Peinture", "Électricité CFO / CFA", "Plâtrerie - Cloisons", "Plomberie sanitaire"):
        assert corps_metier.engin_hors_metier(engin, lot), lot
    for lot in ("VRD", "Gros œuvre", "Démolition", "Menuiseries et clôtures", "Électricité et réseaux extérieurs", "Tous corps d'état", "", None):
        assert not corps_metier.engin_hors_metier(engin, lot), lot                                       # dans le doute, il reste


def test_un_outil_de_tous_les_metiers_reste():
    for outil in ("Fourgon", "Camion 6x4", "Rouleau laine 180 mm", "Laser rotatif", "Cylindres sur organigramme", "Nacelle", "", None):
        assert not corps_metier.engin_hors_metier(outil, "Peinture"), outil


# ── La méthode de référence ───────────────────────────────────────────────────

@pytest.mark.parametrize("nom, attendues", [
    # Des capitales sans accents, comme les acheteurs les écrivent : « ite » et « terrasse » ne se lisent pas au milieu d'un mot.
    ("ELECTRICITE", [ELECTRICITE]), ("Lot 9 : Électricité – courants faibles", [ELECTRICITE]), ("LOT 3 ETANCHEITE", [COUVERTURE]),
    ("LOT 01 - TERRASSEMENT", [VRD]), ("Terrassements généraux", [VRD]), ("SECURITE INCENDIE", []),
    ("Installation de chantier et protection du site", []), ("Toiture-terrasse", [COUVERTURE]),
    # Un trait d'union, une ligature, un sigle à points, un pluriel.
    ("GROS-ŒUVRE", [GROS_OEUVRE]), ("Gros œuvre", [GROS_OEUVRE]), ("Reprise en sous-œuvre", [GROS_OEUVRE]), ("V.R.D.", [VRD]), ("I.T.E.", [FACADES]),
    ("Réseaux divers", [VRD]), ("Réseaux : eau potable - eaux usées - eaux pluviales", [VRD]), ("Réseaux d'eaux usées", [VRD]), ("Lot 2 - AEP", [VRD]), ("Réseau de chauffage", [PLOMBERIE]), ("SOLS SOUPLES", [PEINTURE]), ("C.V.C.", [PLOMBERIE]), ("Fenêtres et volets", [MENUISERIES]),
    ("Enduits extérieurs", [FACADES]), ("Enduits intérieurs", [PEINTURE]),
    # Les mots les plus longs l'emportent à la même place.
    ("Revêtement de façade", [FACADES]), ("Revêtements muraux", [PEINTURE]), ("Revêtement de chaussée", [VRD]),
    ("Isolation thermique par l'extérieur", [FACADES]),
    # Deux métiers : dans l'ordre du nom.
    ("Charpente - Couverture - Bardage", [COUVERTURE, FACADES]), ("Terrassement - Gros œuvre", [VRD, GROS_OEUVRE]),
    ("Peinture, ravalement, peinture", [PEINTURE, FACADES]),
    # Une menuiserie intérieure ou une charpente métallique n'ont pas la méthode d'un autre métier.
    ("MENUISERIES INTERIEURES", []), ("Menuiseries bois intérieures", []), ("Menuiseries intérieures et extérieures", [MENUISERIES]),
    ("Structure métallique", []), ("Structure béton", [GROS_OEUVRE]), ("Structure bois", [COUVERTURE]),
    ("Carrelage", []), ("", []), (None, []),
])
def test_la_methode_de_reference_est_celle_des_metiers_nommes(nom, attendues):
    assert corps_metier.methodes(nom) == attendues


def test_chaque_methode_nommee_existe():
    dossier = memoire_generator.load_skill_reference
    for methode, _mots in corps_metier._METHODES:
        assert methode is None or len(dossier(memoire_generator._METHODOLOGY_SKILL, methode)) > 1000


def test_la_redaction_recoit_la_methode_du_lot_et_ce_qui_vaut_pour_tous(monkeypatch):
    monkeypatch.setattr(memoire_generator, "load_skill_reference", lambda skill, fichier: f"<{fichier[:2]}>")
    lue = memoire_generator._load_methodology_reference
    assert lue("ELECTRICITE") == "<04>\n\n<00>"
    assert lue("Terrassement - Gros œuvre") == "<05>\n\n<02>\n\n<00>"
    assert lue("Gros œuvre, façades, peinture, électricité") == "<02>\n\n<01>\n\n<00>"        # deux méthodes au plus
    assert lue("Ascenseurs") == lue("") == lue(None) == "<00>"                                   # un métier sans méthode garde le tri des déchets


def test_les_aide_memoire_ne_donnent_aucune_valeur():
    """L'aide-mémoire des façades attribuait l'isolation par l'extérieur au DTU des tuyauteries, celui de la voirie donnait neuf jours à une DICT
    (sept) : la valeur vient du dossier, jamais d'ici. Les déchets seuls ont des chiffres, ceux du code de l'environnement."""
    for methode, _mots in corps_metier._METHODES:
        if methode:
            texte = memoire_generator.load_skill_reference(memoire_generator._METHODOLOGY_SKILL, methode)
            assert re.findall(r"\d+", re.sub(r"(?m)^\d+\. ", "", texte)) == [], methode
            assert not re.search(r"\b(?:DTU|NF|CPT|R4\d\d|Cerfa)\b", texte), methode
    commun = memoire_generator.load_skill_reference(memoire_generator._METHODOLOGY_SKILL, "00-transversal.md")
    assert set(re.findall(r"\d+", commun)) == {"1", "2025", "40", "10"}


# ── Les références de l'entreprise ───────────────────────────────────────────

def _ref(id_, intitule, lot=None, annee=None, montant_ht=None):
    return SimpleNamespace(id=id_, intitule=intitule, lot=lot, annee=annee, montant_ht=montant_ht)


def _classees(references, lot):
    return [(r.id, du_metier) for r, du_metier in corps_metier.classer(references, lot)]


def test_les_references_du_metier_du_lot_viennent_d_abord():
    refs = [_ref("ite", "Ravalement et ITE de 40 logements", "Façades", 2025, 900_000), _ref("cfo", "Groupe scolaire", "Électricité CFO/CFA", 2019),
            _ref("mairie", "Rénovation électrique de la mairie", None, 2024), _ref("crèche", "Crèche municipale", "Electricité", 2023),
            _ref("site", "Sécurité du site", "Installation de chantier", 2025)]
    # Son lot le dit, puis son intitulé ; les autres suivent, la plus récente d'abord : aucune n'est écartée.
    assert _classees(refs, "ELECTRICITE") == [("crèche", True), ("cfo", True), ("mairie", True), ("ite", False), ("site", False)]


def test_a_egalite_la_plus_recente_puis_la_plus_importante_puis_un_ordre_stable():
    refs = [_ref("c", "Peinture C", annee=2024), _ref("a", "Peinture A", annee=2024, montant_ht=10), _ref("b", "Peinture B", annee=2024, montant_ht=90),
            _ref("f", "Peinture F"), _ref("d", "Peinture D"), _ref("e", "Peinture E", annee=2025)]
    assert [i for i, _ in _classees(refs, "Peinture")] == ["e", "b", "a", "c", "d", "f"]
    assert _classees(list(reversed(refs)), "Peinture") == _classees(refs, "Peinture")


def test_un_metier_sans_methode_se_reconnait_a_ses_mots():
    refs = [_ref("gros", "Extension du gymnase", "Gros œuvre", 2025), _ref("sol", "Restaurant scolaire", "Carrelages et faïences", 2020)]
    assert _classees(refs, "Lot 07 - CARRELAGE") == [("sol", True), ("gros", False)]
    # « Lot » est dans tous les noms : il ne rapproche rien.
    assert _classees([_ref("x", "Lot 3", "Lot 3 : ascenseurs")], "Lot 07 - Carrelage") == [("x", False)]


def test_sans_nom_de_lot_aucune_reference_n_est_dite_du_metier():
    refs = [_ref("a", "Gros œuvre du collège", "Gros œuvre", 2020), _ref("b", "Mairie", None, 2024)]
    assert _classees(refs, None) == _classees(refs, "") == [("b", False), ("a", False)]
    assert corps_metier.classer([], "Peinture") == []


def test_mille_references_et_un_nom_hostile_se_lisent_vite():
    refs = [_ref(str(i), f"Réhabilitation d'un groupe scolaire, tranche {i}", ["Gros œuvre", "Façades", None][i % 3], 2000 + i % 25) for i in range(1000)]
    debut = time.perf_counter()
    corps_metier.classer(refs, "Lot 02 - Maçonnerie / Gros œuvre")
    for hostile in ("a." * 100_000, "menuiserie " * 20_000, "isolation thermique par l " * 10_000):
        corps_metier.methodes(hostile)
    assert time.perf_counter() - debut < 5


def test_la_redaction_lit_d_abord_les_references_du_metier(monkeypatch):
    from tests.capture_memoire import capturer
    connues = [dict(id=str(i), intitule=f"Chantier {i}", lot="Peinture", annee=2025, montant_ht=None, maitre_ouvrage=None) for i in range(40)]
    connues.append(dict(connues[0], id="cfo", intitule="Tableau général basse tension", lot="ELECTRICITE CFO", annee=2012))
    _resultat, requetes = capturer(monkeypatch, selected_lot_name="Lot 9 - Électricité", references=[SimpleNamespace(**r) for r in connues])
    entreprise = requetes[0]["messages"][0]["content"][0]["text"]
    assert entreprise.index("Tableau général basse tension") < entreprise.index("Chantier ")
    assert entreprise.count('"Chantier ') == 34         # 35 au plus, aucune écartée avant


# ── Les DTU de l'analyse ─────────────────────────────────────────────────────

@pytest.mark.parametrize("lot, sections", [
    ("ELECTRICITE", ["Électricité"]), ("LOT 3 ETANCHEITE", ["Couverture"]), ("Terrassement - VRD", ["VRD"]), ("GROS-ŒUVRE", ["Gros œuvre / Maçonnerie"]),
    ("I.T.E. et ravalement", ["Façades / Ravalement", "Isolation thermique / ITE"]), ("Protection du site", []),
    ("Cloisons, doublages, plâtrerie", ["Plâtrerie / Cloisons"]), ("Charpente bois", ["Charpente / Structure bois"]),
    ("Plomberie, sanitaires, chauffage", ["Plomberie / Sanitaire", "Chauffage / Climatisation"]), ("Portes extérieures", ["Menuiserie / Fermeture"]),
])
def test_l_analyse_recoit_les_dtu_du_lot(lot, sections):
    texte, noms = dce_analyzer._build_dce_skills(lot)
    assert noms[-1] == f"normes-dtu-btp[{', '.join(sections)}]"
    assert "Réglementation transversale" in texte
