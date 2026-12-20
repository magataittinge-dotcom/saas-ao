"""POST /api/erreurs-interface — les erreurs d'écran de l'interface remontent au serveur (audit de décembre, point 18).

Publique mais bornée, comme /api/csp-rapport : 204, 413 au-delà de 16 Ko, 415 hors JSON, 400 si illisible, 429 au-delà
du débit par IP. Rien de ce qui arrive n'est cru : tout est réduit à une liste fermée de caractères et masqué avant le
journal et avant le suivi des erreurs. Ce que le service de suivi reçoit réellement est lu sur le banc
(tests/test_suivi_erreurs_audit_18.py)."""
import json
import logging
import re
from pathlib import Path

import pytest

from config import get_settings
from routers import erreurs_interface
from routers.erreurs_interface import cadres_de_pile, chemin_sur, composants_surs, navigateur, nom_sur
from services import suivi_erreurs
from services.rate_limit import limiter

RACINE = Path(__file__).resolve().parents[2]
CHROME = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 "
          "Safari/537.36")
SIGNALEMENT = {
    "nom": "TypeError",
    "message": "Cannot read properties of undefined (reading 'lots')",
    "pile": ("TypeError: Cannot read properties of undefined (reading 'lots')\n"
             "    at Ny (https://synorix.test/assets/Project-DkW3x9.js:1:23456)\n"
             "    at https://synorix.test/assets/index-abc.js:40:1234"),
    "composants": "\n    at Lot (https://synorix.test/assets/Project-DkW3x9.js:1:234)\n    at div\n    at Suspense",
    "page": "/projects/1b2c3d4e-aaaa-bbbb-cccc-1234567890ab/analyse",
    "origine": "ecran",
}


@pytest.fixture(autouse=True)
def _front(monkeypatch):
    monkeypatch.setattr(get_settings(), "FRONTEND_URL", "https://synorix.test")


@pytest.fixture
def envois(monkeypatch):
    """Ce que la route remet au suivi des erreurs (éteint dans la suite : rien ne part)."""
    recus = []
    monkeypatch.setattr(suivi_erreurs, "envoyer", lambda evenement, role: recus.append((evenement, role)) or True)
    return recus


@pytest.fixture
def debit_actif():
    prev = limiter.enabled
    limiter.enabled = True
    try:
        limiter.reset()
    except Exception:
        pass
    yield
    limiter.enabled = prev
    try:
        limiter.reset()
    except Exception:
        pass


def _post(client, corps, type_contenu="application/json", **entetes):
    return client.post("/api/erreurs-interface", content=corps if isinstance(corps, bytes) else json.dumps(corps),
                       headers={"content-type": type_contenu, **entetes})


# ─── La route ────────────────────────────────────────────────────────────────────────────────

def test_bornes_de_la_route():
    assert (erreurs_interface.MAX_CORPS_OCTETS, erreurs_interface.LIMITE_DEBIT) == (16 * 1024, "20/minute")
    assert (erreurs_interface.MAX_CADRES, erreurs_interface.MAX_LIGNES_COMPOSANTS) == (50, 40)
    assert erreurs_interface.MECANISMES == {"ecran": "react.errorboundary", "script": "onerror", "promesse": "onunhandledrejection"}


def test_204_sans_authentification_et_l_evenement_remis_au_suivi(envois):
    from fastapi.testclient import TestClient

    from main import app
    # Sans aucun jeton ni surcharge d'authentification : la route est publique.
    r = TestClient(app).post("/api/erreurs-interface", content=json.dumps(SIGNALEMENT),
                             headers={"content-type": "application/json", "user-agent": CHROME})
    assert r.status_code == 204 and r.content == b""
    ((evenement, role),) = envois
    assert role == "interface"
    assert evenement == {
        "platform": "javascript", "level": "error", "logger": "interface",
        "exception": {"values": [{
            "type": "TypeError", "value": "Cannot read properties of undefined (reading 'lots')",
            "mechanism": {"type": "react.errorboundary", "handled": False},
            "stacktrace": {"frames": [
                {"filename": "/assets/index-abc.js", "abs_path": "https://synorix.test/assets/index-abc.js",
                 "lineno": 40, "colno": 1234, "in_app": True},
                {"filename": "/assets/Project-DkW3x9.js", "abs_path": "https://synorix.test/assets/Project-DkW3x9.js",
                 "function": "Ny", "lineno": 1, "colno": 23456, "in_app": True}]},
        }]},
        "request": {"url": "/projects/1b2c3d4e-aaaa-bbbb-cccc-1234567890ab/analyse"},
        "tags": {"genre": "ecran"},
        "contexts": {"browser": {"name": "Chrome", "version": "143"},
                     "react": {"componentStack": "at Lot (/assets/Project-DkW3x9.js:1:234)\nat div\nat Suspense"}},
    }


def test_la_reduction_du_suivi_garde_tout_ce_que_la_route_construit(envois, client):
    """La liste fermée de `suivi_erreurs.reduire` et la route vont ensemble : rien de l'événement n'est perdu en route."""
    assert _post(client, SIGNALEMENT, **{"user-agent": CHROME}).status_code == 204
    evenement = envois[0][0]
    assert suivi_erreurs.reduire(evenement) == evenement


def test_suivi_eteint_la_route_repond_quand_meme_204_et_journalise(client, caplog):
    with caplog.at_level(logging.DEBUG):
        assert _post(client, SIGNALEMENT, **{"user-agent": CHROME}).status_code == 204
    (ligne,) = [r for r in caplog.records if r.name == "routers.erreurs_interface"]
    assert ligne.levelno == logging.WARNING, "une ligne ERROR deviendrait une erreur du serveur dans le suivi"
    assert ligne.getMessage() == ("Erreur d'interface (ecran) : TypeError : Cannot read properties of undefined (reading 'lots') ; "
                                  "page=/projects/1b2c3d4e-aaaa-bbbb-cccc-1234567890ab/analyse "
                                  "fichier=/assets/Project-DkW3x9.js:1:23456 navigateur=Chrome 143")


def test_corps_minimal_accepte_avec_ses_valeurs_par_defaut(client, envois, caplog):
    with caplog.at_level(logging.DEBUG):
        assert _post(client, {}).status_code == 204
    assert [r.getMessage() for r in caplog.records if r.name == "routers.erreurs_interface"] == [
        "Erreur d'interface (script) : Error :  ; page=/ fichier=? navigateur=autre "]
    evenement = envois[0][0]
    assert evenement["exception"]["values"] == [{"type": "Error", "value": "", "mechanism": {"type": "onerror", "handled": False}}]
    assert evenement["request"] == {"url": "/"} and evenement["tags"] == {"genre": "script"}
    assert evenement["contexts"] == {"browser": {"name": "autre", "version": ""}}


def test_le_journal_nomme_le_dernier_fichier_de_notre_code(client, caplog):
    """L'erreur est levée dans un script tiers appelé par le nôtre : le journal dit où, chez nous."""
    pile = ("TypeError: x\n    at tiers (https://js.stripe.com/v3/:1:99)\n"
            "    at Ny (https://synorix.test/assets/Project-DkW3x9.js:1:23456)\n    at https://synorix.test/assets/index-abc.js:40:1234")
    with caplog.at_level(logging.DEBUG):
        assert _post(client, {**SIGNALEMENT, "pile": pile}).status_code == 204
        assert _post(client, {**SIGNALEMENT, "pile": "TypeError: x\n    at tiers (https://js.stripe.com/v3/:1:99)"}).status_code == 204
    lignes = [r.getMessage() for r in caplog.records if r.name == "routers.erreurs_interface"]
    assert [ligne.split("fichier=")[1].split(" ")[0] for ligne in lignes] == ["/assets/Project-DkW3x9.js:1:23456", "js.stripe.com/v3/:1:99"]


def test_content_type_avec_charset_accepte(client):
    assert _post(client, SIGNALEMENT, "application/json; charset=utf-8").status_code == 204


@pytest.mark.parametrize("type_contenu", ["text/plain", "application/csp-report", "multipart/form-data",
                                           "application/x-www-form-urlencoded"])
def test_autre_type_de_contenu_415(client, envois, type_contenu):
    assert _post(client, SIGNALEMENT, type_contenu).status_code == 415
    assert envois == []


@pytest.mark.parametrize("corps", [
    b"pas du json", b"[1, 2]", b'"texte"', b"null",
    json.dumps({**SIGNALEMENT, "origine": "ailleurs"}).encode(),
    json.dumps({**SIGNALEMENT, "nom": "x" * 101}).encode(),
    json.dumps({**SIGNALEMENT, "message": "x" * 2001}).encode(),
    json.dumps({**SIGNALEMENT, "pile": "x" * 8001}).encode(),
    json.dumps({**SIGNALEMENT, "composants": "x" * 4001}).encode(),
    json.dumps({**SIGNALEMENT, "page": "/" + "x" * 500}).encode(),
    json.dumps({**SIGNALEMENT, "message": {"objet": 1}}).encode(),
])
def test_corps_illisible_ou_hors_bornes_400(client, envois, corps):
    assert _post(client, corps).status_code == 400
    assert envois == []


def test_corps_au_dela_du_plafond_413_par_content_length(client, envois):
    gros = json.dumps({"message": "x", "inconnu": "x" * (erreurs_interface.MAX_CORPS_OCTETS + 10)})
    assert _post(client, gros).status_code == 413
    assert envois == []


def test_corps_au_dela_du_plafond_413_en_flux_sans_content_length(client, envois):
    """Sans Content-Length (envoi par morceaux) : la lecture s'arrête au dépassement."""
    def morceaux():
        for _ in range(100):                  # 100 x 1 Ko ; l'arrêt doit venir bien avant la fin
            yield b"x" * 1024
    r = client.post("/api/erreurs-interface", content=morceaux(), headers={"content-type": "application/json"})
    assert r.status_code == 413 and envois == []


def test_un_corps_annonce_trop_gros_est_refuse_sans_etre_lu():
    import asyncio

    from fastapi import HTTPException

    class Requete:
        headers = {"content-length": str(erreurs_interface.MAX_CORPS_OCTETS + 1)}

        def stream(self):
            raise AssertionError("le corps ne doit pas être lu")

    with pytest.raises(HTTPException) as refus:
        asyncio.run(erreurs_interface._lire_corps_borne(Requete()))
    assert refus.value.status_code == 413


def test_un_champ_inconnu_est_ignore(client, envois):
    """Une interface plus récente que le serveur (déploiement en cours) reste entendue."""
    assert _post(client, {**SIGNALEMENT, "champ_de_demain": "x"}).status_code == 204
    assert "champ_de_demain" not in json.dumps(envois)


def test_le_plus_gros_signalement_de_l_interface_passe(client, envois):
    """Les coupes de l'interface (frontend/src/lib/signalerErreur.ts) tiennent dans les bornes du serveur."""
    source = (RACINE / "frontend" / "src" / "lib" / "signalerErreur.ts").read_text(encoding="utf-8")
    coupes = {champ: int(n) for champ, n in re.findall(r"^    (\w+): \(?[\w. |']+\)?\.slice\(0, (\d+)\),$", source, re.M)}
    assert coupes == {"nom": 100, "message": 1000, "pile": 6000, "composants": 3000, "page": 300}
    bornes = {nom: champ.metadata[0].max_length for nom, champ in erreurs_interface._Signalement.model_fields.items()
              if nom != "origine"}
    assert all(coupes[champ] <= bornes[champ] for champ in coupes), (coupes, bornes)
    plafond_interface = int(re.search(r"export const MAX_OCTETS = ([\d_]+)", source).group(1).replace("_", ""))
    assert plafond_interface < erreurs_interface.MAX_CORPS_OCTETS
    plein = {"nom": "E" * 100, "message": "m" * 1000, "pile": "p" * 6000, "composants": "c" * 3000,
             "page": "/" + "x" * 299, "origine": "promesse"}
    assert len(json.dumps(plein)) < plafond_interface
    assert _post(client, plein).status_code == 204 and len(envois) == 1


def test_les_champs_envoyes_par_l_interface_sont_ceux_du_serveur():
    source = (RACINE / "frontend" / "src" / "lib" / "signalerErreur.ts").read_text(encoding="utf-8")
    interface = re.search(r"export interface Signalement \{\n(.*?)\n\}", source, re.S).group(1)
    assert set(re.findall(r"^  (\w+):", interface, re.M)) == set(erreurs_interface._Signalement.model_fields)
    origines = set(re.search(r"export type OrigineErreur = (.*)", source).group(1).replace("'", "").split(" | "))
    assert origines == set(erreurs_interface.MECANISMES)


def test_429_au_dela_du_debit_par_ip(client, envois, debit_actif):
    codes = [_post(client, SIGNALEMENT).status_code for _ in range(25)]
    assert codes[:20] == [204] * 20
    assert set(codes[20:]) == {429}
    assert len(envois) == 20


# ─── Rien de ce qui arrive n'est cru ─────────────────────────────────────────────────────────

def test_rien_de_personnel_ni_de_forge_dans_le_journal_ni_dans_l_evenement(client, envois, caplog):
    hostile = {
        "nom": "TypeError\nERROR:    main — ligne forgée",
        "message": "refus pour jean.dupont@exemple.fr\r\nERROR:    main — ligne forgée\x00\x1b[31m\u202e, SIRET 12345678901234, "
                   "jeton Bearer abc.def.ghi",
        "pile": ("Error\n    at <script>alert(1)</script> (https://synorix.test/assets/a.js?sig=SIGNATURE#f:1:2)\n"
                 "    at f (https://jean.dupont:motdepasse@evil.test/x.js:3:4)\n"
                 "    at h (app.js?token=JETON:7:8)\n"
                 "    at g (javascript:alert(1):5:6)"),
        "composants": "at Lot (https://synorix.test/assets/a.js?token=JETON:1:2)\nERROR:    main — ligne forgée\x00\x1b[31m",
        "page": "https://evil.test/projects/jean.dupont@exemple.fr/abc?sig=SIGNATURE#frag\nERROR: forgée",
        "origine": "script",
    }
    with caplog.at_level(logging.DEBUG):
        assert _post(client, hostile, **{"user-agent": CHROME + "\nERROR: forgee", "authorization": "Bearer JETON-7f3a",
                                         "cookie": "__session=COOKIE-9c1d", "x-forwarded-for": "203.0.113.9"}).status_code == 204
    (ligne,) = [r.getMessage() for r in caplog.records if r.name == "routers.erreurs_interface"]
    ((evenement, _),) = envois
    # Le journal : une seule ligne, quoi qu'on envoie, sans rien de la personne ni de la requête.
    assert ligne == ("Erreur d'interface (script) : Error : refus pour [e-mail] ERROR: main — ligne forgée [31m , "
                     "SIRET [numéro], jeton Bearer [jeton] ; page=/projects/[e-mail]/abc fichier=/assets/a.js:1:2 navigateur=Chrome 143")
    # L'événement : le nom refusé est remplacé, les adresses réduites à leur fichier (ni identifiants, ni paramètres),
    # le cadre illisible écarté.
    assert evenement == {
        "platform": "javascript", "level": "error", "logger": "interface",
        "exception": {"values": [{
            "type": "Error",
            "value": "refus pour [e-mail] ERROR: main — ligne forgée [31m , SIRET [numéro], jeton Bearer [jeton]",
            "mechanism": {"type": "onerror", "handled": False},
            "stacktrace": {"frames": [
                {"filename": "app.js", "lineno": 7, "colno": 8, "in_app": False, "function": "h"},
                {"filename": "evil.test/x.js", "lineno": 3, "colno": 4, "in_app": False, "function": "f"},
                {"filename": "/assets/a.js", "abs_path": "https://synorix.test/assets/a.js", "lineno": 1, "colno": 2,
                 "in_app": True, "function": "<script>alert1<script>"}]},
        }]},
        "request": {"url": "/projects/[e-mail]/abc"},
        "tags": {"genre": "script"},
        "contexts": {"browser": {"name": "Chrome", "version": "143"},
                     "react": {"componentStack": "at Lot (/assets/a.js:1:2)\nERROR: main  ligne forgée[31m"}},
    }
    assert suivi_erreurs.reduire(evenement) == evenement


def test_une_moitie_de_caractere_est_refusee(client, envois):
    """« \\ud800 » seul ferait échouer l'écriture du journal : le corps est refusé avant."""
    assert _post(client, b'{"message": "a\\ud800b"}').status_code == 400 and envois == []


@pytest.mark.parametrize("corps", [
    # Jamais refermé : au-delà de 10 000 niveaux environ, le lecteur JSON abandonne par RecursionError.
    pytest.param(b"[" * erreurs_interface.MAX_CORPS_OCTETS, id="crochets jamais refermés"),
    pytest.param(b'{"nom":' + b"[" * 16000, id="champ jamais refermé"),
    pytest.param(b"[" * 8000 + b"]" * 8000, id="liste lisible, pas un signalement"),
    pytest.param(b'{"message":' + b"[" * 8000 + b"]" * 8000 + b"}", id="champ lisible, pas un texte"),
])
def test_un_corps_tres_imbrique_est_refuse_sans_erreur_du_serveur(envois, corps):
    """La route est publique : un corps fait pour épuiser le lecteur JSON donne un 400, jamais un 500 (qui partirait
    lui-même au suivi comme une erreur du serveur)."""
    from fastapi.testclient import TestClient

    from main import app
    reponse = _post(TestClient(app, raise_server_exceptions=False), corps)
    assert reponse.status_code == 400 and reponse.json() == {"detail": "Signalement illisible."}
    assert envois == []


def test_aucun_entete_n_est_lu_hors_type_de_contenu_et_navigateur():
    source = (Path(erreurs_interface.__file__)).read_text(encoding="utf-8")
    assert set(re.findall(r'headers\.get\("([\w-]+)"\)', source)) == {"content-type", "content-length", "user-agent"}
    assert "request.client" not in source and "cookies" not in source.split('"""', 2)[2]


# ─── Les fonctions de nettoyage ──────────────────────────────────────────────────────────────

def test_pile_de_chrome_du_plus_ancien_au_plus_recent():
    pile = ("TypeError: x is not a function\n"
            "    at Ny (https://synorix.test/assets/Project-DkW3x9.js:1:23456)\n"
            "    at async Promise.all (index 0)\n"
            "    at new Foo (https://js.stripe.com/v3/:1:99)\n"
            "    at Object.onClick (chrome-extension://abcdefgh/content.js:3:4)\n"
            "    at https://synorix.test/assets/index-abc.js:40:1234")
    assert cadres_de_pile(pile) == [
        {"filename": "/assets/index-abc.js", "abs_path": "https://synorix.test/assets/index-abc.js", "lineno": 40,
         "colno": 1234, "in_app": True},
        {"filename": "abcdefgh/content.js", "lineno": 3, "colno": 4, "in_app": False, "function": "Object.onClick"},
        {"filename": "js.stripe.com/v3/", "lineno": 1, "colno": 99, "in_app": False, "function": "new Foo"},
        {"filename": "/assets/Project-DkW3x9.js", "abs_path": "https://synorix.test/assets/Project-DkW3x9.js", "lineno": 1,
         "colno": 23456, "in_app": True, "function": "Ny"},
    ]


def test_pile_de_firefox_et_de_safari():
    pile = ("Ny@https://synorix.test/assets/Project-DkW3x9.js:1:23456\n"
            "promise callback*useEffect/<@https://synorix.test/assets/index-abc.js:40:1234\n"
            "@https://synorix.test/assets/index-abc.js:2:3\n")
    assert [(c.get("function"), c["filename"], c["lineno"], c["colno"]) for c in cadres_de_pile(pile)] == [
        (None, "/assets/index-abc.js", 2, 3),
        ("promise callback*useEffect<", "/assets/index-abc.js", 40, 1234),
        ("Ny", "/assets/Project-DkW3x9.js", 1, 23456),
    ]


def test_pile_en_developpement_avec_un_port_et_un_parametre(monkeypatch):
    monkeypatch.setattr(get_settings(), "FRONTEND_URL", "http://localhost:3000/")
    (cadre,) = cadres_de_pile("    at Lot (http://localhost:3000/src/pages/Project.tsx?t=1797:57:3)")
    assert cadre == {"filename": "/src/pages/Project.tsx", "abs_path": "http://localhost:3000/src/pages/Project.tsx",
                     "lineno": 57, "colno": 3, "in_app": True, "function": "Lot"}


def test_pile_illisible_ou_demesuree():
    assert cadres_de_pile("") == [] and cadres_de_pile(None) == []
    assert cadres_de_pile("n'importe quoi\nsans cadre\n   at (:::)") == []
    assert cadres_de_pile("at f (https://synorix.test/a.js:99999999:1)") == [], "numéro de ligne hors borne"
    longue = "\n".join(f"    at f{i} (https://synorix.test/assets/a.js:{i + 1}:1)" for i in range(200))
    cadres = cadres_de_pile(longue)
    assert len(cadres) == erreurs_interface.MAX_CADRES
    assert cadres[-1]["function"] == "f0" and cadres[0]["function"] == f"f{erreurs_interface.MAX_CADRES - 1}"
    assert len(cadres_de_pile("at " + "f" * 500 + " (https://synorix.test/" + "a" * 900 + ".js:1:1)")[0]["function"]) == 80
    assert len(cadres_de_pile("at f (https://synorix.test/" + "a" * 900 + ".js:1:1)")[0]["filename"]) == 200


def test_composants_une_ligne_par_composant_adresses_reduites_et_bornees():
    brut = ("\n    at Lot (https://synorix.test/assets/Project-xx.js:1:234)\n    at div\n\n    at Suspense\n"
            "Lot@https://synorix.test/assets/Project-xx.js:1:234\n    at Tiers (https://js.stripe.com/v3/?cle=SECRET:1:9)")
    assert composants_surs(brut) == ("at Lot (/assets/Project-xx.js:1:234)\nat div\nat Suspense\n"
                                     "Lot@/assets/Project-xx.js:1:234\nat Tiers (js.stripe.com/v3/:1:9)")
    assert composants_surs("") == "" and composants_surs(None) == ""
    beaucoup = composants_surs("\n".join(f"at C{i}" for i in range(500)))
    assert beaucoup.count("\n") == erreurs_interface.MAX_LIGNES_COMPOSANTS - 1
    assert len(composants_surs("at " + "C" * 1000)) == 160


@pytest.mark.parametrize("agent,attendu", [
    (CHROME, ("Chrome", "143")),
    (CHROME + " Edg/143.0.0.0", ("Edge", "143")),
    (CHROME + " OPR/120.0.0.0", ("Opera", "120")),
    ("Mozilla/5.0 (X11; Linux x86_64; rv:146.0) Gecko/20100101 Firefox/146.0", ("Firefox", "146")),
    ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/19.1 Safari/605.1.15",
     ("Safari", "19")),
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 19_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/19.1 "
     "Mobile/15E148 Safari/604.1", ("Safari mobile", "19")),
    ("Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Mobile Safari/537.36",
     ("Chrome mobile", "143")),
    ("curl/8.5.0", ("autre", "")), ("", ("autre", "")), (None, ("autre", "")),
    ("Chrome/99999999999", ("autre", "")), ("Firefox/12345", ("autre", "")), ("Edg/12345", ("autre", "")),
    ("OPR/12345", ("autre", "")), ("Version/12345 Safari/605.1.15", ("autre", "")),
    ("Version/19 Safari/605.1.15", ("Safari", "19")), ("Chrome/1", ("Chrome", "1")), ("Chrome/9999.0", ("Chrome", "9999")),
    ("x" * 395 + " Chrome/143.0", ("autre", "")),
])
def test_du_navigateur_la_famille_et_la_version_majeure_seulement(agent, attendu):
    assert navigateur(agent) == attendu


@pytest.mark.parametrize("brut,attendu", [
    ("/projects/1b2c3d4e-aaaa-bbbb-cccc-1234567890ab/analyse", "/projects/1b2c3d4e-aaaa-bbbb-cccc-1234567890ab/analyse"),
    ("https://synorix.tech/projects/abc?x=1#f", "/projects/abc"),
    ("/projects/é à\n<b>\x00\x1bz", "/projects/é_à_b___z"),
    ("/inconnue/jean.dupont@exemple.fr/0612345678", "/inconnue/[e-mail]/[numéro]"),
    ("javascript:alert(1)", "/"), ("", "/"), (None, "/"), ("http://[::1", "/"), ("sans-barre", "/"),
    ("/" + "x" * 900, "/" + "x" * 199),
])
def test_d_une_page_le_chemin_seulement(brut, attendu):
    assert chemin_sur(brut) == attendu


@pytest.mark.parametrize("adresse,attendu", [
    ("https://synorix.test/assets/a.js", ("/assets/a.js", "https://synorix.test/assets/a.js", True)),
    ("https://SYNORIX.test/assets/a.js?sig=S#f", ("/assets/a.js", "https://synorix.test/assets/a.js", True)),
    ("https://nom:secret@synorix.test/assets/a.js", ("/assets/a.js", "https://synorix.test/assets/a.js", True)),
    ("https://synorix.test:8443/assets/a.js", ("synorix.test:8443/assets/a.js", None, False)),
    ("https://synorix.test.evil.example/assets/a.js", ("synorix.test.evil.example/assets/a.js", None, False)),
    ("https://nom:secret@evil.example/x.js", ("evil.example/x.js", None, False)),
    ("https://evil.example:99999999/x.js", ("evil.example/x.js", None, False)),
    ("chrome-extension://abcdefgh/content.js", ("abcdefgh/content.js", None, False)),
    ("app.js?token=JETON", ("app.js", None, False)),
    ("<anonymous>", ("_anonymous_", None, False)),
    ("javascript:alert(1)", ("alert_1_", None, False)),
    ("blob:", ("blob", None, False)),
    ("", ("?", None, False)),
    ("http://[::1", ("?", None, False)),
])
def test_d_une_adresse_de_script_le_fichier_seulement(adresse, attendu):
    assert erreurs_interface._fichier(adresse) == attendu


@pytest.mark.parametrize("front", ["", "pas une adresse", "http://[::1"])
def test_sans_adresse_du_front_aucun_script_n_est_tenu_pour_le_notre(monkeypatch, front):
    monkeypatch.setattr(get_settings(), "FRONTEND_URL", front)
    assert erreurs_interface._fichier("file:///home/moi/page.js") == ("/home/moi/page.js", None, False)
    assert erreurs_interface._fichier("https://synorix.test/assets/a.js") == ("synorix.test/assets/a.js", None, False)


@pytest.mark.parametrize("brut,attendu", [
    ("Unexpected token '<', \"<!DOCTYPE \"... is not valid JSON", "Unexpected token '<', \"<!DOCTYPE \"... is not valid JSON"),
    ("  a\tb\r\nc\x00d\x1b[0m\u202ee\u2028f\ufeff  ", "a b c d [0m e f"),
    ("a\x7fb\x9fc\u200bd\u200fe\u2060f\u206fg", "a b c d e f g"),
    ("x" * 400, "x" * 300 + "…"),
    ("", ""), (None, ""),
])
def test_un_texte_libre_tient_sur_une_ligne_sans_caractere_invisible(brut, attendu):
    assert erreurs_interface.texte_sur(brut) == attendu


def test_nom_d_erreur():
    assert [nom_sur(n) for n in ("TypeError", " ChunkLoadError ", "$Erreur_2", "Type Error", "", None, "x" * 65, "1Erreur")] == \
        ["TypeError", "ChunkLoadError", "$Erreur_2", "Error", "Error", "Error", "Error", "Error"]
