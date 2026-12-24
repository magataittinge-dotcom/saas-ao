"""
Quotas mensuels (C1) — compteurs + enforcement.

Unité produit : 1 analyse = son coût calculé en unités pour l'ensemble du lancement
(services/borne_analyse.py, décompté par `consume_n`) ; 1 mémoire (par lot généré) = 1 unité.

Limites par offre (grille du 2026-10-22, quotas revus le 2026-11-11 : plus
aucune offre illimitée — mêmes chiffres que frontend/src/lib/offres.ts,
vérifiés par frontend/tests/offres.test.tsx et tests/test_quota.py) :
  • free      : 1 AO d'essai offert à la création — 1 analyse + 1 mémoire, À VIE
                (pas de fenêtre mensuelle : l'essai ne se recharge pas).
  • essentiel : 5 analyses + 5 mémoires par mois.
  • pro       : 30 analyses + 30 mémoires par mois.
  • business  : 70 analyses + 70 mémoires par mois.
    (fenêtre mensuelle ancrée sur le cycle de facturation de l'abonnement,
    relu chez le fournisseur : `poser_ancre` ; un changement d'offre ne
    l'ouvre jamais à neuf ; dépassement → blocage doux 402 + invitation à
    changer d'offre ; Business, offre la plus haute, dit la date de remise
    à zéro et que le plafond se relève sur demande.)

Le décompte s'appuie sur le journal QuotaConsumption : compter = filtrer la
fenêtre courante ; le « reset mensuel » n'est donc jamais un job à exécuter.
"""
import calendar
from datetime import datetime, timezone
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from models.organization import Organization
from models.quota_consumption import QuotaConsumption
from services.heure_paris import jour_a_paris


def advisory_org_lock(db: Session, org_id: str) -> None:
    """Sérialise `check_quota` + `consume` pour une org (anti-TOCTOU R3) :
    deux requêtes concurrentes ne peuvent plus compter toutes deux 29/30
    puis consommer 31/30.

    Verrou consultatif transactionnel Postgres — relâché automatiquement au
    commit/rollback. No-op sur SQLite (connexion unique via StaticPool =
    déjà sérialisé) et sur tout autre backend."""
    bind = db.get_bind()
    if bind.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"),
                   {"k": f"quota:{org_id}"})

# Toujours un nombre (aucune offre illimitée) ; monthly False = décompte à vie (essai free)
PLAN_LIMITS: dict = {
    "free": {"analysis": 1, "memoire": 1, "monthly": False},
    "essentiel": {"analysis": 5, "memoire": 5, "monthly": True},
    "pro": {"analysis": 30, "memoire": 30, "monthly": True},
    "business": {"analysis": 70, "memoire": 70, "monthly": True},
}

_NOMS_OFFRES = {"essentiel": "Essentiel", "pro": "Pro", "business": "Business"}


def _quota_offre(plan: str) -> str:
    limits = PLAN_LIMITS[plan]
    return f"{limits['analysis']} analyses + {limits['memoire']} mémoires/mois"


def upgrade_invitation(plan: str) -> str:
    """Invitation à changer d'offre quand le quota est atteint (402). Les
    chiffres viennent de PLAN_LIMITS : le message dit ce qui est appliqué."""
    if plan in ("essentiel", "pro"):
        superieures = ["pro", "business"] if plan == "essentiel" else ["business"]
        offres = " ou ".join(f"{_NOMS_OFFRES[o]} ({_quota_offre(o)})" for o in superieures)
        return f"Passez à l'offre {offres}"
    offres = ", ".join(f"{_NOMS_OFFRES[o]} ({_quota_offre(o)})" for o in ("essentiel", "pro"))
    return f"Choisissez une offre pour continuer : {offres} ou Business ({_quota_offre('business')})."

# Business au quota : pas d'offre supérieure à proposer (décision du 2026-11-11).
MSG_BUSINESS_RELEVE = "Il peut être relevé sur demande."


def suite_quota_atteint(plan: str, reset_date: Optional[str] = None) -> str:
    """La phrase qui suit « quota atteint » pour une offre payante : changer
    d'offre ou attendre la remise à zéro ; Business (offre la plus haute) :
    la date de remise à zéro, et le plafond se relève sur demande."""
    quand = f" le {reset_date}" if reset_date else ""
    if plan == "business":
        return f"Le quota se remet à zéro{quand}. {MSG_BUSINESS_RELEVE}"
    return f"{upgrade_invitation(plan)} ou attendez le renouvellement de votre période{quand}."


_KIND_LABELS = {"analysis": "analyses", "memoire": "mémoires"}


def current_period_start(anchor: datetime, now: Optional[datetime] = None) -> datetime:
    """Début de la fenêtre mensuelle courante, ancrée sur `anchor`.

    La fenêtre démarre chaque mois au jour/heure anniversaire de l'ancre ;
    un jour d'ancrage inexistant (ex. 31 en février) est ramené au dernier
    jour du mois."""
    now = now or datetime.utcnow()

    def _anniversary(year: int, month: int) -> datetime:
        day = min(anchor.day, calendar.monthrange(year, month)[1])
        return anchor.replace(year=year, month=month, day=day)

    candidate = _anniversary(now.year, now.month)
    if candidate > now:
        year, month = (now.year - 1, 12) if now.month == 1 else (now.year, now.month - 1)
        candidate = _anniversary(year, month)
    return candidate


def _next_reset(anchor: datetime, now: Optional[datetime] = None) -> datetime:
    now = now or datetime.utcnow()
    start = current_period_start(anchor, now)
    year, month = (start.year + 1, 1) if start.month == 12 else (start.year, start.month + 1)
    day = min(anchor.day, calendar.monthrange(year, month)[1])
    return anchor.replace(year=year, month=month, day=day)


def _instant(valeur) -> Optional[datetime]:
    """Une heure Unix du fournisseur (secondes) en UTC naïf, comme `created_at` des consommations ; None sinon."""
    if isinstance(valeur, bool) or not isinstance(valeur, (int, float)) or valeur <= 0:
        return None
    try:
        return datetime.fromtimestamp(valeur, tz=timezone.utc).replace(tzinfo=None)
    except (OverflowError, OSError, ValueError):                      # infini, « pas un nombre », année hors du calendrier
        return None


def ancre_de_l_abonnement(sub) -> Optional[datetime]:
    """L'ancre du cycle de facturation d'un abonnement relu chez le fournisseur : le jour du mois et l'heure où
    commence chaque période payée (`billing_cycle_anchor`). Un changement d'offre entre deux prix mensuels ne la
    déplace pas. À défaut, le début de la période en cours (`current_period_start`, sur l'abonnement ou, API récente,
    sur ses lignes). None si rien n'est lisible."""
    if not isinstance(sub, dict):
        return None
    lignes = (sub.get("items") or {}).get("data") if isinstance(sub.get("items"), dict) else None
    candidats = [sub.get("billing_cycle_anchor"), sub.get("current_period_start")]
    candidats += [ligne.get("current_period_start") for ligne in (lignes or []) if isinstance(ligne, dict)]
    return next((instant for instant in map(_instant, candidats) if instant is not None), None)


def poser_ancre(org: Organization, sub, *, nouvel_abonnement: bool, now: Optional[datetime] = None) -> None:
    """Pose l'ancre de la fenêtre mensuelle des quotas d'après l'abonnement relu chez le fournisseur (audit de
    décembre, point 1.5 : l'ancre posée à l'heure de chaque changement d'offre rendait un quota neuf à chaque
    changement, Pro 30 → Business 70 → Pro 30…).

    - `nouvel_abonnement` (l'organisation n'en suivait aucun : un paiement ouvre ou rouvre l'offre) : l'ancre de cet
      abonnement ; illisible : celle déjà posée, à défaut maintenant.
    - sinon (l'abonnement suivi change d'offre, se renouvelle, s'arrête à l'échéance ; un doublon prend le relais) :
      l'ancre relue, sauf si elle ferait commencer la fenêtre en cours plus tard, ce qui rendrait des unités sans
      nouvelle période payée ; illisible : rien ne change.

    L'appelant valide la transaction."""
    now = now or datetime.utcnow()
    ancre = ancre_de_l_abonnement(sub)
    actuelle = org.subscription_started_at
    if nouvel_abonnement:
        org.subscription_started_at = ancre or actuelle or now
    elif ancre is not None and (actuelle is None
                                or current_period_start(ancre, now) <= current_period_start(actuelle, now)):
        org.subscription_started_at = ancre


def _plan_limits(org: Organization) -> dict:
    limits = PLAN_LIMITS.get(org.plan or "free", PLAN_LIMITS["free"])
    # 1 SIRET = 1 essai gratuit (C2) : essai non accordé → free à zéro unité.
    if (org.plan or "free") == "free" and getattr(org, "trial_granted", True) is False:
        return {**limits, "analysis": 0, "memoire": 0}
    return limits


def _quota_anchor(org: Organization) -> datetime:
    return org.subscription_started_at or org.created_at or datetime.utcnow()


def _used(db: Session, org: Organization, kind: str, now: Optional[datetime] = None) -> int:
    limits = _plan_limits(org)
    q = db.query(QuotaConsumption).filter(
        QuotaConsumption.organization_id == org.id,
        QuotaConsumption.kind == kind,
    )
    if limits["monthly"]:
        q = q.filter(QuotaConsumption.created_at >= current_period_start(_quota_anchor(org), now))
    return q.count()


def get_quota_status(db: Session, org: Organization, now: Optional[datetime] = None) -> dict:
    """Statut des deux compteurs pour l'org — consommé par GET /billing/quota."""
    limits = _plan_limits(org)
    anchor = _quota_anchor(org)
    return {
        "plan": org.plan or "free",
        "period_start": current_period_start(anchor, now).isoformat() if limits["monthly"] else None,
        "period_end": _next_reset(anchor, now).isoformat() if limits["monthly"] else None,
        "analyses": {"used": _used(db, org, "analysis", now), "limit": limits["analysis"]},
        "memoires": {"used": _used(db, org, "memoire", now), "limit": limits["memoire"]},
    }


def check_quota(db: Session, org: Organization, kind: str, en_cours: int = 0) -> None:
    """Blocage doux : 402 avec message d'upgrade explicite si le quota est
    atteint (toutes offres : aucune n'est illimitée depuis le 2026-11-11).
    `en_cours` : travaux lancés dont l'unité n'est pas encore décomptée
    (mémoires en cours, S-04)."""
    limits = _plan_limits(org)
    limit = limits[kind]
    used = _used(db, org, kind) + max(0, en_cours)
    # Audit 2c — l'essai déjà utilisé par une autre organisation de la même entreprise (même SIREN), y compris un
    # compte supprimé depuis : registre par empreinte, services/registre_essais.py.
    if (org.plan or "free") == "free" and used < limit:
        from services import registre_essais
        if registre_essais.essai_deja_pris(db, org):
            raise HTTPException(status_code=402, detail=registre_essais.MSG_ESSAI_DEJA_PRIS)
    if used < limit:
        return

    plan = org.plan or "free"
    if plan == "free":
        if getattr(org, "trial_granted", True) is False:
            detail = "L'essai gratuit a déjà été utilisé pour ce SIRET. " + upgrade_invitation("free")
        else:
            detail = "Votre AO d'essai gratuit est utilisé. " + upgrade_invitation("free")
    else:
        reset_date = jour_a_paris(_next_reset(_quota_anchor(org))).strftime("%d/%m/%Y")
        # min : une organisation déjà au-delà du quota (Pro 40 → 30, 2026-11-11) lit « 30/30 », jamais « 35/30 ».
        detail = (
            f"Quota mensuel atteint ({min(used, limit)}/{limit} {_KIND_LABELS[kind]}). "
            f"{suite_quota_atteint(plan, reset_date)}"
        )
    raise HTTPException(status_code=402, detail=detail)


def consume(
    db: Session,
    org: Organization,
    kind: str,
    project_id: Optional[str] = None,
    lot: Optional[str] = None,
) -> QuotaConsumption:
    """Décompte 1 unité (l'appelant committe avec sa transaction)."""
    row = QuotaConsumption(
        organization_id=org.id, kind=kind, project_id=project_id, lot=lot,
    )
    db.add(row)
    return row


def consume_n(
    db: Session,
    org: Organization,
    kind: str,
    n: int,
    project_id: Optional[str] = None,
    lot: Optional[str] = None,
) -> list[QuotaConsumption]:
    """Décompte n unités d'un coup (analyse : coût calculé du lancement, services/borne_analyse.py). Toutes ou
    aucune : les lignes sont ajoutées à la transaction de l'appelant, qui committe (ou annule) l'ensemble, après
    le recontrôle du solde sous `advisory_org_lock`. Ids attribués au retour (refund exact par id, R4)."""
    rows = [consume(db, org, kind, project_id=project_id, lot=lot) for _ in range(max(0, n))]
    db.flush()
    return rows


def refund(
    db: Session,
    org: Organization,
    kind: str,
    project_id: Optional[str] = None,
    lot: Optional[str] = None,
) -> int:
    """Rembourse 1 unité après un échec TECHNIQUE (panne API/5xx/crédit
    épuisé) : supprime la consommation la plus récente correspondante — la
    relance ne re-paie donc pas. Jamais appelé pour un DCE vide/illisible
    (l'IA a tourné : l'unité reste due). Retourne 1 si remboursé, 0 sinon
    (idempotent : rien à rembourser → no-op)."""
    q = db.query(QuotaConsumption).filter(
        QuotaConsumption.organization_id == org.id,
        QuotaConsumption.kind == kind,
    )
    if project_id is not None:
        q = q.filter(QuotaConsumption.project_id == project_id)
    if lot is not None:
        q = q.filter(QuotaConsumption.lot == lot)
    row = q.order_by(QuotaConsumption.created_at.desc()).first()
    if row is None:
        return 0
    db.delete(row)
    return 1


def refund_ids(db: Session, consumption_ids) -> int:
    """Rembourse EXACTEMENT les unités décomptées par un run donné, par id
    (R4). Contrairement à `refund` (« la plus récente »), ne peut jamais
    supprimer la consommation d'un AUTRE run : seul l'id passé est effacé.
    Idempotent (un id déjà supprimé n'est pas re-compté). Retourne le nombre
    de lignes réellement supprimées ; l'appelant committe."""
    ids = [i for i in (consumption_ids or []) if i]
    if not ids:
        return 0
    org_ids = [o for (o,) in db.query(QuotaConsumption.organization_id).filter(QuotaConsumption.id.in_(ids)).distinct()]
    n = (
        db.query(QuotaConsumption)
        .filter(QuotaConsumption.id.in_(ids))
        .delete(synchronize_session=False)
    )
    # Audit 2c — toutes les unités d'un compte gratuit rendues : l'essai n'est pas brûlé pour son entreprise.
    from services import registre_essais
    registre_essais.liberer_si_rendu(db, org_ids)
    return n


# S-05 (audit de sécurité) — « 1 SIRET vérifié = 1 essai », réglé par ESSAI_EXIGE_SIRET. Allumée PAR DÉFAUT depuis la
# tranche 2a de l'audit de décembre (point 13, critique : sans elle, un nouvel e-mail = un nouvel AO offert). Une
# organisation en offre gratuite sans SIRET vérifié par Sirene ne consomme pas l'AO offert (402 avant tout appel au
# modèle). Seule une valeur explicite (0, false, non, no, off) l'éteint ; vide ou inconnue = allumée.
MSG_ESSAI_SIRET = ("Pour utiliser votre AO offert, renseignez le SIRET de votre entreprise dans Mon entreprise. "
                   "Il sera vérifié automatiquement, puis vous pourrez lancer l'analyse.")


def essai_exige_siret() -> bool:
    import os
    return os.environ.get("ESSAI_EXIGE_SIRET", "1").strip().lower() not in ("0", "false", "non", "no", "off")


def exiger_siret_pour_essai(org: Organization) -> None:
    if not essai_exige_siret():
        return
    if (org.plan or "free") == "free" and not getattr(org, "siret_verified", False):
        raise HTTPException(status_code=402, detail=MSG_ESSAI_SIRET)
