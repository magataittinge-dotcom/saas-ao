import json
import logging
import os
import re
import tempfile
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from typing import NamedTuple, Optional
from pathlib import Path as FilePath
from urllib.parse import quote
import mimetypes
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from services.rate_limit import limiter
from sqlalchemy import or_
from sqlalchemy.orm import Session, defer

from database import get_db, rendre_connexion
from models.user import User
from models.project import TYPE_AE, TYPE_CADRE, TYPE_DPGF, TYPES_GRILLES_DE_PRIX, ProjectDocument
from models.compliance_item import ComplianceItem, STATUT_CONFIRMEE
from services.chrono import chronometre, lot_du_projet
from services.docx_exporter import compter_passages_a_completer, titre_du_marche
from services.pieces_par_lot import PROPRE_AU_MARCHE, TRAMES, VISITE
from services.raison_sociale import nom_entreprise_effectif
from schemas.compliance import ChecklistItemResponse
from schemas.export import ExportSummary, ExportDetail, ComplianceExportItem, MemoireExportInfo, PieceZipExport, ProjectDocumentExportItem
from routers.auth import get_auth_user
from services import cadre_acheteur, cadre_tableur, format_des_prix, montant_offre, notes_remises, planning_remis
from services.cadre_excel import parties_du_memoire
from services.cadre_rempli import CadreIllisible, CadreInadapte
from services.cahiers_acheteur import CADRE, CAHIER, fichier_joint
from services.checklist_typology import AJOUTEES
from services.checklist_builder import dire_l_annexe, garder_le_recalage, lignes_du_dossier, lire_les_lignes
from services.docx_sommaire import pages_des_parties
from services.exigences_du_lot import criteres_du_projet
from services.export_naming import (
    ARCHIVE_MAX, Nommage, apply_convention, avec_le_lot, nom_bref, nom_court, nom_de_la_piece, nom_de_la_reponse, nom_propre, nommage_du_reglement,
    par_son_sigle, sans_numero,
)
from services.formats_du_pli import se_convertit
from services.heure_paris import maintenant
from services.image_en_pdf import ImageIllisible, en_pdf, est_une_image
from services.journaux import motif
from services.libreoffice_isole import convertir_en_pdf
from services.lots_suivis import LotAffiche, exiger_lot_ouvert, memoire_du_lot, nom_du_lot
from services.pdf_export import PdfConversionError, docx_to_pdf, soffice_available
from services.pieces_demandees import ATTRIBUTION, est_un_devis
from services.plan_dossier import en_word
from services.signature_demandee import sans_dire_signe

logger = logging.getLogger(__name__)

MEMOIRE = "Memoire_technique"

UPLOADS_ROOT = FilePath(__file__).parent.parent / "uploads"

router = APIRouter()


def _memoire_info(db: Session, project, memoire) -> Optional[MemoireExportInfo]:
    """Les comptes du mémoire (sections, pages, passages à compléter) : UNE source pour le détail d'export et pour Rédiger."""
    if not memoire:
        return None
    from models.organization import Organization
    from routers.memoire import longueur_du_memoire
    org_obj = db.query(Organization).filter(Organization.id == project.organization_id).first()
    cj = memoire.content_json or {}
    sections = 1  # preambule
    for part_key in ("partie_a", "partie_b", "partie_c"):
        part = cj.get(part_key, {})
        if isinstance(part, dict):
            sections += sum(1 for v in part.values() if v)
    return MemoireExportInfo(
        version=memoire.version,
        generated_at=memoire.generated_at,
        sections_count=sections,
        **longueur_du_memoire(project, memoire, org_obj, db),
        passages_a_completer=compter_passages_a_completer(
            cj, raison_sociale_vide=not nom_entreprise_effectif(org_obj, db)),
    )


@router.get("/{project_id}/export/memoire-info", response_model=Optional[MemoireExportInfo])
def get_export_memoire_info(
    project_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Les seuls comptes du mémoire que lit Rédiger (« N passages à compléter », le nombre de pages) : les mêmes que
    `memoire_info` du détail d'export, sans les exigences, la checklist ni les pièces (Rédiger lisait 194 Ko de détail
    pour deux nombres). `null` sans mémoire. Projet d'une autre organisation : 404."""
    project = _get_project_or_404(project_id, user.organization_id, db)
    memoire = memoire_du_lot(db, project)
    return _memoire_info(db, project, memoire)


@router.get("/{project_id}/export/detail", response_model=ExportDetail)
def get_export_detail(
    project_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Detailed export data for the verification dashboard."""
    project = _get_project_or_404(project_id, user.organization_id, db)

    # Exigences du DOSSIER exporté (tronc commun + lot sélectionné), comme
    # l'écran Analyse — avant : celles de tous les lots du projet.
    from services.exigences import groupe_de_categorie, requete_exigences_du_dossier
    compliance_items = (
        requete_exigences_du_dossier(db, project)
        .order_by(ComplianceItem.category, ComplianceItem.created_at)
        .all()
    )
    project_docs, checklist_items, docs_lies, memoire, plan = lire_le_dossier(db, project)
    lignes = dire_l_annexe(db, project_id, lignes_lues(checklist_items, docs_lies, project_docs, plan))
    checklist_export = montant_offre.dire(format_des_prix.dire(db, project, lignes))

    # Mémoire info
    memoire_info = _memoire_info(db, project, memoire)

    # Project documents list for preview
    project_docs_export = [
        ProjectDocumentExportItem(
            id=d.id,
            file_name=d.file_name,
            type=d.type or "autre",
            pdf_preview_url=d.pdf_preview_url,
        )
        for d in project_docs
    ]

    # Export « 0/N » (décision du 25/10) : N exigences relevées, combien ont
    # leur extrait retrouvé dans le DCE, M confirmées par l'utilisateur — plus
    # de « couvertes » (jamais posé par Synorix).
    detail = ExportDetail(
        compliance_total=len(compliance_items),
        compliance_confirmed=sum(1 for i in compliance_items if i.status == STATUT_CONFIRMEE),
        compliance_with_source=sum(1 for i in compliance_items if i.source_excerpt),
        checklist_total=len(checklist_items),
        checklist_present=sum(1 for i in checklist_items if i.status == "present"),
        has_memoire=memoire is not None,
        compliance_items=[
            ComplianceExportItem(
                id=i.id, exigence_text=i.exigence_text, category=i.category,
                priority=i.priority, status=i.status,
                groupe=groupe_de_categorie(i.category),
                source_document=i.source_document, source_page=i.source_page,
                source_verifiee=bool(i.source_excerpt),
            )
            for i in compliance_items
        ],
        checklist_items=checklist_export,
        project_documents=project_docs_export,
        pieces_zip=[
            PieceZipExport(dossier=e.dossier, nom=e.nom, genre=e.genre,
                           document_projet_id=e.document_projet_id)
            for e in plan.entrees
        ],
        memoire_info=memoire_info,
        naming_convention=plan.nommage.convention["template"] if plan.nommage.convention else None,      # C13b
        naming_longueur=plan.nommage.longueur,
        naming_lot=plan.nommage.lot and not plan.nommage.convention and len(project.lots_detectes or []) > 1,
        naming_archive=plan.nommage.archive is not None,
        sans_word=plan.nommage.sans_word if any(e.en_pdf for e in plan.entrees) else None,
    )
    garder_le_recalage(db, project_id)
    return detail


@router.get("/{project_id}/export/summary", response_model=ExportSummary)
def get_export_summary(
    project_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    project = _get_project_or_404(project_id, user.organization_id, db)

    from services.exigences import requete_exigences_du_dossier
    compliance_items = requete_exigences_du_dossier(db, project).all()
    checklist_items = lignes_du_dossier(db, project_id).all()
    memoire = memoire_du_lot(db, project)

    return ExportSummary(
        compliance_total=len(compliance_items),
        compliance_confirmed=sum(1 for i in compliance_items if i.status == STATUT_CONFIRMEE),
        compliance_with_source=sum(1 for i in compliance_items if i.source_excerpt),
        checklist_total=len(checklist_items),
        checklist_present=sum(1 for i in checklist_items if i.status == "present"),
        has_memoire=memoire is not None,
    )


@router.get("/{project_id}/export/docx")
@limiter.limit("20/minute")
@chronometre("export", lot=lot_du_projet)
def export_docx(
    request: Request,
    project_id: str,
    lot: LotAffiche = None,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    project = _get_project_or_404(project_id, user.organization_id, db)
    exiger_lot_ouvert(project, lot)
    memoire = memoire_du_lot(db, project)
    if not memoire:
        raise HTTPException(status_code=404, detail="Mémoire non généré")

    from models.organization import Organization
    org = db.query(Organization).filter(Organization.id == user.organization_id).first()

    # Point 7 — SOURCE UNIQUE : même builder complet que /memoire/export-docx
    # (page de garde, organigramme, carte, logo). Le builder nu laissait le
    # bouton de l'étape Export produire un docx sans page de garde ni images.
    from routers.memoire import telecharger_le_memoire
    from services.pdf_export import docx_numerote
    return telecharger_le_memoire(project, memoire, org, db, "docx", docx_numerote)   # sommaire numéroté ; LibreOffice occupé ou absent : tel quel


@router.get("/{project_id}/export/zip")
@limiter.limit("10/minute")
@chronometre("export", lot=lot_du_projet)
def export_zip(
    request: Request,
    project_id: str,
    lot: LotAffiche = None,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """
    Export a ZIP containing ONLY the deliverables produced by the company.
    Never includes originals from the DCE (RC, blank templates), except the CCAP and CCTP the règlement asks for with the offer.

    Contents, numbered in the order of the règlement:
      - 01_Candidature/ : vault documents linked via checklist (jamais une
                          pièce expirée ou supprimée — B1)
                          + ProjectDocuments flagged is_user_completed=True
      - 02_Offre/       : Memoire_technique (PDF, ou Word sans LibreOffice), ou les cadres de l'acheteur, un par critère
                          + user-completed offer documents (AE complété, tableaux de prix remplis)
                          + le planning et les notes tirés du mémoire, quand le règlement les demande à part
                          + les pièces que le règlement demande avec l'offre (`_joindre`)
      - 03_Annexes/     : les pièces du coffre choisies à l'étape « Rédiger »
    """
    project = _get_project_or_404(project_id, user.organization_id, db)
    exiger_lot_ouvert(project, lot)
    memoire, plan = lire_le_dossier(db, project)[3:]
    root = plan.racine
    warnings: list[str] = list(plan.avertissements)
    cadres = {e.document_projet_id: _CadreARemplir(db, project, memoire, plan.org, e.document_projet_id)
              for e in plan.entrees if e.genre == "cadre"}
    ecrits = {"planning": _planning_en_word(project, memoire, plan)} | _notes_en_word(db, project, memoire, plan)

    # T5 — l'archive est assemblée sur DISQUE (fichier temp), pas en RAM :
    # plusieurs livrables volumineux × exports concurrents saturaient la mémoire.
    tmp = tempfile.NamedTemporaryFile(prefix="synorix_zip_", suffix=".zip", delete=False)
    tmp_path = tmp.name

    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
            remis: list[tuple[str, bytes]] = []
            for entree in sorted(plan.entrees, key=lambda e: e.genre == "cadre"):       # un cadre renvoie aux pages du mémoire : après lui
                chemin = f"{root}/{entree.dossier}/"
                if entree.genre == "memoire":
                    if remis:                   # un par critère, tous écrits avec le premier
                        continue
                    remis, avertis = _memoire_remis(db, project, memoire, plan)
                    warnings += avertis
                    for nom, octets in remis:
                        zf.writestr(chemin + nom, octets)
                elif entree.genre in ("planning", "note"):
                    rendre_connexion(db)        # avant LibreOffice, où l'attente peut durer
                    zf.writestr(*_en_pdf_ou_word(chemin + entree.nom, ecrits[entree.piece.id if entree.genre == "note" else entree.genre]))
                elif entree.genre == "cadre":
                    try:
                        zf.writestr(chemin + entree.nom, cadres[entree.document_projet_id].rempli(remis))
                    except (CadreInadapte, CadreIllisible) as exc:      # vide, il ferait croire à une réponse
                        logger.warning("Cadre de réponse non rempli dans le dossier : %s", motif(exc))
                        warnings.append("Cadre de réponse de l'acheteur à remplir et à joindre vous-même")
                elif est_une_image(entree.chemin):
                    zf.writestr(*_photo_en_pdf(chemin + entree.nom, entree.chemin))
                elif entree.en_pdf:
                    rendre_connexion(db)
                    nom, octets = _word_en_pdf(entree)
                    zf.writestr(chemin + nom, octets)
                    if nom != entree.nom:
                        warnings.append(f"{nom} : resté en Word, que le règlement n'admet pas — à enregistrer en PDF avant le dépôt")
                else:
                    zf.write(entree.chemin, chemin + entree.nom)

            # R28 (recette du 2/11) : plus de dossier vide créé d'office ; un dossier n'existe que s'il contient
            # un fichier (l'écran dit déjà quelles pièces ne sont pas dans le dossier).

        tmp.flush()
        tmp.close()
    except BaseException:
        try:
            tmp.close()
        except Exception:
            pass
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise

    zip_filename = f"{root}.zip"
    ascii_zip = zip_filename.encode("ascii", errors="replace").decode("ascii")
    utf8_zip = quote(zip_filename, safe="")
    headers = {
        "Content-Disposition": f"attachment; filename=\"{ascii_zip}\"; filename*=UTF-8''{utf8_zip}",
        "X-Export-Warnings": json.dumps(warnings),
    }

    from services.audit_logger import log_action
    log_action(
        db, user, "export.zip",
        target_type="project", target_id=project_id,
        extra={
            "project_name": project.name,
            "lot": project.selected_lot,
            "warnings_count": len(warnings),
            "size_bytes": os.path.getsize(tmp_path),
        },
    )

    def _stream_and_cleanup():
        """Streame l'archive par blocs depuis le disque puis la supprime."""
        try:
            with open(tmp_path, "rb") as fh:
                while True:
                    chunk = fh.read(65536)
                    if not chunk:
                        break
                    yield chunk
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

    rendre_connexion(db)  # avant l'envoi (FastAPI ≥ 0.118, cf. database.py)
    return StreamingResponse(_stream_and_cleanup(), media_type="application/zip", headers=headers)


def _memoire_remis(db: Session, project, memoire, plan: "PlanZip") -> tuple[list[tuple[str, bytes]], list[str]]:
    """([(nom, contenu)], avertissements) du mémoire tel qu'il part : le PDF est la version du dépôt (C13a) ; conversion impossible, le
    Word (jamais de dossier sans mémoire)."""
    from routers.memoire import build_project_memoire_docx, fichiers_du_memoire
    noms, avertissements = plan.noms_du_memoire(), []
    try:
        words = fichiers_du_memoire(project, memoire, plan.org, db)
    except PdfConversionError:     # le cadre de l'acheteur, un ancien Word, attend LibreOffice
        words = [("", build_project_memoire_docx(project, memoire, plan.org, db))]
        avertissements.append("Mémoire fourni dans la mise en page habituelle : le cadre de l'acheteur n'a pas pu être rempli "
                              "cette fois. Téléchargez de nouveau le dossier dans une minute")
    rendre_connexion(db)           # avant LibreOffice, où l'attente peut durer
    if len(words) != len(noms):    # un ancien Word, que le plan n'ouvre pas, ne se remplit pas : le mémoire part en un fichier, sous son nom
        noms = [f"{noms[0][:3]}{nom_propre(FilePath(nom).stem or MEMOIRE, plan.nommage.maximum - 3)}{FilePath(noms[0]).suffix}" for nom, _word in words]
    if noms[0].endswith(".pdf"):
        try:
            return [(nom, docx_to_pdf(word)) for nom, (_ecrit, word) in zip(noms, words)], avertissements
        except PdfConversionError as exc:
            logger.warning("PDF du mémoire indisponible pour le dossier : %s", motif(exc))
    avertissements.append("Mémoire fourni en Word (conversion PDF indisponible sur ce serveur)")
    return [(f"{FilePath(nom).stem}.docx", word) for nom, (_ecrit, word) in zip(noms, words)], avertissements


def _planning_en_word(project, memoire, plan: "PlanZip") -> bytes:
    """Le planning demandé à part, écrit avant que LibreOffice ne serve ; vide quand le dossier n'en remet pas."""
    from routers.memoire import logo_de
    if not (plan.planning and any(e.genre == "planning" for e in plan.entrees)):
        return b""
    infos = project.infos_marche if isinstance(project.infos_marche, dict) else {}
    lot = nom_du_lot(project, memoire.lot)
    return planning_remis.en_word(
        planning_remis.du_memoire(memoire.content_json, memoire.variables), nom=sans_dire_signe(plan.planning.details), lot=lot,
        marche=titre_du_marche(infos.get("objet"), lot, project.name), org_name=plan.nom_entreprise, logo_image=logo_de(plan.org))


def _notes_en_word(db: Session, project, memoire, plan: "PlanZip") -> dict[str, bytes]:
    """De même, les notes demandées à part, chacune sous l'identifiant de sa ligne."""
    from routers.memoire import note_du_memoire
    return {e.piece.id: note_du_memoire(project, memoire, plan.org, db, e.piece.details) for e in plan.entrees if e.genre == "note"}


def _en_pdf_ou_word(chemin: str, word: bytes) -> tuple[str, bytes]:
    """Son PDF, sous ce nom ; conversion impossible, le Word."""
    if chemin.endswith(".pdf"):
        try:
            return chemin, docx_to_pdf(word)
        except PdfConversionError as exc:
            logger.warning("PDF d'une pièce tirée du mémoire indisponible pour le dossier : %s", motif(exc))
    return f"{chemin.rpartition('.')[0]}.docx", word


def _photo_en_pdf(chemin: str, photo: FilePath) -> tuple[str, bytes]:
    """Une pièce photographiée en PDF, sous ce nom ; illisible, l'image telle que déposée."""
    try:
        return chemin, en_pdf(photo)
    except ImageIllisible as exc:
        logger.warning("Une photo part telle quelle dans le dossier : %s", motif(exc))
    return chemin.rpartition(".")[0] + photo.suffix, photo.read_bytes()


def _word_en_pdf(entree: "EntreeZip") -> tuple[str, bytes]:
    """La pièce déposée en Word, en PDF ; conversion impossible, le Word tel que déposé."""
    if entree.copie:
        return entree.nom, entree.copie.read_bytes()
    try:
        return entree.nom, convertir_en_pdf(entree.chemin, entree.chemin.suffix.lower())
    except PdfConversionError as exc:
        logger.warning("Une pièce part en Word dans le dossier : %s", motif(exc))
    return FilePath(entree.nom).stem + entree.chemin.suffix, entree.chemin.read_bytes()


class _CadreARemplir:
    """Le cadre de réponse en tableur d'une ligne, lu en base avant que LibreOffice ne serve ; `rempli` se fait sans elle."""

    def __init__(self, db: Session, project, memoire, org, piece_id: Optional[str]):
        self._cadre = cadre_tableur.du_dossier(db, project, piece_id) if memoire else None
        self._contenu = memoire.content_json if memoire else None
        self._candidat = cadre_acheteur.candidat(org, db)

    def rempli(self, memoire: list[tuple[str, bytes]]) -> bytes:
        if self._cadre is None:
            raise CadreInadapte("ne se remplit pas d'ici")
        nom, octets = memoire[0]
        pages = pages_des_parties(octets, parties_du_memoire(self._contenu)) if nom.endswith(".pdf") and len(memoire) == 1 else {}
        return self._cadre.remplir(self._contenu, candidat=self._candidat, memoire=" et ".join(nom for nom, _octets in memoire), pages=pages)


@router.get("/{project_id}/export/cadre/{item_id}")
@limiter.limit("10/minute")
@chronometre("export", lot=lot_du_projet)
def export_cadre(
    request: Request,
    project_id: str,
    item_id: str,
    lot: LotAffiche = None,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Le cadre de réponse de l'acheteur, avec les renvois au mémoire : le même fichier que dans l'archive."""
    project = _get_project_or_404(project_id, user.organization_id, db)
    exiger_lot_ouvert(project, lot)
    _, lignes, _, memoire, plan = lire_le_dossier(db, project)
    ligne = next((l for l in lignes if l.id == item_id and l.document_type_required == CADRE), None)
    if ligne is None:
        raise HTTPException(status_code=404, detail="Cette pièce n’est plus dans la liste : elle a changé. Rechargez la page.")
    if not plan.noms_du_memoire():
        raise HTTPException(status_code=409, detail="Ce cadre renvoie à votre mémoire : rédigez-le d'abord.")
    cadre, nom = _CadreARemplir(db, project, memoire, plan.org, ligne.template_project_doc_id), ligne.template_project_doc.file_name
    remis, _ = _memoire_remis(db, project, memoire, plan)
    if [nom for nom, _octets in remis] != plan.noms_du_memoire():         # sans son PDF, ni les pages ni le nom du fichier ne seraient ceux du dossier téléchargé
        raise HTTPException(status_code=503, headers={"Retry-After": "60"}, detail="Les pages de votre mémoire n'ont pas pu être comptées. "
                                                                                    "Réessayez dans une minute.")
    try:
        octets = cadre.rempli(remis)
    except (CadreInadapte, CadreIllisible):
        raise HTTPException(status_code=409, detail="Ce cadre se remplit à la main : téléchargez la trame, puis déposez-la remplie.") from None
    return Response(octets, media_type=mimetypes.guess_type(nom)[0] or "application/octet-stream", headers={
        "Content-Disposition": f"attachment; filename=\"{nom.encode('ascii', errors='replace').decode('ascii')}\"; filename*=UTF-8''{quote(nom, safe='')}"})


# ── Plan du ZIP : une seule source pour l'archive ET pour l'écran Export ─────
# Décision du 25/10 (point 3) : « Jointe » est un fait vérifiable — le fichier
# part dans le ZIP. Le plan dit exactement ce qui part : l'écran le liste
# (pieces_zip), export_zip l'écrit. Un original du DCE n'y part que si le règlement le demande avec l'offre (CCAP, CCTP).

@dataclass
class EntreeZip:
    dossier: str                       # 01_Candidature | 02_Offre | 03_Annexes
    nom: str                           # nom final dans le dossier
    genre: str                         # coffre | complete | acheteur | cadre | memoire | planning | note | annexe
    chemin: Optional[FilePath] = None  # fichier sur disque ; None : tiré du mémoire à l'export. D'un cadre : la trame, remplie à l'export
    document_id: Optional[str] = None          # Document.id (coffre, annexe)
    document_projet_id: Optional[str] = None   # ProjectDocument.id (formulaire rempli, cahier de l'acheteur, trame du cadre)
    piece: object = None                       # la ligne de la liste qui demande cette note
    en_pdf: bool = False                       # déposée en Word, que le règlement n'admet pas (`formats_du_pli`)
    copie: Optional[FilePath] = None           # son PDF, quand l'aperçu l'a déjà fait


@dataclass
class PlanZip:
    racine: str
    org: object = None
    nom_entreprise: str = ""
    entrees: list = field(default_factory=list)
    avertissements: list = field(default_factory=list)
    coffre_joint: dict = field(default_factory=dict)   # Document.id → EntreeZip
    projet_joint: dict = field(default_factory=dict)   # ProjectDocument.id → EntreeZip
    demandees_avec_l_offre: set = field(default_factory=set)   # ComplianceItem.id
    dites_de_l_offre: set = field(default_factory=set)         # parmi elles, celles que l'analyse range « offre » en toutes lettres
    nommage: Nommage = Nommage()       # ce que le règlement fixe des noms de fichiers
    planning: object = None            # la ligne de la liste qui le demande à part, quand il revient au mémoire de le donner
    notes_attendues: list = field(default_factory=list)        # les lignes dont le mémoire, écrit, ne dit rien

    def planning_attendu(self) -> bool:
        """Le mémoire est écrit, et rien n'y permet de dresser le planning demandé."""
        return bool(self.planning) and not self.planning.condition and all(e.genre != "planning" for e in self.entrees)

    def noms_du_memoire(self) -> list[str]:
        return [e.nom for e in self.entrees if e.genre == "memoire"]

    def avec_l_offre(self, ligne) -> bool:
        type_ = ligne.document_type_required
        if type_ in _TYPES_DE_L_OFFRE or type_ in _TYPES_DE_LA_CANDIDATURE:
            return type_ in _TYPES_DE_L_OFFRE
        if type_ == "pouvoir":
            return ligne.source_exigence_id in self.dites_de_l_offre     # « Dossier Offre : … une délégation de pouvoir du signataire de l'acte »
        if type_ in _ASSURANCES and ligne.quand == ATTRIBUTION:
            return False                        # l'une promise au règlement, l'autre au CCAP : les deux attestations restent ensemble
        if type_ == PROPRE_AU_MARCHE and ligne.template_project_doc_id and not ligne.source_exigence_id:
            return True                         # le formulaire se demande lui-même, à qui propose (`formulaires_acheteur.avec_ceux_qui_se_disent`)
        return ligne.source_exigence_id in self.demandees_avec_l_offre


class Dossier(NamedTuple):
    pieces: list                # celles de l'AO, sans leur texte
    lignes: list
    coffre: dict                # les pièces du coffre-fort, par identifiant
    memoire: object
    plan: PlanZip


def lire_le_dossier(db: Session, project, *, nommer: bool = True) -> "Dossier":
    """Le dossier ouvert : sa liste, le mémoire de son lot, et ce qui partira dans l'archive. Une seule lecture pour l'écran, l'archive et
    un cadre rempli : ce qui est listé est ce qui part. Filtre org (S2.3) : seuls les documents de l'organisation y entrent."""
    pieces = (db.query(ProjectDocument).options(defer(ProjectDocument.extracted_text))      # seul le texte du RC sert, lu à la demande
              .filter(ProjectDocument.project_id == project.id).all())
    lignes, coffre = lire_les_lignes(db, project)       # B1 : pièces du coffre jugées à la date du jour
    memoire = memoire_du_lot(db, project)
    plan = _plan_du_zip(db, project, project.organization_id, checklist_items=lignes, project_docs=pieces, memoire=memoire,
                        docs_par_id=coffre, nommer=nommer)
    return Dossier(pieces, lignes, coffre, memoire, plan)


# Une pièce se range d'après sa ligne. Le prix, l'engagement et le cadre de réponse font l'offre ; qui est l'entreprise, la candidature,
# comme ce qu'elle a le droit de signer, sauf si le règlement le demande dans l'offre. Le reste suit le passage qui le demande : une notice de sécurité, des plans ou un planning demandés
# avec l'offre vont dans l'offre. Ajoutée par le client, elle va du côté qu'il a choisi (aucun passage ne la demande : la candidature).
_TYPES_DE_L_OFFRE = TYPES_GRILLES_DE_PRIX | {TYPE_AE, CADRE, CAHIER, AJOUTEES["offre"]}
_ASSURANCES = {"rc_civile", "decennale"}
_TYPES_DE_LA_CANDIDATURE = {"dc1_template", "dc2_template", "dume", "declaration_honneur", "kbis", "urssaf", "fiscal", "pro_btp", "cibtp"}


def _plan_du_zip(db: Session, project, org_id: str, *, checklist_items, project_docs,
                 memoire, docs_par_id: dict, nommer: bool = True) -> PlanZip:
    """Ce que le ZIP contient, dossier par dossier, numéroté dans l'ordre du RC : ce que porte la liste des pièces (pièce du coffre,
    jamais expirée, ou formulaire rempli, chacun UNE fois même lié à deux lignes ; rien pour « Non concerné »), le mémoire, les
    annexes. Un fichier absent du serveur n'est pas listé : il est signalé « à redéposer »."""
    from models.document import Document
    from models.organization import Organization
    from services.vault_classifier import effective_expiry_date, is_document_expired

    org = db.query(Organization).filter(Organization.id == org_id).first()
    nom_entreprise = nom_entreprise_effectif(org, db) if org else ""
    org_name = nom_entreprise or "Entreprise"
    # C13b — règles de nommage du RC ; inutiles quand seul le CONTENU du
    # plan compte (écran Vérification : nommer=False, le texte du RC n'est pas lu).
    nommage = nommage_du_reglement(project_docs, org.siret if org else None) if nommer else Nommage()
    lot, nom_lot = project.selected_lot, nom_du_lot(project, project.selected_lot)
    lot_segment = lot if re.match(r"lot\d", lot or "") else nom_lot or "lot"
    le_lot = lot if nommage.lot and len(project.lots_detectes or []) > 1 else None
    # L'heure y est : l'archive refaite après une correction, ou celle d'un marché au nom voisin, ouverte au même endroit que la
    # première, s'y mélangerait, et une pièce remplacée repartirait à l'acheteur.
    plan = PlanZip(racine=nommage.archive or nom_de_la_reponse("Reponse_AO", project.name, nom_lot, lot, fin=f"{maintenant():%Y%m%d_%Hh%M}",
                                            maximum=ARCHIVE_MAX), org=org, nom_entreprise=nom_entreprise or "", nommage=nommage)
    signales: set[str] = set()
    numeros: Counter[str] = Counter()

    def _nommer(dossier: str, piece: str, extension: str) -> str:
        """« 01_Kbis.pdf » : son rang dans le dossier, et la convention du RC s'il en fixe une."""
        numeros[dossier] += 1
        piece = sans_numero(piece)
        if nommage.convention:
            piece = apply_convention(nommage.convention["template"], lot=lot_segment, entreprise=org_name, piece=piece, maximum=nommage.maximum - 4)
        elif le_lot:
            piece = avec_le_lot(piece, le_lot)
        rang = f"{numeros[dossier]:02d}" if not (nommage.convention or {}).get("pointe") else f"{dossier[:2].lstrip('0')}.{numeros[dossier]}"      # « 2.1_ Acte »
        return nom_propre(f"{rang}_{piece}", nommage.maximum) + extension

    def _signaler(cle: str, texte: str) -> None:
        if cle not in signales:
            signales.add(cle)
            plan.avertissements.append(texte)

    def _ajouter(dossier, nom, fichier, genre, cle, **ids):
        chemin = _chemin_local(fichier.file_url)
        if chemin is None or not chemin.exists():
            _signaler(cle, f"{fichier.file_name} : fichier introuvable sur le serveur — à redéposer")
            return None
        en_pdf = bool(nommage.sans_word) and soffice_available() and se_convertit(chemin)
        copie = _chemin_local(getattr(fichier, "pdf_preview_url", None)) if en_pdf else None
        extension = ".pdf" if en_pdf or est_une_image(chemin) else chemin.suffix       # une photo d'attestation : bien des règlements n'admettent pas d'image
        entree = EntreeZip(dossier, _nommer(dossier, nom, extension), genre, chemin, en_pdf=en_pdf, copie=copie if copie and copie.exists() else None, **ids)
        plan.entrees.append(entree)
        return entree

    def _hors_dossier(doc) -> bool:
        """B1 — jamais une pièce du coffre expirée (date de fin jugée aujourd'hui)."""
        if not is_document_expired(doc):
            return False
        fin = effective_expiry_date(doc.type, doc.expiry_date, doc.issued_date)
        quand = f" (fin de validité le {fin.strftime('%d/%m/%Y')})" if fin else ""
        _signaler(doc.id, f"{doc.file_name} : à renouveler{quand} — laissée hors du dossier")
        return True

    # ── Les pièces de la liste, dans l'ordre du RC. Un formulaire que la liste ne porte plus (version remplacée) reste ici.
    du_dossier = {d.id: d for d in project_docs}
    # Un passage qui demande une pièce la demande avec l'offre, sauf dans les règles de la candidature : celui d'un CCTP aussi. L'acte
    # d'engagement, lui, n'en demande que pour l'offre (« joindre un relevé d'identité bancaire »).
    actes = [d.file_name for d in project_docs if d.type == TYPE_AE]
    passages = {c.source_exigence_id for c in checklist_items if c.source_exigence_id}
    avec_l_offre = db.query(ComplianceItem.id, ComplianceItem.category).filter(
        ComplianceItem.project_id == project.id, ComplianceItem.id.in_(passages),
        or_(ComplianceItem.category != "candidature", ComplianceItem.source_document.in_(actes))).all() if passages else []
    plan.demandees_avec_l_offre = {i for i, _categorie in avec_l_offre}
    plan.dites_de_l_offre = {i for i, categorie in avec_l_offre if categorie == "offre"}
    a_remettre = [c for c in checklist_items if c.status != "non_applicable"]
    par_fichier = Counter(i for c in a_remettre for i in (c.linked_document_id, fichier_joint(c)) if i)
    par_nom = Counter(nom_court(c.document_type_required, c.details) for c in a_remettre)
    memoire_joint = False

    def _joindre(ligne, fichier, genre, **ids):
        type_, nom = ligne.document_type_required, FilePath(fichier.file_name).stem
        # Gardent le leur : le fichier de l'acheteur, celui qui répond à deux lignes, et deux tableaux de prix que « DPGF » confondrait.
        if genre not in ("acheteur", "cadre") and par_fichier[fichier.id] == 1 and par_nom[nom_court(type_, ligne.details)] == 1:
            nom = nom_de_la_piece(type_, ligne.details, nom)
            if nommage.longueur and len(nom_propre(nom)) > nommage.maximum - 3:
                nom = nom_bref(type_) or nom
        return _ajouter("02_Offre" if plan.avec_l_offre(ligne) else "01_Candidature", nom, fichier, genre, fichier.id, **ids)

    def _joindre_le_memoire():
        """Généré à l'export (PDF ; Word sans LibreOffice) ; sous le nom de ses cadres quand l'acheteur en donne un par critère."""
        extension = ".pdf" if soffice_available() else ".docx"
        plan.entrees += [EntreeZip("02_Offre", _nommer("02_Offre", nom, extension), "memoire") for nom in _cadres_du_memoire() or [MEMOIRE]]

    def _cadres_du_memoire() -> list[str]:
        if not nommer or sum(d.type == TYPE_CADRE and en_word(d.file_name) for d in project_docs) < 2:
            return []
        cadre = cadre_acheteur.du_memoire(db, project, memoire)
        return [FilePath(nom).stem for nom in cadre.separes(memoire.content_json or {})] if cadre else []

    def _joindre_le_planning(ligne):
        """Écrit à l'export d'après le mémoire. Celui que le client a ajouté à la liste prend sa place."""
        if any(c.document_type_required in AJOUTEES.values() and planning_remis.nomme_un_planning(c.details)
               and (fichier_joint(c) or c.linked_document_id) for c in checklist_items):
            return
        plan.planning = ligne
        if planning_remis.du_memoire(memoire.content_json, memoire.variables):
            plan.entrees.append(EntreeZip("02_Offre", _nommer("02_Offre", sans_dire_signe(ligne.details), ".pdf" if soffice_available() else ".docx"), "planning"))

    def _joindre_une_note(ligne):
        """De même. Celle que le client a ajoutée à la liste prend sa place."""
        if any(c.document_type_required in AJOUTEES.values() and (fichier_joint(c) or c.linked_document_id)
               and notes_remises.remplace(c.details, ligne.details) for c in checklist_items):
            return
        if notes_remises.du_memoire(memoire.content_json, ligne.details, criteres_du_projet(project)):
            nom = _nommer("02_Offre", par_son_sigle(sans_dire_signe(ligne.details)), ".pdf" if soffice_available() else ".docx")
            plan.entrees.append(EntreeZip("02_Offre", nom, "note", piece=ligne))
        elif not ligne.condition:
            plan.notes_attendues.append(ligne)

    suivis = format_des_prix.tableau_suivi(checklist_items)

    def _rang(ligne) -> tuple[int, bool]:
        # « Article 1.10 — Visite du site » dit de joindre l'attestation, pas son rang dans le pli : elle ferme alors son dossier.
        if ligne.document_type_required == TRAMES[VISITE] and "visite" in (ligne.source_article or "").lower():
            return 999_998, False
        place = suivis.get(ligne.id, ligne).rc_position
        return place if place is not None else 999_999, ligne.id in suivis

    for ci in sorted(checklist_items, key=_rang):
        if memoire and not memoire_joint and ci.document_type_required == "memoire_technique":
            memoire_joint = True
            _joindre_le_memoire()
        if memoire and not plan.planning and ci.document_type_required == "planning" and ci.quand != ATTRIBUTION:
            _joindre_le_planning(ci)
        if memoire and ci.document_type_required == notes_remises.EXTRAIT:
            _joindre_une_note(ci)
        if ci.status == "non_applicable":
            continue
        doc = docs_par_id.get(ci.linked_document_id)
        joint = du_dossier.get(fichier_joint(ci))
        if doc and doc.id not in plan.coffre_joint and doc.id not in signales and not _hors_dossier(doc):
            if entree := _joindre(ci, doc, "coffre", document_id=doc.id):
                plan.coffre_joint[doc.id] = entree
        if joint and joint.id not in plan.projet_joint:
            genre = "complete" if joint.is_user_completed else "cadre" if ci.document_type_required == CADRE else "acheteur"
            if entree := _joindre(ci, joint, genre, document_projet_id=joint.id):
                plan.projet_joint[joint.id] = entree

    if memoire and not memoire_joint:
        _joindre_le_memoire()
    elif not memoire:
        plan.avertissements.append("Mémoire technique : à rédiger à l’étape Rédiger")
    if plan.planning_attendu():
        plan.avertissements.append(f"{plan.planning.details} : donnez vos phases à l’étape Rédiger, ou ajoutez le vôtre à l’étape Pièces")
    plan.avertissements += [f"{ligne.details} : votre mémoire n’en parle pas, ajoutez votre fichier à l’étape Pièces" for ligne in plan.notes_attendues]

    # ── 03_Annexes : pièces du coffre cochées au pré-vol (ownership org) ──────
    annexe_ids = list(((memoire.variables if memoire else None) or {}).get(
        "annexe_document_ids") or [])
    if annexe_ids:
        for doc in db.query(Document).filter(
            Document.id.in_(annexe_ids),
            Document.organization_id == org_id,
            Document.deleted_at.is_(None),
        ).all():
            if not _hors_dossier(doc):
                _ajouter("03_Annexes", FilePath(doc.file_name).stem, doc, "annexe", f"annexe-{doc.id}", document_id=doc.id)

    plan.entrees.sort(key=lambda e: e.dossier)

    # ── Ce que l'acheteur demande de remplir, et qui n'est pas déposé
    plan.avertissements += _a_deposer(checklist_items, {d.id: d.file_name for d in project_docs}, project.selected_lot)
    return plan


# L'acte d'engagement se dépose complété ; sa signature vient à l'attribution (ATTRI1 ; service-public R17445, F23784).
_A_DEPOSER = {TYPE_AE: ("Acte d'engagement complété", "à joindre"), TYPE_DPGF: ("DPGF remplie", "à déposer"),
              "bpu_template": ("BPU rempli", "à déposer"), "dqe_template": ("DQE rempli", "à déposer"),
              CADRE: ("Cadre de réponse rempli", "à déposer")}


def _a_deposer(checklist_items, noms: dict, lot_ouvert: Optional[str]) -> list[str]:
    """« DPGF remplie : à déposer », avec son lot si le dossier en couvre plusieurs, avec le nom du tableau si un lot en a plusieurs."""
    lignes = [c for c in checklist_items if c.document_type_required in _A_DEPOSER and c.status != "non_applicable"]
    nombre = Counter((c.document_type_required, c.lot) for c in lignes)
    textes = []
    for c in lignes:
        if fichier_joint(c):
            continue
        quoi, geste = ("Devis", "à déposer") if est_un_devis(c.details) else _A_DEPOSER[c.document_type_required]
        lot = c.lot.replace("lot", "lot ") if c.lot not in (None, "all", lot_ouvert) else None
        tableau = noms.get(c.template_project_doc_id) if nombre[c.document_type_required, c.lot] > 1 else None
        precision = ", ".join(p for p in (lot, tableau) if p)
        textes.append(f"{quoi} ({precision}) : {geste}" if precision else f"{quoi} : {geste}")
    return textes


def _etat_piece(item, docs_par_id: dict, docs_projet: dict, plan: PlanZip):
    """(jointe, nom, valable jusqu'au) d'une ligne de checklist — un FAIT : le fichier part dans le ZIP. Ce qu'il y reste à
    confirmer ou à relire, c'est le statut de la ligne qui le dit."""
    from services.vault_classifier import effective_expiry_date
    if (item.source_kind or "vault") == "vault":
        doc = docs_par_id.get(item.linked_document_id) if item.linked_document_id else None
        if doc and doc.id in plan.coffre_joint:
            return True, doc.file_name, effective_expiry_date(doc.type, doc.expiry_date, doc.issued_date)
        return False, None, None
    joint = docs_projet.get(fichier_joint(item))
    if joint and joint.id in plan.projet_joint:
        return True, joint.file_name, None
    return False, None, None


def _fin_validite_liee(item, docs_par_id: dict):
    """Date de fin de validité de la pièce du coffre liée, jointe ou non : pour
    dire « À renouveler — fin de validité le … » (jamais un fichier absent)."""
    if (item.source_kind or "vault") != "vault" or not item.linked_document_id:
        return None
    doc = docs_par_id.get(item.linked_document_id)
    if not doc:
        return None
    from services.vault_classifier import effective_expiry_date
    return effective_expiry_date(doc.type, doc.expiry_date, doc.issued_date)


def lignes_lues(checklist_items, docs_par_id: dict, project_docs, plan: PlanZip) -> list[ChecklistItemResponse]:
    """La liste telle que la lisent Pièces et Déposer : chaque ligne avec le FAIT « jointe », sur le plan du ZIP."""
    docs_projet = {d.id: d for d in project_docs}
    lignes = []
    for item in checklist_items:
        ligne = ChecklistItemResponse.model_validate(item)
        ligne.jointe, ligne.piece_nom, ligne.valable_jusqu_au = _etat_piece(item, docs_par_id, docs_projet, plan)
        ligne.avec_l_offre = plan.avec_l_offre(item)
        ligne.valable_jusqu_au = ligne.valable_jusqu_au or _fin_validite_liee(item, docs_par_id)
        lignes.append(ligne)
    return lignes


def _chemin_local(file_url: Optional[str]) -> Optional[FilePath]:
    """Fichier local d'un /uploads/… (S3 : pas encore géré, cf. B22)."""
    if not file_url or not file_url.startswith("/uploads/"):
        return None
    return UPLOADS_ROOT / file_url.removeprefix("/uploads/")


# ── Document download ────────────────────────────────────────────────────────

@router.get("/{project_id}/documents/{doc_id}/download")
def download_document(
    project_id: str,
    doc_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Download a project document (original file)."""
    _get_project_or_404(project_id, user.organization_id, db)
    doc = db.query(ProjectDocument).filter(
        ProjectDocument.id == doc_id,
        ProjectDocument.project_id == project_id,
    ).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document introuvable")

    file_path = _resolve_local_path(doc.file_url)
    if not file_path or not file_path.exists():
        raise HTTPException(status_code=404, detail="Fichier introuvable sur le serveur")

    media_type = mimetypes.guess_type(doc.file_name)[0] or "application/octet-stream"
    reponse = FileResponse(
        path=str(file_path),
        media_type=media_type,
        filename=doc.file_name,
    )
    rendre_connexion(db)  # avant l'envoi (FastAPI ≥ 0.118, cf. database.py)
    return reponse


@router.get("/{project_id}/documents/{doc_id}/preview")
def preview_document(
    project_id: str,
    doc_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Preview a project document inline (Content-Disposition: inline)."""
    _get_project_or_404(project_id, user.organization_id, db)
    doc = db.query(ProjectDocument).filter(
        ProjectDocument.id == doc_id,
        ProjectDocument.project_id == project_id,
    ).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document introuvable")

    # Prefer PDF preview if available
    preview_url = doc.pdf_preview_url or doc.file_url
    file_path = _resolve_local_path(preview_url)
    if not file_path or not file_path.exists():
        # Fallback to original file
        file_path = _resolve_local_path(doc.file_url)
    if not file_path or not file_path.exists():
        raise HTTPException(status_code=404, detail="Fichier introuvable sur le serveur")

    media_type = mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"
    reponse = FileResponse(
        path=str(file_path),
        media_type=media_type,
        headers={"Content-Disposition": f"inline; filename=\"{doc.file_name.encode('ascii', errors='replace').decode('ascii')}\"; filename*=UTF-8''{quote(doc.file_name, safe='')}"},
    )
    rendre_connexion(db)  # avant l'envoi (FastAPI ≥ 0.118, cf. database.py)
    return reponse


def _resolve_local_path(file_url: str) -> FilePath | None:
    """Resolve a /uploads/... URL to a local file path."""
    if not file_url or not file_url.startswith("/uploads/"):
        return None
    rel = file_url.removeprefix("/uploads/")
    return UPLOADS_ROOT / rel


# R11 — source UNIQUE (filtre org + soft-delete) ; fini les 7 copies.
from services.project_access import get_owned_project as _get_project_or_404
