"""Le planning de l'acheteur laissé dans son tableur (.xlsx, .xlsm) : les mêmes cases coloriées que dans le PDF qui en sort. Chaque cellule est
posée ici sur une page imaginaire, dix points de côté, que `planning_dessine.lire` relit.

Lancé dans le processus qui lit les pièces : ni base, ni modèles."""
import logging
from datetime import date
from itertools import groupby
from typing import Optional

from services.garde_archives import controler_tableur
from services.journaux import fichier_sans_nom, motif
from services.lecture_xlsx import ouvrir_xlsx
from services.pdf_lecture import Case, Dessin, Mot
from services.planning_dessine import MOIS, lire

logger = logging.getLogger(__name__)

_ONGLETS_MAX, _LIGNES_MAX, _COLONNES_MAX = 5, 300, 200
_COTE = 10.0
_PART_DES_NOMS = 0.6            # une colonne qui n'écrit que sur quelques lignes range les autres : « Lot 1 VRD », une cellule fusionnée


def lire_fichier(chemin: str) -> Optional[dict]:
    """`planning_dessine.lire` sur le seul onglet visible où une grille se lit."""
    try:
        controler_tableur(chemin)                       # bombe de décompression : jamais ouverte
        classeur = ouvrir_xlsx(chemin, data_only=True)
        try:
            lues = [lue for feuille in classeur.worksheets[:_ONGLETS_MAX] if feuille.sheet_state == "visible" and (lue := lire(_dessin(feuille)))]
        finally:
            classeur.close()
    except Exception as e:
        logger.warning("Planning d'un tableur non lu (%s) : %s", fichier_sans_nom(chemin), motif(e))
        return None
    return lues[0] if len(lues) == 1 else None


def _dessin(feuille) -> Dessin:
    mots, cases, ecrites = [], [], {}
    for y, ligne in enumerate(feuille.iter_rows(max_row=_LIGNES_MAX, max_col=_COLONNES_MAX)):
        for x, cellule in enumerate(ligne):
            place = (x * _COTE, y * _COTE, (x + 1) * _COTE, (y + 1) * _COTE)
            if texte := _texte(cellule.value):
                mots.append(Mot(*place, texte))
                if any(c.isalpha() for c in texte):
                    ecrites.setdefault(x, []).append(y)
            if couleur := _couleur(getattr(cellule, "fill", None)):         # une cellule jamais touchée n'a pas de fond
                if cases and cases[-1].couleur == couleur and cases[-1].haut == place[1] and cases[-1].droite == place[0]:
                    cases[-1] = cases[-1]._replace(droite=place[2])
                else:
                    cases.append(Case(*place, couleur))
    return Dessin(mots, cases, _bordures(ecrites))


def _texte(valeur) -> str:
    """« mars-27 » pour une date : c'est ce que montre une cellule de mois."""
    return f"{MOIS[valeur.month - 1]}-{valeur.year % 100:02}" if isinstance(valeur, date) else " ".join(str("" if valeur is None else valeur).split())


def _couleur(fond) -> tuple:
    """Une couleur sans la traduire en rouge, vert et bleu : seul compte que ce soit la même. () pour une case blanche ou sans fond."""
    if fond is None or fond.fill_type is None:
        return ()
    encre = fond.fgColor
    lue = (encre.type, str(encre.value)[-6:].upper() if encre.type == "rgb" else encre.value, round(encre.tint or 0, 2))
    return () if lue in (("rgb", "FFFFFF", 0), ("theme", 0, 0), ("indexed", 9, 0), ("indexed", 64, 0)) else lue


def _bordures(ecrites: dict[int, list[int]]) -> list[Case]:
    """Celles que l'œil met entre les cellules : une par ligne, sauf dans la colonne qui range les tâches, dont chaque case va jusqu'à la
    suivante et qu'un trait sépare de leurs noms."""
    if not ecrites:
        return []
    bas, noms = max(y for ys in ecrites.values() for y in ys) + 1, max(len(ys) for ys in ecrites.values())
    rangent = {x for x, ys in ecrites.items() if len(ys) < _PART_DES_NOMS * noms}
    traits = []
    for range_, colonnes in groupby(range(_COLONNES_MAX), key=lambda x: x if x in rangent else -1):
        premiere, *autres = colonnes
        gauche, droite = premiere * _COTE, ([premiere, *autres][-1] + 1) * _COTE
        traits += [Case(gauche, y * _COTE, droite, y * _COTE) for y in ([*ecrites[range_], bas] if range_ >= 0 else range(bas + 1))]
        if range_ >= 0:
            traits.append(Case(droite, 0, droite, bas * _COTE))
    return traits
