"""La case de l'avance, dans un acte d'engagement : « Si aucune case n'est cochée, le pouvoir adjudicateur considérera que l'entreprise
renonce au bénéfice de l'avance ».

Les logiciels de rédaction des acheteurs l'écrivent dans presque tous les actes. Laissée vide, l'entreprise perd sans le savoir la somme
versée au démarrage. Synorix ne coche pas à sa place et ne conseille rien : il dit ce que l'acheteur écrit qu'il en lira. Sans cette
phrase, rien n'est dit. Ni base, ni réseau."""
from __future__ import annotations

import re
from hashlib import sha256
from itertools import chain, islice
from typing import NamedTuple, Optional

from docx.oxml.ns import qn

from services import cadre_rempli as cr
from services import cases_word

AUCUNE, TOUTES = "aucune", "toutes"

_PARAGRAPHES_MAX = 20_000
_AU_DESSUS = 30                 # paragraphes, cellules vides comprises, entre la question et ce que l'acheteur en lit
_COTE_MAX = 28.5                # points, 1 cm : l'image d'un petit carré, que ces logiciels posent là où Word a des cases
_VML = "{urn:schemas-microsoft-com:vml}"        # les images d'avant Word 2010
_DESSINS = (qn("w:drawing"), qn("w:pict"), qn("w:object"))
_SIGNES = re.compile(r"[☐☒☑\s]+")
_CLAUSE = re.compile(r"\b(?:aucune (?:des )?(?:deux )?cases? n (?:est|a ete)|(?:la|les) cases? n (?:est|sont|a ete|ont ete) pas) cochees?\b"
                     r".{0,200}\brenonc\w+(?: \w+){0,6} avance\b")
_LES_DEUX = re.compile(r"\bles (?:deux )?cases sont cochees\b")


class _Question(NamedTuple):
    texte: str                  # de la question à la phrase, sans les cases
    cases: list                 # celles que Word sait cocher
    dessins: tuple[str, ...]    # ses images, à leur empreinte ; « » pour une forme dessinée
    les_deux: bool              # l'acheteur écarte aussi deux cases cochées


def sans_choix(rempli: bytes, vierge: Optional[bytes] = None) -> Optional[str]:
    """`AUCUNE` ou `TOUTES` : les cases de l'avance sont ainsi dans ce Word, et il dit y lire une renonciation. Une réponse écrite autrement,
    un « X » à côté d'un carré dessiné, se voit à ce qui n'est plus comme dans le modèle. Lève `cadre_rempli.CadreIllisible`."""
    lue = _question(cr._ouvrir(rempli))
    if lue is None:
        return None
    modele = _question(cr._ouvrir(vierge)) if vierge else None
    if (lue.texte, lue.dessins) != (modele.texte, modele.dessins) if modele else re.search(r"\bx\b", lue.texte):
        return None
    cochees = sum(map(cases_word.cochee, lue.cases))
    return AUCUNE if not cochees else TOUTES if lue.les_deux and len(lue.cases) > 1 and cochees == len(lue.cases) else None


def _question(document) -> Optional[_Question]:
    """Ce qui va de la question à la phrase où l'acheteur dit ce qu'il lit d'une case vide ; remonté depuis cette phrase."""
    paragraphes = [(p, _SIGNES.sub(" ", "".join(t.text or "" for t in p.iter(qn("w:t")))).strip())
                   for p in islice(document.element.body.iter(qn("w:p")), _PARAGRAPHES_MAX)]
    for i, (_p, texte) in enumerate(paragraphes):
        if "avance" not in texte or not _CLAUSE.search(dit := cr.cle_de(texte)):
            continue
        cases, carres, dessins, textes = [], 0, [], []
        for p, au_dessus in reversed(paragraphes[max(0, i - _AU_DESSUS):i]):
            siennes, images = cases_word.cases(p), list(p.iter(*_DESSINS))
            cases += siennes
            carres += sum(map(_petite, images))
            dessins += [_empreinte(document, image) for image in images]
            textes.append(cr.cle_de(au_dessus))
            if not siennes and not images and len(au_dessus.split()) > 4:       # la question elle-même ; au-dessus, ce sont d'autres cases
                break
        return _Question(" ".join(filter(None, reversed(textes))), cases, tuple(dessins), bool(_LES_DEUX.search(dit))) if cases or carres else None
    return None


def _petite(image) -> bool:
    cotes = [int(e.get(cote) or 0) / 12_700 for e in image.iter(qn("wp:extent")) for cote in ("cx", "cy")]
    cotes += [float(c) for forme in image.iter(f"{_VML}shape") for c in re.findall(r"(?:^|;)\s*(?:width|height):([\d.]+)pt", forme.get("style") or "")]
    return len(cotes) > 1 and 0 < min(cotes) and max(cotes) <= _COTE_MAX


def _empreinte(document, image) -> str:
    """Un carré vide remplacé par le même, coché : l'image n'est plus la même. Son nom dans le fichier, lui, change à chaque enregistrement."""
    liens = [e.get(attribut) for e, attribut in chain(((b, qn("r:embed")) for b in image.iter(qn("a:blip"))),
                                                     ((i, qn("r:id")) for i in image.iter(f"{_VML}imagedata")))]
    partie = document.part.related_parts.get(liens[0]) if liens else None
    return sha256(partie.blob).hexdigest() if partie is not None else ""
