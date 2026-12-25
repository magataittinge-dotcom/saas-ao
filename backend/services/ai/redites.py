"""Les exigences relevées deux fois au passage d'une tranche à la suivante.

Une longue pièce part à l'IA par tranches qui se recouvrent de quelques lignes, pour qu'aucune phrase ne soit coupée. Ce que disent ces
lignes est donc relevé deux fois, en d'autres mots : « Respecter une période de préparation d'un mois et demi à compter du début du
délai » puis « Prévoir une période de préparation d'un mois et demi débutant avec le délai ». Pur : ni base, ni IA."""
import re

from services.pieces_demandees import demandee
from services.sans_accents import sans_accents

_ECART = 200                # de caractères entre leurs deux passages : la même phrase, ou presque
_EN_COMMUN = 0.6            # des mots de la plus courte des deux
_RACINE = 5                 # « début » et « débutant »


def _a_plat(texte) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", sans_accents(texte or "").lower()))


def _dit(exigence: dict) -> tuple[frozenset, frozenset]:
    """Les mots et les nombres de son texte. Un petit mot (« du », « par ») ne compte pas ; « 10 000 » et « 10000 » sont un seul nombre."""
    suite = re.sub(r"(?<=\d) (?=\d{3}\b)", "", _a_plat(exigence.get("exigence"))).split()
    return frozenset(m[:_RACINE] for m in suite if len(m) > 3 and not m.isdigit()), frozenset(m for m in suite if any(map(str.isdigit, m)))


def _dans_le_recouvrement(exigences: list, recouvrement: str) -> list[tuple]:
    """(rang, place de son passage, pièce demandée, mots, nombres) de celles dont le passage s'y trouve en entier."""
    places = ((rang, recouvrement.find(_a_plat(e.get("source_excerpt")) or "\n"), e) for rang, e in enumerate(exigences) if isinstance(e, dict))
    return [(rang, place, demandee(e), *_dit(e)) for rang, place, e in places if place >= 0]


def sans_redites(avant: list, apres: list, recouvrement: str) -> tuple[list, list]:
    """Les exigences de deux tranches qui se suivent, sans celles de l'une que l'autre dit aussi. Reste celle qui dit la pièce à
    remettre, puis celle qui donne le plus de nombres ; deux pièces, ou des nombres différents, sont deux exigences. Chacune n'en écarte qu'une : « attestation décennale » et
    « attestation de responsabilité civile », tirées de la même phrase, restent deux."""
    texte = _a_plat(recouvrement)
    couples = []
    for rang_a, place_a, piece_a, mots_a, nombres_a in _dans_le_recouvrement(avant, texte):
        for rang_b, place_b, piece_b, mots_b, nombres_b in _dans_le_recouvrement(apres, texte):
            communs = len(mots_a & mots_b) / (min(len(mots_a), len(mots_b)) or 1)
            if (communs >= _EN_COMMUN and abs(place_a - place_b) <= _ECART and (nombres_a <= nombres_b or nombres_b <= nombres_a)
                    and (piece_a == piece_b or None in (piece_a, piece_b))):
                couples.append((-communs, rang_a, rang_b, nombres_a < nombres_b if piece_a == piece_b else piece_a is None))
    prises_a, prises_b, de_trop_a, de_trop_b = set(), set(), set(), set()
    for _, rang_a, rang_b, la_seconde_en_dit_plus in sorted(couples):
        if rang_a in prises_a or rang_b in prises_b:
            continue
        prises_a.add(rang_a)
        prises_b.add(rang_b)
        if la_seconde_en_dit_plus:
            de_trop_a.add(rang_a)
        else:
            de_trop_b.add(rang_b)
    return [e for r, e in enumerate(avant) if r not in de_trop_a], [e for r, e in enumerate(apres) if r not in de_trop_b]
