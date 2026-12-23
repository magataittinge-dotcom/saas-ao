"""nginx, fichiers signés (REVUE-FRONT).

- P2-5 : un fichier servi par X-Accel-Redirect (location interne /_fichiers_internes/) ne garde de la réponse de l'API
  que Content-Type, Content-Disposition et quelques en-têtes de cache (documentation de nginx, module
  ngx_http_proxy_module, X-Accel-Redirect) : la CSP et X-Frame-Options de l'API disparaissaient. Ils sont posés dans
  la location interne.
- P2-6 : /api/files/sign?path=… et /api/files/view/<uuid>-<nom d'origine>?org=…&sig=… entraient tels quels dans
  access_log (nom de fichier, signature valable 15 minutes). Le journal du site écrit ces adresses sans leur suite.

Le même site, lancé pour de vrai quand nginx est installé : test_nginx_reel.py.
"""
import re
from pathlib import Path

CONF = (Path(__file__).resolve().parents[2] / "deploy/nginx/synorix.conf").read_text(encoding="utf-8")


def _sans_commentaires(texte: str) -> str:
    return re.sub(r"(?m)^\s*#.*$", "", texte)


def _bloc(texte: str, ouverture: str) -> str:
    debut = texte.index(ouverture)
    i = texte.index("{", debut)
    profondeur = 0
    for j in range(i, len(texte)):
        profondeur += {"{": 1, "}": -1}.get(texte[j], 0)
        if profondeur == 0:
            return texte[i + 1:j]
    raise AssertionError("bloc non fermé")


def test_fichiers_x_accel_gardent_les_en_tetes_de_securite():
    bloc = _sans_commentaires(_bloc(CONF, "location /_fichiers_internes/"))
    assert re.search(r"add_header Content-Security-Policy \"default-src 'none'; frame-ancestors 'none'\" always;", bloc)
    assert "add_header X-Frame-Options DENY always;" in bloc
    assert "add_header X-Content-Type-Options nosniff always;" in bloc
    assert "add_header Cross-Origin-Resource-Policy same-site always;" in bloc


def test_journal_d_acces_sans_signature_ni_nom_de_fichier():
    texte = _sans_commentaires(CONF)
    # la demande, et la page d'où elle part (un fichier ouvert dans un onglet fait demander /favicon.ico en son nom)
    for source, journal in (("request_uri", "synorix_uri_journal"), ("http_referer", "synorix_origine_journal")):
        m = re.search(rf"map \${source} \${journal} \{{(.*?)\n\}}", texte, re.S)
        assert m, f"map {journal} absente"
        motif = re.search(r'"~\*(.+?)"\s+/api/files/\*;', m.group(1)).group(1)
        for adresse in ("/api/files/view/projects/p/1-URSSAF%20Dupont.pdf?org=o&sig=a", "//api//files/view/x.pdf",
                        "/api/files/sign?path=%2Fuploads%2Fx.pdf", "https://synorix.tech/api/files/view/x.pdf", "/x?a=1&SIG=a"):
            assert re.search(motif, adresse, re.I), adresse
        for adresse in ("/api/projects?limit=20", "/api/projects/p1/documents", "https://synorix.tech/vault", "/profile"):
            assert not re.search(motif, adresse, re.I), adresse
    fmt = re.search(r"log_format synorix_sans_signature '([^;]*)';", texte, re.S).group(1)
    assert "$synorix_uri_journal" in fmt and "$synorix_origine_journal" in fmt
    assert not re.search(r"\$(?:request|request_uri|args|query_string|http_referer)\b", fmt)
    # chaque serveur, redirections comprises, écrit dans ce format : sans la ligne, celui d'Ubuntu recopie l'adresse brute
    ecrits = re.findall(r"^\s*access_log (.*);", texte, re.M)
    assert ecrits == ["/var/log/nginx/synorix.access.log synorix_sans_signature"] * len(re.findall(r"^server \{", texte, re.M))


def test_journal_des_erreurs_sans_les_adresses_de_fichiers():
    """nginx y recopie l'adresse entière, dans un format qui ne se règle pas : seules les erreurs critiques y entrent."""
    for route in ("location /api/files/ {", "location /_fichiers_internes/ {"):
        bloc = _sans_commentaires(_bloc(CONF, route))
        assert "error_log /var/log/nginx/synorix.error.log crit;" in bloc, route
    assert "limit_req zone=synorix_api burst=40 nodelay;" in _bloc(CONF, "location /api/files/ {")
