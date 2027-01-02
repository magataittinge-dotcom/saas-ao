"""Étape « Décider » : date limite des questions et « Points à éclaircir » (questions à poser à l'acheteur).

- GET  /{project_id}/date-limite-questions : lecture du RC sans IA (0 €), calculée quand elle est relative à la remise.
- GET  /{project_id}/pieces-annoncees      : les pièces que le règlement annonce et que le dépôt n'a pas, sans IA (services/pieces_annoncees.py),
  avec la question à poser ; relu à chaque visite, la pièce déposée ensuite l'efface.
- GET  /{project_id}/questions-repondues   : parmi les points à éclaircir, ceux dont une réponse publiée de l'acheteur parle déjà, sans IA
  (services/questions_repondues.py) ; relu à chaque visite, la réponse déposée ensuite compte.
- POST /{project_id}/points-a-eclaircir    : « Préparer les questions » pour un AO déjà analysé — le modèle de la passe 1 sur les seuls
  passages utiles (RC, CCAP, CCTP du lot), résultat ENREGISTRÉ dans `infos_marche` (clé `points_a_eclaircir`, pas de migration).
  Ne décompte AUCUNE unité ; plafonné par minute et par organisation sur 24 h ; un seul appel à la fois par projet.
"""
import asyncio
import logging
import threading
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from database import get_db, rendre_connexion
from models.project import TYPE_ADDITIF, Project, ProjectDocument, types_portant
from models.user import User
from routers.auth import get_auth_user
from services.budget_ia import exiger_budget_ia  # S-01 — filet du budget d'IA par organisation et par jour
from services import activite_ao, additifs, couts_ia, jetons, piece_ecourtee, pieces_annoncees, plafonds_ia, points_eclaircir as pe, questions_repondues
from services.audit_logger import log_action
from services.critical_fields import parse_french_date
from services.date_questions import RAPPEL_REGLE, trouver_date_questions
from services.document_tagger import get_documents_for_lot, ids_des_lots
from services.echeance import echeance_de, jour_de
from services.journaux import motif
from services.exigences_du_lot import criteres_du_projet
from services.piece_scannee import numerisee
from services.pieces_lues import ccap_d_autres_lots, envoyable
from services.pieces_recues import pieces_recues
from services.project_access import get_owned_project as _get_project_or_404
from services.rate_limit import limiter

logger = logging.getLogger(__name__)
router = APIRouter()

ACTION = plafonds_ia.ACTION_QUESTIONS
# Le plafond du jour : PLAFOND_JOUR_QUESTIONS, lu à chaque demande comme les autres plafonds du jour (services/plafonds_ia) ;
# 10 par défaut, 0 = pas de plafond.
MAX_PAR_JOUR = plafonds_ia.plafond(ACTION)


def msg_plafond(maximum: int) -> str:
    return (f"Vous avez préparé {maximum} listes de questions dans les dernières 24 heures : "
            "c'est le plafond du jour. Vous pourrez en préparer d'autres demain.")


MSG_PLAFOND = msg_plafond(MAX_PAR_JOUR)
MSG_EN_COURS = "Les questions de cet appel d'offres sont déjà en préparation."
MSG_IA = "Service IA momentanément indisponible — réessayez dans quelques minutes."
_TYPES_LUS = types_portant("rc", "ccap", "cctp")

_en_cours: set[str] = set()
_verrou = threading.Lock()


def _date_remise(db: Session, project: Project) -> Optional[date]:
    """La date de remise retenue (services/echeance.py) ; sinon celle que l'écran calcule du règlement quand l'analyse n'a pas
    rangé les champs critiques (D-05)."""
    from routers.analysis import _champs_critiques_lus
    retenue = jour_de(echeance_de(project))
    if retenue:
        return retenue
    valeur = ((_champs_critiques_lus(db, project) or {}).get("date_limite_remise") or {}).get("value")
    return parse_french_date((valeur.get("date") if isinstance(valeur, dict) else None) or "")


def _pieces_du_projet(docs: list[ProjectDocument], lot: Optional[str], lots_du_rc: Optional[list[str]] = None) -> list[tuple[str, str, str]]:
    """(nom, type, texte) du RC, du CCAP et du CCTP du lot — jamais une grille de prix."""
    du_lot = {d.id for d in get_documents_for_lot(docs, lot, lots_du_rc)}
    pieces = []
    for d in docs:
        type_ = d.type or "autre"
        if type_ not in _TYPES_LUS or (type_ in types_portant("ccap", "cctp") and d.id not in du_lot):
            continue
        texte = d.extracted_text or ""
        if len(texte) < 50 or texte.startswith("[document volumineux"):
            continue
        pieces.append((d.file_name, type_, texte))
    return pieces


def lire_date_questions(db: Session, project: Project) -> dict:
    """Le dernier jour des questions : celui qu'un additif a changé, sinon lu dans le RC puis le CCAP ; un délai « N jours avant la
    remise » se compte depuis la date de remise retenue."""
    if corrigee := additifs.date_des_questions(project.infos_marche):
        return corrigee
    pieces = pieces_recues(db, project.id, ProjectDocument.file_name, ProjectDocument.extracted_text).filter(
        ProjectDocument.type.in_(types_portant("rc", "ccap")),
    ).order_by(ProjectDocument.type.desc(), ProjectDocument.uploaded_at, ProjectDocument.id).all()      # le RC, seul ou réuni, d'abord
    dite = parse_french_date(str((project.infos_marche or {}).get("date_limite_questions") or ""))
    return trouver_date_questions(pieces, _date_remise(db, project), dite)


@router.get("/{project_id}/date-limite-questions")
def date_limite_questions(project_id: str, user: User = Depends(get_auth_user), db: Session = Depends(get_db)):
    """Date limite des questions lue dans le RC (sans IA), avec sa source ; « À vérifier dans le RC » sinon."""
    project = _get_project_or_404(project_id, user.organization_id, db)
    return {**lire_date_questions(db, project), "rappel": RAPPEL_REGLE}


@router.get("/{project_id}/pieces-annoncees")
@limiter.limit("60/minute")
def lire_pieces_annoncees(request: Request, project_id: str, user: User = Depends(get_auth_user), db: Session = Depends(get_db)):
    """Ce que le règlement annonce dans le dossier de consultation et que Synorix ne reconnaît pas parmi les fichiers déposés."""
    questions = [p["question"] for p in pe.lire_points(_get_project_or_404(project_id, user.organization_id, db).infos_marche)]
    pieces = pieces_recues(db, project_id, ProjectDocument.type, ProjectDocument.file_name, ProjectDocument.uploaded_at, ProjectDocument.extracted_text).all()
    rendre_connexion(db)         # le texte est lu : la recherche n'attend plus la base
    lues = pieces_annoncees.absentes(pieces)
    if lues is None:
        return {"document": None, "page": None, "pieces": [], "question": None}
    restent = pieces_annoncees.a_demander(lues, questions)
    return {"document": lues.document, "page": lues.page, "pieces": [p.nom for p in lues.pieces],
            "question": pieces_annoncees.question(restent) if restent else None}


@router.get("/{project_id}/questions-repondues")
@limiter.limit("60/minute")
def lire_questions_repondues(request: Request, project_id: str, user: User = Depends(get_auth_user), db: Session = Depends(get_db)):
    """Les questions préparées auxquelles l'acheteur a déjà répondu dans une pièce déposée : le passage à voir avant de les poser."""
    project = _get_project_or_404(project_id, user.organization_id, db)
    questions, lot = [p["question"] for p in pe.lire_points(project.infos_marche)], project.selected_lot
    if not questions:
        return []
    reponses = additifs.dans_l_ordre(get_documents_for_lot(pieces_recues(db, project_id).filter(ProjectDocument.type == TYPE_ADDITIF).all(), lot, ids_des_lots(project)))
    rendre_connexion(db)         # les textes sont lus : le rapprochement n'attend plus la base
    repondues = questions_repondues.deja_repondues(questions, [(d.file_name, d.extracted_text or "") for d in reversed(reponses)])
    return [{"question": question, **r._asdict()} for question, r in repondues.items()]


@router.post("/{project_id}/points-a-eclaircir", dependencies=[Depends(exiger_budget_ia)])
@limiter.limit("3/minute")
async def preparer_points(request: Request, project_id: str, user: User = Depends(get_auth_user), db: Session = Depends(get_db)):
    """« Préparer les questions » : un appel au modèle sur les seuls passages utiles du dossier. Ne décompte aucune unité."""
    project = _get_project_or_404(project_id, user.organization_id, db)
    if project.processing_status in (activite_ao.ANALYSE, activite_ao.REDACTION):       # une analyse qui relit le règlement les effacerait
        raise HTTPException(status_code=409, detail=activite_ao.msg_occupe(project.processing_status, "préparer les questions"))
    docs = pieces_recues(db, project_id).all()
    pieces = _pieces_du_projet(docs, project.selected_lot, ids_des_lots(project))
    if not pieces:
        raise HTTPException(status_code=409, detail="Aucune pièce lisible (règlement, CCAP, CCTP) : déposez le dossier avant de préparer les questions.")
    maximum = plafonds_ia.plafond(ACTION)
    if maximum and plafonds_ia.compter_24h(db, user.organization_id, ACTION) >= maximum:
        raise HTTPException(status_code=429, detail=msg_plafond(maximum))
    with _verrou:
        if project_id in _en_cours:
            raise HTTPException(status_code=409, detail=MSG_EN_COURS)
        _en_cours.add(project_id)
    try:
        # Comptée dès le départ (plafond ci-dessus), même si l'appel échoue ensuite.
        log_action(db, user, ACTION, target_type="project", target_id=project_id)
        publies = [d for d in get_documents_for_lot(docs, project.selected_lot, ids_des_lots(project)) if envoyable(d)]
        par_le_texte, preparation, coupees = pe.du_texte(publies, [project.selected_lot] if project.selected_lot else ()), pe.preparation_ecrite(publies), piece_ecourtee.questions(publies)
        publie = pe.deja_publie([(d.file_name, d.extracted_text) for d in additifs.dans_l_ordre(publies)])
        recus = pe.fichiers_recus(d.file_name for d in docs)
        extraits = pe.selectionner_extraits(pieces, pe.BUDGET_CARACTERES - len(publie) - len(recus))
        scannees = {d.file_name for d in docs if numerisee(d.extraction_warning)}
        org_id = user.organization_id
        faits = pe.faits_connus(criteres_du_projet(project), project.infos_marche)
        texts: dict[str, str] = {}
        paths: dict[str, str] = {}
        rangs: dict[str, int] = {}
        if extraits:
            from routers.analysis import _build_anchor_docs
            texts, paths, rangs = _build_anchor_docs(db, project_id, None, ccap_d_autres_lots(project, docs, [project.selected_lot]))
        db.rollback()   # lecture finie : la connexion est rendue avant l'appel au modèle
        points: list[dict] = []
        if extraits:
            with jetons.collecter() as payes:
                try:
                    bruts = await asyncio.to_thread(pe.interroger, pe.construire_message(extraits, faits, publie, scannees, recus))
                except Exception as e:
                    logger.error("points à éclaircir projet %s : appel au modèle en échec : %s", project_id, motif(e))
                    raise HTTPException(status_code=503, detail=MSG_IA)
                finally:        # le coût réel, même quand la réponse n'a pas pu être lue
                    couts_ia.enregistrer_collecte(org_id, "points_a_eclaircir", payes, reference=project_id)
            points = pe.precedes(pe.sans_reponse_ecrite(pe.normaliser(bruts, faits=faits), preparation), par_le_texte)
            points = await asyncio.to_thread(pe.ancrer, points, texts, paths, rangs)
        project = _get_project_or_404(project_id, org_id, db)
        project.infos_marche = {**(project.infos_marche or {}), pe.CLE_INFOS: pe.fusionner(coupees, points)}
        db.commit()
        return {"points": project.infos_marche[pe.CLE_INFOS], "cout_unites": 0}
    finally:
        with _verrou:
            _en_cours.discard(project_id)
