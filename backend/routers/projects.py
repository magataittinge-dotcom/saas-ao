import asyncio
import logging
import math
import zipfile
import re
import tempfile
import threading
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from functools import partial
from types import SimpleNamespace
from typing import IO, Annotated, List, NamedTuple, Optional, Any
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Path, Query, Request, UploadFile, File, Form
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, defer
from pydantic import BaseModel, Field

from database import get_db
from models.user import User
from models.project import PROJECT_DOC_TYPES, STATUTS_OUVERTS, TEXTE_PROVISOIRE, TYPES_GRILLES_DE_PRIX, TYPES_PIECES_CLES, TYPES_SANS_TEXTE, Project, ProjectDocument
from schemas.project import (
    DepuisLAnalyse, PiecesARemplacer, PiecesASupprimer, ProjectCreate, ProjectDocumentUpdate, ProjectResponse, ProjectUpdate, ProjetDeLaListe,
)
from schemas.document import PieceDeposeeResponse, PieceDuDossierResponse, ProjectDocumentResponse
from routers.auth import get_auth_user
from services.echeance import echeance_de, jour_de, saisir
from services.file_storage import FileStorage, _safe_filename, nom_depose
from services.heure_paris import aujourdhui
from services.document_processor import EXTENSIONS_TEXTE, DocumentProcessor
from services.pdf_converter import PdfConverter
from services.lot_detector import TYPES_QUI_DISENT_LES_LOTS, LotDetector, pieces_du_marche
from services.piece_scannee import numerisee
from services.pieces_lues import depuis_l_analyse
from services.plan_dossier import plan_enregistre
from services.pieces_recues import pieces_recues
from services.document_tagger import assign_document_lots, est_commune, lots_de_la_piece
from services import activite_ao, allotissement, ancres_projet, archive_convertie, extraction_processus, lecture_pieces, lots_au_plus, lots_consultes, piece_ecourtee, pieces_numerisees, pieces_numerotees, pipeline_tracker, points_eclaircir, titre_de_piece, type_de_piece
from services.ai import appels
from services import stockage, upload_validation
from services.checklist_builder import lacher_les_pieces, lignes_du_dossier, suivre_le_dossier
from services.chrono import chronometre
from services.journaux import motif
from services.lots_suivis import DECIDER, LotAffiche, avancer, cle_du_lot, lot_de_la_demande, memoire_du_lot, ouvrir, renommer
from services.lots_cites import EN_TETE_DE_PIECE, dit_tous_les_lots, lots_cites
from services.pieces_par_lot import TYPES_SUIVIS
from services.rangement_archive import Dossiers, lots_de, nommer
from services.texte_libre import sans_controles
from services.version_de_piece import plus_recente
from services.versions_pieces import Dossier, Piece
from pathlib import Path as FilePath

logger = logging.getLogger(__name__)
UPLOADS_ROOT = FilePath(__file__).parent.parent / "uploads"

# Upload limits — DCE archives can legitimately reach ~1.5 GB on big projects.
_ALLOWED_EXTENSIONS = {".pdf", ".docx", ".doc", ".odt", ".rtf", ".xlsx", ".xlsm", ".xls", ".ods", ".zip", ".7z", ".rar", ".png", ".jpg", ".jpeg"}
_FORMATS_DCE = "PDF, DOCX, DOC, ODT, RTF, XLSX, XLSM, XLS, ODS, ZIP, 7Z, RAR, PNG ou JPG"
_MAX_UPLOAD_SIZE = 2 * 1024 * 1024 * 1024     # 2 GB
_UPLOAD_CHUNK_SIZE = 4 * 1024 * 1024          # 4 MB per chunk
_UPLOAD_SPOOL_THRESHOLD = 10 * 1024 * 1024    # spill to disk past 10 MB

# Anti-zip-bomb (C21) — caps cumulés sur TOUTES les profondeurs d'archive.
_ZIP_MAX_FILES = 1000                              # nb max de pièces lues et d'archives ouvertes
# Tous les fichiers annoncés, ceux qui restent dehors compris : un acheteur joint parfois sa charte graphique entière (mille
# photos, des centaines de DWG, deux fois). Ils ne coûtent que leur ligne au répertoire.
_ZIP_MAX_ENTRIES = 20_000
_ZIP_MAX_TOTAL_UNCOMPRESSED = 4 * 1024 * 1024 * 1024  # 4 GB décompressés cumulés
_ZIP_MAX_RATIO = 100                               # ratio décompressé/compressé max
# Le ratio n'est vérifié qu'au-delà de ce plancher déclaré : les petites archives
# très compressibles (un .doc texte) sont légitimes et bornées par le cap absolu.
_ZIP_RATIO_MIN_DECLARED = 10 * 1024 * 1024         # 10 MB


class ZipBombError(Exception):
    """Archive détectée comme bombe de décompression — rejet 413."""


class _ZipBudget:
    """Compteurs partagés à travers la récursion des archives imbriquées,
    + traces (fichiers écrits, docs commis) pour le cleanup en cas de rejet, et ce que la barre d'avancement en dit.
    `place` : ce que l'entreprise peut encore déposer, comparé à ce que l'archive va écrire."""

    def __init__(self, place: Optional[stockage.Place] = None):
        self.files = 0
        self.entries = 0
        self.declared_bytes = 0
        self.a_ecrire = 0
        self.a_lire = 0
        self.avance = 0.0
        self.dit_le = 0.0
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

    budget.entries += len(members)
    budget.files += sum(FilePath(m.filename).suffix.lower() in (*_ZIP_ALLOWED, *_ARCHIVES) for m in members)
    if budget.files > _ZIP_MAX_FILES:
        raise ZipBombError(
            f"Archive rejetée : plus de {_ZIP_MAX_FILES} documents à lire "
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
    dizaines de Mo d'entrées vides pèserait des centaines de Mo en mémoire. Les
    plafonds de taille et de ratio sont aussi ceux de _check_zip_archive_budget,
    qui compte après l'ouverture les documents à lire."""
    from services.garde_archives import ArchiveDemesuree, annonce_archive
    try:
        fichiers, declares, compresses = annonce_archive(zip_source)
    except ArchiveDemesuree as e:
        raise ZipBombError(f"Archive rejetée : {e}.")
    if budget.entries + fichiers > _ZIP_MAX_ENTRIES:
        raise ZipBombError(
            f"Archive rejetée : plus de {_ZIP_MAX_ENTRIES} fichiers contenus "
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


# ─── Le type d'une pièce déposée ──────────────────────────────────────────────

def _detect_doc_type(filename: str, form_type: str) -> str:
    """Le type choisi au dépôt, sinon celui que dit le nom du fichier."""
    if form_type != "autre" and form_type in PROJECT_DOC_TYPES:
        return form_type
    return type_de_piece.d_apres_le_nom(filename)


# ─── ZIP filename decoding (AMÉLIORATION 4) ────────────────────────────────────

# Ce qu'une lecture dans le mauvais codage ne donne presque jamais : un accent de la casse de son mot, « 1 à 5 », « l’école », « n°3 », « RC – CCAP ».
_BAS, _HAUT = "àâäçéèêëîïôöùûüœæ", "ÀÂÄÇÉÈÊËÎÏÔÖÙÛÜŒÆ"
_DU_FRANCAIS = re.compile(
    rf"(?<=[a-z{_BAS}])[{_BAS}]|[{_BAS}](?=[a-z{_BAS}])|\bà\b|\b[{_HAUT}]|(?<=[A-Z{_HAUT}])[{_HAUT}](?![a-z{_BAS}])|(?<=\d)[àÀ]"
    rf"|(?<=[^\W\d_])’(?=[^\W\d_])|(?<=[nN\d])[°º]|°(?=\d)|(?<![a-z{_BAS}])[–—](?![a-z{_BAS}])|[«»²³]")


def _chemin_lu(member: zipfile.ZipInfo) -> str:
    """Le chemin d'un membre. Une archive n'en dit le codage que par un drapeau, souvent absent : un Mac écrit de l'UTF-8, Windows du CP850,
    d'anciennes plateformes du CP1252. Lu de travers, « Règlement.pdf » devient « R├¿glement.pdf », ou « RÞglement.pdf »."""
    if member.flag_bits & 0x800:
        return member.filename
    try:
        octets = member.filename.encode("cp437")                        # ce que zipfile a pris, faute de mieux
    except UnicodeEncodeError:
        return member.filename                                          # WinZip et WinRAR l'écrivent aussi à part, en UTF-8 : déjà lu là
    try:
        return octets.decode("utf-8")                                   # des accents écrits en CP850 ou en CP1252 n'en sont presque jamais
    except UnicodeDecodeError:
        lectures = [octets.decode(codage, errors="replace") for codage in ("cp850", "cp1252")]
        return max(lectures, key=lambda lecture: len(_DU_FRANCAIS.findall(lecture)))


def _propre(nom: str) -> str:
    """Ce nom sans les signes qu'un disque ou une adresse refuse."""
    return nom_depose(re.sub(r"_+", "_", re.sub(r'[<>:"|?*\x00-\x1f\x7f-\x9f]', "_", nom)).strip("_. "))


# Les réglages et vignettes que Windows et macOS posent dans un dossier.
_DU_SYSTEME = {"thumbs.db", "ehthumbs.db", "desktop.ini", "icon\r"}


class _Membre(NamedTuple):
    info: zipfile.ZipInfo
    place: Dossiers             # l'archive, puis ses dossiers
    nom: str
    lots: set[str]


def _cache(nom: str) -> bool:
    return nom.startswith(("__MACOSX", ".", "~$")) and nom not in (".", "..") and not nom.startswith(". ")


def _du_dossier(nom: str) -> bool:
    """« .CCTP.pdf », nommé avec un point pour passer en tête ; ni le « ._CCTP.pdf » d'un Mac, ni le « .~lock.CCTP.odt# » d'un document ouvert."""
    return nom.startswith(".") and nom[1:2] not in ("_", "~") and FilePath(nom[1:]).suffix.lower() in _ALLOWED_EXTENSIONS


def _membres(zf: zipfile.ZipFile, racine: Dossiers) -> List[_Membre]:
    """Les fichiers d'une archive, sans les fichiers cachés, ceux que le système y ajoute, ni le « ~$CCTP.docx » d'un Word resté ouvert."""
    membres = []
    for info in zf.infolist():
        *dossiers, nom = _chemin_lu(info).replace("\\", "/").split("/")
        if info.is_dir() or nom.lower() in _DU_SYSTEME or _cache(nom) and not _du_dossier(nom) or any(map(_cache, dossiers)):
            continue
        # Un chemin forgé porte des milliers de dossiers, longs de milliers de lettres : les plus proches et leur début suffisent.
        place = (*racine, *filter(None, (_propre(d[:_DOSSIER_LU]) for d in dossiers[-_DOSSIERS_LUS:])))
        nom = _propre(nom) or "fichier_sans_nom"
        membres.append(_Membre(info, place, nom, lots_de(nom, place) if FilePath(nom).suffix.lower() in _ZIP_ALLOWED else set()))
    return membres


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

@router.get("", response_model=List[ProjetDeLaListe])
def list_projects(
    include_deleted: bool = False,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    q = db.query(Project).filter(Project.organization_id == user.organization_id)
    if not include_deleted:
        q = q.filter(Project.deleted_at.is_(None))
    projets = q.order_by(Project.updated_at.desc(), Project.id).all()   # ex aequo : départagés par l'identifiant (ordre stable)
    # Mes AO : unités, pièces, plan, mémoire de chaque AO, en requêtes groupées (pas de N+1), filtrées par organisation.
    from services.avancement_ao import avancements_par_projet
    avancements = avancements_par_projet(db, user.organization_id, projets)
    lignes = [ProjetDeLaListe.model_validate(p) for p in projets]
    for ligne in lignes:
        ligne.avancement = avancements.get(ligne.id)
        questions = (ligne.infos_marche or {}).get(points_eclaircir.CLE_INFOS)
        if ligne.avancement and isinstance(questions, list) and ligne.status in STATUTS_OUVERTS:
            ligne.avancement.questions = len(questions)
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


def _reponse(db: Session, project: Project) -> ProjectResponse:
    """UN appel d'offres, tel que le rendent toutes ses routes : l'écran garde cette réponse à la place de la précédente."""
    reponse = ProjectResponse.model_validate(project)
    en_lecture, lots = depuis_l_analyse(db, project)
    reponse.depuis_l_analyse = DepuisLAnalyse(en_lecture=en_lecture, lots=lots)
    plan = plan_enregistre(db, project, cle_du_lot(project.selected_lot))
    reponse.plan_valide = plan is not None and plan.valide_le is not None
    return reponse


@router.get("/{project_id}", response_model=ProjectResponse)
def get_project(project_id: str, user: User = Depends(get_auth_user), db: Session = Depends(get_db)):
    return _reponse(db, _get_project_or_404(project_id, user.organization_id, db))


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
    return _reponse(db, project)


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
    return _reponse(db, project)


# ─── Project Documents ────────────────────────────────────────────────────────

@router.get("/{project_id}/documents", response_model=List[PieceDuDossierResponse])
def list_project_documents(
    project_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    project = _get_project_or_404(project_id, user.organization_id, db)
    # Le texte extrait (3,3 M caractères sur Gueux) n'est pas renvoyé : ne pas le lire.
    pieces = pieces_recues(db, project_id, ProjectDocument, ProjectDocument.extracted_text.is_(None)).options(
        defer(ProjectDocument.extracted_text)).all()
    reponse = [PieceDuDossierResponse(**ProjectDocumentResponse.model_validate(piece).model_dump(), en_lecture=a_lire) for piece, a_lire in pieces]
    if any(piece.en_lecture for piece in reponse):
        _pieces_a_lire(db, project)     # l'écran de dépôt attend la fin de leur lecture
    return reponse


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
    if ext in _ARCHIVES:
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
        if ext in _ARCHIVES:
            from services import pipeline_tracker as _pt
            project = _get_project_or_404(project_id, user.organization_id, db)
            project.processing_status, project.activite_lots = "extracting_zip", None
            project.processing_progress = 0
            project.processing_detail = "Ouverture du dossier…"
            db.commit()

            # Drive an "upload" pipeline so SSE subscribers see the same
            # shape as for analysis/mémoire (3 steps: uploading / zip / text).
            _pt.start_pipeline(project_id, "upload")
            # The 'uploading' step is already done by the time we get here
            # (axios delivered the body), so mark it complete and move on.
            _pt.start_step(project_id, "uploading")
            _pt.complete_step(project_id, "uploading")
            _pt.start_step(project_id, "extracting_zip")
            _pt.update_step_progress(project_id, 0.0, detail="Ouverture du dossier…")

            _t1 = _time.monotonic()
            try:
                docs, dossier = await _handle_zip_upload(spool, project_id, background_tasks, db, place, raw_filename)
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
                    detail="Échec du traitement de l'archive — réessayez.",
                ) from e
            print(f"[TIMING] _handle_zip_upload ({len(docs)} docs): {_time.monotonic()-_t1:.2f}s (total: {_time.monotonic()-_t0:.2f}s)", flush=True)

            _pt.complete_step(project_id, "extracting_zip")

            # La réponse se prépare ici : après chaque écriture ci-dessous, la base relirait les pièces une par une, et la lecture de
            # l'archive, qui démarre, en changerait le type entre-temps.
            pieces, constat = [ProjectDocumentResponse.model_validate(d) for d in docs], dossier.constat()
            relues = _remettre_a_lire(db, [p.id for _, p in dossier.deja_la if p.id])
            docs_needing_text = [*((d.id, d.file_name, d.type, d.file_size or 0, d.file_url) for d in pieces), *relues]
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
            await _suivre_les_trames(db, project_id, user.organization_id, {p.type for p in pieces})
            if docs or dossier.deja_la:
                _mark_step_1_complete(project, db)

            print(f"[TIMING] endpoint returning response (total: {_time.monotonic()-_t0:.2f}s)", flush=True)
            return {
                "documents": pieces,
                "extracted_count": len(pieces),
                **constat.model_dump(),
            }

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
            await _suivre_les_trames(db, project_id, user.organization_id, {doc.type})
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


async def _suivre_les_trames(db: Session, project_id: str, org_id: str, types: set[str]) -> None:
    """Un tableau de prix, un formulaire ou un cahier ajouté après l'analyse prend sa ligne dans la liste des pièces. `types` : ceux des ajoutées."""
    if types & TYPES_SUIVIS:
        await asyncio.to_thread(suivre_le_dossier, db, project_id, org_id)      # hors de la boucle : verrou de la liste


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
      Pre-pass: big PDFs (> 500 KB) the analysis never reads get a placeholder synchronously (no thread).
      Pool: small files + key doc types + big PDFs whose name says nothing, read now if their first pages show a key piece.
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
    _convertir_les_word(project_id)
    _extraire_phase_2(project_id, phase2_docs)


def _convertir_les_word(project_id: str) -> None:
    """Le PDF des pièces d'une archive que l'analyse cite et que l'acheteur donne en Word : sans lui, aucune page à citer ni à ouvrir."""
    from database import SessionLocal
    db = SessionLocal()
    try:
        pieces = pieces_recues(db, project_id, ProjectDocument.id, ProjectDocument.file_url, ProjectDocument.file_name).filter(
            ProjectDocument.type.in_(TYPES_PIECES_CLES), ProjectDocument.pdf_preview_url.is_(None)).order_by(ProjectDocument.file_name).all()
    finally:
        db.close()
    for piece in pieces:
        if piece.file_name.lower().endswith(EXTENSIONS_TEXTE):
            _convert_to_pdf_background(*piece)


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
    _KEY_TYPES = TYPES_PIECES_CLES | pieces_numerisees.TYPES_RECONNUS
    _500KB = 500 * 1024  # Aggressive threshold: only tiny PDFs in pool

    # ── Pre-pass: classify and immediately handle big files ───────────────
    # docs_info items: (doc_id, filename, doc_type, file_size, file_url)
    fast_docs = []     # (doc_id, file_url, filename) — submitted to thread pool
    a_regarder = []    # (doc_id, file_url, filename) — gros PDF que son nom ne dit pas : ses premières pages d'abord
    phase2_docs = []   # (doc_id, filename) — deferred full extraction
    suites = []        # (doc_id, filename, suite) — pages numérisées à reconnaître, une fois tout le reste lu

    skipped = 0
    total_all = len(docs_info)

    db = SessionLocal()
    try:
        for doc_id, filename, doc_type, file_size, file_url in docs_info:
            lower = filename.lower()
            is_pdf = lower.endswith(".pdf")
            is_key = doc_type in _KEY_TYPES

            if is_pdf and file_size > _500KB and doc_type == "autre":
                a_regarder.append((doc_id, file_url, filename))
            elif is_pdf and not is_key and file_size > _500KB:
                # PDF > 500KB non-key: placeholder immediately, no thread
                skipped += _reporter_en_phase_2(db, doc_id, filename)
                phase2_docs.append((doc_id, filename))
            else:
                # Small PDF (<500KB), key doc (any size), or DOCX/XLSX → pool
                fast_docs.append((doc_id, file_url, filename))

        db.commit()
    finally:
        db.close()

    total_fast = len(fast_docs) + len(a_regarder)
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
            # La moitié de la pièce : reconnaître ses pages numérisées, s'il y en a, fait l'autre.
            page_fractions[doc_id] = 0.5 * done_pages / max(total_pages, 1)
            # Le libellé porte la page : un gros PDF seul en fin de
            # pool ne fait plus bouger le % — le libellé, si.
            _publish_partial(
                detail=f"Indexation : {filename[:50]} — page {done_pages}/{total_pages}")

        suite = _extract_text_from_url_background(doc_id, file_url, filename, on_page=_on_page, retenir=True)
        if suite is None:
            _compter(doc_id)
        else:
            suites.append((doc_id, filename, suite))

    def _reconnaitre(doc_id: str, filename: str, suite: Callable) -> None:
        def _on_page(done_pages: int, total_pages: int) -> None:
            page_fractions[doc_id] = 0.5 + 0.5 * done_pages / max(total_pages, 1)
            _publish_partial(detail=f"Texte numérisé : {filename[:50]} — page {done_pages}/{total_pages}")

        _publish_partial(detail=f"Texte numérisé : {filename[:50]}")
        suite(on_page=_on_page)
        _compter(doc_id)

    def _compter(doc_id: str) -> None:
        with count_lock:
            completed_count[0] += 1
            done = completed_count[0]
            page_fractions.pop(doc_id, None)  # le fichier compte désormais entier
        _update_progress(done)

    def _regarder(doc_id: str, file_url: str, filename: str) -> None:
        if _a_lire_d_abord(file_url, filename):
            _extract_fast(doc_id, file_url, filename)
            return
        db_r = SessionLocal()
        try:
            _reporter_en_phase_2(db_r, doc_id, filename)
            db_r.commit()
        finally:
            db_r.close()
        phase2_docs.append((doc_id, filename))
        _compter(doc_id)

    # ── Phase 1: extract only small files in thread pool ─────────────────
    t0 = _time.monotonic()
    try:
        if fast_docs or a_regarder:
            with ThreadPoolExecutor(max_workers=8) as executor:
                futures = {
                    executor.submit(lire, *piece): piece[0]
                    for lire, pieces in ((_extract_fast, fast_docs), (_regarder, a_regarder)) for piece in pieces
                }
                # Pas de délai global : chaque lecture a le sien, et sortir de ce bloc attend les huit fils de toute façon.
                for future in as_completed(futures):
                    try:
                        future.result(timeout=0)  # already done from as_completed
                    except Exception as e:
                        _log.error("Fast extraction error (pièce %s): %s", futures[future], motif(e))
    except Exception as e:
        _log.error("Phase 1 failed for %s: %s", project_id, motif(e))

    for reste in suites:
        try:
            _reconnaitre(*reste)
        except Exception as e:
            _log.error("Pages numérisées non reconnues (pièce %s) : %s", reste[0], motif(e))

    elapsed = _time.monotonic() - t0
    print(f"[TIMING] Phase 1 pool done: {total_fast} files in {elapsed:.1f}s", flush=True)
    return phase2_docs


def _reporter_en_phase_2(db: Session, doc_id: str, filename: str) -> bool:
    """Un texte provisoire, jusqu'à la fin de sa lecture ; False : la pièce n'est plus là, ou déjà lue."""
    doc = db.query(ProjectDocument).filter(ProjectDocument.id == doc_id).first()
    if doc is None or doc.extracted_text is not None:
        return False
    doc.extracted_text = f"{TEXTE_PROVISOIRE} - {filename}]"
    return True


def _a_lire_d_abord(file_url: str, filename: str) -> bool:
    """Un gros PDF que son nom ne dit pas : ses premières pages montrent une pièce que l'analyse lit, ou leur texte est à reconnaître."""
    try:
        pages = extraction_processus.pages_pdf(UPLOADS_ROOT / file_url.removeprefix("/uploads/"), titre_de_piece.PAGES_DE_GARDE)
        return (pieces_numerisees.sans_texte(pages)
                or titre_de_piece.apres_lecture(filename, "autre", titre_de_piece.PAGE.join(pages)) in TYPES_PIECES_CLES)
    except Exception:       # sa lecture entière, en phase 2, dira pourquoi il ne se lit pas
        return False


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
                file_path, nom, type_ = UPLOADS_ROOT / doc.file_url.removeprefix("/uploads/"), doc.file_name, doc.type
            finally:
                db_inner.close()
            if not file_path.exists():
                return
            result_text, result_pages, result_warning = _extraire_piece(file_path, filename, doc_id, retenir=True)
            type_lu = titre_de_piece.apres_lecture(nom, type_, result_text)
            db_inner = SessionLocal()
            try:
                doc = db_inner.query(ProjectDocument).filter(ProjectDocument.id == doc_id).first()
                if doc:
                    if result_text:
                        doc.extracted_text = sans_controles(result_text)
                    doc.extraction_warning = result_warning
                    if result_pages is not None:
                        doc.page_count = result_pages
                    piece_ecourtee.noter(doc)
                    _ranger_sous(db_inner, doc, type_lu if doc.type == type_ else doc.type)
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


def _remettre_a_lire(db: Session, ids: List[str]) -> List[tuple[str, str, str, int, str]]:
    """Celles de ces pièces dont la lecture n'a pas abouti, telles que `_extract_all_parallel` les attend : leur message demande de
    les redéposer, un nouveau dépôt du même fichier les fait donc relire. Le texte d'une pièce numérisée, lui, est déjà reconnu."""
    a_relire = [(ident, nom, type_, taille or 0, url or "") for ident, nom, type_, taille, url, dit in db.query(
        ProjectDocument.id, ProjectDocument.file_name, ProjectDocument.type, ProjectDocument.file_size, ProjectDocument.file_url,
        ProjectDocument.extraction_warning).filter(
            ProjectDocument.id.in_(ids),
            or_(ProjectDocument.extracted_text.is_(None), ProjectDocument.extraction_warning.isnot(None),
                ProjectDocument.extracted_text.startswith(TEXTE_PROVISOIRE)))
                if not pieces_numerisees.reconnue(dit)] if ids else []
    if a_relire:
        (db.query(ProjectDocument).filter(ProjectDocument.id.in_([ident for ident, *_ in a_relire]))
         .update({"extracted_text": None, "empreinte_texte": None, "extraction_warning": None}, synchronize_session=False))
        db.commit()
    return a_relire


@contextmanager
def _relu(flux: IO[bytes]):
    """Le fichier reçu, depuis son début ; il reste ouvert pour la suite."""
    flux.seek(0)
    yield flux


def _ranger_sous(db: Session, doc: ProjectDocument, type_: str) -> None:
    """Enregistre la pièce sous ce type, avec ce que l'appelant y a déjà écrit, puis ce que ce type et ce texte changent au dossier : ses
    lots à chercher, sa ligne dans la liste des pièces."""
    types, lots = {doc.type, type_}, doc.related_lots
    doc.type = type_
    # Le type décide des lots de la pièce : un cahier des charges nommé « … plans » restait « pour information » une fois
    # corrigé, et n'était jamais analysé.
    doc.related_lots = lots_de_la_piece(doc)
    if (connus := doc.project.lots_detectes) and not doc.is_user_completed:
        garde = func.substr(ProjectDocument.extracted_text, 1, EN_TETE_DE_PIECE).label("extracted_text")        # des voisines, la page de garde suffit
        voisines = pieces_recues(db, doc.project_id, ProjectDocument.id, ProjectDocument.type, ProjectDocument.file_name, ProjectDocument.related_lots, garde)
        doc.related_lots = pieces_numerotees.dans_sa_serie(doc, voisines, connus)
    retypee = len(types) > 1
    project_id, org_id = doc.project_id, doc.project.organization_id if retypee or lots != doc.related_lots else None
    db.commit()
    if retypee and types & TYPES_QUI_DISENT_LES_LOTS:
        _invalidate_lots_cache(project_id, db)
    if org_id and types & TYPES_SUIVIS:
        suivre_le_dossier(db, project_id, org_id)


def _extract_text_from_url_background(doc_id: str, file_url: str, filename: str, on_page=None, retenir: bool = False) -> Callable | None:
    """Lit une pièce sur le disque (par son chemin, au fil de l'eau) et écrit son texte. Toute fin écrit quelque chose : un
    texte NULL veut dire « à lire », et l'écran des lots comme le lancement de l'analyse l'attendraient sans fin.
    Des pages y sont numérisées : rien n'est encore écrit, et l'appelant reçoit ce qui reste à jouer (`on_page` facultatif)."""
    import logging as _logging
    from database import SessionLocal
    _log = _logging.getLogger(__name__)
    db = SessionLocal()
    try:
        a_lire = db.query(ProjectDocument.file_name, ProjectDocument.type).filter(
            ProjectDocument.id == doc_id, ProjectDocument.extracted_text.is_(None)).first()
    finally:
        db.close()          # B5 : aucune session tenue pendant la lecture
    if a_lire is None:
        return None         # supprimée pendant qu'elle attendait son tour, ou déjà lue

    # Jamais un texte vide enregistré en silence : la pièce porte un message visible.
    lue = pieces_numerisees.Lue("", None, (
        f"La lecture de « {filename[:80]} » n'a pas abouti — "
        "redéposez la pièce ou joignez-en une version lisible.")[:300])
    try:
        path = UPLOADS_ROOT / file_url.removeprefix("/uploads/")
        if not file_url.startswith("/uploads/"):
            # S3-backed file — extraction would need a download step we don't yet support.
            _log.warning("Extraction texte ignorée (URL non locale, pièce %s)", doc_id)
        elif not path.exists():
            _log.error("Fichier introuvable pour extraction (pièce %s)", doc_id)
        else:
            lue = pieces_numerisees.Lue(*_extraire_piece(path, filename, doc_id, on_page=on_page, retenir=retenir))
            if numerisees := pieces_numerisees.pages_a_reconnaitre(path, filename, a_lire.type, lue):
                return partial(_reconnaitre_et_ecrire, doc_id, path, a_lire, lue, numerisees, retenir)
    except Exception as e:
        _log.error("Extraction texte (disque) échouée (pièce %s) : %s", doc_id, motif(e))
    _ecrire_la_lecture(doc_id, a_lire, lue)
    return None


def _reconnaitre_et_ecrire(doc_id: str, path: FilePath, avant, lue: pieces_numerisees.Lue, numerisees: list[int], retenir: bool,
                           on_page=None) -> None:
    try:
        lue = pieces_numerisees.lire(path, *avant, lue, numerisees,
                                     lambda copie: _extraire_piece(copie, avant.file_name, doc_id, retenir=retenir), on_page)
    finally:
        _ecrire_la_lecture(doc_id, avant, lue)


def _ecrire_la_lecture(doc_id: str, avant, lue: pieces_numerisees.Lue) -> None:
    """`avant` : le nom et le type de la pièce quand sa lecture a commencé."""
    import logging as _logging
    from database import SessionLocal
    _log = _logging.getLogger(__name__)
    ecrite, texte, type_lu = False, sans_controles(lue.texte or ""), avant.type
    try:
        type_lu = titre_de_piece.apres_lecture(*avant, texte)
    except Exception as e:
        _log.error("Type d'une pièce non cherché dans son texte (pièce %s) : %s", doc_id, motif(e))
    try:
        db = SessionLocal()
        try:
            doc = db.query(ProjectDocument).filter(ProjectDocument.id == doc_id).first()
            if doc and doc.extracted_text is None:
                doc.extracted_text = texte
                doc.extraction_warning = lue.avertissement
                if lue.pages is not None:
                    doc.page_count = lue.pages
                piece_ecourtee.noter(doc)
                if lue.copie is not None:
                    doc.pdf_preview_url = f"/uploads/{lue.copie.relative_to(UPLOADS_ROOT)}"
                elif doc.file_name.lower().endswith(".pdf"):
                    doc.pdf_preview_url = None          # une copie lisible d'une lecture passée
                _ranger_sous(db, doc, type_lu if doc.type == avant.type else doc.type)      # changé entre-temps : c'est le client
                ecrite = True
        finally:
            db.close()
    except Exception as e:
        _log.error("Mise à jour DB échouée (pièce %s) : %s", doc_id, motif(e))
    if lue.copie is not None and not ecrite:        # la pièce a quitté le dossier entre-temps
        lue.copie.unlink(missing_ok=True)


_ZIP_ALLOWED = {".pdf", ".docx", ".doc", ".odt", ".rtf", ".xlsx", ".xlsm", ".xls", ".ods"}
_ARCHIVES = {".zip", *archive_convertie.EXTENSIONS}
_DOSSIERS_LUS, _DOSSIER_LU = 8, 120      # par chemin ; lettres


class _Extrait(NamedTuple):
    """Un fichier de l'archive, compté une fois : le nom reçu, tous les endroits où elle le range, et où il est écrit ("" : le dossier
    l'avait déjà)."""
    nom: str
    places: List[Dossiers]
    url: str = ""
    octets: int = 0


def _extract_zip_members(
    source: IO[bytes],
    project_id: str,
    background_tasks: BackgroundTasks,
    db: Session,
    dossier: Dossier,
    budget: _ZipBudget,
    archive: str = "",
) -> List[ProjectDocument]:
    """Écrit au disque les fichiers de l'archive de ce nom, puis crée leurs pièces d'un seul tenant : le nom de chacune dépend de
    toutes les autres (`services/rangement_archive.py`)."""
    import time as _time
    debut = _time.monotonic()
    extraits: dict[Piece, _Extrait] = {}
    try:
        with _en_zip(source, FilePath(archive).suffix.lower(), project_id, budget) as ouverte:
            _deballer(ouverte, project_id, dossier, budget, extraits, (FilePath(archive).stem,))
    except archive_convertie.ArchiveNonOuverte as e:
        constat = "est protégée par un mot de passe" if e.raison == "protegee" else "ne s’ouvre pas ici"
        raise HTTPException(status_code=400, detail=f"Cette archive {constat}. Décompressez-la sur votre appareil, puis déposez le "
                                                    "dossier obtenu.")
    if not extraits and not dossier.ecartes:
        dossier.ecarter(archive, "vide")

    docs: List[ProjectDocument] = []
    for extrait, (nom, type_) in zip(extraits.values(), nommer([(e.nom, e.places) for e in extraits.values()])):
        if not extrait.url:
            continue
        docs.append(ProjectDocument(
            project_id=project_id, type=type_, file_url=extrait.url, file_name=dossier.nom_libre(nom), file_size=extrait.octets,
            related_lots=assign_document_lots(nom, type_)))
        dossier.proposer(nom, docs[-1])
    db.add_all(docs)
    db.flush()
    ids = [d.id for d in docs]
    db.commit()
    budget.created_doc_ids.extend(ids)
    db.query(ProjectDocument).filter(ProjectDocument.id.in_(ids)).all()     # relues en une requête, pas une par pièce
    print(f"[TIMING] _extract_zip_members: {len(docs)} files in {_time.monotonic() - debut:.2f}s", flush=True)
    return docs


@contextmanager
def _en_zip(source: IO[bytes], extension: str, project_id: str, budget: _ZipBudget) -> Iterator[IO[bytes]]:
    """L'archive telle que `_deballer` la lit : un .7z ou un .rar est d'abord rouvert comme un ZIP, sous les mêmes plafonds."""
    if extension not in archive_convertie.EXTENSIONS:
        yield source
        return
    poids = source.seek(0, 2)
    plafond = min(_ZIP_MAX_TOTAL_UNCOMPRESSED - budget.declared_bytes, max(_ZIP_RATIO_MIN_DECLARED, _ZIP_MAX_RATIO * poids))
    disque = budget.place.disque - budget.a_ecrire - poids if budget.place is not None else math.inf      # l'archive y est copiée, le temps de l'ouvrir
    try:
        with archive_convertie.en_zip(source, max(1, int(min(plafond, disque))),
                                      pendant=lambda octets: _avancer(project_id, budget, ouverts=octets)) as ouverte:
            if budget.place is not None:        # le temps de la lire, ce ZIP prend sa part du disque
                budget.place = replace(budget.place, disque=budget.place.disque - ouverte.seek(0, 2))
            yield ouverte
    except archive_convertie.ArchiveNonOuverte as e:
        if e.raison == "attente":
            raise HTTPException(status_code=503, detail="Cette archive n’a pas pu être ouverte tout de suite. Déposez-la de nouveau dans une minute.")
        if e.raison == "demesuree":
            if disque < plafond:
                budget.place.verifier(math.inf)
            raise ZipBombError("Archive rejetée : une fois ouverte, elle est trop lourde. Décompressez-la sur votre appareil, puis déposez "
                               "les pièces du marché.")
        raise


def _avancer(project_id: str, budget: _ZipBudget, ouverts: Optional[int] = None) -> None:
    """La barre suit les OCTETS écrits, au plus trois fois par seconde : un tick par fichier la figeait pendant l'écriture d'un gros
    plan (83 Mo sur un disque lent). Le libellé suit aussi : jamais de phase muette."""
    import time as _time
    maintenant = _time.monotonic()
    if maintenant - budget.dit_le < 0.3:
        return
    budget.dit_le = maintenant
    budget.avance = max(budget.avance, min(budget.written_bytes / max(budget.a_lire, 1), 0.99))     # une archive de plus : sans reculer
    detail = (f"{budget.written_bytes / 1048576:.0f} / {budget.a_lire / 1048576:.0f} Mo enregistrés" if ouverts is None
              else f"Ouverture de l’archive, {ouverts / 1048576:.0f} Mo")
    try:
        pipeline_tracker.update_step_progress(project_id, budget.avance, detail=detail)
    except Exception:
        pass


def _deballer(
    source: IO[bytes],
    project_id: str,
    dossier: Dossier,
    budget: _ZipBudget,
    extraits: dict[Piece, _Extrait],
    racine: Dossiers,
    profondeur: int = 0,
) -> None:
    """Écrit au disque les fichiers d'une archive et de celles qu'elle contient (deux niveaux), au fil de l'eau : jamais un fichier
    entier en mémoire."""
    try:
        source.seek(0)
        _verifier_annonce(source, budget)       # avant que zipfile ne charge le répertoire
        source.seek(0)
        zf = zipfile.ZipFile(source)
    except zipfile.BadZipFile:
        if profondeur:
            raise
        raise HTTPException(status_code=400, detail="Cette archive ZIP ne s’ouvre pas. Vérifiez le fichier, puis déposez-le de nouveau.")

    with zf:
        # Anti-zip-bomb (C21) : pré-check sur les métadonnées avant toute extraction.
        _check_zip_archive_budget(zf, budget)
        membres = _membres(zf, racine)
        # S-06 : le contrôle du début a vu la taille compressée ; celui-ci voit ce que l'archive va écrire. N'y comptent ni les
        # formats laissés de côté (plans DWG, photos), ni les pièces que le dossier a sans doute déjà à l'identique : un dossier
        # redéposé n'écrit presque rien.
        presumes = {m.info.header_offset for m in membres if dossier.presume_identique(m.nom, m.info.file_size, m.lots)}
        budget.prevoir(sum(m.info.file_size for m in membres
                           if FilePath(m.nom).suffix.lower() in _ZIP_ALLOWED and m.info.header_offset not in presumes))

        budget.a_lire += sum(m.info.file_size for m in membres if FilePath(m.nom).suffix.lower() in (*_ZIP_ALLOWED, *_ARCHIVES))
        avancer = partial(_avancer, project_id, budget)

        for info, place, nom, lots in membres:
            avancer()
            extension = FilePath(nom).suffix.lower()
            if extension not in _ZIP_ALLOWED and (extension not in _ARCHIVES or extension != ".zip" and not archive_convertie.disponible()):
                dossier.ecarter(nom, "format")
                continue
            if info.file_size == 0:
                dossier.ecarter(nom, "vide")
                continue

            # Archive imbriquée : copie bornée dans un fichier temporaire (RAM au plus 10 Mo, puis disque). Un membre qui ment sur
            # sa taille déclarée est rejeté avant de saturer le disque.
            if extension in _ARCHIVES:
                if profondeur == 2:
                    dossier.ecarter(nom, "illisible")
                    continue
                try:
                    with tempfile.SpooledTemporaryFile(max_size=_UPLOAD_SPOOL_THRESHOLD) as dedans:
                        with zf.open(info) as src:
                            _copy_zip_member_bounded(src, dedans, info.file_size, budget, on_chunk=avancer)
                        with _en_zip(dedans, extension, project_id, budget) as ouverte:
                            _deballer(ouverte, project_id, dossier, budget, extraits, (*place, FilePath(nom).stem), profondeur + 1)
                except (ZipBombError, HTTPException):
                    raise
                except Exception as e:
                    logger.warning("Archive imbriquée non extraite (projet %s) : %s", project_id, motif(e))
                    dossier.ecarter(nom, "illisible")
                continue

            cle = f"projects/{project_id}/dce/{uuid.uuid4()}-{_safe_filename(nom)}"
            chemin = UPLOADS_ROOT / cle
            try:
                deja = dossier.identique(nom, info.file_size, lambda info=info: zf.open(info), lots)
                if deja is not None:
                    budget.written_bytes += info.file_size      # lue en entier : la barre avance d'autant
                    dossier.deja_la.append((nom, deja))
                    extraits.setdefault(deja, _Extrait(nom, [])).places.append(place)
                    continue
                if info.header_offset in presumes:
                    budget.prevoir(info.file_size)
                chemin.parent.mkdir(parents=True, exist_ok=True)
                budget.written_paths.append(chemin)
                with zf.open(info) as src, open(chemin, "wb") as dst:
                    _copy_zip_member_bounded(src, dst, info.file_size, budget, on_chunk=avancer)
            except (ZipBombError, HTTPException):
                raise
            except Exception as e:
                logger.warning("Fichier d'une archive non extrait (projet %s) : %s", project_id, motif(e))
                dossier.ecarter(nom, "illisible")
                try:
                    chemin.unlink(missing_ok=True)
                except OSError:
                    pass
                continue
            extraits[dossier.recevoir(nom, chemin)] = _Extrait(nom, [place], f"/uploads/{cle}", info.file_size)


async def _handle_zip_upload(
    source,  # IO[bytes] (seekable) — typically a SpooledTemporaryFile
    project_id: str,
    background_tasks: BackgroundTasks,
    db: Session,
    place: Optional[stockage.Place] = None,
    nom: str = "",
) -> tuple[List[ProjectDocument], Dossier]:
    """
    Extract a ZIP and create one ProjectDocument per valid file inside.
    Returns (created_docs, dossier) — le dossier dit les pièces déjà là, les noms déjà pris et les fichiers laissés dehors.

    `source` is a file-like (the streamed upload spool); members are unpacked
    to disk without ever holding the whole archive as bytes.
    """
    dossier = Dossier.lire(db, project_id, UPLOADS_ROOT)
    db.commit()   # B5 : rien en attente ; la connexion est rendue pendant l'extraction (6-20 s)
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
            dossier, budget, nom,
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
    return created, dossier


@router.patch("/{project_id}/documents/{doc_id}", response_model=ProjectDocumentResponse)
@limiter.limit("60/minute")
def update_project_document(
    request: Request,
    project_id: str,
    doc_id: str,
    payload: ProjectDocumentUpdate,
    background_tasks: BackgroundTasks,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    _get_project_or_404(project_id, user.organization_id, db)
    doc = pieces_recues(db, project_id).filter(ProjectDocument.id == doc_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document introuvable")
    if payload.type not in PROJECT_DOC_TYPES:
        raise HTTPException(status_code=422, detail="Type de pièce inconnu")
    _ranger_sous(db, doc, payload.type)
    if pieces_numerisees.a_relire(payload.type, doc.extraction_warning) and _remettre_a_lire(db, [doc.id]):
        _planifier_lecture(background_tasks, user.organization_id, doc)
    db.refresh(doc)
    return doc


def _retirer_pieces(db: Session, project_id: str, org_id: str, pieces: List[ProjectDocument]) -> None:
    """Supprime ces pièces du dossier d'un seul tenant, avec ce que l'appelant a déjà écrit dans la transaction."""
    ids = {p.id for p in pieces}
    recues = any(not p.is_user_completed for p in pieces)
    fichiers = [url for p in pieces for url in (p.file_url, p.pdf_preview_url) if url]
    liste_a_refaire = lacher_les_pieces(db, project_id, ids)
    ancres_projet.oublier(db, project_id, ids)
    db.query(ProjectDocument).filter(ProjectDocument.id.in_(ids)).delete(synchronize_session=False)
    db.commit()
    # Les fichiers APRÈS les lignes : effacés avant elles, un refus de la base laissait une pièce sans son fichier.
    for url in fichiers:
        try:
            storage.delete_local(url)
        except OSError as exc:      # il partira avec le dossier de l'AO
            logger.warning("Fichier d'une pièce supprimée resté sur le disque (projet %s) : %s", project_id, motif(exc))
    if liste_a_refaire:
        suivre_le_dossier(db, project_id, org_id)
    # Invalidate lots cache after document removal (AMÉLIORATION 7) ; un formulaire rempli n'en a jamais donné aucun
    if recues:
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
    """« Remplacer l'ancienne » : la pièce ajoutée prend le nom et le type de celle qu'elle remplace, qui quitte le dossier. « RC modifié.pdf »
    garde son nom : l'acheteur l'appelle ainsi, et la liste montre laquelle est restée. Ce qui citait l'ancienne la cite.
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
        # « CCTP - Lot 2.pdf », venu d'une archive, qui remplace « CCTP.pdf » : son nom en dit plus, il le garde.
        if plus_recente(nouvelle.file_name, ancienne.file_name):
            ancres_projet.citer(db, project_id, ancienne.file_name, nouvelle.file_name)
        elif lots_cites(ancienne.file_name) or not lots_cites(nouvelle.file_name):
            nouvelle.file_name = ancienne.file_name
        nouvelle.type = ancienne.type
        nouvelle.related_lots = lots_de_la_piece(nouvelle)
        if est_commune(nouvelle.related_lots) and not dit_tous_les_lots(nouvelle.file_name):
            nouvelle.related_lots = ancienne.related_lots       # « DPGF03_V2.xlsx » remplace « DPGF03_Façades.xlsx », rattachée au lot 3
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
        "extracting_zip":   ("Ouverture du dossier", 15),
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
    warned = [d for d in pieces_recues(db, project_id).filter(ProjectDocument.extraction_warning.isnot(None)).order_by(ProjectDocument.file_name)
              if pieces_numerisees.a_dire(d.type, d.extraction_warning)]
    return {
        "total": total,
        "extracted": total - a_lire,
        "ready": a_lire == 0,
        "warnings": [
            {"file_name": d.file_name, "warning": d.extraction_warning, "detail": pieces_numerisees.detail(d.extraction_warning),
             "analysee": d.type not in TYPES_SANS_TEXTE}
            for d in warned if not numerisee(d.extraction_warning)
        ],
        "numerisees": [
            {"file_name": d.file_name, "detail": pieces_numerisees.detail(d.extraction_warning)}
            for d in warned if numerisee(d.extraction_warning)
        ],
        "ecourtees": [
            {"file_name": nom, "detail": dit}
            for nom, type_, pages, controle in pieces_recues(
                db, project_id, ProjectDocument.file_name, ProjectDocument.type, ProjectDocument.page_count, ProjectDocument.controle,
            ).filter(ProjectDocument.controle.isnot(None)).order_by(ProjectDocument.file_name)
            if (dit := piece_ecourtee.detail(type_, pages, controle))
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
    Le filet IA (au plus un appel au modèle, sur échec objectif) ne tourne qu'à l'écran des lots, jamais avec `sans_ia=1` (écran de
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
    if not pieces_recues(db, project_id, ProjectDocument.id).first():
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
    docs = pieces_recues(db, project_id).all()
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
        pieces = pieces_recues(db, project_id, ProjectDocument.id, ProjectDocument.type)
        if project and {(i, t) for i, t in pieces} == {(d["id"], d["type"]) for d in docs_data}:
            renommes = _lots_renommes(project)
            for lot in resultat.get("lots_detectes") or []:
                ancien = renommes.pop(lot["id"], None)
                if ancien and ancien["nom"] == lot["nom"]:      # l'acheteur a changé ce nom : c'est le nouveau qui s'affiche
                    lot["user_label"] = ancien["user_label"]
            for champ, valeur in resultat.items():
                setattr(project, champ, valeur)
            for piece, siens in pieces_numerotees.attacher([SimpleNamespace(**d) for d in docs_data], project.lots_detectes).items():
                db.query(ProjectDocument).filter(ProjectDocument.id == piece).update({"related_lots": siens}, synchronize_session=False)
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

    Le filet IA (au plus un appel au modèle) : jamais avec `sans_ia` (écran de dépôt) ; sinon seulement si le plafond du jour et du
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
        du_marche = pieces_du_marche(doc_proxies)
        announced = extract_announced_from_docs(du_marche)

        # ── C4 : filet IA (au plus UN appel au modèle) sur échec objectif ─────
        doc_texts = {
            p.file_name: (p.extracted_text or "")
            for p in du_marche
            if (p.type or "autre") in TYPES_QUI_DISENT_LES_LOTS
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
                        couts_ia.enregistrer(db_c, org_id, depot_budget.USAGE, appels.modele_de(usage, lot_fallback._ROLE), usage, f"lots:{project_id}")
                    except Exception as exc:            # le comptage ne casse jamais la détection
                        _log.warning(f"Filet IA lots : comptage impossible ({type(exc).__name__})")
                    finally:
                        db_c.close()
            else:
                print(f"[LOTS] filet IA non lancé : plafond atteint ({plafond})", flush=True)

        # Fantômes écartés AVANT le déclencheur IA : sinon l'écart brut
        # (fantômes inclus) déclenche ~11 s d'appel au modèle pour rien alors
        # que le tableau RC est complet.
        lots, ia_used, ecartes = lot_fallback.finaliser_lots(
            doc_texts, lots or [], announced, ia_permise=not sans_ia and plafond is None, on_usage=enregistrer_appel)
        if ia_used:
            print(f"[LOTS] filet IA utilisé → {len(lots)} lots après fusion", flush=True)
        if ecartes["hors_liste"] or ecartes["sans_intitule"]:
            print(f"[LOTS] lots cités mais non proposés : {ecartes}", flush=True)   # comptes seuls, jamais de nom
        if plafond:
            ecartes = {**ecartes, "ia_plafond": plafond}     # l'écran des lots le dit d'une ligne sobre
        if len(lots or []) > 1 and (dites := allotissement.desaccord(doc_proxies)):
            ecartes = {**ecartes, "non_alloti": {"selon": dites[0].piece, "lots_selon": dites[1].piece}}
        if ailleurs := lots_consultes.marquer(du_marche, lots or []):
            ecartes = {**ecartes, "autre_consultation": ailleurs}
        if limite := lots_au_plus.lots_au_plus(du_marche, sum(not lot.get("hors_consultation") for lot in lots or [])):
            ecartes = {**ecartes, "lots_au_plus": limite}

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
    if not renommer(project, lot_id, label):
        raise HTTPException(status_code=404, detail="Lot introuvable")
    db.commit()
    db.refresh(project)
    return _reponse(db, project)


@router.post("/{project_id}/lots/select", response_model=ProjectResponse)
@limiter.limit("30/minute")
def select_lot(
    request: Request,
    project_id: str,
    payload: LotSelectPayload,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Ouvre un lot, avec son avancée, son acte d'engagement et son tableau de prix. Un lot jamais analysé s'ouvre sur l'étape
    Lots (B1) : elle est cochée quand la lecture est effectivement lancée (POST /analyze)."""
    project = _get_project_or_404(project_id, user.organization_id, db)
    db.refresh(project, with_for_update=True)
    autre = ouvrir(project, payload.lot_id, payload.lot_name)
    db.commit()
    if autre:
        suivre_le_dossier(db, project_id, user.organization_id)
    db.refresh(project)
    return _reponse(db, project)


@router.post("/{project_id}/complete-step/{step}", response_model=ProjectResponse)
def complete_step(
    project_id: str,
    step: Annotated[int, Path(ge=1, le=7)],     # R-06 : une étape du parcours, rien d'autre (422 sinon)
    lot: LotAffiche = None,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Coche une étape (bouton de validation) et fait avancer le lot que montrait l'écran, même si un autre s'est ouvert depuis."""
    project = _get_project_or_404(project_id, user.organization_id, db)
    db.refresh(project, with_for_update=True)
    avancer(project, lot_de_la_demande(project, lot) if step >= DECIDER else project.selected_lot, (step,), step + 1)
    db.commit()
    db.refresh(project)
    return _reponse(db, project)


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
    items = lignes_du_dossier(db, project_id).all()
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
    if memoire_du_lot(db, project):
        breakdown["memoire"] = {"score": 15, "max": 15, "message": "Mémoire généré"}
    else:
        breakdown["memoire"] = {"score": 0, "max": 15, "message": "Mémoire non généré"}

    # 5. Price tables filled (worth 15 pts)
    tableaux = [i for i in items if i.document_type_required in TYPES_GRILLES_DE_PRIX and i.status != "non_applicable"]
    if tableaux and all(i.status == "present" for i in tableaux):
        breakdown["dpgf"] = {"score": 15, "max": 15, "message": "DPGF remplie validée"}
    elif any(i.completed_project_doc_id for i in tableaux):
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
    """Chaque référence, et si elle est du métier du lot (même règle que la rédaction)."""
    from services.corps_metier import classer
    return [{"ref": r, "matched": du_metier} for r, du_metier in classer(refs, selected_lot_name)]


# R11 — source UNIQUE (filtre org + soft-delete) ; fini les 7 copies.
from services.project_access import get_owned_project as _get_project_or_404
