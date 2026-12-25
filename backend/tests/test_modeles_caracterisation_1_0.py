"""Tranche 1-0 — caractérisation : ce que CHAQUE site d'appel envoie au fournisseur d'IA, tel quel, aujourd'hui.

Ce test est VERT sur le code d'avant la couche unique de choix du modèle et ne doit jamais rougir pendant les tranches
suivantes : il prouve « aucun changement de comportement ». Il observe seulement les arguments reçus par le client
(la classe `anthropic.Anthropic` est remplacée ; `httpx.post` l'est pour Voyage) et écrit les identifiants EN CLAIR,
sans référence aux constantes internes qui vont disparaître. Aucun appel réel, aucune base nécessaire (sauf la route du
point 12, qui lit le registre `couts_ia`).

Pour chaque appel, on fige : le modèle exact, la présence ou l'ABSENCE de `temperature` (et sa valeur), la réflexion
(`thinking`) et la FAÇON dont elle est transmise (ici : `extra_body={"thinking": {"type": "between_tools"}}`, jamais en
argument direct), `max_tokens`, et l'ENSEMBLE exact des arguments nommés.
"""
import asyncio
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

SONNET_46 = "claude-sonnet-4-6"
SONNET_55 = "claude-sonnet-5-5"
HAIKU = "claude-haiku-4-5-20251001"
REFLEXION_55 = {"extra_body": {"thinking": {"type": "between_tools"}}}

USAGE = SimpleNamespace(input_tokens=10, output_tokens=20, cache_read_input_tokens=0, cache_creation_input_tokens=5)


# ── Le faux fournisseur : la classe `anthropic.Anthropic` est remplacée ─────────────────────────────────────────────

class _FauxFlux:
    def __init__(self, texte: str):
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
    """Les arguments nommés reçus par `messages.create` et `messages.stream`, dans l'ordre des appels."""

    def __init__(self):
        self.create: list[dict] = []
        self.stream: list[dict] = []
        self.texte = "{}"

    @property
    def tous(self) -> list[dict]:
        return self.create + self.stream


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
    return cap


@pytest.fixture
def memoire_modele(monkeypatch):
    """Règle `MEMOIRE_MODELE` (réglage mis en cache : on pose l'attribut de l'objet de réglages)."""
    from config import get_settings

    def _regler(valeur: str):
        monkeypatch.setattr(get_settings(), "MEMOIRE_MODELE", valeur, raising=False)
    _regler("")
    return _regler


def _sans_reflexion(kw: dict) -> None:
    assert "thinking" not in kw and "extra_body" not in kw


def _reflexion_coupee_55(kw: dict) -> None:
    """Sonnet 5.x : réflexion coupée par `between_tools`, transmise par `extra_body` (jamais en argument direct)."""
    assert "thinking" not in kw
    assert kw["extra_body"] == REFLEXION_55["extra_body"]


# ── 1. Analyse du DCE — claude-sonnet-4-6, temperature 0, 16384, flux ───────────────────────────────────────────────

DCE_JSON = json.dumps({"requirements": [], "criteres_jugement": [], "infos_marche": {}})
CLES_DCE = {"model", "max_tokens", "temperature", "system", "messages"}


def _verifier_analyse(kw: dict) -> None:
    assert set(kw) == CLES_DCE
    assert kw["model"] == SONNET_46
    assert kw["temperature"] == 0
    assert kw["max_tokens"] == 16384
    _sans_reflexion(kw)


def test_analyse_passe_1_sonnet_46_temperature_0(capture):
    from services.ai.dce_analyzer import DCEAnalyzer
    capture.texte = DCE_JSON
    DCEAnalyzer()._run_pass_chunked("Texte administratif inventé.", "Système inventé.", "passe1-admin")
    assert capture.create == [] and len(capture.stream) == 1
    _verifier_analyse(capture.stream[0])


def test_analyse_passe_2_commune_avec_suffixe_meme_modele(capture):
    from services.ai.dce_analyzer import DCEAnalyzer
    capture.texte = DCE_JSON
    DCEAnalyzer()._run_pass_chunked(
        "Texte technique commun inventé.", "Système inventé.", "passe2-lot1-commun",
        "", None, "EN-TETE-DU-LOT-INVENTE", "Analyse", entete_apres=True)
    assert capture.create == [] and len(capture.stream) == 1
    _verifier_analyse(capture.stream[0])
    assert "EN-TETE-DU-LOT-INVENTE" in json.dumps(capture.stream[0]["messages"])


def test_analyse_passe_2_lot_meme_modele(capture):
    from services.ai.dce_analyzer import DCEAnalyzer
    capture.texte = DCE_JSON
    DCEAnalyzer()._run_pass_chunked(
        "Texte technique du lot inventé.", "Système inventé.", "passe2-lot1",
        "", None, "EN-TETE-DU-LOT-INVENTE", "Analyse")
    assert capture.create == [] and len(capture.stream) == 1
    _verifier_analyse(capture.stream[0])


def test_analyse_en_deux_passes_par_la_porte_publique(capture):
    from services.ai.dce_analyzer import DCEAnalyzer
    capture.texte = DCE_JSON
    asyncio.run(DCEAnalyzer().extract_full_analysis_multi_pass("Pièces administratives.", "Pièces techniques."))
    assert len(capture.stream) == 2 and capture.create == []
    for kw in capture.stream:
        _verifier_analyse(kw)


# ── 2. Filet des lots — claude-sonnet-4-6, pas de temperature, 2000, appel simple ───────────────────────────────────

def test_filet_des_lots_sonnet_46_sans_temperature(capture):
    from services.ai.lot_fallback import run_fallback_if_needed
    capture.texte = "[]"
    _lots, appele = run_fallback_if_needed(
        {"RC.pdf": "Allotissement : le marché est alloti.\nLot 1 — Gros œuvre\nLot 2 — Couverture"}, [], announced=None)
    assert appele is True
    assert capture.stream == [] and len(capture.create) == 1
    kw = capture.create[0]
    assert set(kw) == {"model", "max_tokens", "system", "messages"}
    assert kw["model"] == SONNET_46
    assert kw["max_tokens"] == 2000
    assert "temperature" not in kw
    _sans_reflexion(kw)


# ── 3. Import d'un mémoire — claude-sonnet-4-6, temperature 0, 4000, flux ───────────────────────────────────────────

def test_import_memoire_sonnet_46_temperature_0(capture):
    from services.ai.memoire_importer import MemoireImporter
    capture.texte = json.dumps({"presentation": "x"})
    asyncio.run(MemoireImporter().extract("Mémoire technique inventé. " * 20))
    assert capture.create == [] and len(capture.stream) == 1
    kw = capture.stream[0]
    assert set(kw) == {"model", "max_tokens", "temperature", "system", "messages"}
    assert kw["model"] == SONNET_46
    assert kw["temperature"] == 0
    assert kw["max_tokens"] == 4000
    _sans_reflexion(kw)


# ── 4. Génération du mémoire — 4 parties, 32000, jamais de temperature ──────────────────────────────────────────────

def _faux_organisation():
    return SimpleNamespace(
        id="org", name="ENTREPRISE TEST", siret="12345678901234", address=None,
        historique=None, activites=None, organigramme=None,
        moyens_informatiques=None, vehicules=None, materiel=None, fournisseurs=None)


def _contexte_memoire() -> dict:
    return dict(
        organization=_faux_organisation(), memoire_config=None, project_name="Projet Test", maitre_ouvrage="MOA Test",
        selected_lot_name="Lot 02 - Étanchéité - Couverture",
        all_docs=[SimpleNamespace(type="cctp", file_name="cctp.pdf", extracted_text="Texte CCTP étanchéité.")],
        compliance_items=[], references=[], variables={}, criteres_jugement=[], reference_template_text=None,
        project_id=None, raison_sociale="ENTREPRISE TEST")


def _generer(capture):
    from services.ai.memoire_generator import MemoireGenerator
    capture.texte = json.dumps(dict.fromkeys(("preambule", "historique", "dechets", "delai"), "Texte de test."))    # une clé par partie
    return asyncio.run(MemoireGenerator().generate(**_contexte_memoire()))


CLES_MEMOIRE = {"model", "max_tokens", "system", "messages"}


def test_memoire_defaut_sonnet_55_reflexion_between_tools(capture, memoire_modele):
    _generer(capture)
    assert capture.create == [] and len(capture.stream) == 4        # preambule, partie_a, partie_b, partie_c
    for kw in capture.stream:
        assert set(kw) == CLES_MEMOIRE | {"extra_body"}
        assert kw["model"] == SONNET_55
        assert kw["max_tokens"] == 32000
        assert "temperature" not in kw
        _reflexion_coupee_55(kw)


def test_memoire_force_sonnet_46_aucune_reflexion_envoyee(capture, memoire_modele):
    memoire_modele(SONNET_46)
    _generer(capture)
    assert len(capture.stream) == 4
    for kw in capture.stream:
        assert set(kw) == CLES_MEMOIRE
        assert kw["model"] == SONNET_46
        assert kw["max_tokens"] == 32000
        assert "temperature" not in kw
        _sans_reflexion(kw)


def _refaire(capture):
    from services.ai.memoire_generator import MemoireGenerator
    capture.texte = json.dumps({"partie_b": {"dechets": "Texte refait."}})
    texte, _meta = asyncio.run(MemoireGenerator().refaire_section("partie_b", "dechets", **_contexte_memoire()))
    assert texte == "Texte refait."


def test_refaire_cette_partie_defaut_sonnet_55(capture, memoire_modele):
    _refaire(capture)
    assert capture.create == [] and len(capture.stream) == 1
    kw = capture.stream[0]
    assert set(kw) == CLES_MEMOIRE | {"extra_body"}
    assert kw["model"] == SONNET_55 and kw["max_tokens"] == 32000 and "temperature" not in kw
    _reflexion_coupee_55(kw)


def test_refaire_cette_partie_force_sonnet_46(capture, memoire_modele):
    memoire_modele(SONNET_46)
    _refaire(capture)
    kw = capture.stream[0]
    assert set(kw) == CLES_MEMOIRE
    assert kw["model"] == SONNET_46 and kw["max_tokens"] == 32000 and "temperature" not in kw
    _sans_reflexion(kw)


# ── 5. Réécriture d'un passage — le modèle de la rédaction, pas de temperature ──────────────────────────────────────

class _RegleSansDtu:
    """Une règle DTU qui ne retire rien (même interface que la vraie)."""
    def consigne(self) -> str:
        return ""

    def garde_texte(self, texte):
        return texte, []


def _reecrire(capture, passage="Un passage court du mémoire."):
    from services.ai.passage_rewriter import rewrite_passage
    capture.texte = "Passage réécrit."
    return asyncio.run(rewrite_passage(passage, "reformuler", None, _RegleSansDtu()))


def test_reecriture_defaut_sonnet_55_reflexion_between_tools(capture, memoire_modele):
    assert _reecrire(capture) == "Passage réécrit."
    assert capture.stream == [] and len(capture.create) == 1
    kw = capture.create[0]
    assert set(kw) == {"model", "max_tokens", "system", "messages", "extra_body"}
    assert kw["model"] == SONNET_55
    assert kw["max_tokens"] == 1024                      # max(1024, min(2 × longueur, 8000)) : plancher
    assert "temperature" not in kw
    _reflexion_coupee_55(kw)


def test_reecriture_max_tokens_suit_la_longueur_du_passage(capture, memoire_modele):
    _reecrire(capture, "x" * 3000)
    _reecrire(capture, "x" * 6000)
    assert [kw["max_tokens"] for kw in capture.create] == [6000, 8000]


def test_reecriture_suit_memoire_modele_46_sans_reflexion(capture, memoire_modele):
    memoire_modele(SONNET_46)
    _reecrire(capture)
    kw = capture.create[0]
    assert set(kw) == {"model", "max_tokens", "system", "messages"}
    assert kw["model"] == SONNET_46 and "temperature" not in kw
    _sans_reflexion(kw)


# ── 6. Fonctions C1 à C4 ─────────────────────────────────────────────────────────────────────────────────────────────

PARAGRAPHE = "Nous trions les déchets de chantier dès leur production, par benne dédiée, avec un registre d'évacuation."


def _c1(capture):
    from services.ai.fonctions_c import proposer_paragraphe
    capture.texte = PARAGRAPHE
    return asyncio.run(proposer_paragraphe("Message inventé.", _RegleSansDtu()))


def _c2(capture):
    from services.ai.fonctions_c import reecrire_trois
    capture.texte = json.dumps({"propositions": ["Première version.", "Deuxième version.", "Troisième version."]})
    return asyncio.run(reecrire_trois("Un passage court du mémoire.", "reformuler", None, _RegleSansDtu()))


def test_c1_proposer_paragraphe_sonnet_55_par_defaut(capture, memoire_modele):
    assert _c1(capture) == PARAGRAPHE
    assert capture.stream == [] and len(capture.create) == 1
    kw = capture.create[0]
    assert set(kw) == {"model", "max_tokens", "system", "messages", "extra_body"}
    assert kw["model"] == SONNET_55 and kw["max_tokens"] == 700 and "temperature" not in kw
    _reflexion_coupee_55(kw)


def test_c1_suit_memoire_modele(capture, memoire_modele):
    memoire_modele(SONNET_46)
    _c1(capture)
    kw = capture.create[0]
    assert set(kw) == {"model", "max_tokens", "system", "messages"}
    assert kw["model"] == SONNET_46 and kw["max_tokens"] == 700 and "temperature" not in kw
    _sans_reflexion(kw)


def test_c2_reecrire_trois_sonnet_55_par_defaut(capture, memoire_modele):
    assert len(_c2(capture)) == 3
    assert capture.stream == [] and len(capture.create) == 1
    kw = capture.create[0]
    assert set(kw) == {"model", "max_tokens", "system", "messages", "extra_body"}
    assert kw["model"] == SONNET_55 and kw["max_tokens"] == 1500 and "temperature" not in kw
    _reflexion_coupee_55(kw)


def test_c2_suit_memoire_modele(capture, memoire_modele):
    memoire_modele(SONNET_46)
    _c2(capture)
    kw = capture.create[0]
    assert set(kw) == {"model", "max_tokens", "system", "messages"}
    assert kw["model"] == SONNET_46 and kw["max_tokens"] == 1500 and "temperature" not in kw
    _sans_reflexion(kw)


def test_c3_proposer_fiches_haiku_sans_temperature_ni_reflexion(capture, memoire_modele):
    from services.ai.fonctions_c import proposer_fiches
    capture.texte = json.dumps({"fiches": [{"cle": "a", "texte": "Un texte court."}]})
    fiches = asyncio.run(proposer_fiches([{"cle": "a", "titre": "Titre inventé"}], "Profil inventé."))
    assert fiches == {"a": "Un texte court."}
    assert capture.stream == [] and len(capture.create) == 1
    kw = capture.create[0]
    assert set(kw) == {"model", "max_tokens", "system", "messages"}
    assert kw["model"] == HAIKU and kw["max_tokens"] == 2500 and "temperature" not in kw
    _sans_reflexion(kw)


def test_c3_ne_suit_pas_memoire_modele(capture, memoire_modele):
    from services.ai.fonctions_c import proposer_fiches
    memoire_modele(SONNET_46)
    capture.texte = json.dumps({"fiches": []})
    asyncio.run(proposer_fiches([{"cle": "a", "titre": "Titre inventé"}], "Profil inventé."))
    assert capture.create[0]["model"] == HAIKU


def test_c4_lire_style_haiku_sans_temperature_ni_reflexion(capture, memoire_modele):
    from services.ai.fonctions_c import lire_style
    capture.texte = json.dumps({
        "ton": "Sobre.", "personne": "Première personne du pluriel.", "longueur_phrases": "Courtes.",
        "structure": "Titres puis paragraphes.", "vocabulaire": ["chantier", "ouvrage", "réception"], "exemples": []})
    style = asyncio.run(lire_style("Nous réalisons le chantier avec soin. " * 40))
    assert style["ton"] == "Sobre."
    assert capture.stream == [] and len(capture.create) == 1
    kw = capture.create[0]
    assert set(kw) == {"model", "max_tokens", "system", "messages"}
    assert kw["model"] == HAIKU and kw["max_tokens"] == 900 and "temperature" not in kw
    _sans_reflexion(kw)


# ── 7 à 10. Les appels Haiku ─────────────────────────────────────────────────────────────────────────────────────────

def _verifier_haiku(kw: dict, max_tokens: int, cles=("model", "max_tokens", "system", "messages")) -> None:
    assert set(kw) == set(cles)
    assert kw["model"] == HAIKU
    assert kw["max_tokens"] == max_tokens
    assert "temperature" not in kw
    _sans_reflexion(kw)


def test_reformulation_du_profil_haiku_1500(capture):
    from services.ai.profile_structurer import structure_profile_text
    capture.texte = json.dumps({"materiel": "3 camions benne"})
    asyncio.run(structure_profile_text("On a 3 camions benne. " * 20))
    assert capture.stream == [] and len(capture.create) == 1
    _verifier_haiku(capture.create[0], 1500)


def _charger_copie_du_module(nom_module: str):
    """Une copie NEUVE du fichier d'un module (sa fonction d'appel n'est pas neutralisée par le conftest)."""
    original = importlib.import_module(nom_module)
    spec = importlib.util.spec_from_file_location(f"{nom_module}__copie_1_0", Path(original.__file__))
    copie = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(copie)
    return copie


def test_depots_haiku_3000(capture):
    # Le conftest remplace `_call_haiku` du module d'origine par un refus : on exécute une copie neuve du fichier.
    copie = _charger_copie_du_module("services.ai.depot_extracteur")
    capture.texte = json.dumps({"certificats": []})
    copie.extraire("certificat", "Texte de certificat inventé.")
    assert capture.stream == [] and len(capture.create) == 1
    _verifier_haiku(capture.create[0], 3000)


def test_questions_haiku_2500(capture):
    from services.points_eclaircir import interroger
    capture.texte = json.dumps({"points": []})
    interroger("Pièce inventée.")
    assert capture.stream == [] and len(capture.create) == 1
    _verifier_haiku(capture.create[0], 2500)


def test_pre_vol_haiku_1_jeton(capture):
    # Le conftest remplace `_ping` par un no-op : on exécute une copie neuve du module (cache vide, ping réel simulé).
    copie = _charger_copie_du_module("services.ai.api_preflight")
    copie.ensure_ai_service_available()
    assert capture.stream == [] and len(capture.create) == 1
    _verifier_haiku(capture.create[0], 1, cles=("model", "max_tokens", "messages"))
    assert capture.create[0]["messages"] == [{"role": "user", "content": "ping"}]


# ── 11. Le corpus (RAG) ──────────────────────────────────────────────────────────────────────────────────────────────

def test_contextualisation_du_corpus_haiku_4000(capture):
    from services.rag.contextualizer import contextualize_articles
    capture.texte = json.dumps({"L2111-1": "Contexte inventé."})
    contextes = contextualize_articles([{"ref": "L2111-1", "hierarchie": "Partie 2", "texte": "Texte d'article inventé."}])
    assert contextes == {"L2111-1": "Contexte inventé."}
    assert capture.stream == [] and len(capture.create) == 1
    _verifier_haiku(capture.create[0], 4000)


@pytest.fixture
def faux_voyage(monkeypatch):
    """`httpx.post` remplacé : on garde les charges envoyées à Voyage (embeddings et rerank)."""
    import httpx
    from config import get_settings
    monkeypatch.setattr(get_settings(), "VOYAGE_API_KEY", "cle-inventee", raising=False)
    envois: list[dict] = []

    def faux_post(url, json=None, headers=None, timeout=None, **kw):
        envois.append({"url": url, "json": json})
        if "rerank" in url:
            donnees = [{"index": 0, "relevance_score": 0.9}]
        else:
            donnees = [{"data": [{"embedding": [0.1, 0.2]} for _ in json["inputs"][0]]}]
        return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: {"data": donnees})

    monkeypatch.setattr(httpx, "post", faux_post)
    return envois


def test_embeddings_du_corpus_voyage_context_3(faux_voyage):
    from services.rag.embedder import embed_chunks
    embed_chunks(["Un article inventé."])
    assert len(faux_voyage) == 1
    assert faux_voyage[0]["url"] == "https://api.voyageai.com/v1/contextualizedembeddings"
    assert faux_voyage[0]["json"]["model"] == "voyage-context-3"
    assert faux_voyage[0]["json"]["input_type"] == "document"
    assert faux_voyage[0]["json"]["output_dimension"] == 1024


def test_rerank_du_corpus_voyage_rerank_25(faux_voyage):
    from services.rag.retriever import _rerank   # fragile : nom privé (voir le rapport) ; seul point d'entrée du rerank
    ordre, scores = _rerank("question inventée", ["document un", "document deux"], top_k=1)
    assert (ordre, scores) == ([0], [0.9])
    assert len(faux_voyage) == 1
    assert faux_voyage[0]["url"] == "https://api.voyageai.com/v1/rerank"
    assert faux_voyage[0]["json"]["model"] == "rerank-2.5"
    assert faux_voyage[0]["json"]["top_k"] == 1


# ── 12. La ligne de coût de la reformulation (route) ────────────────────────────────────────────────────────────────

def test_route_reformulation_inscrit_la_ligne_de_cout_haiku(client, capture, db_session, test_org):
    from models.depot_entreprise import CoutIA
    capture.texte = json.dumps({"materiel": "3 camions benne"})
    rep = client.post("/api/memoire-config/structure-text", json={"text": "On a 3 camions benne. " * 20})
    assert rep.status_code == 200
    assert len(capture.create) == 1 and capture.create[0]["model"] == HAIKU
    ligne = db_session.query(CoutIA).filter(CoutIA.usage == "structure_texte").one()
    assert ligne.organization_id == test_org.id
    assert ligne.modele == "claude-haiku-4-5-20251001"


# ── 13. Les tarifs d'aujourd'hui ─────────────────────────────────────────────────────────────────────────────────────

USAGE_TARIF = {"input_tokens": 1000, "output_tokens": 2000, "cache_read_input_tokens": 3000,
               "cache_creation_input_tokens": 4000}


def test_tarif_sonnet_46_en_dollars():
    from services.couts_ia import calculer
    # (1000 × 3 + 2000 × 15 + 3000 × 3 × 0,10 + 4000 × 3 × 1,25) / 1 000 000
    assert calculer(SONNET_46, USAGE_TARIF)[0] == pytest.approx(0.0489, abs=1e-9)


def test_tarif_haiku_45_en_dollars():
    from services.couts_ia import calculer
    # (1000 × 1 + 2000 × 5 + 3000 × 1 × 0,10 + 4000 × 1 × 1,25) / 1 000 000
    assert calculer(HAIKU, USAGE_TARIF)[0] == pytest.approx(0.0163, abs=1e-9)


def test_tarif_sonnet_55_entree_sortie_ecriture_de_cache_sans_la_lecture():
    from services.couts_ia import calculer
    # La lecture de cache n'est PAS figée (son multiplicateur sera corrigé plus tard) : usage sans lecture.
    usage = {"input_tokens": 1000, "output_tokens": 2000, "cache_creation_input_tokens": 4000}
    # (1000 × 2 + 2000 × 10 + 4000 × 2 × 1,25) / 1 000 000
    assert calculer(SONNET_55, usage)[0] == pytest.approx(0.032, abs=1e-9)
    # entrée seule, sortie seule, écriture de cache seule : 2 $, 10 $ et 2,5 $ par million de jetons
    assert calculer(SONNET_55, {"input_tokens": 1_000_000})[0] == pytest.approx(2.0)
    assert calculer(SONNET_55, {"output_tokens": 1_000_000})[0] == pytest.approx(10.0)
    assert calculer(SONNET_55, {"cache_creation_input_tokens": 1_000_000})[0] == pytest.approx(2.5)
