"""Le prix d'un modèle lu sur la page officielle : la page inventée ici a la forme de la vraie, relue le 25/12/2026."""
import httpx
import pytest

from config import modeles_ia
from services.ai import tarifs_officiels
from services.ai.tarifs_officiels import PrixInconnu, prix_de

LIEN = "([limited availability](https://exemple.fr/a))"
TABLEAU = f"""| Model | Base input tokens | 5m cache writes | 1h cache writes | Cache hits and refreshes | Output tokens |
| :---- | :---- | :---- | :---- | :---- | :---- |
| Claude Fable 5.2 | $8 / MTok | $10 / MTok | $16 / MTok | $0.20 / MTok<sup>1</sup> | $40 / MTok |
| Claude Mythos 5.2 {LIEN} | $8 / MTok | $10 / MTok | $16 / MTok | $0.20 / MTok<sup>1</sup> | $40 / MTok |
| Claude Sonnet 5.6 | $2 / MTok | $2.50 / MTok | $4 / MTok | $0.10 / MTok<sup>2</sup> | $10 / MTok |
| Claude Sonnet 5.5 | $2 / MTok | $2.50 / MTok | $4 / MTok | $0.10 / MTok<sup>2</sup> | $10 / MTok |
| Claude Sonnet 5 | $2 / MTok<sup>3</sup> | $2.50 / MTok | $4 / MTok | $0.20 / MTok | $10 / MTok<sup>3</sup> |
| Claude Sonnet 4.6 | $3 / MTok | $3.75 / MTok | $6 / MTok | $0.30 / MTok | $15 / MTok |
| Claude Haiku 5.5 (for prompts up to 100,000 tokens) | $0.10 / MTok | $0.125 / MTok | $0.20 / MTok | $0.01 / MTok | $0.50 / MTok |
| Claude Haiku 5.5 (for prompts over 100,000 tokens) | $0.50 / MTok | $0.625 / MTok | $1 / MTok | $0.05 / MTok | $2.50 / MTok |
| Claude Haiku 4.5 | $1 / MTok | $1.25 / MTok | $2 / MTok | $0.10 / MTok | $5 / MTok |
"""
PAGE = f"""---
title: Pricing
---

## Model pricing

The following table shows pricing for all Claude models:

{TABLEAU}
*<sup>1 A note.</sup>*

### Batch processing

| Model | Batch input | Batch output |
| :---- | :---- | :---- |
| Claude Sonnet 5.6 | $1 / MTok | $5 / MTok |
| Claude Sonnet 5.7 | $1 / MTok | $5 / MTok |
"""
NOMS = {"claude-sonnet-5-6": "Claude Sonnet 5.6", "claude-sonnet-5-5": "Claude Sonnet 5.5", "claude-sonnet-4-6": "Claude Sonnet 4.6",
        "claude-haiku-5-5": "Claude Haiku 5.5", "claude-haiku-4-5-20251001": "Claude Haiku 4.5"}


def _prix(entree, sortie, lecture, ecriture=1.25):
    return {"entree": entree, "sortie": sortie, "facteur_lecture_cache": lecture, "facteur_ecriture_cache": ecriture}


def test_la_page_donne_les_prix_ecrits_dans_le_fichier():
    assert set(NOMS) == set(modeles_ia.MODELES)
    for modele, nom in NOMS.items():
        lu = prix_de(nom, PAGE)
        assert lu == {cle: modeles_ia.MODELES[modele][cle] for cle in lu}, modele


def test_un_nom_n_est_pas_celui_d_une_autre_version_et_une_mention_sans_chiffre_ne_change_pas_le_prix():
    assert prix_de("Claude Sonnet 5", PAGE) == {**_prix(2, 10, 0.1), "palier": None}
    assert prix_de("claude mythos 5.2", PAGE) == {**_prix(8, 40, 0.025), "palier": None}


def test_un_prix_qui_depend_de_la_longueur():
    assert prix_de("Claude Haiku 5.5", PAGE)["palier"] == {"au_dela_de_jetons": 100_000, **_prix(0.5, 2.5, 0.1)}


NOUVELLE = "| Claude Sonnet 5.7{} | $2 / MTok | $2.50 / MTok | $4 / MTok | $0.10 / MTok | $10 / MTok |\n"


def _avec(*lignes):
    return PAGE.replace(TABLEAU, TABLEAU + "".join(lignes))


def test_une_version_pas_encore_au_tableau_n_a_pas_de_prix():
    """Elle est dans le tableau des lots, à moitié prix : ce n'est pas le sien."""
    with pytest.raises(PrixInconnu, match="Claude Sonnet 5.7 n'y figure pas encore"):
        prix_de("Claude Sonnet 5.7", PAGE)
    assert prix_de("Claude Sonnet 5.7", _avec(NOUVELLE.format("")))["entree"] == 2


@pytest.mark.parametrize("lignes", [
    [" (through March 31, 2027)"], [" (through March 31, 2027)", " (from April 1, 2027)"], ["", " (from April 1, 2027)"],
    ["", ""], [" (for prompts up to 100,000 tokens)"], [" (for prompts up to 100,000 tokens)", " (for prompts over 200,000 tokens)"],
    [" (for prompts up to 100,000 tokens)", " (for prompts over 100,000 tokens)", " (preview)"]])
def test_une_condition_inconnue_ou_deux_lignes_pour_un_nom_laissent_le_prix_inconnu(lignes):
    with pytest.raises(PrixInconnu):
        prix_de("Claude Sonnet 5.7", _avec(*map(NOUVELLE.format, lignes)))


@pytest.mark.parametrize("avant,apres", [
    ("## Model pricing", "## Prices"), ("Base input tokens", "Base tokens"), ("Output tokens", "Generated tokens"),
    ("Cache hits and refreshes", "Cache"), ("5m cache writes", "Cache writes"), ("1h cache writes", "Input, 1h cache"),
    ("$2 / MTok | $2.50 / MTok | $4 / MTok | $0.10 / MTok<sup>2</sup> | $10 / MTok", "$2 / MTok | $2.50 / MTok | $4 / MTok | $0.10 / MTok<sup>2</sup> | $10 / kTok"),
    ("$2 / MTok | $2.50 / MTok | $4 / MTok | $0.10 / MTok<sup>2</sup> | $10 / MTok", "Contact us | $2.50 / MTok | $4 / MTok | $0.10 / MTok<sup>2</sup> | $10 / MTok"),
    ("$2 / MTok | $2.50 / MTok | $4 / MTok | $0.10 / MTok<sup>2</sup> | $10 / MTok", "$20 / MTok | $25 / MTok | $40 / MTok | $1 / MTok<sup>2</sup> | $10 / MTok"),
    ("$2 / MTok | $2.50 / MTok | $4 / MTok | $0.10 / MTok<sup>2</sup> | $10 / MTok", "$0 / MTok | $0 / MTok | $0 / MTok | $0 / MTok | $0 / MTok"),
    ("$2 / MTok | $2.50 / MTok | $4 / MTok | $0.10 / MTok<sup>2</sup> | $10 / MTok", "$2 / MTok | $0.10 / MTok | $4 / MTok | $2.50 / MTok | $10 / MTok"),
    (TABLEAU, "Prices are listed on another page.\n")])
def test_une_page_qui_a_change_de_forme_ne_donne_aucun_prix(avant, apres):
    assert avant in PAGE
    with pytest.raises(PrixInconnu):
        prix_de("Claude Sonnet 5.6", PAGE.replace(avant, apres))


# ── La lecture de la page ────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def site(monkeypatch):
    """Le site d'Anthropic, joué par une fonction : rend ce que le test lui donne et retient ce qu'on lui a demandé."""
    etat = {"reponse": lambda demande: httpx.Response(200, text=PAGE), "demandes": []}

    def repondre(demande):
        etat["demandes"].append(demande)
        return etat["reponse"](demande)

    def flux(methode, adresse, **options):
        return httpx.Client(transport=httpx.MockTransport(repondre), **options).stream(methode, adresse)
    monkeypatch.setattr(tarifs_officiels.httpx, "stream", flux)
    return etat


def test_la_page_se_lit_sans_rien_envoyer(site):
    assert prix_de("Claude Sonnet 5.6", tarifs_officiels.lire_la_page())["sortie"] == 10
    demande, = site["demandes"]
    assert (demande.method, str(demande.url)) == ("GET", "https://platform.claude.com/docs/en/about-claude/pricing.md")
    assert not {"authorization", "x-api-key", "cookie"} & set(demande.headers) and "synorix" not in str(demande.headers).lower()


@pytest.mark.parametrize("reponse,dit", [
    (lambda _: httpx.Response(404), "a répondu 404"),
    (lambda _: httpx.Response(301, headers={"location": "https://ailleurs.fr/"}), "a répondu 301"),
    (lambda _: httpx.Response(200, content=b"x" * 4_000_000), "anormalement longue"),
    (lambda demande: (_ for _ in ()).throw(httpx.ConnectTimeout("lent", request=demande)), "injoignable")])
def test_une_page_qui_ne_se_lit_pas_le_dit(site, reponse, dit):
    site["reponse"] = reponse
    with pytest.raises(PrixInconnu, match=dit):
        tarifs_officiels.lire_la_page()
    assert len(site["demandes"]) == 1, "une redirection n'est pas suivie"
