"""Audit de décembre, point 1.5 (haute) — changer d'offre ne rend plus un quota neuf.

Avant : chaque changement d'offre posait l'ancre de la fenêtre mensuelle à l'heure du changement. Un client Pro à 30/30
passait en Business (70 unités), revenait en Pro (30 de plus) et recommençait : des centaines d'analyses par mois pour
le prix d'un abonnement Pro. La reprise après un impayé et le relais d'un doublon rendaient un quota neuf de la même
façon. Maintenant la fenêtre est le cycle de facturation de l'abonnement, relu chez le fournisseur
(`billing_cycle_anchor`) : `services.quota.poser_ancre`.

Même faux fournisseur que `test_paiement_revue.py` (il garde l'état des abonnements) : aucun appel réel à Stripe.
"""
import calendar
import random
from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException

from models.quota_consumption import QuotaConsumption
from services import quota
from services.heure_paris import jour_a_paris
from tests.test_paiement_revue import (  # noqa: F401  (fixtures `abonne`, `poser`)
    FauxFournisseur, _abonnement, _org, _session, _verifier_session, _webhook, abonne, poser,
)

# La période payée en cours a commencé il y a dix jours : c'est l'ancre de l'abonnement chez le fournisseur.
DEBUT = datetime.utcnow().replace(microsecond=0) - timedelta(days=10)


def _secondes(instant: datetime) -> int:
    """L'heure Unix d'un instant UTC naïf, comme l'écrit le fournisseur."""
    return calendar.timegm(instant.timetuple())


def _suivre(db_session, offre="pro", ancre=DEBUT):
    """L'organisation de `abonne` suit `sub_invente` à cette offre, sa fenêtre de quotas ancrée sur la période payée."""
    org = _org(db_session)
    org.plan, org.subscription_started_at = offre, ancre
    db_session.commit()


def _consommer(db_session, n, kind="analysis", quand=None):
    for _ in range(n):
        ligne = QuotaConsumption(organization_id="org-test-1", kind=kind)
        if quand is not None:
            ligne.created_at = quand
        db_session.add(ligne)
    db_session.commit()


def _utilise(db_session, compteur="analyses") -> int:
    return quota.get_quota_status(db_session, _org(db_session))[compteur]["used"]


def _refus(db_session, kind="analysis") -> str | None:
    """Le message du 402 si le quota est atteint, None s'il reste des unités."""
    try:
        quota.check_quota(db_session, _org(db_session), kind)
    except HTTPException as exc:
        assert exc.status_code == 402
        return exc.detail
    return None


def _evenement(client, poser, offre="pro", id_="sub_invente", autres=(), **abonnement):
    """Le fournisseur annonce un changement de l'abonnement `id_`, relu ensuite tel que `abonnement` le décrit."""
    abonnement.setdefault("billing_cycle_anchor", _secondes(DEBUT))
    if abonnement["billing_cycle_anchor"] is None:
        del abonnement["billing_cycle_anchor"]
    poser(FauxFournisseur([_abonnement(id_=id_, offre=offre, **abonnement), *autres]))
    reponse = _webhook(client, "customer.subscription.updated", _abonnement(id_=id_, offre=offre))
    assert reponse.status_code == 200, reponse.text


# ── Le défaut de l'audit : Pro 30 → Business 70 → Pro 30… ────────────────────────────────────────────────────────

def test_changer_d_offre_ne_rend_pas_un_quota_neuf(client, abonne, poser, db_session):
    _suivre(db_session)
    _consommer(db_session, 30)
    assert _refus(db_session)                                         # Pro : 30/30

    _evenement(client, poser, offre="business")                      # passe en Business dans le portail
    assert _org(db_session).plan == "business"
    assert _utilise(db_session) == 30                                 # avant : 0, la fenêtre repartait de cet instant
    assert _refus(db_session) is None                                 # 30/70 : l'offre supérieure ouvre bien la suite
    _consommer(db_session, 40)

    _evenement(client, poser, offre="pro")                           # revient en Pro
    assert _utilise(db_session) == 70                                 # avant : 0/30, trente unités de plus à chaque tour
    assert _refus(db_session)

    _evenement(client, poser, offre="business")                      # et recommence
    assert _utilise(db_session) == 70 and _refus(db_session)          # 70/70 : plus rien à gagner
    assert _org(db_session).subscription_started_at == DEBUT


def test_les_memoires_suivent_la_meme_regle(client, abonne, poser, db_session):
    _suivre(db_session)
    _consommer(db_session, 30, kind="memoire")
    _evenement(client, poser, offre="essentiel")
    _evenement(client, poser, offre="pro")
    assert _utilise(db_session, "memoires") == 30 and _refus(db_session, "memoire")


def test_baisse_d_offre_au_dela_du_quota_le_refus_dit_la_date_de_renouvellement(client, abonne, poser, db_session):
    _suivre(db_session, offre="business")
    _consommer(db_session, 50)
    _evenement(client, poser, offre="pro")
    message = _refus(db_session)
    renouvellement = jour_a_paris(quota._next_reset(DEBUT)).strftime("%d/%m/%Y")
    assert message == ("Quota mensuel atteint (30/30 analyses). Passez à l'offre Business (70 analyses + 70 "
                       f"mémoires/mois) ou attendez le renouvellement de votre période le {renouvellement}.")
    assert _refus(db_session, "memoire") is None                      # l'autre compteur n'est pas touché


def test_la_periode_suivante_repart_de_zero_sans_evenement(client, abonne, poser, db_session):
    # Les unités de la période payée précédente ne comptent plus dès la date de renouvellement, même si aucun événement
    # du fournisseur n'arrive : un client qui paie n'est jamais bloqué par un événement perdu.
    _suivre(db_session, ancre=DEBUT - timedelta(days=62))            # même jour du mois que DEBUT, à peu près
    debut = quota.current_period_start(_org(db_session).subscription_started_at)
    _consommer(db_session, 30, quand=debut - timedelta(hours=1))
    assert _utilise(db_session) == 0 and _refus(db_session) is None
    _consommer(db_session, 30, quand=debut + timedelta(hours=1))
    assert _utilise(db_session) == 30 and _refus(db_session)


# ── L'ancre relue chez le fournisseur : suivie, jamais pour ouvrir une fenêtre plus tardive ──────────────────────

def test_sans_ancre_lisible_changer_d_offre_garde_la_fenetre(client, abonne, poser, db_session):
    _suivre(db_session)
    _consommer(db_session, 30)
    _evenement(client, poser, offre="business", billing_cycle_anchor=None)
    org = _org(db_session)
    assert org.plan == "business" and org.subscription_started_at == DEBUT
    assert _utilise(db_session) == 30


def test_ancre_avancee_chez_le_fournisseur_pas_de_quota_neuf(client, abonne, poser, db_session):
    # Le fournisseur remet l'ancre à l'instant présent (changement d'intervalle, remise à zéro du cycle…) : quelle qu'en
    # soit la cause, le même abonnement ne rouvre pas une fenêtre en cours de route.
    _suivre(db_session)
    _consommer(db_session, 30)
    _evenement(client, poser, offre="business", billing_cycle_anchor=_secondes(datetime.utcnow()))
    assert _org(db_session).subscription_started_at == DEBUT
    assert _utilise(db_session) == 30
    _evenement(client, poser, offre="pro", billing_cycle_anchor=_secondes(datetime.utcnow()))
    assert _utilise(db_session) == 30 and _refus(db_session)


def test_ancre_plus_ancienne_chez_le_fournisseur_est_suivie(client, abonne, poser, db_session):
    # Une ancre posée par l'ancien code à l'heure d'un changement d'offre se remet d'elle-même sur la période payée.
    vraie = DEBUT - timedelta(days=2)
    _suivre(db_session)
    _consommer(db_session, 30)
    _consommer(db_session, 1, quand=DEBUT - timedelta(days=1))        # dans la période payée, avant la fausse ancre
    assert _utilise(db_session) == 30
    _evenement(client, poser, billing_cycle_anchor=_secondes(vraie))
    assert _org(db_session).subscription_started_at == vraie
    assert _utilise(db_session) == 31


def test_arret_a_l_echeance_puis_reprise_la_fenetre_ne_bouge_pas(client, abonne, poser, db_session):
    # Arrêt programmé : le fournisseur porte l'ancre à la date de fin de la période ; reprise : il la remet au début.
    _suivre(db_session)
    _consommer(db_session, 30)
    fin = quota._next_reset(DEBUT)
    _evenement(client, poser, cancel_at_period_end=True, billing_cycle_anchor=_secondes(fin))
    assert quota.current_period_start(_org(db_session).subscription_started_at) <= DEBUT
    assert _utilise(db_session) == 30 and _refus(db_session)
    _evenement(client, poser, billing_cycle_anchor=_secondes(DEBUT))
    assert quota.current_period_start(_org(db_session).subscription_started_at) <= DEBUT
    assert _utilise(db_session) == 30 and _refus(db_session)


# ── Un paiement ouvre l'offre : la fenêtre est la période payée ─────────────────────────────────────────────────

def _sans_abonnement(db_session, offre="free", ancre=None):
    org = _org(db_session)
    org.plan, org.stripe_customer_id, org.stripe_subscription_id, org.subscription_started_at = (
        offre, "cus_invente", None, ancre)
    db_session.commit()


@pytest.mark.parametrize("champs", [
    lambda t: {"billing_cycle_anchor": t},
    lambda t: {"billing_cycle_anchor": t, "current_period_start": t + 86400},     # l'ancre passe d'abord
    lambda t: {"current_period_start": t},                                       # à défaut, le début de la période
    lambda t: {"items": {"data": [{"price": {"product": "prod_pro_invente"}, "current_period_start": t}]}},  # API récente
], ids=["ancre", "ancre_d_abord", "debut_de_periode", "debut_de_periode_sur_la_ligne"])
def test_premier_paiement_par_le_webhook_la_fenetre_est_la_periode_payee(client, test_org, poser, db_session, champs):
    paye_le = datetime.utcnow().replace(microsecond=0) - timedelta(minutes=5)
    _sans_abonnement(db_session)
    poser(FauxFournisseur([_abonnement(**champs(_secondes(paye_le)))]))
    assert _webhook(client, "checkout.session.completed", dict(_session(), id="cs_invente")).status_code == 200
    org = _org(db_session)
    assert org.plan == "pro" and org.subscription_started_at == paye_le
    lu = client.get("/api/billing/quota").json()
    assert lu["period_start"] == paye_le.isoformat()
    assert lu["period_end"] == quota._next_reset(paye_le).isoformat()


def test_premier_paiement_par_le_retour_de_paiement_la_fenetre_est_la_periode_payee(client, test_org, poser, db_session):
    paye_le = datetime.utcnow().replace(microsecond=0) - timedelta(minutes=5)
    _sans_abonnement(db_session)
    poser(FauxFournisseur([_abonnement(billing_cycle_anchor=_secondes(paye_le))], session=_session()))
    assert _verifier_session(client).json() == {"plan": "pro", "updated": True}
    assert _org(db_session).subscription_started_at == paye_le


@pytest.mark.parametrize("par", ["webhook", "retour_de_paiement"])
def test_nouveau_paiement_une_ancre_restee_d_un_ancien_abonnement_ne_retient_pas_la_fenetre(
        client, test_org, poser, db_session, par):
    paye_le = datetime.utcnow().replace(microsecond=0) - timedelta(minutes=5)
    _sans_abonnement(db_session, ancre=DEBUT)
    poser(FauxFournisseur([_abonnement(billing_cycle_anchor=_secondes(paye_le))], session=_session()))
    if par == "webhook":
        _webhook(client, "checkout.session.completed", dict(_session(), id="cs_invente"))
    else:
        _verifier_session(client)
    org = _org(db_session)
    assert org.plan == "pro" and org.subscription_started_at == paye_le


def test_sans_abonnement_suivi_l_abonnement_adopte_apporte_sa_periode(client, test_org, poser, db_session):
    # Offre ouverte à la main, sans abonnement suivi ; un abonnement payé de son client arrive par un événement.
    paye_le = datetime.utcnow().replace(microsecond=0) - timedelta(minutes=5)
    _sans_abonnement(db_session, offre="pro", ancre=DEBUT)
    _evenement(client, poser, billing_cycle_anchor=_secondes(paye_le))
    org = _org(db_session)
    assert (org.plan, org.stripe_subscription_id, org.subscription_started_at) == ("pro", "sub_invente", paye_le)


def test_premier_paiement_sans_ancre_lisible_la_fenetre_part_de_maintenant(client, test_org, poser, db_session):
    _sans_abonnement(db_session)
    avant = datetime.utcnow()
    poser(FauxFournisseur([_abonnement()], session=_session()))
    _verifier_session(client)
    assert avant <= _org(db_session).subscription_started_at <= datetime.utcnow()


def test_reabonnement_les_unites_de_l_ancien_abonnement_ne_comptent_plus(client, abonne, poser, db_session):
    # Abonnement terminé puis nouveau paiement, d'un mois entier : nouvelle période payée, nouveau quota.
    _suivre(db_session)
    _consommer(db_session, 30, quand=datetime.utcnow() - timedelta(hours=2))
    poser(FauxFournisseur([_abonnement(status="canceled")]))
    _webhook(client, "customer.subscription.deleted", {"id": "sub_invente", "customer": "cus_invente"})
    assert _org(db_session).subscription_started_at is None
    paye_le = datetime.utcnow().replace(microsecond=0) - timedelta(minutes=5)
    poser(FauxFournisseur([_abonnement(status="canceled"),
                           _abonnement(id_="sub_neuf", billing_cycle_anchor=_secondes(paye_le))]))
    _webhook(client, "checkout.session.completed", dict(_session(sub="sub_neuf"), id="cs_invente"))
    org = _org(db_session)
    assert (org.plan, org.stripe_subscription_id, org.subscription_started_at) == ("pro", "sub_neuf", paye_le)
    assert _utilise(db_session) == 0 and _refus(db_session) is None


# ── Reprise après un impayé, doublon qui prend le relais : la même période continue ──────────────────────────────

def test_impaye_puis_paye_la_meme_periode_continue(client, abonne, poser, db_session):
    _suivre(db_session)
    _consommer(db_session, 30)
    _evenement(client, poser, status="unpaid")                       # relances épuisées : offre gratuite
    org = _org(db_session)
    assert (org.plan, org.stripe_subscription_id, org.subscription_started_at) == ("free", None, None)
    _evenement(client, poser)                                         # la facture est réglée : même abonnement, même cycle
    org = _org(db_session)
    assert (org.plan, org.stripe_subscription_id, org.subscription_started_at) == ("pro", "sub_invente", DEBUT)
    assert _utilise(db_session) == 30 and _refus(db_session)          # avant : fenêtre neuve à l'heure du règlement


@pytest.mark.parametrize("decalage,ancre_attendue", [
    (timedelta(minutes=3), DEBUT),                                    # payé trois minutes après : la fenêtre reste
    (-timedelta(days=2), DEBUT - timedelta(days=2)),                  # payé deux jours avant : sa période est suivie
], ids=["plus_tard", "plus_tot"])
def test_doublon_qui_prend_le_relais_ne_rend_pas_un_quota_neuf(client, abonne, poser, db_session, decalage,
                                                               ancre_attendue):
    _suivre(db_session)
    _consommer(db_session, 30)
    doublon = _abonnement(id_="sub_doublon", offre="business", billing_cycle_anchor=_secondes(DEBUT + decalage))
    _evenement(client, poser, status="unpaid", autres=[doublon])
    org = _org(db_session)
    assert (org.plan, org.stripe_subscription_id) == ("business", "sub_doublon")
    assert org.subscription_started_at == ancre_attendue
    assert _utilise(db_session) == 30                                 # avant : 0, autre offre = fenêtre neuve


def test_fin_de_l_abonnement_suivi_le_doublon_garde_la_fenetre(client, abonne, poser, db_session):
    _suivre(db_session)
    _consommer(db_session, 30)
    poser(FauxFournisseur([_abonnement(status="canceled"),
                           _abonnement(id_="sub_doublon", offre="essentiel",
                                       billing_cycle_anchor=_secondes(DEBUT + timedelta(minutes=3)))]))
    _webhook(client, "customer.subscription.deleted", {"id": "sub_invente", "customer": "cus_invente"})
    org = _org(db_session)
    assert (org.plan, org.stripe_subscription_id, org.subscription_started_at) == ("essentiel", "sub_doublon", DEBUT)
    assert _utilise(db_session) == 30 and _refus(db_session)


# ── La règle, seule ──────────────────────────────────────────────────────────────────────────────────────────────

T = datetime(2027, 3, 14, 10, 30, 5)


@pytest.mark.parametrize("sub,attendu", [
    ({"billing_cycle_anchor": _secondes(T)}, T),
    ({"billing_cycle_anchor": float(_secondes(T))}, T),
    ({"billing_cycle_anchor": None, "current_period_start": _secondes(T)}, T),
    ({"billing_cycle_anchor": "bientôt", "current_period_start": _secondes(T)}, T),
    ({"items": {"data": [{"current_period_start": _secondes(T)}]}}, T),
    ({"items": {"data": ["pas une ligne", {"current_period_start": _secondes(T)}]}}, T),
    ({"items": {"data": [{"current_period_start": None}, {"current_period_start": _secondes(T)}]}}, T),
    ({"items": "pas une liste", "current_period_start": _secondes(T)}, T),
], ids=["ancre", "ancre_decimale", "ancre_vide", "ancre_illisible", "ligne", "ligne_apres_un_intrus",
        "deuxieme_ligne", "lignes_illisibles"])
def test_ancre_de_l_abonnement_lue(sub, attendu):
    assert quota.ancre_de_l_abonnement(sub) == attendu


@pytest.mark.parametrize("sub", [
    None, "sub_invente", [], {}, {"items": {"data": []}}, {"items": None},
    {"billing_cycle_anchor": True}, {"billing_cycle_anchor": 0}, {"billing_cycle_anchor": -5},
    {"billing_cycle_anchor": "1804329005"}, {"billing_cycle_anchor": float("nan")},
    {"billing_cycle_anchor": float("inf")}, {"billing_cycle_anchor": -float("inf")},
    {"billing_cycle_anchor": 10 ** 18}, {"billing_cycle_anchor": 10 ** 400},
    {"current_period_start": False}, {"items": {"data": [{"current_period_start": "demain"}]}},
])
def test_ancre_de_l_abonnement_illisible(sub):
    assert quota.ancre_de_l_abonnement(sub) is None


def test_ancre_lue_en_utc_quel_que_soit_le_fuseau_du_serveur():
    import os
    import time
    avant = os.environ.get("TZ")
    os.environ["TZ"] = "Pacific/Kiritimati"                           # UTC+14
    time.tzset()
    try:
        assert time.localtime().tm_gmtoff == 14 * 3600                # le fuseau du test est bien pris
        assert quota.ancre_de_l_abonnement({"billing_cycle_anchor": _secondes(T)}) == T
    finally:
        if avant is None:
            del os.environ["TZ"]
        else:
            os.environ["TZ"] = avant
        time.tzset()


def _organisation(ancre):
    return type("Organisation", (), {"subscription_started_at": ancre})()


MAINTENANT = datetime(2027, 3, 20, 12, 0)
ANCRE = datetime(2027, 3, 5, 9, 0)                                    # fenêtre en cours : du 5 mars au 5 avril


@pytest.mark.parametrize("relue,attendue", [
    (ANCRE, ANCRE),                                                   # la même : rien ne bouge
    (datetime(2026, 11, 5, 9, 0), datetime(2026, 11, 5, 9, 0)),       # même jour, même heure, un autre mois : suivie
    (datetime(2027, 4, 5, 9, 0), datetime(2027, 4, 5, 9, 0)),         # la date de fin de la période (arrêt programmé)
    (datetime(2027, 3, 2, 9, 0), datetime(2027, 3, 2, 9, 0)),         # plus tôt dans le mois : suivie
    (datetime(2027, 3, 5, 8, 59, 59), datetime(2027, 3, 5, 8, 59, 59)),
    (datetime(2027, 3, 5, 9, 0, 1), ANCRE),                           # une seconde plus tard : fenêtre plus tardive
    (datetime(2027, 3, 20, 11, 59), ANCRE),                           # remise à « maintenant »
    (datetime(2027, 3, 20, 12, 0), ANCRE),
    (datetime(2027, 3, 12, 0, 0), ANCRE),
    (None, ANCRE),                                                    # illisible
], ids=["meme", "autre_mois", "fin_de_periode", "plus_tot", "une_seconde_plus_tot", "une_seconde_plus_tard",
        "une_minute_avant_maintenant", "maintenant", "milieu_de_periode", "illisible"])
def test_meme_abonnement_l_ancre_ne_fait_jamais_commencer_la_fenetre_plus_tard(relue, attendue):
    org = _organisation(ANCRE)
    sub = {} if relue is None else {"billing_cycle_anchor": _secondes(relue)}
    quota.poser_ancre(org, sub, nouvel_abonnement=False, now=MAINTENANT)
    assert org.subscription_started_at == attendue


def test_meme_abonnement_sans_ancre_posee_celle_du_fournisseur_est_prise():
    org = _organisation(None)
    quota.poser_ancre(org, {"billing_cycle_anchor": _secondes(T)}, nouvel_abonnement=False, now=MAINTENANT)
    assert org.subscription_started_at == T
    org = _organisation(None)
    quota.poser_ancre(org, {}, nouvel_abonnement=False, now=MAINTENANT)
    assert org.subscription_started_at is None


@pytest.mark.parametrize("posee,sub,attendue", [
    (None, {"billing_cycle_anchor": _secondes(T)}, T),
    (ANCRE, {"billing_cycle_anchor": _secondes(MAINTENANT)}, MAINTENANT),    # nouvelle période payée : fenêtre neuve
    (ANCRE, {}, ANCRE),                                                      # illisible : celle déjà posée
    (None, {}, MAINTENANT),                                                  # à défaut, maintenant
], ids=["premiere", "plus_tardive_acceptee", "illisible_garde", "illisible_maintenant"])
def test_nouvel_abonnement_son_ancre_est_prise(posee, sub, attendue):
    org = _organisation(posee)
    quota.poser_ancre(org, sub, nouvel_abonnement=True, now=MAINTENANT)
    assert org.subscription_started_at == attendue


def test_meme_abonnement_aucune_suite_d_ancres_ne_retarde_la_fenetre():
    hasard = random.Random(15)
    for _ in range(300):
        maintenant = datetime(2027, 1, 1) + timedelta(seconds=hasard.randrange(3 * 365 * 86400))
        org = _organisation(maintenant - timedelta(seconds=hasard.randrange(400 * 86400)))
        debut = quota.current_period_start(org.subscription_started_at, maintenant)
        for _ in range(6):
            relue = maintenant + timedelta(seconds=hasard.randrange(-400 * 86400, 400 * 86400))
            quota.poser_ancre(org, {"billing_cycle_anchor": _secondes(relue)}, nouvel_abonnement=False, now=maintenant)
            suivant = quota.current_period_start(org.subscription_started_at, maintenant)
            assert suivant <= debut <= maintenant
            debut = suivant


@pytest.mark.parametrize("maintenant,debut,fin", [
    (datetime(2027, 2, 10), datetime(2027, 1, 31, 9), datetime(2027, 2, 28, 9)),
    (datetime(2027, 3, 10), datetime(2027, 2, 28, 9), datetime(2027, 3, 31, 9)),
    (datetime(2027, 4, 10), datetime(2027, 3, 31, 9), datetime(2027, 4, 30, 9)),
    (datetime(2028, 2, 29, 10), datetime(2028, 2, 29, 9), datetime(2028, 3, 31, 9)),
    (datetime(2028, 1, 31, 8), datetime(2027, 12, 31, 9), datetime(2028, 1, 31, 9)),
], ids=["fevrier", "mars", "avril", "annee_bissextile", "une_heure_avant_l_echeance"])
def test_la_fenetre_suit_la_regle_de_fin_de_mois_du_fournisseur(maintenant, debut, fin):
    # Documentation de Stripe : une ancre au 31 janvier facture le dernier jour des mois plus courts (28 ou 29 février),
    # puis de nouveau le 31 mars, le 30 avril…
    ancre = datetime(2027, 1, 31, 9)
    assert quota.current_period_start(ancre, maintenant) == debut
    assert quota._next_reset(ancre, maintenant) == fin
