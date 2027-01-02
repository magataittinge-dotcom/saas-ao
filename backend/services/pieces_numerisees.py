"""Les pièces numérisées d'un dossier (un règlement imprimé, signé, puis scanné) : les pages dont le texte est à reconnaître, la
copie où il se lit, et ce que le client en apprend.

La copie lisible se range à côté du fichier déposé et tient lieu d'aperçu (`project_documents.pdf_preview_url`) : c'est elle que
l'analyse lit, cite et surligne. Le fichier déposé, lui, part tel quel dans le dossier de réponse."""
import logging
import re
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple, Optional

from models.project import TYPE_CADRE, TYPES_GRILLES_DE_PRIX, TYPES_PIECES_CLES, TYPES_SANS_TEXTE
from services import extraction_processus, ocr_local, titre_de_piece
from services.accords import enumerer
from services.document_processor import SANS_TEXTE
from services.pdf_lecture import PEU_DE_TEXTE
from services.pdfium_processus import TravailPdfiumEchoue
from services.piece_scannee import NUMERISE
from services.tableur_formules import que_des_formules

logger = logging.getLogger(__name__)

# Ce que lisent l'analyse et le plan du mémoire, et les notices que lit la rédaction (sécurité, accessibilité : les pièces d'un permis sont
# souvent numérisées). Pas les tableaux de prix : un chiffre mal reconnu ne s'y verrait pas.
TYPES_RECONNUS = (TYPES_PIECES_CLES - TYPES_GRILLES_DE_PRIX) | {TYPE_CADRE, "notice"}
INCONNU = "autre"

_ILLISIBLE_EN_PARTIE = "Document numérisé en partie : pas de texte à lire "
_RECONNU = f"{NUMERISE}son texte est reconnu automatiquement, vérifiez-y les dates et les chiffres"
_EN_PARTIE = f"{NUMERISE}Synorix n'a lu que ses premières pages, qui ne disent pas de quelle pièce il s'agit"
_PLAGES_CITEES = 6


class Lue(NamedTuple):
    texte: str
    pages: Optional[int]
    avertissement: Optional[str]
    copie: Optional[Path] = None


def pages_a_reconnaitre(chemin: Path, nom: str, type_: str, lue: Lue) -> list[int]:
    """Numéros (1 = première) des pages de cette pièce dont le texte n'est que sur l'image."""
    if not lue.pages or not nom.lower().endswith(".pdf") or type_ not in TYPES_RECONNUS | {INCONNU} or not ocr_local.disponible():
        return []
    textes = lue.texte.split(titre_de_piece.PAGE)
    if len(textes) >= lue.pages and not any(map(_presque_vide, textes)):
        return []
    try:
        numerisees = extraction_processus.pages_numerisees(chemin)
    except (TravailPdfiumEchoue, OSError, ValueError) as echec:
        logger.warning("Pages numérisées non cherchées : %s", type(echec).__name__)
        return []
    return numerisees if type_ != INCONNU or _de_garde(numerisees) else []


def sans_texte(pages: list[str]) -> bool:
    """Aucune de ces pages ne se lit, et leur texte pourra être reconnu."""
    return ocr_local.disponible() and all(map(_presque_vide, pages))


def lire(chemin: Path, nom: str, type_: str, deja: Lue, numerisees: list[int], extraire: Callable[[Path], tuple],
         on_page: Optional[Callable[[int, int], None]] = None) -> Lue:
    """La pièce, lue dans sa copie où ces pages sont reconnues ; ``deja``, ce qu'elle donnait sans cela, si rien n'a pu l'être.
    Une pièce que rien ne nomme montre d'abord ses pages de garde ; le reste suit si elles disent ce qu'elle est. Bloquant."""
    copie = chemin.with_name(f"{chemin.stem}.lu.pdf")

    def tenter(demandees: list[int], type_: str, sinon: Lue) -> Lue:
        try:
            reconnues = ocr_local.copie_lisible(chemin, copie, demandees, on_page=on_page)
        except (ocr_local.OcrEchoue, OSError) as echec:
            logger.warning("Pièce numérisée non reconnue : %s", echec if isinstance(echec, ocr_local.OcrEchoue) else type(echec).__name__)
            return sinon
        texte, pages, dit = extraire(copie) if reconnues.lues else ("", None, None)
        if not texte.strip():
            return sinon
        return Lue(puces_reconnues(texte), pages, _avertissement(deja.pages or 1, numerisees, reconnues, type_) or dit, copie)

    sans_elles = deja._replace(avertissement=deja.avertissement or _avertissement(deja.pages or 1, numerisees, None, type_))
    gardes = _de_garde(numerisees)
    if type_ != INCONNU or len(numerisees) <= 2 * titre_de_piece.PAGES_DE_GARDE:        # courte : la relire coûterait plus
        lue = tenter(numerisees, type_, sans_elles)
    else:
        lue = tenter(gardes, type_, sans_elles)
        if (trouve := titre_de_piece.apres_lecture(nom, type_, lue.texte)) in TYPES_RECONNUS:
            lue = tenter(numerisees, trouve, lue)
    if lue.copie is None:
        copie.unlink(missing_ok=True)
    return lue


_PUCE_MAL_LUE = re.compile(r"^(?:[°+][<>]?|e(?=[ \t]))[ \t_]*(?=[^\W\d_])", re.MULTILINE)
_TIRET_MAL_LU = re.compile(r"^-[ \t]*_[ \t_]*(?=\w)", re.MULTILINE)


def puces_reconnues(texte: str) -> str:
    """La reconnaissance lit une puce ronde « e », « ° » ou « + » : « e Un acte de sous-traitance », « + _ Attestation de visite » prolongeaient
    la ligne d'avant, et le plan du mémoire avec elle."""
    return _TIRET_MAL_LU.sub("- ", _PUCE_MAL_LUE.sub("• ", texte))


def detail(avertissement: str) -> Optional[str]:
    """Ce qui n'a pas été lu de cette pièce, lue par ailleurs ; None : tout l'a été, ou rien."""
    if reconnue(avertissement):
        return avertissement.removeprefix(_RECONNU).strip(" ()") or None
    return avertissement.partition(" : ")[2] if avertissement.startswith((NUMERISE, _ILLISIBLE_EN_PARTIE)) else None


def reconnue(avertissement: Optional[str]) -> bool:
    """Toutes ses pages sont passées à la reconnaissance : la relire n'apprendrait rien."""
    return (avertissement or "").startswith(_RECONNU)


def a_relire(type_: str, avertissement: Optional[str]) -> bool:
    """Le client vient de dire ce qu'est cette pièce : son texte, pas ou pas entièrement lu, peut l'être maintenant."""
    return type_ in TYPES_RECONNUS and avertissement is not None


def a_dire(type_: str, avertissement: str) -> bool:
    """Le client y perd quelque chose. Ni un plan sans texte, ni les calculs d'un tableau de prix vierge : ils attendent ses prix. Ni ceux d'un
    relevé de métrés donné pour information : le reste de la feuille est lu."""
    if type_ in TYPES_SANS_TEXTE:
        return avertissement != SANS_TEXTE and not avertissement.startswith(_ILLISIBLE_EN_PARTIE) and not que_des_formules(avertissement)
    return type_ not in TYPES_GRILLES_DE_PRIX or not que_des_formules(avertissement)


def _presque_vide(page: str) -> bool:
    return sum(c.isalnum() for c in page) < PEU_DE_TEXTE


def _de_garde(numerisees: list[int]) -> list[int]:
    return [numero for numero in numerisees if numero <= titre_de_piece.PAGES_DE_GARDE]


def _avertissement(pages: int, numerisees: list[int], reconnues: Optional[ocr_local.Reconnues], type_: str) -> Optional[str]:
    """Rien pour quelques pages en image dans un document qui se lit."""
    if 4 * len(numerisees) < pages:
        return None
    if reconnues is None:
        return SANS_TEXTE if len(numerisees) == pages else _ILLISIBLE_EN_PARTIE + _plages(numerisees)
    muettes = sorted({*numerisees} - {*reconnues.lues} - {*reconnues.blanches})
    if type_ == INCONNU and any(numero > titre_de_piece.PAGES_DE_GARDE for numero in muettes):
        return _EN_PARTIE
    return f"{_RECONNU} (pas de texte reconnu {_plages(muettes)})" if muettes else _RECONNU


def _plages(numeros: list[int]) -> str:
    """« page 2 », « pages 2, 7 à 9 et 12 »."""
    plages: list[list[int]] = []
    for numero in numeros:
        if plages and numero == plages[-1][1] + 1:
            plages[-1][1] = numero
        else:
            plages.append([numero, numero])
    dites = [f"{debut} à {fin}" if fin > debut else str(debut) for debut, fin in plages[:_PLAGES_CITEES]]
    reste = len(plages) - _PLAGES_CITEES
    return ("page " if len(numeros) == 1 else "pages ") + enumerer([*dites, *(["suivantes"] if reste > 0 else [])])
