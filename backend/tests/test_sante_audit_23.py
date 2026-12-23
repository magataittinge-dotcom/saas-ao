"""Audit de décembre, point 23 — `/api/health` dit la vérité à une sonde.

Avant : base morte → 200 avec `status: degraded`. La sonde documentée (`curl -f … || mail`) ne lit que le code HTTP :
elle n'alertait jamais. Redis et les tâches planifiées (échéances du coffre-fort, purge des AO supprimés, suppressions
de comptes échues, veille) n'étaient pas regardés : arrêtés, rien ne le disait.

Après : 503 dès que la base ne répond pas ; hors DEBUG, 503 aussi quand Redis ne répond pas ou que les tâches
planifiées n'ont plus donné de battement depuis 15 minutes. `/api/health/live` répond tant que le processus vit, sans
rien interroger."""
import os
import re
import subprocess
import time
from pathlib import Path

import pytest

from config import get_settings
from services import sante

RACINE = Path(__file__).resolve().parents[2]
OUVRIR_REEL = sante._ouvrir          # le vrai client Redis, pour les deux tests qui le disent
DEPUIS_REEL = sante._depuis_le_demarrage
PUBLIC_EN_DEBUG = {"status", "db"}
PUBLIC = {"status", "db", "redis", "celery"}
DETAIL = {"version", "uptime_seconds", "disk_free_gb", "ai_api_configured", "stripe_configured"}


class FauxRedis:
    """Le Redis de la sonde : la valeur du battement, ou une panne à chaque commande."""

    def __init__(self, battement=None, panne=None):
        self.valeurs = {} if battement is None else {sante.CLE_BATTEMENT: battement}
        self.panne = panne
        self.ferme = False

    def get(self, cle):
        if self.panne:
            raise self.panne
        return self.valeurs.get(cle)

    def set(self, cle, valeur):
        if self.panne:
            raise self.panne
        self.valeurs[cle] = valeur

    def close(self):
        self.ferme = True


def _interdit(*a, **k):
    raise AssertionError("rien ne doit être interrogé ici")


@pytest.fixture(autouse=True)
def _memoire_vide(monkeypatch):
    """Le dernier battement vu et l'heure de démarrage vivent dans le processus : chaque test repart sans battement
    connu, avec une API démarrée depuis une heure. Aucun test ne touche un vrai Redis sans le dire."""
    monkeypatch.setattr(sante, "_dernier_battement", None)
    monkeypatch.setattr(sante, "_en_panne", set())
    monkeypatch.setattr(sante, "_depuis_le_demarrage", lambda: 3600.0)
    monkeypatch.setattr(sante, "_ouvrir", _interdit)


@pytest.fixture
def hors_debug(monkeypatch):
    monkeypatch.setattr(get_settings(), "DEBUG", False)


def _poser(monkeypatch, faux):
    monkeypatch.setattr(sante, "_ouvrir", lambda: faux)
    return faux


def _base_morte(monkeypatch):
    import main

    class _Moteur:
        def connect(self):
            raise RuntimeError("base injoignable")

    monkeypatch.setattr(main, "engine", _Moteur())


# ── 1. La base ────────────────────────────────────────────────────────────────────────────────────────────────────

def test_base_morte_503(client, monkeypatch):
    """Le constat de l'audit : `curl -f` ne voit une panne que si le code n'est pas 2xx."""
    _base_morte(monkeypatch)
    r = client.get("/api/health")
    assert r.status_code == 503
    assert r.json() == {"status": "degraded", "db": "down"}


def test_en_debug_ni_redis_ni_taches_planifiees_ne_sont_regardes(client):
    """En développement et en test, il n'y a ni Redis ni worker (le limiteur de débit y compte en mémoire) : la sonde
    reste celle de la base, sinon le banc et les tests de bout en bout n'auraient jamais de 200."""
    assert get_settings().DEBUG is True
    r = client.get("/api/health")            # `_ouvrir` lève s'il est appelé (fixture)
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "db": "up"}


# ── 2. Hors DEBUG : Redis et les tâches planifiées ────────────────────────────────────────────────────────────────

def test_tout_repond_200(client, hors_debug, monkeypatch):
    faux = _poser(monkeypatch, FauxRedis(battement=str(time.time() - 120)))
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "db": "up", "redis": "up", "celery": "up"}
    assert faux.ferme, "la connexion de la sonde reste ouverte"


@pytest.mark.parametrize("panne", [ConnectionError("connexion refusée"), TimeoutError("pas de réponse"),
                                   RuntimeError("mot de passe refusé")])
def test_redis_injoignable_503(client, hors_debug, monkeypatch, panne):
    faux = _poser(monkeypatch, FauxRedis(panne=panne))
    r = client.get("/api/health")
    assert r.status_code == 503
    assert r.json() == {"status": "degraded", "db": "up", "redis": "down", "celery": "down"}
    assert faux.ferme


def test_taches_planifiees_arretees_503(client, hors_debug, monkeypatch):
    """Redis répond, mais le dernier battement a une heure : le beat ou le worker ne tourne plus."""
    _poser(monkeypatch, FauxRedis(battement=str(time.time() - 3600)))
    r = client.get("/api/health")
    assert r.status_code == 503
    assert r.json() == {"status": "degraded", "db": "up", "redis": "up", "celery": "down"}


def test_jamais_de_battement_503_une_fois_le_delai_de_demarrage_passe(client, hors_debug, monkeypatch):
    _poser(monkeypatch, FauxRedis())
    r = client.get("/api/health")
    assert r.status_code == 503
    assert r.json()["celery"] == "down"


def test_api_tout_juste_demarree_le_premier_battement_peut_attendre(client, hors_debug, monkeypatch):
    """La mise en ligne relance tout puis lit `/api/health` trois secondes après (`curl -f` de deploy.sh) : sur un
    serveur neuf, le premier battement n'arrive qu'une période plus tard. Pas de 503 pour autant."""
    monkeypatch.setattr(sante, "_depuis_le_demarrage", lambda: 3.0)
    _poser(monkeypatch, FauxRedis())
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "db": "up", "redis": "up", "celery": "starting"}


def test_base_et_redis_morts_les_deux_sont_dits(client, hors_debug, monkeypatch):
    _base_morte(monkeypatch)
    _poser(monkeypatch, FauxRedis(panne=ConnectionError("connexion refusée")))
    r = client.get("/api/health")
    assert r.status_code == 503
    assert r.json() == {"status": "degraded", "db": "down", "redis": "down", "celery": "down"}


def test_le_detail_reste_reserve_au_jeton_ops(client, hors_debug, monkeypatch):
    monkeypatch.setattr(get_settings(), "METRICS_TOKEN", "s3cr3t-ops")
    _poser(monkeypatch, FauxRedis(battement=str(time.time() - 120)))
    sans = client.get("/api/health")
    assert sans.status_code == 200 and set(sans.json()) == PUBLIC
    mauvais = client.get("/api/health", headers={"Authorization": "Bearer mauvais"})
    assert mauvais.status_code == 200 and set(mauvais.json()) == PUBLIC
    avec = client.get("/api/health", headers={"Authorization": "Bearer s3cr3t-ops"})
    assert avec.status_code == 200
    assert set(avec.json()) == PUBLIC | DETAIL | {"celery_heartbeat_age_seconds"}
    assert 119 <= avec.json()["celery_heartbeat_age_seconds"] <= 130


def test_en_panne_le_jeton_ops_donne_le_detail_et_le_503(client, hors_debug, monkeypatch):
    monkeypatch.setattr(get_settings(), "METRICS_TOKEN", "s3cr3t-ops")
    _poser(monkeypatch, FauxRedis())
    sans = client.get("/api/health")
    assert sans.status_code == 503 and set(sans.json()) == PUBLIC
    avec = client.get("/api/health", headers={"Authorization": "Bearer s3cr3t-ops"})
    assert avec.status_code == 503
    assert avec.json()["celery"] == "down" and avec.json()["celery_heartbeat_age_seconds"] is None
    assert set(avec.json()) == PUBLIC | DETAIL | {"celery_heartbeat_age_seconds"}


def test_en_debug_le_detail_ne_parle_pas_du_battement(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "METRICS_TOKEN", "s3cr3t-ops")
    avec = client.get("/api/health", headers={"Authorization": "Bearer s3cr3t-ops"})
    assert set(avec.json()) == PUBLIC_EN_DEBUG | DETAIL


# ── 3. Ce qu'une sonde attend d'une route de santé ────────────────────────────────────────────────────────────────

def test_jamais_gardee_en_cache(client, monkeypatch):
    assert client.get("/api/health").headers["cache-control"] == "no-store"
    assert client.get("/api/health/live").headers["cache-control"] == "no-store"
    _base_morte(monkeypatch)
    assert client.get("/api/health").headers["cache-control"] == "no-store"


def test_une_sonde_en_head_lit_le_meme_code(client, monkeypatch):
    """Des services de surveillance interrogent en HEAD : un 405 les ferait alerter sans raison."""
    assert client.head("/api/health").status_code == 200
    assert client.head("/api/health/live").status_code == 200
    _base_morte(monkeypatch)
    assert client.head("/api/health").status_code == 503


@pytest.mark.parametrize("chemin", ["/api/health", "/api/health/live"])
@pytest.mark.parametrize("methode", ["GET", "HEAD"])
def test_les_sondes_ne_sont_jamais_limitees(chemin, methode):
    from slowapi.middleware import _get_route_name

    from main import app
    from services.rate_limit import endpoint_de_la_requete, limiter

    scope = {"type": "http", "method": methode, "path": chemin, "root_path": "", "query_string": b"", "headers": []}
    route = endpoint_de_la_requete(app, scope)
    assert route is not None, "route non trouvée"
    assert _get_route_name(route) in limiter._exempt_routes


# ── 4. Vivant : le processus répond, rien d'autre ─────────────────────────────────────────────────────────────────

def test_vivant_repond_sans_rien_interroger(client, hors_debug, monkeypatch):
    """Base morte et Redis mort : `/api/health/live` répond 200. C'est ce qui sépare « l'API est arrêtée » de « une
    dépendance est en panne »."""
    import main

    _base_morte(monkeypatch)
    monkeypatch.setattr(main, "_base_repond", _interdit)
    monkeypatch.setattr(sante, "sonder", _interdit)
    r = client.get("/api/health/live")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}
    assert client.get("/api/health/live", headers={"Authorization": "Bearer n-importe"}).json() == {"status": "ok"}


# ── 5. La sonde elle-même (services/sante.py) ─────────────────────────────────────────────────────────────────────

T0 = 1_800_000_000.0        # une heure quelconque, loin de toute borne


def _sonder(monkeypatch, faux, maintenant=T0, depuis=3600.0):
    """Une sonde à l'heure `maintenant`, l'API ayant démarré depuis `depuis` secondes."""
    monkeypatch.setattr(sante, "_depuis_le_demarrage", lambda: depuis)
    _poser(monkeypatch, faux)
    return sante.sonder(maintenant=maintenant)


def test_les_delais_laissent_trois_battements(monkeypatch):
    assert sante.RETARD_MAX_S >= 3 * sante.PERIODE_BATTEMENT_S
    assert sante.DELAI_REDIS_S <= 1.0, "la sonde ne doit pas rester pendue sur un Redis muet"


@pytest.mark.parametrize("age, attendu", [(0, "up"), (299, "up"), (899, "up"), (900, "down"), (86400, "down")])
def test_un_battement_vaut_quinze_minutes(monkeypatch, age, attendu):
    sondes = _sonder(monkeypatch, FauxRedis(battement=str(T0 - age)))
    assert sondes == sante.Sondes(redis="up", celery=attendu, age_battement_s=age)


@pytest.mark.parametrize("avance", [1, 60, 300])
def test_un_battement_un_peu_en_avance_reste_un_battement_recent(monkeypatch, avance):
    """Horloge du serveur reculée de quelques minutes entre l'écriture et la lecture : pas de fausse alerte."""
    sondes = _sonder(monkeypatch, FauxRedis(battement=str(T0 + avance)))
    assert sondes == sante.Sondes(redis="up", celery="up", age_battement_s=0)


def test_un_battement_tres_en_avance_est_ecarte_puis_remplace(monkeypatch):
    """Horloge reculée d'un jour : gardé, ce battement « de demain » ferait dire « up » un jour entier, worker arrêté
    ou non. Il est écarté, de Redis comme de la mémoire du processus, et le battement suivant reprend la main."""
    assert _sonder(monkeypatch, FauxRedis(battement=str(T0 + 86400)), maintenant=T0 + 86400).celery == "up"
    recule = _sonder(monkeypatch, FauxRedis(battement=str(T0 + 86400)), maintenant=T0)
    assert recule == sante.Sondes(redis="up", celery="down", age_battement_s=None)
    sans_cle = _sonder(monkeypatch, FauxRedis(), maintenant=T0)
    assert sans_cle.age_battement_s is None, "la mémoire du processus a gardé l'heure écartée"
    suivant = _sonder(monkeypatch, FauxRedis(battement=str(T0 + 10)), maintenant=T0 + 20)
    assert suivant == sante.Sondes(redis="up", celery="up", age_battement_s=10)


def test_le_delai_de_demarrage_ne_suit_pas_l_horloge_du_serveur(monkeypatch):
    """API démarrée depuis 1 000 s, horloge du serveur remise à zéro : le délai de démarrage est passé quand même. Il
    se compte sur l'horloge qui ne recule jamais (`time.monotonic`)."""
    monkeypatch.setattr(sante, "_depuis_le_demarrage", DEPUIS_REEL)
    _poser(monkeypatch, FauxRedis())
    monkeypatch.setattr(sante, "_demarrage", time.monotonic() - 1000)
    assert sante.sonder(maintenant=0.0) == sante.Sondes(redis="up", celery="down", age_battement_s=None)
    monkeypatch.setattr(sante, "_demarrage", time.monotonic() - 10)
    assert sante.sonder(maintenant=0.0).celery == "starting"


@pytest.mark.parametrize("valeur", ["", "pas-une-heure", "nan", "inf", "-inf", b"\xff", "12:30"])
def test_une_valeur_illisible_vaut_absence_de_battement(monkeypatch, valeur):
    sondes = _sonder(monkeypatch, FauxRedis(battement=valeur))
    assert sondes == sante.Sondes(redis="up", celery="down", age_battement_s=None)


@pytest.mark.parametrize("depuis, attendu", [(0, "starting"), (899, "starting"), (900, "down")])
def test_sans_battement_le_demarrage_donne_quinze_minutes(monkeypatch, depuis, attendu):
    sondes = _sonder(monkeypatch, FauxRedis(), depuis=depuis)
    assert sondes == sante.Sondes(redis="up", celery=attendu, age_battement_s=None)


def test_un_vieux_battement_et_une_api_tout_juste_demarree(monkeypatch):
    """Serveur éteint une heure puis rallumé : Redis a gardé l'ancien battement, le suivant arrive dans la minute."""
    sondes = _sonder(monkeypatch, FauxRedis(battement=str(T0 - 3600)), depuis=5)
    assert sondes == sante.Sondes(redis="up", celery="starting", age_battement_s=3600)


def test_redis_redemarre_sans_sa_memoire_le_battement_deja_vu_compte(monkeypatch):
    """Redis relancé à vide : la clé manque jusqu'au battement suivant (5 minutes au plus). Le processus a vu le
    battement précédent : pas de fausse alerte."""
    assert _sonder(monkeypatch, FauxRedis(battement=str(T0 - 100))).celery == "up"
    apres = _sonder(monkeypatch, FauxRedis(), maintenant=T0 + 200)
    assert apres == sante.Sondes(redis="up", celery="up", age_battement_s=300)
    trop_tard = _sonder(monkeypatch, FauxRedis(), maintenant=T0 + 800)
    assert trop_tard == sante.Sondes(redis="up", celery="down", age_battement_s=900)


def test_redis_injoignable_le_battement_deja_vu_compte(monkeypatch):
    """La panne est celle de Redis, pas du worker : on ne dit pas les deux tant que le dernier battement est récent."""
    assert _sonder(monkeypatch, FauxRedis(battement=str(T0 - 100))).celery == "up"
    pendant = _sonder(monkeypatch, FauxRedis(panne=ConnectionError("refusée")), maintenant=T0 + 60)
    assert pendant == sante.Sondes(redis="down", celery="up", age_battement_s=160)
    plus_tard = _sonder(monkeypatch, FauxRedis(panne=ConnectionError("refusée")), maintenant=T0 + 1000)
    assert plus_tard == sante.Sondes(redis="down", celery="down", age_battement_s=1100)


def test_un_battement_plus_ancien_que_celui_deja_vu_ne_fait_pas_reculer(monkeypatch):
    """Redis relancé sur une sauvegarde d'il y a une heure : le battement vu depuis par le processus reste le bon."""
    assert _sonder(monkeypatch, FauxRedis(battement=str(T0 - 10))).celery == "up"
    sondes = _sonder(monkeypatch, FauxRedis(battement=str(T0 - 3600)), maintenant=T0 + 60)
    assert sondes == sante.Sondes(redis="up", celery="up", age_battement_s=70)


def test_une_adresse_redis_illisible_ne_leve_pas(monkeypatch):
    def _ouvrir():
        raise ValueError("Redis URL must specify one of the following schemes")

    monkeypatch.setattr(sante, "_ouvrir", _ouvrir)
    assert sante.sonder(maintenant=T0) == sante.Sondes(redis="down", celery="down", age_battement_s=None)


def _journal(caplog) -> list[tuple[str, str]]:
    return [(r.levelname, r.getMessage()) for r in caplog.records if r.name == "services.sante"]


def test_la_panne_de_redis_est_au_journal_sans_son_adresse(monkeypatch, caplog):
    monkeypatch.setattr(get_settings(), "REDIS_URL", "redis://:motdepasse-secret@10.1.2.3:6379/0", raising=False)
    monkeypatch.setattr(sante, "_dernier_battement", T0 - 10)      # les tâches planifiées, elles, vont bien
    with caplog.at_level("INFO"):
        panne = ConnectionError("Error 111 connecting to 10.1.2.3:6379 motdepasse-secret")
        _sonder(monkeypatch, FauxRedis(panne=panne))
    (niveau, ligne), = _journal(caplog)
    assert niveau == "ERROR" and "Redis ne répond pas (ConnectionError)" in ligne
    assert "motdepasse-secret" not in caplog.text and "10.1.2.3" not in caplog.text


def test_une_ligne_par_changement_pas_par_appel(monkeypatch, caplog):
    """La sonde est appelée chaque minute, par n'importe qui : une panne d'une heure ne doit pas écrire soixante
    lignes, ni laisser quelqu'un remplir le journal."""
    panne = FauxRedis(panne=TimeoutError("pas de réponse"))
    with caplog.at_level("INFO"):
        assert _sonder(monkeypatch, FauxRedis(battement=str(T0 - 10))).redis == "up"
        assert _journal(caplog) == [], "rien à dire tant que tout répond"
        for seconde in (0, 60, 120):
            _sonder(monkeypatch, panne, maintenant=T0 + seconde)
        assert [niveau for niveau, _ in _journal(caplog)] == ["ERROR"]
        _sonder(monkeypatch, FauxRedis(battement=str(T0 + 170)), maintenant=T0 + 180)
        _sonder(monkeypatch, FauxRedis(battement=str(T0 + 170)), maintenant=T0 + 240)
    assert [niveau for niveau, _ in _journal(caplog)] == ["ERROR", "WARNING"]
    assert "Redis répond de nouveau" in _journal(caplog)[1][1]


def test_l_arret_des_taches_planifiees_est_au_journal_avec_son_age(monkeypatch, caplog):
    with caplog.at_level("INFO"):
        _sonder(monkeypatch, FauxRedis(battement=str(T0 - 1260)))            # 21 minutes
        _sonder(monkeypatch, FauxRedis(battement=str(T0 - 1260)), maintenant=T0 + 60)
        assert _journal(caplog) == [("ERROR", _journal(caplog)[0][1])]
        assert "plus de battement des tâches planifiées depuis 21 min" in _journal(caplog)[0][1]
        _sonder(monkeypatch, FauxRedis(battement=str(T0 + 100)), maintenant=T0 + 120)
    assert _journal(caplog)[1] == ("WARNING", "Santé : les tâches planifiées battent de nouveau.")
    assert len(_journal(caplog)) == 2


def test_jamais_de_battement_le_journal_le_dit_une_fois_le_delai_passe(monkeypatch, caplog):
    with caplog.at_level("INFO"):
        _sonder(monkeypatch, FauxRedis(), depuis=30)
        assert _journal(caplog) == [], "au démarrage, l'attente du premier battement n'est pas une panne"
        _sonder(monkeypatch, FauxRedis(), depuis=901)
    (niveau, ligne), = _journal(caplog)
    assert niveau == "ERROR" and "depuis le démarrage" in ligne


def test_marquer_ecrit_l_heure_et_ferme(monkeypatch):
    faux = _poser(monkeypatch, FauxRedis())
    assert sante.marquer_battement(maintenant=T0) == T0
    assert float(faux.valeurs[sante.CLE_BATTEMENT]) == T0
    assert faux.ferme
    assert _sonder(monkeypatch, faux, maintenant=T0 + 30) == sante.Sondes(redis="up", celery="up", age_battement_s=30)


def test_marquer_leve_quand_redis_refuse(monkeypatch):
    """La tâche doit échouer au grand jour (journal du worker) : un battement avalé en silence cacherait la panne."""
    faux = _poser(monkeypatch, FauxRedis(panne=RuntimeError("OOM command not allowed")))
    with pytest.raises(RuntimeError):
        sante.marquer_battement()
    assert faux.ferme


def test_le_client_de_la_sonde_n_attend_jamais_plus_d_une_seconde(monkeypatch):
    """Un Redis qui accepte la connexion puis se tait, ou une adresse qui ne répond pas : sans ces deux délais, la
    sonde resterait pendue, et la surveillance avec elle."""
    monkeypatch.setattr(get_settings(), "REDIS_URL", "redis://127.0.0.1:1/0", raising=False)
    client = OUVRIR_REEL()
    try:
        reglages = client.connection_pool.connection_kwargs
        assert reglages["socket_connect_timeout"] == reglages["socket_timeout"] == sante.DELAI_REDIS_S
        assert reglages["decode_responses"] is True
    finally:
        client.close()


def test_un_redis_arrete_est_vu_en_moins_de_trois_secondes(monkeypatch):
    """Le vrai client, sur une adresse où rien n'écoute."""
    monkeypatch.setattr(sante, "_ouvrir", OUVRIR_REEL)
    monkeypatch.setattr(get_settings(), "REDIS_URL", "redis://127.0.0.1:1/0", raising=False)
    debut = time.monotonic()
    sondes = sante.sonder()
    assert sondes == sante.Sondes(redis="down", celery="down", age_battement_s=None)
    assert time.monotonic() - debut < 3


@pytest.mark.skipif(not os.environ.get("SYNORIX_TEST_REDIS_URL"),
                    reason="Redis jetable requis (SYNORIX_TEST_REDIS_URL)")
def test_aller_retour_sur_un_vrai_redis(monkeypatch):
    import redis

    url = os.environ["SYNORIX_TEST_REDIS_URL"]
    monkeypatch.setattr(sante, "_ouvrir", OUVRIR_REEL)
    monkeypatch.setattr(get_settings(), "REDIS_URL", url, raising=False)
    serveur = redis.Redis.from_url(url, decode_responses=True)
    serveur.delete(sante.CLE_BATTEMENT)
    try:
        assert sante.sonder() == sante.Sondes(redis="up", celery="down", age_battement_s=None)
        sante.marquer_battement()
        sondes = sante.sonder()
        assert sondes.redis == "up" and sondes.celery == "up" and sondes.age_battement_s <= 2
        assert serveur.ttl(sante.CLE_BATTEMENT) == -1, "la clé ne doit pas expirer : son âge se lit dans sa valeur"
    finally:
        serveur.delete(sante.CLE_BATTEMENT)
        serveur.close()


# ── 6. Le battement : une tâche planifiée comme les autres ────────────────────────────────────────────────────────

def test_le_beat_envoie_le_battement_toutes_les_cinq_minutes():
    import tasks
    from tasks import celery_app

    entree = celery_app.conf.beat_schedule["battement-sante-5min"]
    assert entree["task"] == "tasks.battement.battre"
    assert entree["schedule"] == sante.PERIODE_BATTEMENT_S == 300
    assert entree["task"] in celery_app.tasks, "le beat émettrait vers un nom mort"
    assert "battre_tache" in tasks.__all__
    assert celery_app.tasks[entree["task"]].ignore_result is True, "288 résultats par jour gardés dans Redis pour rien"


def test_la_tache_ecrit_le_battement(monkeypatch):
    from tasks import celery_app

    faux = _poser(monkeypatch, FauxRedis())
    avant = time.time()
    celery_app.tasks["tasks.battement.battre"]()
    assert avant <= float(faux.valeurs[sante.CLE_BATTEMENT]) <= time.time()


def test_la_tache_echoue_quand_le_battement_ne_s_ecrit_pas(monkeypatch):
    from tasks import celery_app

    _poser(monkeypatch, FauxRedis(panne=ConnectionError("refusée")))
    resultat = celery_app.tasks["tasks.battement.battre"].apply()
    assert resultat.failed()


# ── 7. Les vérifications du jour de la mise en ligne (deploy/outils/verifier_prod.sh) ─────────────────────────────

FAUX_CURL = r'''#!/usr/bin/env python3
"""Faux curl : répond selon l'adresse, comme le vrai pour les options que le script emploie (-o, -w, -D)."""
import os
import sys

a = sys.argv[1:]
adresse = [x for x in a if x.startswith("http")][-1]
gabarit = a[a.index("-w") + 1] if "-w" in a else ""
if adresse.endswith("/api/health"):
    code, corps = os.environ["FAUX_CODE"], os.environ["FAUX_CORPS"]
elif adresse.endswith("/api/health/live"):
    code, corps = os.environ["FAUX_CODE_VIVANT"], '{"status":"ok"}'
elif "/legal/" in adresse:
    page = os.path.join(os.environ["FAUX_LEGAL"], adresse.rsplit("/", 1)[1])
    code, corps = "200", open(page, encoding="utf-8").read() if os.path.exists(page) else "<!doctype html>"
else:
    code, corps = "404", ""
if code == "000":
    sys.stderr.write("curl: (7) Failed to connect\n")
    corps = ""
if "-D" in a:
    sys.stdout.write(f"HTTP/1.1 {code} X\r\n\r\n")
elif "-o" not in a:
    sys.stdout.write(corps)
sys.stdout.write(gabarit.replace("%{http_code}", code).replace("\\n", "\n"))
sys.exit(7 if code == "000" else 0)
'''


def _lignes_de_verifier_prod(tmp_path, code="200", corps="", code_vivant="200", textes=None) -> list[str]:
    faux = tmp_path / "bin" / "curl"
    faux.parent.mkdir(parents=True)
    faux.write_text(FAUX_CURL, encoding="utf-8")
    faux.chmod(0o755)
    env = {**os.environ, "PATH": f"{faux.parent}:{os.environ['PATH']}", "FAUX_CODE": code, "FAUX_CORPS": corps,
           "FAUX_CODE_VIVANT": code_vivant, "FAUX_LEGAL": str(textes or tmp_path)}
    return subprocess.run(["bash", str(RACINE / "deploy" / "outils" / "verifier_prod.sh"), "https://exemple.invalid",
                           str(tmp_path / "www")], env=env, capture_output=True, text=True, timeout=60).stdout.splitlines()


def _verifier_prod(tmp_path, code, corps, code_vivant="200") -> dict:
    sortie, lignes = _lignes_de_verifier_prod(tmp_path, code, corps, code_vivant), {}
    for ligne in sortie:
        for nom in ("api/health/live", "api/health"):
            if f" {nom} :" in ligne:
                lignes.setdefault(nom, ligne)
                break
    assert set(lignes) == {"api/health", "api/health/live"}, sortie
    return lignes


def test_verifier_prod_dit_ok_quand_tout_repond(tmp_path):
    lignes = _verifier_prod(tmp_path, "200", '{"status":"ok","db":"up","redis":"up","celery":"up"}')
    assert lignes["api/health"].startswith("OK ") and '"celery":"up"' in lignes["api/health"]
    assert lignes["api/health/live"].startswith("OK ")


@pytest.mark.parametrize("code, corps", [
    ("503", '{"status":"degraded","db":"up","redis":"up","celery":"down"}'),
    ("503", '{"status":"degraded","db":"down"}'),
    ("200", '{"status":"degraded","db":"down"}'),      # une API d'avant la correction : le code seul ne suffit pas
    ("500", '{"status":"ok","db":"up"}'),              # et le corps seul non plus
    ("502", '{"detail":"Synorix est momentanément indisponible."}'),
    ("000", ""),
])
def test_verifier_prod_dit_ko_des_qu_une_dependance_ne_repond_pas(tmp_path, code, corps):
    lignes = _verifier_prod(tmp_path, code, corps)
    assert lignes["api/health"].startswith("KO "), lignes
    assert code in lignes["api/health"], "le code HTTP manque à la ligne : on ne saurait pas quoi chercher"


def test_verifier_prod_separe_l_api_arretee_de_la_dependance_en_panne(tmp_path):
    lignes = _verifier_prod(tmp_path, "503", '{"status":"degraded","db":"down"}', code_vivant="200")
    assert lignes["api/health"].startswith("KO ") and lignes["api/health/live"].startswith("OK ")
    lignes = _verifier_prod(tmp_path / "x", "000", "", code_vivant="000")
    assert lignes["api/health"].startswith("KO ") and lignes["api/health/live"].startswith("KO ")


def test_verifier_prod_reclame_les_champs_restes_a_completer_dans_les_pages_legales(tmp_path):
    """Une page publiée avec « [À COMPLÉTER : SIRET] » est une mention obligatoire qui n'y est pas."""
    publies = RACINE / "frontend" / "public" / "legal"
    slugs = re.findall(r"slug: '([a-z-]+)',", (RACINE / "frontend/src/lib/pagesJuridiques.ts").read_text(encoding="utf-8"))
    textes = tmp_path / "legal"
    textes.mkdir()
    for slug in slugs:
        (textes / f"{slug}.md").write_text(
            re.sub(r"\[À COMPLÉTER[^\]]*\]", "rempli", (publies / f"{slug}.md").read_text(encoding="utf-8")), encoding="utf-8")

    def legales(nom):
        return [x for x in _lignes_de_verifier_prod(tmp_path / nom, textes=textes) if " legal/" in x]

    assert legales("complet") == [f"OK  legal/{slug}" for slug in slugs]

    (textes / "cgv.md").write_text("# CGV\n\nÉditeur : [À COMPLÉTER]\n\nVille : [À COMPLÉTER : ville\ndu siège]\n", encoding="utf-8")
    (textes / "cookies.md").unlink()
    ko = [x for x in legales("a-completer") if not x.startswith("OK  ")]
    assert ko == ["KO  legal/cgv : 2 ligne(s) à compléter", "KO  legal/cookies : texte introuvable"]
