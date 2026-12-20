"""Le worker Celery démarre avec les versions installées (trouvé le 20/12/2026 en essayant la sonde de santé sur un vrai
worker, audit de décembre, point 23).

`requirements.txt` épinglait `celery==5.4.0` et `redis==5.0.7`, pas kombu (tiré par Celery : `kombu>=5.3.4,<6.0`).
kombu 5.7.0, publié le 3/11/2026, refuse redis-py avant 6.1 : sur une installation neuve, le worker s'arrêtait au
démarrage et le beat au premier envoi (`VersionMismatch`). Plus aucune tâche planifiée : ni échéances du coffre-fort, ni
purge des AO supprimés, ni suppression des comptes échus, ni veille. Aucun test ne lançait un vrai worker."""
import os
import subprocess
import sys
import time
from importlib.metadata import version
from pathlib import Path
from urllib.parse import urlsplit

import pytest

BACKEND = Path(__file__).resolve().parents[1]
TROIS = ("celery", "kombu", "redis")


def _epingles() -> dict[str, str]:
    versions = {}
    for ligne in (BACKEND / "requirements.txt").read_text(encoding="utf-8").splitlines():
        ligne = ligne.split("#", 1)[0].strip()
        if "==" in ligne:
            nom, _, numero = ligne.partition("==")
            versions[nom.split("[")[0].strip().lower()] = numero.strip()
    return versions


def test_celery_kombu_et_redis_sont_epingles_ensemble():
    """kombu laissé libre : sa prochaine version peut de nouveau refuser le redis-py épinglé."""
    assert set(TROIS) <= set(_epingles())


@pytest.mark.parametrize("paquet", TROIS)
def test_la_version_installee_est_celle_epinglee(paquet):
    """Un environnement resté sur d'autres versions ne prouve rien pour le serveur."""
    assert version(paquet) == _epingles()[paquet], (
        f"{paquet} installé en {version(paquet)}, épinglé en {_epingles()[paquet]} : "
        "relancer `pip install -r requirements.txt`")


def test_le_transport_redis_de_celery_accepte_le_client_redis_installe():
    """Sans réseau : rien n'écoute sur le port 1, seul compte le contrôle de version que kombu fait avant de se
    connecter. C'est lui qui arrêtait le worker."""
    from kombu import Connection
    from kombu.exceptions import VersionMismatch

    try:
        Connection("redis://127.0.0.1:1/0", connect_timeout=1).channel()
    except VersionMismatch as exc:
        pytest.fail(f"le worker Celery ne démarrerait pas : {exc}")
    except Exception:
        pass                                 # connexion refusée : attendu, la version est acceptée


@pytest.mark.skipif(not os.environ.get("SYNORIX_TEST_REDIS_URL"),
                    reason="Redis jetable requis (SYNORIX_TEST_REDIS_URL)")
def test_un_vrai_worker_execute_le_battement(tmp_path):
    """De bout en bout, comme sur le serveur : un worker lancé par `celery -A tasks worker`, le battement envoyé par
    la file d'attente, l'heure écrite dans Redis. Base 14 du Redis jetable, pour ne croiser aucune autre file."""
    import redis

    from services import sante

    url = urlsplit(os.environ["SYNORIX_TEST_REDIS_URL"])._replace(path="/14").geturl()
    serveur = redis.Redis.from_url(url, decode_responses=True)
    assert serveur.llen("celery") == 0, "des tâches attendent déjà dans cette base : le worker les exécuterait"
    serveur.delete(sante.CLE_BATTEMENT)
    env = {**os.environ, "REDIS_URL": url, "DATABASE_URL": f"sqlite:///{tmp_path / 'worker.db'}", "DEBUG": "true"}
    journal = tmp_path / "worker.log"
    celery = [sys.executable, "-m", "celery", "-A", "tasks"]
    with journal.open("w") as sortie:
        worker = subprocess.Popen(celery + ["worker", "-l", "info", "--pool", "solo", "--without-gossip",
                                            "--without-mingle", "--without-heartbeat"],
                                  cwd=BACKEND, env=env, stdout=sortie, stderr=subprocess.STDOUT)
    try:
        avant = time.time()
        envoi = subprocess.run(celery + ["call", "tasks.battement.battre"], cwd=BACKEND, env=env,
                               capture_output=True, text=True, timeout=60)
        assert envoi.returncode == 0, envoi.stderr[-800:]
        ecrit = None
        for _ in range(120):                 # 60 s au plus : démarrage du worker, puis la tâche
            ecrit = serveur.get(sante.CLE_BATTEMENT)
            if ecrit or worker.poll() is not None:
                break
            time.sleep(0.5)
        assert ecrit, "aucun battement écrit :\n" + journal.read_text(encoding="utf-8", errors="replace")[-1500:]
        assert avant - 1 <= float(ecrit) <= time.time() + 1
    finally:
        worker.terminate()
        try:
            worker.wait(timeout=20)
        except subprocess.TimeoutExpired:
            worker.kill()
            worker.wait(timeout=10)
        serveur.delete(sante.CLE_BATTEMENT, "celery")    # la file était vide au départ : ce qui y reste vient d'ici
        serveur.close()
