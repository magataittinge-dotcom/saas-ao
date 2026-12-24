"""Billing endpoints — Stripe today, but written against the
:class:`BillingProvider` abstraction so the same routes work the day we
swap to a UAE Stripe account or a different provider.

Only the webhook keeps a Stripe-specific concept (signature header), and
even there the verification is delegated to the provider.
"""
import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from pydantic import BaseModel

from database import get_db
from config import PRODUITS_STRIPE_MODE_TEST, cle_stripe_de_production, get_settings
from models.user import User
from models.organization import Organization
from routers.auth import get_auth_user
from services import quota
from services.audit_logger import log_action
from services.billing import BillingError, get_billing_provider
from services.raison_sociale import raison_sociale_de

logger = logging.getLogger(__name__)
router = APIRouter()
from services.rate_limit import limiter  # S1.2 — limiter partagé (org-keyed)
settings = get_settings()

def produits_stripe(s) -> dict[str, str]:
    """Offre → produit Stripe, lus dans l'environnement (STRIPE_PRODUCT_ESSENTIEL, _PRO, _BUSINESS).

    Vide = offre pas encore payable (503 explicite au paiement), sauf Pro et Business avec une clé de test :
    produits du mode test du compte de développement. Jamais ceux-ci avec une clé de production.
    """
    repli = {} if cle_stripe_de_production(s.STRIPE_SECRET_KEY) else PRODUITS_STRIPE_MODE_TEST
    produits = {
        "essentiel": s.STRIPE_PRODUCT_ESSENTIEL,
        "pro": s.STRIPE_PRODUCT_PRO or repli.get("pro", ""),
        "business": s.STRIPE_PRODUCT_BUSINESS or repli.get("business", ""),
    }
    return {offre: produit for offre, produit in produits.items() if produit}


PRODUCTS = produits_stripe(settings)

OFFRES_PAYANTES = ("essentiel", "pro", "business")

# La date du plus récent des trois textes acceptés en s'abonnant (CGV, CGU, accord de traitement des données :
# frontend/public/legal/). Stripe la garde avec l'abonnement : elle dit, des années plus tard, quel texte a été accepté ;
# git garde chaque version. Un de ces textes redaté sans elle fait rougir tests/test_pages_legales_audit_11.py.
VERSION_CONDITIONS = "2026-12-24"
# La phrase de l'appli (frontend/src/components/offres/AccordConditions.tsx), redite au-dessus du bouton de paiement.
ACCORD = ("En vous abonnant, vous acceptez les [conditions de vente]({site}/legal/cgv), les [conditions d’utilisation]"
          "({site}/legal/cgu) et l’[accord de traitement des données]({site}/legal/traitement-des-donnees).")

# Abonnement qui ouvre une offre au retour du paiement (verify-session) : payé ou à l'essai. `past_due`, `incomplete`,
# `unpaid`, `canceled`… : rien n'est rendu (le webhook tient l'offre d'un abonnement déjà appliqué).
STATUTS_OFFRE_OUVERTE = ("active", "trialing")


def offre_de_l_abonnement(sub: dict) -> str | None:
    """L'offre (essentiel, pro, business) du produit du prix de la première ligne de l'abonnement ; None si inconnu."""
    items = sub.get("items") if isinstance(sub.get("items"), dict) else {}
    lignes = (items or {}).get("data") or []
    if not lignes or not isinstance(lignes[0], dict):
        return None
    product_id = (lignes[0].get("price") or {}).get("product")
    if isinstance(product_id, dict):                       # prix « expand » : le produit est un objet
        product_id = product_id.get("id")
    return next((offre for offre, pid in PRODUCTS.items() if product_id and pid == product_id), None)


def _fin_qui_concerne_l_organisation(org: Organization, sub_id: str | None) -> bool:
    """`customer.subscription.deleted` : vrai si l'abonnement terminé est celui de l'organisation (ou si elle n'en connaît
    aucun), ou s'il ne lui reste plus aucun abonnement payé vivant chez le fournisseur. Fournisseur injoignable : faux
    (rien ne change ; l'événement de l'abonnement de l'organisation, lui, agira)."""
    if not org.stripe_subscription_id or sub_id == org.stripe_subscription_id:
        return True
    from services import resiliation_compte
    try:
        return not resiliation_compte.abonnement_payant_vivant(org)
    except Exception as exc:
        logger.warning("Fin d'abonnement : fournisseur injoignable (org=%s, %s)", org.id, type(exc).__name__)
        return False


def _abonnement_lu(billing, sub_id: str) -> dict | None:
    """L'abonnement chez le fournisseur ; None s'il est illisible (rien n'est alors appliqué : le webhook rattrapera)."""
    try:
        sub = billing.retrieve_subscription(sub_id)
    except BillingError:
        return None
    return sub if isinstance(sub, dict) else None


def _offre_ouverte_du_client(org: Organization, sub: dict, client_annonce: str | None) -> str | None:
    """L'offre d'un abonnement relu chez le fournisseur, s'il vit (`active`, `trialing`) et appartient au client annoncé
    (session, événement) comme à celui de l'organisation ; None sinon. L'offre se lit dans le prix, jamais ailleurs."""
    if not isinstance(sub, dict) or sub.get("status") not in STATUTS_OFFRE_OUVERTE:
        return None
    client_sub = sub.get("customer") or client_annonce
    if (client_annonce and client_sub != client_annonce) or (
            org.stripe_customer_id and client_sub and client_sub != org.stripe_customer_id):
        return None
    return offre_de_l_abonnement(sub)


def _abonnement_connu_vit(billing, sub_id: str) -> bool:
    """L'abonnement que l'organisation connaît vit-il encore (payé, à l'essai, impayé en cours) ? Illisible : oui (on ne
    le remplace pas sur un doute)."""
    from services.resiliation_compte import STATUTS_PAYANTS_VIVANTS
    try:
        sub = billing.retrieve_subscription(sub_id)
    except Exception:
        return True
    return isinstance(sub, dict) and sub.get("status") in STATUTS_PAYANTS_VIVANTS


def _abonnement_de_rechange(billing, org: Organization, fini: str | None) -> tuple[dict, str] | None:
    """Fin de l'abonnement de l'organisation : un AUTRE abonnement de son client vit-il encore, payé (`active`,
    `trialing`), à une offre connue ? (cet abonnement, offre de son prix) ; None sinon, ou si le fournisseur ne répond
    pas."""
    if not org.stripe_customer_id:
        return None
    try:
        abonnements = billing.list_subscriptions(org.stripe_customer_id) or []
    except Exception as exc:
        logger.warning("Fin d'abonnement : autres abonnements illisibles (org=%s, %s)", org.id, type(exc).__name__)
        return None
    for sub in sorted((s for s in abonnements if isinstance(s, dict)), key=lambda s: str(s.get("id") or "")):
        offre = _offre_ouverte_du_client(org, sub, org.stripe_customer_id)
        if sub.get("id") and sub.get("id") != fini and offre:
            return sub, offre
    return None


def _abonnement_suivi_plus_paye(org: Organization, sub: dict | None, sub_id: str | None) -> bool:
    """Audit de décembre (point 4) — l'abonnement SUIVI par l'organisation, relu chez le fournisseur, n'est plus ni payé
    ni en cours de relance (`unpaid`, `paused`, terminé…) : l'offre payante ne reste pas ouverte sans paiement.
    `past_due` vit encore (le fournisseur relance le paiement ; même règle que la suppression programmée, D23). Faux sur
    un doute : statut illisible, abonnement d'un autre client, ou abonnement qui n'est pas celui de l'organisation (une
    offre ouverte à la main, sans abonnement suivi, ne se perd jamais ici)."""
    from services.resiliation_compte import STATUTS_PAYANTS_VIVANTS
    if not isinstance(sub, dict) or not sub_id or org.stripe_subscription_id != sub_id:
        return False
    statut = sub.get("status")
    if not isinstance(statut, str) or not statut or statut in STATUTS_PAYANTS_VIVANTS:
        return False
    client_sub = sub.get("customer")
    return not (client_sub and org.stripe_customer_id and client_sub != org.stripe_customer_id)


def _fin_de_l_offre_payee(db: Session, billing, org: Organization, fini: str | None) -> None:
    """L'abonnement suivi ne paie plus l'offre (terminé, ou impayé après les relances). PAIEMENT-2 (constat 3) — un
    doublon payé vit encore (S-13, ou la demande D23 attend sa fin) : le client garde l'offre de ce doublon, qui devient
    l'abonnement suivi, au lieu de passer en offre gratuite en payant. Sinon : offre gratuite. Rien n'est supprimé.
    Le doublon ne rend pas un quota neuf, même à une autre offre (audit de décembre, point 1.5 : `quota.poser_ancre`)."""
    rechange = _abonnement_de_rechange(billing, org, fini)
    if rechange:
        sub, offre = rechange
        org.stripe_subscription_id, org.plan = sub["id"], offre
        quota.poser_ancre(org, sub, nouvel_abonnement=False)
    else:
        org.plan = "free"
        org.stripe_subscription_id = None
        org.subscription_started_at = None
    db.commit()


# Événements qui disent « l'abonnement a changé » : tous traités par la relecture de l'abonnement chez le fournisseur.
EVENEMENTS_ETAT_ABONNEMENT = ("customer.subscription.updated", "customer.subscription.paused",
                              "customer.subscription.resumed")

ACTION_DOUBLON = "paiement.abonnement_doublon"


def _signaler_doublon(db: Session, org: Organization, sub_id: str) -> None:
    """REVUE-2 P1-3 — un abonnement payé et vivant arrive alors que celui de l'organisation vit encore (S-13 : deux
    sessions payées). Rien n'est résilié ni remboursé d'office (décision de facturation, au fondateur) : une ligne au
    journal d'audit (une seule par abonnement) et une alerte au journal, identifiants seulement, pour qu'un humain le
    voie et le règle dans le tableau de bord du fournisseur."""
    from models.audit_log import AuditLog
    logger.error("S-13 : abonnement payé en doublon (org=%s, abonnement=%s, abonnement suivi=%s) : à résilier et "
                 "rembourser depuis le tableau de bord du fournisseur", org.id, sub_id, org.stripe_subscription_id)
    deja = (db.query(AuditLog.id).filter(AuditLog.organization_id == org.id, AuditLog.action == ACTION_DOUBLON,
                                         AuditLog.target_id == sub_id).first())
    if deja is None:
        db.add(AuditLog(organization_id=org.id, action=ACTION_DOUBLON, target_type="subscription", target_id=sub_id,
                        extra={"abonnement_suivi": org.stripe_subscription_id}))
        db.commit()


def _signaler_paiement_sans_compte(org_id: str, sub_id: str) -> None:
    """Un abonnement payé pour une entreprise qui n'existe plus : page de paiement ouverte à l'instant où le compte était
    supprimé (les autres sont fermées avant, services/resiliation_compte.py). Comme pour un doublon, rien n'est résilié
    ni remboursé d'office : l'exploitant est prévenu, identifiants seulement."""
    from services import alertes_exploitant
    logger.error("Abonnement payé pour un compte qui n'existe plus (org=%s, abonnement=%s) : à résilier et rembourser "
                 "depuis le tableau de bord du fournisseur", org_id, sub_id)
    alertes_exploitant.envoyer(
        "Synorix : un paiement reçu pour un compte supprimé",
        f"L’abonnement {sub_id} vient d’être payé pour l’organisation {org_id}, qui n’existe plus dans la base.\n"
        "À faire dans le tableau de bord de Stripe : résilier l’abonnement tout de suite et rembourser le paiement. "
        "Sans cela, il sera prélevé chaque mois.\n"
        "Si la base vient d’être restaurée, le compte a pu être créé après la sauvegarde : le vérifier d’abord.")


def _get_or_create_customer(org: Organization, user: User) -> str:
    """Return the customer id, creating one on the active provider if needed."""
    billing = get_billing_provider()
    if org.stripe_customer_id:
        try:
            billing.get_customer(org.stripe_customer_id)
            return org.stripe_customer_id
        except BillingError:
            # The cached customer id no longer resolves — fall through and
            # create a fresh customer below.
            pass

    return billing.create_customer(
        email=user.email,
        # Client de facturation : la raison sociale si elle est connue, sinon le titulaire du compte (le payeur,
        # pas une raison sociale affichée ailleurs).
        name=raison_sociale_de(org) or user.name,
        metadata={"organization_id": org.id, "user_id": user.id},
    )


# ── Schemas ───────────────────────────────────────────────────────────────────

class CheckoutRequest(BaseModel):
    plan: str  # "essentiel", "pro" ou "business"


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.post("/create-checkout-session")
@limiter.limit("10/minute")
def create_checkout_session(
    request: Request,
    payload: CheckoutRequest,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    if payload.plan not in OFFRES_PAYANTES:
        raise HTTPException(status_code=400, detail="Offre inconnue. Choisissez Essentiel, Pro ou Business.")
    if payload.plan not in PRODUCTS:
        raise HTTPException(
            status_code=503,
            detail="Cette offre n'est pas encore ouverte au paiement en ligne. Écrivez-nous pour y souscrire.",
        )

    org = db.query(Organization).filter(Organization.id == user.organization_id).first()
    if not org:
        raise HTTPException(status_code=404, detail="Organisation introuvable")

    # Une org déjà abonnée ne repasse pas par un checkout (double
    # souscription Stripe = double facturation) : elle gère son plan via le
    # portail. Changement de plan = portail, pas nouvelle session.
    if (org.plan or "free") in OFFRES_PAYANTES:
        raise HTTPException(
            status_code=409,
            detail="Vous avez déjà un abonnement actif. Gérez-le depuis le portail de facturation.",
        )

    billing = get_billing_provider()

    # Get or create a billing-provider customer
    try:
        customer_id = _get_or_create_customer(org, user)
    except BillingError as exc:
        logger.error("Billing customer error for org %s: %s", org.id, exc)
        raise HTTPException(status_code=502, detail="Le service de paiement n’a pas répondu. Réessayez dans un instant.") from exc

    if customer_id != org.stripe_customer_id:
        org.stripe_customer_id = customer_id
        db.commit()

    # Resolve the price_id from the product
    try:
        price_id = billing.get_default_price_for_product(PRODUCTS[payload.plan])
    except BillingError as exc:
        logger.error("Pricing error for plan %s: %s", payload.plan, exc)
        raise HTTPException(status_code=500, detail="Tarif indisponible pour ce plan") from exc

    # REVUE-2 P1-3 — une seule session payable à la fois par client : deux onglets ouverts puis payés faisaient deux
    # abonnements prélevés chaque mois (S-13). Les sessions encore ouvertes sont expirées avant d'en créer une. Un échec
    # ici ne bloque pas un paiement honnête : un doublon, s'il arrive, est signalé à sa réception (webhook).
    try:
        billing.expire_open_checkout_sessions(customer_id)
    except Exception as exc:
        logger.warning("Sessions de paiement ouvertes non expirées (org=%s, %s)", org.id, type(exc).__name__)

    # Retour sur la page elle-même : /billing redirige vers /settings/billing SANS la requête (App.tsx), la page ne
    # voyait plus « session_id » et n'appelait pas /stripe/verify-session (recette finale, paiement en mode test).
    try:
        url = billing.create_checkout_session(
            customer_id=customer_id,
            price_id=price_id,
            success_url=f"{settings.FRONTEND_URL}/settings/billing?success=true&session_id={{CHECKOUT_SESSION_ID}}",
            cancel_url=f"{settings.FRONTEND_URL}/settings/billing?canceled=true",
            metadata={"organization_id": org.id, "plan": payload.plan, "conditions": VERSION_CONDITIONS},
            client_reference_id=org.id,
            accord=ACCORD.format(site=settings.FRONTEND_URL),
        )
    except BillingError as exc:
        logger.error("Checkout session error: %s", exc)
        raise HTTPException(status_code=502, detail="Erreur de création de la session") from exc

    # Qui a accepté, dans une entreprise où plusieurs personnes se connectent : Stripe n'en sait rien.
    log_action(db, user, "abonnement.conditions_acceptees", target_type="organization", target_id=org.id,
               extra={"plan": payload.plan, "conditions": VERSION_CONDITIONS})
    return {"url": url}


@router.get("/portal")
@limiter.limit("10/minute")
def create_portal_session(
    request: Request,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    org = db.query(Organization).filter(Organization.id == user.organization_id).first()
    if not org or not org.stripe_customer_id:
        raise HTTPException(status_code=400, detail="Aucun abonnement actif")

    try:
        url = get_billing_provider().create_portal_session(
            customer_id=org.stripe_customer_id,
            return_url=f"{settings.FRONTEND_URL}/settings/billing",
        )
    except BillingError as exc:
        logger.error("Portal session error: %s", exc)
        raise HTTPException(status_code=502, detail="Erreur d'ouverture du portail") from exc
    return {"url": url}


@router.get("/verify-session")
@limiter.limit("20/minute")
def verify_session(
    request: Request,
    session_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """
    Verify a checkout session and update the org plan if paid.
    Used as a fallback when webhooks can't reach the server (local dev).
    """
    billing = get_billing_provider()
    try:
        session = billing.retrieve_session(session_id)
    except BillingError:
        raise HTTPException(status_code=404, detail="Session introuvable")

    if session.get("payment_status") != "paid":
        return {"plan": "free", "updated": False}

    # 🔒 Ownership : la session DOIT être liée à l'org du JWT. Sans ce contrôle,
    # un session_id payé d'une autre org (fuite via success_url ?session_id=…)
    # upgradait l'org appelante sans paiement. La liaison est posée à la création
    # du checkout (metadata.organization_id + client_reference_id = org.id).
    metadata = session.get("metadata") or {}
    session_org = metadata.get("organization_id") or session.get("client_reference_id")
    if session_org != user.organization_id:
        logger.warning(
            "verify-session refusée : session %s liée à org=%r, appelant org=%r",
            session_id, session_org, user.organization_id,
        )
        raise HTTPException(
            status_code=403,
            detail="Cette session de paiement n'appartient pas à votre organisation.",
        )

    org = db.query(Organization).filter(Organization.id == user.organization_id).first()
    if not org:
        raise HTTPException(status_code=404, detail="Organisation introuvable")

    # P0-1 (relecture du 12/11) — une session reste « paid » à vie chez Stripe : rejouée après la fin de l'abonnement
    # (portail, impayé) ou après une baisse d'offre, elle rendait l'offre de ses métadonnées sans paiement. L'offre
    # n'est donc appliquée que si l'abonnement de la session vit (`active`, `trialing`), appartient au client de
    # l'organisation, et elle se lit dans le PRIX de cet abonnement, jamais dans les métadonnées de la session.
    sub_id = session.get("subscription")
    sub = _abonnement_lu(billing, sub_id) if sub_id else None
    if not sub or sub.get("status") not in STATUTS_OFFRE_OUVERTE:
        return {"plan": "free", "updated": False}
    client_session = session.get("customer")
    client_sub = sub.get("customer") or client_session
    if (client_session and client_sub != client_session) or (
            org.stripe_customer_id and client_sub and client_sub != org.stripe_customer_id):
        logger.warning("verify-session refusée : abonnement d'un autre client (org=%s)", org.id)
        return {"plan": "free", "updated": False}
    plan = offre_de_l_abonnement(sub)
    if not plan:
        return {"plan": "free", "updated": False}

    # Session déjà appliquée (webhook arrivé d'abord, retour rechargé) : rien n'est écrit une seconde fois (pas de
    # fenêtre de quotas neuve) ; l'écran reçoit l'offre en cours. Un AUTRE abonnement déjà connu n'est jamais remplacé
    # par une vieille session : les changements d'offre passent par le portail (webhook `updated`).
    if org.stripe_subscription_id == sub_id:
        return {"plan": org.plan, "updated": (org.plan or "free") != "free"}
    if org.stripe_subscription_id:
        return {"plan": org.plan or "free", "updated": False}

    org.plan = plan
    if client_sub:
        org.stripe_customer_id = client_sub
    org.stripe_subscription_id = sub_id
    # Fenêtre mensuelle des quotas (C1) : le cycle de facturation de l'abonnement qui vient d'être payé.
    quota.poser_ancre(org, sub, nouvel_abonnement=True)
    db.commit()

    return {"plan": plan, "updated": True}


async def _corps_brut(request: Request) -> bytes:
    """Le corps exact de la requête (la signature de Stripe porte sur ces octets), lu sur la boucle d'événements."""
    return await request.body()


@router.post("/webhook")
@limiter.limit("100/minute")
def stripe_webhook(request: Request, payload: bytes = Depends(_corps_brut), db: Session = Depends(get_db)):
    # P2-1 (relecture du 12/11) — `def`, pas `async def` : FastAPI sert la route dans un fil. Les appels bloquants
    # qu'elle fait (Stripe : jusqu'à 80 s de délai par défaut, base, effacement des fichiers, Clerk : 10 s par
    # utilisateur) ne gèlent plus la boucle d'événements de l'unique processus de l'API.
    sig_header = request.headers.get("stripe-signature", "")

    billing = get_billing_provider()

    if settings.STRIPE_WEBHOOK_SECRET:
        try:
            event = billing.verify_webhook(payload, sig_header)
        except BillingError:
            client_host = request.client.host if request.client else "?"
            logger.warning(f"Webhook signature invalide depuis {client_host}")
            raise HTTPException(status_code=400, detail="Signature webhook invalide")
    elif settings.DEBUG:
        # Dev mode only — parse without signature verification
        logger.warning("Webhook sans vérification de signature (mode DEBUG)")
        try:
            # Provider's verify_webhook falls back to unsigned parsing when
            # the secret is empty (StripeProvider implements this contract).
            event = billing.verify_webhook(payload, sig_header)
        except BillingError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    else:
        # Prod without webhook secret → reject
        logger.error("STRIPE_WEBHOOK_SECRET non configuré en production")
        raise HTTPException(status_code=500, detail="Configuration du webhook à renseigner")

    # The event from billing.verify_webhook is a plain dict.
    if not isinstance(event, dict):
        # Defensive — should not happen with StripeProvider implementation.
        try:
            event = json.loads(json.dumps(event, default=str))
        except Exception:
            raise HTTPException(status_code=500, detail="Webhook event illisible")

    event_type = event.get("type")
    data_object = (event.get("data") or {}).get("object") or {}

    # ── checkout.session.completed → upgrade plan ─────────────────────────────
    # PAIEMENT-2 (constat 1) — même règle que verify-session (P0-1) : Stripe réessaie un événement pendant trois jours ;
    # un réessai tardif, arrivé après la fin de l'abonnement ou après une baisse d'offre, rouvrait l'offre des
    # métadonnées. L'offre n'est appliquée que si l'abonnement de la session vit (`active`, `trialing`) et appartient
    # au client de l'organisation, et elle se lit dans le PRIX de l'abonnement relu. Session déjà appliquée : rien
    # n'est écrit (pas de fenêtre de quotas neuve). Un autre abonnement encore vivant n'est jamais remplacé.
    if event_type == "checkout.session.completed":
        metadata = data_object.get("metadata") or {}
        org_id = metadata.get("organization_id") or data_object.get("client_reference_id")
        subscription_id = data_object.get("subscription")
        org = db.query(Organization).filter(Organization.id == org_id).first() if org_id else None

        if org is None and org_id and subscription_id:
            _signaler_paiement_sans_compte(org_id, subscription_id)
        if org is not None and subscription_id and org.stripe_subscription_id != subscription_id:
            try:
                sub = billing.retrieve_subscription(subscription_id)
            except Exception as exc:
                # Pas de 2xx : Stripe réessaiera, et le client qui vient de payer aura son offre.
                logger.warning("checkout.session.completed : abonnement illisible (org=%s, %s)",
                               org.id, type(exc).__name__)
                raise HTTPException(status_code=503, detail="Fournisseur de paiement injoignable") from exc
            plan = _offre_ouverte_du_client(org, sub, data_object.get("customer"))
            if plan and not (org.stripe_subscription_id
                             and _abonnement_connu_vit(billing, org.stripe_subscription_id)):
                org.plan = plan
                org.stripe_customer_id = sub.get("customer") or data_object.get("customer") or org.stripe_customer_id
                org.stripe_subscription_id = subscription_id
                # Nouvel abonnement : la fenêtre des quotas est son cycle de facturation (C1).
                quota.poser_ancre(org, sub, nouvel_abonnement=True)
                db.commit()
            elif plan:
                _signaler_doublon(db, org, subscription_id)

    # ── customer.subscription.deleted → downgrade to free ─────────────────────
    # D23 — si l'organisation a demandé la suppression de son compte, c'est l'échéance : tout est supprimé (si aucun
    # autre abonnement payant ne vit encore). Sans demande (impayé, portail) : jamais de suppression, offre gratuite.
    # Rejoué après la suppression : l'organisation n'existe plus, rien à faire (idempotent).
    elif event_type == "customer.subscription.deleted":
        customer_id = data_object.get("customer")
        if customer_id:
            org = db.query(Organization).filter(Organization.stripe_customer_id == customer_id).first()
            # P1-1 (relecture du 12/11) — la fin d'un AUTRE abonnement (doublon S-13, ancien abonnement, événement livré
            # en retard) ne touche ni l'offre ni la demande D23, tant qu'un abonnement payé vit encore chez le fournisseur.
            if org and not _fin_qui_concerne_l_organisation(org, data_object.get("id")):
                logger.info("Fin d'un autre abonnement ignorée (org=%s)", org.id)
                return {"received": True}
            if org and org.suppression_prevue_le is not None:
                from services import resiliation_compte
                if resiliation_compte.supprimer_si_demande(db, org):
                    return {"received": True}
            if org:
                _fin_de_l_offre_payee(db, billing, org, data_object.get("id"))

    # ── customer.subscription.updated → handle plan changes ───────────────────
    # `paused` et `resumed` portent le même objet et passent par la même relecture : l'état relu décide, pas l'événement.
    elif event_type in EVENEMENTS_ETAT_ABONNEMENT:
        customer_id = data_object.get("customer")
        org = (db.query(Organization).filter(Organization.stripe_customer_id == customer_id).first()
               if customer_id else None)
        # D23 — abonnement remis en renouvellement depuis le portail : la demande de suppression tombe (sinon un arrêt
        # d'abonnement des mois plus tard supprimerait le compte). P1-2 (relecture du 12/11) : on ne croit pas le contenu
        # de l'événement (un événement plus ancien que la demande, réessayé par Stripe après une coupure, dit
        # `cancel_at_period_end: false` alors que l'abonnement s'arrête bien) : l'état est RELU chez le fournisseur.
        # Plus sûr que la date de l'événement (`created`, à la seconde, ordre de livraison non garanti) : l'état relu
        # est ce qui se passera à l'échéance. Vaut aussi pendant un impayé (`past_due`).
        if (org is not None and org.suppression_prevue_le is not None
                and data_object.get("cancel_at_period_end") is False):
            from services import resiliation_compte
            if resiliation_compte.abonnement_repris(org):
                resiliation_compte.retirer_demande(db, org, "abonnement_repris")
                db.commit()
                from services import journal_effacements
                journal_effacements.inscrire(journal_effacements.COMPTE_DEMANDE_RETIREE, org.id)
        # PAIEMENT-2 (constat 2) — on ne croit pas l'offre écrite dans l'événement (un événement ancien, réessayé, remettait
        # l'offre précédente) : l'abonnement est RELU chez le fournisseur, l'offre se lit dans son prix, seulement s'il
        # vit et appartient au client. N'agit que sur l'abonnement de l'organisation (ou, si elle n'en connaît aucun, sur
        # un abonnement vivant de son client) : l'événement d'un doublon ne remplace jamais l'abonnement enregistré.
        sub_id = data_object.get("id")
        sub, plan = None, None
        if (org is not None and sub_id
                and (not org.stripe_subscription_id or org.stripe_subscription_id == sub_id)):
            try:
                sub = billing.retrieve_subscription(sub_id)
            except Exception as exc:
                # Audit de décembre (point 4) — pas de 2xx : Stripe réessaiera, jusqu'à trois jours. Avant, la route
                # répondait 200 et l'événement était perdu : une baisse d'offre ou un impayé jamais appliqués.
                logger.warning("subscription.updated : abonnement illisible (org=%s, %s)", org.id, type(exc).__name__)
                raise HTTPException(status_code=503, detail="Fournisseur de paiement injoignable") from exc
            plan = _offre_ouverte_du_client(org, sub, customer_id)
        if org is not None and plan:
            # Audit de décembre (point 1.5) — la fenêtre des quotas est le cycle de facturation de l'abonnement, relu
            # ici : changer d'offre ne rend plus un quota neuf (avant, l'ancre repartait de l'heure du changement, et
            # Pro 30 → Business 70 → Pro 30… rendait des unités sans fin). Une baisse d'offre garde donc les unités
            # déjà utilisées de la période : au-delà du nouveau quota, 402 jusqu'à la date de renouvellement.
            sans_abonnement_suivi = not org.stripe_subscription_id
            org.plan = plan
            org.stripe_subscription_id = sub_id
            quota.poser_ancre(org, sub, nouvel_abonnement=sans_abonnement_suivi)
            db.commit()
        # Audit de décembre (point 4) — impayé après les relances (`unpaid`), essai fini sans moyen de paiement
        # (`paused`), abonnement terminé : l'offre payante n'est plus ouverte. `past_due` garde l'accès.
        elif org is not None and _abonnement_suivi_plus_paye(org, sub, sub_id):
            logger.info("subscription.updated : abonnement suivi plus payé (org=%s, statut=%s)", org.id, sub.get("status"))
            _fin_de_l_offre_payee(db, billing, org, sub_id)

    return {"received": True}
