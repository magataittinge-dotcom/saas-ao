"""Registre des AO offerts déjà utilisés, par entreprise (tranche 2c de l'audit, point 13 critique).

Avant : supprimer son compte libérait le SIRET, et un autre établissement de la même entreprise (autre SIRET, même
SIREN) recevait un nouvel essai. Désormais, la première unité gratuite (analyse au lancement, mémoire au succès) inscrit
l'empreinte du SIREN ; une autre organisation gratuite de la même entreprise, qui n'a encore rien consommé, reçoit 402. La ligne est retirée si
toutes les unités de l'organisation sont rendues (échec technique : l'essai n'est pas brûlé) et oubliée après 3 ans.

L'empreinte est un HMAC-SHA256 avec ESSAI_REGISTRE_CLE (variable d'environnement, refus de démarrer sans elle hors
DEBUG). Sans la clé, une base volée ne permet pas de retrouver les SIREN en essayant les 10⁹ possibles. Changer la clé
rend le registre muet : ne la changer qu'en connaissance de cause.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
from datetime import datetime, timedelta
from typing import Iterable, Optional

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models.essai_consomme import EssaiConsomme
from models.organization import Organization
from models.quota_consumption import QuotaConsumption

logger = logging.getLogger(__name__)

CONSERVATION = timedelta(days=3 * 365)
MSG_ESSAI_DEJA_PRIS = ("L'essai gratuit a déjà été utilisé pour cette entreprise. "
                       "Choisissez une offre pour lancer vos analyses.")


_cle_de_secours_signalee = False


def _cle() -> bytes:
    global _cle_de_secours_signalee
    cle = os.environ.get("ESSAI_REGISTRE_CLE", "").strip()
    if not cle:
        from config import get_settings     # posée dans le .env local seulement (pas dans l'environnement du processus)
        cle = (get_settings().ESSAI_REGISTRE_CLE or "").strip()
    if not cle:
        # Hors DEBUG, la configuration refuse de démarrer sans elle (config/__init__.py). En développement et dans
        # les tests : une clé de secours fixe, signalée une fois, pour que le registre fonctionne quand même.
        if not _cle_de_secours_signalee:
            logger.warning("ESSAI_REGISTRE_CLE absente : clé de développement utilisée pour le registre des essais")
            _cle_de_secours_signalee = True
        cle = "cle-de-developpement-registre-essais"
    return cle.encode()


def siren_de(org: Organization) -> Optional[str]:
    chiffres = "".join(c for c in (getattr(org, "siret", None) or "") if c.isdigit())
    return chiffres[:9] if len(chiffres) >= 9 else None


def empreinte(siren: str) -> str:
    return hmac.new(_cle(), siren.encode(), hashlib.sha256).hexdigest()


def _concerne(org: Organization) -> Optional[str]:
    """Empreinte à vérifier ou à inscrire : organisations gratuites avec un SIREN seulement."""
    if (org.plan or "free") != "free":
        return None
    siren = siren_de(org)
    return empreinte(siren) if siren else None


def _limite(now: Optional[datetime] = None) -> datetime:
    return (now or datetime.utcnow()) - CONSERVATION


def _a_consomme(db: Session, org_id: str) -> bool:
    return db.query(QuotaConsumption.id).filter(QuotaConsumption.organization_id == org_id).first() is not None


def essai_deja_pris(db: Session, org: Organization) -> bool:
    """Vrai si une AUTRE organisation de la même entreprise a déjà utilisé l'essai : l'organisation n'a encore rien
    consommé et son SIREN est au registre (une organisation garde son propre essai : mémoire après l'analyse)."""
    cle = _concerne(org)
    if cle is None or _a_consomme(db, org.id):
        return False
    return db.query(EssaiConsomme).filter(EssaiConsomme.empreinte == cle,
                                          EssaiConsomme.consomme_le >= _limite()).first() is not None


def inscrire(db: Session, org: Organization, strict: bool = True) -> None:
    """Inscrit l'entreprise quand son unité gratuite est décomptée, dans la transaction de l'appelant, AVANT le décompte
    (l'organisation n'a donc encore rien consommé si c'est son premier usage).

    - Ligne absente : elle est créée. Deux organisations de la même entreprise en même temps : la seconde se heurte à
      la clé primaire.
    - Ligne présente et l'organisation a déjà consommé : c'est la sienne (mémoire après l'analyse), date rafraîchie.
    - Ligne présente et l'organisation n'a rien consommé : une AUTRE organisation de l'entreprise a pris l'essai entre
      le contrôle du solde et ici.
    `strict` (lancement d'une analyse) : les deux refus lèvent 402, l'appelant annule sa transaction, rien n'est
    consommé. Non strict (mémoire déjà rédigé, décompté au succès) : jamais d'exception, le travail fait est livré."""
    cle = _concerne(org)
    if cle is None:
        return
    try:
        # Un seul point de reprise : quoi qu'il arrive ici, la transaction de l'appelant reste utilisable.
        with db.begin_nested():
            db.query(EssaiConsomme).filter(EssaiConsomme.consomme_le < _limite()).delete(synchronize_session=False)
            existante = db.query(EssaiConsomme).filter(EssaiConsomme.empreinte == cle).first()
            if existante is not None:
                if strict and not _a_consomme(db, org.id):
                    raise HTTPException(status_code=402, detail=MSG_ESSAI_DEJA_PRIS)
                existante.consomme_le = datetime.utcnow()
            else:
                db.add(EssaiConsomme(empreinte=cle))
            db.flush()
    except HTTPException:
        raise
    except IntegrityError:
        if strict:
            raise HTTPException(status_code=402, detail=MSG_ESSAI_DEJA_PRIS)
        logger.warning("Registre des essais : entreprise déjà inscrite par un lancement simultané")
    except Exception:
        if strict:
            raise
        logger.exception("Registre des essais : inscription impossible, le mémoire est livré quand même")


def liberer_si_rendu(db: Session, org_ids: Iterable[str]) -> int:
    """Après un remboursement : une organisation gratuite qui n'a plus aucune unité consommée rend l'essai à son
    entreprise (un run en échec ne brûle pas l'essai). Retourne le nombre de lignes retirées ; l'appelant committe."""
    retirees = 0
    for org_id in set(i for i in org_ids if i):
        org = db.get(Organization, org_id)
        cle = _concerne(org) if org is not None else None
        if cle is None or _a_consomme(db, org_id):
            continue
        retirees += db.query(EssaiConsomme).filter(EssaiConsomme.empreinte == cle).delete(synchronize_session=False)
    return retirees
