"""Les formulaires Word de l'acheteur, à télécharger avec l'identité de l'entreprise déjà écrite (règles : `formulaire_prerempli`).

« Mon entreprise » sait la raison sociale, l'adresse, le SIRET, le dirigeant… et chaque appel d'offres les redemande dans trois ou quatre
documents. Rien n'est gardé en base : le fichier se refait à chaque fois avec les renseignements du jour, sans IA. L'original de l'acheteur
n'est jamais touché.

Un DC1 ou un DC2 demandé, et que l'acheteur ne fournit pas : celui du ministère de l'Économie (`assets/formulaires/`), prérempli de la même façon.
"""
from __future__ import annotations

import logging
import re
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple, Optional

from sqlalchemy.orm import Session

from models.memoire_config import MemoireConfig
from models.organization import Organization
from models.project import ProjectDocument, types_portant
from services import cadre_acheteur, case_avance, delais_acte, formulaire_prerempli as regles
from services.cadre_rempli import CadreIllisible
from services.cahiers_acheteur import vaut_acte
from services.fiches_donnees import euros, exercices_declares
from services.journaux import motif
from services.libreoffice_isole import PdfConversionError
from services.pieces_par_lot import PROPRE_AU_MARCHE, TRAMES, VISITE
from services.pieces_recues import pieces_recues
from services.raison_sociale import nom_entreprise_effectif, raison_sociale_de
from services.texte_libre import abreger

logger = logging.getLogger(__name__)

_FORMULAIRES = frozenset({*(TRAMES[piece] for piece in ("dc1", "dc2", "dc4", "acte_engagement", VISITE)), PROPRE_AU_MARCHE})
_WORD = (".docx", ".doc", ".odt", ".rtf")
_MODELES = Path(__file__).parent.parent / "assets" / "formulaires"
OFFICIELS = {TRAMES["dc1"]: _MODELES / "DC1.docx", TRAMES["dc2"]: _MODELES / "DC2.docx"}      # leur source : LISEZMOI.md, à côté


class Formulaire:
    """Un formulaire vierge et l'identité à y écrire, lus en base : le reste se fait sans elle (LibreOffice ouvre un ancien Word en trois secondes)."""

    def __init__(self, nom: str, type_: str, chemin: Path, identite: dict[str, str], marche: dict[str, str]):
        self.nom = f"{Path(nom).stem}.docx"
        self._chemin, self._attestation = chemin, type_ == TRAMES[VISITE]
        self._acte = type_ == TRAMES["acte_engagement"]
        self._identite, self._marche = tuple(sorted(identite.items())), tuple(sorted(marche.items()))

    def prerempli(self) -> regles.Prerempli:
        """Lève `CadreIllisible` si le fichier ne s'ouvre pas, `PdfConversionError` quand LibreOffice est occupé."""
        fiche = self._chemin.stat()
        return _prerempli(self._chemin, fiche.st_mtime_ns, fiche.st_size, self._identite, self._marche, self._attestation, self._acte)


@lru_cache(maxsize=32)
def _prerempli(chemin: Path, _date: int, _taille: int, identite: tuple, marche: tuple, attestation: bool, acte: bool) -> regles.Prerempli:
    """L'écran demande ce qui est écrit, puis le fichier : un seul calcul."""
    vierge = cadre_acheteur.en_docx(chemin)
    fait = regles.preremplir(vierge, dict(identite), attestation=attestation, marche=dict(marche), acte=acte)
    return fait._replace(avance_a_cocher=case_avance.sans_choix(vierge) is not None)


def a_preremplir(db: Session, project, piece_id: str) -> Optional[Formulaire]:
    """Le formulaire Word de l'acheteur `piece_id`, ou None si la pièce n'en est pas un ou n'est plus sur le disque. Lève `KeyError` quand
    le dossier reçu ne contient pas cette pièce. `dc1_template`, `dc2_template` : le modèle du ministère."""
    if piece_id in OFFICIELS:
        modele = OFFICIELS[piece_id]
        return Formulaire(modele.name, piece_id, modele, identite(db, project.organization_id), marche_de(project))
    piece = pieces_recues(db, project.id).filter(ProjectDocument.id == piece_id).first()
    if piece is None:
        raise KeyError(piece_id)
    acte = piece.type in types_portant("ccap") and vaut_acte(piece.file_name, piece.extracted_text)
    if not (acte or piece.type in _FORMULAIRES) or not (piece.file_name or "").lower().endswith(_WORD):
        return None
    chemin = cadre_acheteur.chemin_du_fichier(piece)
    if chemin is None:
        return None
    return Formulaire(piece.file_name, piece.type, chemin, identite(db, project.organization_id), marche_de(project))


class Reste(NamedTuple):
    places: list[str] = []              # « SIRET », « courriel », « délai que vous proposez »
    avance: Optional[str] = None        # `case_avance.sans_choix`


def ce_qui_reste(depose: Path, type_: str, vierge: Optional[Path]) -> Reste:
    """Ce que l'entreprise n'a pas encore écrit de son identité dans le formulaire Word qu'elle dépose, face au modèle qu'elle a rempli : celui de
    l'acheteur, à défaut celui du ministère ; les délais qu'elle propose ; et la case de l'avance. Un fichier qui ne s'ouvre pas ne dit rien : il se dépose quand même."""
    vierge = vierge or OFFICIELS.get(type_)
    if type_ not in _FORMULAIRES or depose.suffix.lower() not in _WORD:
        return Reste()
    try:
        rempli = cadre_acheteur.en_docx(depose)
        modele = cadre_acheteur.en_docx(vierge) if vierge and vierge.suffix.lower() in _WORD else None
        places = regles.encore_vides(rempli, modele, attestation=type_ == TRAMES[VISITE]) if modele else []
        if modele and (delais := delais_acte.encore_vides(rempli, modele)):
            places.append("délais que vous proposez" if delais > 1 else "délai que vous proposez")
        return Reste(places, case_avance.sans_choix(rempli, modele))
    except (CadreIllisible, PdfConversionError) as exc:
        logger.warning("Places vides d'un formulaire non relues : %s", motif(exc))
        return Reste()


def marche_de(project) -> dict[str, str]:
    """L'acheteur et l'objet, comme la page de garde du mémoire les nomme ; le numéro du lot ouvert et son intitulé."""
    infos = project.infos_marche if isinstance(project.infos_marche, dict) else {}
    lot = re.match(r"(?i)\s*lot\s*(?:n\s*[°o]\s*)?(\d{1,3}\s?[a-z]?)\b", project.selected_lot_name or "")
    objet = infos.get("objet")
    return {"acheteur": abreger(project.maitre_ouvrage or "", 255), "objet": abreger(objet, 1000) if isinstance(objet, str) else "",
            "lot": lot[1] if lot else "", "nom_du_lot": abreger(re.sub(r"^\W+", "", project.selected_lot_name[lot.end():]), 250) if lot else ""}


def identite(db: Session, org_id: str) -> dict[str, str]:
    """Ce que « Mon entreprise » déclare. La raison sociale est celle du répertoire, à défaut le nom d'usage des autres documents."""
    org = db.query(Organization).filter(Organization.id == org_id).first()
    if org is None:
        return {}
    profil = db.query(MemoireConfig).filter(MemoireConfig.organization_id == org_id).first()
    exercices = [e for e in exercices_declares(profil) if e["annee"]]
    return regles.identite_de(
        nom=raison_sociale_de(org, db) or nom_entreprise_effectif(org, db), siret=org.siret or "", adresse=org.address or "",
        forme=org.forme_juridique or "", capital=org.capital_social, greffe=org.greffe_rcs or "", ape=org.naf_code or "",
        courriel=org.email_contact or "", telephone=org.telephone or "",
        dirigeant=(profil.gerant_nom if profil else "") or "", fonction=(profil.gerant_titre if profil else "") or "",
        chiffre_affaires=[(e["annee"], euros(e["valeur"], ht=False)) for e in exercices if e["valeur"]],
        effectifs=[(e["annee"], e["effectif"]) for e in exercices if e["effectif"]])
