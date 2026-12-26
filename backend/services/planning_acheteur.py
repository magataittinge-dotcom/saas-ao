"""Le planning que l'acheteur joint au dossier, lu sans l'IA : quand les travaux du lot commencent et finissent.

Exporté d'un logiciel, il écrit ses tâches et leurs dates. Dessiné ou scanné, il n'en rend que des étiquettes : l'entreprise qui saisit son
délai doit savoir que Synorix n'y a rien lu, et l'ouvrir."""
import re
from collections.abc import Collection, Iterator
from datetime import date, timedelta
from itertools import islice
from typing import NamedTuple, Optional

from models.project import TEXTE_PROVISOIRE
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
_DEBUT_FIN = re.compile(rf"(?<![\d/.-]){_JOUR}(?:\s+(?:au\s+|-\s*)?|\s*-\s*){_JOUR}", re.I)
_APRES = re.compile(r"\s*(?:\d+(?:[.,]\d+)?\s?(?:jours?|jrs?|j|semaines?|sem\.?|s|mois|m)(?:\s?\?)?)?(?:\s+du)?$", re.I)         # la durée, « du »
# Devant le nom : l'en-tête du tableau, les tâches dont dépend la précédente (« 3FD+2 jours »), le numéro de la ligne (« 4 », « 1.2.3 »).
_DEVANT = re.compile(r"\s*(?:.*\bd[ée]but\s+fin\b(?:\s+pr[ée]d\w*)?\s+)?(?:\d{1,3}(?:\.\d{1,3}){0,4}(?:\s?(?:FD|DD|FF|DF)(?:\s?[+-]\s?\d{1,3}\s?(?:jours?|j|semaines?|sem))?)?[.;,]?\s+)*", re.I)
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
        ligne = max(devant.rfind("\n"), devant.rfind("\r")) + 1
        ligne = _DEVANT.match(devant + " ", ligne).end()
        nom, debut, fin = " ".join(devant[ligne:].split()), _date(*m.groups()[:7]), _date(*m.groups()[7:])
        if nom and debut and fin and len(suite) <= _DATES_DE_SUITE and 0 <= (fin - debut).days <= _DUREE_MAX:
            yield Tache(nom, debut, fin, " ".join(texte[place + ligne:m.end()].split()))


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


def pour_le_lot(plannings: Collection, lot: Optional[str], lots_du_rc: Collection[str] = ()) -> Optional[dict]:
    """Les dates du lot dans ces plannings (ceux qui le concernent), à défaut celles de tous les travaux, et les phases de ses travaux.
    `debut` est nul quand aucune ne s'y lit, et le résultat None sans planning lu."""
    muet = None
    for exact in (True, False):
        for piece in plannings:
            texte = piece.extracted_text
            if texte is None or texte.startswith(TEXTE_PROVISOIRE):
                continue
            lues = list(taches(texte))
            if retenues := _du_lot(lues, lot, lots_du_rc) if exact else lues:
                debut, fin = min(t.debut for t in retenues), max(t.fin for t in retenues)
                du_lot = exact or bool(lot) and d_un_seul_lot(piece.related_lots) and piece.related_lots != ["info"]
                return {"debut": debut.isoformat(), "fin": fin.isoformat(), "semaines": -(-((fin - debut).days + 1) // 7),
                        "du_lot": du_lot, "phases": _phases(lues, retenues) if du_lot else [],
                        "source": {"document": piece.file_name, "page": None, "excerpt": retenues[0].texte}}
            muet = muet or {"debut": None, "fin": None, "semaines": None, "du_lot": False, "phases": [],
                            "source": {"document": piece.file_name, "page": None, "excerpt": None}}
    return muet
