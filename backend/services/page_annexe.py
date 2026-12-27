"""L'attestation de visite que l'acheteur met en annexe de son règlement, sans la donner à part : sa page, prête à imprimer.

« ANNEXE 3 / Attestation de visite… / Je soussigné… » : l'intitulé tient sur sa ligne, et « soussigné » suit de près. Un sommaire qui
l'annonce, un article qui la demande n'en sont pas. Sans base ni modèles : la page s'extrait hors de l'API (`services/extraction_processus`)."""
from __future__ import annotations

import re
from typing import Optional

from services import pdf_lecture
from services.listes_texte import fond

_INTITULE = re.compile(r"^[^\n]{0,60}\b(?:attestation|certificat)s?[^\S\n]+de[^\S\n]+visite\b[^\n]{0,60}$", re.M)
_SOUSSIGNE = re.compile(r"\bsoussigne")
_PORTEE = 900


def attestation_de_visite(texte: str) -> bool:
    """Ce texte porte-t-il l'attestation à remplir ?"""
    plie = fond(texte)
    return any(_SOUSSIGNE.search(plie, m.end(), m.end() + _PORTEE) for m in _INTITULE.finditer(plie))


def page_de_l_attestation(source: pdf_lecture.Source) -> Optional[bytes]:
    """Un PDF de cette seule page, ou de toutes celles qui la portent : une par lot."""
    trouvees = [n for n, page in enumerate(pdf_lecture.lire_pages(source)) if attestation_de_visite(page)]
    return pdf_lecture.extraire_pages(source, trouvees) if trouvees else None
