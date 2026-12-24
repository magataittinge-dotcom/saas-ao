"""Suppression du compte, côté fournisseurs (audit de sécurité S-03 ; décision D23 du 12/11).

1. Sans abonnement payant vivant (offre gratuite, essai, abonnement déjà terminé) : la suppression est IMMÉDIATE. Avant
   toute suppression, les abonnements encore ouverts mais non payants (paiement initial inachevé…) sont résiliés tout de
   suite chez le fournisseur (`get_billing_provider()`). Tous les abonnements du client, pas seulement celui que
   l'organisation connaît (deux paiements lancés en même temps peuvent en avoir créé deux, S-13).
2. Avec un abonnement payant vivant (`STATUTS_PAYANTS_VIVANTS`) : D23, « l'accès reste ouvert jusqu'à la fin de la
   période payée, puis résiliation, sans remboursement du mois entamé » (CGV 7.1, 7.2). La suppression est PROGRAMMÉE :
   chaque abonnement vivant est mis en arrêt à l'échéance (`at_period_end=True`), la date de fin de la période payée est
   posée sur `organizations.suppression_prevue_le` (migration 0035), rien n'est effacé et l'accès reste ouvert.
   - Au webhook `customer.subscription.deleted` (routers/stripe_billing.py) : si, et seulement si, l'organisation porte
     une demande et qu'aucun abonnement payant vivant ne reste chez le fournisseur, `executer_suppression`. Sans demande
     (impayé, résiliation depuis le portail), rien n'est supprimé : retour à l'offre gratuite.
   - Filet : `executer_suppressions_echues` (tâche quotidienne `tasks.suppression_comptes`) exécute une demande dont la
     date est passée si le webhook n'est jamais arrivé, après la même vérification chez le fournisseur ; si un
     abonnement payant renouvelle de nouveau (relu), il RETIRE la demande (REVUE-2 P0-1).
   - Annulation tant que l'organisation existe (même après la date, si rien n'est encore supprimé) :
     `reprendre_abonnements` (`cancel_at_period_end=False`), un seul abonnement, parmi ceux que la demande a
     elle-même arrêtés (trace dans `audit_logs`, P1-3). Chaque retrait de la demande est écrit au journal
     (`retirer_demande`).
   - Reprise depuis le portail du fournisseur (webhook `customer.subscription.updated` avec `cancel_at_period_end`
     faux) : la demande est retirée, sinon un arrêt d'abonnement des mois plus tard supprimerait le compte.
   - Une annulation l'emporte jusqu'à l'effacement lui-même : la demande est relue sous verrou APRÈS l'échange avec le
     fournisseur (`relire_sous_verrou`), que l'annulation prend aussi (audit de décembre, point 17).
   Un échec du fournisseur lève `ResiliationImpossible` : la route répond 502 et rien ne change (sauf une trace des
   arrêts tentés, `noter_tentative`, lue par un réessai : REVUE-2 P1-1). Une demande déjà posée n'est pas refaite.
3. APRÈS la suppression des données : l'utilisateur est supprimé chez Clerk (API Backend). Un échec est journalisé
   (sans adresse ni identifiant Clerk) et la suppression reste acquise : à sa prochaine connexion, Clerk reconnaîtrait
   encore la personne et `/api/auth/sync` lui recréerait une organisation VIDE (aucune donnée ancienne). L'essai
   gratuit, lui, reste pris pour son entreprise : le registre `essais_consommes` (empreinte du SIREN, audit 2c) survit
   à la suppression du compte, 3 ans. Le montant de sa dépense d'IA des dernières 24 h reste compté dans les plafonds
   communs du jour, sans aucun identifiant (`depenses_ia_anonymes`), puis est effacé (48 h au plus).

À vérifier à la main le jour J, en mode test de Stripe : (a) « Supprimer mon compte » avec un abonnement Pro de test →
l'abonnement porte « annulation le <date> » dans le tableau de bord, le compte reste ouvert ; (b) « Annuler la
suppression » → l'abonnement renouvelle de nouveau ; (c) avancer l'horloge de test (Test clocks) au-delà de l'échéance →
`customer.subscription.deleted` reçu, organisation, fichiers et utilisateur Clerk supprimés ; (d) même avance sans
demande → retour à l'offre gratuite, rien supprimé ; (e) portail Stripe réglé sur « annulation en fin de période ».
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import httpx

logger = logging.getLogger(__name__)

_STATUTS_FINIS = {"canceled", "incomplete_expired"}
# Abonnement payé et en cours (`past_due` : la période en cours reste due, l'accès aussi).
STATUTS_PAYANTS_VIVANTS = {"active", "trialing", "past_due"}
# Fin de période illisible chez le fournisseur : on programme au plus loin d'une période mensuelle (le webhook, lui,
# arrive à la vraie échéance ; le filet ne supprime jamais tant qu'un abonnement payant vit encore).
_REPLI_FIN_DE_PERIODE = timedelta(days=31)


class ResiliationImpossible(Exception):
    """Échec du fournisseur. `tentes` : les abonnements dont l'arrêt à l'échéance a été DEMANDÉ avant l'échec (la
    réponse a pu se perdre alors que l'arrêt est appliqué : REVUE-2 P1-1)."""

    def __init__(self, *args, tentes: list[str] | None = None):
        super().__init__(*args)
        self.tentes = list(tentes or [])


def _fournisseur():
    from services.billing.factory import get_billing_provider
    return get_billing_provider()


def _abonnements_ouverts(fournisseur, org) -> list[dict]:
    """Abonnements non terminés du client chez le fournisseur (+ celui que l'organisation connaît)."""
    sub_id = getattr(org, "stripe_subscription_id", None)
    client_id = getattr(org, "stripe_customer_id", None)
    ouverts: dict[str, dict] = {}
    if client_id:
        for sub in fournisseur.list_subscriptions(client_id) or []:
            if sub.get("id") and sub.get("status") not in _STATUTS_FINIS:
                ouverts[sub["id"]] = sub
    elif sub_id:
        ouverts[sub_id] = {"id": sub_id, "status": "active"}        # sans client connu : on le tient pour vivant
    return [ouverts[k] for k in sorted(ouverts)]


def _abonnements_avant_d_effacer(fournisseur, org) -> list[dict]:
    """Les abonnements ouverts, une fois fermées les pages de paiement qui l'étaient encore : payée après la
    suppression, l'une d'elles prélèverait chaque mois un compte qui n'existe plus."""
    if getattr(org, "stripe_customer_id", None):
        fournisseur.expire_open_checkout_sessions(org.stripe_customer_id)
    return _abonnements_ouverts(fournisseur, org)


def _fin_de_periode(sub: dict) -> datetime | None:
    """`current_period_end` (secondes) de l'abonnement, ou de ses lignes (API Stripe récente) ; UTC naïf."""
    valeurs = [sub.get("current_period_end")]
    lignes = (sub.get("items") or {}).get("data") if isinstance(sub.get("items"), dict) else None
    valeurs += [ligne.get("current_period_end") for ligne in (lignes or []) if isinstance(ligne, dict)]
    secondes = [v for v in valeurs if isinstance(v, (int, float)) and v > 0]
    if not secondes:
        return None
    return datetime.fromtimestamp(max(secondes), tz=timezone.utc).replace(tzinfo=None)


def _fin_des_payants(payants: list[dict]) -> datetime:
    fins = [f for f in (_fin_de_periode(s) for s in payants) if f is not None]
    return max(fins) if fins else datetime.utcnow() + _REPLI_FIN_DE_PERIODE


def apercu_fin_de_periode(org) -> datetime | None:
    """Ce que « Supprimer mon compte » ferait, sans rien changer : la date de fin de la période payée s'il existe un
    abonnement payant vivant, sinon None (suppression immédiate). Lève ResiliationImpossible."""
    if not getattr(org, "stripe_subscription_id", None) and not getattr(org, "stripe_customer_id", None):
        return None
    try:
        payants = [s for s in _abonnements_ouverts(_fournisseur(), org) if s.get("status") in STATUTS_PAYANTS_VIVANTS]
    except Exception as exc:
        logger.error("Suppression du compte : abonnement illisible (org=%s, %s)", org.id, type(exc).__name__)
        raise ResiliationImpossible() from exc
    return _fin_des_payants(payants) if payants else None


def programmer_ou_resilier(org, arretes: list[str] | None = None,
                           deja_tentes: list[str] | None = None) -> datetime | None:
    """Avec un abonnement payant vivant : met en arrêt à l'échéance chaque abonnement ouvert qui renouvelait encore
    (P1-3 : un abonnement que le client avait déjà arrêté n'est pas touché), ajoute leurs identifiants à `arretes`, et
    rend la date de fin de la période payée (la plus tardive) ; sinon résilie tout de suite les abonnements ouverts et
    rend None (suppression immédiate). Ne touche pas à la base. Lève ResiliationImpossible.

    REVUE-2 P1-1 — `deja_tentes` : abonnements qu'une demande précédente, tombée en échec (502), a tenté d'arrêter.
    Relu déjà arrêté chez le fournisseur, un tel abonnement l'a été par cette tentative (réponse perdue) : il est noté
    dans `arretes`, pour que l'annulation le reprenne."""
    if not getattr(org, "stripe_subscription_id", None) and not getattr(org, "stripe_customer_id", None):
        return None
    tentes: list[str] = []
    try:
        fournisseur = _fournisseur()
        ouverts = _abonnements_avant_d_effacer(fournisseur, org)
        payants = [s for s in ouverts if s.get("status") in STATUTS_PAYANTS_VIVANTS]
        if not payants:
            for sub in ouverts:
                fournisseur.cancel_subscription(sub["id"], at_period_end=False)
            return None
        for sub in ouverts:
            if sub.get("cancel_at_period_end") is True:
                if deja_tentes and sub["id"] in deja_tentes and arretes is not None:
                    arretes.append(sub["id"])
                continue
            tentes.append(sub["id"])
            fournisseur.cancel_subscription(sub["id"], at_period_end=True)
            if arretes is not None:
                arretes.append(sub["id"])
        return _fin_des_payants(payants)
    except Exception as exc:
        logger.error("Suppression du compte : abonnement non résilié (org=%s, %s)", org.id, type(exc).__name__)
        raise ResiliationImpossible(tentes=tentes) from exc


# P1-3 — la demande se souvient des abonnements qu'elle a elle-même mis en arrêt : une ligne du journal d'audit
# (`audit_logs`, table existante, append-only), écrite dans la même transaction que `suppression_prevue_le`.
ACTION_DEMANDE = "compte.suppression_programmee"


def noter_demande(db, org, user_id: str | None, arretes: list[str]) -> None:
    """Ajoute à la session (sans valider) la trace de la demande : les abonnements qu'elle a mis en arrêt."""
    from models.audit_log import AuditLog
    db.add(AuditLog(user_id=user_id, organization_id=org.id, action=ACTION_DEMANDE, target_type="organization",
                    target_id=org.id, extra={"abonnements_arretes": list(arretes)}))


ACTION_RETRAIT = "compte.suppression_retiree"


def retirer_demande(db, org, raison: str, user_id: str | None = None) -> None:
    """Retire la demande de suppression (sans valider) et l'écrit au journal d'audit : `raison` = « annulee » (le
    client), « abonnement_repris » (reprise dans le portail), « abonnement_renouvele » (filet quotidien)."""
    from models.audit_log import AuditLog
    org.suppression_prevue_le = None
    db.add(AuditLog(user_id=user_id, organization_id=org.id, action=ACTION_RETRAIT, target_type="organization",
                    target_id=org.id, extra={"raison": raison}))


# REVUE-2 P1-1 — une demande tombée en échec (502) note les abonnements dont elle a DEMANDÉ l'arrêt : la réponse du
# fournisseur a pu se perdre alors que l'arrêt est appliqué. Lue seulement par un réessai dans les 24 heures.
ACTION_TENTATIVE = "compte.suppression_tentee"
_DUREE_TENTATIVE = timedelta(hours=24)


def noter_tentative(db, org, user_id: str | None, tentes: list[str]) -> None:
    """Ajoute à la session (sans valider) la trace d'une demande tombée en échec après avoir demandé des arrêts."""
    from models.audit_log import AuditLog
    db.add(AuditLog(user_id=user_id, organization_id=org.id, action=ACTION_TENTATIVE, target_type="organization",
                    target_id=org.id, extra={"abonnements_tentes": list(tentes)}))


def _traces_de_la_demande_en_cours(db, org) -> list:
    """Les traces (demande, tentative) écrites depuis le dernier retrait de la demande (annulation, reprise, filet)."""
    from models.audit_log import AuditLog
    lignes = (db.query(AuditLog)
              .filter(AuditLog.organization_id == org.id,
                      AuditLog.action.in_((ACTION_DEMANDE, ACTION_TENTATIVE, ACTION_RETRAIT)))
              .order_by(AuditLog.created_at.asc()).all())
    retraits = [i for i, ligne in enumerate(lignes) if ligne.action == ACTION_RETRAIT]
    return lignes[retraits[-1] + 1:] if retraits else lignes


def _ids(ligne, cle: str) -> list[str]:
    ids = (ligne.extra or {}).get(cle)
    return [i for i in ids if isinstance(i, str)] if isinstance(ids, list) else []


def abonnements_arretes_par_la_demande(db, org) -> list[str] | None:
    """Les abonnements que la demande en cours a mis en arrêt ; None si elle n'a laissé aucune trace (demande d'avant
    P1-3). REVUE-2 P1-1 : l'UNION de ses traces, jamais la dernière seule (une trace vide n'efface pas la mémoire)."""
    demandes = [l for l in _traces_de_la_demande_en_cours(db, org) if l.action == ACTION_DEMANDE]
    if not demandes:
        return None
    return list(dict.fromkeys(i for ligne in demandes for i in _ids(ligne, "abonnements_arretes")))


def abonnements_tentes(db, org) -> list[str]:
    """Les abonnements qu'une demande tombée en échec (24 dernières heures, depuis le dernier retrait) a tenté
    d'arrêter."""
    depuis = datetime.utcnow() - _DUREE_TENTATIVE
    return list(dict.fromkeys(i for ligne in _traces_de_la_demande_en_cours(db, org)
                              if ligne.action == ACTION_TENTATIVE and ligne.created_at >= depuis
                              for i in _ids(ligne, "abonnements_tentes")))


def _a_reprendre(fournisseur, org, arretes: list[str] | None) -> dict | None:
    """L'abonnement que « Annuler la suppression » reprendrait : un seul, parmi ceux que la demande a arrêtés et qui
    vivent encore (celui de l'organisation d'abord) ; sans trace de la demande, seulement celui de l'organisation."""
    if arretes is None:
        arretes = [org.stripe_subscription_id] if getattr(org, "stripe_subscription_id", None) else []
    vivants = {s["id"]: s for s in _abonnements_ouverts(fournisseur, org)
               if s.get("status") in STATUTS_PAYANTS_VIVANTS and s["id"] in arretes}
    if not vivants:
        return None
    if org.stripe_subscription_id in vivants:
        return vivants[org.stripe_subscription_id]
    return vivants[sorted(vivants)[0]]


def apercu_reprise(org, arretes: list[str] | None) -> dict:
    """Ce que « Annuler la suppression » ferait, sans rien changer : `{"abonnement_repris", "prochain_prelevement"}`
    (date de fin de la période en cours de l'abonnement repris, ou None). Lève ResiliationImpossible."""
    try:
        sub = _a_reprendre(_fournisseur(), org, arretes)
    except Exception as exc:
        logger.error("Suppression du compte : abonnement illisible (org=%s, %s)", org.id, type(exc).__name__)
        raise ResiliationImpossible() from exc
    return {"abonnement_repris": sub is not None, "prochain_prelevement": _fin_de_periode(sub) if sub else None}


def reprendre_abonnements(org, arretes: list[str] | None = None) -> dict:
    """Annulation de la demande : remet en renouvellement UN abonnement que la demande avait arrêté (P1-3 : jamais un
    abonnement arrêté par le client lui-même, jamais un doublon de plus). Rend le même dict que `apercu_reprise`.
    Lève ResiliationImpossible."""
    try:
        fournisseur = _fournisseur()
        sub = _a_reprendre(fournisseur, org, arretes)
        if sub is not None:
            fournisseur.resume_subscription(sub["id"])
        return {"abonnement_repris": sub is not None, "prochain_prelevement": _fin_de_periode(sub) if sub else None}
    except Exception as exc:
        logger.error("Suppression du compte : abonnement non repris (org=%s, %s)", org.id, type(exc).__name__)
        raise ResiliationImpossible() from exc


def abonnement_payant_vivant(org) -> bool:
    """Un abonnement payant vit-il encore chez le fournisseur ? Lève en cas de panne (l'appelant n'efface rien)."""
    if not getattr(org, "stripe_customer_id", None):
        return False
    return any(s.get("status") in STATUTS_PAYANTS_VIVANTS for s in _abonnements_ouverts(_fournisseur(), org))


def resilier_les_impayes(org) -> bool:
    """Avant une suppression programmée, ou celle d'un compte sans visite (services/comptes_inactifs.py) : résilie les
    abonnements ouverts mais non payants et rend vrai ; si un abonnement payant vit encore, n'en touche aucun et rend
    faux. Lève en cas de panne (l'appelant n'efface rien)."""
    if not getattr(org, "stripe_customer_id", None):
        return True
    fournisseur = _fournisseur()
    ouverts = _abonnements_avant_d_effacer(fournisseur, org)
    if any(s.get("status") in STATUTS_PAYANTS_VIVANTS for s in ouverts):
        return False
    for sub in ouverts:
        fournisseur.cancel_subscription(sub["id"], at_period_end=False)
    return True


def abonnement_repris(org) -> bool:
    """P1-2 — relu chez le fournisseur : un abonnement payant vivant renouvelle-t-il de nouveau (`cancel_at_period_end`
    faux) ? Seul cet état retire une demande de suppression. Panne du fournisseur, ou état illisible : faux (la demande
    reste ; le client peut l'annuler depuis Paramètres)."""
    try:
        ouverts = _abonnements_ouverts(_fournisseur(), org) if getattr(org, "stripe_customer_id", None) else []
    except Exception as exc:
        logger.warning("Reprise d'abonnement non vérifiée (org=%s) : fournisseur injoignable (%s)",
                       org.id, type(exc).__name__)
        return False
    return any(s.get("status") in STATUTS_PAYANTS_VIVANTS and s.get("cancel_at_period_end") is False for s in ouverts)


def executer_suppression(db, org_id: str, racine=None) -> dict:
    """Supprime l'organisation (une transaction), puis ses fichiers, puis ses comptes Clerk. Lève si la base refuse
    (après rollback : rien n'est effacé). Rend le bilan de `suppression_compte.supprimer_organisation`."""
    from models.user import User
    from services import journal_effacements, suppression_compte
    if racine is None:
        from services.file_storage import UPLOADS_ROOT as racine

    clerk_ids = [c for (c,) in db.query(User.clerk_id).filter(User.organization_id == org_id).all() if c]
    try:
        bilan = suppression_compte.supprimer_organisation(db, org_id)
        db.commit()
    except Exception:
        db.rollback()
        raise
    # Hors de la base, dès qu'elle a validé : une restauration ressusciterait ce compte (journal_effacements).
    journal_effacements.inscrire(journal_effacements.COMPTE_SUPPRIME, org_id)
    # Purge des fichiers disque (après le commit) : plus aucune donnée personnelle résiduelle sur le serveur.
    suppression_compte.purger_fichiers(racine, org_id, bilan["project_ids"], bilan["fichiers"])
    # Puis les comptes Clerk : un échec est journalisé, la suppression des données reste acquise.
    supprimer_utilisateurs_clerk(clerk_ids)
    logger.info("RGPD: compte supprimé — org=%s, projets=%d, tables=%d",
                org_id, len(bilan["project_ids"]), len(bilan["tables"]))
    return bilan


def relire_sous_verrou(db, org_id: str):
    """L'organisation telle qu'elle est maintenant, sous un verrou gardé jusqu'au commit ; None si elle n'existe plus.
    À prendre APRÈS l'échange avec le fournisseur : pendant qu'il répondait, le client a pu annuler sa demande, ou le
    webhook et la tâche quotidienne se croiser."""
    from models.organization import Organization
    return db.get(Organization, org_id, populate_existing=True, with_for_update=True)


def supprimer_si_demande(db, org) -> bool:
    """Fin d'abonnement (webhook ou filet) : supprime l'organisation si elle porte une demande et qu'aucun abonnement
    payant ne vit encore chez le fournisseur ; vrai si elle n'existe plus. Panne du fournisseur : rien n'est effacé (le
    filet réessaiera)."""
    if org is None or org.suppression_prevue_le is None:
        return False
    org_id = org.id
    try:
        if not resilier_les_impayes(org):
            return False
    except Exception as exc:
        logger.warning("Suppression programmée reportée (org=%s) : fournisseur injoignable (%s)",
                       org_id, type(exc).__name__)
        return False
    actuelle = relire_sous_verrou(db, org_id)
    if actuelle is not None and actuelle.suppression_prevue_le is not None:
        executer_suppression(db, org_id)
        return True
    db.rollback()
    return actuelle is None


def _purger_depenses_anonymes(db) -> None:
    """Passage quotidien : efface les dépenses d'IA anonymes des comptes supprimés qui ne comptent plus (plus de
    24 h, `budget_ia.purger_depenses_anonymes`). Un échec est journalisé, le filet des suppressions continue."""
    from services import budget_ia
    try:
        budget_ia.purger_depenses_anonymes(db)
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Dépenses d'IA anonymes des comptes supprimés non effacées ; nouvel essai demain")


def executer_suppressions_echues(db, maintenant: datetime | None = None) -> int:
    """Filet quotidien : exécute les demandes dont la date est passée ; rend le nombre de comptes supprimés.

    REVUE-2 P0-1 — une demande échue dont un abonnement payant renouvelle de nouveau (`abonnement_repris`, relu chez
    le fournisseur : reprise dans le portail dont l'événement s'est perdu pendant une panne) est RETIRÉE, avec sa ligne
    au journal d'audit : sinon elle restait posée, et la fin de cet abonnement, des mois plus tard, effaçait tout."""
    from models.organization import Organization
    from services import journal_effacements

    _purger_depenses_anonymes(db)
    maintenant = maintenant or datetime.utcnow()
    echues = [oid for (oid,) in db.query(Organization.id).filter(
        Organization.suppression_prevue_le.isnot(None), Organization.suppression_prevue_le <= maintenant).all()]
    faites = 0
    for org_id in echues:
        org = db.get(Organization, org_id)
        try:
            if abonnement_repris(org):
                retirer_demande(db, org, "abonnement_renouvele")
                db.commit()
                journal_effacements.inscrire(journal_effacements.COMPTE_DEMANDE_RETIREE, org_id)
                logger.info("Suppression programmée retirée : l'abonnement renouvelle (org=%s)", org_id)
                continue
            faites += supprimer_si_demande(db, org)
        except Exception:
            logger.exception("Suppression programmée impossible (org=%s) ; nouvel essai demain", org_id)
    return faites


def supprimer_utilisateurs_clerk(clerk_ids: list[str]) -> int:
    """Supprime les utilisateurs chez Clerk ; rend le nombre de suppressions refusées (journalisées, jamais levées)."""
    from config import get_settings
    cle = get_settings().CLERK_SECRET_KEY
    echecs = 0
    for clerk_id in clerk_ids:
        if not clerk_id:
            continue
        try:
            r = httpx.delete(f"https://api.clerk.com/v1/users/{clerk_id}",
                             headers={"Authorization": f"Bearer {cle}"}, timeout=10.0)
            if r.status_code not in (200, 404):      # 404 : déjà supprimé chez Clerk
                raise RuntimeError(f"statut {r.status_code}")
        except Exception as exc:
            echecs += 1
            logger.error("Suppression du compte : utilisateur Clerk non supprimé (%s) ; il retrouvera une "
                         "organisation vide à sa prochaine connexion", type(exc).__name__)
    return echecs
