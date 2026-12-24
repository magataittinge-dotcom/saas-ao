"""Le site nginx du dépôt, lancé pour de vrai : il se charge, et ses journaux ne gardent ni le nom d'un fichier déposé ni
la signature qui l'ouvre. Celui des erreurs recopie toute l'adresse et son format ne se règle pas : il se règle par route.

Seuls changent les ports, les dossiers et le certificat. Sans nginx sur le poste, le test est sauté."""
import http.client
import os
import re
import shutil
import signal
import socket
import ssl
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

import pytest

NGINX = os.environ.get("SYNORIX_TEST_NGINX") or shutil.which("nginx", path=f"{os.environ.get('PATH', '')}:/usr/sbin")
pytestmark = pytest.mark.skipif(NGINX is None, reason="nginx absent (paquet « nginx », ou SYNORIX_TEST_NGINX)")

DEPLOY = Path(__file__).resolve().parents[2] / "deploy" / "nginx"
PIECE = "projects/0f0e0d0c-0b0a-4908-8706-050403020100/11111111-2222-4333-8444-555555555555-URSSAF Jean Dupont.pdf"
ADRESSE = f"/api/files/view/{quote(PIECE)}?org=o1&exp=1900000000&sig=5e1f"


class _Api(BaseHTTPRequestHandler):
    """L'API réduite à ce que nginx en attend : un fichier se rend par X-Accel-Redirect, le reste par un JSON."""

    def do_GET(self):
        self.send_response(200)
        if "/files/view/" in self.path:
            self.send_header("X-Accel-Redirect", "/_fichiers_internes/" + self.path.split("/files/view/")[1].split("?")[0])
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *a):
        pass


def _port_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def site(tmp_path):
    api = ThreadingHTTPServer(("127.0.0.1", 0), _Api)
    threading.Thread(target=api.serve_forever, daemon=True).start()
    for dossier in ("journaux", "www", "uploads", "snippets", "tampons"):
        (tmp_path / dossier).mkdir()
    (tmp_path / "www" / "index.html").write_text("<!doctype html>", encoding="utf-8")
    (tmp_path / "uploads" / PIECE).parent.mkdir(parents=True)
    (tmp_path / "uploads" / PIECE).write_bytes(b"%PDF-1.4")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "1",
                    "-subj", "/CN=synorix.tech", "-keyout", tmp_path / "privkey.pem", "-out", tmp_path / "fullchain.pem"],
                   check=True, capture_output=True)
    clair, chiffre = _port_libre(), _port_libre()
    texte = (DEPLOY / "synorix.conf").read_text(encoding="utf-8")
    texte = re.sub(r"(?m)^\s*listen \[::\].*\n", "", texte)
    for avant, apres in (("listen 80;", f"listen 127.0.0.1:{clair};"), ("listen 443 ", f"listen 127.0.0.1:{chiffre} "),
                         ("/etc/letsencrypt/live/synorix.tech/", f"{tmp_path}/"), ("/etc/nginx/snippets/", f"{tmp_path}/snippets/"),
                         ("/var/log/nginx/", f"{tmp_path}/journaux/"), ("/srv/synorix/www", f"{tmp_path}/www"),
                         ("/srv/synorix/backend/uploads/", f"{tmp_path}/uploads/")):
        assert avant in texte, avant
        texte = texte.replace(avant, apres)
    (tmp_path / "site.conf").write_text(texte, encoding="utf-8")
    for extrait in DEPLOY.glob("synorix-*.conf"):
        (tmp_path / "snippets" / extrait.name).write_text(
            extrait.read_text(encoding="utf-8").replace("127.0.0.1:8000", f"127.0.0.1:{api.server_port}"), encoding="utf-8")
    # Autour du site, ce que pose le nginx.conf d'Ubuntu : un journal d'accès au format d'origine pour tout le serveur.
    tampons = "".join(f"{nom}_temp_path {tmp_path}/tampons/{nom};\n" for nom in ("client_body", "proxy", "fastcgi", "uwsgi", "scgi"))
    (tmp_path / "nginx.conf").write_text(
        f"{'user root;' if os.geteuid() == 0 else ''}\ndaemon off;\npid {tmp_path}/nginx.pid;\nerror_log {tmp_path}/journaux/error.log;\nevents {{ worker_connections 64; }}\n"
        f"http {{\n{tampons}access_log {tmp_path}/journaux/access.log;\ninclude {tmp_path}/site.conf;\n}}\n", encoding="utf-8")
    commande = [NGINX, "-p", tmp_path, "-e", tmp_path / "journaux" / "error.log", "-c", tmp_path / "nginx.conf"]
    essai = subprocess.run([*commande, "-t"], capture_output=True, text=True)
    assert essai.returncode == 0, essai.stderr
    nginx = subprocess.Popen(commande, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def demander(chemin, *, chiffree=True, **entetes):
        for essai in range(100):
            contexte = ssl._create_unverified_context()
            connexion = (http.client.HTTPSConnection("127.0.0.1", chiffre, timeout=10, context=contexte) if chiffree
                         else http.client.HTTPConnection("127.0.0.1", clair, timeout=10))
            try:
                connexion.request("GET", chemin, headers={"Host": "synorix.tech", **entetes})
                reponse = connexion.getresponse()
                return reponse.status, reponse.read()
            except ConnectionRefusedError:      # nginx n'écoute pas encore
                time.sleep(0.05)
            finally:
                connexion.close()
        raise AssertionError("nginx n'a pas démarré")

    def journaux():
        """nginx écrit la ligne d'une demande après y avoir répondu : ses journaux se lisent une fois lui arrêté."""
        nginx.send_signal(signal.SIGQUIT)
        nginx.wait(timeout=20)
        return {f.name: f.read_text(encoding="utf-8") for f in (tmp_path / "journaux").iterdir()}
    try:
        yield demander, journaux, api, tmp_path
    finally:
        nginx.terminate()
        nginx.wait(timeout=20)
        api.shutdown()
        api.server_close()


def test_les_journaux_de_nginx_ne_gardent_ni_nom_de_fichier_ni_signature(site):
    demander, journaux, api, dossier = site
    assert demander(ADRESSE) == (200, b"%PDF-1.4")
    assert demander(f"/api/files/sign?path={quote('/uploads/' + PIECE, safe='')}")[0] == 200
    demander("//api//files" + ADRESSE.removeprefix("/api/files"))
    # Le navigateur demande l'icône du site au nom de la page ouverte, un PDF signé ici ; un ancien lien passe par http ou www.
    demander("/favicon.ico", Referer=f"https://synorix.tech{ADRESSE}")
    assert demander(ADRESSE, chiffree=False)[0] == 301
    assert demander(ADRESSE, Host="www.synorix.tech")[0] == 301
    # Ce qui fait écrire au journal des erreurs : une rafale refusée, un fichier disparu, l'API arrêtée.
    with ThreadPoolExecutor(20) as rafale:
        assert 503 in {statut for statut, _ in rafale.map(demander, [ADRESSE] * 150)}
    time.sleep(1)
    (dossier / "uploads" / PIECE).unlink()
    assert demander(ADRESSE)[0] == 404
    api.shutdown()
    api.server_close()
    assert demander(ADRESSE)[0] == 503
    assert demander("/api/projects?limit=20")[0] == 503
    lus = journaux()
    for nom, texte in lus.items():
        for interdit in ("Dupont", "5e1f", "sig="):
            assert interdit not in texte, (nom, [ligne for ligne in texte.splitlines() if interdit in ligne][:2])
    acces = lus["synorix.access.log"]
    assert acces.count('"GET /api/files/* HTTP/1.1" 200') >= 2 and '"GET /api/files/* HTTP/1.1" 301' in acces
    assert '"GET /favicon.ico HTTP/1.1" 200 15 "/api/files/*"' in acces
    # Le reste garde de quoi enquêter : l'adresse demandée, et la panne de l'API au journal des erreurs.
    assert '"GET /api/projects?limit=20 HTTP/1.1" 503' in acces
    assert 'connect() failed' in lus["synorix.error.log"] and "/api/projects?limit=20" in lus["synorix.error.log"]
