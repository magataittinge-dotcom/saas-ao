"""Le planning de l'acheteur dessiné dans un tableur, enregistré en PDF ou non (`services/planning_tableur.py`) : une colonne par semaine,
des cases coloriées, aucune date écrite.

Le texte n'en rend que des étiquettes ; les cases, elles, sont des rectangles posés sur les colonnes. Seule une grille sans équivoque se lit :
des semaines numérotées à la suite, des barres dont les deux bouts tombent sur des colonnes, un nom devant chacune. Au moindre doute, rien :
l'écran dit d'ouvrir la pièce.

Lancé dans le processus qui lit les pièces (`extraction_processus.lire_hors_api`) : ni base, ni modèles."""
import re
from collections import Counter
from datetime import date, timedelta
from statistics import median
from typing import NamedTuple, Optional

from services.lots_cites import lots_cites
from services.pdf_lecture import Case, Dessin, Mot, dessins
from services.sans_accents import sans_accents

_PAGES_MAX = 10                  # au-delà, ce n'est plus un planning d'une page ou deux
_SEMAINES_MIN = 6                # numéros qui se suivent, en tête des colonnes
_MOTS_MAX, _CASES_MAX, _TRAITS_MAX = 3_000, 3_000, 5_000
_TRAIT = 2.5                     # points : plus fin, c'est une bordure
_LIGNES_DE_BANDE = 4             # une couleur sur autant de lignes, aux mêmes colonnes : des congés, une réception
_PART_LUE = 0.5                  # des lignes nommées qui portent une barre ; en dessous, le dessin est fait autrement

_NUMERO = re.compile(r"(s(?:em(?:aine|\.)?)? ?)?(\d{1,2})", re.I)
_SEMAINE = re.compile(r"sem(?:aines?|\.)?|sm", re.I)
_MOIS_DU_CHANTIER = re.compile(r"mois m?\d{1,2}", re.I)
MOIS = ("janv", "fevr", "mars", "avr", "mai", "juin", "juil", "aout", "sept", "oct", "nov", "dec")
_MOIS_DATE = re.compile(rf"({'|'.join(MOIS)})[a-z]*\.?[ /-]?(?:20)?(\d{{2}})")


class _Frise(NamedTuple):
    numeros: list[int]
    bords: list[float]           # une colonne de plus que de numéros
    haut: float
    bas: float
    pas: float


def lire_fichier(chemin: str) -> Optional[dict]:
    """`lire` sur la seule page du PDF où une grille se lit. Deux grilles : laquelle suivre ne se devine pas."""
    lues = [lue for dessin in dessins(chemin, _PAGES_MAX, _TRAIT) if (lue := lire(dessin))]
    return lues[0] if len(lues) == 1 else None


def lire(dessin: Dessin) -> Optional[dict]:
    """{"semaines": les numéros en tête des colonnes, "lundi": celui de la première quand les mois et l'année sont écrits, "taches":
    [{"nom", "groupe", "debut", "fin"}]}, début et fin comptés en colonnes depuis 0. None : rien de sûr."""
    if len(dessin.mots) > _MOTS_MAX or len(dessin.cases) > _CASES_MAX or len(dessin.traits) > _TRAITS_MAX or not (frise := _frise(dessin.mots)):
        return None
    a_gauche = [m for m in dessin.mots if m.droite <= frise.bords[0] + 2 and m.milieu > frise.bas]
    barres = _barres(dessin.cases, frise)
    lignes = _lignes(barres, dessin.traits, frise)
    fonds = {c.couleur for c in dessin.cases if c.haut >= frise.haut and c.gauche < frise.bords[0] - frise.pas / 2 and c.droite > frise.bords[1] - 1}
    portees = _par_ligne(barres, lignes, fonds)
    verticaux = [t for t in dessin.traits if t.droite - t.gauche < _TRAIT and t.droite < frise.bords[0] - 3]
    tenues = [(mot, _case(mot, dessin.traits)) for mot in a_gauche] if verticaux else []
    taches, nommees, titre = [], 0, ""
    for (haut, bas), siennes in zip(lignes, portees):
        milieu = (haut + bas) / 2
        coupure = max((t.gauche for t in verticaux if t.haut <= milieu <= t.bas), default=None)
        nom = _phrase(m for m in a_gauche if haut <= m.milieu <= bas and (coupure is None or m.gauche >= coupure - 1))
        if not any(c.isalpha() for c in nom):
            continue
        nommees += 1
        if siennes:
            groupe = _phrase(mot for mot, (dessus, dessous) in tenues if coupure is not None and mot.droite <= coupure + 1 and dessus <= milieu <= dessous)
            taches.append({"nom": nom, "groupe": groupe or titre,
                           "debut": min(a for a, _ in siennes), "fin": max(b for _, b in siennes) - 1})
        elif lots_cites(nom):
            titre = nom
    if not taches or len(taches) < _PART_LUE * nommees:
        return None
    return {"semaines": frise.numeros, "lundi": _lundi(dessin.mots, frise), "taches": taches}


def _phrase(mots) -> str:
    return " ".join(m.texte for rangee in _rangees(mots) for m in rangee)


def _rangees(mots) -> list[list[Mot]]:
    """Les mots de chaque ligne de texte, de gauche à droite."""
    rangees: list[list[Mot]] = []
    for mot in sorted(mots, key=lambda m: m.milieu):
        if rangees and mot.milieu - rangees[-1][0].milieu < 0.3 * (mot.bas - mot.haut):
            rangees[-1].append(mot)
        else:
            rangees.append([mot])
    return [sorted(rangee) for rangee in rangees]


def _frise(mots: list[Mot]) -> Optional[_Frise]:
    """La plus longue suite de semaines sur une ligne : « S5 S6 S7 », ou « 1 2 3 » quand le mot « semaine » est à côté ou que « Mois 1 » est
    au-dessus. Des jours ou des mois numérotés n'en sont pas."""
    suites: list[list[tuple[int, Mot, bool]]] = []
    for rangee in _rangees(mots):
        for mot in rangee:
            if not (lu := _NUMERO.fullmatch(mot.texte)):
                suites.append([])
                continue
            numero = int(lu[2])
            if not suites or not suites[-1] or numero != suites[-1][-1][0] % (53 if suites[-1][-1][0] == 53 else 52) + 1 and numero != suites[-1][-1][0] + 1 or suites[-1][-1][1].milieu < mot.haut:
                suites.append([])
            suites[-1].append((numero, mot, bool(lu[1])))
    suite = max(suites, key=len, default=[])
    if len(suite) < _SEMAINES_MIN:
        return None
    centres, haut, bas = [m.centre for _, m, _ in suite], min(m.haut for _, m, _ in suite), max(m.bas for _, m, _ in suite)
    pas = [b - a for a, b in zip(centres, centres[1:])]
    if max(pas) > 1.7 * min(pas):
        return None
    if not all(nomme for *_, nomme in suite):
        lettre = bas - haut
        entete = [m for m in mots if haut - 3 * lettre <= m.milieu <= bas + lettre]
        if not any(_SEMAINE.fullmatch(m.texte) for m in entete) and len(_MOIS_DU_CHANTIER.findall(_phrase(entete))) < 2:
            return None
    bords = [centres[0] - pas[0] / 2, *((a + b) / 2 for a, b in zip(centres, centres[1:])), centres[-1] + pas[-1] / 2]
    return _Frise([n for n, *_ in suite], bords, haut, bas, median(pas))


def _lundi(mots: list[Mot], frise: _Frise) -> Optional[str]:
    """Le lundi de la première colonne, quand les mois écrits au-dessus (« févr-27 ») tombent tous sur les semaines du calendrier de ce mois."""
    lettre, vus = frise.bas - frise.haut, []
    for rangee in _rangees(m for m in mots if frise.haut - 4 * lettre <= m.milieu < frise.haut and frise.bords[0] <= m.centre <= frise.bords[-1]):
        for k, mot in enumerate(rangee):
            for bout in (mot, *([mot._replace(droite=rangee[k + 1].droite, texte=f"{mot.texte} {rangee[k + 1].texte}")] if k + 1 < len(rangee) else [])):
                if lu := _MOIS_DATE.fullmatch(sans_accents(bout.texte.lower())):
                    vus.append((MOIS.index(lu[1]) + 1, 2000 + int(lu[2]), sum(b <= bout.centre for b in frise.bords) - 1))
    lundis = set()
    for mois, annee, colonne in vus:
        try:
            jeudi = date.fromisocalendar(annee, frise.numeros[min(colonne, len(frise.numeros) - 1)], 4)
        except ValueError:
            return None
        if mois not in ((jeudi - timedelta(days=3)).month, (jeudi + timedelta(days=3)).month):
            return None
        lundis.add(jeudi - timedelta(days=3, weeks=min(colonne, len(frise.numeros) - 1)))
    return lundis.pop().isoformat() if len(vus) > 1 and len(lundis) == 1 else None


def _barres(cases: list[Case], frise: _Frise) -> list[tuple[Case, int, int]]:
    """Les cases coloriées dont les deux bouts tombent sur des colonnes : (case, colonne de début, colonne de fin exclue)."""
    def colonne(x: float) -> Optional[int]:
        k = min(range(len(frise.bords)), key=lambda i: abs(frise.bords[i] - x))
        return k if abs(frise.bords[k] - x) <= 0.4 * frise.pas else None

    lues = []
    for case in cases:
        if case.haut < frise.bas - _TRAIT:
            continue
        debut, fin = colonne(case.gauche), colonne(case.droite)
        if debut is not None and fin is not None and debut < fin:
            lues.append((case, debut, fin))
    return lues


def _lignes(barres, traits: list[Case], frise: _Frise) -> list[tuple[float, float]]:
    """Le haut et le bas de chaque ligne du tableau : ses bordures devant la grille, et les bords des cases coloriées."""
    x = frise.bords[0] - 4
    hauteurs = sorted([*(y for case, *_ in barres for y in (case.haut, case.bas)),
                       *(t.haut for t in traits if t.bas - t.haut < _TRAIT and t.gauche <= x <= t.droite and t.haut > frise.bas - 2)])
    bornes: list[float] = []
    for y in hauteurs:
        if not bornes or y - bornes[-1] > _TRAIT:
            bornes.append(y)
    return list(zip(bornes, bornes[1:]))


def _par_ligne(barres, lignes: list[tuple[float, float]], fonds: set) -> list[list[tuple[int, int]]]:
    """Les barres de chaque ligne, sans le fond des lignes ni les bandes verticales (congés, réception)."""
    portees: list[list[tuple[int, int, tuple]]] = [[] for _ in lignes]
    for case, debut, fin in barres:
        siennes = [k for k, (haut, bas) in enumerate(lignes) if case.haut <= (haut + bas) / 2 <= case.bas]
        if len(siennes) < _LIGNES_DE_BANDE:
            for k in siennes:
                portees[k].append((debut, fin, case.couleur))
    bandes = {b for b, n in Counter(b for siennes in portees for b in set(siennes)).items() if n >= max(_LIGNES_DE_BANDE, 0.6 * len(lignes))}
    # Une ligne sur deux est grisée jusqu'à sa barre : le gris part du bord de la grille et s'arrête où elle commence.
    grises = Counter(couleur for siennes in portees for debut, fin, couleur in siennes
                     if debut == 0 and any(d == fin and c != couleur for d, _, c in siennes))
    fonds = fonds | {couleur for couleur, n in grises.items() if n > 2}
    return [[(debut, fin) for debut, fin, couleur in siennes if couleur not in fonds and (debut, fin, couleur) not in bandes] for siennes in portees]


def _case(mot: Mot, traits: list[Case]) -> tuple[float, float]:
    """Le haut et le bas de la cellule où ce mot est écrit : « Lot 1 VRD », fusionnée devant ses tâches, est à toutes. Sans bordure des deux
    côtés, (0, 0) : elle n'est à aucune."""
    bordures = [t.haut for t in traits if t.bas - t.haut < _TRAIT and t.gauche <= mot.centre <= t.droite]
    haut, bas = max((y for y in bordures if y <= mot.milieu), default=None), min((y for y in bordures if y > mot.milieu), default=None)
    return (0, 0) if haut is None or bas is None else (haut, bas)
