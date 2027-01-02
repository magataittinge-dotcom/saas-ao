"""Exigences du dossier : groupes de confirmation et périmètre du lot.

Décision du 25/10 (export « 0/N ») : l'utilisateur confirme les exigences, une
à une ou par groupe (« Tout confirmer »). Groupes → catégories réelles des
exigences (définitions de services/ai/prompts.py) :

  • candidature     ← « candidature » (pièces administratives et capacités) ;
  • offre_technique ← « offre » (documents de l'offre à remettre) et
                      « criteres_notation » (critères d'évaluation des offres) ;
  • execution       ← « technique » (exigences d'exécution du CCTP et du CCAP)
                      et « planning » (délais, jalons, pénalités).

Les pièces à joindre vivent dans la checklist : leur état est un fait vérifié
par Synorix (« Jointe »), jamais une confirmation.
"""
import re
from collections import defaultdict
from typing import Optional

from sqlalchemy.orm import Session

from models.compliance_item import COMPLIANCE_CATEGORIES, ComplianceItem
from models.project import ProjectDocument
from services.document_tagger import d_autres_lots, est_commune
from services.exigences_du_lot import du_lot
from services.lots_suivis import cle_du_lot
from services.pieces_recues import pieces_recues
from services.sans_accents import sans_accents

GROUPES_EXIGENCES: dict[str, tuple[str, ...]] = {
    "candidature": ("candidature",),
    "offre_technique": ("offre", "criteres_notation"),
    "execution": ("technique", "planning"),
}

_GROUPE_DE: dict[str, str] = {cat: g for g, cats in GROUPES_EXIGENCES.items() for cat in cats}


def groupe_de_categorie(category: Optional[str]) -> str:
    """Groupe de confirmation d'une catégorie (toutes les COMPLIANCE_CATEGORIES
    ont le leur, vérifié par test_export_exigences_confirmees)."""
    return _GROUPE_DE.get(category or "", "execution")


def categories_sans_groupe() -> set[str]:
    return set(COMPLIANCE_CATEGORIES) - set(_GROUPE_DE)


def requete_exigences_du_dossier(db: Session, project, lot: Optional[str] = None):
    """Exigences du dossier : tronc commun ('_commun'), lot demandé (absent :
    le lot ouvert) et lignes anciennes sans lot. Dossier entier (vide) : tout.
    Une exigence qui ne vise que d'autres lots (« Lot 3 : … ») n'y est pas, même relevée pour ce lot dans une pièce commune : les
    réponses de l'acheteur aux questions de tous se lisent aussi pour lui. Ce que dit le cahier du lot n'est jamais écarté."""
    q = db.query(ComplianceItem).filter(ComplianceItem.project_id == project.id)
    scope = cle_du_lot(project.selected_lot if lot is None else lot)
    if scope:
        q = q.filter(
            (ComplianceItem.lot == "_commun")
            | (ComplianceItem.lot == scope)
            | (ComplianceItem.lot.is_(None))
        )
        vaut = du_lot(scope, project.lots_detectes)
        communes = {nom for nom, lots in pieces_recues(db, project.id, ProjectDocument.file_name, ProjectDocument.related_lots) if est_commune(lots)}
        lignes = [id_ for id_, texte, extrait, portee, piece in db.query(
            ComplianceItem.id, ComplianceItem.exigence_text, ComplianceItem.source_excerpt, ComplianceItem.lot, ComplianceItem.source_document).filter(
            ComplianceItem.project_id == project.id, ComplianceItem.exigence_text.ilike("%lot%"),
            (ComplianceItem.lot == "_commun") | (ComplianceItem.lot == scope) | ComplianceItem.lot.is_(None))
            if (portee != scope or piece in communes) and not vaut(texte, extrait)]
        if lignes:
            q = q.filter(ComplianceItem.id.not_in(lignes))
        if contrats := _contrats_d_autres_lots(db, project, scope):
            q = q.filter(ComplianceItem.source_document.is_(None) | ComplianceItem.source_document.not_in(contrats))
    return q


def _contrats_d_autres_lots(db: Session, project, scope: str) -> list[str]:
    """Les CCAP que l'acheteur a écrits pour d'autres lots, « Contrat Lot 4.doc » : lus pour un autre lot suivi, ils n'imposent rien à celui-ci."""
    ccaps = pieces_recues(db, project.id, ProjectDocument.id, ProjectDocument.file_name, ProjectDocument.related_lots).filter(
        ProjectDocument.type == "ccap").all()
    return [p.file_name for p in d_autres_lots(ccaps, [scope], [lot.get("id") for lot in project.lots_detectes or []])]


def exigences_pour_memoire(db: Session, project, lot: Optional[str] = None) -> list:
    """Exigences remises au générateur de mémoire : tronc commun + celles du lot
    (à défaut, du lot ouvert ; et lignes anciennes sans lot), jamais celles des autres lots. Ordre
    d'origine (création) ; le générateur les range ensuite par catégorie."""
    return (
        requete_exigences_du_dossier(db, project, lot)
        .order_by(ComplianceItem.created_at, ComplianceItem.id)
        .all()
    )


def forme(texte: Optional[str]) -> str:
    """Sans casse, accents ni ponctuation."""
    return " ".join(re.findall(r"[a-z0-9]+", sans_accents(texte).lower()))


def _dite(exigence) -> tuple:
    """Le texte et le passage d'une exigence, relevée par l'analyse (dict) ou rangée (ligne)."""
    if isinstance(exigence, dict):
        return exigence.get("exigence"), exigence.get("source_excerpt")
    return exigence.exigence_text, exigence.source_excerpt


def _nombres(exigence: tuple) -> frozenset:
    """Les nombres qu'elle écrit, texte et passage ; « 10 000 » et « 10000 » en sont un seul."""
    return frozenset(re.findall(r"\d+", re.sub(r"(?<=\d)\s(?=\d{3}(?!\d))", "", " | ".join(t or "" for t in exigence))))


_ARTICLE = re.compile(r"\b(?=[0-9]*[A-Z])[A-Z0-9]{2,}\d{3,}\b")     # « 17MA0605 » : l'article du bordereau


def deja_dites(relevees: list[dict], connues: list[dict], pieces: set[str]) -> list[bool]:
    """Une réponse de l'acheteur, lue par les deux passes, se relève deux fois en d'autres mots : « Chiffrer l'article 17MA0605 (piège à eau) à
    l'unité », « Chiffrer le piège à eau (art. 17MA0605) à l'unité ». Dite : même pièce parmi `pieces`, la moitié de ses mots, et le même article
    ou les mêmes nombres. Celle qui demande une pièce à remettre que l'autre ne demande pas reste."""
    def lue(exigence: dict) -> tuple:
        texte = exigence.get("exigence") or ""
        return ({mot for mot in forme(texte).split() if len(mot) >= 4 and not mot.isdigit()}, _nombres((texte,)), set(_ARTICLE.findall(texte)))

    libres = [(c.get("source_document"), c.get("piece"), *lue(c)) for c in connues if c.get("source_document") in pieces]
    dites = []
    for exigence in relevees:
        mots, nombres, articles = lue(exigence)
        rang = next((i for i, (piece, demandee, autres, leurs_nombres, leurs_articles) in enumerate(libres)
                     if piece == exigence.get("source_document") and (not exigence.get("piece") or demandee)
                     and 2 * len(mots & autres) >= max(len(mots), len(autres), 1)
                     and (articles & leurs_articles or nombres == leurs_nombres)), None)
        dites.append(rang is not None)
        if rang is not None:
            del libres[rang]
    return dites


def rapprocher(relevees: list[dict], connues: list) -> list:
    """Pour chaque exigence que l'analyse vient de relever, celle déjà connue qui dit la même chose, sinon None : même texte, ou
    même passage du dossier s'il ne porte qu'une exigence de part et d'autre. Un nombre qui change (date, montant, durée) fait une
    autre exigence : le client ne l'a pas confirmée."""
    lues, anciennes = [_dite(e) for e in relevees], [_dite(e) for e in connues]
    trouvees: dict[int, int] = {}
    for compare in (0, 1):                      # le texte, puis le passage
        groupes = defaultdict(lambda: ([], []))
        for cote, exigences, prises in ((0, lues, set(trouvees)), (1, anciennes, set(trouvees.values()))):
            for rang, exigence in enumerate(exigences):
                dite = forme(exigence[compare])
                if dite and rang not in prises:
                    groupes[dite, _nombres(exigence)][cote].append(rang)
        for rangs_lus, rangs_anciens in groupes.values():
            if compare == 0 or len(rangs_lus) == len(rangs_anciens) == 1:
                trouvees.update(zip(rangs_lus, rangs_anciens))
    return [connues[trouvees[rang]] if rang in trouvees else None for rang in range(len(relevees))]
