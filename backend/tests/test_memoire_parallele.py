"""Mémoire rédigé en parallèle (0 API) : le premier appel part SEUL (il écrit le
prompt cache et la fiche commune), puis les parties A, B et C, ou les chapitres
de l'acheteur, partent ENSEMBLE (elles les relisent).

Client Anthropic simulé : chaque appel dure 0,2 s. Vérifie l'ordre (le
préambule finit avant que les parties commencent), le chevauchement des
parties, la durée totale (≈ 2 appels au lieu de 4), l'avancement agrégé
(monotone, borné) et la remontée d'une erreur d'authentification.
"""

import threading
import time
from types import SimpleNamespace

import anthropic
import httpx
import pytest

import services.ai.memoire_generator as mg
from services.ai import appels
from services.ai.memoire_generator import MemoireGenerator
from services.structure_memoire import MODELE
from tests.capture_memoire import corps_reponse, segment_de
from tests.test_memoire_appels import _suite

DUREE_APPEL = 0.2


class _FluxLent:
    def __init__(self, consigne: str, journal: list, verrou: threading.Lock):
        self.partie, self.texte, self.journal, self.verrou = segment_de(consigne), corps_reponse(consigne), journal, verrou

    def __enter__(self):
        with self.verrou:
            self.journal.append(("debut", self.partie, time.monotonic()))
        return self

    def __exit__(self, *a):
        with self.verrou:
            self.journal.append(("fin", self.partie, time.monotonic()))
        return False

    @property
    def text_stream(self):
        moitie = len(self.texte) // 2
        time.sleep(DUREE_APPEL / 2)
        yield self.texte[:moitie]
        time.sleep(DUREE_APPEL / 2)
        yield self.texte[moitie:]

    def get_final_message(self):
        usage = SimpleNamespace(input_tokens=10, output_tokens=20,
                                cache_read_input_tokens=0, cache_creation_input_tokens=5)
        return SimpleNamespace(stop_reason="end_turn", usage=usage)


def _org():
    return SimpleNamespace(
        id="org", name="ENTREPRISE TEST", siret="12345678901234", address=None,
        historique=None, activites=None, organigramme=None,
        moyens_informatiques=None, vehicules=None, materiel=None, fournisseurs=None,
    )


async def _generer(gen, project_id=None, plan=None):
    return await gen.generate(
        organization=_org(), memoire_config=None, project_name="Projet Test",
        maitre_ouvrage="MOA Test", selected_lot_name="Lot 05 — Façade – ITE",
        all_docs=[SimpleNamespace(type="cctp", file_name="cctp.pdf", related_lots=["all"], extracted_text="Texte CCTP façade.")],
        compliance_items=[], references=[], variables={}, criteres_jugement=[],
        reference_template_text=None, project_id=project_id, plan=plan,
    )


def _brancher(monkeypatch, gen):
    journal, verrou = [], threading.Lock()

    def flux(**kwargs):
        return _FluxLent(kwargs["messages"][0]["content"][-1]["text"], journal, verrou)

    monkeypatch.setattr(gen.client.messages, "stream", flux)
    return journal


@pytest.mark.asyncio
async def test_preambule_seul_puis_parties_en_parallele(monkeypatch):
    gen = MemoireGenerator()
    journal = _brancher(monkeypatch, gen)

    t0 = time.monotonic()
    resultat = await _generer(gen)
    duree = time.monotonic() - t0

    instant = {(e, p): t for e, p, t in journal}
    # le préambule (qui écrit le cache) finit avant que la 1re partie commence
    debuts_parties = [instant[("debut", k)] for k in ("partie_a", "partie_b", "partie_c")]
    assert instant[("fin", "preambule")] <= min(debuts_parties)
    # les trois parties se chevauchent : chacune commence avant la fin des autres
    fins_parties = [instant[("fin", k)] for k in ("partie_a", "partie_b", "partie_c")]
    assert max(debuts_parties) < min(fins_parties)
    # ≈ 2 appels (préambule + la plus longue partie) au lieu de 4 en séquence
    assert duree < 3 * DUREE_APPEL, f"{duree:.2f} s : les parties ne sont pas parallèles"
    # contrat de sortie intact, dans l'ordre des parties
    assert [s["segment"] for s in resultat["_generation_meta"]["segments"]] == ["preambule", *MODELE]
    assert resultat["_generation_meta"]["mode"] == "per-partie-parallele"
    assert resultat["_generation_meta"]["warnings"] == []
    assert len(resultat["partie_a"]) == 11 and len(resultat["partie_c"]) == 7


@pytest.mark.asyncio
async def test_les_chapitres_de_l_acheteur_partent_aussi_ensemble_apres_le_preambule(monkeypatch):
    gen = MemoireGenerator()
    journal = _brancher(monkeypatch, gen)

    t0 = time.monotonic()
    resultat = await _generer(gen, plan=_suite(8, 8, 8))
    duree = time.monotonic() - t0

    chapitres = ("partie_c.ajout_100", "partie_c.ajout_200", "partie_c.ajout_300")
    instant = {(e, p): t for e, p, t in journal}
    assert len(journal) == 2 * 4
    debuts, fins = ([instant[(e, k)] for k in chapitres] for e in ("debut", "fin"))
    assert instant[("fin", "preambule")] <= min(debuts) and max(debuts) < min(fins)
    assert duree < 3 * DUREE_APPEL, f"{duree:.2f} s : les chapitres ne sont pas parallèles"
    assert resultat["_generation_meta"]["mode"] == "chapitres-parallele" and resultat["_generation_meta"]["warnings"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("plan", [None, _suite(8, 8, 1)], ids=["habituel", "acheteur"])
async def test_avancement_agrege_monotone_et_borne(monkeypatch, plan):
    gen = MemoireGenerator()
    _brancher(monkeypatch, gen)
    publies = []
    monkeypatch.setattr(mg, "_safe_update_progress", lambda pid, r: publies.append(r))
    monkeypatch.setattr(appels, "PAS_D_AVANCEMENT_S", 0)       # publication à chaque morceau reçu

    await _generer(gen, project_id="proj-parallele", plan=plan)

    assert publies, "aucun avancement publié"
    assert all(0.02 <= r <= 0.99 for r in publies)
    assert publies == sorted(publies), "l'avancement a reculé"
    # un appel fini compte entier, même quand sa réponse est plus courte que prévu ; le reste est l'enregistrement
    assert publies[-2:] == [pytest.approx(0.98), 0.99]


@pytest.mark.asyncio
async def test_erreur_d_authentification_dans_une_partie_remonte(monkeypatch):
    gen = MemoireGenerator()
    journal, verrou = [], threading.Lock()
    reponse = httpx.Response(401, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))

    def flux(**kwargs):
        consigne = kwargs["messages"][0]["content"][-1]["text"]
        if segment_de(consigne) == "partie_b":
            raise anthropic.AuthenticationError("clé refusée", response=reponse, body=None)
        return _FluxLent(consigne, journal, verrou)

    monkeypatch.setattr(gen.client.messages, "stream", flux)
    with pytest.raises(anthropic.AuthenticationError):
        await _generer(gen)
