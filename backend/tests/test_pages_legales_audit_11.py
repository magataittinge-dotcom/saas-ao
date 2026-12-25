"""Audit, ligne 11 — les textes légaux promettent ce que le code fait, et rien d'autre.

Une durée, un destinataire, un fichier de l'export changés dans le code sans leur ligne dans les textes font échouer ce
test, et l'inverse. Les textes sont servis par `frontend/public/legal/`. Ce qui se vérifie à l'écran (liens, cookies, phrases
acceptées) : `frontend/tests/pages-legales.test.tsx`. Aucun appel extérieur."""
from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path

import pytest

import routers.stripe_billing as sb
from config import Settings
from models.audit_log import AuditLog
from services import (comptes_inactifs, durees_conservation, export_donnees, file_storage, journal_effacements, purge_ao,
                      registre_essais)
from services.billing import factory as fabrique

DEPOT = Path(__file__).resolve().parents[2]
BACKEND = DEPOT / "backend"
MOIS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre",
        "décembre")


def _texte(nom: str) -> str:
    return (DEPOT / "frontend" / "public" / "legal" / f"{nom}.md").read_text(encoding="utf-8")


def _article(nom: str, debut: str) -> str:
    """Un article sur une seule ligne, de son titre au titre suivant de même niveau."""
    suite = _texte(nom).split(f"\n{debut} ", 1)[1]
    return " ".join(suite.split(f"\n{debut.split(' ')[0]} ", 1)[0].split())


# ── Combien de temps ─────────────────────────────────────────────────────────

def test_les_durees_annoncees_sont_celles_que_le_code_applique():
    jours = lambda n: timedelta(days=n)                                                                    # noqa: E731
    assert (comptes_inactifs.SANS_VISITE, comptes_inactifs.PREAVIS, comptes_inactifs.RAPPEL) == (jours(730), jours(30), jours(7))
    assert (purge_ao.JOURS_DEFAUT, durees_conservation.JOURNAL_AUDIT_JOURS, durees_conservation.NOTIFICATIONS_JOURS,
            durees_conservation.APERCUS_JOURS) == (30, 730, 365, 30)
    assert registre_essais.CONSERVATION == jours(3 * 365) and journal_effacements.JOURS_DE_CONSERVATION == 215
    article = _article("politique-confidentialite", "## 6.")
    for ligne in (
        "| Compte sans abonnement que personne n'a ouvert depuis 24 mois | Supprimé, après deux e-mails envoyés 30 jours puis 7 jours avant |",
        "| Appel d'offres, document, référence ou certification supprimés | Effacés du serveur après 30 jours |",
        "| Journal des actions | 24 mois |",
        "| Notifications | 12 mois |",
        "| Images d'aperçu des pièces | 30 jours après leur dernière consultation |",
        "| AO offert déjà utilisé (empreinte du SIREN, sans lien avec le compte) | 3 ans, même après la suppression du compte |",
        "pour les refaire si une sauvegarde plus ancienne était restaurée | 215 jours |",
    ):
        assert ligne in article, ligne
    assert "24 mois est supprimé, après deux e-mails envoyés 30 jours puis 7 jours avant." in _article("cgv", "### 7.3")
    assert file_storage.SIGNED_URL_TTL == 15 * 60
    assert "liens signés qui expirent au bout de 15 minutes" in _article("politique-confidentialite", "## 7.")


# ── Qui reçoit des données ───────────────────────────────────────────────────

ANTHROPIC, CLERK, STRIPE = "Anthropic Ireland, Limited", "Clerk, Inc.", "Stripe Payments Europe, Limited"
# Module qui parle à l'extérieur → le destinataire, tel que la politique le nomme (article 4) ; un réglage de `Settings`,
# vide ou faux par défaut, qui le tient éteint : l'allumer demande sa ligne dans la politique 30 jours avant.
DESTINATAIRES = {
    "routers/auth.py": CLERK,
    "scripts/deconnecter.py": CLERK,
    "services/comptes_inactifs.py": CLERK,
    "services/resiliation_compte.py": CLERK,
    "services/billing/stripe_provider.py": STRIPE,
    "services/insee_service.py": "Recherche d'entreprises (État)",
    "services/maps_service.py": "Géoplateforme (IGN)",
    "services/file_emails.py": "Hostinger International Ltd",
    "services/notifications.py": "Hostinger International Ltd",       # le SMTP du domaine (docs/DEPLOYMENT.md § 6)
    "services/points_eclaircir.py": ANTHROPIC,
    "services/file_storage.py": Settings.model_fields["AWS_ACCESS_KEY_ID"],
    "services/suivi_erreurs.py": Settings.model_fields["SENTRY_DSN"],
    "services/rag/contextualizer.py": Settings.model_fields["RAG_ENRICHMENT"],
    "services/rag/embedder.py": Settings.model_fields["VOYAGE_API_KEY"],
    "services/rag/retriever.py": Settings.model_fields["VOYAGE_API_KEY"],
    "services/veille/boamp_sync.py": None,     # lit les avis publics, les mêmes pour tous : rien d'un client ne part
}
RESEAU = re.compile(r"^\s*(?:import|from) (?:httpx|requests|aiohttp|urllib3|urllib\.request|http\.client|smtplib|boto3|"
                    r"anthropic|openai|mistralai|cohere|stripe|voyageai|sentry_sdk|websockets?|ftplib)\b"
                    r"|\bappels\.(?:en_flux|repondre)\(", re.M)       # les deux portes vers l'IA (services/ai/appels.py)


def test_chaque_module_qui_parle_a_l_exterieur_a_son_destinataire_dans_la_politique():
    modules = {str(f.relative_to(BACKEND)) for f in BACKEND.rglob("*.py")
               if f.relative_to(BACKEND).parts[0] not in ("tests", "venv", ".venv") and f.name != "conftest.py"
               and RESEAU.search(f.read_text(encoding="utf-8"))}
    ia = {m for m in modules if m.startswith("services/ai/")}          # tout ce dossier parle à Anthropic, et à lui seul
    assert len(ia) >= 8 and modules - ia == set(DESTINATAIRES), (
        "un module parle à un service que ce test ne connaît pas (ou plus) : l'écrire à l'article 4 de la politique, prévenir "
        "les clients 30 jours avant, puis l'ajouter ici")
    article = _article("politique-confidentialite", "## 4.")
    for module, destinataire in {**DESTINATAIRES, **dict.fromkeys(ia, ANTHROPIC)}.items():
        if isinstance(destinataire, str):
            assert destinataire in article, module
        elif destinataire is not None:
            assert not destinataire.default, f"{module} : allumé par défaut"
    # la sauvegarde de nuit part du serveur, pas de l'API
    assert "backblazeb2.com" in (DEPOT / "docs" / "BACKUP_RECOVERY.md").read_text(encoding="utf-8")
    assert "| **Backblaze, Inc.** (États-Unis) | Sauvegardes hors du serveur | Une copie chiffrée avant l'envoi" in article


def test_le_navigateur_ne_parle_qu_aux_destinataires_annonces():
    """La politique de sécurité de nginx borne ce que la page peut joindre : Clerk (et Cloudflare, qui le protège des
    robots : page des cookies) et l'API Adresse. Ni police, ni script, ni mesure d'audience d'un tiers."""
    entetes = (DEPOT / "deploy" / "nginx" / "synorix-entetes.conf").read_text(encoding="utf-8")
    csp = re.search(r'^add_header Content-Security-Policy "([^"]+)"', entetes, re.M)[1]
    hotes = {h.split("://")[1].split(":")[0] for h in re.findall(r"https://[^\s;]+", csp)}
    assert hotes == {"clerk.synorix.tech", "*.clerk.accounts.dev", "*.protect.clerk.com", "img.clerk.com",
                     "challenges.cloudflare.com", "api-adresse.data.gouv.fr"}
    politique, cookies = _article("politique-confidentialite", "## 4."), _texte("cookies")
    assert CLERK in politique and "| API Adresse (État) | La commune que vous tapez" in politique and "Cloudflare" in cookies


# ── L'export, le paiement ────────────────────────────────────────────────────

def test_l_annexe_des_cgv_est_le_contenu_de_l_export():
    lignes = re.findall(r"^\| (.+?) \| (.+?) \|$", _texte("cgv").split("## Annexe.")[1], re.M)
    donnees = [(nom[len("Données/"):-len(".json")], contenu) for nom, contenu in lignes if nom.startswith("Données/")]
    assert donnees == list(export_donnees.SUJETS.values())
    source = (BACKEND / "services" / "export_donnees.py").read_text(encoding="utf-8")
    for dossier in ("Appels d'offres/", "Coffre-fort/", "Entreprise/", "Données/"):
        assert any(nom.startswith(dossier) for nom, _ in lignes) and f'"{dossier} : ' in source, dossier


def _date(nom: str) -> date:
    jour, mois, an = re.search(r"^\*\*Dernière mise à jour : (\d+)(?:er)? (\S+) (\d{4})\*\*$", _texte(nom), re.M).groups()
    return date(int(an), MOIS.index(mois) + 1, int(jour))


def test_la_version_acceptee_est_la_date_du_plus_recent_des_trois_textes():
    assert sb.VERSION_CONDITIONS == max(map(_date, ("cgv", "cgu", "traitement-des-donnees"))).isoformat()


@pytest.fixture
def paiement(monkeypatch):
    demandes = []

    class Faux:
        def get_default_price_for_product(self, produit):
            return "price_faux"

        def expire_open_checkout_sessions(self, client_id):
            return 0

        def create_checkout_session(self, **demande):
            demandes.append(demande)
            return "https://paiement.invalid/session"

    monkeypatch.setattr(sb, "PRODUCTS", {"pro": "prod_faux"})
    monkeypatch.setattr(sb, "get_billing_provider", Faux)
    monkeypatch.setattr(sb, "_get_or_create_customer", lambda org, user: "cus_faux")
    return demandes


def test_s_abonner_garde_la_version_acceptee_et_qui_l_a_acceptee(client, db_session, test_org, test_user, paiement):
    assert client.post("/api/stripe/create-checkout-session", json={"plan": "pro"}).status_code == 200
    assert paiement[0]["metadata"] == {"organization_id": test_org.id, "plan": "pro", "conditions": sb.VERSION_CONDITIONS}
    trace = db_session.query(AuditLog).filter_by(action="abonnement.conditions_acceptees").one()
    assert (trace.organization_id, trace.user_id) == (test_org.id, test_user.id)
    assert trace.extra == {"plan": "pro", "conditions": sb.VERSION_CONDITIONS}


def test_la_page_de_paiement_redit_la_phrase_de_l_appli_au_dessus_du_bouton(client, paiement, monkeypatch):
    """CGV 3. Au téléphone, la phrase de l'appli est sous les offres, plus bas que l'écran."""
    jsx = (DEPOT / "frontend/src/components/offres/AccordConditions.tsx").read_text(encoding="utf-8")
    jsx = re.search(r'<p className="[^"]+">(.+?)</p>', jsx, re.S)[1].replace("{' '}", " ")
    phrase = " ".join(re.sub(r'<Texte vers="([^"]+)">(.+?)</Texte>', r"[\2](https://app.invalid\1)", jsx).split())
    monkeypatch.setattr(sb.settings, "FRONTEND_URL", "https://app.invalid")
    assert client.post("/api/stripe/create-checkout-session", json={"plan": "pro"}).status_code == 200
    assert paiement[0]["accord"] == phrase and phrase.count("](https://app.invalid/legal/") == 3


@pytest.mark.parametrize("taux, attendu", [("", {}), ("txr_faux", {"default_tax_rates": ["txr_faux"]})])
def test_l_abonnement_porte_la_version_acceptee_et_la_tva_quand_elle_est_due(monkeypatch, taux, attendu):
    """CGV 3 et 6.1."""
    recu = {}
    monkeypatch.setattr("services.billing.stripe_provider.stripe.checkout.Session.create",
                        lambda **demande: recu.update(demande) or type("S", (), {"url": "https://paiement.invalid/s"}))
    reglages = fabrique.get_settings()          # relus à chaque construction : pas forcément l'objet du routeur
    monkeypatch.setattr(reglages, "STRIPE_SECRET_KEY", "sk_test_faux")
    monkeypatch.setattr(reglages, "STRIPE_TAX_RATE", taux)
    fabrique._build("stripe").create_checkout_session(
        customer_id="cus_faux", price_id="price_faux", success_url="https://a.invalid", cancel_url="https://a.invalid",
        metadata={"conditions": "2026-12-23"}, accord="Vous acceptez [ceci](https://a.invalid).")
    assert recu["custom_text"] == {"submit": {"message": "Vous acceptez [ceci](https://a.invalid)."}}
    assert recu["locale"] == "fr"
    assert recu["metadata"] == {"conditions": "2026-12-23"}
    assert recu["subscription_data"] == {"metadata": {"conditions": "2026-12-23"}, **attendu}


# ── Ce que le code ne fait pas ───────────────────────────────────────────────

def test_aucun_texte_ne_promet_ce_qui_n_existe_pas():
    """Phrases écrites avant que le produit existe, retirées le 23/12/2026."""
    faux = re.compile(r"AES|LUKS|SOC ?2|ISO ?27|HDS|authentification forte|double authentification|newsletter|bannière|"
                      r"historique des versions|Voyage AI|OpenAI|24 ?h/24|7 ?j/7", re.I)
    for nom in ("mentions-legales", "cgu", "cgv", "politique-confidentialite", "traitement-des-donnees", "cookies"):
        assert not faux.findall(_texte(nom)), (nom, faux.findall(_texte(nom)))
