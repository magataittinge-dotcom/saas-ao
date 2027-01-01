"""Le délai que l'entreprise propose, à écrire dans l'acte d'engagement : « Le délai d'exécution que propose le candidat est de : ……… jours ».

Il l'engage, et il est souvent noté. Laissé en pointillés, l'offre n'en propose aucun. Un délai que l'acheteur n'a pas écrit lui-même
(« La durée du marché est de …… mois ») n'est pas à l'entreprise : sans un mot qui la désigne, rien n'est dit. Ni base, ni réseau."""
from __future__ import annotations

import re
from collections import Counter
from itertools import islice

from docx.oxml.ns import qn

from services import cadre_rempli as cr

_PARAGRAPHES_MAX = 20_000
_AU_DESSUS = 4                  # paragraphes non vides où l'acte dit que c'est à l'entreprise d'écrire
_PLACE = re.compile(r"(?<![\d.…_])[.…_\s]*(?:[.…_]{3}|…)[.…_\s]*(?:jours?|semaines?|mois)\b", re.IGNORECASE)
_A_ELLE = re.compile(r"\b(?:candidats?|soumissionnaires?|entreprises?|entrepreneurs?|titulaires?|propos\w+|je|nous|engag(?:e|eons|ent))\b")


def encore_vides(rempli: bytes, vierge: bytes) -> int:
    """Combien des délais que le modèle lui laisse à écrire y sont toujours en pointillés. Lève `cadre_rempli.CadreIllisible`."""
    return sum((_places(rempli) & _places(vierge)).values())


def _places(octets: bytes) -> Counter[tuple[str, str]]:
    """(ce que la ligne demande, la ligne) des délais en pointillés."""
    places: Counter[tuple[str, str]] = Counter()
    au_dessus: list[str] = []
    for p in islice(cr._ouvrir(octets).element.body.iter(qn("w:p")), _PARAGRAPHES_MAX):
        texte = "".join(t.text or "" for t in p.iter(qn("w:t")))
        if not (cle := cr.cle_de(texte)):
            continue
        for place in _PLACE.finditer(texte):
            demande = cr.cle_de(texte[:place.start()]) or (au_dessus[-1] if au_dessus else "")
            if re.search(r"\bdelais?\b", demande) and _A_ELLE.search(" ".join([*au_dessus, cle])):
                places[demande, cle] += 1
        au_dessus = [*au_dessus, cle][-_AU_DESSUS:]
    return places
