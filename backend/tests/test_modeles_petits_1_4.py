"""Tranche 1-4 — les petits appels par le rôle MODELE_PETIT, une seule table de tarifs.

Aucun appel réel : la classe `anthropic.Anthropic` est remplacée, `httpx.post` l'est pour Voyage. Le test de
caractérisation 1-0 garde les envois par défaut ; ici, ce qui change quand le rôle est surchargé, et la façon dont
`couts_ia` calcule les coûts (table unique, palier de longueur appliqué appel par appel)."""
import asyncio
import importlib
import importlib.util
import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

HAIKU_45 = "claude-haiku-4-5-20251001"
HAIKU_55 = "claude-haiku-5-5"
SONNET_46 = "claude-sonnet-4-6"
SONNET_55 = "claude-sonnet-5-5"
USAGE = SimpleNamespace(input_tokens=10, output_tokens=20, cache_read_input_tokens=0, cache_creation_input_tokens=5)
SANS_REFLEXION_55 = {"thinking": {"type": "disabled"}}


class Capture:
    def __init__(self):
        self.create: list[dict] = []
        self.texte = "{}"


@pytest.fixture
def capture(monkeypatch):
    import anthropic
    cap = Capture()

    class _Messages:
        def create(self, **kwargs):
            cap.create.append(kwargs)
            return SimpleNamespace(content=[SimpleNamespace(text=cap.texte)], usage=USAGE, stop_reason="end_turn")

    class _FauxClient:
        def __init__(self, *a, **kw):
            self.messages = _Messages()

    monkeypatch.setattr(anthropic, "Anthropic", _FauxClient)
    return cap


@pytest.fixture
def petit_haiku_55(monkeypatch):
    monkeypatch.setenv("MODELE_PETIT", HAIKU_55)


def _copie(nom_module: str):
    """Une copie NEUVE du fichier d'un module (le conftest neutralise sa fonction d'appel dans l'original)."""
    original = importlib.import_module(nom_module)
    spec = importlib.util.spec_from_file_location(f"{nom_module}__copie_1_4", Path(original.__file__))
    copie = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(copie)
    return copie


def _verifier(capture, extra_body=SANS_REFLEXION_55, modele=HAIKU_55):
    assert len(capture.create) == 1
    kw = capture.create[0]
    assert kw["model"] == modele
    assert kw.get("extra_body") == extra_body
    assert "temperature" not in kw and "thinking" not in kw


# ── 1. Chaque petit appel part avec le modèle du rôle ──────────────────────────────────────────────────────────────

def test_profil(capture, petit_haiku_55):
    from services.ai.profile_structurer import structure_profile_text
    capture.texte = json.dumps({"materiel": "3 camions benne"})
    asyncio.run(structure_profile_text("On a 3 camions benne. " * 20))
    _verifier(capture)


def test_depots(capture, petit_haiku_55):
    copie = _copie("services.ai.depot_extracteur")
    capture.texte = json.dumps({"certificats": []})
    copie.extraire("certificat", "Texte de certificat inventé.")
    _verifier(capture)
    assert copie.modele() == HAIKU_55


def test_questions(capture, petit_haiku_55, capsys):
    from services import points_eclaircir
    capture.texte = json.dumps({"points": []})
    points_eclaircir.interroger("Pièce inventée.")
    _verifier(capture)
    assert f"jetons etape=points_a_eclaircir modele={HAIKU_55} " in capsys.readouterr().out
    assert points_eclaircir.modele() == HAIKU_55


def test_pre_vol(capture, petit_haiku_55):
    copie = _copie("services.ai.api_preflight")
    copie.ensure_ai_service_available()
    _verifier(capture)


def test_c3_fiches(capture, petit_haiku_55):
    from services.ai import fonctions_c
    capture.texte = json.dumps({"fiches": []})
    asyncio.run(fonctions_c.proposer_fiches([{"cle": "a", "titre": "Titre inventé"}], "Profil inventé."))
    _verifier(capture)
    assert fonctions_c.modele_petit() == HAIKU_55


def test_c4_style(capture, petit_haiku_55):
    from services.ai import fonctions_c
    capture.texte = json.dumps({"style": {}})
    try:
        asyncio.run(fonctions_c.lire_style("Un ancien mémoire inventé. " * 50))
    except fonctions_c.SortieIllisible:
        pass   # la validation de la sortie n'est pas l'objet : seul l'envoi compte
    _verifier(capture)


def test_contexte_du_corpus(capture, petit_haiku_55):
    from services.rag.contextualizer import contextualize_articles
    capture.texte = json.dumps({"L2111-1": "Contexte inventé."})
    contextualize_articles([{"ref": "L2111-1", "hierarchie": "Partie 2", "texte": "Texte d'article inventé."}])
    _verifier(capture)


def test_sans_surcharge_haiku_45_sans_reflexion(capture):
    from services.ai.profile_structurer import structure_profile_text
    capture.texte = json.dumps({"materiel": "3 camions benne"})
    asyncio.run(structure_profile_text("On a 3 camions benne. " * 20))
    _verifier(capture, extra_body=None, modele=HAIKU_45)


def test_le_cout_enregistre_porte_le_modele_du_role(client, capture, db_session, test_org, petit_haiku_55):
    from models.depot_entreprise import CoutIA
    capture.texte = json.dumps({"materiel": "3 camions benne"})
    rep = client.post("/api/memoire-config/structure-text", json={"text": "On a 3 camions benne. " * 20})
    assert rep.status_code == 200
    ligne = db_session.query(CoutIA).filter(CoutIA.usage == "structure_texte").one()
    assert ligne.modele == HAIKU_55 and capture.create[0]["model"] == HAIKU_55
    # le prix de Haiku 5.5 (0,10 / 0,50), pas celui de Haiku 4.5
    assert ligne.cout_usd == pytest.approx((10 * 0.10 + 20 * 0.50 + 5 * 0.10 * 1.25) / 1_000_000, abs=1e-6)


# ── 2. Le corpus (autre fournisseur) ───────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def faux_voyage(monkeypatch):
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


def test_plongement_et_reclassement_surcharges_arrivent_dans_la_charge(faux_voyage, monkeypatch):
    monkeypatch.setenv("MODELE_PLONGEMENT", "voyage-autre")
    monkeypatch.setenv("MODELE_RECLASSEMENT", "rerank-autre")
    from services.rag.embedder import embed_chunks
    from services.rag.retriever import _embed_query, _rerank
    embed_chunks(["Un article inventé."])
    _embed_query("Une question inventée.")
    _rerank("question inventée", ["document un", "document deux"], top_k=1)
    assert [e["json"]["model"] for e in faux_voyage] == ["voyage-autre", "voyage-autre", "rerank-autre"]


# ── 3. Une seule table de tarifs ───────────────────────────────────────────────────────────────────────────────────

USAGE_TARIF = {"input_tokens": 1000, "output_tokens": 2000, "cache_read_input_tokens": 3000,
               "cache_creation_input_tokens": 4000}


def test_couts_identiques_pour_les_trois_modeles_existants():
    from services.couts_ia import calculer
    assert calculer(SONNET_46, USAGE_TARIF)[0] == pytest.approx(0.0489, abs=1e-9)
    assert calculer(HAIKU_45, USAGE_TARIF)[0] == pytest.approx(0.0163, abs=1e-9)
    assert calculer(SONNET_55, USAGE_TARIF)[0] == pytest.approx(0.0323, abs=1e-9)   # lecture du cache à 0,05 × (1-5)
    # l'euro suit le taux indicatif
    assert calculer(SONNET_46, USAGE_TARIF)[1] == pytest.approx(0.0489 * 0.92, abs=1e-6)


def test_couts_ia_n_a_plus_de_table_propre():
    from services import couts_ia
    for nom in ("HAIKU_4_5", "SONNET_4_6", "SONNET_5_5", "TARIFS", "TARIF_LE_PLUS_CHER"):
        assert not hasattr(couts_ia, nom), nom


def test_palier_de_haiku_55_un_appel_de_120_000_au_prix_fort():
    from services.couts_ia import calculer
    # 120 000 jetons de requête (> 100 000) : entrée 0,50 $ le million
    assert calculer(HAIKU_55, {"input_tokens": 120_000})[0] == pytest.approx(0.06, abs=1e-9)
    # la longueur compte la lecture et l'écriture de cache : 40 000 + 40 000 + 40 000
    usage = {"input_tokens": 40_000, "cache_read_input_tokens": 40_000, "cache_creation_input_tokens": 40_000}
    assert calculer(HAIKU_55, usage)[0] == pytest.approx((40_000 * 0.5 + 40_000 * 0.5 * 0.10 + 40_000 * 0.5 * 1.25) / 1e6)
    # pile 100 000 : prix bas
    assert calculer(HAIKU_55, {"input_tokens": 100_000})[0] == pytest.approx(0.01, abs=1e-9)


def _inscrire(db_session, test_org, appels, usage_nom):
    from models.depot_entreprise import CoutIA
    from services import couts_ia, jetons
    with jetons.collecter() as collecte:
        for modele, usage in appels:
            jetons.ligne_jetons("essai", modele, usage)
    couts_ia.enregistrer_collecte(test_org.id, usage_nom, collecte)
    db_session.expire_all()
    return db_session.query(CoutIA).filter(CoutIA.usage == usage_nom).all()


def test_le_palier_se_calcule_appel_par_appel_deux_appels_de_60_000_au_prix_bas(db_session, test_org):
    lignes = _inscrire(db_session, test_org, [(HAIKU_55, {"input_tokens": 60_000})] * 2, "palier_deux")
    assert len(lignes) == 1 and lignes[0].jetons_entree == 120_000
    assert lignes[0].cout_usd == pytest.approx(2 * 60_000 * 0.10 / 1e6, abs=1e-9)    # 0,012 $, pas 0,06 $


def test_un_appel_de_120_000_est_inscrit_au_prix_fort(db_session, test_org):
    lignes = _inscrire(db_session, test_org, [(HAIKU_55, {"input_tokens": 120_000})], "palier_un")
    assert lignes[0].cout_usd == pytest.approx(0.06, abs=1e-9)


def test_sans_palier_la_somme_par_appel_egale_le_calcul_sur_l_agregat(db_session, test_org):
    from services.couts_ia import calculer
    appels = [(SONNET_46, {"input_tokens": 1234, "output_tokens": 567, "cache_read_input_tokens": 89_000,
                           "cache_creation_input_tokens": 7_001}),
              (SONNET_46, {"input_tokens": 4321, "output_tokens": 765, "cache_read_input_tokens": 1,
                           "cache_creation_input_tokens": 120_000}),
              (SONNET_55, {"input_tokens": 999, "output_tokens": 111, "cache_read_input_tokens": 150_000})]
    lignes = {l.modele: l for l in _inscrire(db_session, test_org, appels, "agregat")}
    for modele in (SONNET_46, SONNET_55):
        cumul = {cle: sum(u.get(cle, 0) for m, u in appels if m == modele)
                 for cle in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")}
        assert lignes[modele].cout_usd == calculer(modele, cumul)[0]
        assert lignes[modele].cout_eur == calculer(modele, cumul)[1]


def test_modele_sans_tarif_compte_au_plus_cher_avec_une_ligne_d_erreur(caplog):
    from services.couts_ia import calculer
    with caplog.at_level(logging.WARNING, logger="services.couts_ia"):
        usd, _ = calculer("modele-neuf-9", {"input_tokens": 1_000_000, "output_tokens": 1_000_000})
    assert usd == pytest.approx(3.0 + 15.0)             # le tarif le plus cher de la table : Sonnet 4.6
    erreurs = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(erreurs) == 1 and "modele-neuf-9" in erreurs[0].getMessage()


# ── 4. Le script de mesure lit la même table ───────────────────────────────────────────────────────────────────────

def _script():
    chemin = Path(__file__).resolve().parent.parent / "scripts" / "couts_journal.py"
    spec = importlib.util.spec_from_file_location("couts_journal_1_4", chemin)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_le_script_rend_les_memes_totaux_cache_compris(tmp_path, capsys):
    from services.jetons import ligne_jetons
    journal = tmp_path / "api.log"
    journal.write_text("\n".join(ligne_jetons("x", m, USAGE_TARIF) for m in (SONNET_46, HAIKU_45, SONNET_55)) + "\n",
                       encoding="utf-8")
    assert _script().main([str(journal), "--taux", "1"]) == 0
    sortie = capsys.readouterr().out
    assert f"{SONNET_46} : 1 appels" in sortie and "-> 0.049 $" in sortie
    assert "-> 0.016 $" in sortie and "-> 0.032 $" in sortie
    assert "TOTAL : 0.098 $ = 0.098 €" in sortie     # 0,0489 + 0,0163 + 0,0323 = 0,0975


def test_le_script_applique_le_palier_appel_par_appel(tmp_path, capsys):
    from services.jetons import ligne_jetons
    journal = tmp_path / "api.log"
    journal.write_text("\n".join([ligne_jetons("a", HAIKU_55, {"input_tokens": 60_000}),
                                  ligne_jetons("b", HAIKU_55, {"input_tokens": 60_000}),
                                  ligne_jetons("c", HAIKU_55, {"input_tokens": 120_000})]) + "\n", encoding="utf-8")
    t = _script().additionner(journal.read_text(encoding="utf-8").splitlines())[HAIKU_55]
    assert t["usd"] == pytest.approx(0.006 + 0.006 + 0.06)
    assert _script().main([str(journal)]) == 0


def test_le_script_signale_un_modele_sans_tarif(tmp_path, capsys):
    from services.jetons import ligne_jetons
    journal = tmp_path / "api.log"
    journal.write_text(ligne_jetons("a", "modele-neuf-9", {"input_tokens": 5}) + "\n", encoding="utf-8")
    assert _script().main([str(journal)]) == 2
    assert "TARIF INCONNU" in capsys.readouterr().out
