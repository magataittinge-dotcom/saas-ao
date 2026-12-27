"""Les formulaires Word de l'acheteur, à télécharger avec l'identité de l'entreprise déjà écrite (règles : `formulaire_prerempli`).

« Mon entreprise » sait la raison sociale, l'adresse, le SIRET, le dirigeant… et chaque appel d'offres les redemande dans trois ou quatre
documents. Rien n'est gardé en base : le fichier se refait à chaque fois avec les renseignements du jour, sans IA. L'original de l'acheteur
n'est jamais touché.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session

from models.memoire_config import MemoireConfig
from models.organization import Organization
from models.project import ProjectDocument
from services import cadre_acheteur, formulaire_prerempli as regles
from services.pieces_par_lot import PROPRE_AU_MARCHE, TRAMES, VISITE
from services.pieces_recues import pieces_recues
from services.raison_sociale import nom_entreprise_effectif, raison_sociale_de

_FORMULAIRES = frozenset({*(TRAMES[piece] for piece in ("dc1", "dc2", "dc4", "acte_engagement", VISITE)), PROPRE_AU_MARCHE})
_WORD = (".docx", ".doc", ".odt")


class Formulaire:
    """Un formulaire vierge et l'identité à y écrire, lus en base : le reste se fait sans elle (LibreOffice ouvre un ancien Word en trois secondes)."""

    def __init__(self, piece: ProjectDocument, chemin: Path, identite: dict[str, str]):
        self.nom = f"{Path(piece.file_name or 'Formulaire').stem}.docx"
        self._chemin, self._identite, self._attestation = chemin, tuple(sorted(identite.items())), piece.type == TRAMES[VISITE]

    def prerempli(self) -> regles.Prerempli:
        """Lève `CadreIllisible` si le fichier ne s'ouvre pas, `PdfConversionError` quand LibreOffice est occupé."""
        fiche = self._chemin.stat()
        return _prerempli(self._chemin, fiche.st_mtime_ns, fiche.st_size, self._identite, self._attestation)


@lru_cache(maxsize=32)
def _prerempli(chemin: Path, _date: int, _taille: int, identite: tuple, attestation: bool) -> regles.Prerempli:
    """L'écran demande ce qui est écrit, puis le fichier : un seul calcul."""
    return regles.preremplir(cadre_acheteur.en_docx(chemin), dict(identite), attestation=attestation)


def a_preremplir(db: Session, project, piece_id: str) -> Optional[Formulaire]:
    """Le formulaire Word de l'acheteur `piece_id`, ou None si la pièce n'en est pas un ou n'est plus sur le disque. Lève `KeyError` quand
    le dossier reçu ne contient pas cette pièce."""
    piece = pieces_recues(db, project.id).filter(ProjectDocument.id == piece_id).first()
    if piece is None:
        raise KeyError(piece_id)
    if piece.type not in _FORMULAIRES or not (piece.file_name or "").lower().endswith(_WORD):
        return None
    chemin = cadre_acheteur.chemin_du_fichier(piece)
    return Formulaire(piece, chemin, identite(db, project.organization_id)) if chemin else None


def identite(db: Session, org_id: str) -> dict[str, str]:
    """Ce que « Mon entreprise » déclare. La raison sociale est celle du répertoire, à défaut le nom d'usage des autres documents."""
    org = db.query(Organization).filter(Organization.id == org_id).first()
    if org is None:
        return {}
    profil = db.query(MemoireConfig).filter(MemoireConfig.organization_id == org_id).first()
    return regles.identite_de(
        nom=raison_sociale_de(org, db) or nom_entreprise_effectif(org, db), siret=org.siret or "", adresse=org.address or "",
        forme=org.forme_juridique or "", capital=org.capital_social, greffe=org.greffe_rcs or "", ape=org.naf_code or "",
        courriel=org.email_contact or "", telephone=org.telephone or "",
        dirigeant=(profil.gerant_nom if profil else "") or "", fonction=(profil.gerant_titre if profil else "") or "")
