"""Une réponse de l'IA qui n'a pas la forme demandée n'arrête ni l'analyse, déjà payée, ni un écran, et ne perd aucune exigence.

Trois cas ordinaires en étaient capables : un règlement qui classe ses critères sans les pondérer (« 1. Prix 2. Valeur technique ») rendait le
mémoire impossible à rédiger ; une date limite donnée en mots cassait le rétro-planning ; un délai rendu par lot, en liste, arrêtait
l'analyse."""
import json
import re

import pytest
from fastapi.routing import iter_route_contexts

from main import app
from models.compliance_item import ComplianceItem
from models.project import Project
from routers import analysis
from schemas.marche import FaitsLus, criteres_lus, faits_lus
from services.ai import dce_analyzer, prompts
from services.ai.dce_analyzer import DCEAnalyzer
from services.ai.memoire_generator import MemoireGenerator
from services.critical_fields import build_critical_fields
from services.retroplanning import build_retroplanning
from services.tresorerie import build_tresorerie
from tests import test_couts_ia_c03_client_simule as client_du_sdk
from tests.test_dossier_modifie import AO, _analyser, ao, ia  # noqa: F401 — l'appel d'offres à deux lots
from tests.test_memoire_exigences_du_lot import _appels
from tests.test_retroplanning import FUTURE, _cf

SANS_POIDS = [{"nom": "Prix", "poids": None}, {"nom": "Valeur technique", "poids": 0, "sous_criteres": [{"nom": "Méthodologie"}, {"nom": "Moyens", "poids": None}]}]


# ─── La forme demandée, ou rien ───────────────────────────────────────────────

def test_les_faits_lus_sont_ceux_que_la_passe_1_demande():
    faits = prompts.DCE_PASS1_SYSTEM.partition('"infos_marche": {')[2].partition("\n  }")[0]
    assert set(FaitsLus.model_fields) == set(re.findall(r'^    "(\w+)":', faits, re.M))


@pytest.mark.parametrize("rendu, attendu", [
    # une valeur claire est lue, même écrite autrement
    ({"retenue_garantie_pct": "5 %"}, 5), ({"retenue_garantie_pct": "2,5 %"}, 2.5), ({"retenue_garantie_pct": 5.0}, 5),
    ({"validite_offres_jours": "120 jours"}, 120), ({"validite_offres_jours": "4 mois"}, 120), ({"validite_offres_jours": "6 semaines"}, 42),
    ({"variantes_autorisees": "oui"}, True), ({"caution_remplacante": "Non"}, False),
    ({"duree_marche": ["lot 1 : 3 mois", "lot 2 : 5 mois"]}, "lot 1 : 3 mois ; lot 2 : 5 mois"), ({"duree_marche": {"lot 1": "3 mois"}}, "lot 1 : 3 mois"),
    ({"duree_marche": 12}, "12"), ({"maitre_ouvrage": {"nom": "Commune de Reims", "adresse": "Place de l'Hôtel de ville"}}, "Commune de Reims"),
    ({"lots": "Lot 1 - Gros œuvre"}, ["Lot 1 - Gros œuvre"]), ({"lots": [{"nom": "Lot 1 - Gros œuvre"}, None, ""]}, ["Lot 1 - Gros œuvre"]),
    # une valeur qui ne se lit pas est vide : rien n'est deviné
    ({"retenue_garantie_pct": "de 3 à 5 %"}, None), ({"retenue_garantie_pct": "selon CCAG"}, None), ({"retenue_garantie_pct": True}, None),
    ({"retenue_garantie_pct": float("nan")}, None), ({"validite_offres_jours": [120]}, None), ({"variantes_autorisees": "selon le lot"}, None),
    ({"variantes_autorisees": 1}, None), ({"duree_marche": True}, None), ({"duree_marche": "  "}, None), ({"conditions_paiement": "30 jours"}, None),
    ({"visite_site": ["obligatoire"]}, None),
])
def test_un_fait_est_lu_ou_vide(rendu, attendu):
    lu = faits_lus(rendu)
    assert list(lu) == list(rendu) and list(lu.values()) == [attendu]
    assert [type(v) for v in lu.values()] == [type(attendu)]


@pytest.mark.parametrize("visite, obligatoire", [
    ("Visite obligatoire le 15/03/2027 à 14h", True), ("Visite non obligatoire", None), ("La visite n'est pas obligatoire", None), ("Sur rendez-vous", None),
])
def test_une_visite_rendue_en_une_phrase_garde_son_obligation(visite, obligatoire):
    assert faits_lus({"visite_site": visite})["visite_site"] == {"obligatoire": obligatoire, "details": visite}
    assert faits_lus({"visite_site": True})["visite_site"] == {"obligatoire": True}


def test_un_fait_absent_n_est_pas_un_fait_vide_et_une_cle_etrangere_est_laissee():
    assert faits_lus({"objet": "École", "source_avis": {"url_avis": "https://piege.example"}, "additifs": []}) == {"objet": "École"}
    assert faits_lus({"conditions_paiement": {"delai_jours": "30 jours"}}) == {"conditions_paiement": {"delai_jours": 30}}
    assert [faits_lus(x) for x in (None, [], "texte", 3)] == [{}] * 4


def test_les_criteres_gardent_leur_ordre_et_disent_quand_ils_ne_sont_pas_ponderes():
    lus = criteres_lus([{"nom": "Prix", "poids": "40 %"}, "Valeur technique", {"nom": "Délai", "poids": 0}, {"poids": 10}, None, {"nom": ["Qualité", "Sécurité"]}])
    assert [(c["nom"], c["poids"], c["sous_criteres"]) for c in lus] == [
        ("Prix", 40, []), ("Valeur technique", None, []), ("Délai", None, []), ("Qualité ; Sécurité", None, [])]
    assert criteres_lus([{"nom": "Technique", "poids": 60, "sous_criteres": ["Moyens", {"nom": "Planning", "poids": 20}, 3]}])[0]["sous_criteres"] == [
        {"nom": "Moyens", "poids": None}, {"nom": "Planning", "poids": 20}]
    assert [criteres_lus(x) for x in (None, {}, "Prix 60 %", 3)] == [[]] * 4


# ─── Aucune exigence perdue pour un détail ────────────────────────────────────

def test_une_exigence_au_champ_imprevu_est_gardee():
    base = {"exigence": "Fournir l'attestation de vigilance", "source_document": "RC", "source_excerpt": "attestation de vigilance"}
    lues = DCEAnalyzer._validate_requirements([
        {**base, "category": "administrative", "priority": "éliminatoire", "source_page": "12-13", "piece": "DC4"}, base, {**base, "category": "Candidature"},
        {**base, "source_document": ["RC", "CCAP"], "source_page": "7"}, {**base, "exigence": "  "}, {"category": "offre"}, "Fournir le DC1", None], "passe1")
    assert [(e["exigence"], e["category"], e["priority"], e["source_page"], e["piece"] and e["piece"]["type"]) for e in lues] == [
        (base["exigence"], categorie, "obligatoire", page, piece) for categorie, page, piece in (
            ("offre", None, "dc4"), ("offre", None, None), ("candidature", None, None), ("offre", 7, None))]
    assert lues[3]["source_document"] == "RC ; CCAP"
    assert [DCEAnalyzer._demande({"requirements": autre}, "passe1")["requirements"] for autre in (None, 12, "Fournir le DC1", {"1": base})] == [[]] * 4


# ─── L'analyse aboutit, et les écrans se lisent ───────────────────────────────

def test_une_reponse_de_travers_n_arrete_ni_l_analyse_ni_un_ecran(client, ao, monkeypatch):  # noqa: F811
    reponse = {"requirements": [{"exigence": "Fournir le DC1", "source_document": "RC", "source_excerpt": "Compléter le formulaire DC1", "category": "administrative"}],
               "criteres_jugement": {"Prix": 60, "Technique": 40},
               "infos_marche": {"date_limite_reponse": ["le 12 mars"], "date_limite_questions": "10 jours avant la remise", "duree_marche": {"lot 1": "3 mois"},
                                "penalites_retard": 500, "visite_site": "Visite obligatoire sur rendez-vous", "conditions_paiement": "30 jours",
                                "retenue_garantie_pct": "5 %", "points_a_eclaircir": "aucun", "lieu_execution": 3}}
    monkeypatch.setattr(client_du_sdk, "REPONSE", json.dumps(reponse))
    monkeypatch.setattr(dce_analyzer.anthropic, "Anthropic", lambda **_kw: client_du_sdk.FauxClient())
    monkeypatch.setattr(analysis, "DCEAnalyzer", DCEAnalyzer)
    _analyser(client, "lot1")
    ao.expire_all()
    projet = ao.get(Project, AO)
    assert projet.processing_status == "ready" and projet.criteres_jugement is None
    assert [e.exigence_text for e in ao.query(ComplianceItem).filter_by(project_id=AO)] == ["Fournir le DC1"]
    ecrans = [r.path for r in iter_route_contexts(app.routes) if "GET" in (r.methods or ()) and re.findall(r"{(\w+)", r.path) == ["project_id"]]
    lus = {e: client.get(e.format(project_id=AO)).status_code for e in ["/api/projects", *ecrans] if not e.endswith(("-pdf", "docx", "/zip", "-stream"))}
    assert len(lus) > 20 and set(lus.values()) <= {200, 204, 404}, lus


def test_le_retro_planning_ignore_une_date_donnee_en_mots():
    pas_a_pas = build_retroplanning(_cf(remise=FUTURE, questions="10 jours avant la remise", visite_statut="obligatoire", visite_date="sur rendez-vous"))
    assert [e["id"] for e in pas_a_pas] == ["depot_recommande", "deadline"]
    assert build_retroplanning(_cf(remise="courant mars")) == []


def test_la_carte_de_tresorerie_lit_les_faits_ramenes_a_leur_forme():
    infos = faits_lus({"retenue_garantie_pct": "5 %", "conditions_paiement": {"delai_jours": "30 jours", "avance_pct": "selon CCAG"}, "penalites_retard": 500})
    assert build_tresorerie(infos, []) and build_critical_fields(infos, None, [])["penalites"]["value"]["retard"] == "500"


# ─── Un règlement qui classe ses critères sans les pondérer ───────────────────

@pytest.mark.asyncio
async def test_le_memoire_se_redige_sans_ponderation(monkeypatch):
    vrai = MemoireGenerator.generate
    monkeypatch.setattr(MemoireGenerator, "generate", lambda self, **kw: vrai(self, **{**kw, "criteres_jugement": SANS_POIDS}))
    demande = json.dumps((await _appels([]))[0]["messages"], ensure_ascii=False)
    assert "(dans l'ordre du RC, qui ne donne aucune pondération) :\\n- Prix\\n- Valeur technique\\n    • Méthodologie\\n    • Moyens" in demande
    assert "INSISTE PARTICULIÈREMENT" not in demande and "None%" not in demande and "0%" not in demande


@pytest.mark.parametrize("poids, consigne", [
    ((10, 20, 5), "INSISTE PARTICULIÈREMENT sur 'Moyens' (20%) — c'est le sous-critère le mieux pondéré."),
    ((10, 10, 5), "INSISTE PARTICULIÈREMENT sur 'Méthodologie', 'Moyens' (10% chacun) — ce sont les sous-critères les mieux pondérés, à égalité."),
    ((10, 10, 10), None),          # trois à égalité : aucun ne mérite plus que les autres
])
@pytest.mark.asyncio
async def test_la_redaction_insiste_sur_le_sous_critere_qui_compte_le_plus(monkeypatch, poids, consigne):
    vrai = MemoireGenerator.generate
    criteres = [{"nom": "Prix", "poids": 50, "sous_criteres": [{"nom": "Montant global forfaitaire", "poids": 50}]},      # jamais le prix, même le plus lourd
                {"nom": "Délai", "poids": 5, "sous_criteres": [{"nom": "Planning", "poids": 5}]},
                {"nom": "Valeur technique", "poids": 34 + sum(poids), "sous_criteres": [
                    {"nom": "Prix des prestations supplémentaires", "poids": 34},
                    *({"nom": nom, "poids": p} for nom, p in zip(("Méthodologie", "Moyens", "Déchets"), poids))]}]
    monkeypatch.setattr(MemoireGenerator, "generate", lambda self, **kw: vrai(self, **{**kw, "criteres_jugement": criteres}))
    demande = json.dumps((await _appels([]))[0]["messages"], ensure_ascii=False)
    assert consigne in demande if consigne else "INSISTE" not in demande
