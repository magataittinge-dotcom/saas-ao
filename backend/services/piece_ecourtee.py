"""Un fichier qui s'arrête avant la fin : deux pages, quand son sommaire en annonce soixante-deux. Relevé sur un vrai appel d'offres de voirie,
dont l'acheteur n'avait publié que la fin du sommaire de son cahier technique : aucune exigence technique n'en sortait, et rien ne le disait.

Sans IA, sur le texte lu. Au moindre doute, rien : il faut plusieurs intitulés du sommaire au-delà de la dernière page, dont aucun ne se
retrouve dans le fichier (une pièce numérotée à la suite d'une autre commence à la page 45)."""
import re
from pathlib import PurePath
from typing import NamedTuple, Optional

from models.project import TYPES_SANS_TEXTE
from services.accords import accord
from services.sans_accents import sans_accents
from services.texte_libre import abreger
from services.titre_de_piece import PAGE

CLE = "pages_annoncees"         # dans `ProjectDocument.controle`, pour une pièce reçue
_INTITULES_MIN = 5
_LIGNE_MAX = 400
_NUMERO = re.compile(r"(?<!\d)(\d{1,3})$")
_CONDUITE = (".....", "_____", "……", ". . . .")
_MOT = re.compile(r"[^\W\d_]{3}")
_QUE_LE_SOMMAIRE = re.compile(r"sommaire|table des matieres")


class Ecourtee(NamedTuple):
    pages: int          # celles du fichier
    annoncees: int      # la dernière que cite son sommaire
    extrait: str        # la ligne qui la cite


def lire(nom: str, pages: Optional[int], texte: Optional[str]) -> Optional[Ecourtee]:
    if not pages or not texte or not nom.lower().endswith(".pdf") or _QUE_LE_SOMMAIRE.search(_plie(nom)):
        return None
    sommaire, corps = [], []
    for ligne in texte.replace(PAGE, "\n").split("\n"):
        ligne = ligne.strip()
        entree = _entree(ligne)
        if entree:
            sommaire.append((*entree, ligne))
        else:
            corps.append(ligne)
    au_dela = [entree for entree in sommaire if entree[1] > pages]
    if len(au_dela) < _INTITULES_MIN:
        return None
    _, derniere, extrait = max(au_dela, key=lambda entree: entree[1])
    if 2 * derniere < 3 * pages:
        return None
    present = _plie(" ".join(corps))
    return None if any(_plie(titre) in present for titre, *_ in au_dela) else Ecourtee(pages, derniere, extrait)


def noter(piece) -> None:
    """À chaque lecture d'une pièce reçue : ce que son sommaire annonce, s'il en annonce plus qu'elle n'en a."""
    lue = lire(piece.file_name or "", piece.page_count, piece.extracted_text)
    piece.controle = {CLE: lue.annoncees} if lue else None


def _entree(ligne: str) -> Optional[tuple[str, int]]:
    """« 41.8. Bétonnage par grand vent ........ 56 » : (son intitulé, sa page)."""
    if len(ligne) > _LIGNE_MAX or not (numero := _NUMERO.search(ligne)):
        return None
    avant = ligne[:numero.start()].rstrip()
    titre = avant.rstrip(" ._…")
    return (titre, int(numero[1])) if avant.endswith(_CONDUITE) and _MOT.search(titre) else None


def _plie(texte: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", sans_accents(texte).lower()))


def detail(type_: str, pages: Optional[int], controle: Optional[dict]) -> Optional[str]:
    """« 2 pages, son sommaire en annonce 62 », pour une pièce que l'analyse lit."""
    annoncees = (controle or {}).get(CLE)
    return f"{accord(pages, 'page', 'pages')}, son sommaire en annonce {annoncees}" if annoncees and pages and type_ not in TYPES_SANS_TEXTE else None


def questions(pieces: list) -> list[dict]:
    """La question à poser à l'acheteur pour chacune de ces pièces, au format des « Points à éclaircir »."""
    lues = [(p, lue) for p in pieces if p.type not in TYPES_SANS_TEXTE and (lue := lire(p.file_name or "", p.page_count, p.extracted_text))]
    return [{
        "question": f"Le fichier « {abreger(PurePath(p.file_name).stem, 120)} » compte {accord(lue.pages, 'page', 'pages')}, alors que son sommaire en annonce "
                    f"{lue.annoncees} : pourriez-vous publier le fichier entier ?",
        "pourquoi": "L'entreprise s'engagerait sinon sur des prescriptions qu'elle n'a pas lues.",
        "source_document": p.file_name, "source_page": lue.pages, "extrait": lue.extrait,
    } for p, lue in lues]
