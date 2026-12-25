"""Tranche 1-3 — la rédaction (mémoire, « Refaire », réécriture d'un passage, C1, C2) choisit son modèle par le rôle
MODELE_REDACTION. Le test de caractérisation garde les envois par défaut ; ici, ce qui change quand la variable
est posée. Aucun appel réel : la classe `anthropic.Anthropic` est remplacée."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

SONNET_46 = "claude-sonnet-4-6"
SONNET_55 = "claude-sonnet-5-5"
HAIKU_55 = "claude-haiku-5-5"
USAGE = SimpleNamespace(input_tokens=10, output_tokens=20, cache_read_input_tokens=0, cache_creation_input_tokens=5)
SERVICES_AI = Path(__file__).resolve().parent.parent / "services" / "ai"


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
    from config import get_settings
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
    monkeypatch.delenv("MODELE_REDACTION", raising=False)
    monkeypatch.setattr(get_settings(), "MEMOIRE_MODELE", "", raising=False)
    return cap


class _RegleSansDtu:
    def consigne(self) -> str:
        return ""

    def garde_texte(self, texte):
        return texte, []


def _contexte_memoire() -> dict:
    org = SimpleNamespace(
        id="org", name="ENTREPRISE TEST", siret="12345678901234", address=None, historique=None, activites=None,
        organigramme=None, moyens_informatiques=None, vehicules=None, materiel=None, fournisseurs=None)
    return dict(
        organization=org, memoire_config=None, project_name="Projet Test", maitre_ouvrage="MOA Test",
        selected_lot_name="Lot 02 - Étanchéité - Couverture",
        all_docs=[SimpleNamespace(type="cctp", file_name="cctp.pdf", related_lots=["all"], extracted_text="Texte CCTP étanchéité.")],
        compliance_items=[], references=[], variables={}, criteres_jugement=[], reference_template_text=None,
        project_id=None, raison_sociale="ENTREPRISE TEST")


def _memoire(capture):
    from services.ai.memoire_generator import MemoireGenerator
    capture.texte = json.dumps(dict.fromkeys(("preambule", "historique", "dechets", "delai"), "Texte de test."))    # une clé par partie
    return asyncio.run(MemoireGenerator().generate(**_contexte_memoire()))


def _refaire(capture):
    from services.ai.memoire_generator import MemoireGenerator
    capture.texte = json.dumps({"partie_b": {"dechets": "Texte refait."}})
    asyncio.run(MemoireGenerator().refaire_section({}, "partie_b", "dechets", **_contexte_memoire()))


def _reecrire(capture):
    from services.ai.passage_rewriter import rewrite_passage
    capture.texte = "Passage réécrit."
    asyncio.run(rewrite_passage("Un passage court.", "reformuler", None, _RegleSansDtu()))


def _c1(capture):
    from services.ai.fonctions_c import proposer_paragraphe
    capture.texte = "Nous trions les déchets de chantier dès leur production, par benne dédiée."
    asyncio.run(proposer_paragraphe("Message inventé.", _RegleSansDtu()))


def _c2(capture):
    from services.ai.fonctions_c import reecrire_trois
    capture.texte = json.dumps({"propositions": ["Première.", "Deuxième.", "Troisième."]})
    asyncio.run(reecrire_trois("Un passage court.", "reformuler", None, _RegleSansDtu()))


APPELS = {"memoire": _memoire, "refaire": _refaire, "reecriture": _reecrire, "c1": _c1, "c2": _c2}


def _tous(capture):
    return capture.create + capture.stream


@pytest.mark.parametrize("nom", list(APPELS))
def test_modele_redaction_sonnet_46_ni_temperature_ni_reflexion(nom, capture, monkeypatch):
    monkeypatch.setenv("MODELE_REDACTION", SONNET_46)
    APPELS[nom](capture)
    envois = _tous(capture)
    assert envois, nom
    assert len(envois) == (4 if nom == "memoire" else 1)
    for kw in envois:
        assert kw["model"] == SONNET_46
        assert "temperature" not in kw and "extra_body" not in kw and "thinking" not in kw


@pytest.mark.parametrize("nom", list(APPELS))
def test_modele_redaction_haiku_55_la_reflexion_se_dose(nom, capture, monkeypatch):
    """Moins de réflexion pour les textes courts : quelqu'un attend devant l'écran."""
    monkeypatch.setenv("MODELE_REDACTION", HAIKU_55)
    APPELS[nom](capture)
    envois = _tous(capture)
    assert len(envois) == (4 if nom == "memoire" else 1)
    for kw in envois:
        assert kw["model"] == HAIKU_55
        assert "temperature" not in kw
        assert kw["extra_body"] == {"output_config": {"effort": "medium" if nom in ("memoire", "refaire") else "low"}}


@pytest.mark.parametrize("nom", list(APPELS))
def test_modele_redaction_l_emporte_sur_l_ancien_nom(nom, capture, monkeypatch):
    from config import get_settings
    monkeypatch.setattr(get_settings(), "MEMOIRE_MODELE", SONNET_46, raising=False)
    monkeypatch.setenv("MODELE_REDACTION", HAIKU_55)
    APPELS[nom](capture)
    assert {kw["model"] for kw in _tous(capture)} == {HAIKU_55}


@pytest.mark.parametrize("nom", list(APPELS))
def test_ancien_nom_seul_fonctionne_encore(nom, capture, monkeypatch):
    from config import get_settings
    monkeypatch.setattr(get_settings(), "MEMOIRE_MODELE", SONNET_46, raising=False)
    APPELS[nom](capture)
    assert {kw["model"] for kw in _tous(capture)} == {SONNET_46}


def test_estimation_du_refaire_et_reecriture_suivent_le_role(monkeypatch):
    from services.ai.memoire_generator import modele_du_segment
    from services.ai.passage_rewriter import modele_de_reecriture
    monkeypatch.setenv("MODELE_REDACTION", HAIKU_55)
    assert modele_du_segment("partie_c") == HAIKU_55
    assert modele_de_reecriture() == HAIKU_55


@pytest.mark.parametrize("nom", list(APPELS))
def test_la_ligne_de_jetons_porte_le_modele_reellement_utilise(nom, capture, monkeypatch):
    from services import jetons
    monkeypatch.setenv("MODELE_REDACTION", HAIKU_55)
    with jetons.collecter() as lignes:
        APPELS[nom](capture)
    assert lignes and {modele for modele, _usage in lignes} == {HAIKU_55}


def test_le_meta_de_generation_porte_le_modele_du_role(capture, monkeypatch):
    monkeypatch.setenv("MODELE_REDACTION", SONNET_46)
    meta = _memoire(capture)["_generation_meta"]
    assert set(meta["models"].values()) == {SONNET_46}
    assert {s["model"] for s in meta["segments"]} == {SONNET_46}


# ── Porte fermée (partielle) : plus aucun nom de version dans les fichiers de rédaction ────────────────────────────

@pytest.mark.parametrize("fichier", ["memoire_generator.py", "passage_rewriter.py"])
def test_aucun_nom_de_version_sonnet_ou_haiku_dans_la_redaction(fichier):
    source = (SERVICES_AI / fichier).read_text(encoding="utf-8")
    assert "claude-sonnet" not in source and "claude-haiku" not in source


def test_fonctions_c_sans_sonnet_en_dur():
    assert "claude-sonnet" not in (SERVICES_AI / "fonctions_c.py").read_text(encoding="utf-8")


# ── Commit suivant : plus de repli vers Opus ────────────────────────────────────────────────────────────────────────

def test_memoire_generator_sans_opus_ni_repli_model():
    from services.ai import memoire_generator
    source = (SERVICES_AI / "memoire_generator.py").read_text(encoding="utf-8")
    assert "opus" not in source.lower()
    assert not hasattr(memoire_generator.MemoireGenerator, "MODEL")
    assert not hasattr(memoire_generator, "_MEMOIRE_MODEL_OPUS")


def test_le_modele_d_un_segment_inconnu_est_celui_du_role_de_redaction(monkeypatch):
    from services.ai.memoire_generator import modele_du_segment
    monkeypatch.setenv("MODELE_REDACTION", SONNET_46)
    assert modele_du_segment("segment_qui_n_existe_pas") == SONNET_46
