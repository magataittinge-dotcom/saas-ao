"""Banc du suivi des erreurs : la vraie appli (`main.app`) sous un vrai uvicorn, le vrai SDK allumé vers un faux service
d'ingestion local. Le banc joue des scénarios et écrit en JSON, sur la sortie standard, ce que le faux service a reçu.

Lancé dans un processus à part par `tests/test_suivi_erreurs_audit_18.py` : allumé, le SDK modifie Starlette, logging
et threading pour tout le processus, ce que le reste de la suite ne doit pas subir.

    python tests/banc_suivi_erreurs.py            # depuis backend/, aucun argument

Les valeurs de `SECRETS` sont posées exprès partout où une requête, une variable locale ou un message peut en porter :
aucune ne doit se retrouver dans ce qui part.
"""
import gzip
import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
JETON_OPS = "jeton-ops-du-banc"
SECRETS = {
    "jeton": "JETON-DE-SESSION-7f3a",
    "cookie": "COOKIE-DE-SESSION-9c1d",
    "ip": "203.0.113.9",
    "signature": "SIGNATURE-b64e",
    "corps_nom": "Maçonnerie Dupont et Fils",
    "corps_siret": "12345678901234",
    "email": "jean.dupont@exemple.fr",
    "locale": "VARIABLE-LOCALE-e2f1",
    "telephone": "06 12 34 56 78",
    "fichier": "Mémoire technique Dupont.pdf",
    "entete": "ENTETE-PRIVE-44aa",
}
AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 "
         "Safari/537.36")
SIGNALEMENT = {
    "nom": "TypeError",
    "message": f"Cannot read properties of undefined (reading 'lots') pour {SECRETS['email']}",
    "pile": ("TypeError: Cannot read properties of undefined (reading 'lots')\n"
             "    at Ny (http://localhost:3000/assets/Project-DkW3x9.js:1:23456)\n"
             f"    at https://js.stripe.com/v3/?sig={SECRETS['signature']}:1:99\n"
             "    at http://localhost:3000/assets/index-abc.js:40:1234"),
    "composants": "\n    at Lot (http://localhost:3000/assets/Project-DkW3x9.js:1:234)\n    at div\n    at Suspense",
    "page": f"http://localhost:3000/projects/1b2c3d4e-aaaa-bbbb-cccc-1234567890ab/analyse?sig={SECRETS['signature']}#x",
    "origine": "ecran",
}

# ─── Faux service d'ingestion ────────────────────────────────────────────────────────────────

class Recepteur:
    """Garde chaque enveloppe reçue, décompressée, et les en-têtes de tout autre appel (`GET /sonde`)."""

    def __init__(self):
        self.recus: list = []
        self.sondes: list = []
        recus, sondes = self.recus, self.sondes

        class Gestionnaire(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                corps = self.rfile.read(int(self.headers.get("content-length", "0")))
                codage = (self.headers.get("content-encoding") or "").lower()
                if codage == "gzip":
                    corps = gzip.decompress(corps)
                elif codage == "deflate":
                    corps = zlib.decompress(corps)
                elif codage == "br":
                    import brotli
                    corps = brotli.decompress(corps)
                recus.append({"chemin": self.path, "brut": corps.decode("utf-8", "replace"),
                              "elements": _elements(corps)})
                self._repondre()

            def do_GET(self):  # noqa: N802
                sondes.append({k.lower(): v for k, v in self.headers.items()})
                self._repondre()

            def _repondre(self):
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"id":"0"}')

            def log_message(self, *_):
                pass

        self.serveur = ThreadingHTTPServer(("127.0.0.1", 0), Gestionnaire)
        self.port = self.serveur.server_address[1]
        threading.Thread(target=self.serveur.serve_forever, daemon=True, name="banc-recepteur").start()

    @property
    def dsn(self) -> str:
        return f"http://cle_publique@127.0.0.1:{self.port}/42"


def _elements(corps: bytes) -> list:
    """Les éléments d'une enveloppe : une ligne d'en-tête d'enveloppe, puis (en-tête, charge) par élément."""
    lignes = corps.split(b"\n")
    elements, i = [], 1
    while i < len(lignes):
        if not lignes[i].strip():
            i += 1
            continue
        entete = json.loads(lignes[i])
        charge = lignes[i + 1] if i + 1 < len(lignes) else b""
        i += 2
        try:
            charge = json.loads(charge)
        except ValueError:
            charge = charge.decode("utf-8", "replace")
        elements.append({"type": entete.get("type"), "corps": charge})
    return elements


REGLAGES_LUS = ("data_collection", "max_breadcrumbs", "max_request_body_size", "auto_session_tracking",
                "send_client_reports", "trace_propagation_targets", "traces_sample_rate", "debug", "spotlight",
                "environment", "release", "shutdown_timeout")


# ─── Le banc ─────────────────────────────────────────────────────────────────────────────────

def main() -> dict:
    recepteur = Recepteur()
    dossier = Path(tempfile.mkdtemp(prefix="banc-suivi-"))
    os.environ.update({
        "DATABASE_URL": f"sqlite:///{dossier / 'banc.db'}",
        "SECRET_KEY": "cle-du-banc-" + "k" * 32,
        "ANTHROPIC_API_KEY": "test-anthropic-key",
        "FRONTEND_URL": "http://localhost:3000",
        "CLERK_SECRET_KEY": "test-clerk-secret",
        "CLERK_JWKS_URL": "https://example.clerk.accounts.dev/.well-known/jwks.json",
        "DEBUG": "true",
        "ESSAI_EXIGE_SIRET": "0",
        "SYNORIX_EXTRACTION_PROCESSUS": "0",
        "METRICS_TOKEN": JETON_OPS,
        "SENTRY_DSN": recepteur.dsn,
        # Aucun Redis sur le banc (port fermé) : les plafonds du processus s'appliquent seuls, d'un lancement à l'autre.
        "REDIS_URL": "redis://127.0.0.1:1/0",
        # Réglages que le SDK lirait seul dans l'environnement : ils ne doivent rien ouvrir.
        "SENTRY_SPOTLIGHT": f"http://127.0.0.1:{recepteur.port}/spotlight",
        "SENTRY_DEBUG": "1",
        # git ne répond pas (comme sous le compte du service, qui ne possède pas le dépôt) : la version déployée se lit
        # quand même, dans `.git`.
        "GIT_DIR": str(dossier / "pas-un-depot"),
        "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost",
    })
    sys.path.insert(0, str(BACKEND))

    import httpx
    import sentry_sdk
    import uvicorn
    from fastapi import Depends, HTTPException, Request
    from fastapi.responses import StreamingResponse

    import main as appli
    import routers.auth as auth
    from database import SessionLocal
    from models.organization import Organization
    from models.user import User
    from services import suivi_erreurs

    app = appli.app
    journal = logging.getLogger("banc.metier")

    # Un compte réel en base ; seule la vérification de la signature du jeton est remplacée (pas de Clerk ici) :
    # `get_auth_user` et sa pose de l'organisation tournent pour de vrai.
    db = SessionLocal()
    org = Organization(name="Entreprise du banc", plan="pro")
    db.add(org)
    db.flush()
    db.add(User(id="u-banc", clerk_id="user_banc", organization_id=org.id, email=SECRETS["email"], name="Jean Dupont",
                role="admin"))
    db.commit()
    org_id = str(org.id)
    db.close()
    auth._decode_clerk_token = lambda _jeton: {"sub": "user_banc"}

    fils: list = []

    @app.post("/api/banc/erreur/{projet}")
    def erreur(projet: str, request: Request, user: User = Depends(auth.get_auth_user)):
        variable_locale = SECRETS["locale"]  # noqa: F841 — une variable locale ne doit jamais partir
        adresse = user.email
        raise ValueError(f"valeur refusée pour {adresse}, SIRET {SECRETS['corps_siret']}, joignable au "
                         f"{SECRETS['telephone']}, pièce « {SECRETS['fichier']} »")

    @app.get("/api/banc/indisponible")
    def indisponible(user: User = Depends(auth.get_auth_user)):
        raise HTTPException(status_code=503, detail="Service momentanément indisponible.")

    @app.get("/api/banc/introuvable")
    def introuvable(user: User = Depends(auth.get_auth_user)):
        raise HTTPException(status_code=404, detail="Dossier introuvable.")

    @app.get("/api/banc/journal")
    def lignes_de_journal(user: User = Depends(auth.get_auth_user)):
        journal.warning("Avertissement du banc pour %s", SECRETS["email"])
        journal.error("Webhook refusé pour %s (pièce %s)", SECRETS["email"], SECRETS["fichier"])
        return {"ok": True}

    @app.post("/api/banc/fils")
    def fils_detaches(user: User = Depends(auth.get_auth_user)):
        def rattrapee():
            try:
                raise RuntimeError(f"analyse en échec pour {SECRETS['email']}")
            except RuntimeError:
                journal.exception("Analyse en échec (fil détaché)")

        def non_rattrapee():
            raise KeyError("lots")

        for cible in (rattrapee, non_rattrapee):
            fil = threading.Thread(target=cible, daemon=True, name="banc-fil")
            fil.start()
            fils.append(fil)
        return {"ok": True}

    @app.get("/api/banc/sans-compte")
    def sans_compte():
        raise LookupError("erreur d'une route publique")

    @app.get("/api/banc/boucle")
    def boucle():
        raise OverflowError("la même erreur, encore")

    @app.get("/api/banc/flux")
    def flux(user: User = Depends(auth.get_auth_user)):
        def morceaux():
            yield b"data: debut\n\n"
            raise ConnectionError("flux coupé en cours de route")
        return StreamingResponse(morceaux(), media_type="text/event-stream")

    @app.get("/api/banc/flux-long")
    def flux_long(user: User = Depends(auth.get_auth_user_short)):
        def morceaux():
            for _ in range(60):
                yield b"data: encore\n\n"
                time.sleep(0.05)
        return StreamingResponse(morceaux(), media_type="text/event-stream")

    @app.get("/api/banc/compte-court")
    def compte_court(user: User = Depends(auth.get_auth_user_short)):
        raise ArithmeticError("erreur d'une route à session courte")

    @app.get("/api/banc/sortant")
    def sortant():
        import urllib.request
        url = f"http://127.0.0.1:{recepteur.port}/sonde"
        httpx.get(url, trust_env=False)
        urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=5).read()
        enfant = subprocess.run([sys.executable, "-c", "import os, json; print(json.dumps(sorted(os.environ)))"],
                                capture_output=True, text=True, timeout=30)
        return {"variables_enfant": json.loads(enfant.stdout)}

    serveur = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, access_log=False,
                                            log_config=str(BACKEND / "log_config.json")))
    fil_serveur = threading.Thread(target=serveur.run, daemon=True, name="banc-uvicorn")
    fil_serveur.start()
    for _ in range(200):
        if serveur.started:
            break
        time.sleep(0.05)
    port = serveur.servers[0].sockets[0].getsockname()[1]

    class Client:
        """Une connexion neuve par appel : après une erreur imprévue, uvicorn ferme la connexion une fois le 500 rendu."""

        def request(self, methode: str, chemin: str, **options):
            return httpx.request(methode, f"http://127.0.0.1:{port}{chemin}", trust_env=False, timeout=30, **options)

        def get(self, chemin: str, **options):
            return self.request("GET", chemin, **options)

        def post(self, chemin: str, **options):
            return self.request("POST", chemin, **options)

    client = Client()
    avec_compte = {"Authorization": f"Bearer {SECRETS['jeton']}", "Cookie": f"__session={SECRETS['cookie']}",
                   "X-Forwarded-For": SECRETS["ip"], "X-Prive": SECRETS["entete"]}
    scenarios: dict = {}

    def jouer(nom: str, appel, attendus_apres_la_reponse: int = 0) -> None:
        debut = len(recepteur.recus)
        try:
            reponse = appel()
            statut = reponse.status_code if hasattr(reponse, "status_code") else reponse
        except httpx.HTTPError as exc:          # flux coupé : le client voit la coupure
            statut = type(exc).__name__
        for fil in fils:
            fil.join(timeout=10)
        sentry_sdk.flush(5)
        echeance = time.monotonic() + 15        # une erreur levée après la réponse (flux) arrive un peu plus tard
        while len(recepteur.recus) - debut < attendus_apres_la_reponse and time.monotonic() < echeance:
            time.sleep(0.05)
            sentry_sdk.flush(5)
        recus = recepteur.recus[debut:]
        scenarios[nom] = {
            "statut": statut,
            "types": [e["type"] for r in recus for e in r["elements"]],
            "evenements": [e["corps"] for r in recus for e in r["elements"] if e["type"] == "event"],
        }

    jouer("erreur_route", lambda: client.post(
        f"/api/banc/erreur/projet-abc?sig={SECRETS['signature']}&exp=99", headers=avec_compte,
        json={"nom": SECRETS["corps_nom"], "siret": SECRETS["corps_siret"]}))
    jouer("http_503", lambda: client.get("/api/banc/indisponible", headers=avec_compte))
    jouer("http_404", lambda: client.get("/api/banc/introuvable", headers=avec_compte))
    jouer("sans_jeton_401", lambda: client.get("/api/banc/introuvable"))
    jouer("corps_refuse_422", lambda: client.post("/api/auth/sync", headers=avec_compte,
                                                  json={"organization_name": "x" * 300}))
    jouer("journal", lambda: client.get("/api/banc/journal", headers=avec_compte))
    jouer("fils", lambda: client.post("/api/banc/fils", headers=avec_compte))
    jouer("sans_compte", lambda: client.get("/api/banc/sans-compte"))
    jouer("flux", lambda: client.get("/api/banc/flux", headers=avec_compte), attendus_apres_la_reponse=1)

    def flux_abandonne():
        with httpx.stream("GET", f"http://127.0.0.1:{port}/api/banc/flux-long", headers=avec_compte, trust_env=False,
                          timeout=30) as reponse:
            next(reponse.iter_raw())            # un morceau, puis le client s'en va (onglet fermé)
        time.sleep(1.5)
        return reponse
    jouer("flux_abandonne", flux_abandonne)
    jouer("compte_court", lambda: client.get("/api/banc/compte-court", headers=avec_compte))
    jouer("ops_sans_jeton", lambda: client.post("/api/ops/erreur-volontaire"))
    jouer("ops_mauvais_jeton", lambda: client.post("/api/ops/erreur-volontaire",
                                                   headers={"Authorization": "Bearer mauvais"}))
    jouer("ops", lambda: client.post("/api/ops/erreur-volontaire", headers={"Authorization": f"Bearer {JETON_OPS}"}))
    jouer("interface", lambda: client.post("/api/erreurs-interface", headers={**avec_compte, "User-Agent": AGENT},
                                           json=SIGNALEMENT))
    jouer("interface_sans_pile", lambda: client.post("/api/erreurs-interface", json={"message": "Script error."}))
    variables_enfant: list = []

    def appel_sortant():
        reponse = client.get("/api/banc/sortant")
        variables_enfant.extend(reponse.json()["variables_enfant"])
        return reponse
    jouer("sortant", appel_sortant)
    jouer("boucle", lambda: [client.get("/api/banc/boucle") for _ in range(8)][-1])

    serveur.should_exit = True
    fil_serveur.join(timeout=15)
    return {
        "org_id": org_id,
        "secrets": SECRETS,
        "scenarios": scenarios,
        "brut": "\n".join(r["brut"] for r in recepteur.recus),
        "chemins": sorted({r["chemin"].split("?")[0] for r in recepteur.recus}),
        "sondes": recepteur.sondes,
        "variables_enfant": variables_enfant,
        "fils_du_processus": sorted({f.name for f in threading.enumerate()}),
        # Les réglages tels que le SDK les applique, après ses propres valeurs par défaut et la lecture de l'environnement.
        "reglages": {c: sentry_sdk.get_client().options.get(c) for c in REGLAGES_LUS},
        "avant_envoi_est_le_notre": sentry_sdk.get_client().options["before_send"] is suivi_erreurs.avant_envoi,
        "sdk_importe_par": "services.suivi_erreurs",
    }


if __name__ == "__main__":
    resultat = main()
    sys.stdout.write(json.dumps(resultat, ensure_ascii=False))
    sys.stdout.flush()
