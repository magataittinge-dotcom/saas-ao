"""Un règlement qui n'admet pas Word parmi les fichiers du pli : ses pièces en Word partent alors en PDF (sans IA).

« Les formats électroniques dans lesquels les documents peuvent être transmis sont les suivants : .pdf et .xls. » Le cahier que l'acheteur
donne en Word et veut revoir avec l'offre, l'acte d'engagement que le client remplit, ses formulaires : tous seraient hors de la liste.

Seule compte une liste fermée, qui nomme le PDF, aucun traitement de texte, et ne parle ni d'une pièce en particulier (« la DPGF aux formats
suivants »), ni des logiciels pour lire le dossier, ni de la signature. « Etc. », « … », un mot inconnu : dans le doute, rien ne change."""
from __future__ import annotations

import re
import zipfile
from pathlib import Path
from typing import Optional

from services.texte_libre import abreger

WORD = frozenset({".doc", ".docx", ".odt", ".rtf"})

_ANNONCE = re.compile(r"\b(?:formats?|extensions?)\b[^.;:]{0,140}:", re.I)
_DES_FICHIERS = re.compile(r"documents?|fichiers?|offres?|plis?|dossiers?|pi[eè]ces?|r[ée]ponses?|[ée]lectroniques?", re.I)
_AUTRE_SUJET = re.compile(
    r"logiciel|\blire\b|d[ée]compress|signature|certificat|sauvegarde|\bplans?\b|\bphotos?|m[ée]moire|\bplanning|\bacte|\bprix\b|\bfinanci"
    r"|c?dpgf|\bbpu\b|\bdqe\b|\bdoe\b|\bfactur|r[ée]colement|ex[ée]cut|\bdce\b|mis\w* [aà] disposition|question|interdit|refus|pas\b", re.I)
_FORMAT = r"\.?(?:pdf|acrobat|adobe|xls[xm]?|excel|ods|csv|zip|jpe?g|png|tiff?|dwg|dxf|dwf|pptx?|powerpoint)\b"
_ENTRE = r"(?:[\s,;/•·°()«»\"'–—-]|\b(?:et|ou|formats?|fichiers?|images?|portable|document|microsoft|reader)\b)*"
_LISTE = re.compile(rf"{_ENTRE}{_FORMAT}(?:{_ENTRE}{_FORMAT})*", re.I)
_FINIE = re.compile(r"[ \t)»\"]*(?:$|\.(?=\s|$)|;?\s*\n(?=\s*[A-ZÀ-Ý0-9>]))(?!\s*(?:[-–•·*]|\.?[a-z]))")     # une virgule, une puce de plus : elle continue
_AVANT = 200


def sans_word(texte: Optional[str]) -> Optional[str]:
    """La phrase du règlement dont la liste de formats laisse Word dehors."""
    texte = texte or ""
    for annonce in _ANNONCE.finditer(texte):
        debut = max(texte.rfind(fin, max(annonce.start() - _AVANT, 0), annonce.start()) + 1 for fin in ".;\n:")
        sujet = texte[debut:annonce.end()]
        liste = _LISTE.match(texte, annonce.end(), annonce.end() + 300)
        if not liste or not re.search(r"\bpdf\b|acrobat", liste[0], re.I) or not _DES_FICHIERS.search(sujet) or _AUTRE_SUJET.search(sujet):
            continue
        if _FINIE.match(texte, liste.end()):
            fin = liste.end() + (texte[liste.end():liste.end() + 1] == ")")
            return abreger(" ".join(f"{texte[debut:fin].strip()}.".split()), 300)
    return None


def se_convertit(fichier: Path) -> bool:
    """Un Word que rien ne signe : la signature électronique qu'il porterait ne survivrait pas au PDF."""
    if fichier.suffix.lower() not in WORD:
        return False
    try:
        with zipfile.ZipFile(fichier) as archive:
            return not any("signature" in nom.lower() for nom in archive.namelist())
    except (zipfile.BadZipFile, OSError):
        return True         # un .doc ou un .rtf n'est pas une archive
