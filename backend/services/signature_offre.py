"""L'offre qui se remet signée dès le dépôt, dite au moment de décider : un certificat de signature se commande à l'avance.

D'ordinaire elle ne se signe qu'à l'attribution ; un acheteur peut le vouloir à la remise, et écarter les plis qui ne le sont pas. La phrase est celle que la liste des pièces cite (`services/rc_article.py`)."""
from collections.abc import Iterable
from typing import Optional

from models.project import types_portant
from services.rc_article import LecteurRc

ELECTRONIQUE, SIGNEE = "electronique", "signee"


def du_dossier(pieces: Iterable) -> tuple[Optional[str], Optional[dict]]:
    """(comment l'offre se signe au dépôt, où le règlement le dit) ; (None, None) quand il ne le demande pas."""
    for piece in pieces:
        texte = piece.extracted_text
        if piece.type in types_portant("rc") and texte and (phrase := LecteurRc(texte).signature_du_pli()):
            return ELECTRONIQUE if "lectroni" in phrase else SIGNEE, {"document": piece.file_name, "page": None, "excerpt": phrase}
    return None, None
