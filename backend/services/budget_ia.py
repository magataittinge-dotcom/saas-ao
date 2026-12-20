"""Filet général de la dépense d'IA (audit de sécurité, S-01) : un budget en euros par organisation et par jour.

La dépense est la somme de `couts_ia.cout_eur` des 24 dernières heures glissantes pour l'organisation (tous usages :
analyse, mémoire, « Refaire », import, reformulation, questions, dépôts, filet des lots), PLUS les réservations des
travaux en cours. Au-delà de `BUDGET_IA_JOUR_EUR` (60 € par défaut ; 0 coupe le filet), plus aucun appel d'IA ne part
pour cette organisation jusqu'à ce que la fenêtre glisse.

Réservation (revue du coordinateur) : une analyse ou un mémoire ne connaît sa dépense qu'à la fin. Au lancement, le
contrôle et une ligne `couts_ia` provisoire (usage « reservation », forfait réglable) sont faits sous un verrou par
organisation (verrou du processus + verrou consultatif Postgres) : dix lancements d'affilée voient chacun les
réservations des précédents. Le travail règle SA réservation (référence exacte et unique, portée de la requête au fil) à la fin, dans la même transaction que l'inscription de
la dépense réelle (`couts_ia.enregistrer_collecte`). Une route synchrone (import, reformulation, questions, réécriture)
inscrit sa dépense pendant la requête et libère sa réservation en sortant ; une route refusée (404, 409, 503…) la
libère aussi. Une réservation orpheline (processus tué) ne compte plus au-delà de `BUDGET_IA_RESERVATION_MINUTES`
(120 par défaut, plus long que le plus long travail) : elle n'est ni réglée au redémarrage ni bloquante.

Forfaits (euros, réglables) : `BUDGET_IA_FORFAIT_ANALYSE_EUR` 3 (une analyse mesurée à 2,30 € le 2/11),
`BUDGET_IA_FORFAIT_MEMOIRE_EUR` 1,5 (0,87 € mesuré), `BUDGET_IA_FORFAIT_REFAIRE_EUR` 0,5, `BUDGET_IA_FORFAIT_APPEL_EUR`
0,2 (un appel synchrone). Une analyse porte ensuite sa réservation à `appels pondérés × BUDGET_IA_COUT_APPEL_ANALYSE_EUR`
(0,10 par défaut) si ce montant dépasse le forfait (`ajuster_reservation`, appelée par `trigger_analysis`).

Un point commun, deux formes :
- `exiger_budget_ia`, dépendance FastAPI posée sur chaque route qui lance un appel au modèle (429 avant tout travail) ;
- `depasse(db, org_id)`, lu par `depot_budget.raison_de_report` : les lectures des dépôts de Mon entreprise et le filet
  des lots sont reportées au lieu d'être refusées (le dépôt lui-même reste accepté).
Le filet ne voit que ce qui est inscrit dans `couts_ia` : chaque appel payant doit y écrire sa ligne.

Comptes supprimés (suite des tranches 1d et 2d) : la suppression d'un compte efface ses lignes `couts_ia`. Juste avant,
`garder_depense_anonyme` recopie sans identifiant celles qui comptent encore dans `depenses_ia_anonymes` (montant,
« offre gratuite ou non », date) : elles restent dans les plafonds communs jusqu'à leurs 24 h, puis sont effacées.
"""
from __future__ import annotations

import logging
import os
import threading
import uuid
from datetime import datetime, timedelta

from fastapi import Depends, HTTPException, Request
from sqlalchemy import func, or_, and_, text
from sqlalchemy.orm import Session

from database import get_db
from models.depense_ia_anonyme import DepenseIAAnonyme
from models.depot_entreprise import CoutIA
from models.user import User
from routers.auth import get_auth_user

logger = logging.getLogger(__name__)

MSG_BUDGET = "Plafond du jour atteint. Il se remet à zéro demain."
# Audit 1d et 2d : plafonds de la plateforme entière et des essais gratuits, sur la même fenêtre de 24 h.
MSG_PLATEFORME = "Service momentanément saturé. Réessayez dans quelques heures."
MSG_ESSAIS = "Les essais gratuits du jour sont complets. Revenez demain, ou choisissez une offre."
USAGE_RESERVATION = "reservation"
FENETRE = timedelta(hours=24)      # dépense réelle comptée 24 h glissantes
# Travaux détachés : la réservation survit à la requête et le travail la règle (référence « <genre>:<projet>:<id> »).
TRAVAUX = ("analyse", "memoire", "refaire")
_FORFAITS = {"analyse": ("BUDGET_IA_FORFAIT_ANALYSE_EUR", 3.0), "memoire": ("BUDGET_IA_FORFAIT_MEMOIRE_EUR", 1.5),
             "refaire": ("BUDGET_IA_FORFAIT_REFAIRE_EUR", 0.5), "appel": ("BUDGET_IA_FORFAIT_APPEL_EUR", 0.2)}

_verrous: dict[str, threading.Lock] = {}
_verrous_garde = threading.Lock()


def _nombre_env(nom: str, defaut: float) -> float:
    brut = os.environ.get(nom)
    if brut is None or not brut.strip():
        return defaut
    try:
        valeur = float(brut)
    except ValueError:
        logger.warning("%s illisible : %s par défaut", nom, defaut)
        return defaut
    return valeur if valeur >= 0 else defaut


def budget_jour_eur() -> float:
    return _nombre_env("BUDGET_IA_JOUR_EUR", 60.0)


def forfait(genre: str) -> float:
    nom, defaut = _FORFAITS.get(genre, _FORFAITS["appel"])
    return _nombre_env(nom, defaut)


def cout_appel_analyse() -> float:
    """Euros par appel pondéré d'une analyse (mesuré : 2,30 € pour 23 appels, soit environ 0,10 €)."""
    return _nombre_env("BUDGET_IA_COUT_APPEL_ANALYSE_EUR", 0.10)


def duree_reservation() -> timedelta:
    return timedelta(minutes=_nombre_env("BUDGET_IA_RESERVATION_MINUTES", 120.0))


def depense_24h(db: Session, org_id: str) -> float:
    """Dépense réelle des 24 dernières heures + réservations encore vivantes."""
    maintenant = datetime.utcnow()
    return float(db.query(func.coalesce(func.sum(CoutIA.cout_eur), 0.0)).filter(
        CoutIA.organization_id == org_id,
        or_(and_(CoutIA.usage != USAGE_RESERVATION, CoutIA.created_at >= maintenant - FENETRE),
            and_(CoutIA.usage == USAGE_RESERVATION, CoutIA.created_at >= maintenant - duree_reservation())),
    ).scalar() or 0.0)


def budget_plateforme_jour_eur() -> float:
    """Audit 1d : plafond de toutes les organisations réunies (0 coupe)."""
    return _nombre_env("BUDGET_IA_PLATEFORME_JOUR_EUR", 150.0)


def budget_essais_jour_eur() -> float:
    """Audit 2d : plafond des organisations en offre gratuite réunies (0 coupe)."""
    return _nombre_env("BUDGET_IA_ESSAIS_JOUR_EUR", 30.0)


def _fenetre():
    maintenant = datetime.utcnow()
    return or_(and_(CoutIA.usage != USAGE_RESERVATION, CoutIA.created_at >= maintenant - FENETRE),
               and_(CoutIA.usage == USAGE_RESERVATION, CoutIA.created_at >= maintenant - duree_reservation()))


def depense_plateforme_24h(db: Session, gratuites_seulement: bool = False) -> float:
    """Même calcul que `depense_24h`, pour toutes les organisations (ou les seules organisations gratuites), PLUS la
    dépense des comptes supprimés depuis moins de 24 h (`depenses_ia_anonymes`). Deux requêtes agrégées, sur les index
    de date."""
    q = db.query(func.coalesce(func.sum(CoutIA.cout_eur), 0.0)).filter(_fenetre())
    anonymes = db.query(func.coalesce(func.sum(DepenseIAAnonyme.cout_eur), 0.0)).filter(
        DepenseIAAnonyme.created_at >= datetime.utcnow() - FENETRE)
    if gratuites_seulement:
        from models.organization import Organization
        q = q.join(Organization, Organization.id == CoutIA.organization_id).filter(Organization.plan == "free")
        anonymes = anonymes.filter(DepenseIAAnonyme.gratuite.is_(True))
    return float(q.scalar() or 0.0) + float(anonymes.scalar() or 0.0)


def purger_depenses_anonymes(db: Session) -> int:
    """Efface les dépenses anonymes qui ne comptent plus (plus de 24 h). Sans commit. Appelée à chaque suppression de
    compte et par le passage quotidien des suppressions programmées : aucune ligne ne vit plus de 48 h."""
    return db.query(DepenseIAAnonyme).filter(DepenseIAAnonyme.created_at < datetime.utcnow() - FENETRE).delete(
        synchronize_session=False)


def garder_depense_anonyme(db: Session, org_id: str) -> float:
    """À appeler AVANT l'effacement d'une organisation (`suppression_compte.supprimer_organisation`), dans la même
    transaction, sans commit : recopie sans identifiant ses lignes `couts_ia` qui comptent encore. Une dépense réelle
    garde sa date (elle sort des plafonds au même moment que si le compte existait encore). Une réservation vivante
    est datée de maintenant : c'est un travail en cours, dont le coût réel ne sera jamais inscrit (l'organisation
    n'existe plus) ; sa réservation en tient lieu pendant 24 h. Rend le montant gardé."""
    purger_depenses_anonymes(db)
    maintenant = datetime.utcnow()
    gratuite = _est_gratuite(db, org_id)
    total = 0.0
    for cout, usage, cree_le in db.query(CoutIA.cout_eur, CoutIA.usage, CoutIA.created_at).filter(
            CoutIA.organization_id == org_id, CoutIA.cout_eur > 0, _fenetre()).all():
        db.add(DepenseIAAnonyme(cout_eur=float(cout), gratuite=gratuite,
                                created_at=maintenant if usage == USAGE_RESERVATION else cree_le))
        total += float(cout)
    return total


def _est_gratuite(db: Session, org_id: str) -> bool:
    from models.organization import Organization
    return (db.query(Organization.plan).filter(Organization.id == org_id).scalar() or "free") == "free"


def raison_de_refus(db: Session, org_id: str, supplement_eur: float = 0.0) -> str | None:
    """Message du premier plafond atteint (organisation, plateforme, essais), ou None. `supplement_eur` : montant
    qu'on s'apprête à ajouter (hausse d'une réservation). Un lancement est refusé dès que le plafond est atteint ;
    une hausse, seulement si elle le dépasse (règle d'origine de `ajuster_reservation`). Plafond commun atteint :
    ligne ERROR au journal (des montants seulement), donc alerte du suivi des erreurs (services/suivi_erreurs.py)."""
    def atteint(total: float, plafond: float) -> bool:
        return total > plafond if supplement_eur else total >= plafond

    budget = budget_jour_eur()
    if budget and atteint(depense_24h(db, org_id) + supplement_eur, budget):
        logger.warning("Budget d'IA du jour atteint pour l'organisation %s", org_id)
        return MSG_BUDGET
    plateforme = budget_plateforme_jour_eur()
    if plateforme:
        total = depense_plateforme_24h(db) + supplement_eur
        if atteint(total, plateforme):
            logger.error("ALERTE plafond IA de la plateforme atteint : %.2f € sur 24 h (plafond %.2f €)",
                         total, plateforme)
            return MSG_PLATEFORME
    essais = budget_essais_jour_eur()
    if essais and _est_gratuite(db, org_id):
        total = depense_plateforme_24h(db, gratuites_seulement=True) + supplement_eur
        if atteint(total, essais):
            logger.error("ALERTE plafond IA des essais gratuits atteint : %.2f € sur 24 h (plafond %.2f €)",
                         total, essais)
            return MSG_ESSAIS
    return None


def depasse(db: Session, org_id: str) -> bool:
    return raison_de_refus(db, org_id) is not None


def verifier(db: Session, org_id: str) -> None:
    raison = raison_de_refus(db, org_id)
    if raison:
        raise HTTPException(status_code=429, detail=raison)


def _verrou(org_id: str) -> threading.Lock:
    with _verrous_garde:
        return _verrous.setdefault(org_id, threading.Lock())


def reserver(db: Session, org_id: str, genre: str, reference: str) -> None:
    """Contrôle du budget PUIS réservation du forfait, sous verrou par organisation, validés ensemble. 429 si le budget
    est atteint (rien n'est réservé). Filet coupé (0) : ni contrôle ni réservation."""
    if not budget_jour_eur():
        return
    with _verrou(org_id):
        try:
            if db.get_bind().dialect.name == "postgresql":
                db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"budget_ia:{org_id}"})
            verifier(db, org_id)
            db.add(CoutIA(organization_id=org_id, usage=USAGE_RESERVATION, modele=genre, cout_usd=0.0,
                          cout_eur=forfait(genre), reference=reference))
            db.commit()
        except BaseException:
            db.rollback()
            raise


def ajuster_reservation(db: Session, org_id: str, reference: str | None, montant_eur: float) -> None:
    """Porte la réservation de cette référence à `montant_eur` si elle est inférieure (jamais de baisse), sous le même
    verrou que `reserver` : dépense des 24 h hors cette réservation + nouveau montant au-delà du budget → 429, la
    réservation reste inchangée (la route refusée la libère). Filet coupé (0) ou réservation absente : ne fait rien."""
    if not reference or not budget_jour_eur():
        return
    with _verrou(org_id):
        try:
            if db.get_bind().dialect.name == "postgresql":
                db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"budget_ia:{org_id}"})
            ligne = db.query(CoutIA).filter(CoutIA.organization_id == org_id, CoutIA.usage == USAGE_RESERVATION,
                                            CoutIA.reference == reference).first()
            if ligne is None or montant_eur <= (ligne.cout_eur or 0.0):
                db.rollback()
                return
            raison = raison_de_refus(db, org_id, supplement_eur=montant_eur - float(ligne.cout_eur or 0.0))
            if raison:
                logger.warning("Réservation d'IA refusée pour l'organisation %s (portée à %.2f €)", org_id, montant_eur)
                raise HTTPException(status_code=429, detail=raison)
            ligne.cout_eur = montant_eur
            db.commit()
        except BaseException:
            db.rollback()
            raise


def liberer(db: Session, org_id: str, reference: str) -> None:
    """Retire UNE réservation, par sa référence exacte et unique (jamais par préfixe : deux travaux sur le même projet
    ont chacun la leur). Sans commit. Les réservations orphelines ne sont pas effacées : elles cessent de compter à
    expiration (`duree_reservation`)."""
    if not reference:
        return
    db.query(CoutIA).filter(CoutIA.organization_id == org_id, CoutIA.usage == USAGE_RESERVATION,
                            CoutIA.reference == reference).delete(synchronize_session=False)


def _liberer_seule(org_id: str, reference: str) -> None:
    from database import SessionLocal
    db = SessionLocal()
    try:
        liberer(db, org_id, reference)
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Budget d'IA : réservation non libérée (elle expirera)")
    finally:
        db.close()


def reference_de_travail(genre: str, project_id: str) -> str:
    return f"{genre}:{project_id}:"


def reservation_de(request: Request) -> str | None:
    """Référence de la réservation posée par `exiger_budget_ia` pour cette requête (à passer au travail détaché)."""
    return getattr(request.state, "reservation_ia", None)


def _genre(request: Request) -> str:
    chemin = request.url.path
    if chemin.endswith("/analyze"):
        return "analyse"
    if chemin.endswith("/memoire/generate"):
        return "memoire"
    if chemin.endswith("/refaire"):
        return "refaire"
    return "appel"


def exiger_budget_ia(request: Request, user: User = Depends(get_auth_user), db: Session = Depends(get_db)):
    """Dépendance des routes d'IA : contrôle + réservation (429 si le budget du jour de l'organisation est atteint).
    Route synchrone : réservation libérée en sortant (sa dépense réelle est déjà inscrite). Travail détaché lancé : la
    réservation reste, le travail la règle. Route refusée (exception) : réservation libérée."""
    genre = _genre(request)
    project_id = request.path_params.get("project_id", "")
    base = reference_de_travail(genre, project_id) if genre in TRAVAUX else "appel:"
    reference = base + uuid.uuid4().hex[:12]
    org_id = user.organization_id
    reserver(db, org_id, genre, reference)
    request.state.reservation_ia = reference      # portée jusqu'au travail détaché, qui ne libère qu'elle
    try:
        yield
    except BaseException:
        _liberer_seule(org_id, reference)
        raise
    if genre not in TRAVAUX:
        _liberer_seule(org_id, reference)
