"""Le planning de l'acheteur dessiné dans un tableur, enregistré en PDF ou non (`services/planning_tableur.py`) : une colonne par semaine,
par jour ou par mois du chantier (« M0 M1 M2 »), des cases coloriées, aucune date écrite.

Le texte n'en rend que des étiquettes ; les cases, elles, sont des rectangles posés sur les colonnes. Seule une grille sans équivoque se lit :
des semaines ou des mois numérotés à la suite, des barres dont les deux bouts tombent sur des colonnes, un nom devant chacune. Au moindre doute, rien :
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
_BORDURE_MIN = 30                # points : la bordure d'une ligne court sous toute la colonne des noms
_LIGNES_DE_BANDE = 4             # une couleur sur autant de lignes, aux mêmes colonnes : des congés, une réception
_PART_LUE = 0.5                  # des lignes nommées qui portent une barre ; en dessous, le dessin est fait autrement

_NUMERO = re.compile(r"(s(?:em(?:aine|\.)?)? ?)?(\d{1,2})", re.I)
_SEMAINE = re.compile(r"sem(?:aines?|\.)?|sm", re.I)
_MOIS_DU_CHANTIER = re.compile(r"mois m?\d{1,2}", re.I)
_MOIS_NUMEROTE = re.compile(r"(?:mois ?m?|m)(\d{1,2})", re.I)
_PARTS_DE_MOIS = (1, 2, 4)       # une case par mois, par quinzaine ou par semaine
_POSEES = 0.9                    # des cases coloriées dont les deux bouts tombent sur ces parts
# « TCE », « Travaux communs », sous les lignes du dernier lot : ce qui suit n'est pas à lui.
_A_TOUS = re.compile(r"\bt\.?c\.?e\b|\btous (?:les )?(?:lots|corps)|\bcommuns?\b", re.I)
MOIS = ("janv", "fevr", "mars", "avr", "mai", "juin", "juil", "aout", "sept", "oct", "nov", "dec")
_MOIS_DATE = re.compile(rf"({'|'.join(MOIS)})[a-z]*\.?[ /-]?(?:20)?(\d{{2}})")
# Une colonne par jour : « L M M J V » sous « Semaine 26 », au-dessus du quantième.
_JOURS = {"l": 0, "lu": 0, "lun": 0, "lundi": 0, "ma": 1, "mar": 1, "mardi": 1, "me": 2, "mer": 2, "mercredi": 2, "j": 3, "je": 3, "jeu": 3, "jeudi": 3,
          "v": 4, "ve": 4, "ven": 4, "vendredi": 4, "s": 5, "sa": 5, "sam": 5, "samedi": 5, "d": 6, "di": 6, "dim": 6, "dimanche": 6}
_JOURS_MIN = 15
_SEMAINE_NUMEROTEE = re.compile(r"(?:s|sm|sem(?:aine)?\.?)\s?(\d{1,2})(?!\d)")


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
    [{"nom", "groupe", "debut", "fin"}]}, début et fin comptés en colonnes depuis 0. Une colonne par jour : "jours" donne leurs dates. Par mois
    du chantier : "mois" dit où commence chaque colonne (2,5 : au milieu du mois 2), et la fin de la dernière. None : rien de sûr."""
    if len(dessin.mots) > _MOTS_MAX or len(dessin.cases) > _CASES_MAX or len(dessin.traits) > _TRAITS_MAX:
        return None
    if par_jour := _frise_de_jours(dessin.mots):
        return _lire_les_jours(dessin, *par_jour)
    frise = _frise(dessin.mots)
    par_mois = None if frise else _frise_de_mois(dessin)
    if not (frise := frise or par_mois and par_mois[0]):
        return None
    a_gauche = [m for m in dessin.mots if m.droite <= frise.bords[0] + 2 and m.milieu > frise.bas]
    barres = _barres(dessin.cases, frise)
    lignes = _lignes(barres, dessin.traits, frise)
    fonds = {c.couleur for c in dessin.cases if c.haut >= frise.haut and c.gauche < frise.bords[0] - frise.pas / 2 and c.droite > frise.bords[1] - 1}
    portees = _par_ligne(barres, lignes, fonds)
    verticaux = [t for t in dessin.traits if t.droite - t.gauche < _TRAIT and t.droite < frise.bords[0] - 3]
    tenues = [(mot, _case(mot, dessin.traits)) for mot in a_gauche] if verticaux else []
    deux_colonnes = any(m.droite <= t.droite for t in verticaux for m in a_gauche)
    fusionnees = {} if deux_colonnes else _noms_a_droite(dessin, a_gauche, lignes, portees, frise)
    taches, nommees, titre = [], 0, ""
    for (haut, bas), siennes in zip(lignes, portees):
        milieu = (haut + bas) / 2
        if (haut, bas) in fusionnees:
            nommees += 1
            nom, groupe = fusionnees[haut, bas]
            taches += [{"nom": nom, "groupe": groupe, "debut": debut, "fin": fin - 1} for debut, fin in _venues(siennes, par_mois)]
            continue
        coupure = max((t.gauche for t in verticaux if t.haut <= haut + _TRAIT and t.bas >= bas - _TRAIT), default=None)
        nom = _phrase(m for m in a_gauche if haut <= m.milieu <= bas and (coupure is None or m.gauche >= coupure - 1))
        if not any(c.isalpha() for c in nom):
            continue
        nommees += 1
        if siennes:
            groupe = _phrase(mot for mot, (dessus, dessous) in tenues if coupure is not None and mot.droite <= coupure + 1 and dessus <= milieu <= dessous)
            taches += [{"nom": nom, "groupe": groupe or titre, "debut": debut, "fin": fin - 1} for debut, fin in _venues(siennes, par_mois)]
        elif lots_cites(nom):
            titre = nom
        elif _A_TOUS.search(nom):
            titre = ""
    if not taches or len(taches) < _PART_LUE * nommees:
        return None
    if par_mois:
        return {"mois": par_mois[1], "taches": taches}
    return {"semaines": frise.numeros, "lundi": _lundi(dessin.mots, frise), "taches": taches}


def _noms_a_droite(dessin: Dessin, a_gauche: list[Mot], lignes: list[tuple[float, float]], portees, frise: _Frise) -> dict[tuple, tuple[str, str]]:
    """{ligne: (sa tâche, son lot)} quand la cellule du lot, « Lot n°06 : Menuiseries intérieures », est fusionnée devant plusieurs lignes et
    que chaque tâche est écrite à droite de sa barre : « Plinthes - Portes int. ». Sans nom à droite, la tâche porte celui du lot."""
    bordures = _bordures(dessin.traits, frise)
    par_cellule: dict[tuple[float, float], list[int]] = {}
    for k, (haut, bas) in enumerate(lignes):
        dessus, dessous = max((y for y in bordures if y <= haut + _TRAIT), default=None), min((y for y in bordures if y >= bas - _TRAIT), default=None)
        if portees[k] and dessus is not None and dessous is not None:
            par_cellule.setdefault((dessus, dessous), []).append(k)
    lus = {}
    for (dessus, dessous), rangs in par_cellule.items():
        siens = [m for m in a_gauche if dessus <= m.milieu <= dessous]
        nom = _phrase(siens)
        if len(rangs) < 2 or not any(c.isalpha() for c in nom):
            continue
        a_droite = [_suite_de_la_barre(dessin.mots, lignes[k], frise.bords[max(fin for _, fin in portees[k])]) for k in rangs]
        nommees = all(any(lignes[k][0] <= m.milieu <= lignes[k][1] for m in siens) for k in rangs)
        if nommees and not (all(a_droite) and len(lots_cites(nom)) == 1):           # un nom par ligne, sauf « Lot 1 Gros / œuvre » écrit sur deux
            continue
        lus.update({lignes[k]: (tache or nom, nom) for k, tache in zip(rangs, a_droite)})
    return lus


def _suite_de_la_barre(mots: list[Mot], ligne: tuple[float, float], droite: float) -> str:
    """Ce qui est écrit juste après la barre, sur sa ligne ; vide si rien n'y est nommé."""
    suite: list[Mot] = []
    for mot in sorted(m for m in mots if ligne[0] <= m.milieu <= ligne[1] and m.gauche >= droite - _TRAIT):
        if mot.gauche - (suite[-1].droite if suite else droite) > 1.5 * (mot.bas - mot.haut):
            break
        suite.append(mot)
    return " ".join(m.texte for m in suite) if any(c.isalpha() for m in suite for c in m.texte) else ""


def _venues(barres: list[tuple[int, int]], par_mois) -> list[tuple[int, int]]:
    """D'un bout à l'autre des barres d'une ligne. Par mois, un mois vide ou plus les sépare : les clôtures en M3, les plantations en M13."""
    if not par_mois:
        return [(min(a for a, _ in barres), max(b for _, b in barres))]
    debuts, venues = par_mois[1], []
    for debut, fin in sorted(barres):
        if venues and debuts[debut] - debuts[venues[-1][1]] < 1:
            venues[-1] = (venues[-1][0], max(venues[-1][1], fin))
        else:
            venues.append((debut, fin))
    return venues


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


def _frise_de_mois(dessin: Dessin) -> Optional[tuple[_Frise, list[float]]]:
    """« M0 M1 M2 », « Mois 1 Mois 2 » : la plus longue suite sur une ligne, chaque mois coupé en autant de parts que ses cases coloriées en
    demandent. La frise, et où commence chaque colonne, en mois ; la fin de la dernière à la suite."""
    suites: list[list[tuple[int, Mot]]] = [[]]
    for rangee in _rangees(dessin.mots):
        suites.append([])
        for mot in rangee:
            if suites[-1] and suites[-1][-1][1].texte.lower() == "mois" and suites[-1][-1][0] < 0:
                mot = mot._replace(gauche=suites[-1].pop()[1].gauche, texte=f"mois {mot.texte}")
            if mot.texte.lower() == "mois":
                suites[-1].append((-1, mot))
            elif lu := _MOIS_NUMEROTE.fullmatch(mot.texte):
                if suites[-1] and int(lu[1]) != suites[-1][-1][0] + 1:
                    suites.append([])
                suites[-1].append((int(lu[1]), mot))
            else:
                suites.append([])
    suite = max(([(n, m) for n, m in s if n >= 0] for s in suites), key=len)
    if len(suite) < _SEMAINES_MIN:
        return None
    centres, haut, bas = [m.centre for _, m in suite], min(m.haut for _, m in suite), max(m.bas for _, m in suite)
    pas = [b - a for a, b in zip(centres, centres[1:])]
    if max(pas) > 1.7 * min(pas):
        return None
    bords = [centres[0] - pas[0] / 2, *((a + b) / 2 for a, b in zip(centres, centres[1:])), centres[-1] + pas[-1] / 2]
    dedans = [c for c in dessin.cases if c.haut >= bas - _TRAIT and c.gauche >= bords[0] - pas[0] / 2 and c.droite <= bords[-1] + pas[-1] / 2
              and c.droite - c.gauche > 0.6 * min(pas) / _PARTS_DE_MOIS[-1]]
    assez = _assez_haute(dedans)
    dedans = [c for c in dedans if c.bas - c.haut > assez]
    bouts = {x for c in dedans for x in (c.gauche, c.droite)}
    if bouts:                               # « M0 » n'a qu'une demi-colonne : ses bords sont ceux des cases, non le milieu des numéros
        bords = [proche if abs((proche := min(bouts, key=lambda x: abs(x - b))) - b) < 0.2 * median(pas) else b for b in bords]
    for parts in _PARTS_DE_MOIS:
        coupes = [a + (b - a) * k / parts for a, b in zip(bords, bords[1:]) for k in range(parts)]
        frise = _Frise([n for n, _ in suite for _ in range(parts)], [*coupes, bords[-1]], haut, bas, median(pas) / parts)
        # Des barres au jour près, tracées par un logiciel, tomberaient entre ces parts : arrondies, elles diraient autre chose que l'acheteur.
        posees = sum(all(min(abs(b - x) for b in frise.bords) < 0.2 * frise.pas for x in (c.gauche, c.droite)) for c in dedans)
        if dedans and posees >= _POSEES * len(dedans):
            return frise, [*(n + k / parts for n, _ in suite for k in range(parts)), suite[-1][0] + 1.0]
    return None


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


# ── Une colonne par jour ──────────────────────────────────────────────────────

def _frise_de_jours(mots: list[Mot]) -> Optional[tuple[_Frise, list[Optional[date]]]]:
    """Les colonnes d'un calendrier par jour et leurs dates : le numéro de semaine et l'année écrits en tête, que les quantièmes confirment.
    Une colonne vide entre deux mois en est une, sans date ; de même les jours d'une semaine mal numérotée."""
    suite: list[tuple[int, Mot]] = []
    for rangee in _rangees(mots):
        lue: list[tuple[int, Mot]] = []
        for mot in rangee:
            jour = (0 if not lue else {0: 1, 1: 2}.get(lue[-1][0])) if (dit := mot.texte.lower().rstrip(".")) == "m" else _JOURS.get(dit)
            if jour is not None and (lue or jour == 0):
                lue.append((jour, mot))
        if len(lue) > len(suite):
            suite = lue
    if len(suite) < _JOURS_MIN or (pas := median(b.centre - a.centre for (_, a), (_, b) in zip(suite, suite[1:]))) <= 0:
        return None
    haut, bas = min(m.haut for _, m in suite), max(m.bas for _, m in suite)
    lettre = bas - haut
    colonnes: list[tuple[float, Optional[int], int]] = []                       # (son centre, son jour, sa semaine : la énième écrite)
    semaine = -1
    for jour, mot in suite:
        if colonnes:
            colonnes += [(colonnes[-1][0] + pas * k, None, -1) for k in range(1, round((mot.centre - colonnes[-1][0]) / pas))][:_JOURS_MIN]
        semaine += jour == 0
        colonnes.append((mot.centre, jour, semaine))
    bords = [colonnes[0][0] - pas / 2, *((a[0] + b[0]) / 2 for a, b in zip(colonnes, colonnes[1:])), colonnes[-1][0] + pas / 2]
    entete = [m for m in mots if haut - 5 * lettre <= m.milieu < haut]
    annees = sorted({2000 + int(lu[2]) for rangee in _rangees(entete) for lu in re.finditer(rf"\b{_MOIS_DATE.pattern}\b", sans_accents(_phrase(rangee).lower()))})
    dessous = [m for m in mots if bas <= m.milieu <= bas + 1.5 * lettre and m.texte.isdecimal()]
    dates = _dates(colonnes, bords, entete, dessous, annees)
    if not dates:
        return None
    return _Frise([], bords, haut, max([bas, *(m.bas for m in dessous)]), pas), dates


def _dates(colonnes, bords: list[float], entete: list[Mot], dessous: list[Mot], annees: list[int]) -> Optional[list[Optional[date]]]:
    def rang(x: float) -> int:
        return sum(b <= x for b in bords) - 1

    numeros: dict[int, int] = {}
    for rangee in _rangees(entete):
        for k, mot in enumerate(rangee):
            suivant = rangee[k + 1] if k + 1 < len(rangee) else None
            for texte, centre in ((mot.texte, mot.centre), *([(f"{mot.texte} {suivant.texte}", (mot.gauche + suivant.droite) / 2)] if suivant else [])):
                if (lu := _SEMAINE_NUMEROTEE.fullmatch(sans_accents(texte.lower()))) and 0 <= (k_ := rang(centre)) < len(colonnes) and colonnes[k_][2] >= 0:
                    numeros.setdefault(colonnes[k_][2], int(lu[1]))
    quantiemes = {k: int(m.texte) for m in dessous if 0 <= (k := rang(m.centre)) < len(colonnes)}
    lundis: dict[int, tuple[date, bool]] = {}                                   # semaine écrite : (son lundi, confirmé par ses quantièmes)
    for semaine, numero in numeros.items():
        siens = [(jour, quantiemes[k]) for k, (_, jour, s) in enumerate(colonnes) if s == semaine and k in quantiemes]
        for annee in annees:
            try:
                lundi = date.fromisocalendar(annee, numero, 1)
            except ValueError:
                continue
            justes = sum((lundi + timedelta(days=jour)).day == ecrit for jour, ecrit in siens)
            if 2 * justes > len(siens) or not siens and semaine not in lundis:
                lundis[semaine] = (lundi, bool(siens))
    surs = {s: lundi for s, (lundi, confirme) in lundis.items() if confirme}
    dementies = sum(any(s == c[2] and k in quantiemes for k, c in enumerate(colonnes)) for s in numeros if s not in surs)
    if len(surs) < 3 or dementies > len(surs) / 5 or [surs[s] for s in sorted(surs)] != sorted(set(surs.values())):
        return None
    retenus = dict(surs)
    for s, (lundi, confirme) in lundis.items():                                 # sans quantième : entre ses voisines ou, au bord, à leur suite
        avant, apres = max((x for x in surs if x < s), default=None), min((x for x in surs if x > s), default=None)
        if not confirme and (surs[avant] < lundi < surs[apres] if avant is not None and apres is not None else
                             lundi == surs[bord := apres if avant is None else avant] + timedelta(weeks=s - bord)):
            retenus[s] = lundi
    return [retenus[s] + timedelta(days=jour) if s in retenus else None for _, jour, s in colonnes]


def _lire_les_jours(dessin: Dessin, frise: _Frise, dates: list[Optional[date]]) -> Optional[dict]:
    """Une tâche par ligne nommée. Sa barre a la couleur de son nom quand il est colorié ; sinon, une couleur qui n'est pas celle d'une
    bande (« pas d'intervention possible », une réception)."""
    a_gauche = [m for m in dessin.mots if m.droite <= frise.bords[0] + 2 and m.milieu > frise.bas]
    barres = _barres(dessin.cases, frise)
    lignes = _lignes(barres, dessin.traits, frise)
    par_ligne = [[(debut, fin, case.couleur) for case, debut, fin in barres if case.haut <= (haut + bas) / 2 <= case.bas] for haut, bas in lignes]
    fois = Counter((k, couleur) for siennes in par_ligne for debut, fin, couleur in siennes for k in range(debut, fin))
    bandes = {couleur for (_, couleur), n in fois.items() if n >= max(_LIGNES_DE_BANDE, 0.6 * len(lignes))}
    taches, nommees, titre = [], 0, ""
    for (haut, bas), siennes in zip(lignes, par_ligne):
        milieu = (haut + bas) / 2
        nom = _phrase(m for m in a_gauche if haut <= m.milieu <= bas)
        if not any(c.isalpha() for c in nom):
            continue
        nommees += 1
        sienne = {c.couleur for c in dessin.cases if c.droite <= frise.bords[0] + _TRAIT and c.haut <= milieu <= c.bas} & {c for *_, c in siennes}
        jours = [k for debut, fin, couleur in siennes if (couleur in sienne if sienne else couleur not in bandes) for k in range(debut, fin) if dates[k]]
        if jours:
            taches.append({"nom": nom, "groupe": "" if lots_cites(nom) else titre, "debut": min(jours), "fin": max(jours)})
        if lots_cites(nom):
            titre = nom
    if not taches or len(taches) < _PART_LUE * nommees:
        return None
    return {"semaines": [], "lundi": None, "jours": [d and d.isoformat() for d in dates], "taches": taches}


# ── Les barres ────────────────────────────────────────────────────────────────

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
    assez = _assez_haute(case for case, *_ in lues)
    return [lue for lue in lues if lue[0].bas - lue[0].haut > assez]


def _assez_haute(cases) -> float:
    """La moitié d'une case ordinaire : plus basse, c'est l'éclat d'un tampon ou d'un logo posé sur la grille."""
    return median([c.bas - c.haut for c in cases] or [0]) / 2


def _lignes(barres, traits: list[Case], frise: _Frise) -> list[tuple[float, float]]:
    """Le haut et le bas de chaque ligne du tableau : ses bordures devant la grille, et les bords des cases coloriées."""
    hauteurs = sorted([*(y for case, *_ in barres for y in (case.haut, case.bas)), *_bordures(traits, frise)])
    bornes: list[float] = []
    for y in hauteurs:
        if not bornes or y - bornes[-1] > _TRAIT:
            bornes.append(y)
    return list(zip(bornes, bornes[1:]))


def _bordures(traits: list[Case], frise: _Frise) -> list[float]:
    """La hauteur de chaque trait qui court sous la colonne des noms, devant la grille."""
    x = frise.bords[0] - 4
    return [t.haut for t in traits if t.bas - t.haut < _TRAIT and t.gauche <= x <= t.droite and t.droite - t.gauche > _BORDURE_MIN and t.haut > frise.bas - 2]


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
