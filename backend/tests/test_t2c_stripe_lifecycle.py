"""T2c — dette Stripe du cycle de vie abonnement.

- checkout refuse une org DÉJÀ abonnée (sinon double souscription Stripe).
- un changement de plan (ex. downgrade business→pro) ne ré-ancre PLUS la
  fenêtre quota (audit de décembre, point 1.5) : la ré-ancrer rendait un quota
  neuf à chaque changement d'offre. La fenêtre est le cycle de facturation de
  l'abonnement (tests/test_quota_periode_stripe_audit_1_5.py).
"""
import json
from datetime import datetime

from models.organization import Organization


def test_checkout_refused_when_already_subscribed(client, db_session, test_org):
    db_session.get(Organization, test_org.id).plan = "pro"
    db_session.commit()

    resp = client.post("/api/stripe/create-checkout-session", json={"plan": "business"})
    assert resp.status_code == 409, resp.text


def test_subscription_updated_plan_change_keeps_anchor(client, db_session, test_org, monkeypatch):
    class _FakeBilling:
        def verify_webhook(self, payload, sig):
            self.evenement = json.loads(payload)
            return self.evenement

        def retrieve_subscription(self, subscription_id):
            # PAIEMENT-2 (12/11) : le webhook relit l'abonnement chez le fournisseur ; ici, celui de l'événement.
            return self.evenement["data"]["object"]
    monkeypatch.setattr("routers.stripe_billing.get_billing_provider", lambda: _FakeBilling())

    org = db_session.get(Organization, test_org.id)
    org.plan = "business"
    org.stripe_customer_id = "cus_test123"
    org.subscription_started_at = datetime(2020, 1, 1)
    db_session.commit()

    body = {
        "type": "customer.subscription.updated",
        "data": {"object": {
            "id": "sub_test",
            "customer": "cus_test123",
            "status": "active",
            "items": {"data": [{"price": {"product": "prod_UFuTbjsjJG2tlq"}}]},  # pro
        }},
    }
    resp = client.post("/api/stripe/webhook", json=body)
    assert resp.status_code == 200, resp.text

    db_session.expire_all()
    org = db_session.get(Organization, test_org.id)
    assert org.plan == "pro", "le downgrade business→pro doit être appliqué"
    assert org.subscription_started_at == datetime(2020, 1, 1), \
        "un changement de plan ne doit PAS ré-ancrer la fenêtre quota (pas de quota neuf)"


def test_subscription_updated_same_plan_keeps_anchor(client, db_session, test_org, monkeypatch):
    class _FakeBilling:
        def verify_webhook(self, payload, sig):
            self.evenement = json.loads(payload)
            return self.evenement

        def retrieve_subscription(self, subscription_id):
            # PAIEMENT-2 (12/11) : le webhook relit l'abonnement chez le fournisseur ; ici, celui de l'événement.
            return self.evenement["data"]["object"]
    monkeypatch.setattr("routers.stripe_billing.get_billing_provider", lambda: _FakeBilling())

    org = db_session.get(Organization, test_org.id)
    org.plan = "pro"
    org.stripe_customer_id = "cus_same"
    anchor = datetime(2026, 3, 1)
    org.subscription_started_at = anchor
    db_session.commit()

    body = {
        "type": "customer.subscription.updated",
        "data": {"object": {
            "id": "sub_same", "customer": "cus_same", "status": "active",
            "items": {"data": [{"price": {"product": "prod_UFuTbjsjJG2tlq"}}]},  # pro (inchangé)
        }},
    }
    assert client.post("/api/stripe/webhook", json=body).status_code == 200

    db_session.expire_all()
    org = db_session.get(Organization, test_org.id)
    assert org.subscription_started_at == anchor, \
        "sans changement de plan, l'ancre ne doit PAS bouger (pas de fenêtre offerte)"
