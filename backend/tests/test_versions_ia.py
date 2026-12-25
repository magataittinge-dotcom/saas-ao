"""Les versions de modèles adoptées ou écartées en service (table `versions_ia`), telles que la couche de choix les lit."""
import asyncio
import importlib.util
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from config import get_settings, modeles_ia
from models.version_ia import ADOPTEE, ECARTEE, VersionIA
from routers import analysis, memoire
from services import couts_ia, jetons
from services.ai import appels, modeles
from tests.test_appels_ia import BACKEND, dit, service  # noqa: F401
from tests.test_purge_ao_audit_9 import moteur  # noqa: F401

ROLES_SONNET = [role for role, fiche in modeles_ia.ROLES.items() if fiche.get("famille") == "sonnet"]
EN_SERVICE, PRECEDENT, ANCIEN = modeles.versions("sonnet")
NOUVEAU = "claude-sonnet-5-7"
FICHE = {"famille": "sonnet", "sorti_le": "2027-01-20", "entree": 1.8, "sortie": 9.0, "facteur_lecture_cache": 0.05,
         "facteur_ecriture_cache": 1.25, "palier": None, "temperature_acceptee": False, "reflexion": "effort"}
UN_MILLION = {"input_tokens": 1_000_000, "output_tokens": 1_000_000}


@pytest.fixture(autouse=True)
def _aucune_variable(monkeypatch):
    for role in modeles_ia.ROLES:
        monkeypatch.delenv(role, raising=False)
    monkeypatch.setattr(get_settings(), "MEMOIRE_MODELE", "", raising=False)


@pytest.fixture
def decider(db_session):
    """Écrit une décision comme la veille l'écrit, et la fait lire tout de suite."""
    def _decider(modele=NOUVEAU, etat=ADOPTEE, fiche=FICHE, relire=True):
        db_session.merge(VersionIA(id=modele, famille="sonnet", etat=etat, fiche=fiche, motif="essai"))
        db_session.commit()
        if relire:
            modeles.rafraichir(tout_de_suite=True)
    return _decider


def _servent():
    return {role: modeles.modele_pour(role) for role in modeles.roles_anthropic()}


# ── Quelle version sert ──────────────────────────────────────────────────────────────────────────────────────────────

def test_une_version_adoptee_sert_toute_sa_famille_et_l_ancienne_prend_le_relais(decider):
    avant = _servent()
    decider()
    assert _servent() == {**avant, **{role: NOUVEAU for role in ROLES_SONNET}}
    assert modeles.versions("sonnet") == (NOUVEAU, EN_SERVICE, PRECEDENT, ANCIEN)
    demande = modeles.parametres("MODELE_REDACTION", temperature=0, sortie=100)
    assert demande == {"model": NOUVEAU, "max_tokens": 24_100, "extra_body": {"output_config": {"effort": "medium"}}}
    assert modeles.parametres("MODELE_REDACTION", secours=True)["model"] == EN_SERVICE
    assert couts_ia.calculer(NOUVEAU, UN_MILLION)[0] == pytest.approx(10.8)


def test_une_variable_de_role_l_emporte_sur_la_version_adoptee(decider, monkeypatch):
    monkeypatch.setenv("MODELE_REDACTION", PRECEDENT)
    decider()
    assert modeles.modele_pour("MODELE_REDACTION") == PRECEDENT and modeles.modele_pour("MODELE_ANALYSE_FIN") == NOUVEAU


def test_une_version_plus_ancienne_que_celle_du_fichier_ne_reprend_pas_sa_place(decider):
    """Un déploiement a apporté une version plus récente que celle adoptée avant lui."""
    decider(fiche={**FICHE, "sorti_le": "2026-11-30"})
    assert modeles.versions("sonnet") == (EN_SERVICE, NOUVEAU, PRECEDENT, ANCIEN)


def test_une_fiche_du_fichier_l_emporte_sur_celle_de_la_table(decider):
    decider(EN_SERVICE)
    assert modeles.tarif(EN_SERVICE).entree == modeles_ia.MODELES[EN_SERVICE]["entree"]


@pytest.mark.parametrize("fiche", [FICHE, None])
def test_une_version_ecartee_ne_sert_plus_mais_son_tarif_reste_connu(decider, fiche):
    decider()
    decider(etat=ECARTEE, fiche=fiche)
    assert modeles.versions("sonnet") == (EN_SERVICE, PRECEDENT, ANCIEN)
    if fiche:           # une analyse en cours la termine, et son coût se compte encore
        assert modeles.tarif(NOUVEAU).sortie == 9.0


def test_une_version_ecartee_se_force_encore_par_sa_variable(decider, monkeypatch):
    decider(etat=ECARTEE)
    monkeypatch.setenv("MODELE_REDACTION", NOUVEAU)
    assert modeles.modele_pour("MODELE_REDACTION") == NOUVEAU
    assert modeles.parametres("MODELE_REDACTION", secours=True)["model"] == EN_SERVICE


def test_la_version_du_fichier_s_ecarte_aussi_et_jamais_toutes(decider):
    decider(EN_SERVICE, ECARTEE, None)
    assert modeles.versions("sonnet") == (PRECEDENT, ANCIEN) and set(_servent()[r] for r in ROLES_SONNET) == {PRECEDENT}
    decider(PRECEDENT, ECARTEE, None), decider(ANCIEN, ECARTEE, None)
    assert modeles.versions("sonnet") == (EN_SERVICE, PRECEDENT, ANCIEN), "une famille n'est jamais vide"


@pytest.mark.parametrize("abimee", [
    {**FICHE, "entree": 0}, {**FICHE, "sortie": "cher"}, {**FICHE, "sorti_le": "bientôt"}, {**FICHE, "facteur_lecture_cache": 1.5},
    {k: v for k, v in FICHE.items() if k != "sortie"}, {**FICHE, "autre": 1}, {**FICHE, "palier": {"entree": 1}}, {}, "texte"])
def test_une_fiche_illisible_ne_sert_jamais(decider, abimee, caplog):
    decider("claude-sonnet-5-8", fiche={**FICHE, "sorti_le": "2027-03-01"})
    with caplog.at_level(logging.ERROR, logger="services.ai.modeles"):
        decider(fiche=abimee)
    assert modeles.versions("sonnet") == ("claude-sonnet-5-8", EN_SERVICE, PRECEDENT, ANCIEN)
    assert [r.getMessage() for r in caplog.records] == [
        f"Versions d'IA : la fiche de {NOUVEAU} est illisible dans la table versions_ia, il ne sert pas."]


# ── La relecture de la table ─────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def horloge(monkeypatch):
    """L'heure que lit la couche de choix ; `nombre` de lectures de la table."""
    h = SimpleNamespace(heure=1_000.0, lectures=0)
    lire = modeles._lire_la_table

    def compter():
        h.lectures += 1
        return lire()
    monkeypatch.setattr(modeles, "time", SimpleNamespace(monotonic=lambda: h.heure))
    monkeypatch.setattr(modeles, "_a_relire_apres", 0.0)
    monkeypatch.setattr(modeles, "_lire_la_table", compter)
    return h


def test_la_table_se_relit_au_plus_une_fois_par_minute(decider, horloge):
    modeles.rafraichir(), modeles.rafraichir()
    decider(relire=False)
    horloge.heure += 59
    modeles.rafraichir()
    assert horloge.lectures == 1 and modeles.modele_pour("MODELE_REDACTION") == EN_SERVICE
    horloge.heure += 1
    modeles.rafraichir()
    assert horloge.lectures == 2 and modeles.modele_pour("MODELE_REDACTION") == NOUVEAU


def test_un_appel_au_modele_relit_la_table(service, decider, horloge):  # noqa: F811
    decider(relire=False)
    service.reponses = [dit("utile"), dit("utile")]
    assert appels.repondre("MODELE_REDACTION", "s", "m", 100, "essai").modele == NOUVEAU
    decider(etat=ECARTEE, relire=False)
    horloge.heure += 60
    assert appels.repondre("MODELE_REDACTION", "s", "m", 100, "essai").modele == EN_SERVICE


def test_sans_la_base_le_dernier_etat_connu_sert(decider, horloge, monkeypatch, caplog):
    decider()
    monkeypatch.setattr(modeles, "_lire_la_table", lambda: (_ for _ in ()).throw(sa.exc.OperationalError("SELECT 'secret'", {}, Exception("base arrêtée"))))
    horloge.heure += 3600
    with caplog.at_level(logging.WARNING, logger="services.ai.modeles"):
        modeles.rafraichir(), modeles.rafraichir()
    assert modeles.modele_pour("MODELE_REDACTION") == NOUVEAU
    assert len(caplog.records) == 1 and "secret" not in caplog.text, "redite au plus une fois par minute, sans la requête"
    assert modeles.verifier_configuration()["MODELE_REDACTION"] == NOUVEAU


def test_une_lecture_lente_ne_fait_attendre_personne(horloge, monkeypatch):
    commence, finir = threading.Event(), threading.Event()

    def lente():
        commence.set()
        assert finir.wait(10)
        return modeles._EnService()
    monkeypatch.setattr(modeles, "_lire_la_table", lente)
    fil = threading.Thread(target=modeles.rafraichir)
    fil.start()
    try:
        assert commence.wait(10)
        horloge.heure += 3600           # la minute est passée : ce fil voudrait relire, un autre le fait déjà
        debut = time.monotonic()
        modeles.rafraichir()
        assert time.monotonic() - debut < 1
    finally:
        finir.set(), fil.join(10)
    modeles.rafraichir()
    assert modeles._a_relire_apres == horloge.heure + modeles.FRAICHEUR_S, "le verrou est rendu"


# ── Un travail, une version ──────────────────────────────────────────────────────────────────────────────────────────

def test_un_travail_garde_sa_version_jusqu_au_bout_dans_tous_ses_fils(decider):
    def version():
        return modeles.modele_pour("MODELE_REDACTION")

    async def dans_un_fil():
        return await asyncio.to_thread(version)
    with modeles.figer(), ThreadPoolExecutor(1) as fils:
        decider()
        assert {version(), asyncio.run(dans_un_fil()), fils.submit(jetons.transmettre(version)).result()} == {EN_SERVICE}
        assert ThreadPoolExecutor(1).submit(version).result() == NOUVEAU, "les autres travaux ont déjà la nouvelle"
    assert version() == NOUVEAU


@pytest.mark.parametrize("module,travail", [(analysis, "_run_analysis_job"), (memoire, "_run_memoire_job"), (memoire, "_run_refaire_job")])
def test_l_analyse_le_memoire_et_refaire_figent_leur_version(module, travail, decider, monkeypatch, horloge):
    vues = []

    def corps(*_, **__):
        vues.append(modeles.modele_pour("MODELE_REDACTION"))
        decider(etat=ECARTEE)
        vues.append(modeles.modele_pour("MODELE_REDACTION"))
    monkeypatch.setattr(module, f"{travail}_corps", corps)
    decider(relire=False)
    getattr(module, travail)(project_id="p", org_id=None)
    assert vues == [NOUVEAU, NOUVEAU] and modeles.modele_pour("MODELE_REDACTION") == EN_SERVICE


# ── L'examen ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_une_version_imposee_repond_seule_a_tous_les_roles(service, monkeypatch):  # noqa: F811
    monkeypatch.setenv("MODELE_REDACTION", PRECEDENT)
    monkeypatch.setattr(get_settings(), "MEMOIRE_MODELE", PRECEDENT, raising=False)
    avant = _servent()
    with modeles.imposer(NOUVEAU, FICHE):
        assert set(_servent().values()) == {NOUVEAU} and modeles.tarif(NOUVEAU).entree == 1.8
        assert modeles.modele_pour("MODELE_PLONGEMENT") == modeles_ia.ROLES["MODELE_PLONGEMENT"]["defaut"]
        assert not modeles.a_un_secours("MODELE_REDACTION")
        service.reponses = [dit("", "refusal")]
        with pytest.raises(appels.Refus):
            appels.repondre("MODELE_REDACTION", "s", "m", 100, "essai")
    assert service.modeles == [NOUVEAU], "personne ne répond à sa place"
    assert _servent() == avant and NOUVEAU not in modeles.versions("sonnet")


# ── La table ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_la_migration_0050_cree_puis_retire_la_table(moteur):  # noqa: F811
    spec = importlib.util.spec_from_file_location("m0050", BACKEND / "alembic/versions/0050_versions_ia.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)

    def jouer(fonction):
        with moteur.begin() as c, Operations.context(MigrationContext.configure(c)):
            fonction()

    def colonnes():
        inspecteur = sa.inspect(moteur)
        return {c["name"]: c["nullable"] for c in inspecteur.get_columns("versions_ia")} if inspecteur.has_table("versions_ia") else None
    du_modele = colonnes()
    jouer(m.downgrade), jouer(m.downgrade)
    assert colonnes() is None
    jouer(m.upgrade), jouer(m.upgrade)
    assert colonnes() == du_modele and du_modele["fiche"] and not du_modele["motif"]
