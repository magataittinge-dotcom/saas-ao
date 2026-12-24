"""T4 — R13 : le beat Celery n'était jamais branché.

`tasks/__init__.py` était vide (0 octet) → `celery -A tasks worker/beat`
(documenté dans DEPLOYMENT.md §9.2) ne trouvait aucune application Celery,
donc le scan quotidien (expirations coffre, deadlines J-3/J-1, relances)
ne tournait jamais en production.

Fix : `tasks/__init__.py` expose l'app (découverte par `-A tasks`) + le
beat_schedule déclare la tâche quotidienne, réellement enregistrée.
"""
from datetime import date, timedelta

from celery.schedules import crontab

from models.project import Project
from models.notification import Notification


def test_celery_app_discoverable_via_dash_A_tasks():
    """`celery -A tasks ...` doit résoudre l'app — c'est exactement ce que
    fait find_app('tasks'). Avant fix : AttributeError (package vide)."""
    from celery.app.utils import find_app
    from tasks.check_expiry import celery_app

    resolved = find_app("tasks")
    assert resolved is celery_app


def test_beat_schedule_declares_registered_daily_scan():
    from tasks import celery_app

    sched = celery_app.conf.beat_schedule
    assert "check-expiry-daily" in sched, "entrée beat quotidienne absente"
    entry = sched["check-expiry-daily"]
    assert entry["task"] == "tasks.check_expiry.check_all_expirations"
    # la tâche référencée par le beat doit être RÉELLEMENT enregistrée,
    # sinon le beat émet vers un nom mort.
    assert entry["task"] in celery_app.tasks


def test_chaque_tache_planifiee_est_enregistree_et_dans_la_documentation():
    """DEPLOYMENT.md § 9.2 : le tableau que l'exploitant lit pour savoir ce qui tourne sur son serveur."""
    import re
    from pathlib import Path

    from tasks import celery_app
    doc = (Path(__file__).resolve().parents[2] / "docs/DEPLOYMENT.md").read_text(encoding="utf-8")
    lignes = re.findall(r"^\| `([a-z0-9-]+)` \| `(tasks\.[a-z_.]+)`.* \| ([^|]+) \|$", doc, flags=re.M)
    planning = {entree: reglage["task"] for entree, reglage in celery_app.conf.beat_schedule.items()}
    assert {entree: tache for entree, tache, _rythme in lignes} == planning
    assert set(planning.values()) <= set(celery_app.tasks)

    def en_clair(rythme) -> str:
        if isinstance(rythme, crontab):
            [heure], [minute] = rythme.hour, rythme.minute
            return ("lundi, " if rythme.day_of_week == {1} else "") + f"{heure} h{f' {minute}' if minute else ''} UTC"
        return f"{rythme // 3600} h" if rythme >= 3600 else f"{rythme // 60} min"
    assert {entree: rythme for entree, _tache, rythme in lignes} == {
        entree: en_clair(reglage["schedule"]) for entree, reglage in celery_app.conf.beat_schedule.items()}


def test_les_passages_quotidiens_ont_une_heure_fixe_effacements_puis_alertes():
    """« Toutes les 24 heures » suivait l'heure du dernier déploiement : une alerte « remise demain » pouvait partir le soir."""
    from tasks import celery_app
    planning = celery_app.conf.beat_schedule
    heures = [planning[entree]["schedule"] for entree in ("purge-ao-supprimes-daily", "durees-de-conservation-daily",
                                                          "suppressions-comptes-echues-daily", "check-expiry-daily")]
    assert heures == [crontab(minute=0, hour=4), crontab(minute=20, hour=4), crontab(minute=40, hour=4), crontab(minute=0, hour=5)]
    assert str(celery_app.timezone) == "UTC"


def test_une_tache_coupee_est_rejouee_jamais_pendant_qu_elle_tourne():
    """Acquittée à sa fin seulement. Redis rend une tâche non acquittée au bout de `visibility_timeout` : la limite de temps
    d'une tâche reste en dessous, sinon elle tournerait deux fois à la fois."""
    from tasks import celery_app
    c = celery_app.conf
    assert c.task_acks_late is True and c.worker_prefetch_multiplier == 1
    assert c.task_soft_time_limit < c.task_time_limit < c.broker_transport_options["visibility_timeout"]


def test_daily_scan_task_executes_and_notifies(db_session, test_org):
    """Exécution réelle de la tâche (apply = synchrone, sans broker) :
    un AO à J-3 doit produire une notification deadline_j3."""
    from tasks.check_expiry import check_all_expirations

    db_session.add(Project(
        id="proj-r13", organization_id=test_org.id, name="AO Beat",
        status="en_cours", deadline=date.today() + timedelta(days=3),
    ))
    db_session.commit()

    result = check_all_expirations.apply()
    assert result.successful(), getattr(result, "traceback", None)

    db_session.expire_all()
    n = db_session.query(Notification).filter_by(
        organization_id=test_org.id, type="deadline_j3",
    ).count()
    assert n >= 1, "le scan quotidien n'a émis aucune notification deadline_j3"
