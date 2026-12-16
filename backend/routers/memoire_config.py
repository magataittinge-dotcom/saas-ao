import asyncio
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile, File
from pydantic import BaseModel, field_validator
from sqlalchemy.orm import Session

from database import get_db
from models.user import User
from models.memoire_config import MemoireConfig
from schemas.memoire_config import MemoireConfigResponse, MemoireConfigUpdate
from routers.auth import get_auth_user
from services.budget_ia import exiger_budget_ia  # S-01 — filet du budget d'IA par organisation et par jour
from services import extraction_processus, plafonds_ia
from services.document_processor import DocumentProcessor
from services.rate_limit import limiter
from services.pdfium_processus import TravailPdfiumEchoue
from services.ai.memoire_importer import MemoireImporter
from services.upload_validation import RegleDepot, recevoir_fichier

router = APIRouter()


class StructureTextRequest(BaseModel):
    """C7 — texte libre à structurer vers les champs du profil."""
    text: str

    @field_validator("text")
    @classmethod
    def _text_bounds(cls, v):
        from services.ai.profile_structurer import MAX_TEXT_CHARS
        if not (v or "").strip():
            raise ValueError("Le texte est vide.")
        if len(v) > MAX_TEXT_CHARS:
            raise ValueError(f"Texte trop long ({len(v)} caractères, max {MAX_TEXT_CHARS}).")
        return v


@router.post("/structure-text", dependencies=[Depends(exiger_budget_ia)])
@limiter.limit("10/minute")
async def structure_text(
    request: Request,
    payload: StructureTextRequest,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """C7 — Haiku structure le texte libre vers les champs du profil.

    Retourne une PROPOSITION (preview) : rien n'est écrit en base — c'est
    le PUT /memoire-config existant qui persiste après validation.
    S-01 — plafonné par organisation et par jour (`REFORMULER_MAX_PAR_JOUR`), compté avant l'appel."""
    from services.ai.profile_structurer import structure_profile_text

    plafonds_ia.verifier(db, user.organization_id, plafonds_ia.ACTION_REFORMULER)
    plafonds_ia.inscrire(db, user, plafonds_ia.ACTION_REFORMULER)
    try:
        proposed, usage = await structure_profile_text(payload.text)
    except Exception as e:
        import logging as _logging
        _logging.getLogger(__name__).error(f"structure-text échoué: {e}", exc_info=True)
        raise HTTPException(
            status_code=502,
            detail="Structuration indisponible — réessayez dans un instant.",
        )
    # Coût réel de l'appel (registre `couts_ia`) : une ligne, des nombres seulement.
    from services import couts_ia
    from services.ai import modeles
    couts_ia.enregistrer(db, user.organization_id, "structure_texte", modeles.modele_pour("MODELE_PETIT"), usage)
    return {"proposed": proposed, "usage": usage}


@router.get("", response_model=MemoireConfigResponse)
def get_memoire_config(
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    config = db.query(MemoireConfig).filter(
        MemoireConfig.organization_id == user.organization_id
    ).first()
    if not config:
        # Return empty config so frontend can display the form
        config = MemoireConfig(
            organization_id=user.organization_id,
            chiffre_affaires=[
                {"annee": "", "montant": ""},
                {"annee": "", "montant": ""},
                {"annee": "", "montant": ""},
            ],
            postes_cles=[
                {"poste": "Directeur Travaux", "nom": "", "role": ""},
                {"poste": "Conducteur Travaux", "nom": "", "role": ""},
                {"poste": "Chef de Chantier", "nom": "", "role": ""},
                {"poste": "Administration", "nom": "", "role": ""},
            ],
        )
        db.add(config)
        db.commit()
        db.refresh(config)
    return config


@router.put("", response_model=MemoireConfigResponse)
def update_memoire_config(
    payload: MemoireConfigUpdate,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    config = db.query(MemoireConfig).filter(
        MemoireConfig.organization_id == user.organization_id
    ).first()
    if not config:
        config = MemoireConfig(organization_id=user.organization_id)
        db.add(config)

    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(config, field, value)

    config.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(config)
    return config


_PROFILE_FIELDS = [
    "nom_entreprise", "date_creation", "gerant_nom", "gerant_titre",
    "zone_intervention", "historique", "activites", "chiffre_affaires",
    "organigramme_description", "postes_cles", "moyens_informatiques",
    "vehicules", "materiel", "demarche_qualite", "procedure_demarrage",
    "gestion_securite", "traitement_dechets", "mesures_environnementales",
]


@router.get("/stats")
def get_memoire_config_stats(
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Lightweight profile completion stats for StepMemoire display."""
    config = db.query(MemoireConfig).filter(
        MemoireConfig.organization_id == user.organization_id
    ).first()
    if not config:
        return {"filled": 0, "total": 18, "nom_entreprise": None}

    filled = 0
    for f in _PROFILE_FIELDS:
        val = getattr(config, f, None)
        if val is None or val == "" or val == []:
            continue
        # For JSON arrays, check if any entry has actual content
        if isinstance(val, list):
            if any(
                any(v for v in item.values() if v) if isinstance(item, dict) else item
                for item in val
            ):
                filled += 1
        else:
            filled += 1

    return {
        "filled": filled,
        "total": 18,
        "nom_entreprise": config.nom_entreprise or None,
    }


# B8 — ordre de grandeur : un mémoire technique de 20 à 60 pages illustré de
# photos pèse de 2 à 30 Mo en DOCX ou en PDF ; 50 Mo couvre les plus illustrés.
# Son texte est extrait en mémoire : le plafond borne aussi la mémoire de la
# requête (avant : aucun plafond).
_IMPORT_EXTENSIONS = frozenset({".docx", ".pdf"})
_IMPORT_MAX_SIZE = 50 * 1024 * 1024


def _texte_pdf_importe(content: bytes, filename: str) -> str:
    """Texte d'un PDF d'import lu dans le processus pdfium ; un échec du travail devient un 422/503
    en clair (le fichier n'est jamais relu dans l'API)."""
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".pdf") as tmp:
        tmp.write(content)
        tmp.flush()
        try:
            return extraction_processus.texte_pdf(tmp.name, filename)
        except TravailPdfiumEchoue as e:
            if e.raison == "attente":
                raise HTTPException(status_code=503, detail="Le serveur lit d'autres documents. Réessayez dans quelques instants.",
                                    headers={"Retry-After": "5"}) from None
            raise HTTPException(status_code=422, detail="Ce PDF n'a pas pu être lu (fichier très volumineux ou non standard). "
                                                       "Le format Word est accepté.") from None


@router.post("/import", dependencies=[Depends(exiger_budget_ia)])
@limiter.limit("3/minute")
async def import_memoire(
    request: Request,
    file: UploadFile = File(...),
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Extract structured data from an existing mémoire technique (.docx or .pdf).

    S-01 — plafonné par organisation et par jour (`IMPORT_MEMOIRE_MAX_PAR_JOUR`), compté avant l'appel au modèle ;
    le coût de l'appel est inscrit dans `couts_ia`, même si la réponse n'a pas pu être lue."""
    plafonds_ia.verifier(db, user.organization_id, plafonds_ia.ACTION_IMPORT)
    filename = file.filename or ""
    regle = RegleDepot(_IMPORT_EXTENSIONS, _IMPORT_MAX_SIZE, "DOCX ou PDF")
    with await recevoir_fichier(request, file, regle) as recu:
        content = await recu.octets()
    processor = DocumentProcessor()
    # R8 — extraction docx/pdf hors event-loop (WSL2). Un PDF déposé est lu dans le processus pdfium
    # (plafond de mémoire, délai), pas dans l'API.
    if filename.lower().endswith(".pdf") and extraction_processus.actif():
        text = await asyncio.to_thread(_texte_pdf_importe, content, filename)
    else:
        text, _ = await asyncio.to_thread(processor.extract, content, filename)

    if not text or len(text.strip()) < 100:
        raise HTTPException(status_code=422, detail="Impossible d'extraire le texte du document")

    plafonds_ia.verifier(db, user.organization_id, plafonds_ia.ACTION_IMPORT)
    plafonds_ia.inscrire(db, user, plafonds_ia.ACTION_IMPORT)
    importer = MemoireImporter()
    try:
        extracted = await importer.extract(text)
    except Exception as e:
        import logging as _logging
        _logging.getLogger(__name__).error(f"Erreur extraction mémoire import: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Le mémoire n’a pas pu être lu. Rien n’est enregistré ; réessayez dans un instant.")
    finally:
        # Coût réel de l'appel (registre `couts_ia`), même quand la réponse n'a pas pu être lue.
        usage = getattr(importer, "usage", None)
        if usage is not None:
            from services import couts_ia
            from services.ai import modeles
            couts_ia.enregistrer(db, user.organization_id, "import_memoire",
                                 modeles.modele_pour(getattr(importer, "ROLE", "MODELE_LECTURE_COURTE")),
                                 couts_ia.en_dict(usage))

    # Count non-null fields
    fields_count = sum(1 for v in extracted.values() if v is not None and v != "" and v != [])

    return {"extracted": extracted, "fields_count": fields_count}
