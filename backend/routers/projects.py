import asyncio
import logging
import zipfile
import re
import tempfile
import io as _io
import threading
from contextlib import contextmanager
from typing import IO, Annotated, List, Optional, Any
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Path, Query, Request, UploadFile, File, Form
from sqlalchemy import or_
from sqlalchemy.orm import Session, defer
from pydantic import BaseModel, Field

from database import get_db
from models.user import User
from models.project import Project, ProjectDocument, PROJECT_DOC_TYPES, TYPES_PIECES_CLES
from schemas.project import PiecesARemplacer, PiecesASupprimer, ProjectCreate, ProjectUpdate, ProjectResponse, ProjectDocumentUpdate
from schemas.document import PieceDeposeeResponse, ProjectDocumentResponse
from routers.auth import get_auth_user
from services.echeance import echeance_de, jour_de, saisir
from services.file_storage import FileStorage, _safe_filename, nom_depose
from services.heure_paris import aujourdhui
from services.document_processor import DocumentProcessor
from services.pdf_converter import PdfConverter
from services.lot_detector import LotDetector
from services.document_tagger import assign_document_lots
from services import activite_ao, lecture_pieces, pipeline_tracker
from services.ai import modeles
from services import stockage, upload_validation
from services.checklist_builder import generate_checklist_from_db, lacher_les_pieces
from services.chrono import chronometre
from services.journaux import motif
from services.sans_accents import sans_accents
from services.texte_libre import abreger
from services.versions_pieces import Dossier, Piece
from pathlib import Path as FilePath

logger = logging.getLogger(__name__)
UPLOADS_ROOT = FilePath(__file__).parent.parent / "uploads"

# Upload limits — DCE archives can legitimately reach ~1.5 GB on big projects.
_ALLOWED_EXTENSIONS = {".pdf", ".docx", ".doc", ".xlsx", ".xlsm", ".xls", ".ods", ".zip", ".png", ".jpg", ".jpeg"}
_FORMATS_DCE = "PDF, DOCX, DOC, XLSX, XLSM, XLS, ODS, ZIP, PNG ou JPG"
_MAX_UPLOAD_SIZE = 2 * 1024 * 1024 * 1024     # 2 GB
_UPLOAD_CHUNK_SIZE = 4 * 1024 * 1024          # 4 MB per chunk
_UPLOAD_SPOOL_THRESHOLD = 10 * 1024 * 1024    # spill to disk past 10 MB

# Anti-zip-bomb (C21) — caps cumulés sur TOUTES les profondeurs d'archive.
_ZIP_MAX_FILES = 1000                              # nb max de membres (fichiers) extraits
_ZIP_MAX_TOTAL_UNCOMPRESSED = 4 * 1024 * 1024 * 1024  # 4 GB décompressés cumulés
_ZIP_MAX_RATIO = 100                               # ratio décompressé/compressé max
# Le ratio n'est vérifié qu'au-delà de ce plancher déclaré : les petites archives
# très compressibles (un .doc texte) sont légitimes et bornées par le cap absolu.
_ZIP_RATIO_MIN_DECLARED = 10 * 1024 * 1024         # 10 MB


class ZipBombError(Exception):
    """Archive détectée comme bombe de décompression — rejet 413."""


class _ZipBudget:
    """Compteurs partagés à travers la récursion des archives imbriquées,
    + traces (fichiers écrits, docs commis) pour le cleanup en cas de rejet.
    `place` : ce que l'entreprise peut encore déposer, comparé à ce que l'archive va écrire."""

    def __init__(self, place: Optional[stockage.Place] = None):
        self.files = 0
        self.declared_bytes = 0
        self.a_ecrire = 0
        self.place = place
        self.written_bytes = 0
        self.written_paths: list = []
        self.created_doc_ids: list = []

    def prevoir(self, octets: int) -> None:
        """Ce que l'archive va encore écrire : refusé (413, 507) dès que la place de l'entreprise n'y suffit plus."""
        self.a_ecrire += octets
        if self.place is not None:
            self.place.verifier(self.a_ecrire)


def _check_zip_archive_budget(zf: "zipfile.ZipFile", budget: _ZipBudget) -> None:
    """Pré-check sur les métadonnées de l'archive (avant toute décompression).

    Les tailles déclarées peuvent mentir — l'enforcement réel a lieu aussi
    pendant le streaming (_copy_zip_member_bounded). Fail closed."""
    members = [m for m in zf.infolist() if not m.is_dir()]

    budget.files += len(members)
    if budget.files > _ZIP_MAX_FILES:
        raise ZipBombError(
            f"Archive rejetée : plus de {_ZIP_MAX_FILES} fichiers contenus "
            "(archives imbriquées comprises)."
        )

    declared = sum(m.file_size for m in members)
    compressed = sum(m.compress_size for m in members)
    budget.declared_bytes += declared
    if budget.declared_bytes > _ZIP_MAX_TOTAL_UNCOMPRESSED:
        gb = _ZIP_MAX_TOTAL_UNCOMPRESSED // (1024 ** 3)
        raise ZipBombError(
            f"Archive rejetée : taille décompressée annoncée supérieure à {gb} Go."
        )
    if declared > _ZIP_RATIO_MIN_DECLARED and declared > _ZIP_MAX_RATIO * max(compressed, 1):
        raise ZipBombError(
            "Archive rejetée : ratio de décompression anormal "
            f"(> {_ZIP_MAX_RATIO}:1) — bombe de décompression suspectée."
        )


def _verifier_annonce(zip_source, budget: _ZipBudget) -> None:
    """Anti-zip-bomb AVANT ouverture (bloc 2) : fichiers, taille décompressée et
    ratio annoncés par la fin et le répertoire de l'archive, lus sans zipfile.

    zipfile charge tout le répertoire à l'ouverture : une archive de quelques
    dizaines de Mo d'entrées vides pèserait des centaines de Mo en mémoire. Mêmes
    plafonds et messages que _check_zip_archive_budget, qui reste appliqué après
    ouverture (budget cumulé des archives imbriquées)."""
    from services.garde_archives import ArchiveDemesuree, annonce_archive
    try:
        fichiers, declares, compresses = annonce_archive(zip_source)
    except ArchiveDemesuree as e:
        raise ZipBombError(f"Archive rejetée : {e}.")
    if budget.files + fichiers > _ZIP_MAX_FILES:
        raise ZipBombError(
            f"Archive rejetée : plus de {_ZIP_MAX_FILES} fichiers contenus "
            "(archives imbriquées comprises)."
        )
    if budget.declared_bytes + declares > _ZIP_MAX_TOTAL_UNCOMPRESSED:
        gb = _ZIP_MAX_TOTAL_UNCOMPRESSED // (1024 ** 3)
        raise ZipBombError(
            f"Archive rejetée : taille décompressée annoncée supérieure à {gb} Go."
        )
    if declares > _ZIP_RATIO_MIN_DECLARED and declares > _ZIP_MAX_RATIO * max(compresses, 1):
        raise ZipBombError(
            "Archive rejetée : ratio de décompression anormal "
            f"(> {_ZIP_MAX_RATIO}:1) — bombe de décompression suspectée."
        )


def _copy_zip_member_bounded(
    src, dst, declared_size: int, budget: _ZipBudget, on_chunk=None,
) -> int:
    """Copie un membre ZIP en comptant les octets réels. Rejette si le flux
    dépasse la taille déclarée dans l'en-tête (en-tête falsifié) ou si le
    cumul décompressé de l'upload dépasse le cap global.
    on_chunk : callback de progression (octets cumulés du budget) — fluidité
    de la barre pendant les gros membres."""
    written = 0
    while True:
        chunk = src.read(_UPLOAD_CHUNK_SIZE)
        if not chunk:
            break
        written += len(chunk)
        if on_chunk is not None:
            try:
                on_chunk()
            except Exception:
                pass
        if written > declared_size:
            raise ZipBombError(
                "Archive rejetée : un fichier produit plus d'octets que sa "
                "taille annoncée — bombe de décompression suspectée."
            )
        budget.written_bytes += len(chunk)
        if budget.written_bytes > _ZIP_MAX_TOTAL_UNCOMPRESSED:
            gb = _ZIP_MAX_TOTAL_UNCOMPRESSED // (1024 ** 3)
            raise ZipBombError(
                f"Archive rejetée : taille décompressée cumulée supérieure à {gb} Go."
            )
        dst.write(chunk)
    return written

router = APIRouter()
from services.rate_limit import limiter  # S1.2 — limiter partagé (org-keyed)

# C14 — transitions de statut autorisées. Prêt (workflow) → soumis (dépôt
# daté) → gagné/perdu. sans_suite (B7) est réouvrable ; gagné direct sans
# dépôt est interdit. D16 — gagné et perdu se corrigent (erreur de saisie) :
# gagné ↔ perdu, et retour à « Déposé » ; aucune autre sortie.
_STATUS_TRANSITIONS: dict = {
    "brouillon":  {"en_cours", "analyzed", "sans_suite", "soumis"},
    "en_cours":   {"brouillon", "analyzed", "sans_suite", "soumis"},
    "analyzed":   {"en_cours", "sans_suite", "soumis"},
    "sans_suite": {"en_cours", "analyzed"},
    "soumis":     {"gagné", "perdu", "en_cours"},
    "gagné":      {"perdu", "soumis"},   # D16 : correction seulement
    "perdu":      {"gagné", "soumis"},   # D16 : correction seulement
}
storage = FileStorage()
processor = DocumentProcessor()
lot_detector = LotDetector()


class LotSelectPayload(BaseModel):
    lot_id: Optional[str] = Field(default=None, max_length=50)       # None = pas de lot sélectionné (marché unique)
    lot_name: Optional[str] = Field(default=None, max_length=2000)   # une désignation lue dans le RC : abrégée, jamais refusée


# ─── Document type detection (AMÉLIORATION 8) ─────────────────────────────────

def _normalize_fname(text: str) -> str:
    """Lowercase + strip diacritics (for filename matching)."""
    return re.sub(r'\s+', ' ', sans_accents(text).lower()).strip()


def _detect_doc_type(filename: str, form_type: str) -> str:
    """
    Auto-detect a project_documents.type value from a filename.

    Returns a value from PROJECT_DOC_TYPES, defaulting to 'autre'.
    Word boundaries use (?<![a-z0-9]) / (?![a-z0-9]) so that underscores,
    dashes and dots act as separators (regex \\b doesn't help with '_').

    Priority cascade (most specific first):
      DC1 → DC2 → AE → DPGF → BPU → DQE → cadre_reponse → visite →
      pgc_sps → diagnostic → notice → dt → planning →
      RC → CCAP → CCTP → plan → autre.

    DPGF wins over BPU/DQE; DC1/DC2 win over AE if both terms appear.
    """
    if form_type and form_type != "autre" and form_type in PROJECT_DOC_TYPES:
        return form_type

    norm = _normalize_fname(filename)
    if not norm:
        return "autre"

    def tok(t: str) -> str:
        return r'(?<![a-z0-9])' + t + r'(?![a-z0-9])'

    # ── 1. DC1 — Lettre de candidature ─────────────────────────────────────
    if re.search(
        r'(?<![a-z0-9])dc[\s_\-]?1(?![a-z0-9])|lettre.{0,8}candidature',
        norm,
    ):
        return 'dc1_template'

    # ── 2. DC2 — Déclaration du candidat ───────────────────────────────────
    if re.search(
        r'(?<![a-z0-9])dc[\s_\-]?2(?![a-z0-9])|declaration.{0,8}candidat',
        norm,
    ):
        return 'dc2_template'

    # ── 3. Acte d'engagement ───────────────────────────────────────────────
    # 'AE' alone is too generic — only trust it at start of name, just before
    # the file extension ("2829 - AE.pdf", "DCE_AE.pdf"), with the full phrase,
    # or with explicit confirmers (signe, rempli, vierge…).
    if re.search(
        r'acte.{0,6}engagement|'
        r'^ae(?![a-z0-9])|'
        r'(?<![a-z0-9])ae(?=\.[a-z]{2,5}$)|'
        r'(?<![a-z0-9])ae[\s_.\-](?:signe|rempli|vierge|template|complete|final)|'
        r'(?<![a-z0-9])attri\d+',
        norm,
    ):
        return 'acte_engagement_template'

    # ── 4. DPGF — Décomposition Prix Global et Forfaitaire ────────────────
    # DPGF wins when combined with BPU/DQE in the same filename.
    if filename.lower().endswith(".ods") and re.search(
        r'dpgf|prix|bordereau|decomposition', norm,
    ):
        return 'dpgf_template'
    if re.search(
        tok('dpgf') + r'|d[eé]composition.{0,12}prix|'
        r'prix.{0,6}global|prix.{0,6}forfaitaire',
        norm,
    ):
        return 'dpgf_template'

    # ── 5. BPU — Bordereau de Prix Unitaire ───────────────────────────────
    if re.search(tok('bpu') + r'|bordereau.{0,6}prix|prix.{0,6}unitaire', norm):
        return 'bpu_template'

    # ── 6. DQE — Détail Quantitatif Estimatif ─────────────────────────────
    if re.search(
        tok('dqe') + r'|d[eé]tail.{0,6}quantitatif|quantitatif.{0,6}estimatif',
        norm,
    ):
        return 'dqe_template'

    # ── 7. Cadre de réponse mémoire ───────────────────────────────────────
    if re.search(r'cadre.{0,8}r[eé]ponse|cadre.{0,8}memoire', norm):
        return 'cadre_reponse'

    # ── 8. Attestation de visite ──────────────────────────────────────────
    if re.search(
        r'attestation.{0,8}visite|visite.{0,8}obligatoire|visite.{0,8}site',
        norm,
    ):
        return 'attestation_visite_template'

    # ── 9. PGC SPS — Plan Général de Coordination Sécurité Protection Santé ─
    # Goes BEFORE 'planning' so "PGC SPS.pdf" doesn't get planning'd by mistake.
    if re.search(
        r'(?<![a-z0-9])pgc[\s_.\-]?sps(?![a-z0-9])|'
        r'plan.{0,8}general.{0,8}coordination|'
        r'coordination.{0,8}sps',
        norm,
    ):
        return 'pgc_sps'

    # ── 10. Diagnostic / contrôle technique ───────────────────────────────
    # DAT (Dossier Amiante Travaux), CREP (plomb), RAAT, étude structure /
    # géotech (G2 PRO, G2 AVP…), bureaux de contrôle (APAVE, SOCOTEC,
    # QUALICONSULT, BUREAU VERITAS), diag amiante / plomb / termite.
    if re.search(
        r'diagnos|' +
        tok('diag') + r'|' +
        tok('dat') + r'|' +
        tok('crep') + r'|' +
        tok('raat') + r'|' +
        r'apave|socotec|qualiconsult|veritas|bureau.{0,4}controle|'
        r'controle.{0,4}technique|'
        r'(?<![a-z0-9])g2[\s_.\-]?(?:pro|avp|aps|g[12])?(?![a-z0-9])|'
        r'etude.{0,4}structure|etude.{0,4}geotechnique|'
        r'(?<![a-z0-9])amiante(?![a-z0-9])|'
        r'(?<![a-z0-9])plomb(?![a-z0-9])',
        norm,
    ):
        return 'diagnostic'

    # ── 11. Notice (accessibilité / sécurité / acoustique / PC / EP) ──────
    # In a DCE, "notice" is almost always a design/safety notice attached
    # to the permis de construire or a technical chapter.
    if re.search(tok('notice'), norm):
        return 'notice'

    # ── 12. DT — déclarations concessionnaires (ENEDIS, GRDF, ORANGE…) ────
    # Pattern: 'DT' + separator + ≥3 letters (operator name).
    # Rejects DTU/DTI (no separator after DT) so technical reference docs
    # don't get miscategorised.
    if re.search(r'^dt[\s_.\-][a-z]{3,}', norm):
        return 'dt'

    # ── 13. Planning ──────────────────────────────────────────────────────
    if re.search(tok('planning'), norm):
        return 'planning'

    # ── Plan filename markers — used to disambiguate 'RDC' below ──────────
    is_plan_fname = bool(re.search(
        r'(?<![a-z0-9])arch\s*\d|coupe|niveau|zoom|etage|r\+\d|'
        r'(?<![a-z0-9])el\d|(?<![a-z0-9])plan\b|\.dwg$|\.dwf$|\.dxf$',
        norm,
    ))
    is_annexe = bool(re.search(r'annexe|nommage|liste|modele', norm))

    # ── 14. RC — Règlement de Consultation ────────────────────────────────
    # 'RDC' is ambiguous: it can mean Règlement de Consultation (rc) OR
    # Rez-De-Chaussée (a plan). Disambiguation: if any plan marker is
    # present in the filename (Plan_RDC.dwg, RDC_coupe.pdf), keep it as
    # a plan; otherwise treat it as a règlement.
    is_rc = bool(re.search(
        r'reglement|r[eè]gl[\._\s]?consul|' + tok('rc') + r'|' + tok('rce') + r'|'
        r'reglement.{0,4}consultation|r[eè]glement.{0,4}la.{0,4}consultation',
        norm,
    ))
    if not is_rc and not is_plan_fname and re.search(tok('rdc'), norm):
        is_rc = True
    if is_rc and not is_annexe:
        return 'rc'

    # ── 15. CCAP — Cahier des Clauses Administratives ─────────────────────
    if re.search(tok('ccap') + r'|clauses.{0,6}admin|cahier.{0,6}admin', norm):
        return 'ccap'

    # ── 16. CCTP — Cahier des Clauses Techniques ──────────────────────────
    if re.search(
        tok('cctp') + r'|clauses.{0,6}tech|cahier.{0,6}technique|'
        r'descriptif.{0,6}tech',
        norm,
    ):
        return 'cctp'
    # Carnet de détail / menuiseries / plans = pièces écrites techniques.
    if re.search(r'carnet.{0,4}(?:de.{0,4})?(?:detail|menuiserie|plan)', norm):
        return 'cctp'
    # Lot-specific DCE PDFs are usually per-lot CCTPs: "lot 01 GO_DCE.pdf"
    if re.search(r'lot[\s_-]*\d{1,2}.*_dce\.pdf$', norm) and not is_annexe:
        return 'cctp'
    # Corps-d'état prefix: "DCE-GO01.pdf", "DCE-CVC.pdf", "DCE-MEN03.docx".
    # Codes BTP courants : GO (Gros Œuvre), ST (Structure), PIC (Plomberie),
    # CVC (Chauffage-Ventilation), MEN (Menuiserie), ELE (Électricité),
    # PEI (Peinture), REV (Revêtements), VRD (Voirie), ITE (Isolation
    # Thermique Extérieure), FAC (Façade), CHA (Charpente), COU (Couverture),
    # ETA (Étanchéité). 2–4 lettres + 0–3 chiffres pour rester strict.
    if re.search(r'^dce-[a-z]{2,4}\d{0,3}\.(pdf|docx)$', norm):
        return 'cctp'

    # ── 17. Plans ─────────────────────────────────────────────────────────
    if is_plan_fname or re.search(
        tok('plans?') + r'|coupe|facade|niveau|rez.{0,4}de.{0,4}chaussee',
        norm,
    ):
        return 'plan'

    return 'autre'


# ─── ZIP filename decoding (AMÉLIORATION 4) ────────────────────────────────────

def _decode_zip_entry_name(member: zipfile.ZipInfo) -> str:
    """
    Robustly decode a ZIP entry filename.
    Handles CP437 (default ZIP), Latin-1, CP850, CP1252 and UTF-8 encodings
    used by French public procurement platforms (PLACE, achatpublic.com, AWS).

    The fix from earlier rounds (cp437→latin-1 only) leaked control chars
    like U+0090 / U+0082 for files originally encoded in CP850 (typical for
    French Windows ZIPs, e.g. "DCE - CARNET DE DÉTAIL.pdf" → 0x90 in CP850).

    Strategy: rebuild the original bytes from Python's CP437 decode, then try
    a list of likely encodings — keep the one whose result has the fewest
    control characters (best signal of "real text").
    """
    if member.flag_bits & 0x800:
        # UTF-8 flag set — Python already decoded it correctly
        raw = member.filename
    else:
        try:
            raw_bytes = member.filename.encode('cp437')
        except UnicodeEncodeError:
            raw_bytes = member.filename.encode('cp437', errors='replace')

        # Score candidate decodings by # of control chars (lower = better).
        # CP850 first because it's the historical French-Windows ZIP encoding
        # and is the source of the U+0090/U+0082 bug we hit on Gueux DCE.
        candidates = []
        for enc in ("cp850", "cp1252", "latin-1", "utf-8"):
            try:
                decoded = raw_bytes.decode(enc)
                ctrl_count = sum(
                    1 for c in decoded
                    if (ord(c) < 0x20 and c not in "\t\n\r") or 0x7F <= ord(c) < 0xA0
                )
                candidates.append((ctrl_count, len(decoded), enc, decoded))
            except UnicodeDecodeError:
                continue

        if candidates:
            # Pick the decoding with the fewest control chars; tiebreak on
            # length (longer wins — favours full-information encoding).
            candidates.sort(key=lambda c: (c[0], -c[1]))
            raw = candidates[0][3]
        else:
            raw = member.filename

    # Keep only the basename (flatten directory structure)
    base = raw.replace("\\", "/").split("/")[-1]

    # Sanitize characters that are invalid on most filesystems and in URLs
    base = re.sub(r'[<>:"|?*\x00-\x1f]', '_', base)
    # Collapse multiple underscores/spaces
    base = re.sub(r'_+', '_', base).strip('_. ')

    return nom_depose(base) or "fichier_sans_nom"


# ─── Lots cache invalidation (AMÉLIORATION 7) ─────────────────────────────────

def _lots_renommes(project: Project) -> dict[str, dict]:
    """Les lots renommés par l'utilisateur, par identifiant : leur nom dans le dossier et l'intitulé saisi. Quand la liste des lots
    est vidée, ils attendent dans `lots_ecartes` la recherche qui retrouvera leur lot (`_ranger_lots`)."""
    en_attente = (project.lots_ecartes or {}).get("renommes") or {}
    return {**en_attente, **{lot["id"]: {"nom": lot["nom"], "user_label": lot["user_label"]}
                             for lot in project.lots_detectes or [] if lot.get("user_label")}}


def _sans_lots(project: Project) -> dict:
    """Les colonnes d'un AO dont les lots restent à chercher."""
    renommes = _lots_renommes(project)
    return {"lots_detectes": None, "lots_ecartes": {"renommes": renommes} if renommes else None}


def _invalidate_lots_cache(project_id: str, db: Session) -> None:
    """Set lots_detectes = NULL to force re-detection on next GET /lots.
    Toujours APRÈS le commit de la pièce ajoutée, retirée ou retypée : une recherche qui finit au même moment verrouille la
    ligne de l'AO puis relit les pièces (`_ranger_lots`) ; elle voit ce changement, ou ce vidage passe après elle."""
    project = db.query(Project).filter(Project.id == project_id).populate_existing().with_for_update().first()
    if project:
        for champ, valeur in _sans_lots(project).items():
            setattr(project, champ, valeur)
    db.commit()


def _reprise_lots_a_faire(db: Session, project: Project) -> bool:
    """3/11 (A1) — Le filet IA des lots n'a pas été lancé parce que le plafond de lectures assistées était atteint
    (`lots_ecartes.ia_plafond`) : faut-il le retenter à CETTE ouverture de l'écran des lots ?

    Oui seulement si le plafond est maintenant remis à zéro (`raison_de_report` vaut None) ET si l'utilisateur n'a encore rien fait
    sur la liste : lot renommé (`user_label`), lot choisi (`selected_lot`), parcours passé l'étape des lots. Relancer remplacerait
    la liste (et l'identité des lots) sous ses pieds : dans ce cas le cache est servi tel quel. Un lot ajouté à la main n'existe que
    dans l'écran (rien n'est enregistré avant « Lancer la lecture », qui enregistre le choix) : il n'y a rien à protéger côté serveur.
    Jamais en tâche de fond : cette fonction n'est appelée que par la route de l'écran des lots (sans `sans_ia`)."""
    if (project.lots_ecartes or {}).get("ia_plafond") not in ("jour", "mois"):
        return False
    if project.processing_status in activite_ao.EN_COURS:
        return False
    if project.selected_lot or project.selected_lot_name:
        return False
    if (project.current_step or 0) > 2 or (project.completed_steps or {}).get("2"):
        return False
    if any(isinstance(l, dict) and l.get("user_label") for l in (project.lots_detectes or [])):
        return False
    from services import depot_budget
    return depot_budget.raison_de_report(db, project.organization_id, avec_file=False) is None


def _prendre_recherche_lots(db: Session, project: Project) -> bool:
    """Un seul appelant lance la recherche des lots, la première comme la reprise du filet IA : deux écrans ouverts ensemble, ou
    une analyse en cours, et la prise échoue. Elle vide le cache (état d'un cache manquant)."""
    return activite_ao.prendre(db, project.id, activite_ao.LOTS, processing_detail=_MSG_LOTS_DEPART, **_sans_lots(project))


# ─── Project CRUD ─────────────────────────────────────────────────────────────

@router.get("", response_model=List[ProjectResponse])
def list_projects(
    include_deleted: bool = False,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    q = db.query(Project).filter(Project.organization_id == user.organization_id)
    if not include_deleted:
        q = q.filter(Project.deleted_at.is_(None))
    projets = q.order_by(Project.updated_at.desc(), Project.id).all()   # ex aequo : départagés par l'identifiant (ordre stable)
    # Mes AO : unités, pièces, plan, mémoire de chaque AO, en quatre requêtes groupées (pas de N+1), filtrées par organisation.
    from services.avancement_ao import avancements_par_projet
    avancements = avancements_par_projet(db, user.organization_id, [p.id for p in projets])
    lignes = [ProjectResponse.model_validate(p) for p in projets]
    for ligne in lignes:
        ligne.avancement = avancements.get(ligne.id)
    return lignes


@router.post("", response_model=ProjectResponse)
@limiter.limit("30/minute")
def create_project(
    request: Request,
    payload: ProjectCreate,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    from services.cache import org_cache

    if not user.organization_id:
        raise HTTPException(status_code=400, detail="Ce compte n’est rattaché à aucune entreprise. Terminez votre inscription pour continuer.")
    project = Project(
        organization_id=user.organization_id,
        name=payload.name,
        maitre_ouvrage=payload.maitre_ouvrage,
        deadline=payload.deadline,
        status="brouillon",
        current_step=1,
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    org_cache.invalidate(f"dashboard_stats:{user.organization_id}")
    return project


@router.get("/{project_id}", response_model=ProjectResponse)
def get_project(project_id: str, user: User = Depends(get_auth_user), db: Session = Depends(get_db)):
    project = _get_project_or_404(project_id, user.organization_id, db)
    return project


@router.patch("/{project_id}", response_model=ProjectResponse)
def update_project(
    project_id: str,
    payload: ProjectUpdate,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    from services.audit_logger import log_action
    from services.cache import org_cache

    project = _get_project_or_404(project_id, user.organization_id, db)
    status_before = project.status

    # C14 — cycle de vie des statuts : transitions contrôlées.
    if payload.status is not None and payload.status != status_before:
        allowed = _STATUS_TRANSITIONS.get(status_before, set())
        if payload.status not in allowed:
            raise HTTPException(
                status_code=422,
                detail="Ce changement d’état n’est pas possible pour cet appel d’offres. Rechargez la page.",
            )
        # Une correction (retour de gagné/perdu à « Déposé ») garde la vraie date de dépôt.
        if payload.status == "soumis" and not (status_before in ("gagné", "perdu") and project.depose_at):
            from datetime import datetime as _datetime
            project.depose_at = _datetime.utcnow()

    for field, value in payload.model_dump(exclude_none=True, exclude={"deadline", "deadline_heure"}).items():
        setattr(project, field, value)
    remise_avant = echeance_de(project)
    if "deadline" in payload.model_fields_set:             # `null` compris : la date du dossier reprend la main
        saisir(project, payload.deadline, payload.deadline_heure)
    db.commit()
    db.refresh(project)
    remise = echeance_de(project)
    # Une date de remise et un statut changés sont datés et journalisés (avant et après, rien d'autre).
    if remise != remise_avant:
        log_action(db, user, "project.deadline", target_type="project", target_id=project_id,
                   extra={"de": remise_avant, "vers": remise})
    if project.status != status_before:                    # D16
        org_cache.invalidate(f"dashboard_stats:{user.organization_id}")
        log_action(db, user, "project.status", target_type="project", target_id=project_id,
                   extra={"de": status_before, "vers": project.status})
    return project


@router.delete("/{project_id}", status_code=204)
def delete_project(
    project_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Soft-delete: set deleted_at instead of removing rows.
    The project keeps its files and history for 30 days, then a cron may purge."""
    from datetime import datetime
    from services import journal_effacements
    from services.audit_logger import log_action

    from services.cache import org_cache

    project = _get_project_or_404(project_id, user.organization_id, db)
    project.deleted_at = datetime.utcnow()
    db.commit()
    journal_effacements.inscrire(journal_effacements.OBJET_SUPPRIME, user.organization_id, type_objet="projet",
                                 objet=project_id, quand=project.deleted_at)
    org_cache.invalidate(f"dashboard_stats:{user.organization_id}")
    log_action(
        db, user, "project.delete",
        target_type="project", target_id=project_id,
        extra={"name": project.name, "status": project.status},
    )


@router.post("/{project_id}/restore", response_model=ProjectResponse)
def restore_project(
    project_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Undo a soft-delete (within the 30-day window)."""
    from services.audit_logger import log_action

    project = (
        db.query(Project)
        .filter(
            Project.id == project_id,
            Project.organization_id == user.organization_id,
        )
        .first()
    )
    if not project:
        raise HTTPException(status_code=404, detail="Appel d’offres introuvable.")
    if not project.deleted_at:
        raise HTTPException(status_code=400, detail="Projet non supprimé")
    project.deleted_at = None
    db.commit()
    db.refresh(project)
    from services import journal_effacements
    journal_effacements.inscrire(journal_effacements.OBJET_RESTAURE, user.organization_id, type_objet="projet",
                                 objet=project_id)
    log_action(
        db, user, "project.restore",
        target_type="project", target_id=project_id,
    )
    return project


# ─── Project Documents ────────────────────────────────────────────────────────

@router.get("/{project_id}/documents", response_model=List[ProjectDocumentResponse])
def list_project_documents(
    project_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    _get_project_or_404(project_id, user.organization_id, db)
    # Le texte extrait (3,3 M caractères sur Gueux) n'est pas renvoyé : ne pas le lire.
    return (db.query(ProjectDocument)
            .options(defer(ProjectDocument.extracted_text))
            .filter(ProjectDocument.project_id == project_id).all())


def _convert_to_pdf_background(doc_id: str, file_url: str, filename: str) -> None:
    """Background task : convertit le fichier en PDF pour prévisualisation."""
    import logging as _logging
    _log = _logging.getLogger(__name__)
    try:
        from database import SessionLocal

        if not PdfConverter.can_convert(filename):
            return
        if not file_url.startswith("/uploads/"):
            return

        source_path = UPLOADS_ROOT / file_url.removeprefix("/uploads/")
        if not source_path.exists():
            _log.error("Fichier source introuvable pour conversion (pièce %s)", doc_id)
            return

        pdf_path = PdfConverter.convert_to_pdf(source_path, source_path.parent)
        if not pdf_path:
            return

        relative_pdf = pdf_path.relative_to(UPLOADS_ROOT)
        pdf_preview_url = f"/uploads/{relative_pdf}"

        db = SessionLocal()
        try:
            doc = db.query(ProjectDocument).filter(ProjectDocument.id == doc_id).first()
            if doc:
                doc.pdf_preview_url = pdf_preview_url
                db.commit()
        finally:
            db.close()
    except Exception as e:
        _log.error("Erreur conversion PDF background (pièce %s) : %s", doc_id, motif(e))


@router.post("/{project_id}/documents")
@limiter.limit("60/minute")     # une pièce par appel : un dossier de vingt fichiers séparés passait la limite à la onzième
@chronometre("depot")
async def upload_project_document(
    request: Request,
    project_id: str,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    type: str = Form("autre"),
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
) -> Any:
    """
    Stream uploads to a SpooledTemporaryFile (RAM up to 10 MB, then disk) so that
    large DCE archives never load fully into memory. Hard cap: 2 GB.
    """
    import time as _time
    _t0 = _time.monotonic()

    _get_project_or_404(project_id, user.organization_id, db)
    place = stockage.verifier_avant_depot(db, user.organization_id, request)
    # B5 : lecture seule faite -> la connexion retourne au pool pendant la réception du
    # corps (jusqu'à plusieurs minutes pour un DCE de 380 Mo). Rouverte à la première
    # écriture ; les objets déjà chargés se rechargent d'eux-mêmes.
    db.rollback()

    # ── Cheap validation: extension first, before reading any bytes ──────────
    raw_filename = nom_depose(file.filename)
    filename_lower = raw_filename.lower()
    ext = filename_lower[filename_lower.rfind("."):] if "." in filename_lower else ""
    # Mauvais type : 415, comme tous les dépôts (B8).
    if ext not in _ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=415,
            detail=f"Type de fichier non autorisé : {ext or '(aucune extension)'}. "
                   f"Formats acceptés : {_FORMATS_DCE}.",
        )

    # ── Pre-flight Content-Length check: reject obvious oversize fast ────────
    content_length_hdr = request.headers.get("content-length")
    if content_length_hdr:
        try:
            declared = int(content_length_hdr)
        except ValueError:
            declared = 0
        if declared > _MAX_UPLOAD_SIZE:
            size_mb = declared // (1024 * 1024)
            raise HTTPException(
                status_code=413,
                detail=(
                    f"Fichier trop volumineux ({size_mb} Mo, max 2 Go). "
                    "Pour les DCE > 2 Go, contactez support@synorix.tech "
                    "pour activer l'envoi par morceaux dédié aux gros marchés."
                ),
            )

    # ── Stream body into a spooled temp file with a running size cap ─────────
    spool: tempfile.SpooledTemporaryFile = tempfile.SpooledTemporaryFile(
        max_size=_UPLOAD_SPOOL_THRESHOLD, mode="w+b",
    )
    if filename_lower.endswith(".zip"):
        # Sous-phase « préparation » (relecture du multipart) : libellé publié
        # pour ne jamais laisser la barre muette entre réception et extraction.
        try:
            from services import progress_bus as _pbus
            _pbus.publish(project_id, "progress", {
                "status": "uploading", "progress": 25,
                "detail": "Préparation du fichier reçu…",
            })
        except Exception:
            pass
    try:
        total = 0
        head = b""
        while True:
            chunk = await file.read(_UPLOAD_CHUNK_SIZE)
            if not chunk:
                break
            if not head:
                head = chunk[:1024]
            total += len(chunk)
            if total > _MAX_UPLOAD_SIZE:
                size_mb = total // (1024 * 1024)
                raise HTTPException(
                    status_code=413,
                    detail=(
                        f"Fichier trop volumineux ({size_mb} Mo, max 2 Go). "
                        "Pour les DCE > 2 Go, contactez support@synorix.tech "
                        "pour activer l'envoi par morceaux dédié aux gros marchés."
                    ),
                )
            spool.write(chunk)
        # Contenu réel contrôlé (octets magiques), comme les autres dépôts (B8) :
        # un exécutable renommé .pdf ou .zip n'entre pas dans le DCE.
        if not upload_validation.sniff_matches_extension(head, ext):
            raise HTTPException(
                status_code=415,
                detail="Le contenu du fichier ne correspond pas à son extension. "
                       f"Formats acceptés : {_FORMATS_DCE}.",
            )
        file_size = total
        spool.seek(0)
        print(f"[TIMING] streamed upload: {_time.monotonic()-_t0:.2f}s ({file_size/1024/1024:.1f} MB)", flush=True)

        # ── ZIP handling — pass the spool, never load full bytes ─────────────
        if filename_lower.endswith(".zip"):
            from services import pipeline_tracker as _pt
            project = _get_project_or_404(project_id, user.organization_id, db)
            project.processing_status = "extracting_zip"
            project.processing_progress = 0
            project.processing_detail = "Extraction de l'archive..."
            db.commit()

            # Drive an "upload" pipeline so SSE subscribers see the same
            # shape as for analysis/mémoire (3 steps: uploading / zip / text).
            _pt.start_pipeline(project_id, "upload")
            # The 'uploading' step is already done by the time we get here
            # (axios delivered the body), so mark it complete and move on.
            _pt.start_step(project_id, "uploading")
            _pt.complete_step(project_id, "uploading")
            _pt.start_step(project_id, "extracting_zip")
            _pt.update_step_progress(project_id, 0.0, detail="Vérification de l'archive…")

            _t1 = _time.monotonic()
            try:
                docs, zip_warnings, dossier = await _handle_zip_upload(spool, project_id, background_tasks, db, place)
            except HTTPException as e:
                project.processing_status = "error"
                project.processing_detail = str(e.detail)
                db.commit()
                _pt.fail_pipeline(project_id, str(e.detail))
                raise
            except Exception as e:
                # R9 — tout échec NON-HTTP (disque plein, MemoryError, échec du
                # commit bulk) laissait le projet coincé 'extracting_zip' pour
                # toujours. On repasse en 'error' (relançable) et on 500 proprement.
                import logging as _logging
                _logging.getLogger(__name__).error("Extraction ZIP échouée %s", project_id, exc_info=True)
                db.rollback()
                p = db.query(Project).filter(Project.id == project_id).first()
                if p:
                    p.processing_status = "error"
                    p.processing_detail = "Échec du traitement de l'archive — réessayez."
                    db.commit()
                _pt.fail_pipeline(project_id, "zip_extraction_failed")
                raise HTTPException(
                    status_code=500,
                    detail="Échec du traitement de l'archive ZIP — réessayez.",
                ) from e
            print(f"[TIMING] _handle_zip_upload ({len(docs)} docs): {_time.monotonic()-_t1:.2f}s (total: {_time.monotonic()-_t0:.2f}s)", flush=True)

            _pt.complete_step(project_id, "extracting_zip")

            relues = _remettre_a_lire(db, [p.id for _, p in dossier.deja_la if p.id])
            docs_needing_text = [
                (d.id, d.file_name, d.type, d.file_size or 0, d.file_url or "")
                for d in docs if d.extracted_text is None
            ] + [(d.id, d.file_name, d.type, d.file_size or 0, d.file_url or "") for d in relues]
            if docs_needing_text:
                project.processing_status = "extracting_text"
                project.processing_progress = 0
                project.processing_detail = f"0/{len(docs_needing_text)} documents"
                db.commit()
                _pt.start_step(project_id, "extracting_text")
                print(f"[TIMING] launching _extract_all_parallel: {len(docs_needing_text)} docs needing text (total: {_time.monotonic()-_t0:.2f}s)", flush=True)
                threading.Thread(
                    target=_extract_all_parallel,
                    args=(project_id, docs_needing_text),
                    daemon=True,
                    # Nom stable : les tests joignent les threads "synorix-*"
                    # en fin de test (écritures DB après reset de schéma sinon).
                    name=f"synorix-extract-{project_id}",
                ).start()
            else:
                project.processing_status = "ready"
                project.processing_progress = 100
                project.processing_detail = ""
                db.commit()
                _pt.complete_pipeline(project_id)

            if docs or relues:
                _invalidate_lots_cache(project_id, db)
            _mark_step_1_complete(project, db)

            print(f"[TIMING] endpoint returning response (total: {_time.monotonic()-_t0:.2f}s)", flush=True)
            response: dict = {
                "documents": [ProjectDocumentResponse.model_validate(d) for d in docs],
                "extracted_count": len(docs),
                **dossier.constat().model_dump(),
            }
            if zip_warnings:
                response["warnings"] = zip_warnings
            return response

        # ── Single-file upload — stream spool to storage via copyfileobj ─────
        dossier = Dossier.lire(db, project_id, UPLOADS_ROOT)
        db.rollback()               # B5 : aucune connexion tenue pendant la comparaison
        deja = await asyncio.to_thread(dossier.identique, raw_filename, file_size, lambda: _relu(spool))
        project = _get_project_or_404(project_id, user.organization_id, db)
        doc = next(iter(_pieces_du_dossier(db, project_id, [deja.id])), None) if deja else None
        if doc is not None:
            dossier.deja_la.append((raw_filename, deja))
            if _remettre_a_lire(db, [doc.id]):
                _planifier_lecture(background_tasks, user.organization_id, doc)
                _invalidate_lots_cache(project_id, db)
        else:
            doc = await _create_project_document_from_stream(
                spool, file_size, raw_filename, file.content_type or "",
                type, project_id, user.organization_id, background_tasks, db, dossier,
            )
            _invalidate_lots_cache(project_id, db)
        _mark_step_1_complete(project, db)
        response = PieceDeposeeResponse(**ProjectDocumentResponse.model_validate(doc).model_dump(),
                                        **dossier.constat().model_dump())

        # C16 — coffre-fort progressif : un doc perso reconnu (URSSAF, KBIS…)
        # déclenche le bandeau « enregistrer au coffre-fort » côté front.
        from services.vault_classifier import category_for_type, detect_vault_type
        vault_type = detect_vault_type(raw_filename)
        if vault_type != "autre" and not doc.vault_prompt_dismissed:
            response.vault_suggestion = {
                "type": vault_type,
                "category": category_for_type(vault_type),
            }
        return response
    finally:
        try:
            spool.close()
        except Exception:
            pass


def _mark_step_1_complete(project: Project, db: Session) -> None:
    """Mark step 1 (upload) as complete and advance current_step to 2 if needed."""
    steps = dict(project.completed_steps or {})
    if not steps.get("1"):
        steps["1"] = True
        project.completed_steps = steps
    if project.current_step <= 1:
        project.current_step = 2
    db.commit()


@chronometre("lecture")
def _extract_all_parallel(project_id: str, docs_info: list) -> None:
    """
    2-phase parallel text extraction.

    Phase 1 (FAST — user waits):
      Pre-pass: big PDFs (>2MB) get a placeholder synchronously (no thread).
      Pool: only small files (<2MB) + key doc types go to ThreadPoolExecutor.
      Marks processing_status='ready' when done → user can continue.

    Phase 2 (BACKGROUND — user has moved on):
      Full extraction of deferred large PDFs for PDF viewer highlighting.
    """
    prises = lecture_pieces.prendre(d[0] for d in docs_info)
    try:
        phase2_docs = _extraire_phase_1(project_id, docs_info)
    finally:
        lecture_pieces.rendre(prises)
        _fin_de_lecture(project_id)
    _extraire_phase_2(project_id, phase2_docs)


def _fin_de_lecture(project_id: str) -> None:
    """L'archive est lue : l'AO redevient libre, sauf si une autre activité l'a pris entre-temps (son suivi n'est pas touché)."""
    import logging as _logging
    from database import SessionLocal
    try:
        db = SessionLocal()
        try:
            if not activite_ao.rendre(db, project_id, "extracting_text"):
                return
        finally:
            db.close()
    except Exception as exc:
        _logging.getLogger(__name__).error("Fin de lecture du dossier non enregistrée, projet %s : %s", project_id, motif(exc))
    pipeline_tracker.complete_step(project_id, "extracting_text")
    pipeline_tracker.complete_pipeline(project_id)


def _extraire_phase_1(project_id: str, docs_info: list) -> list:
    """Lit les pièces que l'utilisateur attend ; rend les gros PDF remis à la phase 2 : (identifiant, nom)."""
    import logging as _logging
    import time as _time
    from concurrent.futures import ThreadPoolExecutor, as_completed
    _log = _logging.getLogger(__name__)
    _tlog = _logging.getLogger("TIMING")

    from database import SessionLocal

    # B2 : types uniques (models/project.py) — « dpgf » / « acte_engagement »
    # ne correspondaient à aucune pièce : AE et DPGF en PDF passaient pour non-clés.
    _KEY_TYPES = TYPES_PIECES_CLES
    _500KB = 500 * 1024  # Aggressive threshold: only tiny PDFs in pool

    # ── Pre-pass: classify and immediately handle big files ───────────────
    # docs_info items: (doc_id, filename, doc_type, file_size, file_url)
    fast_docs = []     # (doc_id, file_url, filename) — submitted to thread pool
    phase2_docs = []   # (doc_id, filename) — deferred full extraction

    skipped = 0
    total_all = len(docs_info)

    db = SessionLocal()
    try:
        for doc_id, filename, doc_type, file_size, file_url in docs_info:
            lower = filename.lower()
            is_pdf = lower.endswith(".pdf")
            is_key = doc_type in _KEY_TYPES

            if is_pdf and not is_key and file_size > _500KB:
                # PDF > 500KB non-key: placeholder immediately, no thread
                doc = db.query(ProjectDocument).filter(ProjectDocument.id == doc_id).first()
                if doc and doc.extracted_text is None:
                    doc.extracted_text = f"[document volumineux - {filename}]"
                    skipped += 1
                phase2_docs.append((doc_id, filename))
            else:
                # Small PDF (<500KB), key doc (any size), or DOCX/XLSX → pool
                fast_docs.append((doc_id, file_url, filename))

        db.commit()
    finally:
        db.close()

    total_fast = len(fast_docs)
    print(
        f"[TIMING] pre-pass done: {total_all} total, "
        f"{total_fast} fast (pool), {skipped} placeholder, "
        f"{len(phase2_docs)} deferred",
        flush=True,
    )

    # Update progress: skipped files count as done
    completed_count = [skipped]
    count_lock = threading.Lock()

    # Progression intra-document (fix palier de fin à ~95 %) : les gros PDFs
    # du pool tickent PAR PAGE — fractions réelles agrégées, throttlées.
    page_fractions: dict = {}
    _last_partial_pub = [0.0]

    def _publish_partial(detail: str | None = None) -> None:
        now = _time.monotonic()
        if now - _last_partial_pub[0] < 0.3:
            return
        _last_partial_pub[0] = now
        with count_lock:
            done = completed_count[0] + sum(page_fractions.values())
        try:
            from services import pipeline_tracker as _pt
            _pt.update_step_progress(
                project_id,
                max(0.0, min(done / max(total_all, 1), 0.99)),
                detail=detail,
            )
        except Exception:
            pass

    def _update_progress(done: int) -> None:
        try:
            db_p = SessionLocal()
            try:
                project = db_p.query(Project).filter(Project.id == project_id).first()
                if project and project.processing_status == "extracting_text":
                    project.processing_progress = min(int((done / max(total_all, 1)) * 100), 99)
                    project.processing_detail = f"{done}/{total_all} documents"
                    db_p.commit()
            finally:
                db_p.close()
        except Exception:
            pass
        # SSE: publish on the in-progress upload pipeline step.
        try:
            from services import pipeline_tracker as _pt
            _pt.update_step_progress(project_id, max(0.0, min(done / max(total_all, 1), 0.99)))
        except Exception:
            pass

    _update_progress(skipped)

    def _extract_fast(doc_id: str, file_url: str, filename: str) -> None:
        """Extract text for a small file. Runs in thread pool."""
        # Libellé de sous-phase : les formats sans granularité page
        # (docx/xlsx lourds) changent au moins le libellé — jamais muet.
        try:
            from services import pipeline_tracker as _pt_label
            with count_lock:
                _done_now = completed_count[0] + sum(page_fractions.values())
            _pt_label.update_step_progress(
                project_id,
                max(0.0, min(_done_now / max(total_all, 1), 0.99)),
                detail=f"Indexation : {filename[:60]}",
            )
        except Exception:
            pass

        def _on_page(done_pages: int, total_pages: int) -> None:
            # Pas de lock ici : écriture d'une clé propre au thread,
            # et _publish_partial prend count_lock lui-même.
            page_fractions[doc_id] = done_pages / max(total_pages, 1)
            # Le libellé porte la page : un gros PDF seul en fin de
            # pool ne fait plus bouger le % — le libellé, si.
            _publish_partial(
                detail=f"Indexation : {filename[:50]} — page {done_pages}/{total_pages}")

        _extract_text_from_url_background(doc_id, file_url, filename, on_page=_on_page, retenir=True)

        with count_lock:
            completed_count[0] += 1
            done = completed_count[0]
            page_fractions.pop(doc_id, None)  # le fichier compte désormais entier
        _update_progress(done)

    # ── Phase 1: extract only small files in thread pool ─────────────────
    t0 = _time.monotonic()
    try:
        if fast_docs:
            with ThreadPoolExecutor(max_workers=8) as executor:
                futures = {
                    executor.submit(_extract_fast, *piece): piece[0]
                    for piece in fast_docs
                }
                # Pas de délai global : chaque lecture a le sien, et sortir de ce bloc attend les huit fils de toute façon.
                for future in as_completed(futures):
                    try:
                        future.result(timeout=0)  # already done from as_completed
                    except Exception as e:
                        _log.error("Fast extraction error (pièce %s): %s", futures[future], motif(e))
    except Exception as e:
        _log.error("Phase 1 failed for %s: %s", project_id, motif(e))

    elapsed = _time.monotonic() - t0
    print(f"[TIMING] Phase 1 pool done: {total_fast} files in {elapsed:.1f}s", flush=True)
    return phase2_docs


def _extraire_phase_2(project_id: str, phase2_docs: list) -> None:
    """Full extraction of deferred large PDFs (silent)."""
    import logging as _logging
    from concurrent.futures import ThreadPoolExecutor, as_completed
    from database import SessionLocal
    _log = _logging.getLogger(__name__)
    if not phase2_docs:
        return

    _log.info(f"Phase 2 starting for {project_id}: {len(phase2_docs)} large PDFs")

    def _extract_phase2(doc_id: str, filename: str) -> None:
        """Full text extraction for large PDFs (viewer highlighting)."""
        try:
            # B5 : session fermée pendant la lecture longue, rouverte pour écrire.
            db_inner = SessionLocal()
            try:
                doc = db_inner.query(ProjectDocument).filter(ProjectDocument.id == doc_id).first()
                if not doc or not doc.file_url:
                    return
                file_path = UPLOADS_ROOT / doc.file_url.removeprefix("/uploads/")
            finally:
                db_inner.close()
            if not file_path.exists():
                return
            result_text, result_pages, result_warning = _extraire_piece(file_path, filename, doc_id, retenir=True)
            db_inner = SessionLocal()
            try:
                doc = db_inner.query(ProjectDocument).filter(ProjectDocument.id == doc_id).first()
                if doc:
                    if result_text:
                        doc.extracted_text = result_text.replace("\x00", "")
                    doc.extraction_warning = result_warning
                    if result_pages is not None:
                        doc.page_count = result_pages
                    db_inner.commit()
            finally:
                db_inner.close()
        except Exception as e:
            _log.error("Phase2 extraction failed (pièce %s): %s", doc_id, motif(e))

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = {
                executor.submit(_extract_phase2, doc_id, fname): doc_id
                for doc_id, fname in phase2_docs
            }
            for future in as_completed(futures, timeout=300):
                try:
                    future.result(timeout=0)
                except Exception as e:
                    _log.warning("Phase2 error (pièce %s): %s", futures[future], motif(e))
        _log.info(f"Phase 2 done for {project_id}: {len(phase2_docs)} large PDFs")
    except TimeoutError:
        _log.warning(f"Phase 2 global timeout (300s) for {project_id}")
    except Exception as e:
        _log.error("Phase2 failed for %s: %s", project_id, motif(e))


def _extraire_piece(file_path, filename: str, doc_id: str, on_page=None, retenir: bool = False):
    """(texte, pages, avertissement) d'une pièce déposée.

    Par défaut dans le processus pdfium (extraction_processus.actif) : si la lecture est
    interrompue (délai, plafond de mémoire, plantage), la pièce est « non lisible » avec un
    avertissement qui la nomme, et elle n'est JAMAIS relue dans l'API. Les threads de l'API ne
    servent qu'avec SYNORIX_EXTRACTION_PROCESSUS=0, ou si le processus ne peut pas démarrer.
    ``retenir`` : garde les pages lues pour l'ancrage des sources (pas de relecture du PDF)."""
    import logging as _logging
    from services import extraction_processus as ep
    from services.pdfium_processus import TravailPdfiumEchoue
    from services.ai.excerpt_anchor import retenir_pages
    _log = _logging.getLogger(__name__)
    if ep.actif():
        try:
            texte, pages, avert, pages_toutes = ep.extraire_en_processus(
                str(file_path), filename, doc_id, on_page)
            if retenir and pages_toutes is not None:
                retenir_pages(str(file_path), pages_toutes)
            return texte, pages, avert
        except TravailPdfiumEchoue as e:
            if e.raison != "indisponible":
                _log.warning("Lecture interrompue (pièce %s) : %s", doc_id, e)
                return "", None, ep.avertissement_travail(filename, e)
            _log.warning("Processus pdfium indisponible (%s) : extraction dans l'API", e.detail)
    # Par le chemin : les gros fichiers sont lus au fil de l'eau, jamais chargés en entier.
    return processor.extract_ex(
        file_path, filename, on_page=on_page,
        on_pages=(lambda pages: retenir_pages(str(file_path), pages)) if retenir else None)


def _track_extraction_progress(project_id: str, total_needing_text: int) -> None:
    """Background thread: poll DB every 2s to track text extraction progress.
    Marks as ready when all docs have extracted_text set (NULL = not processed yet).
    Stall detection: if no progress for 120s, assume all background tasks finished.
    Hard timeout: 10 minutes max (large DCE with 78MB PDFs can be slow)."""
    import logging as _logging
    import time
    _logging.basicConfig(level=_logging.INFO)
    _log = _logging.getLogger(__name__)
    print(f"=== TRACKER STARTED === project={project_id}, docs_needing_text={total_needing_text}", flush=True)
    try:
        from database import SessionLocal
        poll_interval = 2  # poll every 2s for granular progress
        max_wait = 600     # 10 minutes hard timeout
        stall_max = 120    # 120s with no progress change → done
        elapsed = 0
        last_extracted = -1
        stall_time = 0

        while elapsed < max_wait:
            time.sleep(poll_interval)
            elapsed += poll_interval
            db = SessionLocal()
            try:
                project = db.query(Project).filter(Project.id == project_id).first()
                if not project or project.processing_status != "extracting_text":
                    _log.info(f"Tracker {project_id}: status changed to '{project.processing_status if project else 'N/A'}', stopping")
                    break
                total_docs = db.query(ProjectDocument).filter(
                    ProjectDocument.project_id == project_id
                ).count()
                extracted = db.query(ProjectDocument).filter(
                    ProjectDocument.project_id == project_id,
                    ProjectDocument.extracted_text.isnot(None),
                ).count()

                # Stall detection
                if extracted == last_extracted:
                    stall_time += poll_interval
                else:
                    stall_time = 0
                    last_extracted = extracted

                pct = min(int((extracted / max(total_docs, 1)) * 100), 99)
                project.processing_progress = pct
                project.processing_detail = f"{extracted}/{total_docs} documents"

                print(f"[TRACKER] {project_id}: {extracted}/{total_docs} docs, pct={pct}%, stall={stall_time}s, elapsed={elapsed}s", flush=True)

                done = extracted >= total_docs or stall_time >= stall_max
                if done:
                    project.processing_status = "ready"
                    project.processing_progress = 100
                    project.processing_detail = ""
                    db.commit()
                    _log.info(f"Tracker done for {project_id}: {extracted}/{total_docs} docs (stall={stall_time}s, elapsed={elapsed}s)")
                    break
                db.commit()
            finally:
                db.close()

        # Hard timeout fallback — always mark ready
        db = SessionLocal()
        try:
            project = db.query(Project).filter(Project.id == project_id).first()
            if project and project.processing_status == "extracting_text":
                project.processing_status = "ready"
                project.processing_progress = 100
                project.processing_detail = ""
                db.commit()
                _log.warning(f"Tracker hard timeout for {project_id} after {elapsed}s")
        finally:
            db.close()
    except Exception as e:
        _log.error("_track_extraction_progress error for %s: %s", project_id, motif(e))
        # Emergency: mark ready so frontend isn't stuck forever
        try:
            from database import SessionLocal
            db = SessionLocal()
            try:
                project = db.query(Project).filter(Project.id == project_id).first()
                if project and project.processing_status == "extracting_text":
                    project.processing_status = "ready"
                    project.processing_progress = 100
                    db.commit()
            finally:
                db.close()
        except Exception as exc:
            _log.error("Fin de lecture du dossier non enregistrée, projet %s : %s", project_id, motif(exc))


async def _create_project_document_from_stream(
    spool: IO[bytes],
    file_size: int,
    filename: str,
    content_type: str,
    form_type: str,
    project_id: str,
    org_id: str,
    background_tasks: BackgroundTasks,
    db: Session,
    dossier: Dossier,
) -> ProjectDocument:
    """Persist a file-like upload to storage without ever loading full bytes in RAM."""
    file_url = await storage.upload_stream(
        spool,
        filename,
        f"projects/{project_id}/dce",
        content_type or None,
    )

    doc_type = _detect_doc_type(filename, form_type)

    doc = ProjectDocument(
        project_id=project_id,
        type=doc_type,
        file_url=file_url,
        file_name=dossier.nom_libre(filename),
        file_size=file_size,
        extracted_text=None,
        page_count=None,
        related_lots=assign_document_lots(filename, doc_type),
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)
    dossier.proposer(filename, doc)
    _planifier_lecture(background_tasks, org_id, doc)
    return doc


def _planifier_lecture(background_tasks: BackgroundTasks, org_id: str, doc: ProjectDocument) -> None:
    piece = (doc.id, doc.file_url, doc.file_name)
    background_tasks.add_task(lecture_pieces.lire_en_fond, org_id, _extract_text_from_url_background, *piece)
    if not doc.pdf_preview_url and PdfConverter.can_convert(doc.file_name):
        background_tasks.add_task(lecture_pieces.convertir_en_fond, org_id, _convert_to_pdf_background, *piece)


def _remettre_a_lire(db: Session, ids: List[str]) -> List[ProjectDocument]:
    """Celles de ces pièces dont la lecture n'a pas abouti : leur message demande de les redéposer, un nouveau dépôt du même
    fichier les fait donc relire."""
    a_relire = (db.query(ProjectDocument).options(defer(ProjectDocument.extracted_text))
                .filter(ProjectDocument.id.in_(ids),
                        or_(ProjectDocument.extracted_text.is_(None), ProjectDocument.extraction_warning.isnot(None),
                            ProjectDocument.extracted_text.startswith("[document volumineux")))
                .all()) if ids else []
    if a_relire:
        (db.query(ProjectDocument).filter(ProjectDocument.id.in_([d.id for d in a_relire]))
         .update({"extracted_text": None, "extraction_warning": None}, synchronize_session=False))
        db.commit()
    return a_relire


@contextmanager
def _relu(flux: IO[bytes]):
    """Le fichier reçu, depuis son début ; il reste ouvert pour la suite."""
    flux.seek(0)
    yield flux


def _extract_text_from_url_background(doc_id: str, file_url: str, filename: str, on_page=None, retenir: bool = False) -> None:
    """Lit une pièce sur le disque (par son chemin, au fil de l'eau) et écrit son texte. Toute fin écrit quelque chose : un
    texte NULL veut dire « à lire », et l'écran des lots comme le lancement de l'analyse l'attendraient sans fin."""
    import logging as _logging
    from database import SessionLocal
    _log = _logging.getLogger(__name__)
    db = SessionLocal()
    try:
        a_lire = db.query(ProjectDocument.id).filter(
            ProjectDocument.id == doc_id, ProjectDocument.extracted_text.is_(None)).first()
    finally:
        db.close()          # B5 : aucune session tenue pendant la lecture
    if a_lire is None:
        return              # supprimée pendant qu'elle attendait son tour, ou déjà lue

    extracted_text, page_count = "", None
    # Jamais un texte vide enregistré en silence : la pièce porte un message visible.
    extraction_warning = (
        f"La lecture de « {filename[:80]} » n'a pas abouti — "
        "redéposez la pièce ou joignez-en une version lisible.")[:300]
    try:
        path = UPLOADS_ROOT / file_url.removeprefix("/uploads/")
        if not file_url.startswith("/uploads/"):
            # S3-backed file — extraction would need a download step we don't yet support.
            _log.warning("Extraction texte ignorée (URL non locale, pièce %s)", doc_id)
        elif not path.exists():
            _log.error("Fichier introuvable pour extraction (pièce %s)", doc_id)
        else:
            texte, page_count, extraction_warning = _extraire_piece(path, filename, doc_id, on_page=on_page, retenir=retenir)
            extracted_text = (texte or "").replace("\x00", "")
    except Exception as e:
        _log.error("Extraction texte (disque) échouée (pièce %s) : %s", doc_id, motif(e))

    try:
        db = SessionLocal()
        try:
            doc = db.query(ProjectDocument).filter(ProjectDocument.id == doc_id).first()
            if doc and doc.extracted_text is None:
                doc.extracted_text = extracted_text
                doc.extraction_warning = extraction_warning
                if page_count is not None:
                    doc.page_count = page_count
                db.commit()
        finally:
            db.close()
    except Exception as e:
        _log.error("Mise à jour DB échouée (pièce %s) : %s", doc_id, motif(e))


# Files to extract from a ZIP (AMÉLIORATION 1: added .ods)
_ZIP_ALLOWED = {".pdf", ".docx", ".xlsx", ".xlsm", ".xls", ".doc", ".ods"}
# Ignore macOS artefacts and hidden files
_ZIP_IGNORE = re.compile(r'^(__MACOSX[/\\]|\.)', re.IGNORECASE)


def _extract_zip_members(
    source,  # IO[bytes] | bytes — file-like at outer call, bytes for nested archives
    project_id: str,
    background_tasks: BackgroundTasks,
    db: Session,
    dossier: Dossier,
    warnings: List[str],
    budget: _ZipBudget,
    depth: int = 0,
) -> List[ProjectDocument]:
    """
    Core ZIP extraction (recursive — max 2 levels for nested ZIPs).

    `source` is a seekable file-like object on the outer call (so the archive
    is never fully loaded into memory) and bytes/BytesIO for nested archives.
    Members are streamed straight to disk via shutil.copyfileobj — at no point
    is the full uploaded payload held as a single bytes blob.
    """
    import logging as _logging
    import time as _time
    _log = _logging.getLogger(__name__)

    created: List[ProjectDocument] = []
    _tz0 = _time.monotonic()

    if isinstance(source, (bytes, bytearray)):
        zip_source: IO[bytes] = _io.BytesIO(source)
    else:
        zip_source = source
        try:
            zip_source.seek(0)
        except Exception:
            pass

    try:
        _verifier_annonce(zip_source, budget)   # avant que zipfile ne charge le répertoire
        zip_source.seek(0)
        zf = zipfile.ZipFile(zip_source, 'r')
    except zipfile.BadZipFile:
        if depth == 0:
            raise HTTPException(status_code=400, detail="Cette archive ZIP ne s’ouvre pas. Vérifiez le fichier, puis déposez-le de nouveau.")
        warnings.append("Archive ZIP imbriquée invalide ou corrompue (ignorée)")
        return []

    # Anti-zip-bomb (C21) : pré-check sur les métadonnées avant toute extraction.
    _check_zip_archive_budget(zf, budget)
    # S-06 : le contrôle du début a vu la taille compressée ; celui-ci voit ce que l'archive va écrire. N'y comptent ni les
    # formats laissés de côté (plans DWG, photos), ni les pièces que le dossier a sans doute déjà à l'identique : un dossier
    # redéposé n'écrit presque rien.
    presumes = {m.header_offset for m in zf.infolist()
                if dossier.presume_identique(_decode_zip_entry_name(m), m.file_size)}
    budget.prevoir(sum(m.file_size for m in zf.infolist()
                       if FilePath(m.filename).suffix.lower() in _ZIP_ALLOWED and m.header_offset not in presumes))

    import uuid as _uuid

    file_records: list[tuple[str, str, str, int]] = []  # (nom reçu, nom donné, file_url, file_size)
    prefix = f"projects/{project_id}/dce"
    _t_read = 0.0

    with zf:
        members = zf.infolist()
        _t_read = _time.monotonic() - _tz0

        # Progression par OCTETS écrits (throttlée) — le tick par fichier
        # figeait la barre pendant l'écriture d'un gros plan (83 Mo sur un
        # disque lent = plusieurs secondes muettes). Le libellé suit aussi
        # (« x/y Mo enregistrés ») : jamais de phase muette.
        real_members = [m for m in members if not m.is_dir()]
        _declared_total = max(sum(m.file_size for m in real_members), 1)
        _last_tick = 0.0

        def _tick_bytes():
            nonlocal _last_tick
            now = _time.monotonic()
            if now - _last_tick < 0.3 or depth != 0:
                return
            _last_tick = now
            try:
                from services import pipeline_tracker as _tracker
                _tracker.update_step_progress(
                    project_id,
                    min(budget.written_bytes / _declared_total, 0.99),
                    detail=f"{budget.written_bytes / 1048576:.0f} / {_declared_total / 1048576:.0f} Mo enregistrés",
                )
            except Exception:
                pass

        for member in members:
            if member.is_dir():
                continue
            _tick_bytes()

            raw_name = member.filename
            parts = raw_name.replace("\\", "/").split("/")
            if any(p.startswith("__MACOSX") or (p.startswith(".") and p not in (".", "..")) for p in parts):
                continue

            base = _decode_zip_entry_name(member)
            if not base:
                continue

            suffix = FilePath(base).suffix.lower()

            # AMÉLIORATION 2: nested ZIP — copie bornée dans un fichier temporaire
            # (RAM au plus 10 Mo, puis disque) : une archive imbriquée de plusieurs
            # centaines de Mo n'est plus lue en mémoire (bloc 2).
            if suffix == ".zip" and depth < 2:
                if member.file_size == 0:
                    continue
                try:
                    # Lecture bornée : un membre .zip qui ment sur sa taille
                    # déclarée est rejeté avant de saturer le disque.
                    with tempfile.SpooledTemporaryFile(max_size=_UPLOAD_SPOOL_THRESHOLD) as inner_buf:
                        with zf.open(member) as inner_src:
                            _copy_zip_member_bounded(inner_src, inner_buf, member.file_size, budget)
                        inner_docs = _extract_zip_members(
                            inner_buf, project_id, background_tasks, db,
                            dossier, warnings, budget, depth=depth + 1,
                        )
                    created.extend(inner_docs)
                except (ZipBombError, HTTPException):
                    raise
                except Exception as e:
                    _log.warning("Archive imbriquée non extraite (projet %s) : %s", project_id, motif(e))
                    warnings.append(f"{base} : archive imbriquée non extractible — déposez-la à part")
                continue

            # AMÉLIORATION 9: track unsupported formats for warnings
            if suffix not in _ZIP_ALLOWED:
                if suffix in (".rar", ".7z"):
                    warnings.append(
                        f"{base} : format {suffix} non supporté — convertissez en .zip"
                    )
                continue

            if member.file_size == 0:
                continue

            # Stream the member straight to disk — avoids loading huge files into RAM.
            key = f"{prefix}/{_uuid.uuid4()}-{_safe_filename(base)}"
            path = UPLOADS_ROOT / key
            try:
                deja = dossier.identique(base, member.file_size, lambda membre=member: zf.open(membre))
                if deja is not None:
                    budget.written_bytes += member.file_size      # lue en entier : la barre avance d'autant
                    dossier.deja_la.append((base, deja))
                    continue
                if member.header_offset in presumes:
                    budget.prevoir(member.file_size)
                path.parent.mkdir(parents=True, exist_ok=True)
                budget.written_paths.append(path)
                with zf.open(member) as src, open(path, "wb") as dst:
                    _copy_zip_member_bounded(
                        src, dst, member.file_size, budget, on_chunk=_tick_bytes)
            except (ZipBombError, HTTPException):
                raise
            except Exception as e:
                _log.warning("Fichier d'une archive non extrait (projet %s) : %s", project_id, motif(e))
                warnings.append(f"{base} : fichier illisible dans l’archive — déposez-le à part")
                if path.exists():
                    try:
                        path.unlink()
                    except Exception:
                        pass
                continue

            nom = dossier.nom_libre(base)
            dossier.ajouter(Piece(nom, path))
            file_records.append((base, nom, f"/uploads/{key}", member.file_size))

    _t_write = _time.monotonic() - _tz0 - _t_read
    print(f"[TIMING] ZIP stream-write: {len(file_records)} files in {_t_write:.2f}s", flush=True)

    # Bulk insert all documents — single commit
    _td0 = _time.monotonic()
    new_docs: List[ProjectDocument] = []
    for base, nom, file_url, file_size in file_records:
        doc_type = _detect_doc_type(base, "autre")
        doc = ProjectDocument(
            project_id=project_id,
            type=doc_type,
            file_url=file_url,
            file_name=nom,
            file_size=file_size,
            extracted_text=None,
            page_count=None,
            related_lots=assign_document_lots(base, doc_type),
        )
        db.add(doc)
        new_docs.append(doc)
        dossier.proposer(base, doc)
    db.commit()
    for doc in new_docs:
        db.refresh(doc)
    budget.created_doc_ids.extend(d.id for d in new_docs)
    created.extend(new_docs)
    _t_db = _time.monotonic() - _td0

    print(
        f"[TIMING] _extract_zip_members: {len(created)} files in {_time.monotonic()-_tz0:.2f}s "
        f"(read={_t_read:.2f}s, write={_t_write:.2f}s, db={_t_db:.2f}s)",
        flush=True,
    )
    return created


async def _handle_zip_upload(
    source,  # IO[bytes] (seekable) — typically a SpooledTemporaryFile
    project_id: str,
    background_tasks: BackgroundTasks,
    db: Session,
    place: Optional[stockage.Place] = None,
) -> tuple[List[ProjectDocument], List[str], Dossier]:
    """
    Extract a ZIP and create one ProjectDocument per valid file inside.
    Returns (created_docs, warnings, dossier) — le dossier dit les pièces déjà là et les noms déjà pris.

    `source` is a file-like (the streamed upload spool); members are unpacked
    to disk without ever holding the whole archive as bytes.
    """
    dossier = Dossier.lire(db, project_id, UPLOADS_ROOT)
    db.commit()   # B5 : rien en attente ; la connexion est rendue pendant l'extraction (6-20 s)
    warnings: List[str] = []
    budget = _ZipBudget(place)

    try:
        # asyncio.to_thread : 6-20 s d'IO disque synchrone (écriture des
        # membres) gelaient l'event loop uvicorn → le SSE ne livrait RIEN
        # pendant toute l'extraction (gel UI). Même piège que le SDK
        # Anthropic sous WSL2 (cf. CLAUDE.md) — jamais d'IO massif bloquant
        # dans une coroutine.
        created = await asyncio.to_thread(
            _extract_zip_members,
            source, project_id, background_tasks, db,
            dossier, warnings, budget, 0,
        )
    except Exception as e:
        # Archive refusée ou extraction interrompue : rien ne doit rester ni sur disque ni en DB.
        db.rollback()
        for path in budget.written_paths:
            try:
                path.unlink(missing_ok=True)
            except Exception:
                pass
        if budget.created_doc_ids:
            db.query(ProjectDocument).filter(
                ProjectDocument.id.in_(budget.created_doc_ids),
            ).delete(synchronize_session=False)
            db.commit()
        if isinstance(e, ZipBombError):
            raise HTTPException(status_code=413, detail=str(e))
        raise
    return created, warnings, dossier


@router.patch("/{project_id}/documents/{doc_id}", response_model=ProjectDocumentResponse)
def update_project_document(
    project_id: str,
    doc_id: str,
    payload: ProjectDocumentUpdate,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    _get_project_or_404(project_id, user.organization_id, db)
    doc = db.query(ProjectDocument).filter(
        ProjectDocument.id == doc_id,
        ProjectDocument.project_id == project_id,
    ).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document introuvable")
    if payload.type not in PROJECT_DOC_TYPES:
        raise HTTPException(status_code=422, detail="Type de pièce inconnu")
    types = {doc.type, payload.type}
    doc.type = payload.type
    # Le type décide des lots de la pièce : un cahier des charges nommé « … plans » restait « pour information » une fois
    # corrigé, et n'était jamais analysé.
    doc.related_lots = assign_document_lots(doc.file_name, doc.type)
    db.commit()
    if len(types) > 1 and types & {"rc", "ccap", "autre"}:     # les seuls types que la recherche des lots distingue
        _invalidate_lots_cache(project_id, db)
    db.refresh(doc)
    return doc


def _retirer_pieces(db: Session, project_id: str, org_id: str, pieces: List[ProjectDocument]) -> None:
    """Supprime ces pièces du dossier d'un seul tenant, avec ce que l'appelant a déjà écrit dans la transaction."""
    ids = {p.id for p in pieces}
    fichiers = [url for p in pieces for url in (p.file_url, p.pdf_preview_url) if url]
    liste_a_refaire = lacher_les_pieces(db, project_id, ids)
    db.query(ProjectDocument).filter(ProjectDocument.id.in_(ids)).delete(synchronize_session=False)
    db.commit()
    # Les fichiers APRÈS les lignes : effacés avant elles, un refus de la base laissait une pièce sans son fichier.
    for url in fichiers:
        try:
            storage.delete_local(url)
        except OSError as exc:      # il partira avec le dossier de l'AO
            logger.warning("Fichier d'une pièce supprimée resté sur le disque (projet %s) : %s", project_id, motif(exc))
    if liste_a_refaire:
        try:
            generate_checklist_from_db(db, project_id, org_id)
        except Exception as exc:    # les pièces sont bien supprimées ; « Actualiser » refait la liste
            db.rollback()
            logger.error("Liste des pièces non refaite après une suppression, projet %s : %s", project_id, motif(exc))
    # Invalidate lots cache after document removal (AMÉLIORATION 7)
    _invalidate_lots_cache(project_id, db)


def _pieces_du_dossier(db: Session, project_id: str, ids) -> List[ProjectDocument]:
    return (db.query(ProjectDocument).options(defer(ProjectDocument.extracted_text))
            .filter(ProjectDocument.project_id == project_id, ProjectDocument.id.in_(ids)).all())


@router.delete("/{project_id}/documents/{doc_id}", status_code=204)
@limiter.limit("60/minute")
def delete_project_document(
    request: Request,
    project_id: str,
    doc_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    _get_project_or_404(project_id, user.organization_id, db)
    pieces = _pieces_du_dossier(db, project_id, [doc_id])
    if not pieces:
        raise HTTPException(status_code=404, detail="Document introuvable")
    _retirer_pieces(db, project_id, user.organization_id, pieces)


@router.post("/{project_id}/documents/supprimer", status_code=204)
@limiter.limit("30/minute")
def delete_project_documents(
    request: Request,
    project_id: str,
    payload: PiecesASupprimer,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """« Tout supprimer » : les pièces que l'écran montrait, en une demande (une par pièce : trois cents pièces refaisaient
    trois cents fois la liste des lots, et une partie échouait). Celles qui n'y sont déjà plus sont ignorées."""
    _get_project_or_404(project_id, user.organization_id, db)
    pieces = _pieces_du_dossier(db, project_id, payload.pieces)
    if pieces:
        _retirer_pieces(db, project_id, user.organization_id, pieces)


@router.post("/{project_id}/documents/remplacer", status_code=204)
@limiter.limit("30/minute")
def replace_project_documents(
    request: Request,
    project_id: str,
    payload: PiecesARemplacer,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """« Remplacer l'ancienne » : la pièce ajoutée prend le nom et le type de celle qu'elle remplace, qui quitte le dossier.
    Une ancienne qui n'y est déjà plus est ignorée (demande rejouée) ; une nouvelle disparue refuse tout : l'ancienne serait
    supprimée pour rien."""
    _get_project_or_404(project_id, user.organization_id, db)
    couples = [(r.ancienne, r.nouvelle) for r in payload.remplacements]
    pieces = {d.id: d for d in _pieces_du_dossier(db, project_id, {i for couple in couples for i in couple})
              if not d.is_user_completed}
    nouvelles = {nouvelle for _, nouvelle in couples}
    if nouvelles & {ancienne for ancienne, _ in couples}:
        raise HTTPException(status_code=422, detail="Une pièce ne peut pas se remplacer elle-même.")
    if not nouvelles <= pieces.keys():
        raise HTTPException(status_code=404, detail="Document introuvable")
    retirees: List[ProjectDocument] = []
    deja_nommees: set[str] = set()
    for id_ancienne, id_nouvelle in couples:
        ancienne, nouvelle = pieces.pop(id_ancienne, None), pieces[id_nouvelle]
        if ancienne is None:
            continue
        retirees.append(ancienne)
        if id_nouvelle in deja_nommees:         # elle en remplace plusieurs : elle garde le nom de la première
            continue
        deja_nommees.add(id_nouvelle)
        nouvelle.file_name, nouvelle.type = ancienne.file_name, ancienne.type
        nouvelle.related_lots = assign_document_lots(nouvelle.file_name, nouvelle.type)
    if retirees:
        _retirer_pieces(db, project_id, user.organization_id, retirees)


@router.get("/{project_id}/processing-status")
def get_processing_status(
    project_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    project = _get_project_or_404(project_id, user.organization_id, db)

    # Try structured tracker first (analysis / memoire pipelines)
    tracked = pipeline_tracker.get_status(project_id)
    if tracked:
        return tracked

    # Fallback to legacy DB fields (upload / extraction phases)
    db_status = project.processing_status or "ready"
    db_progress = project.processing_progress or 0
    db_detail = project.processing_detail or ""

    # Map legacy DB status to structured format
    step_map = {
        "uploading":        ("Envoi des fichiers", 5),
        "extracting_zip":   ("Extraction de l'archive", 15),
        "extracting_text":  ("Extraction des documents", 10 + int(db_progress * 0.15)),
        "detecting_lots":   ("Détection des lots", 30),
        "ready":            ("Prêt", 0),
        "error":            ("Erreur", 0),
    }
    label, pct = step_map.get(db_status, (db_status, 0))

    return {
        "status": db_status,
        "progress": pct,
        "current_step": label,
        "steps": [],
        "estimated_remaining_s": 0,
        "started_at": None,
        "elapsed_s": 0,
        "pipeline_type": "legacy",
        "detail": db_detail,
    }


def _pieces_a_lire(db: Session, project: Project) -> tuple[int, int]:
    """(pièces encore à lire, pièces du dossier) ; celles que plus personne ne lit repartent, sauf pendant le dépôt d'une
    archive, dont le fil va lire les pièces lui-même."""
    en_depot = project.processing_status in activite_ao.DEPOT
    return lecture_pieces.a_lire(db, project.id, None if en_depot else _extract_text_from_url_background)


@router.get("/{project_id}/extraction-status")
def get_extraction_status(
    project_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Check how many documents have completed text extraction (phase 2).
    NULL extracted_text = not yet processed."""
    project = _get_project_or_404(project_id, user.organization_id, db)
    a_lire, total = _pieces_a_lire(db, project)
    # Audit écart #3 — les échecs de la phase différée remontent à l'UI,
    # par fichier (document scanné, corrompu, .doc ancien…).
    warned = db.query(ProjectDocument).filter(
        ProjectDocument.project_id == project_id,
        ProjectDocument.extraction_warning.isnot(None),
    ).order_by(ProjectDocument.file_name).all()
    return {
        "total": total,
        "extracted": total - a_lire,
        "ready": a_lire == 0,
        "warnings": [
            {"file_name": d.file_name, "warning": d.extraction_warning}
            for d in warned
        ],
    }


@router.get("/{project_id}/lots")
@limiter.limit("240/minute")     # relue toutes les 2 s par chaque écran ouvert, jusqu'aux lots
def detect_lots(
    request: Request,
    project_id: str,
    sans_ia: bool = Query(False, description="Lecture sans IA seulement (écran de dépôt) : le filet IA n'est jamais appelé."),
    reessayer: bool = Query(False, description="Relance une recherche qui a échoué ; sans lui, son échec est redit."),
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """
    Detect lots from uploaded documents. Fast (no AI), uses extracted text only.
    Le filet IA (au plus un appel Sonnet, sur échec objectif) ne tourne qu'à l'écran des lots, jamais avec `sans_ia=1` (écran de
    dépôt) : si le filet se serait déclenché, la réponse est `ia_necessaire` et rien n'est mis en cache comme « fait ».
    AMÉLIORATION 7: returns cached result if lots_detectes is not NULL.
    Cache is invalidated on document upload, delete or type change.
    On cache miss: launches detection in background thread, returns status immediately.
    Tant que les lots ne sont pas là, `status` dit l'activité en cours (`extracting_text`, `detecting_lots`, une analyse…) : l'écran
    relit cette route, et c'est cette relecture qui lance la recherche une fois les pièces lues.
    """
    project = _get_project_or_404(project_id, user.organization_id, db)
    # Présence seulement : les textes ne sont lus que si la détection doit tourner
    # (l'écran Lots rappelle cette route à chaque visite, lots déjà en cache).
    if not db.query(ProjectDocument.id).filter(ProjectDocument.project_id == project_id).first():
        raise HTTPException(status_code=400, detail="Aucun document déposé pour ce projet")

    # Ensure step 1 is marked complete (covers projects uploaded before this fix)
    if project.current_step <= 1:
        _mark_step_1_complete(project, db)

    def trouves() -> dict:
        lots = project.lots_detectes
        return {"lots": lots, "count": len(lots), "cached": True, "ecartes": project.lots_ecartes}

    def en_cours() -> dict:
        return {"status": project.processing_status, "progress": project.processing_progress or 0, "detail": project.processing_detail or ""}

    # ── Cache hit (AMÉLIORATION 7), sauf reprise du filet IA (3/11, A1) : plafond remis à zéro depuis, jamais depuis le dépôt ;
    #    et sauf pendant qu'une archive s'ouvre : ses pièces vont vider ce cache ──
    en_depot = project.processing_status in activite_ao.DEPOT
    if project.lots_detectes is not None and not en_depot and (sans_ia or not _reprise_lots_a_faire(db, project)):
        return trouves()

    # ── Already detecting? Return current status ──────────────────────────────
    if project.processing_status == activite_ao.LOTS:
        return en_cours()

    # ── Rien ne se cherche dans un dossier encore en lecture : un règlement au texte pas encore écrit faisait passer un marché
    #    de deux lots pour un marché unique, et ce résultat était gardé ──
    a_lire, total = _pieces_a_lire(db, project)
    if a_lire:
        return {"status": "extracting_text", "progress": 100 * (total - a_lire) // total,
                "detail": f"Synorix lit les pièces du dossier ({total - a_lire}\u00a0sur\u00a0{total})…"}
    en_lecture = {"status": "extracting_text", "progress": 0, "detail": "Synorix lit les pièces du dossier…"}
    if en_depot:
        return en_lecture

    # ── Dépôt (sans IA) : la lecture sans IA a déjà tourné et le filet reste à passer à l'écran des lots ──
    marques = project.lots_ecartes or {}
    if sans_ia and marques.get("ia_en_attente"):
        return {"lots": [], "count": 0, "cached": False, "ia_necessaire": True, "ecartes": None}

    # ── La dernière recherche a échoué sur ces mêmes pièces : l'écran, qui relit cette route, ne la relance pas en boucle ──
    if marques.get("echec") and not reessayer:
        return {"status": "error", "detail": _MSG_LOTS_ECHEC}

    if project.processing_status in activite_ao.EN_COURS:
        return {"status": project.processing_status, "progress": 0,
                "detail": "Synorix cherchera les lots dès que le travail en cours sur cet appel d’offres sera fini."}
    docs = db.query(ProjectDocument).filter(ProjectDocument.project_id == project_id).all()
    if any(d.extracted_text is None for d in docs):
        return en_lecture          # une pièce arrivée depuis le compte ci-dessus

    # Serialize document data for the background thread (avoid sharing SQLAlchemy objects)
    docs_data = [{
        "id": doc.id,
        "file_name": doc.file_name,
        "file_url": doc.file_url,
        "extracted_text": doc.extracted_text,
        "type": doc.type,
        "related_lots": doc.related_lots,
    } for doc in docs]

    # ── Cache miss: launch detection in background, une seule à la fois et jamais par-dessus une analyse ou une rédaction ──
    if not _prendre_recherche_lots(db, project):
        db.refresh(project)      # un autre écran vient de la prendre
        return trouves() if project.lots_detectes is not None else en_cours()
    threading.Thread(
        target=_run_lot_detection_background,
        args=(project_id, docs_data, str(UPLOADS_ROOT)),
        kwargs={"sans_ia": sans_ia},
        daemon=True,
        name=f"synorix-lots-{project_id}",
    ).start()

    return {"status": activite_ao.LOTS, "progress": 0, "detail": _MSG_LOTS_DEPART}


_MSG_LOTS_DEPART = "Synorix cherche les lots du dossier…"
_MSG_LOTS_ECHEC = "Les lots du dossier n’ont pas pu être repérés. Réessayez dans un instant."


def _ranger_lots(project_id: str, docs_data: list, echec: bool = False, **resultat) -> None:
    """Fin d'une recherche des lots : l'AO est libéré, et le résultat gardé si les pièces sont encore celles qui ont été lues, avec
    les mêmes types. Sinon rien n'est gardé : l'écran, qui relit la route, en lance une autre sur le dossier à jour."""
    from database import SessionLocal
    db = SessionLocal()
    try:
        # La ligne de l'AO d'abord, puis les pièces : voir `_invalidate_lots_cache`.
        project = db.query(Project).filter(Project.id == project_id).with_for_update().first()
        pieces = db.query(ProjectDocument.id, ProjectDocument.type).filter(ProjectDocument.project_id == project_id)
        if project and {(i, t) for i, t in pieces} == {(d["id"], d["type"]) for d in docs_data}:
            renommes = _lots_renommes(project)
            for lot in resultat.get("lots_detectes") or []:
                ancien = renommes.pop(lot["id"], None)
                if ancien and ancien["nom"] == lot["nom"]:      # l'acheteur a changé ce nom : c'est le nouveau qui s'affiche
                    lot["user_label"] = ancien["user_label"]
            for champ, valeur in resultat.items():
                setattr(project, champ, valeur)
            if renommes:        # leur lot n'est pas dans cette liste : ils attendent la recherche suivante
                project.lots_ecartes = {**(project.lots_ecartes or {}), "renommes": renommes}
        fin = {"etat": "error", "detail": _MSG_LOTS_ECHEC} if echec else {}
        if not activite_ao.rendre(db, project_id, activite_ao.LOTS, **fin):
            return          # une autre activité a pris l'AO : le suivi en cours est le sien
    finally:
        db.close()
    if echec:
        pipeline_tracker.fail_pipeline(project_id, _MSG_LOTS_ECHEC)
    else:
        pipeline_tracker.complete_step(project_id, "detecting_lots")
        pipeline_tracker.complete_pipeline(project_id)


@chronometre("lots")
def _run_lot_detection_background(project_id: str, docs_data: list, uploads_root_str: str, sans_ia: bool = False) -> None:
    """Background thread: run lot detection with real progress updates to DB
    AND to the SSE bus via pipeline_tracker.

    Le filet IA (au plus un appel Sonnet) : jamais avec `sans_ia` (écran de dépôt) ; sinon seulement si le plafond du jour et du
    mois de l'entreprise le permet (`depot_budget`), et son appel est compté dans ce plafond (table `couts_ia`)."""
    import logging
    _log = logging.getLogger(__name__)
    _log.info(f"Lot detection background thread started for project {project_id}")

    from database import SessionLocal
    from pathlib import Path as _Path
    from services import pipeline_tracker

    uploads_root = _Path(uploads_root_str)

    # Drive a single-step "lot_detection" pipeline so SSE subscribers see
    # the same shape as for analysis / mémoire.
    pipeline_tracker.start_pipeline(project_id, "lot_detection")
    pipeline_tracker.start_step(project_id, "detecting_lots")

    derniere_ecriture = [0.0]

    def _update_progress(pct: int, detail: str) -> None:
        """Callback: write progress to DB (legacy poll) AND push to SSE bus.
        La base n'est écrite qu'au plus toutes les 0,5 s (et toujours à partir
        de 95 %) : chaque écriture coûte une session, un SELECT et un COMMIT."""
        import time as _t
        if pct >= 95 or _t.monotonic() - derniere_ecriture[0] >= 0.5:
            derniere_ecriture[0] = _t.monotonic()
            db = SessionLocal()
            try:
                project = db.query(Project).filter(Project.id == project_id).first()
                if project and project.processing_status == "detecting_lots":
                    project.processing_progress = pct
                    project.processing_detail = detail
                    db.commit()
            except Exception as e:
                _log.warning("Lot detection progress update failed: %s", motif(e))
            finally:
                db.close()
        # SSE signal — pct is 0-100 from the detector, the step covers
        # 0-100 in pipeline_tracker so we publish ratio = pct / 100.
        try:
            pipeline_tracker.update_step_progress(project_id, max(0.0, min(pct / 100.0, 0.99)))
        except Exception:
            pass

    # Build lightweight doc-like objects for lot_detector
    class _DocProxy:
        def __init__(self, d: dict):
            self.id = d["id"]
            self.file_name = d["file_name"]
            self.file_url = d["file_url"]
            self.extracted_text = d["extracted_text"]
            self.type = d["type"]
            self.related_lots = d["related_lots"]

    doc_proxies = [_DocProxy(d) for d in docs_data]

    try:
        import time as _time
        _t0 = _time.monotonic()
        lots = lot_detector.detect(doc_proxies, uploads_root=uploads_root, on_progress=_update_progress)
        print(f"[TIMING] lot_detector.detect: {_time.monotonic()-_t0:.2f}s, {len(lots or [])} lots found", flush=True)

        # ── C3 : nombre de lots annoncé dans le RC (déterministe) ─────────────
        from services.lot_detector import extract_announced_from_docs
        from services.ai import lot_fallback
        announced = extract_announced_from_docs(doc_proxies)

        # ── C4 : filet IA (au plus UN appel Sonnet) sur échec objectif ────────
        doc_texts = {
            p.file_name: (p.extracted_text or "")
            for p in doc_proxies
            if (p.type or "autre") in ("rc", "ccap", "autre")
        }
        besoin_filet = lot_fallback.filet_necessaire(doc_texts, lots or [], announced)
        if sans_ia and besoin_filet:
            # Dépôt : aucun appel IA. Le résultat sans IA n'est PAS gardé comme « fait » (il empêcherait le filet de passer à
            # l'écran des lots) ; seul un marqueur dit que le filet reste à passer. Un dépôt ou une suppression l'efface.
            _ranger_lots(project_id, docs_data, lots_announced=announced, lots_ecartes={"ia_en_attente": True})
            return

        plafond = None
        enregistrer_appel = None
        if besoin_filet and not sans_ia:
            from services import couts_ia, depot_budget
            db = SessionLocal()
            try:
                org_id = db.query(Project.organization_id).filter(Project.id == project_id).scalar()
                plafond = depot_budget.raison_de_report(db, org_id, avec_file=False) if org_id else "jour"
            finally:
                db.close()
            if plafond is None:
                def enregistrer_appel(usage: dict) -> None:
                    """Un appel du filet : une ligne dans `couts_ia` (usage « depot_entreprise »), donc dans le plafond du jour."""
                    db_c = SessionLocal()
                    try:
                        couts_ia.enregistrer(db_c, org_id, depot_budget.USAGE, modeles.modele_pour(lot_fallback._ROLE), usage, f"lots:{project_id}")
                    except Exception as exc:            # le comptage ne casse jamais la détection
                        _log.warning(f"Filet IA lots : comptage impossible ({type(exc).__name__})")
                    finally:
                        db_c.close()
            else:
                print(f"[LOTS] filet IA non lancé : plafond atteint ({plafond})", flush=True)

        # Fantômes écartés AVANT le déclencheur IA : sinon l'écart brut
        # (fantômes inclus) déclenche ~11 s d'appel Sonnet pour rien alors
        # que le tableau RC est complet.
        lots, ia_used, ecartes = lot_fallback.finaliser_lots(
            doc_texts, lots or [], announced, ia_permise=not sans_ia and plafond is None, on_usage=enregistrer_appel)
        if ia_used:
            print(f"[LOTS] filet IA utilisé → {len(lots)} lots après fusion", flush=True)
        if ecartes["hors_liste"] or ecartes["sans_intitule"]:
            print(f"[LOTS] lots cités mais non proposés : {ecartes}", flush=True)   # comptes seuls, jamais de nom
        if plafond:
            ecartes = {**ecartes, "ia_plafond": plafond}     # l'écran des lots le dit d'une ligne sobre

        _ranger_lots(project_id, docs_data, lots_detectes=lots or [], lots_announced=announced, lots_ecartes=ecartes)

    except Exception as e:
        _log.error("Lot detection failed for %s: %s", project_id, motif(e))
        _ranger_lots(project_id, docs_data, echec=True, lots_ecartes={"echec": True})


class LotRenamePayload(BaseModel):
    user_label: str


@router.patch("/{project_id}/lots/{lot_id}/rename", response_model=ProjectResponse)
def rename_lot(
    project_id: str,
    lot_id: str,
    payload: LotRenamePayload,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Persist a user-supplied label for a lot.

    When the auto-detector returns a bare 'Lot 6' with no description, the
    UI offers an inline rename. We store the override in lots_detectes
    (JSON column) under `user_label`, leaving the original `nom` intact
    for traceability.
    """
    project = _get_project_or_404(project_id, user.organization_id, db)
    label = (payload.user_label or "").strip()
    if not label:
        raise HTTPException(status_code=400, detail="Libellé vide")
    if len(label) > 200:
        raise HTTPException(status_code=400, detail="Libellé trop long (200 caractères max)")

    # Relu sous verrou : une pièce déposée au même moment vide cette liste, l'ancienne n'est pas remise.
    db.refresh(project, with_for_update=True)
    lots = list(project.lots_detectes or [])
    found = False
    for lot in lots:
        if lot.get("id") == lot_id:
            lot["user_label"] = label
            found = True
            break
    if not found:
        raise HTTPException(status_code=404, detail="Lot introuvable")

    project.lots_detectes = lots
    # Force JSON column dirty flag so SQLAlchemy actually writes the update.
    from sqlalchemy.orm.attributes import flag_modified
    flag_modified(project, "lots_detectes")
    # If the user renamed the currently-selected lot, keep the
    # selected_lot_name in sync.
    if project.selected_lot == lot_id:
        project.selected_lot_name = label
    db.commit()
    db.refresh(project)
    return project


@router.post("/{project_id}/lots/select", response_model=ProjectResponse)
def select_lot(
    project_id: str,
    payload: LotSelectPayload,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Enregistre le lot choisi. N'avance PAS l'étape (B1) : l'étape Lots est cochée et l'AO passe à l'étape 3
    quand la lecture est effectivement lancée (POST /analyze) — un lancement en échec (pré-vol IA, quota) laisse
    l'AO sur Lots."""
    project = _get_project_or_404(project_id, user.organization_id, db)

    project.selected_lot = payload.lot_id or None
    project.selected_lot_name = abreger(payload.lot_name, 255) or None

    db.commit()
    db.refresh(project)
    return project


@router.post("/{project_id}/complete-step/{step}", response_model=ProjectResponse)
def complete_step(
    project_id: str,
    step: Annotated[int, Path(ge=1, le=7)],     # R-06 : une étape du parcours, rien d'autre (422 sinon)
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Mark a step as explicitly completed (user validation button). Advances current_step if needed."""
    project = _get_project_or_404(project_id, user.organization_id, db)

    steps = dict(project.completed_steps or {})
    steps[str(step)] = True
    project.completed_steps = steps

    if project.current_step <= step:
        project.current_step = step + 1

    db.commit()
    db.refresh(project)
    return project


@router.get("/{project_id}/go-no-go")
def get_go_no_go_score(
    project_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Heuristic Go/No-Go score (0-100) based on already-extracted data.

    No IA call — purely arithmetic on:
      • days until deadline
      • % of checklist items present
      • # of relevant references for the selected lot
      • presence of a generated mémoire technique
      • presence of a filled DPGF

    For a full IA-backed scoring we have a P1 follow-up using the
    `scoring-offres-expert` skill.
    """
    from models.checklist_item import ChecklistItem
    from models.memoire import MemoireTechnique
    from models.reference import Reference

    project = _get_project_or_404(project_id, user.organization_id, db)

    breakdown: dict[str, dict] = {}

    # 1. Time pressure (worth 25 pts)
    remise = jour_de(echeance_de(project))
    if remise:
        days = (remise - aujourdhui()).days
        if days < 0:
            time_score = 0
            time_msg = "Échéance dépassée"
        elif days <= 3:
            time_score = 5
            time_msg = f"Très court : {days} jours"
        elif days <= 7:
            time_score = 12
            time_msg = f"Court : {days} jours"
        elif days <= 14:
            time_score = 20
            time_msg = f"Faisable : {days} jours"
        else:
            time_score = 25
            time_msg = f"Confortable : {days} jours"
    else:
        time_score = 15
        time_msg = "Échéance non renseignée"
    breakdown["temps"] = {"score": time_score, "max": 25, "message": time_msg}

    # 2. Checklist completion (worth 25 pts)
    items = db.query(ChecklistItem).filter(ChecklistItem.project_id == project_id).all()
    if items:
        present = sum(1 for i in items if i.status in ("present", "non_applicable"))
        ratio = present / len(items)
        cl_score = round(ratio * 25)
        cl_msg = f"{present}/{len(items)} pièces couvertes"
    else:
        cl_score = 5
        cl_msg = "Checklist non générée"
    breakdown["checklist"] = {"score": cl_score, "max": 25, "message": cl_msg}

    # 3. References match (worth 20 pts)
    org_refs = db.query(Reference).filter(
        Reference.organization_id == user.organization_id,
        Reference.deleted_at.is_(None),
        Reference.is_reference == True,
    ).all()
    if project.selected_lot_name and org_refs:
        ranked = _rank_refs_for_score(org_refs, project.selected_lot_name)
        matched = sum(1 for r in ranked if r["matched"])
        ref_score = min(20, matched * 5)
        ref_msg = (f"{matched} références directement pertinentes" if matched > 1
                   else f"{matched} référence directement pertinente")
    elif org_refs:
        ref_score = 10
        ref_msg = f"{len(org_refs)} références au total — pas de filtre lot"
    else:
        ref_score = 0
        ref_msg = "Aucune référence renseignée"
    breakdown["references"] = {"score": ref_score, "max": 20, "message": ref_msg}

    # 4. Mémoire generated (worth 15 pts)
    memoire = (
        db.query(MemoireTechnique)
        .filter(MemoireTechnique.project_id == project_id)
        .first()
    )
    if memoire:
        breakdown["memoire"] = {"score": 15, "max": 15, "message": "Mémoire généré"}
    else:
        breakdown["memoire"] = {"score": 0, "max": 15, "message": "Mémoire non généré"}

    # 5. DPGF filled (worth 15 pts)
    if project.dpgf_remplie_url:
        check = project.dpgf_remplie_check or {}
        if check.get("valid"):
            breakdown["dpgf"] = {"score": 15, "max": 15, "message": "DPGF remplie validée"}
        else:
            breakdown["dpgf"] = {"score": 8, "max": 15, "message": "DPGF déposée mais avec warnings"}
    else:
        breakdown["dpgf"] = {"score": 0, "max": 15, "message": "DPGF non déposée"}

    total = sum(b["score"] for b in breakdown.values())

    if total >= 80:
        verdict = "GO"
        recommendation = "L'offre est prête à déposer."
    elif total >= 60:
        verdict = "GO modéré"
        recommendation = "Compléter les points faibles avant dépôt."
    elif total >= 40:
        verdict = "À RISQUE"
        recommendation = "Plusieurs blocages — repousser ou prioriser un autre AO."
    else:
        verdict = "NO-GO"
        recommendation = "Beaucoup trop de manques pour gagner — abandonner cet AO."

    return {
        "score": total,
        "verdict": verdict,
        "recommendation": recommendation,
        "breakdown": breakdown,
    }


def _rank_refs_for_score(refs, selected_lot_name: str | None):
    """Tag each ref with `matched=True` if its lot field contains keywords from
    selected_lot_name. Mirrors the scoring used in memoire_generator."""
    from services.ai.memoire_generator import _CORPS_METIER_KEYWORDS
    if not selected_lot_name:
        return [{"ref": r, "matched": False} for r in refs]
    lot_lower = selected_lot_name.lower()
    matched_kw: list[str] = []
    for kws, _file in _CORPS_METIER_KEYWORDS:
        if any(kw in lot_lower for kw in kws):
            matched_kw = kws
            break
    out = []
    for r in refs:
        ref_text = ((r.lot or "") + " " + (r.intitule or "")).lower()
        is_match = bool(matched_kw) and any(kw in ref_text for kw in matched_kw)
        out.append({"ref": r, "matched": is_match})
    return out


# R11 — source UNIQUE (filtre org + soft-delete) ; fini les 7 copies.
from services.project_access import get_owned_project as _get_project_or_404
