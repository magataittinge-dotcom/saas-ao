"""« Relire mon mémoire » (phase F) : contrôle déterministe, sans IA, du mémoire rédigé d'un projet.

Lecture seule : la route ne modifie rien et n'appelle jamais le modèle (le service ``relecture_memoire`` est pur).
Isolement multi-tenant : le projet est lu avec ``org_id`` (404 sinon), toutes les lectures filtrent sur ce projet."""
import json

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from database import get_db
from models.memoire_config import MemoireConfig
from models.organization import Organization
from models.project import TYPE_ADDITIF, types_portant
from models.qualification import Qualification
from models.user import User
from routers.auth import get_auth_user
from routers.memoire import longueur_du_memoire
from schemas.export import LongueurMemoire
from services.ai.dtu_autorises import regle_dtu
from services.ai.memoire_entreprise import chantier_dit, entreprise_dite
from services.checklist_builder import lignes_du_dossier
from services.document_tagger import ids_des_lots
from services.engagements_memoire import a_confirmer
from services.exigences import exigences_pour_memoire
from services.exigences_du_lot import criteres_du_projet
from services.heure_paris import aujourdhui
from services.lots_suivis import memoire_du_lot
from services.pieces_recues import pieces_recues
from services.project_access import get_owned_project
from services.raison_sociale import nom_entreprise_effectif
from services.rate_limit import limiter
from services.relecture_memoire import relire_memoire

router = APIRouter()


def _source_exigence(item) -> dict | None:
    """Source d'une ligne de checklist ou d'une exigence : l'exigence d'origine (le panneau « Voir dans le dossier »
    s'y ancre), sinon le document et la page cités."""
    exigence_id = getattr(item, "source_exigence_id", None)
    if exigence_id:
        return {"type": "exigence", "id": exigence_id}
    if item.source_document:
        return {"type": "champ", "document": item.source_document, "page": item.source_page,
                "excerpt": getattr(item, "source_in_rc", None)}
    return None


def _source_criteres(db: Session, project) -> dict | None:
    """La source des critères (page du RC qui porte le jugement des offres), lue dans les champs critiques du lot
    par la même lecture que la carte « L'AO en 30 secondes » (rangés par l'analyse, sinon calculés : D-05)."""
    from routers.analysis import _champs_critiques_lus
    champs = _champs_critiques_lus(db, project)
    if not isinstance(champs, dict):
        return None
    source = (champs.get("criteres") or {}).get("source")
    if not isinstance(source, dict) or not source.get("document"):
        return None
    return {"type": "champ", "document": source["document"], "page": source.get("page"),
            "excerpt": source.get("excerpt")}


def _source_limite(limite: dict | None) -> dict | None:
    """Où le dossier fixe la longueur, écrit comme la source des autres lignes de la relecture."""
    source = limite and limite["source"]
    if not source:
        return None
    return {"type": "exigence", "id": source["id"]} if source["type"] == "exigence" else {
        "type": "champ", "document": source["document"], "page": source["page"], "excerpt": source["extrait"]}


@router.get("/{project_id}/memoire/relecture")
@limiter.limit("30/minute")
def relire_mon_memoire(
    request: Request,
    project_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    project = get_owned_project(project_id, user.organization_id, db)
    memoire = memoire_du_lot(db, project)
    if memoire is None or not isinstance(memoire.content_json, dict):
        raise HTTPException(status_code=404, detail="Aucun mémoire à relire pour ce dossier.")

    docs = pieces_recues(db, project.id).all()
    ids_lots = ids_des_lots(project)
    regle = regle_dtu(docs, project.selected_lot, project.selected_lot_name, project.lots_detectes or [], ids_lots)

    pieces = [{"type": i.document_type_required, "source": _source_exigence(i)} for i in lignes_du_dossier(db, project.id)]
    lues = exigences_pour_memoire(db, project)
    org = db.query(Organization).filter(Organization.id == user.organization_id).first()
    longueur = longueur_du_memoire(project, memoire, org, db, lues)
    relecture = relire_memoire(
        memoire.content_json,
        criteres=criteres_du_projet(project),
        source_criteres=_source_criteres(db, project),
        pieces=pieces,
        dtu_autorises=regle.numeros(),
        depassement=longueur["depassement"],
        source_limite=_source_limite(longueur["limite_pages"]),
        notes_trop_longues=[(note["depassement"], _source_limite(note["limite"])) for note in longueur["notes"] if note["depassement"]],
        raison_sociale_vide=not nom_entreprise_effectif(org, db),
    )
    corps = {**relecture.en_dict(), **LongueurMemoire(**longueur).model_dump()}
    corps["exigences"] = _exigences_reliees(memoire.content_json, lues, docs)   # B4
    declare = _dit_par_l_entreprise(db, org, memoire)      # d'un tenant, puis réponse par réponse : « délai » : « 18 semaines » se suffit
    corps["engagements"] = a_confirmer(memoire.content_json, [*(d.extracted_text or "" for d in docs), declare, *declare.splitlines()])
    return corps


def _dit_par_l_entreprise(db: Session, org: Organization, memoire) -> str:
    """Ce que la rédaction a reçu de l'entreprise : son profil, ce qu'elle y a corrigé pour ce mémoire, et ses réponses de « Rédiger »."""
    cfg = db.query(MemoireConfig).filter(MemoireConfig.organization_id == org.id).first()
    qualifications = db.query(Qualification).filter(Qualification.organization_id == org.id, Qualification.deleted_at.is_(None))
    dit = entreprise_dite(org, cfg, None, qualifications=qualifications, corrections=memoire.profile_overrides, jour=aujourdhui())
    return json.dumps([dit, chantier_dit(memoire.variables or {})], ensure_ascii=False, indent=1)


def _exigences_reliees(contenu, lues, docs) -> dict:
    """B4 — les exigences de contenu technique du RÈGLEMENT et de ses additifs (tous les documents si aucun RC n'est typé),
    dans l'ordre des pages, reliées au paragraphe du mémoire qui les traite."""
    from services.exigences_memoire import relier_exigences, resume

    noms_rc = {d.file_name for d in docs if d.type in types_portant("rc")}
    noms_rc |= {d.file_name for d in docs if noms_rc and d.type == TYPE_ADDITIF}
    du_rc = [e for e in lues if e.source_document and (not noms_rc or e.source_document in noms_rc)]
    du_rc.sort(key=lambda e: e.source_page if e.source_page is not None else 10_000)
    exigences = [{"id": e.id, "texte": e.exigence_text, "categorie": e.category, "piece": e.piece,
                  "source": {"type": "exigence", "id": e.id, "document": e.source_document, "page": e.source_page}}
                 for e in du_rc]
    return resume(relier_exigences(contenu, exigences))
