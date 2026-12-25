"""L'ordre de lecture d'une page de PDF quand le fichier range un bloc après ce qui le suit.

Un tableau ajouté tard dans le Word de l'acheteur s'écrit souvent en dernier dans le PDF. PDFium rend le texte dans l'ordre du fichier : la
page montre « Lot 4 », son tableau, puis « Lot 5 » ; le texte donnait « Lot 4 », « Lot 5 » et le tableau du lot 4 en bas de page, sans lot.

Seul change de place un bloc qui tient en entier dans un vide laissé par les autres lignes, à l'aplomb de celles qui bordent ce vide. Deux
colonnes, ou les cases voisines d'un tableau : rien ne bouge."""
from typing import NamedTuple, Optional, Sequence

LIGNES_MAX = 300             # au-delà : un plan, ses étiquettes n'ont pas d'ordre
_BLOCS_MAX = 10              # déplacés par page
_JEU = 1.0                   # point : deux lignes qui se touchent


class Ligne(NamedTuple):
    """Une ligne de texte : ses caractères (fin exclue), et sa place dans la page (origine en bas à gauche)."""
    debut: int
    fin: int
    gauche: float
    bas: float
    droite: float
    haut: float


def ranger(lignes: Sequence[Ligne]) -> Optional[list[Ligne]]:
    """Les lignes dans l'ordre de lecture, ou None quand celui du fichier convient."""
    if len(lignes) > LIGNES_MAX:
        return None
    rangees = list(lignes)
    for _ in range(_BLOCS_MAX):
        if (bloc := _bloc_mal_place(rangees)) is None:
            break
        place, debut, fin = bloc
        rangees[place:fin] = rangees[debut:fin] + rangees[place:debut]
    return None if rangees == list(lignes) else rangees


def _bloc_mal_place(lignes: list[Ligne]) -> Optional[tuple[int, int, int]]:
    """(sa vraie place, son début, sa fin exclue) : le premier bloc écrit après des lignes qui sont dessous."""
    for debut in range(2, len(lignes)):
        tete = lignes[debut]
        if tete.haut <= lignes[debut - 1].haut:
            continue
        place = next((k for k in range(debut) if lignes[k].bas < tete.haut - _JEU), debut)
        dessous = lignes[place:debut]
        if not 0 < place < debut:
            continue
        plafond, plancher = min(x.bas for x in lignes[:place]) + _JEU, max(x.haut for x in dessous) - _JEU
        fin = next((k for k in range(debut, len(lignes)) if lignes[k].haut > plafond or lignes[k].bas < plancher), len(lignes))
        if fin == debut or 2 * (fin - debut) > len(lignes):              # la plus grande part de la page est à sa place
            continue
        gauche, droite = min(x.gauche for x in lignes[debut:fin]), max(x.droite for x in lignes[debut:fin])
        if any(x.droite < gauche or x.gauche > droite for x in (lignes[place - 1], lignes[place])):
            continue
        # Une adresse à droite du titre, dont les dernières lignes le longent : la suite est juste dessous, on ne la coupe pas en deux.
        bas = min(x.bas for x in lignes[debut:fin])
        if fin < len(lignes) and lignes[fin].haut <= bas + _JEU and not any(x.bas >= lignes[fin].haut - _JEU for x in dessous):
            continue
        return place, debut, fin
    return None
