"""
Tests C7 — reformulation texte libre du profil (rôle `MODELE_PETIT`).

  • POST /memoire-config/structure-text : texte libre → champs de profil
    PROPOSÉS (preview) — JAMAIS d'écriture directe (l'utilisateur valide
    puis le PUT existant persiste).
  • Anti-invention STRICT : une valeur qui porte un nombre, un sigle ou un mot
    absent du texte saisi est écartée (garde déterministe après le modèle, en
    plus du prompt) ; une phrase simplement remise au propre est gardée.
  • Coût loggé (tokens + estimation).
"""
import pytest

from models.memoire_config import MemoireConfig


TEXTE = (
    "On est une boîte de ravalement à Caen, 8 compagnons dont 2 chefs "
    "d'équipe. On a 3 camions benne, 2 échafaudages MDS et un chariot "
    "télescopique. On travaille sur toute la Normandie."
)


@pytest.fixture(autouse=True)
def no_rate_limit(monkeypatch):
    import routers.memoire_config as mc_mod
    if hasattr(mc_mod, "limiter"):
        monkeypatch.setattr(mc_mod.limiter, "enabled", False, raising=False)


def _mock_haiku(monkeypatch, result: dict, usage=(350, 120)):
    import services.ai.profile_structurer as ps

    def fake(text):
        return result, {"input_tokens": usage[0], "output_tokens": usage[1]}
    monkeypatch.setattr(ps, "_call_haiku", fake)


# ─── Structuration correcte ──────────────────────────────────────────────────

def test_structure_text_proposes_fields(client, db_session, test_org, monkeypatch):
    _mock_haiku(monkeypatch, {
        "materiel": "3 camions benne, 2 échafaudages MDS, 1 chariot télescopique",
        "organigramme_description": "8 compagnons dont 2 chefs d'équipe",
        "zone_intervention": "Normandie",
        "activites": "Ravalement",
    })

    resp = client.post("/api/memoire-config/structure-text", json={"text": TEXTE})
    assert resp.status_code == 200, resp.text
    proposed = resp.json()["proposed"]
    assert "camions benne" in proposed["materiel"]
    assert "chefs d'équipe" in proposed["organigramme_description"]
    assert proposed["zone_intervention"] == "Normandie"

    # PREVIEW SEULEMENT : rien n'est écrit en base sans validation.
    assert db_session.query(MemoireConfig).filter(
        MemoireConfig.organization_id == test_org.id,
    ).first() is None


# ─── Anti-invention strict ───────────────────────────────────────────────────

def test_invented_content_is_dropped(client, db_session, test_org, monkeypatch, caplog):
    """Haiku hallucine une certification absente du texte → écartée."""
    _mock_haiku(monkeypatch, {
        "materiel": "3 camions benne",
        "demarche_qualite": "Certifiée Qualibat 2812 et ISO 9001",  # INVENTÉ
    })

    with caplog.at_level("WARNING"):
        resp = client.post("/api/memoire-config/structure-text", json={"text": TEXTE})
    proposed = resp.json()["proposed"]
    assert "materiel" in proposed
    assert "demarche_qualite" not in proposed          # invention filtrée
    assert any("invent" in r.message.lower() or "écart" in r.message.lower()
               for r in caplog.records)


MACONS = ("on est une boite de maconerie de 24 personnes a orvaux, crée en 1998, on bosse surtout a moins de 60 km du depot. "
          "on fait du gros oeuvre et des extensions d'ecoles. on a une grue, deux scies a eau et 1200 m2 de banches, "
          "quatre fourgons et un camion de 12t.")


def test_une_phrase_remise_au_propre_est_proposee(client, db_session, test_org, monkeypatch):
    """Les réponses d'un vrai modèle : trois rubriques sur six disparaissaient sans un mot, pour « Entreprise »,
    « Principalement » ou « créée »."""
    reponse = {
        "activites": "Gros œuvre et extensions d'écoles.",
        "zone_intervention": "Principalement à moins de 60 km du dépôt.",
        "historique": "Entreprise de maçonnerie créée en 1998.",
        "organigramme_description": "Entreprise de 24 personnes, basée à Orvaux.",
        "materiel": "1 grue, 2 scies à eau et 1 200 m² de banches.",
        "vehicules": "4 fourgons et un camion de 12 tonnes.",
    }
    _mock_haiku(monkeypatch, reponse)
    resp = client.post("/api/memoire-config/structure-text", json={"text": MACONS})
    assert resp.json()["proposed"] == reponse


@pytest.mark.parametrize("texte, valeur", [
    ("je suis macon a caen", "Maçonnerie"), ("on est couvreurs", "Travaux de couverture"), ("on a 2 echafodages", "Deux échafaudages"),
    ("on est dix huit", "Équipe de 18 personnes"), ("vingt et un gars", "21"), ("mille neuf cent quatre-vingt-dix-huit", "Depuis 1998"),
    ("deux trois camions", "3 camions"), ("trois mille deux cents m2", "3 200 m²"), ("on a grue et camion", "Une grue et un camion"),
    ("on est rge", "RGE"), ("boite de batiment", "Entreprise du BTP, bâtiment")])
def test_l_orthographe_et_les_nombres_en_lettres_ne_sont_pas_des_inventions(texte, valeur):
    from services.ai.profile_structurer import _fidele
    assert _fidele(valeur, texte)


@pytest.mark.parametrize("valeur", [
    "200 m² de banches", "Entreprise de 25 personnes", "Vingt-cinq personnes", "Entreprise créée en 1989",             # un nombre
    "Entreprise RGE", "Certifiée Qualibat", "Démarche ISO", "Une nacelle", "Extensions d'écoles et de crèches",         # un fait
    "24 salariés", "Plus de 60 km autour du dépôt", "Intervention sur toute la région", "Quatre fourgons électriques"])  # une nuance
def test_ce_que_le_texte_ne_dit_pas_reste_ecarte(valeur):
    from services.ai.profile_structurer import _fidele
    assert not _fidele(valeur, MACONS)


def test_un_mot_qui_ressemble_a_entreprise_n_en_vient_pas():
    from services.ai.profile_structurer import _fidele
    assert not _fidele("Entretien d'espaces verts", "une entreprise de caen, espaces verts")


def test_un_tres_long_nombre_ne_fait_pas_echouer_la_demande(client, db_session, test_org, monkeypatch):
    """Au-delà de 4 300 chiffres, Python refuse de convertir : la garde compare des textes."""
    _mock_haiku(monkeypatch, {"materiel": "9" * 5000, "vehicules": "3 fourgons"})
    resp = client.post("/api/memoire-config/structure-text", json={"text": "9" * 6000 + " et 3 fourgons"})
    assert resp.status_code == 200 and resp.json()["proposed"] == {"vehicules": "3 fourgons"}


def test_unknown_fields_are_dropped(client, db_session, test_org, monkeypatch):
    """Haiku retourne un champ hors whitelist → ignoré."""
    _mock_haiku(monkeypatch, {
        "materiel": "3 camions benne",
        "plan": "business",           # hors whitelist profil
    })

    resp = client.post("/api/memoire-config/structure-text", json={"text": TEXTE})
    assert "plan" not in resp.json()["proposed"]


# ─── Garde-fous entrée + coût ────────────────────────────────────────────────

def test_empty_or_oversize_text_rejected(client, db_session, test_org, monkeypatch):
    _mock_haiku(monkeypatch, {})
    assert client.post("/api/memoire-config/structure-text", json={"text": "  "}).status_code == 422
    assert client.post("/api/memoire-config/structure-text", json={"text": "x" * 8001}).status_code == 422


def test_cost_logged_and_returned(client, db_session, test_org, monkeypatch, caplog):
    _mock_haiku(monkeypatch, {"materiel": "3 camions benne"}, usage=(400, 150))

    with caplog.at_level("INFO"):
        resp = client.post("/api/memoire-config/structure-text", json={"text": TEXTE})
    body = resp.json()
    assert body["usage"]["input_tokens"] == 400
    assert body["usage"]["output_tokens"] == 150
    assert body["usage"]["cost_usd"] < 0.01   # fraction de centime
    assert any("structure-text" in r.message for r in caplog.records)
