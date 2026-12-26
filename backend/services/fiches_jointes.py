"""Une fiche de « Mon entreprise » jointe à un dossier, en un geste.

Le règlement demande les effectifs, le matériel, le chiffre d'affaires ou les travaux déjà faits ; le profil les a, et la fiche
(``services/fiches_rendu``) les met en page. Elle est fabriquée en PDF, rangée au coffre-fort comme un document déposé, et reliée à
la ligne de la liste des pièces. Tant que le profil n'a pas changé, c'est le même document qui sert à tous les dossiers.

``fiche_a_jour`` et ``joindre`` parlent à la base ; ``fabriquer`` (LibreOffice, disque) se fait sans la tenir.
"""
import asyncio
from typing import Callable, NamedTuple, Optional

from sqlalchemy.orm import Session

from models.checklist_item import ChecklistItem
from models.document import Document
from models.user import User
from services import fiches_rendu
from services.ai.checklist_matcher import _vault_doc_status
from services.checklist_builder import lignes_du_dossier
from services.fiches_bordereau import Matiere, nom_de_fichier
from services.fiches_entreprise import TYPE_PDF
from services.file_storage import FileStorage
from services.heure_paris import aujourdhui
from services.vault_classifier import category_for_type, compute_document_status


def _lignes(donnees: dict, *sections: str) -> list[dict]:
    return [ligne for s in donnees["sections"] if s["id"] in sections for ligne in s["lignes"]]


class Fiche(NamedTuple):
    rubrique: str
    type_document: str                          # celui du coffre-fort
    repond: Callable[[dict], bool]              # le profil dit-il ce que la pièce demande ?
    a_completer: str


# Une pièce demandée par le règlement → la fiche qui y répond. Une fiche peut en couvrir deux (effectifs et matériel).
FICHES: dict[str, Fiche] = {
    "effectifs": Fiche(
        "moyens", "effectifs", lambda d: any(l["libelle"] for l in _lignes(d, "01")),       # un nombre, pas des noms seuls
        "Vos effectifs ne sont pas encore renseignés : ajoutez-les dans Mon entreprise, rubrique Moyens."),
    "moyens_materiels": Fiche(
        "moyens", "effectifs", lambda d: bool(_lignes(d, "03", "04")),
        "Votre matériel n’est pas encore renseigné : ajoutez-le dans Mon entreprise, rubrique Moyens."),
    "chiffre_affaires": Fiche(
        "identite", "chiffre_affaires", lambda d: any(t["libelle"].startswith("CA HT") for t in d["tuiles"]),
        "Votre chiffre d’affaires n’est pas encore renseigné : ajoutez-le dans Mon entreprise, rubrique Identité."),
    "attestation_travaux": Fiche(
        "certifications", "attestation_travaux", lambda d: bool(d["references"]["lignes"]),
        "Vos chantiers ne sont pas encore renseignés : ajoutez-les dans Mon entreprise, rubrique Certifications et références."),
}


def _marque(rubrique: str, empreinte: str = "") -> str:
    """Ce que porte le nom du fichier sur le disque : d'où il vient, et l'état du profil dont il est tiré."""
    return f"-fiche-{rubrique}-{empreinte[:16]}"


def _nom_sur_le_disque(org_id: str, fiche: Fiche, matiere: Matiere) -> str:
    empreinte = fiches_rendu.empreinte(org_id, fiche.rubrique, "pdf", matiere.donnees, matiere.bordereau, matiere.logo_png)
    return _marque(fiche.rubrique, empreinte).lstrip("-") + ".pdf"


def fiche_a_jour(db: Session, org_id: str, fiche: Fiche, matiere: Matiere) -> Optional[Document]:
    """La fiche déjà au coffre-fort, tirée du même profil (à la virgule près) ; None s'il faut la fabriquer."""
    return db.query(Document).filter(
        Document.organization_id == org_id, Document.deleted_at.is_(None),
        Document.file_url.endswith("-" + _nom_sur_le_disque(org_id, fiche, matiere), autoescape=True),
    ).order_by(Document.uploaded_at.desc()).first()


def ranger(org_id: str, fiche: Fiche, matiere: Matiere, pdf: bytes) -> Document:
    """Écrit le PDF au coffre-fort ; le document rendu reste à ajouter à la base."""
    url = asyncio.run(FileStorage().upload(pdf, _nom_sur_le_disque(org_id, fiche, matiere), f"organizations/{org_id}/vault", TYPE_PDF))
    jour = aujourdhui()
    return Document(
        organization_id=org_id, type=fiche.type_document, category=category_for_type(fiche.type_document), file_url=url,
        file_name=nom_de_fichier(fiche.rubrique, matiere.donnees["societe"]["nom"], "pdf"), issued_date=jour,
        status=compute_document_status(fiche.type_document, None, issued_date=jour),
    )


def joindre(db: Session, project_id: str, item: ChecklistItem, document: Document, donnees: dict, user: User) -> None:
    """Relie la fiche à la ligne demandée, et aux autres lignes du dossier ouvert qu'elle couvre : celles qui n'ont pas de pièce, ou
    une fiche plus ancienne de la même rubrique. Une pièce choisie par le client reste en place."""
    rubrique = FICHES[item.document_type_required].rubrique
    for ligne in lignes_du_dossier(db, project_id):
        couverte = FICHES.get(ligne.document_type_required)
        if ligne.id != item.id:
            if not couverte or couverte.rubrique != rubrique or not couverte.repond(donnees):
                continue
            if ligne.source_kind != "vault" or ligne.status == "non_applicable" or not _a_pourvoir(db, ligne, rubrique):
                continue
        if ligne.linked_document_id != document.id:
            ligne.effacer_depot()           # la signature confirmée était celle de l'autre pièce
        ligne.linked_document_id = document.id
        ligne.marquer_depose(user)
        ligne.status = _vault_doc_status(document, ligne.document_type_required)


def _a_pourvoir(db: Session, ligne: ChecklistItem, rubrique: str) -> bool:
    piece = db.get(Document, ligne.linked_document_id) if ligne.linked_document_id else None
    return piece is None or _marque(rubrique) in piece.file_url
