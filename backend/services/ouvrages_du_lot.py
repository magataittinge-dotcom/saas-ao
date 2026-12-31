"""Les tableaux de prix de l'acheteur, lus pour un lot : la liste de ses ouvrages, prête à partir à l'IA, et les lignes que leur total oublie.

La décision qui l'encadre (jamais le tableur brut, jamais un prix, jamais la DPGF chiffrée par l'entreprise) et la lecture d'un
classeur sont dans `dpgf_ouvrages`."""
from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path
from typing import List, Optional

from models.project import TYPE_ADDITIF, TYPES_GRILLES_DE_PRIX
from services import additions_des_prix, extraction_processus
from services.document_tagger import est_commune, get_documents_for_lot, rattache_au_lot
from services.dpgf_ouvrages import MAX_LIGNES, cle_lot, est_tableur, ouvrages_du_classeur
from services.journaux import motif

logger = logging.getLogger(__name__)

TITRE = "Ouvrages du lot — DPGF de l'acheteur"
_TYPES_SOURCES = TYPES_GRILLES_DE_PRIX | {"autre", TYPE_ADDITIF}


def _candidats(documents, lot_id: Optional[str], lots_du_rc=None) -> list:
    """Tableurs de l'acheteur pour ce lot : DPGF, BPU, DQE (même traitement,
    décision du 25/10), tableur sans type reconnu (une DPGF mal nommée), ou
    additif (une DPGF corrigée). Jamais une pièce remplie par l'entreprise."""
    retenus = []
    for doc in get_documents_for_lot(documents, lot_id, lots_du_rc):
        if getattr(doc, "is_user_completed", False):
            continue   # DPGF chiffrée par l'entreprise : jamais à l'IA
        if (doc.type or "autre") not in _TYPES_SOURCES:
            continue
        if est_tableur(doc.file_name) and (doc.file_url or "").startswith("/uploads/"):
            retenus.append(doc)
    return sorted(retenus, key=lambda d: d.file_name)


def _specifique(doc, cible: Optional[str], lots_du_rc=None) -> bool:
    """La pièce ne concerne que ce lot, ou ses sous-lots (pas « all »)."""
    etiquettes = [t for t in (doc.related_lots or []) if t not in ("all", "info")]
    return cible is not None and bool(etiquettes) and all(rattache_au_lot(t, cible, lots_du_rc) for t in etiquettes)


def _a_chercher(doc, cible: Optional[str], lots_du_rc=None) -> Optional[str]:
    """Pièce propre au lot (ou marché sans lot) : tous ses onglets, None. Classeur de plusieurs lots : ceux de ce lot."""
    return None if cible is None or _specifique(doc, cible, lots_du_rc) else cible


def totaux_a_verifier(doc, chemin: Optional[Path], lot_id: Optional[str], libelle_lot: Optional[str] = None, lots_du_rc=None) -> List[str]:
    """Les lignes que le total du tableau vierge `doc` oublie, ou compte deux fois : à demander à l'acheteur avant de le chiffrer. Bloquant."""
    if chemin is None or chemin.suffix.lower() not in additions_des_prix.TABLEURS:
        return []
    fiche = chemin.stat()
    try:
        return list(_totaux(chemin, fiche.st_mtime_ns, fiche.st_size, _a_chercher(doc, cle_lot(lot_id), lots_du_rc), libelle_lot, not est_commune(doc.related_lots)))
    except Exception as e:          # abîmé, protégé, délai, mémoire : la ligne n'en dit rien
        logger.warning("Formules d'un tableau de l'acheteur non relues (pièce %s) : %s", doc.id, motif(e))
        return []


@lru_cache(maxsize=128)
def _totaux(chemin: Path, _date: int, _taille: int, cible: Optional[str], libelle_lot: Optional[str], cite: bool) -> tuple[str, ...]:
    return tuple(extraction_processus.lire_hors_api(additions_des_prix.a_dire, chemin, cible, libelle_lot, cite))


def texte_ouvrages_du_lot(documents, lot_id: Optional[str], racine_uploads: Path,
                          libelle_lot: Optional[str] = None, lots_du_rc=None) -> str:
    """Liste des ouvrages du lot, prête à partir à l'IA, ou "" s'il n'y en a pas.

    `documents` : pièces du projet (ProjectDocument). `lot_id` : « lot5 », ou
    None / « all » (marché sans lot : toutes les DPGF). `libelle_lot` : intitulé
    du lot (« Lot 05 — Revêtement de façade – ITE »), pour trouver son onglet dans
    un classeur de plusieurs lots. `lots_du_rc` : ids des lots du projet, pour
    rattacher les sous-lots (« 01a ») au lot 01. Bloquant : hors de la boucle."""
    cible = cle_lot(lot_id)
    lignes: List[str] = []
    gardees, en_plus = 0, 0
    for doc in _candidats(documents, lot_id, lots_du_rc):
        chemin = racine_uploads / doc.file_url.removeprefix("/uploads/")
        if not chemin.is_file():
            continue
        try:
            lus = extraction_processus.lire_hors_api(
                ouvrages_du_classeur, chemin, _a_chercher(doc, cible, lots_du_rc), libelle_lot, not est_commune(doc.related_lots), lot=True)
        except Exception as e:      # abîmé, protégé, délai, mémoire : jamais relu dans l'API
            logger.warning("Ouvrages DPGF illisibles (pièce %s) : %s", doc.id, motif(e))
            continue
        for nom_onglet, ouvrages, reste in lus:
            place = MAX_LIGNES - gardees
            en_plus += reste + max(0, len(ouvrages) - place)
            if retenues := ouvrages[:place]:
                lignes += [f"[{doc.file_name} — onglet « {nom_onglet} »]", *retenues]
                gardees += len(retenues)
    if not lignes:
        return ""
    if en_plus:
        lignes.append(f"(… {en_plus} lignes de plus, non reprises : "
                      f"liste plafonnée à {MAX_LIGNES} lignes.)")
    return "\n".join([
        f"=== {TITRE} ===",
        "Liste lue sans IA dans les bordereaux de l'acheteur (DPGF, BPU ou DQE) : "
        "désignation, unité, et quantité quand l'acheteur la donne. Aucun prix ni montant.",
        "Désignation\tUnité\tQuantité", *lignes])
