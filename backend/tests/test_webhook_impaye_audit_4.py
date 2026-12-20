"""Webhook Stripe, audit de décembre (point 4, réserves 1 et 2).

1. `customer.subscription.updated` dont la relecture échoue : la route ne répond plus 200 (l'événement était perdu, une
   baisse d'offre ou un impayé jamais appliqués) mais 503 : Stripe réessaie, jusqu'à trois jours.
2. L'abonnement SUIVI par l'organisation, relu, n'est plus payé (`unpaid`, `paused`, terminé…) : retour à l'offre gratuite
   (ou à l'offre d'un doublon payé encore vivant). `past_due` : Stripe relance encore le paiement, l'accès reste.

Même faux fournisseur que `test_paiement_revue.py` (il garde l'état des abonnements) : aucun appel réel à Stripe.
"""
from datetime import datetime

import pytest

from models.project import Project
from tests.test_paiement_revue import (  # noqa: F401  (fixtures `abonne`, `poser`)
    FauxFournisseur, _abonnement, _org, _webhook, abonne, poser,
)

ANCRE = datetime(2030, 1, 14, 10, 0)
PLUS_PAYES = ["unpaid", "paused", "incomplete", "incomplete_expired", "canceled"]


def _maj(id_="sub_invente", offre="pro", status="active", **autres):
    """Contenu d'un événement « updated » : ce qu'il dit, pas forcément ce qui est vrai chez le fournisseur."""
    return _abonnement(id_=id_, offre=offre, status=status, **autres)


# ── Réserve 1 : relecture impossible, Stripe réessaiera ──────────────────────────────────────────────────────────

def test_relecture_en_panne_pas_de_2xx_et_rien_ne_change(client, abonne, poser, db_session):
    poser(FauxFournisseur([_abonnement(offre="essentiel")], panne=True))
    assert _webhook(client, "customer.subscription.updated", _maj(offre="essentiel")).status_code == 503
    org = _org(db_session)
    assert (org.plan, org.stripe_subscription_id, org.subscription_started_at) == ("pro", "sub_invente", ANCRE)


def test_le_reessai_apres_la_panne_applique_la_baisse_d_offre(client, abonne, poser, db_session):
    # Avant : 200 pendant la panne, Stripe ne réessayait pas, le client gardait Pro en payant Essentiel… ou l'inverse.
    f = FauxFournisseur([_abonnement(offre="essentiel")], panne=True)
    poser(f)
    assert _webhook(client, "customer.subscription.updated", _maj(offre="essentiel")).status_code == 503
    f.panne = False
    assert _webhook(client, "customer.subscription.updated", _maj(offre="essentiel")).status_code == 200
    assert _org(db_session).plan == "essentiel"


def test_abonnement_inconnu_du_fournisseur_pas_de_2xx(client, abonne, poser, db_session):
    # Le fournisseur ne connaît pas l'abonnement suivi (clé d'un autre compte, d'un autre mode) : rien n'est décidé.
    poser(FauxFournisseur([]))
    assert _webhook(client, "customer.subscription.updated", _maj()).status_code == 503
    assert _org(db_session).plan == "pro"


def test_panne_evenement_d_un_client_inconnu_200(client, abonne, poser, db_session):
    # Rien à relire pour un client que Synorix ne connaît pas : pas de réessai demandé.
    poser(FauxFournisseur([_abonnement()], panne=True))
    assert _webhook(client, "customer.subscription.updated",
                    _maj(id_="sub_ailleurs", customer="cus_inconnu")).status_code == 200
    assert _org(db_session).plan == "pro"


def test_panne_evenement_d_un_doublon_200(client, abonne, poser, db_session):
    # L'événement d'un autre abonnement que celui de l'organisation n'est pas relu : il n'agit jamais.
    poser(FauxFournisseur([_abonnement(), _abonnement(id_="sub_doublon", offre="business")], panne=True))
    assert _webhook(client, "customer.subscription.updated",
                    _maj(id_="sub_doublon", offre="business")).status_code == 200
    org = _org(db_session)
    assert (org.plan, org.stripe_subscription_id) == ("pro", "sub_invente")


def test_panne_pendant_une_reprise_la_demande_de_suppression_tombe_au_reessai(client, abonne, poser, db_session):
    # D23 : reprise dans le portail pendant une panne. Avant, l'événement était perdu et la demande restait jusqu'au
    # filet quotidien ; maintenant Stripe réessaie et la demande tombe dès que le fournisseur répond.
    f = FauxFournisseur([_abonnement()])
    poser(f)
    assert client.delete("/api/users/me").json()["deleted"] is False
    f.abonnements[0]["cancel_at_period_end"] = False                  # le client reprend dans le portail
    f.panne = True
    reprise = {"id": "sub_invente", "customer": "cus_invente", "status": "active", "cancel_at_period_end": False}
    assert _webhook(client, "customer.subscription.updated", reprise).status_code == 503
    assert _org(db_session).suppression_prevue_le is not None
    f.panne = False
    assert _webhook(client, "customer.subscription.updated", reprise).status_code == 200
    org = _org(db_session)
    assert org.suppression_prevue_le is None and org.plan == "pro"


# ── Réserve 2 : l'abonnement suivi n'est plus payé ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("statut", PLUS_PAYES)
def test_abonnement_suivi_plus_paye_retour_a_l_offre_gratuite(client, abonne, poser, db_session, statut):
    poser(FauxFournisseur([_abonnement(status=statut)]))
    assert _webhook(client, "customer.subscription.updated", _maj(status=statut)).status_code == 200
    org = _org(db_session)
    assert (org.plan, org.stripe_subscription_id, org.subscription_started_at) == ("free", None, None)
    assert org.stripe_customer_id == "cus_invente"                    # le client de facturation reste connu
    assert db_session.get(Project, "p-revue") is not None              # rien n'est supprimé
    assert client.get("/api/billing/quota").json()["plan"] == "free"


def test_l_evenement_dit_paye_mais_l_abonnement_relu_est_impaye(client, abonne, poser, db_session):
    # On ne croit pas le contenu de l'événement (ancien, réessayé) : l'état relu décide.
    poser(FauxFournisseur([_abonnement(status="unpaid")]))
    _webhook(client, "customer.subscription.updated", _maj(status="active"))
    assert _org(db_session).plan == "free"


def test_l_evenement_dit_impaye_mais_l_abonnement_relu_est_paye(client, abonne, poser, db_session):
    # Événement ancien livré après le paiement : rien ne recule.
    poser(FauxFournisseur([_abonnement()]))
    _webhook(client, "customer.subscription.updated", _maj(status="unpaid"))
    org = _org(db_session)
    assert (org.plan, org.stripe_subscription_id, org.subscription_started_at) == ("pro", "sub_invente", ANCRE)


@pytest.mark.parametrize("statut", ["active", "trialing", "past_due"])
def test_abonnement_vivant_garde_l_offre(client, abonne, poser, db_session, statut):
    # `past_due` : Stripe relance encore le paiement, l'accès reste ouvert (même règle que la suppression programmée).
    poser(FauxFournisseur([_abonnement(status=statut)]))
    _webhook(client, "customer.subscription.updated", _maj(status=statut))
    org = _org(db_session)
    assert (org.plan, org.stripe_subscription_id, org.subscription_started_at) == ("pro", "sub_invente", ANCRE)


def test_impaye_puis_paiement_l_offre_revient(client, abonne, poser, db_session):
    f = FauxFournisseur([_abonnement(status="unpaid")])
    poser(f)
    _webhook(client, "customer.subscription.updated", _maj(status="unpaid"))
    assert _org(db_session).plan == "free"
    f.abonnements[0]["status"] = "active"                             # le client règle sa facture
    _webhook(client, "customer.subscription.updated", _maj())
    org = _org(db_session)
    assert (org.plan, org.stripe_subscription_id) == ("pro", "sub_invente")
    assert org.subscription_started_at is not None
    assert client.get("/api/billing/quota").json()["plan"] == "pro"


def test_essai_fini_sans_moyen_de_paiement_puis_reprise_par_leurs_propres_evenements(client, abonne, poser, db_session):
    # Stripe envoie aussi `customer.subscription.paused` puis `resumed` : même relecture, même règle.
    f = FauxFournisseur([_abonnement(status="paused")])
    poser(f)
    assert _webhook(client, "customer.subscription.paused", _maj(status="paused")).status_code == 200
    org = _org(db_session)
    assert (org.plan, org.stripe_subscription_id) == ("free", None)
    f.abonnements[0]["status"] = "active"
    assert _webhook(client, "customer.subscription.resumed", _maj()).status_code == 200
    org = _org(db_session)
    assert (org.plan, org.stripe_subscription_id) == ("pro", "sub_invente")


@pytest.mark.parametrize("evenement", ["customer.subscription.paused", "customer.subscription.resumed"])
def test_paused_et_resumed_en_panne_pas_de_2xx(client, abonne, poser, db_session, evenement):
    poser(FauxFournisseur([_abonnement()], panne=True))
    assert _webhook(client, evenement, _maj()).status_code == 503
    assert _org(db_session).plan == "pro"


def test_un_evenement_inconnu_reste_sans_effet(client, abonne, poser, db_session):
    poser(FauxFournisseur([_abonnement(status="unpaid")], panne=True))
    assert _webhook(client, "invoice.payment_failed", {"id": "in_invente", "customer": "cus_invente",
                                                       "subscription": "sub_invente"}).status_code == 200
    org = _org(db_session)
    assert (org.plan, org.stripe_subscription_id, org.subscription_started_at) == ("pro", "sub_invente", ANCRE)


def test_impaye_rejoue_deux_fois_meme_resultat(client, abonne, poser, db_session):
    poser(FauxFournisseur([_abonnement(status="unpaid")]))
    for _ in range(2):                                                # réessais de Stripe
        assert _webhook(client, "customer.subscription.updated", _maj(status="unpaid")).status_code == 200
    org = _org(db_session)
    assert (org.plan, org.stripe_subscription_id) == ("free", None)


def test_impaye_de_l_abonnement_suivi_un_doublon_paye_donne_son_offre(client, abonne, poser, db_session):
    # S-13 : le client paie un autre abonnement. Il n'est pas rétrogradé en payant : le doublon devient l'abonnement suivi.
    poser(FauxFournisseur([_abonnement(status="unpaid"), _abonnement(id_="sub_doublon", offre="business")]))
    _webhook(client, "customer.subscription.updated", _maj(status="unpaid"))
    org = _org(db_session)
    assert (org.plan, org.stripe_subscription_id) == ("business", "sub_doublon")
    assert org.subscription_started_at == ANCRE                       # autre offre : pas de quota neuf pour autant


def test_impaye_de_l_abonnement_suivi_un_doublon_paye_a_la_meme_offre_garde_l_ancre(client, abonne, poser, db_session):
    poser(FauxFournisseur([_abonnement(status="paused"), _abonnement(id_="sub_doublon")]))
    _webhook(client, "customer.subscription.updated", _maj(status="paused"))
    org = _org(db_session)
    assert (org.plan, org.stripe_subscription_id, org.subscription_started_at) == ("pro", "sub_doublon", ANCRE)


def test_impaye_d_un_doublon_ne_retrograde_pas(client, abonne, poser, db_session):
    poser(FauxFournisseur([_abonnement(), _abonnement(id_="sub_doublon", status="unpaid")]))
    _webhook(client, "customer.subscription.updated", _maj(id_="sub_doublon", status="unpaid"))
    org = _org(db_session)
    assert (org.plan, org.stripe_subscription_id, org.subscription_started_at) == ("pro", "sub_invente", ANCRE)


def test_offre_posee_a_la_main_sans_abonnement_suivi_jamais_retrogradee(client, abonne, poser, db_session):
    # Une offre ouverte par le fondateur (aucun abonnement suivi) ; le client a un paiement abandonné chez le
    # fournisseur. Seul l'abonnement SUIVI peut faire perdre l'offre.
    org = _org(db_session)
    org.stripe_subscription_id = None
    db_session.commit()
    poser(FauxFournisseur([_abonnement(id_="sub_abandonne", status="incomplete_expired")]))
    assert _webhook(client, "customer.subscription.updated",
                    _maj(id_="sub_abandonne", status="incomplete_expired")).status_code == 200
    org = _org(db_session)
    assert (org.plan, org.stripe_subscription_id, org.subscription_started_at) == ("pro", None, ANCRE)


def test_abonnement_relu_d_un_autre_client_ne_retrograde_pas(client, abonne, poser, db_session):
    poser(FauxFournisseur([_abonnement(status="unpaid", customer="cus_quelqu_un_d_autre")]))
    _webhook(client, "customer.subscription.updated", _maj(status="unpaid"))
    org = _org(db_session)
    assert (org.plan, org.stripe_subscription_id) == ("pro", "sub_invente")


@pytest.mark.parametrize("relu", [{"id": "sub_invente", "customer": "cus_invente"},
                                  {"id": "sub_invente", "customer": "cus_invente", "status": None}])
def test_etat_relu_illisible_ne_retrograde_pas(client, abonne, poser, db_session, relu):
    # Pas de statut dans la réponse du fournisseur : on ne retire pas une offre sur un doute.
    poser(FauxFournisseur([relu]))
    assert _webhook(client, "customer.subscription.updated", _maj()).status_code == 200
    org = _org(db_session)
    assert (org.plan, org.stripe_subscription_id) == ("pro", "sub_invente")


def test_abonnement_paye_a_un_produit_inconnu_garde_l_offre(client, abonne, poser, db_session):
    # Abonnement vivant dont le prix n'est pas une offre connue (réglage, prix sur mesure) : payé, donc rien ne recule.
    sub = _abonnement()
    sub["items"] = {"data": [{"price": {"product": "prod_sur_mesure"}}]}
    poser(FauxFournisseur([sub]))
    _webhook(client, "customer.subscription.updated", _maj())
    org = _org(db_session)
    assert (org.plan, org.stripe_subscription_id, org.subscription_started_at) == ("pro", "sub_invente", ANCRE)


def test_impaye_avec_une_demande_de_suppression_le_filet_l_execute_a_l_echeance(client, abonne, poser, db_session):
    # D23 : la demande reste posée quand l'abonnement tombe en impayé ; le filet quotidien supprime après la date.
    from services import resiliation_compte
    f = FauxFournisseur([_abonnement()])
    poser(f)
    assert client.delete("/api/users/me").json()["deleted"] is False
    f.abonnements[0]["status"] = "unpaid"
    _webhook(client, "customer.subscription.updated", _maj(status="unpaid", cancel_at_period_end=True))
    org = _org(db_session)
    assert org.plan == "free" and org.suppression_prevue_le is not None
    assert resiliation_compte.executer_suppressions_echues(db_session, maintenant=datetime(2031, 1, 1)) == 1
    assert _org(db_session) is None


def test_fin_de_l_abonnement_apres_un_impaye_deja_applique_rien_de_plus(client, abonne, poser, db_session):
    # `unpaid` appliqué, puis Stripe termine l'abonnement : l'organisation est déjà en offre gratuite, rien ne casse.
    f = FauxFournisseur([_abonnement(status="unpaid")])
    poser(f)
    _webhook(client, "customer.subscription.updated", _maj(status="unpaid"))
    f.abonnements[0]["status"] = "canceled"
    assert _webhook(client, "customer.subscription.deleted",
                    {"id": "sub_invente", "customer": "cus_invente"}).status_code == 200
    org = _org(db_session)
    assert org is not None and (org.plan, org.stripe_subscription_id) == ("free", None)
