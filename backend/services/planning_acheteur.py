"""Le planning que l'acheteur joint au dossier, lu sans l'IA : quand les travaux du lot commencent et finissent.

Exporté d'un logiciel, il écrit ses tâches et leurs dates. Dessiné ou scanné, il n'en rend que des étiquettes : l'entreprise qui saisit son
délai doit savoir que Synorix n'y a rien lu, et l'ouvrir."""
import re
from collections.abc import Collection, Iterator
from datetime import date, timedelta
from itertools import islice
from typing import NamedTuple, Optional

from models.project import TEXTE_PROVISOIRE
from services.corps_metier import nomme_un_ouvrage
from services.document_tagger import _normalize_lot_num, d_un_seul_lot, rattache_au_lot
from services.lots_cites import lots_cites
from services.sans_accents import sans_accents
from services.texte_libre import abreger
from services.visuels.limites import GANTT_DUREE_MAX, GANTT_MAX_PHASES

_MOIS = {debut: i for i, debut in enumerate(("jan", "fev", "mar", "avr", "mai", "juin", "jul", "aou", "sep", "oct", "nov", "dec"), 1)}
_MOIS["juil"] = 7
_JOUR = (r"(?:(20\d{2})-(\d{2})-(\d{2})(?:[ T]\d{2}:\d{2}(?::\d{2})?)?|"          # un tableur : « 2027-03-01 00:00:00 »
         r"(?:(?:lun|mar|mer|jeu|ven|sam|dim)[a-zé]{0,5}\.?\s+)?"
         r"(\d{1,2})(?:er)?(?:[/.-](\d{1,2})[/.-]|\s+(jan|f[ée]v|mar|avr|mai|juin|juil|jul|ao[uû]|sep|oct|nov|d[ée]c)[a-zé]{0,7}\.?\s+)(20\d{2}|\d{2})(?!\d))")
# Deux cases qui se touchent : « Mar 23/03/27Mar 30/03/27 ».
_DEBUT_FIN = re.compile(rf"(?<![\d/.-]){_JOUR}(?:\s+(?:au\s+|-\s*)?|\s*-\s*|(?=(?:lun|mar|mer|jeu|ven|sam|dim)[a-zé.]*\s+\d)){_JOUR}", re.I)
_APRES = re.compile(r"\s*(?:\d+(?:[.,]\d+)?\s?(?:jours?|jrs?|j|semaines?|sem\.?|s|mois|m)(?:\s?\?)?)?(?:\s+du)?$", re.I)         # la durée, « du »
# Devant le nom : l'en-tête du tableau, les tâches dont dépend la précédente (« 3FD+2 jours »), le numéro de la ligne (« 4 », « 1.2.3 »).
_DEVANT = re.compile(r"\s*(?:.*\bd[ée]but\s+fin\b(?:\s+pr[ée]d\w*)?\s+)?(?:\d{1,3}(?:\.\d{1,3}){0,4}(?:\s?(?:FD|DD|FF|DF)(?:\s?[+-]\s?\d{1,3}\s?(?:jours?|j|semaines?|sem))?)?[.;,]?\s+)*", re.I)
_NUMERO = re.compile(r"\s*\d{1,3}(?:\.\d{1,3}){0,4}[.;,]?\s+(?!(?:jours?|jrs?|j|semaines?|sem|s|mois|m)\b)[^\W\d]", re.I)    # « 6 Préparation de chantier »
_REPLI = 3                                        # lignes d'une case trop étroite pour son nom
_MOT = re.compile(r"[^\W\d_]{2,}")
# « Jan 27 Fév 27 Mar 27 » n'est pas une tâche.
_FRISE = re.compile(r"janv?(?:ier)?|f[ée]vr?(?:ier)?|mars?|avr(?:il)?|mai|juin?|jui?l(?:let)?|ao[uû]t?|sept?(?:embre)?|oct(?:obre)?|nov(?:embre)?|d[ée]c(?:embre)?", re.I)
# Ce qui vient avant le chantier : ses travaux ne commencent pas à l'étude de l'acheteur.
_AVANT_MARCHE = re.compile(r"\bconsultation(?! des (?:concession|riverain|usager))|\banalyse (?:des offres|et notif)|\bnotification d(?:u|es) march|\battribution"
                           r"|\b(?:remise|réception|ouverture) des offres|\bappel d.offres", re.I)
_SIENNES_MAX = 6                                  # lignes des ouvrages du lot dites à l'écran ; au-delà, c'est tout le chantier
_NOM_MAX = 400                                    # caractères, jusqu'aux dates
_LIGNES, _DUREE_MAX, _DATES_DE_SUITE = 1_000, 3_650, 2      # tâches lues dans une pièce ; jours entre le début et la fin d'une seule ; au-delà : une frise


class Tache(NamedTuple):
    nom: str
    debut: date
    fin: date
    texte: str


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
        nom, debut, fin = " ".join(devant[ligne:].split()), _date(*m.groups()[:7]), _date(*m.groups()[7:])
        if any(not _FRISE.fullmatch(mot) for mot in _MOT.findall(nom)) and debut and fin and len(suite) <= _DATES_DE_SUITE and 0 <= (fin - debut).days <= _DUREE_MAX:
            yield Tache(nom, debut, fin, " ".join(texte[place + ligne:m.end()].split()))


def _du_chantier(lues: list[Tache]) -> list[Tache]:
    """Sans les études, la consultation et l'analyse des offres, que l'acheteur met en tête de son planning : ses travaux commencent après."""
    marche = max((t.fin for t in lues if _AVANT_MARCHE.search(t.nom)), default=None)
    return [t for t in lues if marche is None or t.debut >= marche] or lues


def _du_lot(lues: list[Tache], lot: Optional[str], lots_du_rc: Collection[str]) -> list[Tache]:
    """Les lignes qui ne nomment que ce lot : une réception des lots 1 à 9 n'est pas ses travaux."""
    cible = _normalize_lot_num(lot) if lot and lot != "all" else ""
    return [t for t in lues if cible and (cites := lots_cites(t.nom)) and all(rattache_au_lot(n, cible, lots_du_rc) for n in cites)]


def _phases(lues: list[Tache], du_lot: list[Tache]) -> list[dict]:
    """Les travaux du lot en semaines, S1 étant la première : ses lignes, chacune remplacée par les tâches écrites sous elle et tenues dans
    ses dates. Le mémoire peut les reprendre dans son planning."""
    gardees: list[Tache] = []
    titre = None
    for t in lues:
        if t in du_lot:
            gardees.append(titre := t)
        elif lots_cites(t.nom):
            titre = None
        elif titre and titre.debut <= t.debut and t.fin <= titre.fin:
            if gardees[-1] is titre:
                gardees.pop()
            gardees.append(t)
    lundi = min(t.debut for t in gardees)
    lundi -= timedelta(days=lundi.weekday())
    phases = [{"nom": abreger(t.nom, 200), "debut_semaine": (t.debut - lundi).days // 7 + 1,
               "duree_semaines": (t.fin - lundi).days // 7 - (t.debut - lundi).days // 7 + 1} for t in gardees[:GANTT_MAX_PHASES]]
    return phases if all(p["debut_semaine"] + p["duree_semaines"] <= GANTT_DUREE_MAX for p in phases) else []


def _de_ses_ouvrages(lues: list[Tache], nom_du_lot: Optional[str]) -> list[dict]:
    """Quand aucune ligne ne nomme le lot : celles qui nomment un de ses ouvrages."""
    est_a_lui = nomme_un_ouvrage(nom_du_lot)
    siennes = [t for t in lues if est_a_lui(t.nom)]
    if len(siennes) > _SIENNES_MAX:
        return []
    return [{"nom": abreger(t.nom, 200), "debut": t.debut.isoformat(), "fin": t.fin.isoformat()} for t in siennes]


def pour_le_lot(plannings: Collection, lot: Optional[str], lots_du_rc: Collection[str] = (), nom_du_lot: Optional[str] = None) -> Optional[dict]:
    """Les dates du lot dans ces plannings (ceux qui le concernent), à défaut celles de tous les travaux, et les phases de ses travaux.
    `debut` est nul quand aucune ne s'y lit, et le résultat None sans planning lu."""
    muet = None
    for exact in (True, False):
        for piece in plannings:
            texte = piece.extracted_text
            if texte is None or texte.startswith(TEXTE_PROVISOIRE):
                continue
            lues = _du_chantier(list(taches(texte)))
            if retenues := _du_lot(lues, lot, lots_du_rc) if exact else lues:
                debut, fin = min(t.debut for t in retenues), max(t.fin for t in retenues)
                du_lot = exact or bool(lot) and d_un_seul_lot(piece.related_lots) and piece.related_lots != ["info"]
                return {"debut": debut.isoformat(), "fin": fin.isoformat(), "semaines": -(-((fin - debut).days + 1) // 7),
                        "du_lot": du_lot, "phases": _phases(lues, retenues) if du_lot else [],
                        "taches": [] if du_lot else _de_ses_ouvrages(lues, nom_du_lot),
                        "source": {"document": piece.file_name, "page": None, "excerpt": retenues[0].texte}}
            muet = muet or {"debut": None, "fin": None, "semaines": None, "du_lot": False, "phases": [], "taches": [],
                            "source": {"document": piece.file_name, "page": None, "excerpt": None}}
    return muet
