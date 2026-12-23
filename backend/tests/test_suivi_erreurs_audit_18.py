"""Audit de décembre, point 18 — suivi des erreurs (services/suivi_erreurs.py).

Avant : aucun suivi, ni côté serveur ni côté interface ; une panne d'analyse ou de mémoire en production n'alertait
personne. Maintenant, avec `SENTRY_DSN` posé, toute erreur imprévue de l'API (routes et fils détachés), du worker et
du beat part vers un service compatible Sentry, ainsi que les erreurs d'écran de l'interface.

Trois parties :
1. les fonctions pures (masquage, réduction à une liste fermée de champs, plafonds), dans le processus de la suite,
   sans jamais importer le SDK ; les plafonds communs sont comptés dans un vrai Redis quand il y en a un
   (SYNORIX_TEST_REDIS_URL, base 12) ;
2. le banc (`tests/banc_suivi_erreurs.py`) : la vraie appli sous un vrai uvicorn, le vrai SDK, un faux service
   d'ingestion local, dans un processus à part. On y lit ce qui part réellement ;
3. un vrai worker Celery (Redis jetable requis, comme tests/test_worker_celery_demarre.py).
"""
import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import time
from importlib.metadata import version
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

from config import Settings, get_settings
from services import suivi_erreurs
from services.journaux import LONGUEUR_TEXTE, masquer
from services.suivi_erreurs import reduire

BACKEND = Path(__file__).resolve().parents[1]
DSN_POSE = bool((get_settings().SENTRY_DSN or "").strip())     # suite lancée exprès avec le suivi allumé


@pytest.fixture(autouse=True)
def _plafonds_a_zero():
    """Compteurs du processus remis à zéro, et aucun Redis : les plafonds communs ne sont interrogés que par les
    tests qui les visent (ils rouvrent l'accès eux-mêmes)."""
    def vider(muet_jusqu_a):
        suivi_erreurs._envois.clear()
        for file in suivi_erreurs._par_famille.values():
            file.clear()
        suivi_erreurs._redis_muet_jusqu_a = muet_jusqu_a
    vider(float("inf"))
    yield
    vider(0.0)


# ═══ 1. Éteint par défaut ═════════════════════════════════════════════════════════════════════

def test_reglage_vide_par_defaut_et_documente():
    assert Settings.model_fields["SENTRY_DSN"].default == ""
    exemple = (BACKEND / ".env.example").read_text(encoding="utf-8")
    assert "\nSENTRY_DSN=\n" in exemple                                  # documenté, sans valeur


def test_la_suite_n_envoie_jamais_vers_le_vrai_projet():
    """`conftest.py` : le SENTRY_DSN de l'environnement ou du .env local ne compte pas, seul SYNORIX_TEST_SENTRY_DSN."""
    assert os.environ["SENTRY_DSN"] == os.environ.get("SYNORIX_TEST_SENTRY_DSN", "")
    assert get_settings().SENTRY_DSN == os.environ["SENTRY_DSN"]


@pytest.mark.skipif(DSN_POSE, reason="suite lancée avec SENTRY_DSN : le suivi est allumé exprès")
def test_sans_dsn_rien_n_est_allume_et_le_sdk_n_est_pas_importe():
    import main  # noqa: F401 — l'appli entière est chargée (conftest) : elle n'a pas tiré le SDK

    assert suivi_erreurs.initialiser("api") is False
    assert suivi_erreurs.actif() is False
    assert "sentry_sdk" not in sys.modules
    suivi_erreurs.marquer_organisation("org-1")                          # sans effet, sans import
    assert suivi_erreurs.envoyer({"platform": "javascript"}, "interface") is False
    assert "sentry_sdk" not in sys.modules


def test_le_sdk_est_epingle_et_installe_a_cette_version():
    """Sa version 3 a changé ce qui est envoyé par défaut : une montée de version se relit (banc ci-dessous)."""
    epingle = re.search(r"^sentry-sdk==([\w.]+)", (BACKEND / "requirements.txt").read_text(encoding="utf-8"), re.M)
    assert epingle, "sentry-sdk absent de requirements.txt"
    assert version("sentry-sdk") == epingle.group(1), "relancer `pip install -r requirements.txt`"


def test_branchements_api_worker_beat_et_organisation():
    demarrage = (BACKEND / "main.py").read_text(encoding="utf-8")
    assert demarrage.index('suivi_erreurs.initialiser("api")') < demarrage.index("_verifier_modeles_ia()"), \
        "allumé avant les contrôles de démarrage : un refus de démarrer part aussi"
    taches = (BACKEND / "tasks" / "check_expiry.py").read_text(encoding="utf-8")
    assert re.search(r'@celeryd_after_setup\.connect\ndef \w+\(\*\*_\):\n(?:    .*\n)*?    suivi_erreurs\.initialiser\("worker"\)', taches)
    assert re.search(r'@beat_init\.connect\ndef \w+\(\*\*_\):\n(?:    .*\n)*?    suivi_erreurs\.initialiser\("beat"\)', taches)
    comptes = (BACKEND / "routers" / "auth.py").read_text(encoding="utf-8")
    assert comptes.count("suivi_erreurs.marquer_organisation(user.organization_id)") == 2   # session longue et courte


@pytest.mark.parametrize("dsn,morceaux", [
    ("pas-une-adresse", ["pas-une-adresse"]),
    ("https://cle-publique@hote.test/PROJET-ECRIT-DE-TRAVERS", ["cle-publique", "hote.test", "PROJET-ECRIT-DE-TRAVERS"]),
], ids=["sans-forme", "projet-illisible"])
def test_une_adresse_mal_copiee_n_empeche_pas_de_demarrer(dsn, morceaux):
    """`initialiser` ne lève jamais : le suivi reste éteint, une ligne au journal, le produit démarre. La ligne ne dit
    rien de l'adresse : le SDK en recopie un morceau dans le message de son erreur, on n'écrit que le nom de celle-ci."""
    code = ("import logging, sys; logging.basicConfig(level=logging.INFO)\n"
            "from services import suivi_erreurs\n"
            "print(suivi_erreurs.initialiser('api'), suivi_erreurs.actif())\n")
    env = {**os.environ, "SENTRY_DSN": dsn, "DEBUG": "true", "SECRET_KEY": "k" * 40,
           "DATABASE_URL": "sqlite:///ignore.db", "ANTHROPIC_API_KEY": "x"}
    essai = subprocess.run([sys.executable, "-c", code], cwd=BACKEND, env=env, capture_output=True, text=True, timeout=120)
    assert essai.returncode == 0, essai.stderr[-800:]
    assert essai.stdout.split() == ["False", "False"]
    assert "Suivi des erreurs : éteint" in essai.stderr
    for morceau in morceaux:
        assert morceau not in essai.stderr


def _allume(code: str, *arguments: str, **env: str) -> subprocess.CompletedProcess:
    """Un processus à part, suivi allumé vers une adresse où rien n'écoute : le SDK n'entre jamais dans la suite."""
    commun = {**{c: v for c, v in os.environ.items() if not c.startswith("SENTRY_")}, "SENTRY_DSN": "http://cle@127.0.0.1:9/42",
              "DEBUG": "true", "SECRET_KEY": "k" * 64, "DATABASE_URL": "sqlite:///ignore.db", "ANTHROPIC_API_KEY": "x",
              "CLERK_SECRET_KEY": "x", "STRIPE_WEBHOOK_SECRET": "whsec_x", "FRONTEND_URL": "https://synorix.test",
              "ESSAI_REGISTRE_CLE": "e" * 64, **env}
    return subprocess.run([sys.executable, "-c", code, *arguments], cwd=BACKEND, env=commun, capture_output=True, text=True,
                          timeout=120)


def test_hors_debug_le_suivi_s_annonce_en_production():
    """Les événements du serveur sont rangés à part de ceux d'un poste de développement."""
    code = ("from services import suivi_erreurs\n"
            "assert suivi_erreurs.initialiser('api') and suivi_erreurs.actif()\n"
            "import sentry_sdk\n"
            "print(sentry_sdk.get_client().options['environment'])\n")
    for debug, attendu in (("false", "production"), ("true", "developpement")):
        essai = _allume(code, DEBUG=debug)
        assert essai.returncode == 0, essai.stderr[-800:]
        assert essai.stdout.split() == [attendu]


def test_un_second_appel_garde_le_client_en_place():
    """Un worker lancé avec son beat reçoit les deux signaux dans le même processus : un seul client, un seul fil
    d'envoi, pas de second branchement."""
    essai = _allume("from services import suivi_erreurs\n"
                    "assert suivi_erreurs.initialiser('worker') is True\n"
                    "import sentry_sdk\n"
                    "client = sentry_sdk.get_client()\n"
                    "assert suivi_erreurs.initialiser('beat') is True and suivi_erreurs.actif()\n"
                    "print(sentry_sdk.get_client() is client)\n")
    assert essai.returncode == 0, essai.stderr[-800:]
    assert essai.stdout.split() == ["True"]


@pytest.mark.parametrize("role", ["worker", "beat"])
def test_rien_n_est_ajoute_aux_taches_mises_en_file(role):
    """Erreurs seulement : le worker et le beat n'écrivent aucun en-tête de trace dans les messages posés dans Redis
    (le SDK en ajoute trois par défaut à chaque tâche mise en file)."""
    essai = _allume("import sys\n"
                    "from celery import Celery\n"
                    "from celery.signals import before_task_publish\n"
                    "from services import suivi_erreurs\n"
                    "assert suivi_erreurs.initialiser(sys.argv[1])\n"
                    "appli = Celery('essai', broker='memory://')\n"
                    "@appli.task(name='essai.rien')\n"
                    "def rien():\n"
                    "    return None\n"
                    "vus = []\n"
                    "before_task_publish.connect(lambda headers=None, **_: vus.append(sorted(headers or {})), weak=False)\n"
                    "rien.apply_async()\n"
                    "assert len(vus) == 1 and 'task' in vus[0], vus\n"
                    "print([c for c in vus[0] if 'sentry' in c.lower() or c.lower() in ('baggage', 'traceparent', 'headers')])\n",
                    role)
    assert essai.returncode == 0, essai.stderr[-800:]
    assert essai.stdout.strip() == "[]"


# ═══ 2. Masquage des textes libres ════════════════════════════════════════════════════════════

@pytest.mark.parametrize("texte,attendu", [
    ("compte de jean.dupont+ao@exemple-btp.fr refusé", "compte de [e-mail] refusé"),
    ("SIRET 12345678901234 inconnu", "SIRET [numéro] inconnu"),
    ("SIRET 123 456 789 01234 inconnu", "SIRET [numéro] inconnu"),
    ("joignable au 06 12 34 56 78.", "joignable au [numéro]"),
    ("appel du +33612345678", "appel du [numéro]"),
    ("Authorization: Bearer abc.DEF-123_xyz", "Authorization: Bearer [jeton]"),
    # Faux jeton et fausses clés, écrits en morceaux : un détecteur de secrets lancé sur le dépôt n'y trouve rien.
    ("jeton eyJ" + "hbGciOiJSUzI1NiJ9.eyJ" + "zdWIiOiJ1c2VyXzEifQ.c2lnbmF0dXJl reçu", "jeton [jeton] reçu"),
    ("clé sk-" + "ant-api03-AbCdEfGhIjKlMnOp refusée", "clé [clé] refusée"),
    ("clé sk_" + "live_51AbCdEfGhIjKlMnOp, secret whsec" + "_AbCdEfGhIjKlMnOp", "clé [clé], secret [clé]"),
    ("GET /api/files/view/a/b.bin?sig=AbC123&exp=1797&x=1", "GET /api/files/view/a/b.bin?sig=[masqué]&exp=[masqué]&x=1"),
    ("pièce « Mémoire technique Dupont.pdf » illisible", "pièce « [fichier].pdf » illisible"),
    ("pièce 'DC1 Dupont SARL.docx' illisible", "pièce '[fichier].docx' illisible"),
    ("Lecture de URSSAF Jean Dupont.pdf impossible", "Lecture de [fichier].pdf impossible"),
    ("Erreur lecture ODS /srv/synorix/backend/uploads/o1/p2/9f8e7d.ods: zip", "Erreur lecture ODS /srv/synorix/backend/uploads/o1/p2/[fichier].ods: zip"),
    ("client 203.0.113.9 refusé", "client [adresse IP] refusé"),
    ("client 2001:db8:85a3:0:0:8a2e:370:7334 refusé", "client [adresse IP] refusé"),
    ('(psycopg2.errors.UniqueViolation) duplicate key\n[SQL: INSERT INTO users (email) VALUES (%(email)s)]\n'
     "[parameters: {'email': 'jean.dupont@exemple.fr'}]\n(Background on this error at: https://sqlalche.me/e/20/gkpj)",
     "(psycopg2.errors.UniqueViolation) duplicate key\n[SQL: INSERT INTO users (email) VALUES (%(email)s)]\n[parameters: masqués]"),
    ("1 validation error for Profil\nnom\n  Input should be a valid string [type=string_type, input_value={'nom': 'Dupont'}, input_type=dict]",
     "1 validation error for Profil\nnom\n  Input should be a valid string [type=string_type, input_value=[masqué], input_type=dict]"),
])
def test_masquer_retire_ce_qui_designe_une_personne_ou_ouvre_un_acces(texte, attendu):
    assert masquer(texte) == attendu


@pytest.mark.parametrize("texte", [
    "Analyse 1b2c3d4e-aaaa-bbbb-cccc-1234567890ab : lot 3 sur 12, 26 appels, 2,30 €",
    "Suppression du compte : abonnement illisible (org=7f3a9c1e-0b2d-4e5f-8a6b-9c0d1e2f3a4b, InvalidRequestError)",
    "Erreur dans services/export.py ligne 312 le 20/12/2026 à 06:15:02",
    "KeyError: 'lots'",
    "LibreOffice sans PDF (code 77, 12.5 s, réseau coupé)",
    "Unhandled exception on POST /api/projects/1b2c3d4e/analyze: division by zero",
])
def test_masquer_garde_ce_qui_sert_au_diagnostic(texte):
    assert masquer(texte) == texte


def test_masquer_coupe_et_accepte_tout():
    assert masquer("x" * 1000) == "x" * LONGUEUR_TEXTE + "…"
    assert masquer("x" * 1000, 10) == "x" * 10 + "…"
    assert masquer(None) == "" and masquer(42) == "42" and masquer(ValueError("a@b.fr")) == "[e-mail]"


# ═══ 3. Réduction à une liste fermée de champs ════════════════════════════════════════════════

SECRETS = ("JETON-7f3a", "COOKIE-9c1d", "203.0.113.9", "SIGNATURE-b64e", "Dupont", "12345678901234",
           "jean.dupont@exemple.fr", "VARIABLE-e2f1", "cus_SECRET", "ENTETE-44aa")


def _brut() -> dict:
    """Un événement comme le SDK le construit avec ses réglages par défaut (relevé le 20/12/2026, version 3.1.0),
    chargé de tout ce qu'une requête peut porter."""
    cadre = {
        "filename": "routers/analysis.py", "abs_path": "/srv/synorix/backend/routers/analysis.py", "function": "lancer",
        "module": "routers.analysis", "lineno": 733, "colno": 9, "in_app": True,
        "pre_context": ["    try:"], "context_line": "        resultat = analyser(projet)", "post_context": ["    except Exception:"],
        "vars": {"request": "{'headers': [(b'authorization', b'Bearer JETON-7f3a'), (b'cookie', b'__session=COOKIE-9c1d')]}",
                 "user": "<User jean.dupont@exemple.fr>", "variable": "'VARIABLE-e2f1'"},
        "inconnu_demain": "ENTETE-44aa",
    }
    return {
        "event_id": "86c33e5b2acc4042ba13b78aea1d110b", "timestamp": "2026-12-20T06:09:32.528519Z", "level": "error",
        "platform": "python", "logger": "main", "transaction": "/api/projects/{project_id}/analyze",
        "transaction_info": {"source": "route"}, "release": "a" * 40, "environment": "production", "server_name": "vps",
        "sdk": {"name": "sentry.python.fastapi", "version": "3.1.0"},
        "exception": {"values": [{
            "type": "ValueError", "module": "builtins", "value": "valeur refusée pour jean.dupont@exemple.fr, SIRET 12345678901234",
            "mechanism": {"type": "logging", "handled": True, "exception_id": 0, "data": {"client": "cus_SECRET"}},
            "stacktrace": {"frames": [cadre]},
        }]},
        "threads": {"values": [{"id": 1, "name": "MainThread", "crashed": False, "current": True,
                                "stacktrace": {"frames": [dict(cadre)]}}]},
        "logentry": {"message": "Unhandled exception on %s %s: %s",
                     "formatted": "Unhandled exception on POST /api/x: valeur refusée pour jean.dupont@exemple.fr",
                     "params": ["POST", "/api/x", "jean.dupont@exemple.fr"]},
        "request": {"method": "POST", "url": "https://synorix.tech/api/projects/abc/analyze?sig=SIGNATURE-b64e#frag",
                    "query_string": "sig=SIGNATURE-b64e&exp=99",
                    "headers": {"authorization": "Bearer JETON-7f3a", "cookie": "__session=COOKIE-9c1d",
                                "x-forwarded-for": "203.0.113.9", "x-prive": "ENTETE-44aa"},
                    "cookies": {"__session": "COOKIE-9c1d"}, "env": {"REMOTE_ADDR": "203.0.113.9"},
                    "data": {"nom": "Dupont", "siret": "12345678901234"}},
        "user": {"id": "u1", "email": "jean.dupont@exemple.fr", "ip_address": "203.0.113.9"},
        "tags": {"role": "api", "org": "7f3a9c1e", "client": "cus_SECRET",
                 "url": "https://synorix.tech/api/x?sig=SIGNATURE-b64e"},
        "extra": {"sys.argv": ["uvicorn", "--token", "JETON-7f3a"], "corps": {"nom": "Dupont"}},
        "contexts": {"trace": {"trace_id": "980e", "span_id": "8908"}, "runtime": {"name": "CPython", "version": "3.12.3"},
                     "gen_ai": {"input": "Dupont"}},
        "breadcrumbs": {"values": [{"category": "httplib", "data": {"url": "https://api.stripe.com/v1/customers/cus_SECRET"}}]},
        "modules": {"fastapi": "0.162.0"},
        "champ_ajoute_par_une_version_future": {"entete": "ENTETE-44aa"},
    }


def test_reduire_ne_garde_que_les_champs_nommes_sans_rien_de_la_requete():
    propre = reduire(_brut())
    assert set(propre) == {"event_id", "timestamp", "level", "platform", "logger", "transaction", "release",
                           "environment", "server_name", "sdk", "exception", "threads", "logentry", "request", "tags"}
    assert propre["request"] == {"url": "/api/projects/abc/analyze", "method": "POST"}
    assert propre["tags"] == {"role": "api", "org": "7f3a9c1e"}
    assert suivi_erreurs._ETIQUETTES == ("role", "org", "genre"), "une balise de plus est une donnée de plus qui part"
    assert propre["logentry"] == {"formatted": "Unhandled exception on POST /api/x: valeur refusée pour [e-mail]"}
    exception = propre["exception"]["values"][0]
    assert exception["value"] == "valeur refusée pour [e-mail], SIRET [numéro]"
    assert exception["mechanism"] == {"type": "logging", "handled": True, "exception_id": 0}
    cadre = exception["stacktrace"]["frames"][0]
    assert cadre == {"filename": "routers/analysis.py", "abs_path": "/srv/synorix/backend/routers/analysis.py",
                     "module": "routers.analysis", "function": "lancer", "lineno": 733, "colno": 9, "in_app": True,
                     "pre_context": ["    try:"], "context_line": "        resultat = analyser(projet)",
                     "post_context": ["    except Exception:"]}
    assert propre["threads"] == {"values": [{"stacktrace": {"frames": [cadre]}, "crashed": False, "current": True}]}
    envoye = json.dumps(propre, ensure_ascii=False)
    for secret in SECRETS:
        assert secret not in envoye, secret
    assert '"vars"' not in envoye


def test_reduire_masque_le_nom_de_la_route_et_son_chemin_et_borne_les_balises():
    """Une route sans gabarit (404, fichier servi) donne son chemin réel comme nom : il passe par le masque."""
    propre = reduire({"transaction": "/api/files/view/jean.dupont@exemple.fr/12345678901234",
                      "request": {"url": "https://synorix.tech/api/organizations/siret/12345678901234?x=1#f", "method": "GET"},
                      "tags": {"org": "x" * 200, "role": 7}})
    assert propre == {"transaction": "/api/files/view/[e-mail]/[numéro]",
                      "request": {"url": "/api/organizations/siret/[numéro]", "method": "GET"},
                      "tags": {"role": "7", "org": "x" * 64}}
    assert reduire({"transaction": "tasks.essai_suivi.lever"}) == {"transaction": "tasks.essai_suivi.lever"}


def test_reduire_d_un_evenement_minimal_ou_tordu():
    assert reduire({}) == {}
    assert reduire({"level": "error", "message": "plafond atteint pour a@b.fr"}) == {
        "level": "error", "logentry": {"formatted": "plafond atteint pour [e-mail]"}}
    tordu = reduire({"exception": {"values": [{"type": "X", "value": None, "mechanism": "pas un dict",
                                               "stacktrace": {"frames": ["pas un dict", {"lineno": 3}]}}]},
                     "request": "pas un dict", "tags": ["pas", "un", "dict"], "contexts": None, "threads": {"values": [1]},
                     "logentry": "pas un dict"})
    assert tordu == {"exception": {"values": [{"type": "X", "value": "", "stacktrace": {"frames": [{"lineno": 3}]}}]}}


def test_reduire_garde_le_navigateur_et_les_composants_d_une_erreur_d_interface():
    propre = reduire({"platform": "javascript", "tags": {"role": "interface", "genre": "ecran", "autre": "x"},
                      "request": {"url": "/projects/abc/analyse?sig=SIGNATURE-b64e"},
                      "contexts": {"browser": {"name": "Chrome", "version": "143", "user_agent": "Mozilla/5.0 ENTETE-44aa"},
                                   "react": {"componentStack": "at Lot\nat jean.dupont@exemple.fr"},
                                   "device": {"model": "ENTETE-44aa"}}})
    assert propre == {"platform": "javascript", "tags": {"role": "interface", "genre": "ecran"},
                      "request": {"url": "/projects/abc/analyse"},
                      "contexts": {"browser": {"name": "Chrome", "version": "143"},
                                   "react": {"componentStack": "at Lot\nat [e-mail]"}}}


# ═══ 4. Plafonds ══════════════════════════════════════════════════════════════════════════════

def _ligne(chemin="/srv/a.py", numero=10, exc_info=None):
    return logging.LogRecord("x", logging.ERROR, chemin, numero, "message", (), exc_info)


def _erreur(ligne=733, plateforme="python", colonne=None):
    cadre = {"abs_path": "/srv/synorix/backend/routers/analysis.py", "function": "lancer", "lineno": ligne, "in_app": True}
    if colonne is not None:
        cadre["colno"] = colonne
    return {"platform": plateforme, "exception": {"values": [
        {"type": "ExceptionGroup", "stacktrace": {"frames": [{"abs_path": "/venv/anyio.py", "lineno": 1}]}},
        {"type": "ValueError", "stacktrace": {"frames": [cadre, {"abs_path": "/venv/lib.py", "lineno": 5, "in_app": False}]}}]}}


def test_l_endroit_d_une_erreur_est_son_dernier_cadre_a_nous_ou_sa_ligne_de_journal():
    cle = suivi_erreurs._cle
    assert cle(_erreur(), {}) == ("python", "ValueError", "/srv/synorix/backend/routers/analysis.py", "lancer", 733, None)
    assert cle(_erreur(), {}) == cle(_erreur(), {"log_record": _ligne()}), "une exception journalisée garde son endroit"
    assert cle(_erreur(734), {}) != cle(_erreur(733), {})
    par_la_route = _erreur()
    par_la_route["exception"]["values"][-1]["stacktrace"]["frames"].insert(
        0, {"abs_path": "/srv/synorix/backend/main.py", "function": "appel", "lineno": 10, "in_app": True})
    assert cle(par_la_route, {}) == cle(_erreur(), {}), "deux cadres à nous : le plus profond dit l'endroit"
    assert cle(_erreur(1, "javascript", 10), {}) != cle(_erreur(1, "javascript", 99), {}), "code minifié : la colonne compte"
    assert cle({"level": "error"}, {"log_record": _ligne("/srv/b.py", 7)}) == ("journal", "/srv/b.py", 7)
    assert cle({"level": "error"}, {"log_record": _ligne("/srv/b.py", 8)}) != cle({"level": "error"}, {"log_record": _ligne("/srv/b.py", 7)})
    assert cle({}, None) == (None, None, None, None, None, None)


def test_une_meme_erreur_part_cinq_fois_par_heure_et_dix_fois_par_jour():
    passer = suivi_erreurs.laisser_passer
    assert [passer(("a",), maintenant=100.0 + i) for i in range(8)] == [True] * 5 + [False] * 3
    assert passer(("b",), maintenant=108.0) is True, "une autre erreur n'est pas retenue"
    assert passer(("a",), maintenant=3699.0) is False
    assert passer(("a",), maintenant=3700.0) is True, "le premier envoi a une heure pile : il ne compte plus"
    assert [passer(("a",), maintenant=7400.0 + i) for i in range(6)] == [True] * 4 + [False] * 2, "dix dans la journée"
    assert passer(("a",), maintenant=20 * 3600.0) is False, "l'heure est libre, la journée est pleine"
    assert passer(("a",), maintenant=86400.0 + 101) is True, "les deux premiers envois ont plus d'un jour"
    assert suivi_erreurs.MAX_PAR_ERREUR == ((3600, 5), (86400, 10))


@pytest.mark.parametrize("famille", ["serveur", "interface"])
def test_plafond_par_heure_et_par_jour_de_chaque_famille(famille):
    (heure, par_heure), (jour, par_jour) = suivi_erreurs.PLAFONDS[famille]
    assert (heure, jour) == (3600, 86400) and par_heure < par_jour
    passe = [suivi_erreurs.laisser_passer((i,), famille, maintenant=float(i)) for i in range(par_heure + 10)]
    assert passe == [True] * par_heure + [False] * 10, "erreurs toutes différentes : le plafond de l'heure tient"
    # Heure après heure, le plafond du jour finit par fermer ; il rouvre quand les envois ont plus d'un jour.
    partis = par_heure
    for h in range(1, 23):
        partis += sum(suivi_erreurs.laisser_passer((h, i), famille, maintenant=h * 3601.0 + i) for i in range(par_heure))
    assert partis == par_jour
    assert suivi_erreurs.laisser_passer(("encore",), famille, maintenant=23 * 3600.0) is False
    assert suivi_erreurs.laisser_passer(("lendemain",), famille, maintenant=86400.0 + 3 * 3601) is True


def test_les_erreurs_d_interface_ne_prennent_jamais_la_place_de_celles_du_serveur():
    """La route des erreurs d'interface est publique : un flot d'erreurs inventées s'arrête à son propre plafond."""
    partis = [suivi_erreurs.avant_envoi(_erreur(1, "javascript", colonne), {}) for colonne in range(500)]
    assert sum(1 for evenement in partis if evenement is not None) == suivi_erreurs.PLAFONDS["interface"][0][1]
    assert suivi_erreurs.avant_envoi(_erreur(1, "javascript", 999), {}) is None, "interface : fermée pour l'heure"
    assert suivi_erreurs.avant_envoi(_erreur(2), {}) is not None, "serveur : toujours ouvert"
    assert len(suivi_erreurs._par_famille["serveur"]) == 1


def test_au_pire_le_produit_reste_sous_le_quota_mensuel_de_l_offre_gratuite():
    par_jour = sum(dict(fenetres)[86400] for fenetres in suivi_erreurs.PLAFONDS.values())
    assert par_jour * 31 <= 5000, "5 000 erreurs par mois dans l'offre gratuite du service (lu le 20/12/2026)"
    assert all(dict(suivi_erreurs.MAX_PAR_ERREUR)[86400] * 5 <= dict(fenetres)[86400] for fenetres in suivi_erreurs.PLAFONDS.values()), \
        "une erreur qui tourne en boucle laisse la place à d'autres dans la journée"


def test_la_memoire_des_plafonds_reste_bornee():
    """Des erreurs toutes différentes pendant une semaine : les endroits de plus d'un jour sont oubliés."""
    passes = [suivi_erreurs.laisser_passer(("erreur", i), maintenant=i * 900.0) for i in range(700)]
    assert all(passes), "96 par jour : sous les plafonds, chaque endroit est bien retenu"
    assert 96 <= len(suivi_erreurs._envois) <= 512, "700 endroits vus, moins de 512 gardés"
    assert all(len(file) <= max(m for _, m in suivi_erreurs.PLAFONDS[f]) for f, file in suivi_erreurs._par_famille.items())


def test_avant_envoi_plafonne_puis_reduit_et_ne_laisse_jamais_partir_un_evenement_brut():
    assert suivi_erreurs.avant_envoi(_brut(), {}) == reduire(_brut())
    for _ in range(4):
        assert suivi_erreurs.avant_envoi(_brut(), {}) is not None
    assert suivi_erreurs.avant_envoi(_brut(), {}) is None, "sixième fois dans l'heure"
    assert suivi_erreurs.avant_envoi({"exception": "pas un dict", "user": {"email": "jean.dupont@exemple.fr"}}, {}) is None
    assert suivi_erreurs.avant_envoi(None, None) is None


# ─── Plafonds communs, comptés dans Redis ────────────────────────────────────────────────────

class _FauxRedis:
    """Le module `redis` et son client à la fois : garde les appels ; `reponse` est rendue par `eval`, ou levée."""

    def __init__(self, reponse=1):
        self.reponse, self.ouverts, self.appels, self.fermes = reponse, [], [], 0
        self.Redis = self

    def from_url(self, url, **reglages):
        self.ouverts.append((url, reglages))
        if isinstance(self.reponse, ValueError):
            raise self.reponse
        return self

    def eval(self, script, nombre, *arguments):
        self.appels.append((script, nombre, arguments))
        if isinstance(self.reponse, Exception):
            raise self.reponse
        return self.reponse

    def close(self):
        self.fermes += 1


@pytest.fixture
def faux_redis(monkeypatch):
    faux = _FauxRedis()
    monkeypatch.setitem(sys.modules, "redis", faux)
    suivi_erreurs._redis_muet_jusqu_a = 0.0
    return faux


ENDROIT = ("python", "ValueError", "/srv/synorix/backend/routers/analysis.py", "lancer", 733, None)


def test_plafond_commun_compte_la_famille_et_l_endroit_par_heure_et_par_jour(faux_redis, monkeypatch):
    monkeypatch.setattr(get_settings(), "REDIS_URL", "redis://:secret@redis.test:6379/3")
    jour, heure = 20_000, 20_000 * 24 + 5
    assert suivi_erreurs.plafond_commun(ENDROIT, "serveur", maintenant=jour * 86400 + 5 * 3600 + 12.5) is True
    assert faux_redis.ouverts == [("redis://:secret@redis.test:6379/3", {"socket_connect_timeout": 0.5, "socket_timeout": 0.5})]
    ((script, nombre, arguments),) = faux_redis.appels
    lieu = hashlib.sha256(repr(ENDROIT).encode()).hexdigest()[:16]
    assert script == suivi_erreurs._SCRIPT_PLAFONDS and nombre == 4
    assert arguments == (f"synorix:suivi:serveur:3600:{heure}", f"synorix:suivi:serveur:86400:{jour}",
                         f"synorix:suivi:lieu:{lieu}:3600:{heure}", f"synorix:suivi:lieu:{lieu}:86400:{jour}",
                         60, 100, 5, 10, 7200, 172800, 7200, 172800)
    assert faux_redis.fermes == 1, "une connexion par envoi, refermée"
    faux_redis.reponse = 0
    assert suivi_erreurs.plafond_commun(ENDROIT, "interface", maintenant=jour * 86400.0) is False
    assert faux_redis.appels[1][2][:2] == (f"synorix:suivi:interface:3600:{jour * 24}", f"synorix:suivi:interface:86400:{jour}")
    assert faux_redis.appels[1][2][4:8] == (20, 60, 5, 10) and faux_redis.fermes == 2


@pytest.mark.parametrize("panne", [ConnectionError("refus"), TimeoutError("trop long"), ValueError("adresse illisible"),
                                   RuntimeError("MISCONF disque plein")])
def test_redis_muet_le_processus_compte_seul_et_n_insiste_pas(faux_redis, monkeypatch, panne):
    horloge = [5000.0]
    monkeypatch.setattr(suivi_erreurs, "time", SimpleNamespace(monotonic=lambda: horloge[0], time=time.time))
    faux_redis.reponse = panne
    assert suivi_erreurs.plafond_commun(ENDROIT) is True, "jamais d'erreur ni de refus dans le chemin de l'erreur"
    assert len(faux_redis.ouverts) == 1
    horloge[0] += 59
    assert suivi_erreurs.plafond_commun(ENDROIT) is True and len(faux_redis.ouverts) == 1, "pas de nouvel essai avant une minute"
    horloge[0] += 2
    faux_redis.reponse = 0
    assert suivi_erreurs.plafond_commun(ENDROIT) is False and len(faux_redis.ouverts) == 2, "Redis revenu : il compte de nouveau"


def test_avant_envoi_interroge_le_plafond_commun_apres_celui_du_processus(faux_redis):
    for _ in range(5):
        assert suivi_erreurs.avant_envoi(_brut(), {}) is not None
    assert len(faux_redis.appels) == 5
    assert suivi_erreurs.avant_envoi(_brut(), {}) is None and len(faux_redis.appels) == 5, \
        "refusé par le processus : Redis n'est pas interrogé"
    faux_redis.reponse = 0
    assert suivi_erreurs.avant_envoi(_erreur(1), {}) is None and len(faux_redis.appels) == 6, "refusé par le plafond commun"
    assert faux_redis.appels[-1][2][0].startswith("synorix:suivi:serveur:")
    assert suivi_erreurs.avant_envoi(_erreur(1, "javascript", 3), {}) is None
    assert faux_redis.appels[-1][2][0].startswith("synorix:suivi:interface:")


@pytest.fixture
def redis_jetable(monkeypatch):
    """Base 12 du Redis jetable : les plafonds communs y sont comptés pour de vrai (script exécuté par Redis)."""
    if not os.environ.get("SYNORIX_TEST_REDIS_URL"):
        pytest.skip("Redis jetable requis (SYNORIX_TEST_REDIS_URL)")
    import redis
    url = urlsplit(os.environ["SYNORIX_TEST_REDIS_URL"])._replace(path="/12").geturl()
    serveur = redis.Redis.from_url(url, decode_responses=True)

    def vider():
        for cle in list(serveur.scan_iter("synorix:suivi:*")):
            serveur.delete(cle)
    vider()
    monkeypatch.setattr(get_settings(), "REDIS_URL", url)
    suivi_erreurs._redis_muet_jusqu_a = 0.0
    yield serveur
    vider()
    serveur.close()


JOUR_0 = 20_000 * 86400.0


@pytest.mark.parametrize("famille", ["serveur", "interface"])
def test_plafonds_communs_de_chaque_famille_dans_un_vrai_redis(redis_jetable, famille):
    (_, par_heure), (_, par_jour) = suivi_erreurs.PLAFONDS[famille]

    def partis(instant, tentatives=par_jour + 20):
        return sum(suivi_erreurs.plafond_commun((famille, instant, i), famille, maintenant=instant + i) for i in range(tentatives))
    assert partis(JOUR_0) == par_heure, "erreurs toutes différentes : le plafond de l'heure tient"
    restant, heure = par_jour - par_heure, 1
    while restant > 0:
        assert partis(JOUR_0 + heure * 3600) == min(par_heure, restant)
        restant, heure = restant - par_heure, heure + 1
    assert partis(JOUR_0 + heure * 3600) == 0, "le plafond du jour est atteint"
    assert partis(JOUR_0 + 86400) == par_heure, "le lendemain, tout rouvre"
    assert redis_jetable.get(f"synorix:suivi:{famille}:86400:20000") == str(par_jour), "seuls les envois sont comptés"
    autre = "interface" if famille == "serveur" else "serveur"
    assert suivi_erreurs.plafond_commun(("autre",), autre, maintenant=JOUR_0 + heure * 3600) is True, "une famille ne ferme pas l'autre"


def test_plafond_commun_d_un_meme_endroit_dans_un_vrai_redis(redis_jetable):
    def partis(instant, endroit=ENDROIT):
        return sum(suivi_erreurs.plafond_commun(endroit, maintenant=instant + i) for i in range(8))
    assert partis(JOUR_0) == 5 and partis(JOUR_0 + 3600) == 5 and partis(JOUR_0 + 7200) == 0, "5 par heure, 10 par jour"
    assert partis(JOUR_0 + 7200, ("un", "autre", "endroit")) == 5, "un autre endroit du code n'est pas retenu"
    assert partis(JOUR_0 + 86400) == 5
    # Compté dans Redis, pas dans le processus : un redémarrage ou un autre processus repart du même compte.
    lieu = hashlib.sha256(repr(ENDROIT).encode()).hexdigest()[:16]
    assert redis_jetable.get(f"synorix:suivi:lieu:{lieu}:86400:20000") == "10"
    assert redis_jetable.get("synorix:suivi:serveur:86400:20000") == "15"
    durees = {cle: redis_jetable.ttl(cle) for cle in redis_jetable.scan_iter("synorix:suivi:*")}
    assert len(durees) == 13, durees      # famille : 4 heures et 2 jours ; cet endroit : 3 et 2 ; l'autre : 1 et 1
    assert all((3600 < duree <= 7200) if ":3600:" in cle else (86400 < duree <= 172800) for cle, duree in durees.items()), durees


# ═══ 5. Version déployée ══════════════════════════════════════════════════════════════════════

def test_version_deployee_lue_dans_git_sans_lancer_git(tmp_path):
    sha, autre = "a1b2c3d4" * 5, "0f" * 20
    depot = tmp_path / ".git"
    assert suivi_erreurs.version_deployee(depot) is None                 # pas de dépôt (archive déployée)
    (depot / "refs" / "heads").mkdir(parents=True)
    (depot / "HEAD").write_text(sha + "\n")                              # tête détachée
    assert suivi_erreurs.version_deployee(depot) == sha
    (depot / "HEAD").write_text("ref: refs/heads/main\n")
    (depot / "refs" / "heads" / "main").write_text(autre + "\n")         # branche, fichier de référence
    assert suivi_erreurs.version_deployee(depot) == autre
    (depot / "refs" / "heads" / "main").unlink()
    assert suivi_erreurs.version_deployee(depot) is None                 # ni fichier ni références compactées
    (depot / "packed-refs").write_text(f"# pack-refs with: peeled fully-peeled sorted\n{'9' * 40} refs/heads/autre\n{sha} refs/heads/main\n")
    assert suivi_erreurs.version_deployee(depot) == sha                  # références compactées (après `git gc`)
    (depot / "packed-refs").write_text(f"{'9' * 40} refs/heads/main-ancienne\n{autre} refs/heads/main\n")
    assert suivi_erreurs.version_deployee(depot) == autre                # la branche exacte, pas une qui commence pareil
    for tete in ("n'importe quoi", sha + " et autre chose", sha + "0f"):
        (depot / "HEAD").write_text(tete + "\n")
        assert suivi_erreurs.version_deployee(depot) is None             # rien d'autre qu'un commit ne sert de version
    reelle = suivi_erreurs.version_deployee()
    assert reelle is None or re.fullmatch(r"[0-9a-f]{40}", reelle)


# ═══ 6. Route d'essai de l'exploitant ═════════════════════════════════════════════════════════

@pytest.mark.parametrize("entetes", [{}, {"Authorization": "Bearer mauvais"}, {"Authorization": "Bearer "}])
def test_route_d_essai_introuvable_sans_le_jeton_ops(client, monkeypatch, entetes):
    for jeton in ("", "s3cr3t-ops"):
        monkeypatch.setattr(get_settings(), "METRICS_TOKEN", jeton)
        for requete in ("", "?ou=worker", "?ou=nimporte"):
            reponse = client.post("/api/ops/erreur-volontaire" + requete, headers=entetes)
            assert reponse.status_code == 404, (jeton, requete)


@pytest.mark.skipif(DSN_POSE, reason="suite lancée avec SENTRY_DSN : le suivi est allumé exprès")
def test_route_d_essai_dit_que_le_suivi_est_eteint(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "METRICS_TOKEN", "s3cr3t-ops")
    bon = {"Authorization": "Bearer s3cr3t-ops"}
    for requete in ("", "?ou=worker"):
        reponse = client.post("/api/ops/erreur-volontaire" + requete, headers=bon)
        assert reponse.status_code == 409 and "SENTRY_DSN" in reponse.json()["detail"]
    assert client.post("/api/ops/erreur-volontaire?ou=nimporte", headers=bon).status_code == 422


def test_route_d_essai_cote_worker_la_tache_part_en_file_sans_insister(client, monkeypatch, caplog):
    """`ou=worker` : 202 quand la tâche est en file ; file injoignable : 503 tout de suite, une ligne au journal."""
    from tasks import celery_app
    from tasks.essai_suivi import NOM

    monkeypatch.setattr(get_settings(), "METRICS_TOKEN", "s3cr3t-ops")
    monkeypatch.setattr(suivi_erreurs, "actif", lambda: True)
    envois = []
    monkeypatch.setattr(celery_app, "send_task", lambda *a, **k: envois.append((a, k)))
    bon = {"Authorization": "Bearer s3cr3t-ops"}
    reponse = client.post("/api/ops/erreur-volontaire?ou=worker", headers=bon)
    assert reponse.status_code == 202 and reponse.json() == {"detail": "Erreur volontaire envoyée au worker."}
    assert envois == [((NOM,), {"retry": False, "ignore_result": True})], "sans nouvel essai : une file arrêtée répond vite"

    def file_arretee(*_, **__):
        raise ConnectionError("redis://:motdepasse@hote:6379/0 injoignable")
    monkeypatch.setattr(celery_app, "send_task", file_arretee)
    with caplog.at_level(logging.DEBUG):
        reponse = client.post("/api/ops/erreur-volontaire?ou=worker", headers=bon)
    assert reponse.status_code == 503 and reponse.json() == {"detail": "La file des tâches ne répond pas."}
    lignes = [(r.levelname, r.getMessage()) for r in caplog.records if "Essai du suivi" in r.getMessage()]
    assert lignes == [("WARNING", "Essai du suivi des erreurs : file des tâches injoignable (ConnectionError)")]


def test_route_d_essai_cote_api_leve_l_erreur_volontaire(monkeypatch):
    """`ou=api` (le défaut), suivi allumé : l'erreur est levée pour de vrai, donc 500 comme toute erreur imprévue."""
    from fastapi.testclient import TestClient

    from main import app
    monkeypatch.setattr(get_settings(), "METRICS_TOKEN", "s3cr3t-ops")
    monkeypatch.setattr(suivi_erreurs, "actif", lambda: True)
    with pytest.raises(suivi_erreurs.ErreurVolontaire, match="levée exprès dans l'API"):
        TestClient(app).post("/api/ops/erreur-volontaire", headers={"Authorization": "Bearer s3cr3t-ops"})
    reponse = TestClient(app, raise_server_exceptions=False).post("/api/ops/erreur-volontaire?ou=api",
                                                                 headers={"Authorization": "Bearer s3cr3t-ops"})
    assert reponse.status_code == 500


def test_la_tache_d_essai_du_worker_est_enregistree_et_n_est_jamais_planifiee():
    from tasks import celery_app
    from tasks.essai_suivi import NOM

    assert NOM in celery_app.tasks and celery_app.tasks[NOM].ignore_result is True
    assert NOM not in {entree["task"] for entree in celery_app.conf.beat_schedule.values()}
    with pytest.raises(suivi_erreurs.ErreurVolontaire):
        celery_app.tasks[NOM]()


# ═══ 7. Les alertes de plafond d'IA atteignent l'exploitant ═══════════════════════════════════

def test_les_plafonds_communs_d_ia_sont_journalises_en_erreur(db_session, caplog, monkeypatch):
    """Ces deux lignes n'atteignaient personne (WARNING). En ERROR, elles deviennent une alerte du suivi : plafond de
    la plateforme atteint = plus aucune analyse ni mémoire pour personne."""
    from datetime import datetime, timedelta

    from models.depot_entreprise import CoutIA
    from models.organization import Organization
    from services import budget_ia

    for nom in ("BUDGET_IA_JOUR_EUR", "BUDGET_IA_PLATEFORME_JOUR_EUR", "BUDGET_IA_ESSAIS_JOUR_EUR"):
        monkeypatch.delenv(nom, raising=False)
    for oid, plan, eur in (("payant-1", "pro", 55.0), ("payant-2", "pro", 55.0), ("gratuit-1", "free", 31.0), ("gratuit-2", "free", 0.0)):
        db_session.add(Organization(id=oid, name="", plan=plan))
        if eur:
            db_session.add(CoutIA(organization_id=oid, usage="analyse", modele="m", cout_usd=0.0, cout_eur=eur,
                                  created_at=datetime.utcnow() - timedelta(hours=1)))
    db_session.commit()
    with caplog.at_level("WARNING", logger="services.budget_ia"):
        assert budget_ia.raison_de_refus(db_session, "gratuit-2") == budget_ia.MSG_ESSAIS            # 31 € d'essais
        db_session.add(CoutIA(organization_id="payant-1", usage="analyse", modele="m", cout_usd=0.0, cout_eur=20.0,
                              created_at=datetime.utcnow() - timedelta(hours=1)))
        db_session.commit()
        assert budget_ia.raison_de_refus(db_session, "payant-2") == budget_ia.MSG_PLATEFORME          # 161 € en tout
    alertes = [(r.levelname, r.getMessage()) for r in caplog.records if r.getMessage().startswith("ALERTE plafond IA")]
    assert [niveau for niveau, _ in alertes] == ["ERROR", "ERROR"]
    assert "essais gratuits" in alertes[0][1] and "plateforme" in alertes[1][1]
    assert not any("payant" in texte or "gratuit-" in texte for _, texte in alertes), "des montants, aucun identifiant"


# ═══ 8. Le banc : ce qui part réellement ══════════════════════════════════════════════════════

CHAMPS_PERMIS = {"event_id", "timestamp", "level", "platform", "logger", "transaction", "release", "environment",
                 "server_name", "fingerprint", "sdk", "exception", "threads", "logentry", "request", "tags", "contexts"}


@pytest.fixture(scope="module")
def banc():
    env = {c: v for c, v in os.environ.items() if not c.startswith(("SENTRY_", "SYNORIX_TEST_"))}
    essai = subprocess.run([sys.executable, str(BACKEND / "tests" / "banc_suivi_erreurs.py")], cwd=BACKEND, env=env,
                           capture_output=True, text=True, timeout=300)
    assert essai.returncode == 0, "le banc s'est arrêté :\n" + essai.stderr[-3000:]
    return json.loads(essai.stdout)


def _evenements(banc, scenario):
    return banc["scenarios"][scenario]["evenements"]


def _erreurs(evenement):
    return [(e.get("type"), e.get("value")) for e in (evenement.get("exception") or {}).get("values", [])]


def test_banc_rien_d_autre_que_des_erreurs_ne_part(banc):
    """Ni trace de performance, ni journal, ni session, ni rapport du client : des événements d'erreur, vers la seule
    adresse du projet, même avec SENTRY_SPOTLIGHT et SENTRY_DEBUG posés dans l'environnement."""
    types = {t for s in banc["scenarios"].values() for t in s["types"]}
    assert types == {"event"}
    assert banc["chemins"] == ["/api/42/envelope/"]
    for scenario in banc["scenarios"].values():
        for evenement in scenario["evenements"]:
            assert set(evenement) <= CHAMPS_PERMIS, set(evenement) - CHAMPS_PERMIS
            assert evenement["sdk"]["integrations"] == ["atexit", "dedupe", "excepthook", "fastapi", "logging",
                                                         "starlette", "threading", "unraisablehook"]


def test_banc_reglages_du_sdk_tels_qu_il_les_applique(banc):
    """Lus dans le SDK après son démarrage : ce que nos réglages donnent une fois ses défauts et l'environnement passés."""
    assert banc["avant_envoi_est_le_notre"] is True
    assert banc["reglages"] == {
        "data_collection": {
            "user_info": False, "cookies": {"mode": "off"}, "http_headers": {"request": {"mode": "off"}}, "http_bodies": [],
            "url_query_params": {"mode": "off"}, "graphql": {"document": False, "variables": False},
            "gen_ai": {"inputs": False, "outputs": False}, "mcp": {"inputs": False, "outputs": False},
            "database_query_data": False, "queues": False, "stack_frame_variables": False,
            "frame_context_lines": 5},        # seul défaut du SDK gardé : cinq lignes de notre code autour de l'erreur
        "max_breadcrumbs": 0, "max_request_body_size": "never", "auto_session_tracking": False, "send_client_reports": False,
        "trace_propagation_targets": [], "traces_sample_rate": None, "debug": False, "spotlight": False,
        "environment": "developpement", "release": suivi_erreurs.version_deployee(), "shutdown_timeout": 2,
    }


def test_banc_aucun_secret_de_la_requete_ne_part(banc):
    """Jeton, cookie, adresse IP, signature de la chaîne de requête, corps, en-tête, variable locale, adresse e-mail,
    SIRET, téléphone, nom de fichier : posés exprès dans la requête, le code et le message, absents de ce qui part."""
    assert len(banc["brut"]) > 50_000, "le banc a bien envoyé des événements"
    for nom, valeur in banc["secrets"].items():
        assert valeur not in banc["brut"], nom
    for champ in ('"vars"', '"headers"', '"cookies"', '"query_string"', '"data"', '"env"', '"user"', '"extra"',
                  '"breadcrumbs"', '"modules"', '"params"'):
        assert champ not in banc["brut"], champ


def test_banc_une_erreur_imprevue_donne_un_seul_evenement_rattache_a_l_organisation(banc):
    """La même exception passe par le journal de l'appli, par l'intégration et par le journal d'uvicorn : une alerte."""
    assert banc["scenarios"]["erreur_route"]["statut"] == 500
    (evenement,) = _evenements(banc, "erreur_route")
    assert _erreurs(evenement)[-1] == ("ValueError", "valeur refusée pour [e-mail], SIRET [numéro], joignable au [numéro], "
                                                     "pièce « [fichier].pdf »")
    assert evenement["tags"] == {"role": "api", "org": banc["org_id"]}
    assert evenement["request"] == {"url": "/api/banc/erreur/projet-abc", "method": "POST"}
    assert evenement["transaction"] == "/api/banc/erreur/{projet}"
    assert evenement["level"] == "error" and evenement["platform"] == "python" and evenement["environment"] == "developpement"
    cadres = evenement["exception"]["values"][-1]["stacktrace"]["frames"]
    assert cadres[-1]["function"] == "erreur" and cadres[-1]["in_app"] is True and "raise ValueError" in cadres[-1]["context_line"]
    assert all(set(cadre) <= set(suivi_erreurs._CHAMPS_CADRE) for cadre in cadres)


def test_banc_route_a_session_courte_rattachee_aussi(banc):
    (evenement,) = _evenements(banc, "compte_court")
    assert evenement["tags"] == {"role": "api", "org": banc["org_id"]}


def test_banc_les_5xx_voulus_partent_pas_les_4xx(banc):
    assert banc["scenarios"]["http_503"]["statut"] == 503
    (evenement,) = _evenements(banc, "http_503")
    assert _erreurs(evenement) == [("HTTPException", "Service momentanément indisponible.")]
    for scenario, statut in (("http_404", 404), ("sans_jeton_401", 401), ("corps_refuse_422", 422)):
        assert banc["scenarios"][scenario]["statut"] == statut
        assert _evenements(banc, scenario) == []


def test_banc_une_ligne_error_du_journal_part_masquee_pas_un_warning(banc):
    (evenement,) = _evenements(banc, "journal")
    assert evenement["logentry"] == {"formatted": "Webhook refusé pour [e-mail] (pièce Mémoire technique [fichier].pdf)"}
    assert evenement["logger"] == "banc.metier" and "exception" not in evenement
    fonctions = [cadre.get("function") for cadre in evenement["threads"]["values"][0]["stacktrace"]["frames"]]
    assert "lignes_de_journal" in fonctions, "l'endroit du code qui a écrit la ligne"


def test_banc_les_fils_detaches_sont_couverts_et_gardent_l_organisation(banc):
    """Analyse et mémoire tournent dans des fils détachés de l'API : une erreur rattrapée et journalisée, une erreur
    que rien ne rattrape."""
    non_rattrapee, rattrapee = sorted(_evenements(banc, "fils"), key=lambda e: _erreurs(e)[0][0])   # deux fils en même temps
    assert _erreurs(rattrapee) == [("RuntimeError", "analyse en échec pour [e-mail]")]
    assert rattrapee["logentry"] == {"formatted": "Analyse en échec (fil détaché)"}
    assert _erreurs(non_rattrapee) == [("KeyError", "'lots'")]
    assert non_rattrapee["exception"]["values"][0]["mechanism"]["handled"] is False
    for evenement in (rattrapee, non_rattrapee):
        assert evenement["tags"] == {"role": "api", "org": banc["org_id"]}


def test_banc_l_organisation_ne_deborde_pas_sur_la_requete_suivante(banc):
    (evenement,) = _evenements(banc, "sans_compte")
    assert evenement["tags"] == {"role": "api"}


def test_banc_un_flux_qui_casse_part_un_flux_abandonne_par_le_client_non(banc):
    (evenement,) = _evenements(banc, "flux")
    assert ("ConnectionError", "flux coupé en cours de route") in _erreurs(evenement)
    assert _evenements(banc, "flux_abandonne") == [], "un onglet fermé pendant le suivi d'une analyse n'est pas une panne"


def test_banc_route_d_essai_de_l_exploitant(banc):
    for scenario in ("ops_sans_jeton", "ops_mauvais_jeton"):
        assert banc["scenarios"][scenario]["statut"] == 404 and _evenements(banc, scenario) == []
    assert banc["scenarios"]["ops"]["statut"] == 500
    (evenement,) = _evenements(banc, "ops")
    assert _erreurs(evenement)[-1] == ("ErreurVolontaire", "Essai du suivi des erreurs : erreur levée exprès dans l'API")
    assert evenement["tags"] == {"role": "api"}


def test_banc_la_meme_erreur_en_boucle_part_cinq_fois(banc):
    assert banc["scenarios"]["boucle"]["statut"] == 500
    assert len(_evenements(banc, "boucle")) == dict(suivi_erreurs.MAX_PAR_ERREUR)[3600]


def test_banc_erreur_d_interface_transmise_hors_du_contexte_de_la_requete(banc):
    assert banc["scenarios"]["interface"]["statut"] == 204
    (evenement,) = _evenements(banc, "interface")
    assert evenement["platform"] == "javascript" and evenement["logger"] == "interface"
    assert evenement["tags"] == {"role": "interface", "genre": "ecran"}, "ni organisation, ni rôle de l'API"
    assert evenement["request"] == {"url": "/projects/1b2c3d4e-aaaa-bbbb-cccc-1234567890ab/analyse"}
    assert "transaction" not in evenement, "pas la route qui a porté le signalement"
    assert _erreurs(evenement) == [("TypeError", "Cannot read properties of undefined (reading 'lots') pour [e-mail]")]
    assert evenement["exception"]["values"][0]["mechanism"] == {"type": "react.errorboundary", "handled": False}
    cadres = evenement["exception"]["values"][0]["stacktrace"]["frames"]
    assert cadres[-1] == {"filename": "/assets/Project-DkW3x9.js", "abs_path": "http://localhost:3000/assets/Project-DkW3x9.js",
                          "function": "Ny", "lineno": 1, "colno": 23456, "in_app": True}
    assert cadres[1] == {"filename": "js.stripe.com/v3/", "lineno": 1, "colno": 99, "in_app": False}
    assert evenement["contexts"] == {"browser": {"name": "Chrome", "version": "143"},
                                     "react": {"componentStack": "at Lot (/assets/Project-DkW3x9.js:1:234)\nat div\nat Suspense"}}
    (sans_pile,) = _evenements(banc, "interface_sans_pile")
    assert sans_pile["tags"] == {"role": "interface", "genre": "script"} and "stacktrace" not in sans_pile["exception"]["values"][0]


def test_banc_rien_n_est_ajoute_aux_appels_sortants_ni_aux_processus_lances(banc):
    """Les appels du serveur vers l'IA, Stripe ou Clerk ne portent aucun en-tête de suivi ; LibreOffice et PDFium ne
    reçoivent aucune variable de plus."""
    assert banc["scenarios"]["sortant"]["statut"] == 200 and len(banc["sondes"]) == 2
    for entetes in banc["sondes"]:
        assert not {"sentry-trace", "baggage", "traceparent"} & set(entetes), entetes
    poses_par_le_banc = {"SENTRY_DSN", "SENTRY_SPOTLIGHT", "SENTRY_DEBUG"}
    assert {v for v in banc["variables_enfant"] if "SENTRY" in v.upper() or v.startswith("SUBPROCESS_")} == poses_par_le_banc


def test_banc_un_seul_fil_de_plus_dans_le_processus(banc):
    assert [f for f in banc["fils_du_processus"] if "sentry" in f.lower()] == ["sentry-sdk.BackgroundWorker"]


# ═══ 9. Un vrai worker ════════════════════════════════════════════════════════════════════════

@pytest.mark.skipif(not os.environ.get("SYNORIX_TEST_REDIS_URL"), reason="Redis jetable requis (SYNORIX_TEST_REDIS_URL)")
def test_un_vrai_worker_envoie_l_erreur_d_une_tache(tmp_path):
    """De bout en bout, comme sur le serveur : worker à processus enfants (`prefork`), suivi allumé avant leur
    lancement, tâche d'essai envoyée par la file. L'enfant est remplacé après chaque tâche : le second envoi vient
    d'un processus né après coup, et les deux sont comptés au même endroit de Redis. Base 13 du Redis jetable, pour
    ne croiser aucune autre file."""
    import redis

    sys.path.insert(0, str(BACKEND / "tests"))
    from banc_suivi_erreurs import Recepteur
    from tasks.essai_suivi import NOM

    recepteur = Recepteur()
    url = urlsplit(os.environ["SYNORIX_TEST_REDIS_URL"])._replace(path="/13").geturl()
    serveur = redis.Redis.from_url(url, decode_responses=True)
    assert serveur.llen("celery") == 0, "des tâches attendent déjà dans cette base : le worker les exécuterait"

    def oublier_les_comptes():
        for cle in list(serveur.scan_iter("synorix:suivi:*")):
            serveur.delete(cle)
    oublier_les_comptes()
    env = {**{c: v for c, v in os.environ.items() if not c.startswith("SENTRY_")}, "REDIS_URL": url, "DEBUG": "true",
           "DATABASE_URL": f"sqlite:///{tmp_path / 'worker.db'}", "SENTRY_DSN": recepteur.dsn,
           "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"}
    journal = tmp_path / "worker.log"
    celery = [sys.executable, "-m", "celery", "-A", "tasks"]
    with journal.open("w") as sortie:
        worker = subprocess.Popen(celery + ["worker", "-l", "info", "--pool", "prefork", "-c", "1", "--max-tasks-per-child", "1",
                                            "--without-gossip", "--without-mingle", "--without-heartbeat"],
                                  cwd=BACKEND, env=env, stdout=sortie, stderr=subprocess.STDOUT)
    try:
        for _ in range(2):
            envoi = subprocess.run(celery + ["call", NOM], cwd=BACKEND, env=env, capture_output=True, text=True, timeout=60)
            assert envoi.returncode == 0, envoi.stderr[-800:]
        for _ in range(120):                 # 60 s au plus : démarrage du worker, les tâches, puis les envois
            if len(recepteur.recus) >= 2 or worker.poll() is not None:
                break
            time.sleep(0.5)
        time.sleep(1.5)                      # un événement de trop pour la même erreur arriverait ici
        lu = journal.read_text(encoding="utf-8", errors="replace")
        elements = [e for r in recepteur.recus for e in r["elements"]]
        assert [e["type"] for e in elements] == ["event", "event"], lu[-1500:]
        for element in elements:
            evenement = element["corps"]
            assert _erreurs(evenement) == [("ErreurVolontaire", "Essai du suivi des erreurs : erreur levée exprès dans le worker")]
            assert evenement["tags"] == {"role": "worker"} and evenement["transaction"] == NOM
            assert set(evenement) <= CHAMPS_PERMIS
        assert all('"vars"' not in recu["brut"] for recu in recepteur.recus)
        assert "Suivi des erreurs : allumé (worker)" in lu
        enfants = set(re.findall(r"ERROR/(ForkPoolWorker-\d+)\] Task " + re.escape(NOM), lu))
        assert len(enfants) == 2, f"deux processus enfants attendus, vu {enfants}"
        comptes = {cle: serveur.get(cle) for cle in serveur.scan_iter("synorix:suivi:*")}
        assert len(comptes) == 4 and set(comptes.values()) == {"2"}, comptes
        assert sum(":lieu:" in cle for cle in comptes) == 2 and sum(":serveur:" in cle for cle in comptes) == 2
    finally:
        worker.terminate()
        try:
            worker.wait(timeout=20)
        except subprocess.TimeoutExpired:
            worker.kill()
            worker.wait(timeout=10)
        serveur.delete("celery")             # la file était vide au départ : ce qui y reste vient d'ici
        oublier_les_comptes()
        serveur.close()
