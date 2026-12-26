"""Le bordereau d'une fiche « Mon entreprise » (titre, contact, couleur, lignes libres, logo) et tout ce qu'il faut pour la fabriquer,
relu dans la base (état ENREGISTRÉ). Lu par ``routers/fiches_entreprise.py`` (aperçu, téléchargement) et par
``services/fiches_jointes.py`` (la fiche jointe à un dossier)."""
import re
from typing import NamedTuple, Optional

from sqlalchemy.orm import Session

from database import rendre_connexion
from models.fiche_entreprise import FicheEntreprise
from models.organization import Organization
from schemas.fiches_entreprise import COULEUR_PAR_DEFAUT, SECTIONS
from services import fiches_donnees, fiches_logo
from services.export_naming import nom_propre
from services.sans_accents import sans_accents


def fiche_enregistree(db: Session, org_id: str, rubrique: str) -> Optional[FicheEntreprise]:
    return db.query(FicheEntreprise).filter(FicheEntreprise.organization_id == org_id, FicheEntreprise.rubrique == rubrique).first()


def valeurs_par_defaut(org: Organization, rubrique: str) -> dict:
    return {
        "titre": fiches_donnees.TITRES[rubrique],
        "sous_titre": f"Dossier entreprise · {fiches_donnees.mois_annee(fiches_donnees.aujourdhui())}",
        "contact": fiches_donnees.contact_par_defaut(org),
        "couleur": COULEUR_PAR_DEFAUT,
    }


def bordereau_effectif(org: Organization, fiche: Optional[FicheEntreprise], rubrique: str) -> dict:
    """Le bordereau tel qu'il s'imprime : valeur enregistrée, sinon valeur par défaut de la rubrique."""
    defauts = valeurs_par_defaut(org, rubrique)
    lignes = (fiche.lignes_libres if fiche is not None else None) or []
    return {
        "titre": (fiche.titre if fiche else None) or defauts["titre"],
        "sous_titre": (fiche.sous_titre if fiche else None) or defauts["sous_titre"],
        "contact": (fiche.contact if fiche else None) or defauts["contact"],
        "couleur": (fiche.couleur if fiche else None) or defauts["couleur"],
        "lignes_libres": [l for l in lignes if isinstance(l, dict) and l.get("section") in SECTIONS[rubrique]],
    }


def logo_de_la_fiche(org: Organization, fiche: Optional[FicheEntreprise]) -> tuple[Optional[str], Optional[str]]:
    """(url « /uploads/… », origine) du logo imprimé : celui de la fiche, sinon le logo de l'entreprise."""
    if fiche is not None and fiches_logo.existe(fiche.logo_path):
        return fiche.logo_path, "fiche"
    if fiches_logo.existe(org.logo_url):
        return org.logo_url, "entreprise"
    return None, None


def nom_de_fichier(rubrique: str, societe: str, extension: str) -> str:
    nu = re.sub(r"[^A-Za-z0-9]+", "_", sans_accents(societe)).strip("_")
    return f"{fiches_donnees.NOMS_FICHIER[rubrique]}{'_' + nom_propre(nu, 40) if nu else ''}.{extension}"


class Matiere(NamedTuple):
    """Ce que demandent ``fiches_rendu.fabriquer`` et ``empreinte``, dans leur ordre."""
    donnees: dict
    bordereau: dict
    palette: dict
    logo_png: Optional[bytes]


def preparer(db: Session, org: Organization, rubrique: str) -> Matiere:
    """Rend la connexion avant de revenir : plus de base ensuite, une conversion peut durer."""
    fiche = fiche_enregistree(db, org.id, rubrique)
    bordereau = bordereau_effectif(org, fiche, rubrique)
    donnees = fiches_donnees.assembler(db, org.id, rubrique)
    logo, _origine = logo_de_la_fiche(org, fiche)
    logo_png = fiches_logo.en_png(fiches_logo.lire_local(logo)) if logo else None
    rendre_connexion(db)
    return Matiere(donnees, bordereau, fiches_donnees.palette(bordereau["couleur"]), logo_png)
