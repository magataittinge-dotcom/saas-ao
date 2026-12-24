"""Un texte en ASCII, sans perdre de lettre : « Gros œuvre » devient « Gros oeuvre ».

La décomposition Unicode sépare un accent de sa lettre, pas une ligature. `encode("ascii", "ignore")` seul rendait donc
« Gros uvre » : dans le nom du dossier remis à l'acheteur, et dans la recherche du métier (« gros oeuvre »), qui ne
reconnaissait plus le lot. L'apostrophe courbe disparaissait de même (« chef dequipe »).
"""
import unicodedata
from typing import Optional

_LETTRES = str.maketrans({"œ": "oe", "Œ": "OE", "æ": "ae", "Æ": "AE", "’": "'", "‘": "'"})


def sans_accents(texte: Optional[str]) -> str:
    decompose = unicodedata.normalize("NFKD", (texte or "").translate(_LETTRES))
    return decompose.encode("ascii", "ignore").decode("ascii")
