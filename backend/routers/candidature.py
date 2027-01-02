"""
Candidature checklist endpoints.

* GET    /{project_id}/checklist                              — read full checklist
* POST   /{project_id}/checklist/{item_id}/upload-completed   — upload a user-filled template
                                                                (source_kind='dce_template')
* POST   /{project_id}/dpgf-upload                            — add a price table the dossier does not ask for
* PUT    /{project_id}/checklist/{item_id}/link               — link an existing vault doc
                                                                (source_kind='vault')
* POST   /{project_id}/checklist                              — add a piece the dossier does not ask for
* DELETE /{project_id}/checklist/{item_id}                    — remove such a piece
* GET    /{project_id}/checklist/{item_id}/modele             — the blank form the buyer put in an annex of its rules
* GET    /{project_id}/checklist/{item_id}/attestation        — the statement accepting the buyer's documents, in the company's name
* GET    /{project_id}/formulaires/{doc_id}                   — a buyer's Word form, the company's identity already written
* GET    /{project_id}/formulaires/{doc_id}/apercu            — what is written in it, what « Mon entreprise » does not say yet
* POST   /{project_id}/checklist/{item_id}/fiche              — make the « Mon entreprise » sheet that answers it, and link it
"""
import asyncio
import logging
import uuid
from pathlib import Path
from typing import Annotated, List, Literal, NamedTuple, Optional
from urllib.parse import quote

from fastapi import (
    APIRouter, Depends, File, HTTPException, Request, Response, UploadFile,
)
from pydantic import AfterValidator, BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session, load_only

from database import get_db, rendre_connexion
from models.checklist_item import ChecklistItem
from models.document import Document
from models.organization import Organization
from models.project import STATUTS_REMIS, TYPE_DPGF, TYPES_GRILLES_DE_PRIX, Project, ProjectDocument, types_portant
from models.user import User
from routers.auth import get_auth_user
from schemas.compliance import ChecklistItemResponse, FormulairePrerempli, TableauPropose, TotauxAVerifier
from services import (
    attestation_acceptation, autre_marche, cadre_acheteur, fiches_jointes, fiches_rendu, format_des_prix, formulaires_preremplis, formulaires_remplis, image_en_pdf, montant_offre,
    pieces_ajoutees, prestations_supplementaires, stockage, tableau_vierge, tableau_vierge_excel,
)
from services.ai.dtu_autorises import lot_cible
from services.ancres_projet import chemin_pdf, sur_le_disque
from services.audit_logger import log_action
from services.cadre_rempli import CadreIllisible, CadreInadapte
from services.checklist_builder import (
    attestation_en_annexe, dire_l_annexe, formulaire_en_annexe, garder_le_recalage, lire_le_coffre, lire_les_lignes, recaler_lignes_coffre,
    statut_du_depot, statut_sans_depot,
)
from services.critical_fields import champs_ranges
from services.document_processor import EXTENSIONS_TEXTE
from services.document_tagger import get_documents_for_lot, ids_des_lots
from services.extraction_processus import lire_hors_api
from services.fiches_bordereau import preparer
from services.fiches_excel import TYPE_XLSX
from services.file_storage import _safe_filename, nom_depose
from services.libreoffice_isole import PdfConversionError
from services.lots_suivis import LotAffiche, exiger_lot_ouvert, nom_du_lot
from services.ouvrages_du_lot import totaux_a_verifier
from services.page_annexe import page_de_l_attestation
from services.pdf_lecture import extraire_pages
from services.pieces_par_lot import TRAMES, VISITE
from services.pieces_recues import pieces_recues
from services.raison_sociale import raison_sociale_de
from services.texte_libre import abreger
from services.upload_validation import RegleDepot, recevoir_fichier

logger = logging.getLogger(__name__)

UPLOADS_ROOT = Path(__file__).parent.parent / "uploads"

# .xlsm et .ods : lus par le serveur depuis 4152bc1 (tableur OpenDocument et classeur à macros) ; le contenu réel est
# contrôlé comme pour .xlsx (archive ZIP, upload_validation).
_COMPLETED_ALLOWED_EXTENSIONS = frozenset({".pdf", ".docx", ".doc", ".odt", ".rtf", ".xlsx", ".xlsm", ".xls", ".ods"})
# B8 — ordre de grandeur : une trame remplie et signée (DC1, DC2, AE, DPGF) est
# souvent un scan PDF de 10 à 20 pages, jusqu'à 20-30 Mo en couleur à 300 dpi :
# 50 Mo (plafond inchangé, désormais appliqué avant toute lecture).
_COMPLETED_MAX_SIZE = 50 * 1024 * 1024
_DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_LIGNE_DISPARUE = "Cette pièce n’est plus dans la liste. Rechargez la page."

router = APIRouter()
from services.rate_limit import limiter  # S1.2 — limiter partagé (org-keyed)


@router.post("/{project_id}/checklist/regenerate")
@limiter.limit("10/minute")
def regenerate_checklist(
    request: Request,
    project_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """(Re)génère la checklist depuis les exigences en base — déterministe,
    0 € API. Rétro-compatible : répare les projets analysés avant le
    multi-lots ou dont la génération de fin d'analyse a échoué."""
    _get_project_or_404(project_id, user.organization_id, db)
    from services.checklist_builder import generate_checklist_from_db
    n = generate_checklist_from_db(db, project_id, user.organization_id)
    return {"items": n}


@router.get("/{project_id}/checklist/score")
def get_checklist_score(
    project_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """C10 — score de conformité « X/Y pièces conformes » de la checklist.

    Les ⚠️ (warning : présente mais problème) et les expirées ne comptent
    pas conformes ; les non_applicable sortent du dénominateur."""
    from services.ai.checklist_matcher import conformity_score
    lignes, _ = lire_les_lignes(db, _get_project_or_404(project_id, user.organization_id, db))  # B1 : état du jour
    score = conformity_score(lignes)
    garder_le_recalage(db, project_id)
    return score


@router.get("/{project_id}/checklist", response_model=List[ChecklistItemResponse])
@limiter.limit("240/minute")     # relue après chaque geste de l'écran des pièces
def get_checklist(
    request: Request,
    project_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Checklist typée du dossier ouvert. Filet paresseux : si le projet est analysé
    (des exigences existent) mais qu'aucune checklist n'a
    encore été matérialisée — cas des projets antérieurs au builder ou dont la
    génération de fin d'analyse a échoué — on la génère à la volée (déterministe,
    0 € API) pour que l'utilisateur n'ait JAMAIS à cliquer sur « Générer »."""
    from models.compliance_item import ComplianceItem

    project = _get_project_or_404(project_id, user.organization_id, db)

    has_checklist = db.query(ChecklistItem.id).filter(
        ChecklistItem.project_id == project_id).first() is not None
    if not has_checklist:
        analyzed = db.query(ComplianceItem.id).filter(ComplianceItem.project_id == project_id).first() is not None
        if analyzed:
            from services.checklist_builder import generate_checklist_from_db
            try:
                generate_checklist_from_db(db, project_id, user.organization_id, si_absente=True)
            except Exception:
                logger.exception("Génération paresseuse de la checklist échouée (%s)", project_id)
                db.rollback()

    # La liste suit le coffre-fort : pièce renouvelée, arrivée, expirée ou retirée depuis (B1).
    reponse = _avec_le_fait_jointe(db, project)
    garder_le_recalage(db, project_id)
    return reponse


def _avec_le_fait_jointe(db: Session, project) -> list:
    """« Jointe » à l'écran Vérification, avec la même règle que l'Export : le
    plan du ZIP dit ce qui part (routers/export.lire_le_dossier, lignes_lues)."""
    from routers.export import lignes_lues, lire_le_dossier
    dossier = lire_le_dossier(db, project, nommer=False)
    lignes = lignes_lues(dossier.lignes, dossier.coffre, dossier.pieces, dossier.plan)
    for ligne in lignes:
        if ligne.document_type_required == "memoire_technique":
            ligne.cadres = cadre_acheteur.noms_a_remplir(db, project)
    return montant_offre.dire(format_des_prix.dire(db, project, dire_l_annexe(db, project.id, lignes)))


@router.get("/{project_id}/checklist/{item_id}/modele")
@limiter.limit("30/minute")
def modele_en_annexe(
    request: Request,
    project_id: str,
    item_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Le formulaire que l'acheteur a mis en annexe de son règlement, attestation de visite ou cadre à compléter : ses pages seules, en PDF."""
    _get_project_or_404(project_id, user.organization_id, db)
    item = _get_checklist_item_or_404(item_id, project_id, db)
    nom, piece, pages = "Attestation de visite", None, None
    if item.document_type_required == TRAMES[VISITE]:
        piece = attestation_en_annexe(db, project_id)
    elif (item.document_group, item.document_type_required) == ("completer", "autre") and (trouve := formulaire_en_annexe(db, project_id, item.details or "")):
        nom, (piece, pages) = item.details, trouve
    chemin = piece and chemin_pdf(piece)
    rendre_connexion(db)         # plus de base ensuite : la lecture du règlement peut durer
    page = chemin and (lire_hors_api(page_de_l_attestation, chemin) if pages is None else lire_hors_api(extraire_pages, chemin, [*pages]))
    if not page:
        raise HTTPException(status_code=404, detail="Cette page n’a pas été retrouvée : ouvrez le règlement, elle est parmi ses annexes.")
    return Response(page, media_type="application/pdf", headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(f'{nom}.pdf', safe='')}"})


def _prerempli(db: Session, user: User, project_id: str, doc_id: str):
    """(son nom, ce que Synorix y écrit), ou None : un PDF, un tableur, un fichier que personne n'ouvre se téléchargent tels quels."""
    try:
        formulaire = formulaires_preremplis.a_preremplir(db, _get_project_or_404(project_id, user.organization_id, db), doc_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Ce formulaire n’est plus dans le dossier. Rechargez la page.") from None
    rendre_connexion(db)         # plus de base ensuite : LibreOffice met trois secondes à ouvrir un ancien Word
    try:
        return formulaire and (formulaire.nom, formulaire.prerempli())
    except PdfConversionError as exc:
        raise HTTPException(status_code=503, detail=str(exc), headers={"Retry-After": str(exc.retry_apres_s)}) from None
    except (CadreIllisible, CadreInadapte):
        return None


@router.get("/{project_id}/formulaires/{doc_id}/apercu", response_model=FormulairePrerempli, response_model_exclude_none=True)
@limiter.limit("240/minute")     # une par formulaire, à chaque ouverture de l'écran des pièces
def apercu_du_formulaire(request: Request, project_id: str, doc_id: str, user: User = Depends(get_auth_user), db: Session = Depends(get_db)):
    """Ce que Synorix écrit d'avance dans un formulaire Word de l'acheteur, et ce que « Mon entreprise » ne dit pas encore."""
    if not (lu := _prerempli(db, user, project_id, doc_id)):
        return FormulairePrerempli()
    return FormulairePrerempli(remplis=lu[1].remplis, a_renseigner=lu[1].a_renseigner, lot_a_ecrire=lu[1].lot_a_ecrire,
                                avance_a_cocher=lu[1].avance_a_cocher or None)


@router.get("/{project_id}/tableaux-de-prix/{doc_id}/totaux", response_model=TotauxAVerifier)
@limiter.limit("240/minute")     # un par tableau, à chaque ouverture de l'écran des pièces
def totaux_du_tableau(request: Request, project_id: str, doc_id: str, user: User = Depends(get_auth_user), db: Session = Depends(get_db)):
    """Ce que le total du tableau vierge de l'acheteur n'additionne pas, avant même qu'un prix y soit."""
    projet = _get_project_or_404(project_id, user.organization_id, db)
    piece = pieces_recues(db, projet.id).filter(ProjectDocument.id == doc_id).first()
    if piece is None:
        raise HTTPException(status_code=404, detail="Ce tableau n’est plus dans le dossier. Rechargez la page.")
    chemin, lots = sur_le_disque(piece.file_url), [l["id"] for l in projet.lots_detectes or [] if isinstance(l, dict) and l.get("id")]
    rendre_connexion(db)         # plus de base ensuite : la lecture du classeur attend son tour
    return TotauxAVerifier(phrases=totaux_a_verifier(piece, chemin, projet.selected_lot, projet.selected_lot_name, lots))


class _Tableau(NamedTuple):
    titre: str
    marche: str
    lot: Optional[str]
    entreprise: str
    lignes: list
    options: list


def _tableau_vierge(db: Session, user: User, project_id: str, item_id: str) -> _Tableau:
    """Celui de cette ligne de la liste ; 404 si elle n'est pas un tableau de prix, ou si l'acheteur a donné le sien."""
    projet = _get_project_or_404(project_id, user.organization_id, db)
    item = _get_checklist_item_or_404(item_id, project_id, db)
    if item.document_type_required != TYPE_DPGF or item.template_project_doc_id:
        raise HTTPException(status_code=404, detail="Cette pièce a son propre modèle. Rechargez la page.")
    lot = item.lot or projet.selected_lot
    nom, lots = nom_du_lot(projet, lot), projet.lots_detectes
    cahiers = get_documents_for_lot(pieces_recues(db, project_id).filter(ProjectDocument.type.in_(types_portant("cctp"))).all(), lot, ids_des_lots(projet))
    champs = champs_ranges(projet.critical_fields, lot) or {}
    dites = [dite for cle in ("prestations_supplementaires", "options") for dite in prestations_supplementaires.noms(champs.get(cle), lot) or []]
    org = db.get(Organization, user.organization_id)
    nom_entreprise, siret = raison_sociale_de(org, db), getattr(org, "siret", None)
    titre, marche = abreger(item.details or "Tableau de prix", 120), projet.name
    rendre_connexion(db)         # plus de base ensuite : un cahier des charges de deux cents pages se lit en une seconde
    lignes = tableau_vierge.lignes_du_lot(cahiers, lot_cible(lot, nom, lots))
    return _Tableau(titre, marche, nom, " · ".join(dit for dit in (nom_entreprise, siret and f"SIRET {siret}") if dit), lignes,
                    tableau_vierge.options_non_decrites(lignes, dites))


@router.get("/{project_id}/checklist/{item_id}/tableau-vierge/apercu", response_model=TableauPropose)
@limiter.limit("240/minute")     # un par tableau de prix sans trame, à chaque ouverture de l'écran des pièces
def apercu_du_tableau_vierge(request: Request, project_id: str, item_id: str, user: User = Depends(get_auth_user), db: Session = Depends(get_db)):
    """Ce que porterait le tableau de prix que Synorix prépare quand le dossier n'a pas de trame."""
    tableau = _tableau_vierge(db, user, project_id, item_id)
    ouvrages = [ligne for ligne in tableau.lignes if not ligne.section]
    return TableauPropose(ouvrages=len(ouvrages), quantites=sum(ligne.quantite is not None for ligne in ouvrages),
                          options=sum(ligne.option for ligne in ouvrages) + len(tableau.options))


@router.get("/{project_id}/checklist/{item_id}/tableau-vierge")
@limiter.limit("30/minute")
def telecharger_le_tableau_vierge(request: Request, project_id: str, item_id: str, user: User = Depends(get_auth_user), db: Session = Depends(get_db)):
    """Le tableau de prix à remplir : les ouvrages du cahier des charges, aucun prix, des totaux qui se calculent."""
    t = _tableau_vierge(db, user, project_id, item_id)
    octets = tableau_vierge_excel.classeur(t.titre, marche=t.marche, lot=t.lot, entreprise=t.entreprise, lignes=t.lignes, options=t.options)
    nom = nom_depose(f"{t.titre}.xlsx")
    return Response(octets, media_type=TYPE_XLSX, headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(nom, safe='')}"})


@router.get("/{project_id}/checklist/{item_id}/attestation")
@limiter.limit("30/minute")
def telecharger_l_attestation(request: Request, project_id: str, item_id: str, user: User = Depends(get_auth_user), db: Session = Depends(get_db)):
    """L'attestation d'acceptation du dossier, au nom de l'entreprise, avec les pièces de l'acheteur que la demande nomme."""
    projet = _get_project_or_404(project_id, user.organization_id, db)
    item = _get_checklist_item_or_404(item_id, project_id, db)
    if item.document_type_required != "autre" or item.template_project_doc_id or not attestation_acceptation.demandee(item.details):
        raise HTTPException(status_code=404, detail="Cette pièce n’a pas de modèle préparé. Rechargez la page.")
    pieces = pieces_recues(db, project_id).filter(ProjectDocument.type.in_(attestation_acceptation.TYPES)).order_by(ProjectDocument.type, ProjectDocument.file_name)
    siennes = get_documents_for_lot(pieces.options(load_only(ProjectDocument.type, ProjectDocument.file_name, ProjectDocument.related_lots)).all(),
                                    item.lot or projet.selected_lot, ids_des_lots(projet), avec_info=True)
    octets = attestation_acceptation.document(item.details, item.source_in_rc, formulaires_preremplis.identite(db, user.organization_id),
                                              formulaires_preremplis.marche_de(projet), [(p.type, p.file_name) for p in siennes])
    nom = nom_depose(f"{abreger(item.details, 120)}.docx")
    return Response(octets, media_type=_DOCX, headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(nom, safe='')}"})


@router.get("/{project_id}/formulaires/{doc_id}")
@limiter.limit("30/minute")
def telecharger_le_formulaire(request: Request, project_id: str, doc_id: str, user: User = Depends(get_auth_user), db: Session = Depends(get_db)):
    """Le formulaire Word de l'acheteur, l'identité de l'entreprise écrite aux places prévues."""
    if not (lu := _prerempli(db, user, project_id, doc_id)):
        raise HTTPException(status_code=404, detail="Ce formulaire se remplit à la main : rechargez la page, puis téléchargez la trame de l’acheteur.")
    nom, prerempli = lu
    return Response(prerempli.octets, media_type=_DOCX, headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(nom, safe='')}"})


@router.post(
    "/{project_id}/checklist/{item_id}/upload-completed",
    response_model=ChecklistItemResponse,
)
@limiter.limit("10/minute")
async def upload_completed_template(
    request: Request,
    project_id: str,
    item_id: str,
    file: UploadFile = File(...),
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Dépôt d'un formulaire rempli (DC1 signé, acte d'engagement, tableau de prix) sur sa ligne : il remplace le précédent."""
    _get_project_or_404(project_id, user.organization_id, db)
    item = _get_checklist_item_or_404(item_id, project_id, db)

    if item.source_kind != "dce_template":
        raise HTTPException(
            status_code=400,
            detail="Cette pièce ne se remplit pas à partir d’un modèle du dossier : joignez-la depuis le coffre-fort.",
        )

    reponse = await _recevoir_rempli(request, project_id, file, item.document_type_required, item_id, user, db)
    if reponse is None:
        raise HTTPException(status_code=404, detail=_LIGNE_DISPARUE)
    return reponse


@router.post("/{project_id}/dpgf-upload", response_model=ChecklistItemResponse)
@limiter.limit("10/minute")
async def upload_filled_dpgf(
    request: Request,
    project_id: str,
    file: UploadFile = File(...),
    lot: LotAffiche = None,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Dépôt d'un tableau de prix quand le dossier n'en demande pas : il prend sa ligne dans la liste, comme les autres."""
    exiger_lot_ouvert(_get_project_or_404(project_id, user.organization_id, db), lot)
    reponse = await _recevoir_rempli(request, project_id, file, TYPE_DPGF, None, user, db)
    if reponse is None:
        raise HTTPException(status_code=409, detail="Un tableau de prix est déjà déposé dans ce dossier. Rechargez la page pour le voir.")
    return reponse


class PieceAjoutee(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    nom: Annotated[str, Field(min_length=1, max_length=pieces_ajoutees.NOM_MAX), AfterValidator(lambda v: " ".join(v.split()))]
    dossier: Literal["candidature", "offre"]
    origine: Literal["fichier", "coffre"]


@router.post("/{project_id}/checklist", response_model=ChecklistItemResponse, status_code=201)
@limiter.limit("30/minute")
def ajouter_piece(
    request: Request,
    project_id: str,
    body: PieceAjoutee,
    lot: LotAffiche = None,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Une pièce que la liste ne demande pas : sa ligne reçoit ensuite son fichier, ou une pièce du coffre-fort, comme les autres."""
    project = _get_project_or_404(project_id, user.organization_id, db)
    exiger_lot_ouvert(project, lot)
    try:
        ligne = pieces_ajoutees.ajouter(db, project, nom=body.nom, dossier=body.dossier, du_coffre=body.origine == "coffre")
    except pieces_ajoutees.AjoutRefuse as refus:
        raise HTTPException(status_code=409, detail=str(refus)) from None
    log_action(db, user, "checklist.piece_ajoutee", target_type="checklist_item", target_id=ligne.id, extra={"project_id": project_id})
    db.refresh(ligne)
    return ligne


@router.delete("/{project_id}/checklist/{item_id}", status_code=204)
@limiter.limit("60/minute")
def retirer_piece(
    request: Request,
    project_id: str,
    item_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Retire de la liste une pièce que le client y a ajoutée, avec le fichier déposé pour elle."""
    _get_project_or_404(project_id, user.organization_id, db)
    retiree = pieces_ajoutees.retirer(db, project_id, item_id)
    if retiree is None:
        raise HTTPException(status_code=404, detail=_LIGNE_DISPARUE)
    if not retiree:
        raise HTTPException(status_code=409, detail="Le dossier demande cette pièce : si elle ne vous concerne pas, choisissez « Non concerné ».")
    log_action(db, user, "checklist.piece_retiree", target_type="checklist_item", target_id=item_id, extra={"project_id": project_id})


async def _recevoir_rempli(request: Request, project_id: str, file: UploadFile, type_: str, ligne_id: Optional[str],
                           user: User, db: Session) -> Optional[ChecklistItemResponse]:
    """Reçoit, contrôle et range un formulaire rempli (`formulaires_remplis.deposer`). None : aucune ligne ne l'a pris."""
    from services.raison_sociale import raison_sociale_de

    safe_name = nom_depose(Path(file.filename or "").name)  # strip any path components → defeats traversal
    if not safe_name or ".." in safe_name:
        raise HTTPException(status_code=400, detail="Ce nom de fichier n’est pas accepté. Renommez le fichier, puis déposez-le de nouveau.")

    stockage.verifier_avant_depot(db, user.organization_id, request)
    regle = RegleDepot(_COMPLETED_ALLOWED_EXTENSIONS, _COMPLETED_MAX_SIZE, "PDF, DOCX, DOC, ODT, RTF, XLSX, XLSM, XLS ou ODS")
    if type_ not in TYPES_GRILLES_DE_PRIX:      # une attestation signée sur le chantier se prend en photo ; un tableau de prix, non
        regle = RegleDepot(regle.extensions | image_en_pdf.EXTENSIONS, regle.plafond, "PDF, DOCX, DOC, ODT, RTF, XLSX, XLSM, XLS, ODS, JPG ou PNG")
    with await recevoir_fichier(request, file, regle) as recu:
        file_size = recu.taille
        # Store under projects/<id>/completed so file_serve._authorize_path accepts it
        # (it scopes access by reading the second path segment as the project_id).
        stored_name = f"{uuid.uuid4()}_{_safe_filename(safe_name)}"
        rel_path = Path("projects") / project_id / "completed" / stored_name
        abs_path = UPLOADS_ROOT / rel_path
        await recu.enregistrer_sous(abs_path)   # copie hors de la boucle
    if image_en_pdf.est_une_image(abs_path):
        abs_path = await asyncio.to_thread(_photo_en_pdf, abs_path)
        safe_name, file_size = f"{Path(safe_name).stem}.pdf", abs_path.stat().st_size
    url = f"/uploads/{abs_path.relative_to(UPLOADS_ROOT).as_posix()}"

    org = db.get(Organization, user.organization_id)
    raison_sociale, siret = raison_sociale_de(org, db), getattr(org, "siret", None)

    def ranger() -> Optional[ChecklistItemResponse]:    # dans un fil : lecture du fichier, puis verrou de la liste
        autre_format = _autre_format(db, project_id, ligne_id, safe_name)
        en_texte = type_ not in TYPES_GRILLES_DE_PRIX or safe_name.lower().endswith(EXTENSIONS_TEXTE)        # un bordereau de prix peut être un Word
        trame = _du_modele(db, project_id, ligne_id, ProjectDocument.extracted_text) if en_texte else None
        modele = _du_modele(db, project_id, ligne_id, ProjectDocument.file_url)
        marche = formulaires_remplis.marche_de(db, project_id) if type_ in (*autre_marche.DC, montant_offre.ACTE) else None
        rendre_connexion(db)                            # la lecture peut durer : la connexion ne l'attend pas
        controle = formulaires_remplis.controler(abs_path, type_, raison_sociale=raison_sociale, siret=siret, trame=trame or "",
                                                modele=sur_le_disque(modele), marche=marche)
        if autre_format:
            controle = {**(controle or {}), "motif": autre_format}      # le bon fichier d'abord : le reste se relira sur lui
        ligne = formulaires_remplis.deposer(db, project_id, ligne_id, user, url=url, nom=safe_name, taille=file_size, controle=controle)
        return ChecklistItemResponse.model_validate(ligne) if ligne is not None else None

    reponse = None
    try:
        reponse = await asyncio.to_thread(ranger)
    finally:
        if reponse is None:     # rien n'est rangé : le fichier ne reste pas seul sur le disque
            abs_path.unlink(missing_ok=True)
    return reponse


def _photo_en_pdf(photo: Path) -> Path:
    """La photo devient le PDF qui part à l'acheteur ; elle-même n'est pas gardée."""
    pdf = photo.with_suffix(".pdf")
    try:
        pdf.write_bytes(image_en_pdf.en_pdf(photo))
    except image_en_pdf.ImageIllisible:
        raise HTTPException(status_code=415, detail="Cette photo ne s’ouvre pas. Reprenez-la, ou déposez un PDF.") from None
    finally:
        photo.unlink(missing_ok=True)
    return pdf


def _du_modele(db: Session, project_id: str, ligne_id: Optional[str], colonne) -> Optional[str]:
    """Une colonne de la pièce vierge de l'acheteur que cette ligne fait remplir."""
    return pieces_recues(db, project_id, colonne).join(
        ChecklistItem, ChecklistItem.template_project_doc_id == ProjectDocument.id).filter(ChecklistItem.id == ligne_id).scalar()


def _autre_format(db: Session, project_id: str, ligne_id: Optional[str], nom: str) -> Optional[str]:
    """Un tableau de prix déposé en PDF quand l'acheteur veut l'Excel : pourquoi il est à relire."""
    ligne = db.query(ChecklistItem).filter(ChecklistItem.id == ligne_id, ChecklistItem.project_id == project_id).first() if ligne_id else None
    if ligne is None or ligne.document_type_required not in TYPES_GRILLES_DE_PRIX:
        return None
    lignes = db.query(ChecklistItem).filter(ChecklistItem.project_id == project_id, ChecklistItem.lot.is_not_distinct_from(ligne.lot),
                                            ChecklistItem.document_type_required.in_(TYPES_GRILLES_DE_PRIX)).all()
    return format_des_prix.a_remplacer(format_des_prix.demandes(db, db.get(Project, project_id), lignes).get(ligne.id), nom)


class ReluBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    relu: bool


@router.post("/{project_id}/documents/{doc_id}/relu", status_code=204)
def marquer_relu(
    project_id: str,
    doc_id: str,
    body: ReluBody,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """« Je l'ai relu » : la personne a relu elle-même un formulaire rempli que son contrôle laisse « À relire » (un acte
    d'engagement signé puis scanné n'a pas de texte). Réversible, journalisé ; vise le fichier, jamais celui qui l'a remplacé."""
    from services.audit_logger import log_action
    _get_project_or_404(project_id, user.organization_id, db)
    if not formulaires_remplis.marquer_relu(db, project_id, doc_id, body.relu):
        raise HTTPException(status_code=404, detail="Ce fichier n’est plus dans le dossier : la liste des pièces a changé.")
    log_action(db, user, "formulaire.relu" if body.relu else "formulaire.a_relire",
               target_type="project_document", target_id=doc_id, extra={"project_id": project_id})


class LinkVaultDocBody(BaseModel):
    document_id: str


@router.put(
    "/{project_id}/checklist/{item_id}/link",
    response_model=ChecklistItemResponse,
)
def link_vault_document(
    project_id: str,
    item_id: str,
    body: LinkVaultDocBody,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Link a vault Document to a checklist item (source_kind='vault')."""
    _get_project_or_404(project_id, user.organization_id, db)
    item = _get_checklist_item_or_404(item_id, project_id, db)

    if item.source_kind != "vault":
        raise HTTPException(
            status_code=400,
            detail="Cette pièce se remplit à partir du modèle fourni dans le dossier, pas d’un document du coffre-fort.",
        )

    # B1 — un document supprimé du coffre ne se lie plus (il ne partirait pas
    # dans le ZIP alors que la ligne le dirait présent).
    doc = db.query(Document).filter(
        Document.id == body.document_id,
        Document.organization_id == user.organization_id,
        Document.deleted_at.is_(None),
    ).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document du coffre-fort introuvable.")

    if item.linked_document_id not in (None, doc.id):
        item.effacer_depot()        # la signature confirmée était celle de l'autre pièce
    item.linked_document_id = doc.id
    item.marquer_depose(user)
    item.status = _vault_doc_status(doc, item.document_type_required)
    db.commit()
    db.refresh(item)
    return item


@router.post("/{project_id}/checklist/{item_id}/fiche", response_model=ChecklistItemResponse)
@limiter.limit("10/minute")
def joindre_une_fiche(
    request: Request,
    project_id: str,
    item_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Joint à cette ligne la fiche PDF de « Mon entreprise » qui y répond (effectifs, matériel, chiffre d'affaires, chantiers).
    Elle est rangée au coffre-fort ; déjà fabriquée et le profil inchangé, la même ressert. 409 : le profil ne dit rien du sujet."""
    org_id = user.organization_id
    _get_project_or_404(project_id, org_id, db)
    item = _get_checklist_item_or_404(item_id, project_id, db)
    fiche = fiches_jointes.FICHES.get(item.document_type_required) if item.source_kind == "vault" else None
    if fiche is None:
        raise HTTPException(status_code=400, detail="Aucune fiche de Mon entreprise ne répond à cette pièce : joignez votre fichier.")
    matiere = preparer(db, db.get(Organization, org_id), fiche.rubrique)
    if not fiche.repond(matiere.donnees):
        raise HTTPException(status_code=409, detail=fiche.a_completer)
    document = fiches_jointes.fiche_a_jour(db, org_id, fiche, matiere)
    if document is None:
        rendre_connexion(db)
        try:
            pdf, _ = fiches_rendu.fabriquer("pdf", *matiere)
        except PdfConversionError as exc:
            raise HTTPException(status_code=503, detail=str(exc), headers={"Retry-After": str(exc.retry_apres_s)})
        stockage.verifier_avant_depot(db, org_id, octets=len(pdf))
        rendre_connexion(db)
        document = fiches_jointes.ranger(org_id, fiche, matiere, pdf)
        db.add(document)
        db.flush()
    item = _get_checklist_item_or_404(item_id, project_id, db)      # la liste a pu être refaite pendant la conversion
    fiches_jointes.joindre(db, project_id, item, document, matiere.donnees, user)
    db.commit()
    log_action(db, user, "vault.fiche", target_type="document", target_id=document.id, extra={"rubrique": fiche.rubrique})
    db.refresh(item)
    return item


class ChecklistItemPatch(BaseModel):
    """Manual overrides on a checklist item.

    `status='non_applicable'` lets the user mark an exigence as N/A without
    having to attach a doc — useful when the IA is over-zealous. `details`
    receives the user's free-form comment (kept for export traceability)."""
    status: Optional[str] = None  # one of CHECKLIST_STATUSES + 'non_applicable'
    details: Optional[str] = None
    unlink: Optional[bool] = False  # pièce du coffre seulement ; un formulaire rempli se retire par DELETE /documents/{id}
    # C12 — « Je confirme avoir signé » : demandé seulement quand
    # checklist_matcher.signature_requise le dit (RC qui l'exige, DSH)
    signature_confirmed: Optional[bool] = None


@router.patch(
    "/{project_id}/checklist/{item_id}",
    response_model=ChecklistItemResponse,
)
def patch_checklist_item(
    project_id: str,
    item_id: str,
    payload: ChecklistItemPatch,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Manual overrides: mark N/A, edit comment, or detach a linked doc."""
    _get_project_or_404(project_id, user.organization_id, db)
    item = _get_checklist_item_or_404(item_id, project_id, db)

    allowed_statuses = {
        "present", "manquant", "expire", "expiration_proche", "warning", "non_applicable",
    }
    if payload.signature_confirmed is not None:
        item.signature_confirmed = payload.signature_confirmed
    if payload.status is not None:
        if payload.status not in allowed_statuses:
            raise HTTPException(
                status_code=400,
                detail="Ce statut n’est pas reconnu. Rechargez la page, puis choisissez-en un dans la liste.",
            )
        item.status = payload.status

    if payload.details is not None:
        item.details = payload.details[:500]

    if payload.unlink and item.linked_document_id:
        item.linked_document_id = None
        item.effacer_depot()
        if item.status == "present":
            item.status = "manquant"

    db.commit()
    db.refresh(item)
    return item


class NonConcerneBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    non_concerne: bool


@router.post(
    "/{project_id}/checklist/{item_id}/non-concerne",
    response_model=ChecklistItemResponse,
)
def marquer_non_concerne(
    project_id: str,
    item_id: str,
    body: NonConcerneBody,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """B2 §7 n°8 — « Non concerné » (pièce conditionnelle : DC4 « le cas
    échéant », habilitation « si groupement »…) : persisté, exclu du score,
    réversible, journalisé comme la confirmation des exigences. Repris, le
    statut revient aux faits : pièce du coffre liée, ou trame déposée."""
    project = _get_project_or_404(project_id, user.organization_id, db)
    item = _get_checklist_item_or_404(item_id, project_id, db)
    if item.document_group == "synorix":
        raise HTTPException(status_code=400,
                            detail="Pièce rédigée par Synorix à l’étape Rédiger.")
    if body.non_concerne:
        item.status = "non_applicable"
    elif item.status == "non_applicable":
        _revenir_aux_faits(item, project, db)
    db.commit()
    from services.audit_logger import log_action
    log_action(db, user, "checklist.non_concerne" if body.non_concerne else "checklist.concerne",
               target_type="checklist_item", target_id=item_id,
               extra={"project_id": project_id, "piece": item.document_type_required})
    db.refresh(item)
    return item


def _revenir_aux_faits(item: ChecklistItem, project: Project, db: Session) -> None:
    """La pièce est de nouveau concernée : elle reprend ce qui existe vraiment,
    pièce du coffre-fort (de l'org, non supprimée, jugée à la date du jour) ou trame déposée."""
    depose = item.completed_project_doc
    item.status = statut_du_depot(depose) if depose is not None else statut_sans_depot(item)
    recaler_lignes_coffre([item], lire_le_coffre(db, project.organization_id), remis=project.status in STATUTS_REMIS)


# ── Helpers ──────────────────────────────────────────────────────────────────

# R11 — source UNIQUE (filtre org + soft-delete) ; fini les 7 copies.
from services.project_access import get_owned_project as _get_project_or_404


def _get_checklist_item_or_404(item_id: str, project_id: str, db: Session) -> ChecklistItem:
    item = db.query(ChecklistItem).filter(
        ChecklistItem.id == item_id,
        ChecklistItem.project_id == project_id,
    ).first()
    if not item:
        raise HTTPException(status_code=404, detail=_LIGNE_DISPARUE)
    return item


# Source unique du mapping statut coffre → statut checklist (C10 compris) :
# services/ai/checklist_matcher._vault_doc_status
from services.ai.checklist_matcher import _vault_doc_status  # noqa: E402
