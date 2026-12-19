"""Tranche 1-1 — le fichier unique des modèles (`config/modeles_ia.py`), la couche de choix (`services/ai/modeles.py`)
et le contrôle au démarrage de l'API.

Une variable d'environnement désigne un RÔLE (son nom est celui du rôle), jamais une version. Les noms de versions et
leurs tarifs ne vivent que dans `config/modeles_ia.py`. Aucun site d'appel n'est encore branché (tranches suivantes).
"""
import ast
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parent.parent

SONNET_46 = "claude-sonnet-4-6"
SONNET_55 = "claude-sonnet-5-5"
HAIKU_45 = "claude-haiku-4-5-20251001"
HAIKU_55 = "claude-haiku-5-5"

DEFAUTS = {
    "MODELE_ANALYSE_FIN": SONNET_46,
    "MODELE_ANALYSE_RAPIDE": SONNET_46,
    "MODELE_LECTURE_COURTE": SONNET_46,
    "MODELE_REDACTION": SONNET_55,
    "MODELE_PETIT": HAIKU_45,
    "MODELE_PLONGEMENT": "voyage-context-3",
    "MODELE_RECLASSEMENT": "rerank-2.5",
}

MESSAGE_SANS_TARIF = ("MODELE_ANALYSE_RAPIDE désigne « x », qui n'a pas de tarif dans config/modeles_ia.py. "
                      "Ajoutez son tarif ou corrigez la variable.")


@pytest.fixture(autouse=True)
def environnement_neutre(monkeypatch):
    """Aucune variable de rôle posée, l'ancien nom `MEMOIRE_MODELE` vide (réglage mis en cache : on pose l'attribut)."""
    from config import get_settings
    for role in DEFAUTS:
        monkeypatch.delenv(role, raising=False)
    monkeypatch.setattr(get_settings(), "MEMOIRE_MODELE", "", raising=False)


@pytest.fixture
def ancien_nom(monkeypatch):
    from config import get_settings

    def _poser(valeur: str):
        monkeypatch.setattr(get_settings(), "MEMOIRE_MODELE", valeur, raising=False)
    return _poser


# ── 1. Les rôles et leurs défauts ────────────────────────────────────────────────────────────────────────────────────

def test_chaque_role_rend_son_defaut_et_les_defauts_sont_ceux_d_aujourd_hui():
    from config import modeles_ia
    from services.ai.modeles import modele_pour
    assert set(modeles_ia.ROLES) == set(DEFAUTS)
    assert {role: modele_pour(role) for role in DEFAUTS} == DEFAUTS
    assert {role: fiche["defaut"] for role, fiche in modeles_ia.ROLES.items()} == DEFAUTS


def test_chaque_role_decrit_ses_etapes():
    from config import modeles_ia
    for role, fiche in modeles_ia.ROLES.items():
        assert isinstance(fiche["etapes"], str) and len(fiche["etapes"]) > 10, role


def test_une_variable_de_role_surcharge_le_defaut(monkeypatch):
    from services.ai.modeles import modele_pour
    monkeypatch.setenv("MODELE_ANALYSE_RAPIDE", HAIKU_45)
    assert modele_pour("MODELE_ANALYSE_RAPIDE") == HAIKU_45
    assert modele_pour("MODELE_ANALYSE_FIN") == SONNET_46              # les autres rôles ne bougent pas


@pytest.mark.parametrize("vide", ["", "   "])
def test_une_variable_vide_rend_le_defaut(monkeypatch, vide):
    from services.ai.modeles import modele_pour
    monkeypatch.setenv("MODELE_PETIT", vide)
    assert modele_pour("MODELE_PETIT") == HAIKU_45


def test_un_role_inconnu_est_une_erreur_de_programmation():
    from services.ai.modeles import RoleInconnu, modele_pour
    with pytest.raises(RoleInconnu, match="MODELE_INEXISTANT"):
        modele_pour("MODELE_INEXISTANT")


# ── 2. L'ancien nom MEMOIRE_MODELE ───────────────────────────────────────────────────────────────────────────────────

def test_l_ancien_nom_est_lu_pour_la_redaction_quand_le_nouveau_est_absent(ancien_nom):
    from services.ai.modeles import modele_pour
    ancien_nom(SONNET_46)
    assert modele_pour("MODELE_REDACTION") == SONNET_46
    assert modele_pour("MODELE_ANALYSE_FIN") == SONNET_46 and modele_pour("MODELE_PETIT") == HAIKU_45


def test_le_nouveau_nom_gagne_quand_les_deux_sont_poses(ancien_nom, monkeypatch):
    from services.ai.modeles import modele_pour
    ancien_nom(SONNET_46)
    monkeypatch.setenv("MODELE_REDACTION", HAIKU_45)
    assert modele_pour("MODELE_REDACTION") == HAIKU_45


def _avertissements(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]


def test_avertissement_seulement_quand_l_ancien_nom_est_lu(ancien_nom, monkeypatch, caplog):
    from services.ai.modeles import verifier_configuration
    caplog.set_level(logging.WARNING)

    verifier_configuration()                                            # rien de posé : aucun avertissement
    assert _avertissements(caplog) == []

    ancien_nom(SONNET_46)                                               # l'ancien nom est lu : UN avertissement
    verifier_configuration()
    messages = _avertissements(caplog)
    assert len(messages) == 1
    assert "MEMOIRE_MODELE est l'ancien nom de MODELE_REDACTION" in messages[0]
    assert SONNET_46 not in messages[0]                                 # jamais de valeur dans le journal

    caplog.clear()
    monkeypatch.setenv("MODELE_REDACTION", SONNET_55)                   # le nouveau nom gagne : aucun avertissement
    verifier_configuration()
    assert _avertissements(caplog) == []


# ── 3. Un modèle sans tarif ──────────────────────────────────────────────────────────────────────────────────────────

def test_modele_sans_tarif_modele_pour_leve_avec_le_message_exact(monkeypatch):
    from services.ai.modeles import ModeleSansTarif, modele_pour
    monkeypatch.setenv("MODELE_ANALYSE_RAPIDE", "x")
    with pytest.raises(ModeleSansTarif) as erreur:
        modele_pour("MODELE_ANALYSE_RAPIDE")
    assert str(erreur.value) == MESSAGE_SANS_TARIF


def test_modele_sans_tarif_verifier_configuration_leve_avec_le_message_exact(monkeypatch):
    from services.ai.modeles import ModeleSansTarif, verifier_configuration
    monkeypatch.setenv("MODELE_ANALYSE_RAPIDE", "x")
    with pytest.raises(ModeleSansTarif) as erreur:
        verifier_configuration()
    assert str(erreur.value) == MESSAGE_SANS_TARIF


def test_ancien_nom_sans_tarif_le_message_nomme_la_variable_lue(ancien_nom):
    from services.ai.modeles import ModeleSansTarif, verifier_configuration
    ancien_nom("claude-inconnu")
    with pytest.raises(ModeleSansTarif) as erreur:
        verifier_configuration()
    assert str(erreur.value) == ("MEMOIRE_MODELE désigne « claude-inconnu », qui n'a pas de tarif dans "
                                 "config/modeles_ia.py. Ajoutez son tarif ou corrigez la variable.")


def test_les_roles_voyage_ne_sont_pas_concernes_par_le_controle_des_tarifs(monkeypatch):
    from config import modeles_ia
    from services.ai.modeles import modele_pour, verifier_configuration
    for role in ("MODELE_PLONGEMENT", "MODELE_RECLASSEMENT"):
        assert modeles_ia.ROLES[role]["tarif_compte"] is False          # « non compté » dans couts_ia, explicitement
    monkeypatch.setenv("MODELE_PLONGEMENT", "voyage-autre")
    monkeypatch.setenv("MODELE_RECLASSEMENT", "rerank-autre")
    assert modele_pour("MODELE_PLONGEMENT") == "voyage-autre"
    assert modele_pour("MODELE_RECLASSEMENT") == "rerank-autre"
    verifier_configuration()                                            # ne lève pas


def test_la_configuration_par_defaut_passe_le_controle():
    from services.ai.modeles import verifier_configuration
    assert verifier_configuration() == DEFAUTS


# ── 4. Le démarrage réel de l'API refuse un modèle sans tarif, DEBUG compris ─────────────────────────────────────────

def test_le_demarrage_de_l_api_echoue_avec_le_message_quand_un_role_n_a_pas_de_tarif(tmp_path):
    """Processus neuf qui importe `main` (comme uvicorn), en DEBUG (posé par le conftest), avec une variable de rôle
    sans tarif. La base désignée ne doit même pas être créée : le refus précède toute préparation du schéma."""
    base = tmp_path / "jamais_creee.db"
    env = os.environ.copy()
    env.update({"MODELE_ANALYSE_RAPIDE": "x", "MEMOIRE_MODELE": "", "DEBUG": "true",
                "DATABASE_URL": f"sqlite:///{base}"})
    r = subprocess.run([sys.executable, "-c", "import main"], cwd=BACKEND, env=env,
                       capture_output=True, text=True, timeout=300)
    assert r.returncode != 0
    assert "ModeleSansTarif" in r.stderr
    assert MESSAGE_SANS_TARIF in r.stderr
    assert not base.exists()


def test_main_appelle_le_controle_avant_la_preparation_du_schema():
    """Le contrôle est un appel de premier niveau de `main.py`, avant `_prepare_schema()` (lecture du source)."""
    arbre = ast.parse((BACKEND / "main.py").read_text(encoding="utf-8"))
    appels = [n.value.func.id for n in arbre.body
              if isinstance(n, ast.Expr) and isinstance(n.value, ast.Call) and isinstance(n.value.func, ast.Name)]
    assert "_verifier_modeles_ia" in appels and "_prepare_schema" in appels
    assert appels.index("_verifier_modeles_ia") < appels.index("_prepare_schema")


# ── 5. Les arguments à passer au SDK ─────────────────────────────────────────────────────────────────────────────────

def test_parametres_sonnet_46_avec_temperature_0():
    from services.ai.modeles import parametres
    assert parametres("MODELE_ANALYSE_FIN", temperature=0) == {"model": SONNET_46, "temperature": 0}


def test_parametres_sonnet_46_sans_temperature():
    from services.ai.modeles import parametres
    assert parametres("MODELE_LECTURE_COURTE") == {"model": SONNET_46}


def test_parametres_sonnet_55_refuse_la_temperature_et_coupe_la_reflexion_par_between_tools():
    from services.ai.modeles import parametres
    assert parametres("MODELE_REDACTION", temperature=0) == {
        "model": SONNET_55, "extra_body": {"thinking": {"type": "between_tools"}}}
    assert parametres("MODELE_REDACTION") == {"model": SONNET_55, "extra_body": {"thinking": {"type": "between_tools"}}}


def test_parametres_haiku_55_sans_temperature_reflexion_disabled(monkeypatch):
    from services.ai.modeles import parametres
    monkeypatch.setenv("MODELE_PETIT", HAIKU_55)
    assert parametres("MODELE_PETIT", temperature=0) == {
        "model": HAIKU_55, "extra_body": {"thinking": {"type": "disabled"}}}


def test_parametres_haiku_45_sans_temperature_le_modele_seul():
    from services.ai.modeles import parametres
    assert parametres("MODELE_PETIT") == {"model": HAIKU_45}


def test_parametres_redaction_forcee_sur_sonnet_46_par_l_ancien_nom(ancien_nom):
    """Même forme que celle figée par la caractérisation 1-0 (`MEMOIRE_MODELE=claude-sonnet-4-6` : aucune réflexion)."""
    from services.ai.modeles import parametres
    ancien_nom(SONNET_46)
    assert parametres("MODELE_REDACTION") == {"model": SONNET_46}


def test_parametres_rend_une_copie_neuve():
    from services.ai.modeles import parametres
    premier = parametres("MODELE_REDACTION")
    premier["extra_body"]["thinking"]["type"] = "abime"
    assert parametres("MODELE_REDACTION")["extra_body"] == {"thinking": {"type": "between_tools"}}


def test_parametres_d_un_role_voyage_est_une_erreur():
    from services.ai.modeles import parametres
    with pytest.raises(ValueError, match="MODELE_PLONGEMENT"):
        parametres("MODELE_PLONGEMENT")


# ── 6. Les tarifs ────────────────────────────────────────────────────────────────────────────────────────────────────

def test_tarifs_des_modeles_existants():
    """Les tarifs des trois modèles d'avant la couche (entrée, sortie, lecture, écriture du cache), figés en clair
    depuis que `couts_ia` ne garde plus sa propre table (tranche 1-4)."""
    from config import modeles_ia
    from services.ai.modeles import tarif
    TARIFS = {HAIKU_45: (1.00, 5.00, 0.10, 1.25), SONNET_46: (3.00, 15.00, 0.10, 1.25),
              SONNET_55: (2.00, 10.00, 0.05, 1.25)}    # lecture du cache de Sonnet 5.5 : 0,05 × (tranche 1-5)
    assert {HAIKU_45, SONNET_46, SONNET_55} <= set(modeles_ia.MODELES)
    for modele, attendu in TARIFS.items():
        assert tuple(tarif(modele)) == attendu, modele
        assert tuple(tarif(modele, jetons_requete=500_000)) == attendu, modele    # pas de palier pour eux


def test_tarif_porte_des_noms():
    from services.ai.modeles import tarif
    t = tarif(SONNET_46)
    assert (t.entree, t.sortie, t.facteur_lecture_cache, t.facteur_ecriture_cache) == (3.00, 15.00, 0.10, 1.25)


def test_tarif_haiku_55_palier_de_part_et_d_autre_de_100_000_jetons():
    from services.ai.modeles import tarif
    bas = (0.10, 0.50, 0.10, 1.25)
    haut = (0.50, 2.50, 0.10, 1.25)
    assert tuple(tarif(HAIKU_55)) == bas
    assert tuple(tarif(HAIKU_55, jetons_requete=0)) == bas
    assert tuple(tarif(HAIKU_55, jetons_requete=100_000)) == bas        # « up to 100,000 tokens »
    assert tuple(tarif(HAIKU_55, jetons_requete=100_001)) == haut       # « over 100,000 tokens »
    # Les prix absolus du cache de la page officielle : écriture 5 min 0,125 / 0,625 ; lecture 0,01 / 0,05.
    t_bas, t_haut = tarif(HAIKU_55), tarif(HAIKU_55, jetons_requete=200_000)
    assert t_bas.entree * t_bas.facteur_ecriture_cache == pytest.approx(0.125)
    assert t_bas.entree * t_bas.facteur_lecture_cache == pytest.approx(0.01)
    assert t_haut.entree * t_haut.facteur_ecriture_cache == pytest.approx(0.625)
    assert t_haut.entree * t_haut.facteur_lecture_cache == pytest.approx(0.05)


def test_tarif_d_un_modele_inconnu_leve():
    from services.ai.modeles import ModeleSansTarif, tarif
    with pytest.raises(ModeleSansTarif, match="claude-inconnu"):
        tarif("claude-inconnu")


def test_opus_4_7_n_est_pas_dans_la_table():
    from config import modeles_ia
    assert "claude-opus-4-7" not in modeles_ia.MODELES


def test_particularites_par_modele():
    from config import modeles_ia
    m = modeles_ia.MODELES
    assert m[SONNET_46]["temperature_acceptee"] is True and m[SONNET_46]["reflexion"] is None
    assert m[HAIKU_45]["temperature_acceptee"] is True and m[HAIKU_45]["reflexion"] is None
    assert m[SONNET_55]["temperature_acceptee"] is False and m[SONNET_55]["reflexion"] == {"type": "between_tools"}
    assert m[HAIKU_55]["temperature_acceptee"] is False and m[HAIKU_55]["reflexion"] == {"type": "disabled"}


# ── 7. Le fichier de configuration : des données seules ──────────────────────────────────────────────────────────────

def test_config_modeles_ia_ne_contient_que_des_donnees():
    arbre = ast.parse((BACKEND / "config" / "modeles_ia.py").read_text(encoding="utf-8"))
    interdits = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef, ast.Import, ast.ImportFrom)
    trouves = [type(n).__name__ for n in ast.walk(arbre) if isinstance(n, interdits)]
    assert trouves == []
