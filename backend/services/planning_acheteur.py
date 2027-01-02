"""Le planning que l'acheteur joint au dossier, lu sans l'IA : quand les travaux du lot commencent et finissent.

Exporté d'un logiciel, il écrit ses tâches et leurs dates. Dessiné dans un tableur, ce sont ses cases coloriées qui les disent
(`services/planning_dessine.py`). Dessiné autrement ou scanné, il n'en rend que des étiquettes : l'entreprise qui saisit son délai doit savoir
que Synorix n'y a rien lu, et l'ouvrir."""
import re
from collections import Counter
from collections.abc import Callable, Collection, Iterator, Mapping
from datetime import date, timedelta
from functools import lru_cache
from itertools import islice
from math import ceil
from typing import NamedTuple, Optional

from models.project import TEXTE_PROVISOIRE
from services import extraction_processus, planning_dessine, planning_tableur
from services.ancres_projet import chemin_pdf, chemin_tableur
from services.corps_metier import en_mots, methodes, nomme_un_ouvrage, un_de
from services.document_tagger import _normalize_lot_num, d_un_seul_lot, rattache_au_lot
from services.lots_cites import lots_cites
from services.pdfium_processus import TravailPdfiumEchoue
from services.sans_accents import sans_accents
from services.texte_libre import abreger
from services.visuels.limites import GANTT_DUREE_MAX, GANTT_MAX_PHASES

_MOIS = {debut: i for i, debut in enumerate(("jan", "fev", "mar", "avr", "mai", "juin", "jul", "aou", "sep", "oct", "nov", "dec"), 1)}
_MOIS["juil"] = 7
_JOUR = (r"(?:(20\d{2})-(\d{2})-(\d{2})(?:[ T]\d{2}:\d{2}(?::\d{2})?)?|"          # un tableur : « 2027-03-01 00:00:00 »
         r"(?:(?:lun|mar|mer|jeu|ven|sam|dim)[a-zé]{0,5}\.?\s+)?"
         r"(\d{1,2})(?:er)?(?:[/.-](\d{1,2})[/.-]|\s+(jan|f[ée]v|mar|avr|mai|juin|juil|jul|ao[uû]|sep|oct|nov|d[ée]c)[a-zé]{0,7}\.?\s+)(20\d{2}|\d{2})(?!\d))")
# Deux cases qui se touchent : « Mar 23/03/27Mar 30/03/27 ». « 8 mars 2027 ! 2 avril 2027 ! » : la colonne des dates fixées à la main.
_DEBUT_FIN = re.compile(rf"(?<![\d/.-]){_JOUR}(?:\s+(?:au\s+|[-!]\s*)?|\s*-\s*|(?=(?:lun|mar|mer|jeu|ven|sam|dim)[a-zé.]*\s+\d)){_JOUR}", re.I)
_APRES = re.compile(r"\s*(?:\d+(?:[.,]\d+)?\s?(?:jours?|jrs?|j|semaines?|sem\.?|s|mois|m)(?:\s?\?)?)?(?:\s+du)?$", re.I)         # la durée, « du »
# Devant le nom : l'en-tête du tableau, les tâches dont dépend la précédente (« 3FD+2 jours »), le numéro de la ligne (« 4 », « 1.2.3 »).
_DEVANT = re.compile(r"\s*(?:.*\bd[ée]but\s+fin\b(?:\s+pr[ée]d\w*)?\s+)?(?:\d{1,3}(?:\.\d{1,3}){0,4}(?:\s?(?:FD|DD|FF|DF)(?:\s?[+-]\s?\d{1,3}\s?(?:jours?|jrs?|j|semaines?|sem))?)?[.;,]?\s+)*", re.I)
_NUMERO = re.compile(r"\s*\d{1,3}(?:\.\d{1,3}){0,4}[.;,]?\s+(?!(?:jours?|jrs?|j|semaines?|sem|s|mois|m)\b)[^\W\d]", re.I)    # « 6 Préparation de chantier »
_REPLI = 3                                        # lignes d'une case trop étroite pour son nom
_MOT = re.compile(r"[^\W\d_]{2,}")
# « Jan 27 Fév 27 Mar 27 » n'est pas une tâche.
_FRISE = re.compile(r"janv?(?:ier)?|f[ée]vr?(?:ier)?|mars?|avr(?:il)?|mai|juin?|jui?l(?:let)?|ao[uû]t?|sept?(?:embre)?|oct(?:obre)?|nov(?:embre)?|d[ée]c(?:embre)?", re.I)
# Ce qui vient avant le chantier : ses travaux ne commencent pas à l'étude de l'acheteur.
_AVANT_MARCHE = re.compile(r"\bconsultation(?! des (?:concession|riverain|usager))|\banalyse (?:des offres|et notif)|\bnotification d(?:u|es) march|\battribution"
                           r"|\b(?:remise|réception|ouverture) des offres|\bappel d.offres|^\W*notification\W*$", re.I)
_SIENNES_MAX = 6                                  # lignes des ouvrages du lot dites à l'écran ; au-delà, c'est tout le chantier
# Les étapes que chaque entreprise vit avec les autres, sans qu'une ligne nomme son lot.
_POUR_TOUS = un_de("preparation", "etude d execution", "approvisionnement", "installation de chantier", "essai", "mise en service", "opr",
                   "operation prealable", "reception", "levee de reserve", "levee des reserve", "leve de reserve", "leve des reserve")
_OU = re.compile(r"(?<=\d) ?/ ?(?=\d{1,2}\b)")
_LOTS_ENSEMBLE = 2                                # « Lot 09 / 10 » : l'ouvrage de deux corps d'état ; plus nombreux, c'est une étape du chantier
_NOM_MAX = 400                                    # caractères, jusqu'aux dates
_SANS_DATE = date(2001, 1, 1)                     # un lundi : les semaines d'un planning dessiné sans l'année se comptent à partir de lui
# « 05 PEINTURE : mise en peinture » : le lot en tête de chaque tâche, s'il revient d'une ligne à l'autre. Un numéro de ligne ne revient pas.
_SEMAINES_PAR_MOIS = 365.25 / 12 / 7

# « LOT 09 / 10 - Consignation » : dans le planning du lot, son numéro ne dit rien.
_LE_LOT = re.compile(r"^\W*lots?\s*(?:n\s?[°o]?\s?)?\d{1,2}[a-z]?(?:\s*(?:/|,|&|et|-)\s*\d{1,2}\b)*\s*[-–—:.]?\s*([^\W\d])(?=[^\W\d]{2})", re.I)
_LOT_EN_TETE = re.compile(r"0?(\d{1,2})[ .:-]+(?=[^\W\d]{2})")
# Les métiers qu'un planning écrit après le numéro, souvent abrégés (« 02 ELEC ») ; une « porte » ou un « plafond » est un ouvrage, à qui le pose.
_METIERS = ("maconnerie", "terrassement", "demolition", "desamiantage", "charpente", "couverture", "etancheite", "menuiserie", "serrurerie",
            "metallerie", "platrerie", "carrelage", "peinture", "plomberie", "chauffage", "ventilation", "electricite")
_LIGNES, _DUREE_MAX, _DATES_DE_SUITE = 1_000, 3_650, 2      # tâches lues dans une pièce ; jours entre le début et la fin d'une seule ; au-delà : une frise


class Tache(NamedTuple):
    nom: str
    debut: date
    fin: date
    texte: str
    titre: str = ""                               # « Lot 1 VRD », la case qui la range avec d'autres


class Lues(NamedTuple):
    """Les tâches d'un planning. `semaines` : ses numéros de semaine quand il n'écrit aucune date. `mois` : il compte les mois du chantier."""
    taches: list[Tache]
    semaines: Optional[list[int]] = None
    mois: bool = False


def _date(aaaa: Optional[str], mm: Optional[str], jj: Optional[str], jour: Optional[str], mois: Optional[str], nom: Optional[str],
          annee: Optional[str]) -> Optional[date]:
    try:
        if aaaa:
            return date(int(aaaa), int(mm), int(jj))
        return date(int(annee) % 100 + 2000, int(mois) if mois else _MOIS[sans_accents(nom.lower())], int(jour))
    except ValueError:
        return None


def _debut_du_nom(devant: str) -> int:
    """Où commence le nom écrit avant les dates : sa dernière ligne, ou celle qui porte le numéro de la tâche quand la case l'a replié."""
    debut = fin = max(devant.rfind("\n"), devant.rfind("\r")) + 1
    for _ in range(_REPLI):
        if _NUMERO.match(devant, debut):
            return debut
        if not debut:
            break
        debut = max(devant.rfind("\n", 0, debut - 1), devant.rfind("\r", 0, debut - 1)) + 1
    return fin


def taches(texte: str) -> Iterator[Tache]:
    """Chaque ligne « nom, durée, début, fin » du tableau, dans son ordre. Des dates qui se suivent sans rien entre elles sont la frise du haut."""
    suites: list[list[re.Match]] = []
    for m in islice(_DEBUT_FIN.finditer(texte), _LIGNES):
        if suites and not texte[suites[-1][-1].end():m.start()].strip():
            suites[-1].append(m)
        else:
            suites.append([m])
    fin_precedente = 0
    for suite in suites:
        m, place = suite[0], max(fin_precedente, suite[0].start() - _NOM_MAX)
        fin_precedente = suite[-1].end()
        devant = texte[place:m.start()].rstrip()
        devant = devant[:_APRES.search(devant, max(0, len(devant) - 24)).start()]
        ligne = _DEVANT.match(devant + " ", _debut_du_nom(devant)).end()
        nom, debut, fin = " ".join(devant[ligne:].replace("_", " ").split()), _date(*m.groups()[:7]), _date(*m.groups()[7:])
        if any(not _FRISE.fullmatch(mot) for mot in _MOT.findall(nom)) and debut and fin and len(suite) <= _DATES_DE_SUITE and 0 <= (fin - debut).days <= _DUREE_MAX:
            yield Tache(nom, debut, fin, " ".join(texte[place + ligne:m.end()].split()))


@lru_cache(maxsize=128)
def _grille(chemin: str) -> Optional[dict]:
    return extraction_processus.lire_hors_api((planning_dessine if chemin.lower().endswith(".pdf") else planning_tableur).lire_fichier, chemin)


def cases_coloriees(piece) -> Optional[dict]:
    """La grille d'un planning déposé, lue une seule fois : un fichier ne change jamais sous son nom. None : rien de sûr, ou pas lue à temps."""
    try:
        return _grille(str(chemin)) if (chemin := chemin_pdf(piece) or chemin_tableur(piece)) else None
    except TravailPdfiumEchoue:
        return None


def _mois_dits(debut: float, fin: float) -> str:
    """« M2 à M3 (1,5 mois) » pour une barre qui part au début du mois 2 et s'arrête au milieu du mois 3."""
    premier, dernier = int(debut), ceil(fin) - 1
    return f"M{premier}{f' à M{dernier}' if dernier > premier else ''} ({f'{fin - debut:g}'.replace('.', ',')} mois)"


def texte_dessine(piece) -> Optional[str]:
    """Pour la rédaction : les tâches d'un planning dessiné et leurs semaines, ou leurs jours. None s'il écrit ses dates lui-même, ou si rien ne
    s'y lit."""
    if piece.type != "planning" or next(taches(piece.extracted_text or ""), None) or not (grille := cases_coloriees(piece)):
        return None
    if jours := grille.get("jours"):
        return "\n".join(("Relevé sur les cases coloriées de son tableau, une colonne par jour :", *(
            f"- {t['groupe'] + ', ' if t['groupe'] else ''}{t['nom']} : du {date.fromisoformat(jours[t['debut']]):%d/%m/%Y} "
            f"au {date.fromisoformat(jours[t['fin']]):%d/%m/%Y}" for t in grille["taches"])))
    if debuts := grille.get("mois"):
        return "\n".join(("Relevé sur les cases coloriées de son tableau, en mois du chantier numérotés par l'acheteur, sans date :", *(
            f"- {t['groupe'] + ', ' if t['groupe'] else ''}{t['nom']} : {_mois_dits(debuts[t['debut']], debuts[t['fin'] + 1])}" for t in grille["taches"])))
    numeros = grille["semaines"]
    repere = f"S{numeros[0]} commence le lundi {date.fromisoformat(grille['lundi']):%d/%m/%Y}" if grille["lundi"] else "numérotées par l'acheteur, sans date"
    return "\n".join((f"Relevé sur les cases coloriées de son tableau, en semaines ({repere}) :", *(
        f"- {t['groupe'] + ', ' if t['groupe'] else ''}{t['nom']} : S{numeros[t['debut']]}{f' à S{numeros[t['fin']]}' if t['fin'] > t['debut'] else ''}"
        for t in grille["taches"])))


def _lot_du_metier(nom: str, lots_du_rc: Collection[str]) -> Optional[str]:
    """« 03 ELEC : prises » quand l'électricité est le lot 2 : le numéro est une faute de frappe, le métier non. None si aucun lot, ou plus
    d'un, ne se nomme ainsi."""
    premier = en_mots(nom).partition(" ")[0].rstrip("s")
    metier = next((m for m in _METIERS if len(premier) >= 4 and m.startswith(premier)), None)
    if not metier or not isinstance(lots_du_rc, Mapping):
        return None
    siens = [lot for lot, intitule in lots_du_rc.items() if any(mot.rstrip("s") == metier for mot in en_mots(intitule).split())]
    return _normalize_lot_num(siens[0]) if len(siens) == 1 else None


def _sous_leur_ouvrage(lues: list[Tache]) -> list[Tache]:
    """« Quincaillerie » deux fois au même lot : chacune prend le nom de l'ouvrage (« PORTE C1 »), la ligne sans numéro qui la contient."""
    fois = Counter((t.titre, t.nom) for t in lues if t.titre)
    ouvrage, nommees = None, []
    for t in lues:
        if not t.titre:
            ouvrage = t
        elif ouvrage and fois[t.titre, t.nom] > 1 and ouvrage.debut <= t.debut and t.fin <= ouvrage.fin:
            t = t._replace(nom=f"{t.nom} ({ouvrage.nom})")
        nommees.append(t)
    return nommees


def _des_cases(grille: dict, lots_du_rc: Collection[str]) -> Lues:
    """Les tâches d'une grille coloriée, du lundi au vendredi de leurs semaines ; aux jours mêmes quand elle a une colonne par jour."""
    if jours := grille.get("jours"):
        return Lues([Tache(t["nom"], date.fromisoformat(jours[t["debut"]]), date.fromisoformat(jours[t["fin"]]), t["nom"], t["groupe"])
                     for t in grille["taches"]])
    if debuts := grille.get("mois"):
        semaine = [_SANS_DATE + timedelta(weeks=round(mois * _SEMAINES_PAR_MOIS)) for mois in debuts]
        return Lues([Tache(t["nom"], semaine[t["debut"]], semaine[t["fin"] + 1] - timedelta(days=3), t["nom"], t["groupe"]) for t in grille["taches"]],
                    mois=True)
    lundi, lues = date.fromisoformat(grille["lundi"]) if grille["lundi"] else _SANS_DATE, []
    en_tete = [_LOT_EN_TETE.match(t["nom"]) for t in grille["taches"]]
    fois = Counter(m[1] for m in en_tete if m)
    par_lot = sum(n > 1 for n in fois.values()) > 1 and fois.keys() <= {_normalize_lot_num(lot) for lot in lots_du_rc}
    for t, m in zip(grille["taches"], en_tete):
        nom, titre = t["nom"], t["groupe"]
        if m and par_lot:
            nom = nom[m.end():]
            titre = f"Lot {_lot_du_metier(nom, lots_du_rc) or m[1]}"
        lues.append(Tache(nom, lundi + timedelta(weeks=t["debut"]), lundi + timedelta(weeks=t["fin"], days=4), t["nom"], titre))
    return Lues(_sous_leur_ouvrage(lues) if par_lot else lues, None if grille["lundi"] else grille["semaines"])


def _mois(debut: date, fin: date) -> list[int]:
    """Du premier au dernier mois du chantier, d'après leurs semaines."""
    semaines = ((debut - _SANS_DATE).days / 7 + 0.5, ((fin - _SANS_DATE).days + 3) / 7 - 0.5)
    return [int(semaine / _SEMAINES_PAR_MOIS) for semaine in semaines]


def _lots(tache: Tache) -> list[str]:
    return next((lots for dit in (tache.nom, tache.titre) if (lots := lots_cites(_OU.sub(" et ", dit)))), [])


def _du_chantier(lues: list[Tache]) -> list[Tache]:
    """Sans les études, la consultation et l'analyse des offres, que l'acheteur met en tête de son planning : ses travaux commencent après."""
    marche = max((t.fin for t in lues if _AVANT_MARCHE.search(t.nom)), default=None)
    return [t for t in lues if marche is None or t.debut >= marche] or lues


def _du_lot(lues: list[Tache], lot: Optional[str], lots_du_rc: Collection[str]) -> list[Tache]:
    """Les lignes qui ne nomment que ce lot, et avec elles celles qu'il partage avec un autre (« Lot 09 / 10 - Neutralisation et consignation ») :
    une réception des lots 1 à 9 n'est pas ses travaux."""
    if not (cible := _normalize_lot_num(lot) if lot and lot != "all" else ""):
        return []
    a_lui = {i: [rattache_au_lot(n, cible, lots_du_rc) for n in cites] for i, t in enumerate(lues) if (cites := _lots(t))}
    seul = {i for i, dits in a_lui.items() if all(dits)}
    partagees = {i for i, dits in a_lui.items() if any(dits) and len(dits) == _LOTS_ENSEMBLE < len(lots_du_rc) and not _POUR_TOUS.search(en_mots(lues[i].nom))}
    return [lues[i] for i in sorted(seul | partagees)] if seul else []


def _phases(lues: list[Tache], du_lot: list[Tache]) -> list[dict]:
    """Les travaux du lot en semaines, S1 étant la première : ses lignes, chacune remplacée par les tâches écrites sous elle et tenues dans
    ses dates. Le mémoire peut les reprendre dans son planning."""
    gardees: list[Tache] = []
    titre, ranges = None, any(t.titre for t in lues)      # rangées sous leur lot : aucune n'est à deviner
    for t in lues:
        if t in du_lot:
            gardees.append(titre := t)
        elif _lots(t):
            titre = None
        elif titre and not ranges and titre.debut <= t.debut and t.fin <= titre.fin:
            if gardees[-1] is titre:
                gardees.pop()
            gardees.append(t)
    gardees.sort(key=lambda t: t.debut)              # un planning se lit dans l'ordre du chantier : les clôtures du mois 3 avant les voiries du mois 11
    lundi = gardees[0].debut - timedelta(days=gardees[0].debut.weekday())
    phases = [{"nom": abreger(_LE_LOT.sub(lambda m: m[1].upper(), t.nom), 200), "debut_semaine": (t.debut - lundi).days // 7 + 1,
               "duree_semaines": (t.fin - lundi).days // 7 - (t.debut - lundi).days // 7 + 1} for t in gardees[:GANTT_MAX_PHASES]]
    return phases if all(p["debut_semaine"] + p["duree_semaines"] <= GANTT_DUREE_MAX for p in phases) else []


def _de_ses_ouvrages(lues: list[Tache], nom_du_lot: Optional[str]) -> dict:
    """Quand aucune ligne ne nomme le lot : celles qui nomment un de ses ouvrages ; et les phases que le mémoire peut reprendre, ces lignes
    avec les étapes de tous (préparation, essais, réserves). Une étape dite d'un autre métier, « Approvisionnement peinture », n'y est pas."""
    est_a_lui = nomme_un_ouvrage(nom_du_lot)
    siennes = [t for t in lues if est_a_lui(t.nom)]
    if not siennes or len(siennes) > _SIENNES_MAX:
        return {"taches": []}
    de_tous = [t for t in lues if t not in siennes and _POUR_TOUS.search(en_mots(t.nom)) and not methodes(t.nom) and not _lots(t)]
    retenues = [t for t in lues if t in siennes or t in de_tous]
    return {"taches": [{"nom": abreger(t.nom, 200), "debut": t.debut.isoformat(), "fin": t.fin.isoformat()} for t in siennes],
            "phases": _phases(retenues, retenues) if len(de_tous) <= 2 * _SIENNES_MAX else []}


def pour_le_lot(plannings: Collection, lot: Optional[str], lots_du_rc: Collection[str] = (), nom_du_lot: Optional[str] = None,
                grille: Callable[[object], Optional[dict]] = lambda _piece: None, sans_lots: bool = False) -> Optional[dict]:
    """Les dates du lot dans ces plannings (ceux qui le concernent), à défaut celles de tous les travaux, et les phases qu'il peut reprendre.
    `lots_du_rc` : leurs numéros ou, mieux, {numéro: intitulé}.
    `grille` lit les cases coloriées de celui dont le texte ne dit aucune date ; sans l'année, `debut` et `fin` sont nuls et `numeros` dit de
    quelle semaine à quelle semaine, ou `mois` de quel mois du chantier à quel mois. `sans_lots` : le marché n'en a pas, ou un seul ; un planning qui n'en nomme aucun est celui de ses
    travaux. `semaines` est nul quand rien ne s'y lit, et le résultat None sans planning lu."""
    lus: list[tuple[object, Lues]] = []
    for piece in plannings:
        if piece.extracted_text is not None and not piece.extracted_text.startswith(TEXTE_PROVISOIRE):
            lues = Lues(list(taches(piece.extracted_text)))
            if not lues.taches and (cases := grille(piece)):
                lues = _des_cases(cases, lots_du_rc)
            lus.append((piece, lues._replace(taches=_du_chantier(lues.taches))))
    for exact in (True, False):
        for piece, (lues, numeros, par_mois) in lus:
            if retenues := _du_lot(lues, lot, lots_du_rc) if exact else lues:
                debut, fin = min(t.debut for t in retenues), max(t.fin for t in retenues)
                du_lot = (exact or sans_lots and not any(map(_lots, lues))
                          or bool(lot) and d_un_seul_lot(piece.related_lots) and piece.related_lots != ["info"])
                a_reprendre = {"phases": _phases(lues, retenues)} if du_lot else _de_ses_ouvrages(lues, nom_du_lot)
                if par_mois or numeros:
                    a_reprendre["taches"] = []                               # sans l'année, une ligne n'a pas de dates à dire
                return _dit(piece, retenues[0].texte, semaines=-(-((fin - debut).days + 1) // 7), du_lot=du_lot, **a_reprendre,
                            **({"mois": _mois(debut, fin)} if par_mois else
                               {"numeros": [numeros[(jour - _SANS_DATE).days // 7] for jour in (debut, fin)]} if numeros else
                               {"debut": debut.isoformat(), "fin": fin.isoformat()}))
    return _dit(lus[0][0], None) if lus else None


def _dit(piece, passage: Optional[str], **lu) -> dict:
    return {"debut": None, "fin": None, "numeros": None, "mois": None, "semaines": None, "du_lot": False, "phases": [], "taches": [], **lu,
            "source": {"document": piece.file_name, "page": None, "excerpt": passage}}
