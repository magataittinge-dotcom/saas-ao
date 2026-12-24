"""Dépôt de documents dans les cases de « Mon entreprise » (migration 0032).

- GET  /api/entreprise/depots/cases   : les huit cases (nom, ce qu'on y met, ce que Synorix en fait) — source unique ;
- GET  /api/entreprise/depots/etat    : l'état de chaque case (`?rubrique=`) ;
- POST /api/entreprise/depots/{case}  : dépôt de un à dix fichiers dans UNE case ;
- GET  /api/entreprise/depots/propositions            : ce que Synorix propose et que le patron n'a pas tranché ;
- POST /api/entreprise/depots/propositions/valider    : écrit les propositions cochées dans le profil ;
- POST /api/entreprise/depots/propositions/ecarter    : écarte des propositions.

Un fichier entre au coffre-fort avec sa rubrique et son type de pièce, puis Synorix le lit (tâche détachée) et PROPOSE des
informations : rien n'entre dans le profil avant validation. Chaque requête est filtrée par l'organisation de
l'utilisateur authentifié, jamais lue du corps.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from database import get_db
from models.depot_entreprise import LectureDepot
from models.document import Document
from models.user import User
from routers.auth import get_auth_user
from services import depot_budget, depot_cases, depot_controles, depot_extraction, depot_validation, stockage, upload_validation
from services.ai.api_preflight import AIServiceUnavailable, ensure_ai_service_available
from services.audit_logger import log_action
from services.depot_etat import etats
from services.file_storage import FileStorage, nom_depose
from services.rate_limit import limiter
from services.vault_classifier import compute_document_status, detect_vault_type

logger = logging.getLogger(__name__)
router = APIRouter()
storage = FileStorage()

_REGLE = upload_validation.RegleDepot(
    frozenset(depot_cases.EXTENSIONS), depot_cases.PLAFOND_OCTETS, depot_cases.FORMATS_LISIBLES)
# G6 — pré-vol IA en échec : la phrase lue par le patron (le fichier est rangé, la saisie à la main reste possible).
MESSAGE_LECTURE_INDISPONIBLE = (
    "Lecture indisponible : le fichier est dans votre coffre-fort, vous pouvez saisir à la main.")
_ETATS_QUI_BLOQUENT_LE_REDEPOT = ("en_lecture", "differee", "lu", "coffre_seul", "ocr_requis")


def _sha256(flux) -> str:
    flux.seek(0)
    h = hashlib.sha256()
    for morceau in iter(lambda: flux.read(4 * 1024 * 1024), b""):
        h.update(morceau)
    flux.seek(0)
    return h.hexdigest()


def _type_de_la_piece(case: depot_cases.CaseDepot, nom: str) -> str:
    """Le type de pièce vient de la case ; seul « certificat » regarde le nom pour distinguer Qualibat, RGE, CACES…"""
    if case.id == "certificat":
        detecte = detect_vault_type(nom)
        return detecte if detecte in depot_cases.TYPES_CERTIFICAT else "autre"
    return case.type_piece


def _refus(nom: str, exc: HTTPException) -> dict:
    return {"nom": nom, "accepte": False, "statut": exc.status_code, "detail": exc.detail}


@router.get("/cases")
def lister_les_cases(user: User = Depends(get_auth_user)):
    return {
        "cases": [depot_cases.definition_publique(c) for c in depot_cases.CASES],
        "plafond_mo": depot_cases.PLAFOND_MO, "max_fichiers": depot_cases.MAX_FICHIERS_PAR_ENVOI,
        "formats": list(depot_cases.EXTENSIONS), "message_format": depot_cases.MESSAGE_FORMAT,
    }


@router.get("/etat")
def etat_des_cases(
    rubrique: Optional[str] = Query(None),
    user: User = Depends(get_auth_user), db: Session = Depends(get_db),
):
    if rubrique is not None and rubrique not in depot_cases.RUBRIQUES:
        raise HTTPException(status_code=422, detail="Rubrique inconnue.")
    return {"cases": etats(db, user.organization_id, rubrique)}


def _inscrire(db: Session, doc: Document, lecture: LectureDepot) -> None:
    """La pièce et sa lecture, validées ensemble. Dans un fil : la base peut faire attendre."""
    db.add(doc)
    db.flush()
    lecture.document_id = doc.id
    db.add(lecture)
    db.commit()


@router.post("/{case_id}")
@limiter.limit("20/minute")
async def deposer(
    request: Request,
    case_id: str,
    fichiers: List[UploadFile] = File(...),
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    case = depot_cases.case_par_id(case_id)
    if case is None:
        raise HTTPException(status_code=404, detail="Case de dépôt inconnue.")
    if not fichiers:
        raise HTTPException(status_code=422, detail="Aucun fichier reçu.")
    if len(fichiers) > depot_cases.MAX_FICHIERS_PAR_ENVOI:
        raise HTTPException(
            status_code=413,
            detail=f"{depot_cases.MAX_FICHIERS_PAR_ENVOI} fichiers au plus par envoi.")

    org_id = user.organization_id
    stockage.verifier_avant_depot(db, org_id, request)
    depot_budget.reprendre_differees(db, org_id)     # les fichiers plus anciens passent avant ceux-ci
    resultats: list[dict] = []
    total_octets = 0
    a_lire: list[str] = []
    ia_disponible: Optional[bool] = None     # pré-vol IA : une seule fois par envoi, et seulement si une lecture va partir
    for fichier in fichiers:
        nom = nom_depose(fichier.filename) or "fichier"
        if upload_validation.extension_of(nom) in depot_cases.ANCIENS_FORMATS:
            # .doc et .xls : refusés quel que soit leur contenu (pas de requalification silencieuse d'un zip renommé)
            resultats.append(_refus(nom, HTTPException(status_code=415, detail=depot_cases.MESSAGE_ANCIEN_FORMAT)))
            continue
        try:
            # request=None : le Content-Length est celui de TOUS les fichiers de l'envoi, pas d'un seul.
            with await upload_validation.recevoir_fichier(None, fichier, _REGLE) as recu:
                total_octets += recu.taille
                if total_octets > depot_cases.PLAFOND_TOTAL_ENVOI:
                    raise HTTPException(
                        status_code=413,
                        detail="L'envoi dépasse 55 Mo : déposez ce fichier dans un second envoi.")
                tete = await asyncio.to_thread(lambda: (recu.flux.seek(0), recu.flux.read(1024))[1])
                await asyncio.to_thread(depot_controles.controler_contenu, recu.flux, recu.extension, tete)
                empreinte = await asyncio.to_thread(_sha256, recu.flux)

                deja = db.query(LectureDepot).join(Document, Document.id == LectureDepot.document_id).filter(
                    LectureDepot.organization_id == org_id, LectureDepot.case_depot == case.id,
                    LectureDepot.sha256 == empreinte, LectureDepot.etat.in_(_ETATS_QUI_BLOQUENT_LE_REDEPOT),
                    Document.deleted_at.is_(None)).first()
                if deja is not None:   # même fichier, même case : ni nouvelle pièce ni nouvel appel
                    resultats.append({
                        "nom": nom, "accepte": True, "deja_depose": True, "document_id": deja.document_id,
                        "lecture_id": deja.id, "etat": deja.etat})
                    continue

                file_url = await storage.upload_stream(
                    recu.flux, nom, f"organizations/{org_id}/vault", fichier.content_type)
        except HTTPException as exc:
            resultats.append(_refus(nom, exc))
            continue

        # Plafonds de la lecture (appels du jour, dépense du mois, file) : au-delà, le fichier reste au coffre-fort,
        # sans lecture, et sera lu quand la place reviendra.
        raison = depot_budget.raison_de_report(db, org_id)
        # G6 — même pré-vol que l'analyse et le mémoire (jamais de SDK dans la boucle d'événements : to_thread). S'il
        # échoue, le fichier reste au coffre-fort, aucun appel ne part, et l'état « echec » (qui ne bloque pas le
        # redépôt) porte la phrase « Lecture indisponible ». AVANT la première écriture : aucun verrou de la base n'est
        # gardé pendant cette attente.
        indisponible = False
        if not raison:
            if ia_disponible is None:
                try:
                    await asyncio.to_thread(ensure_ai_service_available)
                    ia_disponible = True
                except AIServiceUnavailable:
                    ia_disponible = False
            indisponible = not ia_disponible
        if indisponible:
            etat, message = "echec", MESSAGE_LECTURE_INDISPONIBLE
        else:
            etat, message = ("differee", depot_budget.MESSAGES[raison]) if raison else ("en_lecture", None)
        type_piece = _type_de_la_piece(case, nom)
        doc = Document(
            organization_id=org_id, type=type_piece,
            category=case.categorie, file_url=file_url, file_name=nom,
            status=compute_document_status(type_piece, None, category=case.categorie),
            rubrique_entreprise=case.rubrique, case_depot=case.id,
        )
        lecture = LectureDepot(
            organization_id=org_id, case_depot=case.id, rubrique=case.rubrique,
            sha256=empreinte, etat=etat, message=message,
            terminee_le=datetime.utcnow() if indisponible else None)
        await asyncio.to_thread(_inscrire, db, doc, lecture)
        # Jamais le nom du fichier dans le journal : un CV ou une liste du personnel peut porter un nom de personne.
        log_action(db, user, "depot.upload", target_type="document", target_id=doc.id,
                   extra={"case": case.id, "rubrique": case.rubrique, "type": type_piece})
        resultats.append({
            "nom": nom, "accepte": True, "deja_depose": False, "document_id": doc.id,
            "lecture_id": lecture.id, "etat": lecture.etat})
        if not raison and not indisponible:
            a_lire.append(lecture.id)

    # La lecture est détachée (fil « synorix-depot-* ») : la réponse part tout de suite avec l'état « En lecture… » ;
    # le front interroge l'état de la case. Une seule lecture à la fois par entreprise.
    for lecture_id in a_lire:
        try:
            depot_extraction.lancer(lecture_id, org_id)
        except Exception as exc:
            logger.error("depot : lecture non lancée (%s)", type(exc).__name__)
            lecture = db.get(LectureDepot, lecture_id)
            if lecture is not None:
                lecture.etat, lecture.message = "echec", "La lecture n'a pas pu démarrer. Redéposez le fichier."
                db.commit()

    return {"case": case.id, "resultats": resultats}


# ── Propositions : lister, valider, écarter ─────────────────────────────────

class _Choix(BaseModel):
    ids: List[str] = Field(default_factory=list, max_length=300)
    # Les lectures affichées : ce qui n'y est pas coché est écarté (rien de coché = tout écarter).
    lecture_ids: List[str] = Field(default_factory=list, max_length=50)


@router.get("/propositions")
def lister_les_propositions(
    rubrique: Optional[str] = Query(None),
    user: User = Depends(get_auth_user), db: Session = Depends(get_db),
):
    """Ce que Synorix PROPOSE et que le patron n'a pas encore tranché (« Voici ce que j'ai compris »)."""
    if rubrique is not None and rubrique not in depot_cases.RUBRIQUES:
        raise HTTPException(status_code=422, detail="Rubrique inconnue.")
    return {"propositions": depot_validation.a_valider(db, user.organization_id, rubrique)}


@router.post("/propositions/valider")
def valider_les_propositions(
    choix: _Choix, user: User = Depends(get_auth_user), db: Session = Depends(get_db),
):
    """Écrit dans le profil les propositions cochées (mêmes règles que les formulaires) ; écarte les autres de la même
    lecture. Une proposition d'une autre entreprise est introuvable (404), et rien n'est écrit."""
    try:
        bilan = depot_validation.valider(db, user.organization_id, choix.ids, choix.lecture_ids)
    except KeyError:
        raise HTTPException(status_code=404, detail="Proposition introuvable.")
    log_action(db, user, "depot.validate", target_type="organization", target_id=user.organization_id,
               extra={"validees": bilan["validees"], "ecartees": bilan["ecartees"], "rubriques": bilan["rubriques"]})
    return bilan


@router.post("/propositions/ecarter")
def ecarter_les_propositions(
    choix: _Choix, user: User = Depends(get_auth_user), db: Session = Depends(get_db),
):
    try:
        bilan = depot_validation.ecarter(db, user.organization_id, choix.ids)
    except KeyError:
        raise HTTPException(status_code=404, detail="Proposition introuvable.")
    log_action(db, user, "depot.reject", target_type="organization", target_id=user.organization_id,
               extra={"ecartees": bilan["ecartees"]})
    return bilan
