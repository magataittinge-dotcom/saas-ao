"""Le matériel et les véhicules de « Mon entreprise » : la liste et la description libre, lues d'une seule façon (services/moyens_declares.py)."""
import json
from types import SimpleNamespace

import pytest

from models.memoire_config import MemoireConfig
from models.project import Project
from services.ai.memoire_generator import MemoireGenerator
from services.moyens_declares import MATERIEL, VEHICULES, cle, dits, du_profil, elements, repartir

ECHAFAUDAGE = {"quantite": 4, "designation": "Échafaudage de façade", "unite": None, "famille": "Accès"}
BANCHES = {"quantite": 120, "designation": "Banches métalliques", "unite": "m²", "famille": None}
NACELLE = {"quantite": 1, "designation": "Nacelle ciseaux", "unite": None, "famille": None}


def test_la_liste_d_abord_puis_ce_que_la_description_ajoute():
    texte = "- 4 échafaudages de façade\n• Nacelle ciseau.\n\n  Outillage électroportatif, coffrages\nBanches métalliques : 120 m²"
    assert dits(elements([ECHAFAUDAGE, BANCHES, NACELLE], texte)) == [
        "4 × Échafaudage de façade", "Banches métalliques : 120 m²", "1 × Nacelle ciseaux", "Outillage électroportatif, coffrages"]
    assert dits(elements(None, texte)) == ["4 échafaudages de façade", "Nacelle ciseau.", "Outillage électroportatif, coffrages",
                                           "Banches métalliques : 120 m²"]


def test_decoche_partout_un_materiel_ne_revient_pas_par_la_description():
    assert dits(elements([ECHAFAUDAGE, NACELLE], "2 nacelles ciseaux\nBétonnière", ["Nacelle ciseaux"])) == [
        "4 × Échafaudage de façade", "Bétonnière"]


@pytest.mark.parametrize("liste", [None, "Nacelle", {"designation": "Nacelle"}, [None, "Nacelle", {}, {"designation": "  "}, {"quantite": 2}]])
def test_une_liste_illisible_ne_dit_rien_et_ne_casse_rien(liste):
    assert elements(liste, None) == []


def test_une_ligne_sans_quantite_dit_son_nom():
    assert dits(elements([{"designation": "Base\n vie"}, {"designation": "Bungalow", "quantite": "", "unite": "u"}], "")) == ["Base vie", "Bungalow"]


def test_du_profil_prend_la_description_de_l_organisation_a_defaut():
    org = SimpleNamespace(materiel="Bétonnière", vehicules="Fourgon")
    cfg = SimpleNamespace(materiel_liste=[NACELLE], materiel="", vehicules_liste=None, vehicules="Camion benne")
    assert dits(du_profil(MATERIEL, cfg, org)) == ["1 × Nacelle ciseaux", "Bétonnière"]
    assert dits(du_profil(VEHICULES, cfg, org)) == ["Camion benne"]
    assert dits(du_profil(VEHICULES, None, org)) == ["Fourgon"]
    assert du_profil(VEHICULES, None) == []


@pytest.mark.parametrize("texte, lot, dit", [
    ("Pelle à chenilles 14 t, mini-pelle 3,5 t, nacelle ciseaux, plaque vibrante.", "Lot 02 — Fluide (2a CVC, 2b CFO-CFA)", ["Nacelle ciseaux"]),
    ("Pelle à chenilles 14 t, mini-pelle 3,5 t, nacelle ciseaux, plaque vibrante.", "Lot 1 — VRD",
     ["Pelle à chenilles 14 t, mini-pelle 3,5 t, nacelle ciseaux, plaque vibrante."]),
    ("Deux camions 6x4, un fourgon et un porte-engins.\nCompacteur", "Peinture", ["Deux camions 6x4, un fourgon"]),
    ("Sertisseuse et cintreuse, 3 pompes à vide.", "CVC", ["Sertisseuse et cintreuse, 3 pompes à vide."]),              # rien à ôter : ses mots
    ("Engins (pelle, chargeuse) en location", "CVC", ["Engins (pelle, chargeuse) en location"]),                          # rien de coupé en deux
    ("Pelle, 2 perforateurs, carotteuse", "CVC", ["2 perforateurs"]),                                                      # « Carotteuse » : décochée dans le plan
    ("Pelle, 2 perforateurs, carotteuse", None, ["Pelle, 2 perforateurs, carotteuse"])])
def test_le_memoire_d_un_lot_ne_nomme_pas_les_engins_d_un_autre_metier(texte, lot, dit):
    """Vu sur un vrai dossier : une pelle, un compacteur et des blindages dessinés dans le mémoire d'un lot de climatisation."""
    assert dits(elements(None, texte, ["Carotteuse"], lot)) == dit


def test_les_engins_d_une_liste_se_cochent_dans_le_plan_les_vehicules_n_y_sont_pas():
    pelle, porteur, fourgon = ({"quantite": 1, "designation": nom} for nom in ("Pelle 14 t", "Porte-engins", "Fourgon"))
    cfg = SimpleNamespace(materiel_liste=[pelle], materiel=None, vehicules_liste=[porteur, fourgon], vehicules=None)
    assert dits(du_profil(MATERIEL, cfg, lot="CVC")) == ["1 × Pelle 14 t"]
    assert dits(du_profil(VEHICULES, cfg, lot="CVC")) == ["1 × Fourgon"]
    assert dits(du_profil(VEHICULES, cfg, lot="VRD")) == dits(du_profil(VEHICULES, cfg)) == ["1 × Porte-engins", "1 × Fourgon"]


def test_corriger_le_texte_range_chaque_ligne_a_sa_place():
    """Le texte montré à l'étape « Rédiger », corrigé : une ligne laissée telle quelle reste dans la liste, le reste va dans la description."""
    liste = [ECHAFAUDAGE, BANCHES, NACELLE]
    montre = "\n".join(dits(elements(liste, "Coffrages")))
    assert repartir(montre, liste) == (liste, "Coffrages")
    corrige = montre.replace("4 ×", "6 ×").replace("1 × Nacelle ciseaux\n", "")
    gardees, texte = repartir(corrige, liste)
    assert (gardees, texte) == ([BANCHES], "6 × Échafaudage de façade\nCoffrages")
    assert dits(elements(gardees, texte)) == ["Banches métalliques : 120 m²", "6 × Échafaudage de façade", "Coffrages"]
    assert repartir("", liste) == ([], "")


def test_ce_que_le_plan_decoche_n_etait_pas_montre_et_reste_dans_la_liste():
    liste = [ECHAFAUDAGE, NACELLE]
    ecartes = ["Nacelle ciseaux"]
    montre = "\n".join(dits(elements(liste, "Coffrages", ecartes)))
    assert "Nacelle" not in montre
    assert repartir(montre + "\nTreuil", liste, ecartes) == (liste, "Coffrages\nTreuil")


@pytest.mark.parametrize("a, b, pareil", [
    ("Nacelles ciseaux.", "nacelle ciseau", True), ("Échafaudage de pied", "echafaudage  de pied", True), ("120 m²", "120 m2", True),
    ("Camion 3,5 t", "Camion 19 t", False), ("Grue", "Groupe", False), ("SS", "S", False)])
def test_un_nom_en_vaut_un_autre(a, b, pareil):
    assert (cle(a) == cle(b)) == pareil


@pytest.mark.asyncio
async def test_la_redaction_et_les_dessins_connaissent_le_lot_du_memoire(monkeypatch, db_session):
    from routers import memoire as route
    from services.visuels import assemblage
    from tests.test_memoire_exigences_du_lot import _appels
    vrai, cfg = MemoireGenerator.generate, MemoireConfig(organization_id="org", materiel="Pelle à chenilles 14 t, nacelle ciseaux.")
    monkeypatch.setattr(MemoireGenerator, "generate", lambda self, **kw: vrai(self, **{**kw, "memoire_config": cfg}))
    demande = json.dumps([appel["messages"] for appel in await _appels([])], ensure_ascii=False)
    assert "Nacelle ciseaux" in demande and "Pelle à chenilles" not in demande                  # le lot 02, « Étanchéité »
    dessines = []
    monkeypatch.setattr(assemblage, "construire_visuels", lambda *_a, lot=None, **_kw: dessines.append(lot) or [])
    ao = Project(organization_id="org", selected_lot="lot2", selected_lot_name="Lot 2 — CVC", lots_detectes=[{"id": "lot1", "nom": "Lot 1 — VRD"}])
    for lot in ("lot1", "lot2"):
        route._visuels_du_memoire(ao, SimpleNamespace(lot=lot, variables={}, content_json={}), db_session, None)
    assert dessines == ["Lot 1 — VRD", "Lot 2 — CVC"]
