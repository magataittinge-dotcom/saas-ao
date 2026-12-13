"""Tranche 1-2 — l'analyse (passes 1 et 2), le filet des lots et l'import d'un mémoire choisissent leur modèle par rôle.

Rôles : passe 1 = MODELE_ANALYSE_FIN ; passe 2 (pièces communes ET propres au lot) = MODELE_ANALYSE_RAPIDE ;
filet des lots et import = MODELE_LECTURE_COURTE. Le modèle est résolu à l'appel. Aucun appel réel : la classe
`anthropic.Anthropic` est remplacée (même façon que le test de caractérisation 1-0, qui garde les envois par défaut).
"""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

SONNET_46 = "claude-sonnet-4-6"
SONNET_55 = "claude-sonnet-5-5"
HAIKU_55 = "claude-haiku-5-5"
USAGE = SimpleNamespace(input_tokens=10, output_tokens=20, cache_read_input_tokens=0, cache_creation_input_tokens=5)
DCE_JSON = json.dumps({"requirements": [], "criteres_jugement": [], "infos_marche": {}})


class _FauxFlux:
    def __init__(self, texte):
        self._texte = texte

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    @property
    def text_stream(self):
        yield self._texte

    def get_final_message(self):
        return SimpleNamespace(stop_reason="end_turn", usage=USAGE)


class Capture:
    def __init__(self):
        self.create: list[dict] = []
        self.stream: list[dict] = []
        self.texte = "{}"


@pytest.fixture
def capture(monkeypatch):
    import anthropic
    cap = Capture()

    class _Messages:
        def create(self, **kwargs):
            cap.create.append(kwargs)
            return SimpleNamespace(content=[SimpleNamespace(text=cap.texte)], usage=USAGE, stop_reason="end_turn")

        def stream(self, **kwargs):
            cap.stream.append(kwargs)
            return _FauxFlux(cap.texte)

    class _FauxClient:
        def __init__(self, *a, **kw):
            self.messages = _Messages()

    monkeypatch.setattr(anthropic, "Anthropic", _FauxClient)
    for role in ("MODELE_ANALYSE_FIN", "MODELE_ANALYSE_RAPIDE", "MODELE_LECTURE_COURTE"):
        monkeypatch.delenv(role, raising=False)
    cap.texte = DCE_JSON
    return cap


def _passe1():
    from services.ai.dce_analyzer import DCEAnalyzer
    DCEAnalyzer()._run_pass_chunked("Texte administratif inventé.", "Système inventé.", "passe1-admin")


def _passe2_commune():
    from services.ai.dce_analyzer import DCEAnalyzer, ROLE_PASSE_2
    DCEAnalyzer()._run_pass_chunked(
        "Texte technique commun inventé.", "Système inventé.", "passe2-lot1-commun",
        "", None, "EN-TETE", "Analyse", entete_apres=True, role=ROLE_PASSE_2)


def _passe2_lot():
    from services.ai.dce_analyzer import DCEAnalyzer, ROLE_PASSE_2
    DCEAnalyzer()._run_pass_chunked(
        "Texte technique du lot inventé.", "Système inventé.", "passe2-lot1",
        "", None, "EN-TETE", "Analyse", role=ROLE_PASSE_2)


def _est_haiku_55_sans_reflexion_active(kw):
    assert kw["model"] == HAIKU_55
    assert "temperature" not in kw
    assert kw["extra_body"] == {"thinking": {"type": "disabled"}}


def _est_ancien_sonnet_a_zero(kw):
    assert kw["model"] == SONNET_46
    assert kw["temperature"] == 0
    assert "extra_body" not in kw


# ── Passe 2 rapide ──────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("passe2", [_passe2_commune, _passe2_lot], ids=["communes", "lot"])
def test_passe_2_part_sur_le_modele_rapide(capture, monkeypatch, passe2):
    monkeypatch.setenv("MODELE_ANALYSE_RAPIDE", HAIKU_55)
    passe2()
    assert len(capture.stream) == 1
    _est_haiku_55_sans_reflexion_active(capture.stream[0])


def test_passe_1_reste_sur_le_defaut_quand_seule_la_passe_2_change(capture, monkeypatch):
    monkeypatch.setenv("MODELE_ANALYSE_RAPIDE", HAIKU_55)
    _passe1()
    _est_ancien_sonnet_a_zero(capture.stream[0])


# ── Passe 1 fine ────────────────────────────────────────────────────────────────────────────────────────────────────

def test_passe_1_part_sur_le_modele_fin(capture, monkeypatch):
    monkeypatch.setenv("MODELE_ANALYSE_FIN", SONNET_55)
    _passe1()
    kw = capture.stream[0]
    assert kw["model"] == SONNET_55
    assert "temperature" not in kw
    assert kw["extra_body"] == {"thinking": {"type": "between_tools"}}


@pytest.mark.parametrize("passe2", [_passe2_commune, _passe2_lot], ids=["communes", "lot"])
def test_passe_2_inchangee_quand_seule_la_passe_1_change(capture, monkeypatch, passe2):
    monkeypatch.setenv("MODELE_ANALYSE_FIN", SONNET_55)
    passe2()
    _est_ancien_sonnet_a_zero(capture.stream[0])


def test_porte_publique_deux_passes_chaque_passe_son_role(capture, monkeypatch):
    from services.ai.dce_analyzer import DCEAnalyzer
    monkeypatch.setenv("MODELE_ANALYSE_FIN", SONNET_55)
    monkeypatch.setenv("MODELE_ANALYSE_RAPIDE", HAIKU_55)
    asyncio.run(DCEAnalyzer().extract_full_analysis_multi_pass("Pièces administratives.", "Pièces techniques."))
    assert [kw["model"] for kw in capture.stream] == [SONNET_55, HAIKU_55]


def test_le_role_arrive_depuis_le_travail_d_analyse():
    """Les trois sites de `routers/analysis.py` qui lancent la passe 2 passent le rôle explicitement."""
    source = (Path(__file__).resolve().parents[1] / "routers" / "analysis.py").read_text(encoding="utf-8")
    assert source.count("role=ROLE_PASSE_2") == 2          # communes + lot
    assert 'DCE_PASS1_SYSTEM, "passe1-admin"' in source and "ROLE_PASSE_1" not in source  # passe 1 : rôle par défaut


# ── Le coût porte le modèle réellement utilisé ──────────────────────────────────────────────────────────────────────

def test_la_ligne_de_jetons_porte_le_modele_reel(capture, monkeypatch, capfd):
    from services import jetons
    monkeypatch.setenv("MODELE_ANALYSE_FIN", SONNET_55)
    monkeypatch.setenv("MODELE_ANALYSE_RAPIDE", HAIKU_55)
    with jetons.collecter() as collecte:
        _passe1()
        _passe2_lot()
    assert [m for m, _usage in collecte] == [SONNET_55, HAIKU_55]
    sortie = capfd.readouterr().out
    assert f"modele={SONNET_55}" in sortie and f"modele={HAIKU_55}" in sortie
    assert f"modele={SONNET_46}" not in sortie


def test_le_modele_est_resolu_a_l_appel_pas_a_l_import(capture, monkeypatch):
    _passe2_lot()
    assert capture.stream[-1]["model"] == SONNET_46
    monkeypatch.setenv("MODELE_ANALYSE_RAPIDE", HAIKU_55)
    _passe2_lot()
    assert capture.stream[-1]["model"] == HAIKU_55


# ── Filet des lots et import d'un mémoire ───────────────────────────────────────────────────────────────────────────

def _filet():
    from services.ai.lot_fallback import run_fallback_if_needed
    return run_fallback_if_needed(
        {"RC.pdf": "Allotissement : le marché est alloti.\nLot 1 — Gros œuvre\nLot 2 — Couverture"}, [], announced=None)


def _import():
    from services.ai.memoire_importer import MemoireImporter
    asyncio.run(MemoireImporter().extract("Mémoire technique inventé. " * 20))


def test_filet_des_lots_suit_le_role_lecture_courte(capture, monkeypatch):
    monkeypatch.setenv("MODELE_LECTURE_COURTE", HAIKU_55)
    capture.texte = "[]"
    _lots, appele = _filet()
    assert appele is True
    kw = capture.create[0]
    assert kw["model"] == HAIKU_55
    assert "temperature" not in kw
    assert kw["extra_body"] == {"thinking": {"type": "disabled"}}


def test_import_suit_le_role_lecture_courte_et_n_envoie_plus_de_temperature(capture, monkeypatch):
    monkeypatch.setenv("MODELE_LECTURE_COURTE", HAIKU_55)
    capture.texte = json.dumps({"presentation": "x"})
    _import()
    kw = capture.stream[0]
    assert kw["model"] == HAIKU_55
    assert "temperature" not in kw
    assert kw["extra_body"] == {"thinking": {"type": "disabled"}}


def test_par_defaut_import_et_filet_inchanges(capture):
    capture.texte = "[]"
    _filet()
    assert capture.create[0]["model"] == SONNET_46 and "temperature" not in capture.create[0]
    capture.texte = json.dumps({"presentation": "x"})
    _import()
    assert capture.stream[0]["model"] == SONNET_46 and capture.stream[0]["temperature"] == 0


def test_le_cout_du_filet_suit_le_modele_du_role(monkeypatch):
    """`routers/projects.py` inscrit le coût du filet avec `modele_pour(rôle)` : il suit la variable d'environnement."""
    from services.ai import lot_fallback, modeles
    monkeypatch.delenv("MODELE_LECTURE_COURTE", raising=False)
    assert modeles.modele_pour(lot_fallback._ROLE) == SONNET_46
    monkeypatch.setenv("MODELE_LECTURE_COURTE", HAIKU_55)
    assert modeles.modele_pour(lot_fallback._ROLE) == HAIKU_55
    source = (Path(__file__).resolve().parents[1] / "routers" / "projects.py").read_text(encoding="utf-8")
    assert "modeles.modele_pour(lot_fallback._ROLE)" in source and "lot_fallback._MODEL" not in source


# ── Porte fermée partielle ──────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("chemin", ["services/ai/dce_analyzer.py", "services/ai/lot_fallback.py",
                                     "services/ai/memoire_importer.py"])
def test_aucun_identifiant_de_modele_dans_ces_fichiers(chemin):
    source = (Path(__file__).resolve().parents[1] / chemin).read_text(encoding="utf-8")
    assert "claude-" not in source
