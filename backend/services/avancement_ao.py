"""Avancement de chaque AO dans la liste « Mes AO » : unités consommées, pièces prêtes ou à réunir, plan validé, mémoire écrit.

Calcul déterministe, sans IA, en CINQ requêtes groupées (une par table, `IN (...)` sur les identifiants de la page) : le nombre
de requêtes ne dépend pas du nombre d'AO. Isolation : les AO viennent d'une requête déjà filtrée par organisation, et
chaque table qui porte `organization_id` est filtrée aussi par lui (les journaux d'une autre organisation ne comptent jamais).
`checklist_items` et `memoires_techniques` n'ont pas de colonne d'organisation : leur seul lien est `project_id`, donc la liste
d'AO passée en entrée est la frontière.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date
from typing import Optional, Sequence

from sqlalchemy import func
from sqlalchemy.orm import Session, load_only

from models.checklist_item import ChecklistItem
from models.memoire import MemoireTechnique
from models.plan_memoire import PlanMemoire
from models.project import STATUTS_OUVERTS, Project
from models.quota_consumption import QuotaConsumption
from schemas.compliance import formulaire_a_relire
from schemas.project import AvancementAO, PiecesAO, UnitesAO
from services.ai.checklist_matcher import lire_obligation, lire_phase, signature_requise
from services.cahiers_acheteur import fichier_joint
from services.checklist_builder import DU_DOSSIER_OUVERT, lire_le_coffre, recaler_lignes_coffre
from services.echeance import echeance_de, jour_de
from services.lots_suivis import CLE_DU_LOT_OUVERT
from services.vault_classifier import effective_expiry_date

_COLONNES = (ChecklistItem.project_id, ChecklistItem.document_type_required, ChecklistItem.source_kind, ChecklistItem.document_group,
             ChecklistItem.linked_document_id, ChecklistItem.completed_project_doc_id, ChecklistItem.template_project_doc_id,
             ChecklistItem.status, ChecklistItem.details, ChecklistItem.source_in_rc,
             ChecklistItem.signature_confirmed, ChecklistItem.depose_le, ChecklistItem.quand, ChecklistItem.condition)
# Où chaque état se compte ; les autres (facultative, si concerné, non concernée, à l'attribution, même prêtes) ne sont pas demandés
# au dépôt.
_COMPTES = {"pret": "pretes", "a-joindre": "a_joindre", "a-renouveler": "a_renouveler", "a-confirmer": "a_confirmer",
            "a-signer": "a_confirmer", "a-relire": "a_relire"}
_COMPTES_DES_TABLEAUX = {"a-joindre": "tableaux_a_remplir", "a-relire": "tableaux_a_relire"}


def etat_de_la_piece(ligne, fin: Optional[date], remise: Optional[date]) -> str:
    """L'état d'une pièce demandée, comme l'écran le dit (`statutPiece`, frontend/src/lib/statutPiece.ts) : les mêmes cas,
    frontend/tests/statuts-pieces.json, éprouvent les deux. ``fin`` : fin de validité de la pièce du coffre-fort."""
    if ligne.status == "non_applicable":
        return "non-concerne"
    demande = "attribution" if lire_phase(ligne) == "attribution" else {
        "facultatif": "facultatif", "si_concerne": "si-concerne"}.get(lire_obligation(ligne), "a-joindre")
    fichier = _etat_du_fichier(ligne, fin, remise)
    # Synorix a mis cette pièce du coffre-fort sur une ligne que le dépôt n'exige pas : sa date ne retarde pas le dépôt.
    if fichier in ("a-renouveler", "a-confirmer") and demande != "a-joindre" and not ligne.depose_le:
        return demande
    return "pret-en-plus" if fichier == "pret" and demande != "a-joindre" else fichier or demande


def _etat_du_fichier(ligne, fin: Optional[date], remise: Optional[date]) -> Optional[str]:
    if ligne.status == "expire":
        return "a-renouveler"
    if not (ligne.linked_document_id or fichier_joint(ligne)):
        return None
    if formulaire_a_relire(ligne):
        return "a-relire"
    if ligne.status == "warning":
        return "a-confirmer"
    if fin and remise and fin < remise:
        return "a-renouveler"
    return "a-signer" if signature_requise(ligne) and not ligne.signature_confirmed else "pret"


def _pieces_a_reunir(db: Session, organization_id: str, projets: Sequence[Project]) -> dict[str, PiecesAO]:
    """Les pièces demandées par chaque AO en cours, comptées comme à l'étape Pièces : celles du dossier ouvert, avec le coffre-fort
    d'aujourd'hui et la date de remise. Le recalage reste en mémoire : la liste lit, elle n'écrit rien."""
    remises = {p.id: jour_de(echeance_de(p)) for p in projets if p.status in STATUTS_OUVERTS}
    lignes = (
        db.query(ChecklistItem).options(load_only(*_COLONNES))
        .join(Project, Project.id == ChecklistItem.project_id)
        .filter(ChecklistItem.project_id.in_(remises), DU_DOSSIER_OUVERT)
        .all()
    ) if remises else []
    if not lignes:
        return {}
    coffre = lire_le_coffre(db, organization_id)
    recaler_lignes_coffre(lignes, coffre)

    comptes: dict[str, Counter] = defaultdict(Counter)
    for ligne in lignes:
        piece = coffre.par_id.get(ligne.linked_document_id)
        fin = effective_expiry_date(piece.type, piece.expiry_date, piece.issued_date) if piece else None
        etat = etat_de_la_piece(ligne, fin, remises[ligne.project_id])
        compte = (_COMPTES_DES_TABLEAUX if ligne.document_group == "workflow" else _COMPTES).get(etat)
        comptes[ligne.project_id].update([compte] if compte else [])
    return {pid: PiecesAO(total=sum(c[nom] for nom in set(_COMPTES.values())), **c) for pid, c in comptes.items()}


def avancements_par_projet(db: Session, organization_id: str, projets: Sequence[Project]) -> dict[str, AvancementAO]:
    ids = [p.id for p in projets]
    if not ids:
        return {}

    unites: dict[str, dict[str, int]] = defaultdict(dict)
    for pid, kind, n in (
        db.query(QuotaConsumption.project_id, QuotaConsumption.kind, func.count(QuotaConsumption.id))
        .filter(QuotaConsumption.organization_id == organization_id, QuotaConsumption.project_id.in_(ids))
        .group_by(QuotaConsumption.project_id, QuotaConsumption.kind)
    ):
        unites[pid][kind] = n

    pieces = _pieces_a_reunir(db, organization_id, projets)
    plans = dict(
        db.query(PlanMemoire.project_id, PlanMemoire.valide_le).join(Project, Project.id == PlanMemoire.project_id)
        .filter(PlanMemoire.organization_id == organization_id, PlanMemoire.project_id.in_(ids), PlanMemoire.lot == CLE_DU_LOT_OUVERT)
    )
    memoires = dict(
        db.query(MemoireTechnique.project_id, MemoireTechnique.generated_at).join(Project, Project.id == MemoireTechnique.project_id)
        .filter(MemoireTechnique.project_id.in_(ids), MemoireTechnique.lot == CLE_DU_LOT_OUVERT)
    )

    return {
        pid: AvancementAO(
            unites=UnitesAO(analyses=unites[pid].get("analysis", 0), memoires=unites[pid].get("memoire", 0)),
            pieces=pieces.get(pid),
            plan_valide_le=plans.get(pid),
            memoire_ecrit_le=memoires.get(pid),
        )
        for pid in ids
    }
