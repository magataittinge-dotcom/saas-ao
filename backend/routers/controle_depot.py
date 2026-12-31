"""B9 — « Avant de déposer » : contrôle des fichiers du dossier, sans IA, sans rien écrire.

``GET /api/projects/{id}/export/controle-fichiers`` lit le MÊME plan que le ZIP (``routers.export._plan_du_zip`` :
mêmes chemins, mêmes noms) et rend les lignes « À relire » de ``services.controle_fichiers_zip`` : passages
« [À COMPLÉTER » restants (formulaires remplis lus sur disque ; mémoire compté sur son contenu, règle de l'export),
noms et chemins qui cassent sur certaines plateformes, taille comparée à la limite du règlement SI l'analyse l'a
relevée. Jamais bloquant. Isolement multi-tenant : projet lu avec ``org_id`` (404 sinon), pièces du coffre filtrées
par organisation, comme le ZIP."""
from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from database import get_db
from models.user import User
from routers.auth import get_auth_user
from services import format_des_prix
from services.controle_fichiers_zip import (
    FichierAControler, controler_fichiers, ligne_a_signer, ligne_format, ligne_memoire, ligne_note, ligne_planning, limite_de_taille,
)
from services.exigences import exigences_pour_memoire
from services.project_access import get_owned_project
from services.rate_limit import limiter
from services.signature_demandee import a_rendre_signee

router = APIRouter()

# Fichiers dont le texte est cherché : ceux que l'entreprise a remplis (formulaires, DPGF). Les pièces du coffre
# (attestations, souvent des scans) ne portent jamais un « [À COMPLÉTER » de Synorix.
_REMPLI = "complete"


@router.get("/{project_id}/export/controle-fichiers")
@limiter.limit("20/minute")
def controle_des_fichiers(
    request: Request,
    project_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    from routers.export import lire_le_dossier
    from services.docx_exporter import compter_passages_a_completer
    from services.raison_sociale import nom_entreprise_effectif

    project = get_owned_project(project_id, user.organization_id, db)
    _, liste, _, memoire, plan = lire_le_dossier(db, project)

    exigences = [{"texte": e.exigence_text, "source": {"type": "exigence", "id": e.id,
                                                       "document": e.source_document, "page": e.source_page}}
                 for e in exigences_pour_memoire(db, project)]
    limite = limite_de_taille(exigences)

    fichiers: list[FichierAControler] = []
    passages_memoire = 0
    chemin_memoire = None
    for entree in plan.entrees:
        chemin_zip = f"{plan.racine}/{entree.dossier}/{entree.nom}"
        if entree.genre == "memoire":
            chemin_memoire = chemin_memoire or chemin_zip            # écrit dans un cadre par critère, il se nomme par le premier
            passages_memoire = compter_passages_a_completer(
                memoire.content_json if memoire else None,
                raison_sociale_vide=not nom_entreprise_effectif(plan.org, db))
        if entree.chemin is None:
            fichiers.append(FichierAControler(chemin_zip))       # taille connue seulement à l'export
            continue
        try:
            etat = entree.chemin.stat()
            taille = etat.st_size
            # P2-3 — identité sur disque : un formulaire inchangé n'est pas relu à chaque appel.
            cle = (str(entree.chemin.resolve()), etat.st_size, etat.st_mtime_ns)
        except OSError:
            taille, cle = None, None
        lire = (lambda chemin=entree.chemin: chemin) if entree.genre == _REMPLI else None
        fichiers.append(FichierAControler(chemin_zip, taille, lire, cle if lire else None))

    lignes = controler_fichiers(fichiers, limite)
    if chemin_memoire:
        ligne = ligne_memoire(chemin_memoire, passages_memoire)
        if ligne:
            lignes.insert(0, ligne)
    lignes[:0] = [ligne_a_signer(f"{plan.racine}/{e.dossier}/{e.nom}", plan.planning) for e in plan.entrees
                  if e.genre == "planning" and a_rendre_signee("planning", plan.planning.source_in_rc)]
    formats = format_des_prix.etats(db, project, liste)
    lignes[:0] = [ligne_format(piece, formats[piece.id]) for piece in liste
                  if piece.id in formats and formats[piece.id]["reste"] in formats[piece.id]["formats"]]
    lignes[:0] = map(ligne_note, plan.notes_attendues)
    if plan.planning_attendu():
        lignes.insert(0, ligne_planning(plan.planning))
    return {
        "lignes": lignes,
        "nombre": len(lignes),
        "fichiers": len(plan.entrees),
        "limite_taille": limite,
    }
