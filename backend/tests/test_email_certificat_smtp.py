"""L'envoi des e-mails vérifie le certificat du serveur SMTP avant de lui donner le mot de passe et le message.

`smtplib.SMTP.starttls()` sans contexte chiffre mais ne vérifie rien (`ssl._create_stdlib_context` : CERT_NONE) : une
machine placée sur le chemin se faisait passer pour le serveur, et recevait `SMTP_PASSWORD` et les e-mails. Trouvé le
23/12/2026 en essayant l'envoi des messages à l'exploitant. Ici, un vrai serveur SMTP avec STARTTLS sur 127.0.0.1, et
un certificat tiré pour le test : aucun envoi réel."""
import base64
import datetime as dt
import socketserver
import ssl
import threading
from types import SimpleNamespace

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from services import notifications


def _certificat(dossier):
    """Un certificat auto-signé pour `localhost`, valable un jour."""
    cle = ec.generate_private_key(ec.SECP256R1())
    nom = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "localhost")])
    maintenant = dt.datetime.now(dt.timezone.utc)
    certificat = (x509.CertificateBuilder().subject_name(nom).issuer_name(nom).public_key(cle.public_key())
                  .serial_number(x509.random_serial_number()).not_valid_before(maintenant - dt.timedelta(hours=1))
                  .not_valid_after(maintenant + dt.timedelta(days=1))
                  .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
                  .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
                  .sign(cle, hashes.SHA256()))
    chemin_certificat, chemin_cle = dossier / "serveur.crt", dossier / "serveur.key"
    chemin_certificat.write_bytes(certificat.public_bytes(serialization.Encoding.PEM))
    chemin_cle.write_bytes(cle.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                             serialization.NoEncryption()))
    return chemin_certificat, chemin_cle


class _Conversation(socketserver.StreamRequestHandler):
    """Le strict nécessaire de SMTP : EHLO, STARTTLS, AUTH, un message."""
    timeout = 10

    def _dire(self, *lignes):
        self.wfile.write("".join(ligne + "\r\n" for ligne in lignes).encode())

    def handle(self):
        self._dire("220 localhost")
        while ligne := self.rfile.readline().decode().strip():
            mot = ligne.split()[0].upper()
            if mot == "EHLO":
                self._dire("250-localhost", "250 AUTH PLAIN" if self.server.chiffre else "250 STARTTLS")
            elif mot == "STARTTLS":
                self._dire("220 allez-y")
                try:
                    self.request = self.server.contexte.wrap_socket(self.request, server_side=True)
                except (ssl.SSLError, OSError):       # le client a refusé le certificat
                    return
                self.server.chiffre = True
                self.setup()
            elif mot == "AUTH":
                self.server.recu["mot_de_passe"] = base64.b64decode(ligne.split()[-1]).decode().split("\0")[-1]
                self._dire("235 ok")
            elif mot == "DATA":
                self._dire("354 allez-y")
                corps = []
                while (suite := self.rfile.readline().decode().rstrip("\r\n")) != ".":
                    corps.append(suite)
                self.server.recu["message"] = "\n".join(corps)
                self._dire("250 ok")
            elif mot == "QUIT":
                self._dire("221 au revoir")
                return
            else:                                     # MAIL, RCPT, RSET
                self._dire("250 ok")


@pytest.fixture
def serveur(tmp_path, monkeypatch):
    certificat, cle = _certificat(tmp_path)
    contexte = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    contexte.load_cert_chain(certificat, cle)
    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), _Conversation) as s:
        s.daemon_threads, s.contexte, s.chiffre, s.recu, s.certificat = True, contexte, False, {}, certificat
        fil = threading.Thread(target=s.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        fil.start()
        monkeypatch.setattr(notifications, "get_settings", lambda: SimpleNamespace(
            SMTP_HOST="localhost", SMTP_PORT=s.server_address[1], SMTP_USER="synorix", SMTP_PASSWORD="mot-du-test",
            SMTP_FROM="synorix@exemple.invalid"))
        monkeypatch.delenv("SSL_CERT_DIR", raising=False)
        try:
            yield s
        finally:
            s.shutdown()
            fil.join(5)


def test_un_serveur_au_certificat_inconnu_ne_recoit_ni_mot_de_passe_ni_message(serveur, monkeypatch):
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    with pytest.raises(ssl.SSLCertVerificationError):
        notifications._send_email(["a@exemple.invalid"], "Sujet", "Corps")
    assert serveur.recu == {}


def test_un_serveur_au_certificat_reconnu_recoit_le_message(serveur, monkeypatch):
    monkeypatch.setenv("SSL_CERT_FILE", str(serveur.certificat))
    notifications._send_email(["a@exemple.invalid"], "Essai", "Corps du message")
    assert serveur.recu["mot_de_passe"] == "mot-du-test"
    assert "Subject: Essai" in serveur.recu["message"] and "Corps du message" in serveur.recu["message"]
