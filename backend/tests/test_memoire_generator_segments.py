"""Tests (0 API) du découpage par partie de MemoireGenerator.

Mocke le client Anthropic (aucun appel réseau). Vérifie :
- 4 appels séquentiels (preambule, partie_a, partie_b, partie_c),
- `temperature` JAMAIS transmis (refusée par les modèles récents),
- `max_tokens` assez grand pour une partie longue (32000),
- assemblage au contrat de sortie {preambule, partie_a, partie_b, partie_c},
- récupération GRACIEUSE : une sous-section manquante → placeholder + warning,
  jamais de ValueError qui jetterait tout le mémoire.
"""

import json
from types import SimpleNamespace

import pytest

from services.ai import modeles
from services.ai.memoire_generator import MemoireGenerator
from services.structure_memoire import A_REGENERER, MODELE
from tests.capture_memoire import corps_reponse, segment_de

_SEGMENTS = ("preambule", *MODELE)


def _modele_redaction() -> str:
    """Le modèle du rôle de rédaction : le même pour les 4 segments (ancienne table `_MEMOIRE_SEGMENT_MODELS`)."""
    return modeles.modele_pour("MODELE_REDACTION")


class _FakeStream:
    def __init__(self, text: str, stop_reason: str = "end_turn"):
        self._text = text
        self._stop = stop_reason

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    @property
    def text_stream(self):
        yield self._text

    def get_final_message(self):
        usage = SimpleNamespace(
            input_tokens=10, output_tokens=20,
            cache_read_input_tokens=0, cache_creation_input_tokens=5,
        )
        return SimpleNamespace(stop_reason=self._stop, usage=usage)


def _make_org():
    return SimpleNamespace(
        id="org", name="ENTREPRISE TEST", siret="12345678901234", address=None,
        historique=None, activites=None, organigramme=None,
        moyens_informatiques=None, vehicules=None, materiel=None, fournisseurs=None,
    )


def _build_side_effect(*, drop_delai: bool = False):
    """Retourne une réponse JSON canonique selon les parties demandées (`corps_reponse`).

    Si drop_delai=True, la réponse omet « partie_c.delai » ET renvoie
    stop_reason=max_tokens → simule une troncature partielle (test gracieux).
    """
    calls = {"kwargs": []}

    def side_effect(**kwargs):
        calls["kwargs"].append(kwargs)
        corps = json.loads(corps_reponse(kwargs["messages"][0]["content"][-1]["text"]))
        coupee = drop_delai and corps.pop("partie_c.delai", None)
        return _FakeStream(json.dumps(corps), stop_reason="max_tokens" if coupee else "end_turn")

    return side_effect, calls


async def _run(gen, *pieces, **plus):
    return await gen.generate(
        organization=_make_org(),
        memoire_config=None,
        project_name="Projet Test",
        maitre_ouvrage="MOA Test",
        selected_lot_name="Lot 02 - Étanchéité - Couverture",
        all_docs=[SimpleNamespace(type="cctp", file_name="cctp.pdf", related_lots=["all"], extracted_text="Texte CCTP étanchéité."), *pieces],
        compliance_items=[],
        references=[],
        variables={},
        criteres_jugement=[],
        reference_template_text=None,
        project_id=None,
        raison_sociale="ENTREPRISE TEST",   # la raison sociale arrive du routeur (règle de lecture unique)
        **plus,
    )


@pytest.mark.asyncio
async def test_four_calls_no_temperature_full_assembly(monkeypatch):
    gen = MemoireGenerator()
    side_effect, calls = _build_side_effect()
    monkeypatch.setattr(gen.client.messages, "stream", side_effect)

    result = await _run(gen)

    # 4 appels = une partie chacun
    assert len(calls["kwargs"]) == 4
    # temperature JAMAIS transmis ; la place d'une partie longue
    for kw in calls["kwargs"]:
        assert "temperature" not in kw
        assert kw["max_tokens"] >= 32000
    # contrat de sortie préservé
    assert set(["preambule", "partie_a", "partie_b", "partie_c"]).issubset(result.keys())
    assert result["preambule"] == "Preambule de test."
    # 25 sous-sections complètes, aucune manquante
    assert len(result["partie_a"]) == 11
    assert len(result["partie_b"]) == 7
    assert len(result["partie_c"]) == 7
    assert result["_generation_meta"]["warnings"] == []
    # aucun placeholder
    flat = json.dumps(result, ensure_ascii=False)
    assert "À RÉGÉNÉRER" not in flat


@pytest.mark.asyncio
async def test_les_unites_s_ecrivent_pareil_dans_toutes_les_parties(monkeypatch):
    """Écrites en même temps, sans se lire, l'une disait « 120 m2 » et l'autre « 120 m² »."""
    gen = MemoireGenerator()

    def cote(**kwargs):
        corps = json.loads(corps_reponse(kwargs["messages"][0]["content"][-1]["text"]))
        return _FakeStream(json.dumps({cle: "Dalle de 120 m2, briques 20x50." for cle in corps}))
    monkeypatch.setattr(gen.client.messages, "stream", cote)
    redige = await _run(gen)
    textes = [redige["preambule"], *(t for partie in "abc" for t in redige[f"partie_{partie}"].values())]
    assert len(textes) == 26 and set(textes) == {"Dalle de 120 m², briques 20 × 50."}


@pytest.mark.asyncio
async def test_un_intertitre_au_bout_d_une_phrase_prend_sa_ligne(monkeypatch):
    """« … est vérifiée. ### Eau potable » s'imprimait avec ses dièses dans le document remis."""
    gen = MemoireGenerator()

    def colle(**kwargs):
        corps = json.loads(corps_reponse(kwargs["messages"][0]["content"][-1]["text"]))
        return _FakeStream(json.dumps({cle: "La nature du déchet est vérifiée. ### Eau potable\n\nUn compteur." for cle in corps}))
    monkeypatch.setattr(gen.client.messages, "stream", colle)
    redige = await _run(gen)
    assert set(redige["partie_a"].values()) == {"La nature du déchet est vérifiée.\n\n### Eau potable\n\nUn compteur."}


@pytest.mark.asyncio
async def test_caching_preserved_dynamic_block_cached(monkeypatch):
    gen = MemoireGenerator()
    side_effect, calls = _build_side_effect()
    monkeypatch.setattr(gen.client.messages, "stream", side_effect)

    await _run(gen)

    # Sur chaque appel : org + bloc DCE dynamique cachés, consigne segment NON cachée
    for kw in calls["kwargs"]:
        content = kw["messages"][0]["content"]
        assert content[0].get("cache_control") == {"type": "ephemeral"}  # org
        assert content[1].get("cache_control") == {"type": "ephemeral"}  # dynamic DCE
        assert "cache_control" not in content[-1]                         # consigne segment


@pytest.mark.asyncio
async def test_un_accord_cadre_ne_se_raconte_pas_comme_un_chantier(monkeypatch):
    """La forme du marché est dans le bloc commun à tous les appels ; un marché ordinaire n'en dit rien."""
    rc = SimpleNamespace(type="rc", file_name="RC.pdf", related_lots=["all"], extracted_text="L'accord-cadre à bons de commande est conclu pour une durée de 2 ans.")
    for pieces, dite in (([rc], True), ([], False)):
        gen = MemoireGenerator()
        side_effect, calls = _build_side_effect()
        monkeypatch.setattr(gen.client.messages, "stream", side_effect)
        await _run(gen, *pieces)
        communs = {kw["messages"][0]["content"][1]["text"] for kw in calls["kwargs"]}
        assert len(communs) == 1 and ("TYPE DE LOT : Lot 02 - Étanchéité - Couverture\n\nFORME DU MARCHÉ : accord-cadre à bons de commande, 2 ans. "
                                      in communs.pop()) is dite


@pytest.mark.asyncio
async def test_la_redaction_ne_connait_que_les_tranches_de_son_lot(monkeypatch):
    rc = SimpleNamespace(type="rc", file_name="RC.pdf", related_lots=["all"],
                         extracted_text="Tranche optionnelle 1 : lots 2 et 5\nTranche optionnelle 2 : lot 5\nTranche optionnelle 3 : lot 2")
    gen = MemoireGenerator()
    side_effect, calls = _build_side_effect()
    monkeypatch.setattr(gen.client.messages, "stream", side_effect)
    await _run(gen, rc, selected_lot="lot2")
    assert all("une tranche ferme et 2 tranches optionnelles" in kw["messages"][0]["content"][1]["text"] for kw in calls["kwargs"])


@pytest.mark.asyncio
async def test_model_per_segment_and_cache_grouping(monkeypatch):
    """Chaque segment utilise le modèle du mapping centralisé. Le mapping étant
    configurable, on vérifie la cohérence (modèle appliqué = modèle mappé) et le
    regroupement cache : les segments d'un même modèle doivent être consécutifs
    (≤1 changement de modèle sur la séquence) pour partager le préfixe caché.
    Avec le mapping full-Sonnet courant : 4× Sonnet, 0 changement → 1 seul groupe
    cache. Le contexte caché (org + DCE) est présent à chaque appel."""
    gen = MemoireGenerator()
    side_effect, calls = _build_side_effect()
    monkeypatch.setattr(gen.client.messages, "stream", side_effect)

    result = await _run(gen)

    # 1) bon modèle par segment (selon le mapping centralisé)
    seq = []
    for kw in calls["kwargs"]:
        seg = segment_de(kw["messages"][0]["content"][-1]["text"])
        assert kw["model"] == _modele_redaction(), (seg, kw["model"])
        seq.append(kw["model"])

    # 2) regroupement cache : segments d'un même modèle consécutifs → switches
    #    = (nb de modèles distincts - 1). Avec full-Sonnet : 0 switch, 1 groupe.
    switches = sum(1 for a, b in zip(seq, seq[1:]) if a != b)
    distinct_models = len(set(seq))
    assert switches == distinct_models - 1, f"modèles non groupés (cache cassé): {seq}"

    # 3) contexte caché présent à chaque appel (org + DCE)
    for kw in calls["kwargs"]:
        content = kw["messages"][0]["content"]
        assert content[0].get("cache_control") == {"type": "ephemeral"}
        assert content[1].get("cache_control") == {"type": "ephemeral"}

    # 4) meta logge le modèle par segment
    assert result["_generation_meta"]["models"] == {k: _modele_redaction() for k in _SEGMENTS}
    for s in result["_generation_meta"]["segments"]:
        assert s["model"] == _modele_redaction()


@pytest.mark.asyncio
async def test_graceful_recovery_missing_subsection(monkeypatch):
    gen = MemoireGenerator()
    side_effect, calls = _build_side_effect(drop_delai=True)
    monkeypatch.setattr(gen.client.messages, "stream", side_effect)

    result = await _run(gen)

    # Pas de ValueError : on récupère le partiel + placeholder sur 'delai'
    assert result["partie_c"]["delai"] == A_REGENERER
    assert "partie_c.delai" in result["_generation_meta"]["warnings"]
    # les autres sous-sections de partie_c sont bien là
    assert result["partie_c"]["methodologie"] == "contenu partie_c.methodologie"
    # le reste du mémoire est intact
    assert len(result["partie_a"]) == 11
    assert result["preambule"] == "Preambule de test."


@pytest.mark.asyncio
async def test_modele_force_par_reglage_sonnet55_sans_reflexion(monkeypatch):
    """MEMOIRE_MODELE (vide par défaut) force un seul modèle pour les 4 segments
    (cache : un seul groupe). Sur Sonnet 5.x, la réflexion est coupée
    (`thinking: between_tools`, `disabled` → 400) pour rester comparable à
    Sonnet 4.6 ; sur 4.6 rien n'est ajouté. Passage payant n° 1, bloc 3."""
    from config import get_settings
    monkeypatch.setattr(get_settings(), "MEMOIRE_MODELE", "claude-sonnet-5-5", raising=False)
    gen = MemoireGenerator()
    side_effect, calls = _build_side_effect()
    monkeypatch.setattr(gen.client.messages, "stream", side_effect)

    result = await _run(gen)

    assert [kw["model"] for kw in calls["kwargs"]] == ["claude-sonnet-5-5"] * 4
    for kw in calls["kwargs"]:
        assert kw["extra_body"] == {"thinking": {"type": "between_tools"}}
        assert "temperature" not in kw
    assert set(result["_generation_meta"]["models"].values()) == {"claude-sonnet-5-5"}


@pytest.mark.asyncio
async def test_sans_reglage_les_4_parties_partent_au_modele_le_plus_recent(monkeypatch):
    """Le même modèle pour les quatre parties (un seul cache), ni `temperature` ni début de réponse imposé."""
    from config import get_settings
    monkeypatch.setattr(get_settings(), "MEMOIRE_MODELE", "", raising=False)
    monkeypatch.delenv("MODELE_REDACTION", raising=False)
    gen = MemoireGenerator()
    side_effect, calls = _build_side_effect()
    monkeypatch.setattr(gen.client.messages, "stream", side_effect)

    result = await _run(gen)

    recent = modeles.versions("sonnet")[0]
    assert [kw["model"] for kw in calls["kwargs"]] == [recent] * 4
    for kw in calls["kwargs"]:
        assert "temperature" not in kw
        assert [m["role"] for m in kw["messages"]] == ["user"]      # pas de prefill
    assert set(result["_generation_meta"]["models"].values()) == {recent}


@pytest.mark.asyncio
async def test_reglage_force_sonnet_46_rien_n_est_ajoute(monkeypatch):
    from config import get_settings
    monkeypatch.setattr(get_settings(), "MEMOIRE_MODELE", "claude-sonnet-4-6", raising=False)
    gen = MemoireGenerator()
    side_effect, calls = _build_side_effect()
    monkeypatch.setattr(gen.client.messages, "stream", side_effect)

    await _run(gen)

    assert [kw["model"] for kw in calls["kwargs"]] == ["claude-sonnet-4-6"] * 4
    for kw in calls["kwargs"]:
        assert "extra_body" not in kw


@pytest.mark.asyncio
async def test_company_block_sans_cle_vide_dans_le_prefixe_cache(monkeypatch):
    """Décision 8 du 1er/11 : les clés vides du profil ne gonflent plus le préfixe mis en cache."""
    gen = MemoireGenerator()
    side_effect, calls = _build_side_effect()
    monkeypatch.setattr(gen.client.messages, "stream", side_effect)
    await _run(gen)
    # Le bloc profil + références est le premier contenu du message utilisateur (caché, identique pour chaque partie).
    bloc = next(b["text"] for b in calls["kwargs"][0]["messages"][0]["content"] if b["text"].startswith("━━━ PROFIL DE L'ENTREPRISE"))
    profil = json.loads(bloc.split("━━━ PROFIL DE L'ENTREPRISE ━━━\n")[1].split("\n\n━━━")[0])
    assert profil == {"nom": "ENTREPRISE TEST", "SIRET": "12345678901234"}, profil
    assert ": null" not in bloc and '""' not in bloc
