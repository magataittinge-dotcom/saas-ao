"""Ce que le cadre de mémoire de l'acheteur demande de joindre : « (joindre les fiches descriptives des matériels et engins) », « CV à joindre ».

Le règlement n'en dit rien, le mémoire ne peut pas les écrire : chacune devient une ligne des pièces, avec son passage. Sans IA. Seulement ce que
l'entreprise tient déjà tout prêt (fiches, CV, certificats, notices) ; « ou joindre la fiche procédure » laisse le choix de répondre dans le
mémoire ; un devis ou un planning a déjà sa ligne. Dans le doute, rien."""
from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Iterable

from services.document_tagger import est_commune, get_documents_for_lot
from services.pieces_demandees import DEPOT, NOM_MAX
from services.texte_libre import abreger

_PIECE = r"(?:fiches?|cv\b|c\.v\.|curriculums?|certificats?|attestations?|notices?|documentations?|échantillons?|photos?|photographies|agréments?)"
_ARTICLE = r"(?:(?:les?|la|une?|des|vos|ses|leurs?|son|sa|chaque|toutes? les?|tous les)\s+|l['’])"
_JOINDRE = re.compile(rf"(?<!ou )\b(?:joindr(?:e|a|ont)|joignez|annexer(?:a|ont)?|fournir en annexe)\s+(?:obligatoirement\s+|impérativement\s+)?"
                      rf"(?:(?:en|dans une)\s+annexe\s+|à l['’]offre\s+|au mémoire\s+)?{_ARTICLE}?(?P<nom>{_PIECE}[^\n.;:()]{{0,140}})", re.I)
_A_JOINDRE = re.compile(rf"\b(?P<nom>{_PIECE}(?:\s+[\w'’-]+){{0,8}}?)\s+(?:sont |est |seront |sera )?à\s+(?:joindre|annexer)\b", re.I)
_AUTOUR = 250
# Ce qui suit le nom : à quoi elle sert, ou une autre consigne.
_SUITE = re.compile(r"\s*(?:,|\bnécessaires?\b|\butilisé|\bafin\b|\bpour\b|\bet (?:indiquer|préciser|décrire)\b|\bqui\b|\bque\b|\ben annexe\b|\bdans\b|\bpermettant\b"
                    r"|\bobligatoirement\b|\bprévue?s? (?:au|dans|pour)\b).*$", re.I | re.S)


def annexes_demandees(texte: str | None) -> list[tuple[str, str]]:
    """Le nom de chaque pièce à joindre et la phrase qui la demande, dans l'ordre du cadre."""
    trouvees: dict[str, tuple[int, str, str]] = {}
    for motif in (_JOINDRE, _A_JOINDRE):
        for m in motif.finditer(texte or ""):
            nom = " ".join(_SUITE.sub("", m["nom"]).split()).rstrip(" '’-")
            if nom:
                trouvees.setdefault(nom.lower(), (m.start(), nom[0].upper() + nom[1:], _phrase(texte, m.start(), m.end())))
    return [(nom, phrase) for _place, nom, phrase in sorted(trouvees.values())]


def _phrase(texte: str, debut: int, fin: int) -> str:
    avant = re.split(r"\n|(?<=[.;]) ", texte[max(0, debut - _AUTOUR):debut])
    apres = re.split(r"\n|(?<=[.;])\s", texte[fin:fin + _AUTOUR] + "\n")[0]
    tete = avant[0].partition(" ")[2] if len(avant) == 1 and debut > _AUTOUR else avant[-1]           # jamais un mot coupé
    return " ".join(f"{tete}{texte[debut:fin]}{apres}".split())


def exigences_du_cadre(cadres: Iterable, lots: Iterable[str], lots_du_rc: list[str]) -> list:
    """Chaque pièce à joindre, à la forme d'une exigence lue : la liste la réunit à la même pièce demandée au règlement."""
    rendues = []
    for cadre in cadres:
        concernes = [None] if est_commune(cadre.related_lots) else [lot for lot in sorted(lots) if get_documents_for_lot([cadre], lot, lots_du_rc)]
        rendues += [SimpleNamespace(
            id=None, lot=lot, category="offre", priority="obligatoire", exigence_text=f"Joindre au mémoire : {nom}", source_excerpt=phrase,
            source_document=cadre.file_name, source_page=None, piece={"type": "autre", "nom": abreger(nom, NOM_MAX), "quand": DEPOT, "si": None})
            for nom, phrase in annexes_demandees(cadre.extracted_text) for lot in concernes]
    return rendues
