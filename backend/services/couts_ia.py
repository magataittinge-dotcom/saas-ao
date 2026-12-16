"""Registre du coût réel des appels au modèle (une ligne par appel, par organisation et par usage).

Les tarifs (dollars par million de jetons, lecture et écriture du cache, palier de longueur de requête) vivent dans
`config/modeles_ia.py` et se lisent par `services/ai/modeles.tarif`. Le taux dollar -> euro est INDICATIF
(`COUT_USD_EUR`, 0,92 par défaut) : le coût en dollars est la donnée sûre, l'euro est un affichage.
"""
from __future__ import annotations

import logging
import os
from typing import Optional

from sqlalchemy.orm import Session

from models.depot_entreprise import CoutIA
from services.ai import modeles

logger = logging.getLogger(__name__)

def taux_usd_eur() -> float:
    try:
        return float(os.environ.get("COUT_USD_EUR", "0.92"))
    except ValueError:
        return 0.92


def _jetons_requete(usage: dict) -> int:
    """La longueur de la requête d'un appel : entrée + lecture de cache + écriture de cache (palier de longueur)."""
    return (int(usage.get("input_tokens", 0) or 0) + int(usage.get("cache_read_input_tokens", 0) or 0)
            + int(usage.get("cache_creation_input_tokens", 0) or 0))


def _usd_brut(modele: str, usage: dict) -> float:
    """Le coût en dollars d'UN appel, non arrondi (sommable sans cumuler d'arrondis)."""
    try:
        tarif = modeles.tarif(modele, _jetons_requete(usage))
    except modeles.ModeleSansTarif:
        logger.error("couts_ia : aucun tarif pour le modèle %s, compté au tarif le plus cher connu", modele)
        tarif = modeles.tarif_le_plus_cher()
    return (
        usage.get("input_tokens", 0) * tarif.entree + usage.get("output_tokens", 0) * tarif.sortie
        + usage.get("cache_read_input_tokens", 0) * tarif.entree * tarif.facteur_lecture_cache
        + usage.get("cache_creation_input_tokens", 0) * tarif.entree * tarif.facteur_ecriture_cache
    ) / 1_000_000


def _arrondi(usd: float) -> tuple[float, float]:
    return round(usd, 6), round(usd * taux_usd_eur(), 6)


def calculer(modele: str, usage: dict) -> tuple[float, float]:
    """(coût en dollars, coût en euros) d'UN appel. Le tarif vient de `services/ai/modeles.tarif` (palier de longueur
    compris). Un modèle sans tarif (nom arrivé par un autre chemin que la couche de choix) est compté au tarif le
    plus cher de la table, avec une ligne de niveau ERREUR (le nom du modèle seulement) : jamais 0 €, sinon sa
    dépense échapperait au budget d'IA du jour."""
    return _arrondi(_usd_brut(modele, usage))


def estimer(modele: str, jetons_entree: int, jetons_sortie: int) -> tuple[float, float]:
    return calculer(modele, {"input_tokens": jetons_entree, "output_tokens": jetons_sortie})


def estimer_ecriture_cache(modele: str, jetons_prefixe: int, jetons_sortie: int) -> tuple[float, float]:
    """(dollars, euros) d'un appel dont le préfixe est ÉCRIT dans le cache (cache de 5 minutes expiré : le cas
    courant pour « Refaire cette partie »), plus la sortie. Déterministe ; un modèle sans tarif au tarif le plus cher."""
    return calculer(modele, {"cache_creation_input_tokens": jetons_prefixe, "output_tokens": jetons_sortie})


_CLES_USAGE = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")


def en_dict(usage: object) -> dict:
    """Les comptes de jetons d'un `usage` du SDK (objet) ou d'un dict, en dict d'entiers (0 si absent)."""
    if usage is None:
        return {cle: 0 for cle in _CLES_USAGE}
    lire = usage.get if isinstance(usage, dict) else (lambda cle, d=0: getattr(usage, cle, d))
    sortie = {}
    for cle in _CLES_USAGE:
        try:
            sortie[cle] = int(lire(cle, 0) or 0)
        except (TypeError, ValueError):
            sortie[cle] = 0
    return sortie


def enregistrer_collecte(organization_id: str, usage_nom: str, collecte: list,
                         reference: Optional[str] = None, reservation: Optional[str] = None) -> None:
    """Inscrit les jetons collectés pendant un travail (`services.jetons.collecter`) : une ligne par modèle, dans une
    session à part (celle du travail peut être dans un état d'erreur), et RÈGLE la réservation du budget d'IA
    (`reservation` : sa référence exacte, `services.budget_ia`) dans la même transaction, même sans dépense.
    Ne lève jamais : le registre ne fait pas échouer une analyse ou un mémoire."""
    par_modele: dict[str, dict] = {}
    usd_par_modele: dict[str, float] = {}
    for modele, usage in collecte or []:
        total = par_modele.setdefault(modele, {cle: 0 for cle in _CLES_USAGE})
        for cle in _CLES_USAGE:
            total[cle] += int(usage.get(cle, 0) or 0)
        # Le coût se calcule APPEL PAR APPEL (palier de longueur de requête), puis se somme par modèle.
        usd_par_modele[modele] = usd_par_modele.get(modele, 0.0) + _usd_brut(modele, usage)
    if not par_modele and not reservation:
        return
    from database import SessionLocal
    db = SessionLocal()
    try:
        for modele, usage in par_modele.items():
            db.add(_ligne(organization_id, usage_nom, modele, usage, reference, usd_par_modele[modele]))
        if reservation:
            from services import budget_ia
            budget_ia.liberer(db, organization_id, reservation)
        db.commit()
    except Exception:
        logger.exception("couts_ia : inscription impossible (%s)", usage_nom)
        db.rollback()
    finally:
        db.close()


def enregistrer(db: Session, organization_id: str, usage_nom: str, modele: str, usage: dict,
                reference: Optional[str] = None) -> CoutIA:
    """Une ligne par appel. Aucune donnée du fichier, aucun nom : seulement des nombres."""
    ligne = _ligne(organization_id, usage_nom, modele, usage, reference)
    db.add(ligne)
    db.commit()
    return ligne


def _ligne(organization_id: str, usage_nom: str, modele: str, usage: dict, reference: Optional[str],
           usd_brut: Optional[float] = None) -> CoutIA:
    """`usd_brut` : le coût déjà sommé appel par appel (collecte) ; sinon celui de l'appel unique `usage`."""
    usd, eur = _arrondi(usd_brut) if usd_brut is not None else calculer(modele, usage)
    return CoutIA(
        organization_id=organization_id, usage=usage_nom, modele=modele,
        jetons_entree=int(usage.get("input_tokens", 0) or 0), jetons_sortie=int(usage.get("output_tokens", 0) or 0),
        jetons_cache_lecture=int(usage.get("cache_read_input_tokens", 0) or 0),
        jetons_cache_ecriture=int(usage.get("cache_creation_input_tokens", 0) or 0),
        cout_usd=usd, cout_eur=eur, reference=reference)
