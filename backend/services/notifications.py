"""
Notifications sobres (C23) — in-app + email.

  • notify() : émission avec dedup_key (idempotence) ; l'appelant committe. L'e-mail demandé n'est que mis en file, dans
    la même transaction : il part après elle, une seule fois, du worker (services/file_emails.py).
  • emettre() : la même, qui n'échoue jamais. Prévenir ne vaut pas de perdre ce que l'appelant enregistre avec elle.
  • Email via SMTP configuré en env vars (SMTP_HOST/PORT/USER/PASSWORD/FROM). SMTP absent → in-app seul + warning loggé.
  • run_daily_scan() : remises à 3 jours ou moins (services/echeance.py : la date saisie, sinon celle de l'analyse),
    documents expirants (30 j), relance à J+30 après dépôt.

Ton : sobre, factuel, jamais marketing (CLAUDE.md).
"""
import logging
from datetime import date, datetime, timedelta
from typing import List, Optional

from sqlalchemy import and_, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from config import get_settings
from models.document import Document
from models.notification import NOTIFICATION_TYPES, Notification
from models.project import STATUTS_OUVERTS, Project
from services import heure_paris
from services.echeance import echeance_de, en_clair, jour_de, limite_de
from services.journaux import motif
from services.texte_libre import abreger
from services.vault_classifier import VALIDITY_MONTHS_BY_TYPE, effective_expiry_date, remplacees

logger = logging.getLogger(__name__)

_EXPIRING_WINDOW_DAYS = 30
_RELANCE_DAYS = 30
RELANCE_30J = "relance_30j"      # une seule par AO : sa dedup_key, « relance_30j:<id de l'AO> », le retient
_TITRE_MAX = 255                 # notifications.titre
_NOM_MAX = 120
_ECRANS = {"analysis_ready": "/analysis", "analysis_stopped": "/analysis", "memoire_ready": "/memoire", "memoire_stopped": "/memoire"}


# ─── Email ────────────────────────────────────────────────────────────────────

def _smtp_configured() -> bool:
    s = get_settings()
    return bool(getattr(s, "SMTP_HOST", "") and getattr(s, "SMTP_FROM", ""))


def _send_email(to: List[str], subject: str, body: str) -> None:
    """Envoi SMTP texte sobre. Lève en cas d'échec — l'appelant absorbe."""
    import smtplib
    import ssl
    from email.message import EmailMessage
    from email.utils import formatdate, make_msgid, parseaddr

    s = get_settings()
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = s.SMTP_FROM
    msg["To"] = ", ".join(to)
    # Sans date ni identifiant, un message passe plus facilement pour un indésirable ; sans `domain`, l'identifiant
    # dirait le nom du serveur. « auto-generated » : une réponse d'absence ne revient pas dans notre boîte.
    msg["Date"] = formatdate()
    msg["Message-ID"] = make_msgid(domain=parseaddr(s.SMTP_FROM)[1].rpartition("@")[2] or "localhost")
    msg["Auto-Submitted"] = "auto-generated"
    msg.set_content(body + "\n\n— Synorix")

    with smtplib.SMTP(s.SMTP_HOST, int(s.SMTP_PORT or 587), timeout=10) as smtp:
        # Sans contexte, smtplib chiffre mais ne vérifie pas à qui il parle : mot de passe et message partiraient
        # vers n'importe quel certificat.
        smtp.starttls(context=ssl.create_default_context())
        if s.SMTP_USER:
            smtp.login(s.SMTP_USER, s.SMTP_PASSWORD)
        smtp.send_message(msg)


def lien_de(type: str, project_id: Optional[str]) -> Optional[str]:
    """La page de l'appli où mène une notification, dans la cloche et dans l'e-mail ; None : elle ne mène nulle part."""
    if project_id:
        return f"/projects/{project_id}" + _ECRANS.get(type, "")
    return {"doc_expiring": "/vault", "export_donnees": "/settings"}.get(type)


# ─── Émission ─────────────────────────────────────────────────────────────────

def nom_court(nom: str) -> str:
    """Le nom d'un AO ou d'une pièce dans un titre. Un AO né d'un avis porte son objet, jusqu'à 500 caractères : le titre
    ne tenait plus dans sa colonne, et le mémoire rédigé dans la même transaction se perdait."""
    return abreger(nom, _NOM_MAX)


def notify(
    db: Session,
    organization_id: str,
    type: str,
    *,
    titre: str,
    corps: str = "",
    dedup_key: Optional[str] = None,
    send_email: bool = False,
    project_id: Optional[str] = None,
) -> Optional[Notification]:
    """Émet une notification in-app (+ e-mail mis en file si demandé et SMTP configuré).

    Retourne None si la dedup_key a déjà été émise (idempotence).
    L'appelant est responsable du commit : sans lui, ni notification ni e-mail. Écrite sous un point de reprise : une
    ligne que la base refuse lève ici, et le reste de la transaction de l'appelant tient."""
    if type not in NOTIFICATION_TYPES:
        raise ValueError(f"Type de notification inconnu : {type!r}")

    if dedup_key and db.query(Notification.id).filter(Notification.dedup_key == dedup_key).first():
        return None

    en_file = send_email and _smtp_configured()
    if send_email and not en_file:
        logger.warning("SMTP non configuré — notification %s émise in-app seulement", type)
    notification = Notification(
        organization_id=organization_id, project_id=project_id, type=type,
        titre=abreger(titre, _TITRE_MAX), corps=corps, dedup_key=dedup_key,
        email_apres=datetime.utcnow() if en_file else None,
    )
    try:
        with db.begin_nested():
            db.add(notification)
    except IntegrityError:
        if not dedup_key:
            raise
        return None                      # émise au même instant par un autre passage : l'unicité de la clé tranche
    return notification


def emettre(db: Session, organization_id: str, type: str, **contenu) -> bool:
    """`notify` avec son e-mail, sans jamais lever : une notification que la base refuse va au journal, et n'emporte ni le
    mémoire rédigé dans la même transaction, ni les alertes des autres entreprises. Vrai si elle est émise."""
    db.flush()                           # ce que l'appelant a en attente échoue chez lui, sous son vrai motif
    try:
        return notify(db, organization_id, type, send_email=True, **contenu) is not None
    except Exception as exc:
        logger.error("ALERTE notifications : « %s » non émise (org=%s, %s)", type, organization_id, motif(exc))
        return False


def prevenir_arret(db: Session, project: Project, *, redaction: bool, pourquoi: str) -> None:
    """L'analyse ou la rédaction s'est arrêtée avant la fin. L'écran disait « Vous pouvez quitter cette page » : le client parti l'apprend
    comme il aurait appris qu'elle était finie."""
    if project.deleted_at is not None:
        return
    quoi, type_ = ("La rédaction du mémoire", "memoire_stopped") if redaction else ("L'analyse du dossier", "analysis_stopped")
    emettre(db, project.organization_id, type_, project_id=project.id,
            titre=f"{'Rédaction' if redaction else 'Analyse'} à relancer — {nom_court(project.name)}",
            corps=f"{quoi} de l'appel d'offres « {project.name} » s'est arrêtée avant la fin. {pourquoi}")


# ─── Scan quotidien ───────────────────────────────────────────────────────────

def _remises_proches(db: Session, maintenant: datetime) -> list[tuple]:
    """(AO, échéance, jours restants) des AO ouverts à trois jours ou moins de leur remise, l'heure limite pas encore passée."""
    today = maintenant.date()
    ouverts = db.query(
        Project.id, Project.organization_id, Project.name, Project.deadline, Project.deadline_heure, Project.critical_fields,
        Project.selected_lot, Project.infos_marche,
    ).filter(
        Project.status.in_(STATUTS_OUVERTS),
        Project.deleted_at.is_(None),
        or_(Project.deadline.is_(None),          # la date est peut-être dans le règlement lu par l'analyse
            and_(Project.deadline >= today, Project.deadline <= today + timedelta(days=3))),
    )
    proches = []
    for ao in ouverts.yield_per(200):            # tous les AO ouverts, avec ce que l'analyse y a lu : jamais tous en mémoire
        echeance = echeance_de(ao)
        jour = jour_de(echeance)
        if jour and (jour - today).days <= 3 and limite_de(echeance) > maintenant:
            proches.append((ao, echeance, (jour - today).days))
    return proches


def _alerte_de_remise(ao, echeance: dict, jours: int) -> dict:
    """L'alerte due : une à trois jours (ou deux, si un passage a manqué), une la veille (ou le jour même)."""
    jour = jour_de(echeance)
    nom = nom_court(ao.name)
    quand = en_clair(echeance)
    debut = f"La date limite de remise des offres de « {ao.name} » est"
    if jours > 1:
        return dict(type="deadline_j3", titre=f"AO {nom} — remise dans {jours} jours", corps=f"{debut} le {quand}.",
                    dedup_key=f"deadline_j3:{ao.id}:{jour.isoformat()}")
    titre, corps = (("remise demain", f"{debut} demain ({quand}). Les plateformes saturent le dernier jour : déposez dès "
                                      "que possible.") if jours else
                    ("remise aujourd’hui", f"{debut} aujourd’hui ({quand}). Déposez dès que possible : une offre arrivée "
                                           "après l’heure est éliminée."))
    return dict(type="deadline_j1", titre=f"AO {nom} — {titre}", corps=corps,
                dedup_key=f"deadline_j1:{ao.id}:{jour.isoformat()}")


def _pieces_en_fin_de_validite(db: Session, today: date) -> list[tuple]:
    """(pièce, date de fin) des pièces du coffre-fort dont la validité s'achève sous 30 jours : la date saisie, sinon celle que
    donne la date d'émission. Un Kbis n'a que celle-ci : sans elle, il passait ses trois mois sans que personne ne le dise.
    Une pièce dont la suivante est déjà au coffre-fort n'est plus à renouveler : elle ne s'annonce pas."""
    fenetre = today + timedelta(days=_EXPIRING_WINDOW_DAYS)
    pieces = db.query(
        Document.id, Document.organization_id, Document.file_name, Document.type, Document.expiry_date, Document.issued_date,
    ).filter(
        Document.deleted_at.is_(None),
        or_(Document.expiry_date.between(today, fenetre),
            and_(Document.expiry_date.is_(None), Document.type.in_(tuple(VALIDITY_MONTHS_BY_TYPE)),
                 Document.issued_date >= today - timedelta(days=366))),
    ).all()
    datees = [(piece, effective_expiry_date(piece.type, piece.expiry_date, piece.issued_date)) for piece in pieces]
    bientot = [(piece, fin) for piece, fin in datees if today <= fin <= fenetre]
    anciennes = _deja_renouvelees(db, {p.organization_id for p, _ in bientot}, {p.type for p, _ in bientot}, today)
    return [(piece, fin) for piece, fin in bientot if piece.id not in anciennes]


def _deja_renouvelees(db: Session, entreprises: set[str], types: set[str], today: date) -> set[str]:
    """Les pièces de ces types dont la suivante est au coffre-fort, entreprise par entreprise."""
    par_entreprise: dict[str, list] = {}
    for piece in db.query(Document.id, Document.organization_id, Document.type, Document.expiry_date, Document.issued_date,
                          Document.uploaded_at).filter(Document.deleted_at.is_(None), Document.organization_id.in_(entreprises),
                                                       Document.type.in_(types)):
        par_entreprise.setdefault(piece.organization_id, []).append(piece)
    return set().union(*(remplacees(pieces, today) for pieces in par_entreprise.values()))


def _alerte_de_piece(piece, fin: date) -> dict:
    """Une date saisie est la fin écrite sur la pièce ; une date d'émission dit seulement qu'elle vieillit."""
    if piece.expiry_date:
        quoi, suite = "expire", "Pensez à le renouveler avant votre prochaine candidature."
    else:
        mois = VALIDITY_MONTHS_BY_TYPE[piece.type]
        quoi = f"aura {'un an' if mois == 12 else f'{mois} mois'}"
        suite = "Un acheteur en demande en général un plus récent : pensez à le renouveler avant votre prochaine candidature."
    return dict(titre=f"{nom_court(piece.file_name)} {quoi} le {fin:%d/%m/%Y}",
                corps=f"Le document « {piece.file_name} » de votre coffre-fort {quoi} le {fin:%d/%m/%Y}. {suite}",
                dedup_key=f"doc_expiring:{piece.id}:{fin.isoformat()}")


def run_daily_scan(db: Session, maintenant: Optional[datetime] = None) -> int:
    """Remises proches, documents expirants, relance 30 j après dépôt.

    Idempotent via dedup_key — peut tourner plusieurs fois par jour sans
    doublon. Retourne le nombre de notifications émises. `maintenant` : à l'heure de Paris."""
    maintenant = maintenant or heure_paris.maintenant()
    today = maintenant.date()
    emitted = 0

    # ── Remises à trois jours ou moins (AO ouverts) ──────────────────────────
    for ao, echeance, jours in _remises_proches(db, maintenant):
        emitted += emettre(db, ao.organization_id, project_id=ao.id, **_alerte_de_remise(ao, echeance, jours))

    # ── Pièces du coffre-fort en fin de validité ─────────────────────────────
    for piece, fin in _pieces_en_fin_de_validite(db, today):
        emitted += emettre(db, piece.organization_id, "doc_expiring", **_alerte_de_piece(piece, fin))

    # ── Relance 30 j après dépôt (statut soumis, une seule fois par AO) ──────
    # `depose_at` est posé au passage en « soumis » (C14) ; les AO d'avant n'ont que `updated_at`.
    cutoff = heure_paris.pour_la_base(maintenant) - timedelta(days=_RELANCE_DAYS)
    deposited = db.query(Project.id, Project.organization_id, Project.name, Project.depose_at, Project.updated_at).filter(
        Project.status == "soumis",
        Project.deleted_at.is_(None),
    ).all()
    for ao in deposited:
        depose_at = ao.depose_at or ao.updated_at
        if depose_at and depose_at <= cutoff:
            emitted += emettre(
                db, ao.organization_id, RELANCE_30J, project_id=ao.id,
                titre=f"AO {nom_court(ao.name)} — un retour ?",
                corps=f"Votre AO {ao.name} déposé il y a 30 jours — avez-vous eu un retour ?",
                dedup_key=f"{RELANCE_30J}:{ao.id}",
            )

    db.commit()
    return emitted
