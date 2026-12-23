import logging
import mimetypes
import os
import re
from pathlib import Path
from urllib.parse import quote, unquote
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from sqlalchemy.orm import Session
from database import get_db, rendre_connexion
from models.user import User
from models.project import Project
from models.document import Document
from routers.auth import get_auth_user
from services import export_donnees, journaux
from services.file_storage import SIGNED_URL_TTL, sign_file_path, verify_file_signature
from services.rate_limit import limiter

logger = logging.getLogger(__name__)


def _content_disposition(filename: str, disposition: str = "inline") -> str:
    """Build a Content-Disposition header safe for accented filenames (RFC 5987)."""
    ascii_name = filename.encode("ascii", errors="replace").decode("ascii")
    utf8_name = quote(filename, safe="")
    return f'{disposition}; filename="{ascii_name}"; filename*=UTF-8\'\'{utf8_name}'


router = APIRouter()


def _prefixe_x_accel() -> str:
    """Préfixe interne nginx (``location`` ``internal`` + ``alias`` sur uploads/), ou "" en dev.
    Réglage ``SYNORIX_X_ACCEL_PREFIX`` (docs/DEPLOYMENT.md §8) : normalisé en « /préfixe »."""
    brut = os.environ.get("SYNORIX_X_ACCEL_PREFIX", "").strip().strip("/")
    return f"/{brut}" if brut else ""

UPLOADS_ROOT = Path(__file__).parent.parent / "uploads"


_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)


def _resolve_within_uploads(file_path: str) -> tuple[Path, str]:
    """Résout ``file_path`` sous UPLOADS_ROOT en garantissant le containment,
    et retourne ``(chemin_absolu_résolu, chemin_relatif_CANONIQUE)`` (sans ``..``).

    Le contrôle d'accès (``_authorize_path``) DOIT statuer sur ce chemin
    canonique : un ``../`` non normalisé permet d'être autorisé via un préfixe
    possédé (``parts[0]``) tout en résolvant vers le fichier d'une AUTRE org,
    resté sous uploads/ — la seule garde de containment ne suffit donc pas (S2.3).
    """
    root = UPLOADS_ROOT.resolve()
    try:
        full = (root / file_path).resolve()
    except Exception:
        raise HTTPException(status_code=403, detail="Ce fichier n’est pas accessible.")
    if full != root and root not in full.parents:
        raise HTTPException(status_code=403, detail="Accès interdit")
    return full, full.relative_to(root).as_posix()


def _authorize_path(file_path: str, org_id: str, db: Session) -> None:
    """Verify the organization owns the file at the given relative path.

    Known prefixes:
      • projects/<project_id>/...      → project must belong to org_id
      • organizations/<o_id>/...       → o_id must equal org_id
      • <project_id>/completed/...     → legacy candidature uploads (pre-migration);
                                         still supported via project ownership check.

    Anything else → 403 (no implicit trust).
    """
    parts = file_path.replace("\\", "/").split("/")
    if not parts:
        raise HTTPException(status_code=403, detail="Accès interdit")

    head = parts[0]

    if head == "projects":
        if len(parts) < 2:
            raise HTTPException(status_code=403, detail="Accès interdit")
        project_id = parts[1]
        proj = db.query(Project).filter(
            Project.id == project_id,
            Project.organization_id == org_id,
        ).first()
        if not proj:
            raise HTTPException(status_code=404, detail="Fichier introuvable")
        return

    if head == "organizations":
        if len(parts) < 2:
            raise HTTPException(status_code=403, detail="Accès interdit")
        if parts[1] != org_id:
            raise HTTPException(status_code=404, detail="Fichier introuvable")
        return

    if head == "tests":
        from config import get_settings
        if not get_settings().DEBUG:
            raise HTTPException(status_code=403, detail="Accès interdit")
        return

    # Legacy: candidature.py used to store completed templates at
    # <project_id>/completed/... (pre-2026-04-30). Treat the first segment
    # as a project_id and authorise via project ownership.
    if _UUID_RE.match(head):
        proj = db.query(Project).filter(
            Project.id == head,
            Project.organization_id == org_id,
        ).first()
        if not proj:
            raise HTTPException(status_code=404, detail="Fichier introuvable")
        return

    logger.warning(
        "file_serve: refused access to unknown prefix %s for org %s",
        journaux.mot_cle(head), org_id,
    )
    raise HTTPException(status_code=403, detail="Accès interdit")


@router.get("/sign")
def sign_file_url(
    path: str = Query(..., description="Chemin du fichier (/uploads/... ou relatif)"),
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Mint une URL signée à durée limitée pour un fichier possédé par l'org.

    Le front appelle cet endpoint (Bearer) puis utilise l'URL retournée pour
    les accès navigateur directs (href, window.open, visionneuse PDF)."""
    rel_raw = unquote(path.removeprefix("/uploads/").lstrip("/"))
    # Normaliser AVANT le contrôle d'accès (S2.3) : sinon un `../` autorisé via
    # un préfixe possédé pourrait faire minter une URL vers une autre org.
    _full, rel = _resolve_within_uploads(rel_raw)
    _authorize_path(rel, user.organization_id, db)
    return {
        "url": sign_file_path(rel, org_id=user.organization_id),
        "expires_in": SIGNED_URL_TTL,
    }


@router.get("/view/{file_path:path}")
@limiter.exempt  # sert des fichiers signés (une page = N images) : hors limite globale (S1.2)
async def view_file(
    file_path: str,
    org: str = Query(None, description="Organisation liée par la signature"),
    exp: str = Query(None, description="Expiration (epoch)"),
    sig: str = Query(None, description="Signature HMAC"),
    db: Session = Depends(get_db),
):
    """Serve a file inline (le PDF est servi tel quel).

    Les anciens paramètres `page` et `highlight` (surlignage serveur, retiré avec
    PyMuPDF) ne sont plus lus : un client qui les envoie encore n'a pas d'erreur.

    Security (C22 — URLs signées à durée limitée):
      • requires a valid, unexpired HMAC signature binding (path, org, exp) —
        minted via GET /api/files/sign; sans signature valide → 403
      • ownership re-checked: the signed org must own the file (_authorize_path)
      • blocks path traversal via .resolve() + prefix check
    """
    file_path = unquote(file_path)
    if not (org and exp and sig) or not verify_file_signature(file_path, org, exp, sig):
        raise HTTPException(
            status_code=403,
            detail="Ce lien a expiré : rechargez la page pour en obtenir un nouveau.",
        )
    journaux.identifier(org)   # la signature prouve l'organisation ; la personne se lit sur la ligne de /sign
    # Normaliser (résoudre les `..`) AVANT le contrôle d'accès (S2.3) : la garde
    # de containment seule laissait un `projects/<mien>/../../<autre>/x.pdf`
    # autorisé via mon préfixe résoudre vers le fichier d'une AUTRE org.
    full_path, canonical_rel = _resolve_within_uploads(file_path)
    _authorize_path(canonical_rel, org, db)
    rendre_connexion(db)  # plus de base ensuite : rien de tenu pendant l'envoi

    if not full_path.exists() or not full_path.is_file():
        raise HTTPException(status_code=404, detail="Fichier introuvable")

    content_type = mimetypes.guess_type(str(full_path))[0] or "application/octet-stream"

    entetes = {"Content-Disposition": _content_disposition(full_path.name, "inline")}
    prefixe = _prefixe_x_accel()
    if prefixe:
        # Production : la signature et l'appartenance sont vérifiées ci-dessus ; nginx envoie le
        # fichier (plages HTTP natives, sans le faire passer par Python). Chemin CANONIQUE
        # (sans « .. »), encodé : nginx le décode.
        return Response(
            status_code=200,
            headers={**entetes, "Content-Type": content_type,
                     "X-Accel-Redirect": f"{prefixe}/{quote(canonical_rel, safe='/')}"},
        )
    # Dev : FileResponse (Starlette) gère les plages HTTP (206) et l'en-tête Accept-Ranges.
    return FileResponse(path=str(full_path), media_type=content_type, headers=entetes)


@router.get("/export")
@limiter.limit("5/hour")  # par adresse IP : la signature tient lieu de session
def download_data_export(
    request: Request,
    org: str = Query(None, description="Organisation liée par la signature"),
    compte: str = Query(None, description="Administrateur qui l'a demandé, lié par la signature"),
    exp: str = Query(None, description="Expiration (epoch)"),
    sig: str = Query(None, description="Signature HMAC"),
    db: Session = Depends(get_db),
):
    """Toutes les données d'une entreprise, en une archive (services/export_donnees.py). L'adresse vient de
    `POST /api/users/me/export` : le navigateur ne joint pas la session à un téléchargement, la signature en tient lieu.
    Le compte est relu : il doit encore être administrateur de cette entreprise."""
    demandeur = db.get(User, compte) if export_donnees.lien_valide(org, compte, exp, sig) else None
    if demandeur is None or demandeur.organization_id != org or demandeur.role != "admin":
        raise HTTPException(status_code=403, detail="Ce lien a expiré : relancez l’export depuis Paramètres.")
    journaux.identifier(org, compte)
    contenu = export_donnees.preparer(db, org)
    rendre_connexion(db)  # l'envoi peut durer des heures : il ouvre ses propres sessions, courtes
    return StreamingResponse(export_donnees.archive(contenu), media_type="application/zip", headers={
        "Content-Disposition": _content_disposition(export_donnees.nom_de_l_archive(contenu.entreprise), "attachment"),
        "Cache-Control": "no-store"})
