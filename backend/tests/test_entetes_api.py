"""En-têtes de sécurité de chaque réponse de l'API (`SecurityHeadersMiddleware`, main.py), refus et erreurs compris.
Ceux que nginx pose lui-même : test_nginx_fichiers_securite.py."""
import pytest
from fastapi.testclient import TestClient
from slowapi import Limiter

import main
from services.rate_limit import org_or_ip_key

TOUJOURS = {
    "x-content-type-options": "nosniff", "x-frame-options": "DENY", "x-xss-protection": "1; mode=block",
    "referrer-policy": "strict-origin-when-cross-origin", "permissions-policy": main._PERMISSIONS_POLICY,
    "cross-origin-opener-policy": "same-origin", "cross-origin-resource-policy": "same-site",
}
EN_PRODUCTION = {"strict-transport-security": "max-age=63072000; includeSubDomains; preload",
                 "content-security-policy": main._CSP_PROD}


@pytest.mark.parametrize("production", [True, False], ids=["production", "developpement"])
def test_chaque_reponse_les_porte(monkeypatch, production):
    monkeypatch.setattr(main.settings, "DEBUG", not production)
    monkeypatch.setattr(main.app.state, "limiter", Limiter(key_func=org_or_ip_key, default_limits=["1/minute"]))
    client = TestClient(main.app)
    for chemin, code in (("/api/health/live", 200), ("/api/inconnue", 404), ("/api/projects", 401), ("/api/projects", 429)):
        reponse = client.get(chemin)
        assert reponse.status_code == code, chemin
        assert {nom: reponse.headers.get(nom) for nom in TOUJOURS} == TOUJOURS, chemin
        assert {nom: reponse.headers.get(nom) for nom in EN_PRODUCTION} == (
            EN_PRODUCTION if production else dict.fromkeys(EN_PRODUCTION)), chemin
