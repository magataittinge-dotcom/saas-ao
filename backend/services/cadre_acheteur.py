"""Le mémoire d'un lot, dans le cadre Word que l'acheteur donne à remplir : la pièce, son ouverture, et ce que l'écran en dit.

Le Word, le PDF et le dossier à télécharger passent par `remplir` ; `etat` dit la même chose à l'écran. Le remplissage, sans base, est
dans `cadre_rempli`. L'entreprise peut garder la mise en page habituelle (`CHOIX`, rangé avec le mémoire)."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

from sqlalchemy.orm import Session

from services import cadre_rempli, file_storage
from services.cadre_rempli import CadreIllisible, CadreInadapte
from services.dpgf_ouvrages import est_tableur
from services.journaux import motif
from services.libreoffice_isole import PdfConversionError, convertir_en_docx
from services.parties_annoncees import listes_du_memoire, parties_des_listes
from services.plan_dossier import cadres_du_lot

logger = logging.getLogger(__name__)

CHOIX = "cadre_acheteur"            # dans les variables du mémoire : False quand l'entreprise garde la mise en page habituelle
_WORD = (".docx", ".doc", ".odt")
_PASSAGER = ("attente", "delai")    # LibreOffice est occupé : à refaire dans un instant


@dataclass(frozen=True)
class Cadre:
    """Le cadre d'un mémoire, lu en base : le reste se fait sans elle."""
    document: str
    chemin: Optional[Path]          # None : ni Word ni texte LibreOffice, ou plus sur le disque
    libelles: dict[str, str]        # le titre de chaque chapitre dans ce fichier, par son identifiant dans le plan
    ecarte: bool                    # l'entreprise garde la mise en page habituelle

    @property
    def a_remplir(self) -> bool:
        return self.chemin is not None and not self.ecarte

    def remplir(self, contenu: dict[str, Any], **parametres: Any) -> bytes:
        return cadre_rempli.remplir(_en_docx(self.chemin), contenu, libelles=self.libelles, **parametres)

    def etat(self, contenu: dict[str, Any]) -> dict:
        """Ce que l'écran en dit (`schemas.export.CadreAcheteur`). Lève `PdfConversionError` quand LibreOffice est occupé."""
        raison = "format" if self.chemin is None else "choix" if self.ecarte else None
        if raison is None:
            try:
                cadre_rempli.verifier(_en_docx(self.chemin), contenu, libelles=self.libelles)
            except CadreInadapte:
                raison = "titres"
            except CadreIllisible:
                raison = "ouverture"
        return {"document": self.document, "rempli": raison is None, "raison": raison}


def du_memoire(db: Session, project, memoire) -> Optional[Cadre]:
    """Le cadre que l'acheteur donne pour ce lot ; entre deux, le Word plutôt que le PDF. None : il n'en donne pas."""
    pieces = [p for p in cadres_du_lot(db, project, memoire.lot or "") if not est_tableur(p.file_name)]     # en tableur : `cadre_tableur`
    if not pieces:
        return None
    piece = next((p for p in pieces if _se_remplit(p)), pieces[0])
    return Cadre(piece.file_name, chemin_du_fichier(piece) if _se_remplit(piece) else None, libelles_du_cadre(piece),
                 (memoire.variables or {}).get(CHOIX) is False)


def libelles_du_cadre(piece) -> dict[str, str]:
    """Le titre entier de chaque chapitre dans ce fichier, par son identifiant dans le plan."""
    return {p["id"]: p["libelle"] for p in parties_des_listes(listes_du_memoire([{"texte": piece.extracted_text, "source": {}, "cadre": True}]))}


def avec_le_choix(variables: Optional[dict], cadre: bool) -> dict:
    """Les variables d'un mémoire, avec sa mise en page : sans clé, le cadre de l'acheteur."""
    reste = {cle: valeur for cle, valeur in (variables or {}).items() if cle != CHOIX}
    return reste if cadre else {**reste, CHOIX: False}


def garder_le_choix(variables: dict, memoire) -> dict:
    """De même, après une nouvelle rédaction : le choix fait pour ce mémoire tient, même changé pendant qu'elle tournait."""
    return avec_le_choix(variables, (memoire.variables or {}).get(CHOIX) is not False)


def chemin_du_fichier(piece) -> Optional[Path]:
    racine = file_storage.UPLOADS_ROOT.resolve()
    chemin = (racine / (piece.file_url or "").removeprefix("/uploads/").lstrip("/")).resolve()
    return chemin if racine in chemin.parents and chemin.is_file() else None


def _se_remplit(piece) -> bool:
    return (piece.file_name or "").lower().endswith(_WORD)


def _en_docx(chemin: Path) -> bytes:
    if chemin.suffix.lower() == ".docx":
        return chemin.read_bytes()
    fiche = chemin.stat()
    return _converti(chemin, fiche.st_mtime_ns, fiche.st_size)


@lru_cache(maxsize=8)
def _converti(chemin: Path, _date: int, _taille: int) -> bytes:
    """Trois secondes de LibreOffice, une fois par fichier : l'écran, le Word, le PDF et le dossier l'ouvrent tous les quatre."""
    try:
        return convertir_en_docx(chemin, chemin.suffix)
    except PdfConversionError as exc:
        if exc.raison in _PASSAGER:
            raise
        logger.warning("Cadre de l'acheteur non converti (%s)", motif(exc))
        raise CadreIllisible from exc
