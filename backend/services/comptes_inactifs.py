"""Comptes que personne n'a ouverts depuis 24 mois : deux messages, puis la suppression (politique de
confidentialité, § 4).

Son abonnement terminé, un client garde son compte : il relit, exporte ou supprime ses données quand il veut.
Abandonné, ce compte garderait pour toujours des CV, des pièces et des dossiers. Deux ans sans activité, avec un
avertissement avant, est la durée que la CNIL juge proportionnée.

- 30 jours avant l'échéance, un premier message annonce la date ; 7 jours avant, un dernier rappel ; à la date, la même
  suppression que le bouton « Supprimer mon compte » (``resiliation_compte.executer_suppression``). Ouvrir l'appli une
  fois remet tout à zéro.
- Jamais concernés : un compte sur une offre payante, une suppression déjà programmée par le client.
- Jamais sur la seule foi de notre base. Avant chaque étape, Clerk dit quand ces personnes ont été vues pour la dernière
  fois (une base restaurée a oublié les visites faites depuis sa sauvegarde), et le fournisseur de paiement si un
  abonnement vit encore. L'un d'eux ne répond pas : le compte attend le lendemain.
- Jamais sans les deux messages partis, ni avant la date annoncée.

Même interrupteur que les AO supprimés (``SYNORIX_PURGE_AO_ACTIVE``, services/purge_ao.py) : en simulation, rien n'est
envoyé ni supprimé. Le journal et le message à l'exploitant ne portent que des identifiants techniques.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import or_, update
from sqlalchemy.orm import Session

from config import get_settings
from models.organization import Organization
from models.user import User
from services import notifications, purge_ao, resiliation_compte
from services.heure_paris import jour_a_paris
from services.journaux import motif
from services.raison_sociale import raison_sociale_de

logger = logging.getLogger(__name__)

SANS_VISITE = timedelta(days=730)
PREAVIS = timedelta(days=30)       # du premier message à la suppression
RAPPEL = timedelta(days=7)         # du dernier message à la suppression
PAR_PASSAGE = 50                   # une erreur de notre part n'écrirait pas à tous les clients le même jour

PREVENIR, RAPPELER, SUPPRIMER = "premier message", "dernier rappel", "suppression"

_COLONNES = (Organization.id, Organization.derniere_visite_le, Organization.inactivite_prevenue_le,
             Organization.inactivite_rappelee_le, Organization.stripe_customer_id, Organization.stripe_subscription_id)
_CONCERNES = (Organization.plan == "free", Organization.suppression_prevue_le.is_(None))


@dataclass
class Bilan:
    active: bool
    prevenus: list[str] = field(default_factory=list)
    rappeles: list[str] = field(default_factory=list)
    supprimes: list[str] = field(default_factory=list)
    revenus: list[str] = field(default_factory=list)         # vus par Clerk, ou revenus pendant le passage
    a_regarder: list[str] = field(default_factory=list)
    erreurs: list[str] = field(default_factory=list)
    en_attente: int = 0         # au-delà de PAR_PASSAGE ; en simulation, tous ceux dont une étape est due

    def en_dict(self) -> dict:
        return {etat: len(v) if isinstance(v, list) else v for etat, v in self.__dict__.items()}


# ── La visite ────────────────────────────────────────────────────────────────

def _poser_la_visite(db: Session, org_id: str, quand: datetime) -> None:
    """Remet le compte à zéro à cette date ; une visite plus récente, notée entre-temps, reste."""
    db.execute(update(Organization).where(Organization.id == org_id, or_(
        Organization.derniere_visite_le.is_(None), Organization.derniere_visite_le < quand)).values(
        derniere_visite_le=quand, inactivite_prevenue_le=None, inactivite_rappelee_le=None))
    db.commit()


def noter_la_visite(db: Session, org: Organization) -> None:
    """À l'ouverture de l'appli : une écriture par entreprise et par jour au plus. Un échec est écrit au journal, le
    visiteur n'en voit rien."""
    org_id, maintenant = org.id, datetime.utcnow()
    if org.derniere_visite_le is not None and maintenant - org.derniere_visite_le < timedelta(days=1):
        return
    try:
        _poser_la_visite(db, org_id, maintenant)
    except Exception as exc:
        db.rollback()
        logger.error("Visite non notée (org=%s, %s)", org_id, motif(exc))


def _vus_par_clerk(clerk_ids: list[str]) -> datetime | None:
    """La dernière fois que Clerk a vu l'une de ces personnes (UTC, naïve) ; None s'il n'en garde pas trace. Lève s'il
    ne répond pas, ou pas dans la forme attendue."""
    entetes = {"Authorization": f"Bearer {get_settings().CLERK_SECRET_KEY}"}
    instants = []
    for clerk_id in clerk_ids:
        r = httpx.get(f"https://api.clerk.com/v1/users/{clerk_id}", headers=entetes, timeout=10.0)
        if r.status_code == 404:                     # compte supprimé chez Clerk
            continue
        r.raise_for_status()
        personne = r.json()
        dates = [personne[cle] for cle in ("last_sign_in_at", "last_active_at") if cle in personne]
        if not dates:
            raise ValueError("réponse de Clerk sans date de connexion")
        instants += [d for d in dates if d is not None]
    if not instants:
        return None
    dernier = max(instants)          # millisecondes ; lu en secondes si c'en est : jamais une visite prise pour 1970
    return datetime.fromtimestamp(dernier / 1000 if dernier > 1e11 else dernier, tz=timezone.utc).replace(tzinfo=None)


# ── L'échéance ───────────────────────────────────────────────────────────────

def _echeance(compte, prevenu_le: datetime, rappele_le: datetime | None = None) -> datetime:
    """La date annoncée : 24 mois après la dernière visite, et jamais moins de 30 jours après le premier message ni de
    7 jours après le dernier."""
    dates = [compte.derniere_visite_le + SANS_VISITE, prevenu_le + PREAVIS]
    if rappele_le is not None:
        dates.append(rappele_le + RAPPEL)
    return max(dates)


def etape(compte, maintenant: datetime) -> str | None:
    """Ce que le compte attend aujourd'hui : un message, sa suppression, ou rien (None)."""
    prevenu_le, rappele_le = compte.inactivite_prevenue_le, compte.inactivite_rappelee_le
    if prevenu_le is None:
        return PREVENIR if maintenant >= compte.derniere_visite_le + SANS_VISITE - PREAVIS else None
    if rappele_le is None:
        return RAPPELER if maintenant >= _echeance(compte, prevenu_le) - RAPPEL else None
    return SUPPRIMER if maintenant >= _echeance(compte, prevenu_le, rappele_le) else None


def _message(entreprise: str, vu_le: datetime, supprime_le: datetime, rappel: bool) -> tuple[str, str]:
    jour = jour_a_paris(supprime_le).strftime("%d/%m/%Y")
    sujet = f"votre compte Synorix sera supprimé le {jour}"
    constat = f"Chez {entreprise}, personne n’a ouvert Synorix" if entreprise else "Personne n’a ouvert ce compte Synorix"
    return ("Dernier rappel : " + sujet if rappel else sujet[0].upper() + sujet[1:]), "\n\n".join((
        "Bonjour,",
        f"{constat} depuis le {jour_a_paris(vu_le):%d/%m/%Y}. Un compte sans visite pendant deux ans est supprimé, avec "
        "tout ce qu’il contient : coffre-fort, appels d’offres, mémoires, équipe et références.",
        f"Pour le garder, connectez-vous une fois avant le {jour} : {get_settings().FRONTEND_URL.rstrip('/')}",
        "Pour prendre une copie de vos données : Paramètres, Compte, « Exporter mes données ».",
        "Si vous n’en avez plus besoin, vous n’avez rien à faire."))


# ── Le passage quotidien ─────────────────────────────────────────────────────

def _traiter(db: Session, compte, due: str, maintenant: datetime) -> str:
    """Joue l'étape due ; rend la liste du bilan où ranger le compte. Lève si un service ne répond pas. La connexion à
    la base est rendue avant chaque appel au réseau."""
    personnes = db.query(User.clerk_id, User.email).filter(User.organization_id == compte.id).all()
    entreprise = raison_sociale_de(db.get(Organization, compte.id), db)
    db.rollback()
    vu_le = _vus_par_clerk([p.clerk_id for p in personnes if p.clerk_id])
    if vu_le is not None and vu_le > compte.derniere_visite_le:      # souvent la fin de la séance notée à l'ouverture :
        _poser_la_visite(db, compte.id, vu_le)                       # un jour de plus, puis les deux dates sont égales
        return "revenus"
    if due == SUPPRIMER:
        return _supprimer(db, compte, maintenant)
    if not personnes or resiliation_compte.abonnement_payant_vivant(compte):
        return "a_regarder"
    rappel = due == RAPPELER
    supprime_le = _echeance(compte, compte.inactivite_prevenue_le, maintenant) if rappel else _echeance(compte, maintenant)
    notifications._send_email([p.email for p in personnes],
                              *_message(entreprise, compte.derniere_visite_le, supprime_le, rappel))
    parti = Organization.inactivite_rappelee_le if rappel else Organization.inactivite_prevenue_le
    # Revenu pendant l'envoi : sa visite a changé la date, le message ne compte plus.
    db.execute(update(Organization).where(Organization.id == compte.id, Organization.derniere_visite_le
                                          == compte.derniere_visite_le).values({parti: maintenant}))
    db.commit()
    return "rappeles" if rappel else "prevenus"


def _supprimer(db: Session, compte, maintenant: datetime) -> str:
    if not resiliation_compte.resilier_les_impayes(compte):
        return "a_regarder"
    # Revenu pendant ces appels ? Relu sous un verrou gardé jusqu'à la suppression.
    actuel = db.query(*_COLONNES).filter(Organization.id == compte.id, *_CONCERNES).with_for_update().first()
    if actuel is None or etape(actuel, maintenant) != SUPPRIMER:
        db.rollback()
        return "revenus"
    resiliation_compte.executer_suppression(db, compte.id)
    return "supprimes"


def passer(db: Session, *, maintenant: datetime | None = None, active: bool | None = None) -> Bilan:
    """Le passage quotidien. Un compte en échec est noté au bilan et repris demain ; les suivants continuent."""
    maintenant = maintenant or datetime.utcnow()
    bilan = Bilan(active=purge_ao.purge_active() if active is None else active)
    comptes = db.query(*_COLONNES).filter(
        *_CONCERNES, Organization.derniere_visite_le <= maintenant - SANS_VISITE + PREAVIS).order_by(
        Organization.derniere_visite_le, Organization.id).all()
    db.rollback()
    dus = [(compte, due) for compte in comptes if (due := etape(compte, maintenant))]
    du_jour = dus[:PAR_PASSAGE] if bilan.active else []
    bilan.en_attente = len(dus) - len(du_jour)
    for compte, due in du_jour:
        try:
            getattr(bilan, _traiter(db, compte, due, maintenant)).append(compte.id)
        except Exception as exc:
            db.rollback()
            bilan.erreurs.append(compte.id)
            logger.warning("Compte sans visite, %s remis à demain (org=%s, %s)", due, compte.id, motif(exc))
    logger.info("Comptes sans visite (%s) : %s", "purge réelle" if bilan.active else "SIMULATION",
                ", ".join(f"{etat} {n}" for etat, n in bilan.en_dict().items() if etat != "active"))
    return bilan


def signaler_a_l_exploitant(bilan: Bilan, maintenant: datetime | None = None) -> bool:
    """Un message, en identifiants techniques seulement, à chaque passage qui a prévenu, supprimé ou buté sur un compte ;
    en simulation, le lundi, tant que des comptes attendent. Rend True s'il est parti."""
    from services import alertes_exploitant

    maintenant = maintenant or datetime.utcnow()
    rubriques = [(titre, comptes) for titre, comptes in (
        ("Prévenus, suppression dans 30 jours sans visite", bilan.prevenus),
        ("Dernier rappel, suppression dans 7 jours sans visite", bilan.rappeles),
        ("Supprimés", bilan.supprimes),
        ("En échec, repris demain (motif au journal du worker, ligne « Compte sans visite »)", bilan.erreurs),
        ("À regarder : un abonnement payant vit encore alors que le compte est sur l’offre gratuite, ou personne n’y est "
         "rattaché", bilan.a_regarder)) if comptes]
    if rubriques:
        sujet = f"Synorix, comptes sans visite : passage du {maintenant.strftime('%d/%m/%Y')}"
        corps = [f"- {titre} ({len(comptes)}) : {', '.join(comptes)}" for titre, comptes in rubriques]
        if bilan.en_attente:
            corps.append(f"- Remis à demain ({bilan.en_attente}) : {PAR_PASSAGE} comptes au plus par passage.")
    elif not bilan.active and bilan.en_attente and maintenant.weekday() == 0:
        sujet = f"Synorix, comptes sans visite : {bilan.en_attente} en attente, la purge est en simulation"
        corps = ["Personne n’a ouvert ces comptes depuis bientôt 24 mois. La politique de confidentialité annonce leur "
                 "suppression, après deux messages : en simulation, rien n’est envoyé ni supprimé.",
                 "Pour l’appliquer, avec la purge des AO supprimés : SYNORIX_PURGE_AO_ACTIVE=1 (docs/DEPLOYMENT.md, § 6)."]
    else:
        return False
    if alertes_exploitant.envoyer(sujet, "\n".join(corps)):
        return True
    logger.warning("%s ; message à l'exploitant non parti (ALERTES_EMAIL et SMTP_* à poser)", sujet)
    return False
