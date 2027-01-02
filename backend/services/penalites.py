"""Les pénalités de retard d'exécution, lues dans le CCAP ou le règlement, et leur plafond.

Un CCAP en prévoit dix : pour un document remis en retard, une absence en réunion, une carte professionnelle oubliée. Une seule court chaque
jour où le chantier dépasse son délai, et c'est elle qui pèse : la première venue disait « 100 € par jour » là où le marché en prend un
millième. Quand aucune ne se dit du délai des travaux, rien n'est rendu."""
import re
from collections.abc import Collection
from typing import NamedTuple, Optional

from services.critical_fields import source_du_passage, textes_normalises
from services.sans_accents import sans_accents

_MONTANT = re.compile(r"(?<![\d/.,])(?:(?P<euros>\d[\d .\u00a0]{0,14}(?:,\d{1,2})?)\s?\)?\s?(?:€|euros?\b)(?P<ht>\s?(?:ht\b|h\.\s?t))?"
                      r"|1(?:,0{1,2})?\s?/\s?(?P<part>\d{1,3}(?:\.|\s{1,3})\d{3}(?!\d)|\d{3,6}(?!\d))|(?P<pour>\d(?:[.,]\d{1,3})?|\d\d(?=\s?%[^.;\d]{0,60}(?:/\s*|\bpar\s+)jour))\s?%)")
_FIN_DE_PHRASE = re.compile(r"(?<!\bart)(?<!\bc\.c\.a\.g)[.;](?=\s)|\n\s*\n")
_AVANT, _APRES = 420, 200                       # en signes : la phrase autour du montant
_TITRE = 2500                                   # et de là au titre d'un article ou d'un tableau de pénalités
_UN_TITRE = re.compile(r"^(?:article\s)?[\W\d]{0,20}penalites?\b[^\n.]{0,90}$", re.M)
_JOUR = re.compile(r"(?:\b(?:par|chaque|le)\s+|/\s*)jour\b|\bjours?\b[^.;\d]{0,20}\bde\s+(?:retard|depassement)\b|\bjournali|\bquotidien")
_PAR_FAIT = re.compile(r"\s*(?:ttc\s+)?(?:forfaitaires?\s+)?par\s+(?:constat|absence|infraction|manquement|personne|salarie|evenement|reunion|document|avis|oubli)\b")
_DE_LA_COMMANDE = re.compile(r"[^.;\d]{0,20}\bmontant\b[^.;\d]{0,20}\b(?:os|ordres? de service|commande|devis)\b")
_RETARD = re.compile(r"\b(?:retards?|delais?|depassement)\b")
_DES_TRAVAUX = re.compile(r"\bretards?\b[^.;]{0,30}\b(?:execution|achevement|livraison|travaux)\b|\bdelais?\s+(?:contractuels?|globa\w+|d.\s?execution)\b"
                          r"|\bdate\s+(?:limite\s+)?(?:d.achevement|de livraison)\b|\bdepassement\b[^.;]{0,25}\bdelais?\b|\bcalendrier detaille\b")
_D_AUTRE_CHOSE = re.compile(r"\b(?:documents?|plans?|doe|reunions?|absences?|cartes?|securite|proprete|nettoyage|repliement|paracheve\w+|attestations?"
                            r"|interpret\w+|dissimul\w+|information|infractions?|sous.?trait\w*|levee|insertion)\b|(?<!sous )\breserves\b")
_D_UNE_ETAPE = re.compile(r"\bpartie d.ouvrage|\btaches?\b|\bintermediaires?\b")
_MONTANTS_D_UNE_PHRASE = 4
_PLAFOND = re.compile(r"\b(?:plafon\w*|limite(?:e?s?)\s+a|exceder?|depasser)\b[^.;%]{0,80}?(\d{1,2}(?:[.,]\d{1,2})?)\s?%")
# « N'est pas plafonné et peut excéder 10 % », « ne sont pas plafonnées à 10 % » : le chiffre écrit est celui que le contrat écarte.
_ECARTE = re.compile(r"\b(?:pas|non|aucune?|sans|jamais)[\s-]+(?:(?:[dl]|une?|de|a|au|le|la|leur|objet|fait|soumis\w*|prevue?s?|montants?|total|autre)[\s']+){0,5}$"
                     r"|(?<!\bne )\bp(?:eut|euvent|ourra|ourront)\s+(?:\w+\s+)?$")
_NOMME_UN_PLAFOND = re.compile(r"\bplafon\w*|\blimite(?:e?s?)\s+a\s+\d|\b(?:exceder|depasser)\b(?=[^.;%]{0,60}\d\s?%)")
# « 100 € par jour de retard. Au-delà d'un délai de 14 jours, une pénalité majorée s'applique. La pénalité majorée est de 150,00 €. »
_MAJOREE = re.compile(r"\bau[-\s]+dela\s+d(?:e|u|.\s?un\s+delai\s+de)\s+(?P<jours>\d{1,3})\s*(?:e|eme|ieme)?\s+jours?\b[^;€%\d]{0,60}\bpenalite\s+"
                      r"(?:majoree\b[^;€%\d]{0,80}?\best\s+de|est\s+(?:de|portee\s+a))\s+(?P<euros>\d[\d .]{0,9}(?:,\d\d)?)\s?(?:€|euros?\b)")
_SUITE = 400
# « Jusqu'à 99 999,99 € = 200 € ⏎ 100 000 € à 299 999,99 € = 400 € ⏎ 1 000 000 € et plus = 1 000 € » : la pénalité d'un jour, selon le marché.
_SOMME = r"\d[\d .\u00a0\u202f]{0,12}(?:,\d{1,2})?\s?(?:€|euros?\b)(?:\s?h\.?\s?t\b\.?)?"
_UNE_TRANCHE = re.compile(r"\bjusqu.a\b|\bet plus\b|\bau[- ]dela\b|\b(?:in|su)perieure?\b|€[^\d]{0,12}\ba\s+\d|\bentre\b")
_RANGEE_DE_BAREME = re.compile(rf"[^=:|]{{0,40}}?{_SOMME}[^=:|]{{0,60}}?[=:|]\s*(?P<jour>{_SOMME})\W*")
_LIGNE_COURTE = re.compile(r"^[^\n]{8,200}$", re.M)         # au-delà, ce n'est pas une rangée : rien à y chercher
_RANGEES, _ENTRE_RANGEES, _SUR_LE_BAREME = 3, 20, 700
# « P = V x R / 1000 », la forme du CCAG : V la valeur des travaux en retard, R le nombre de jours.
_EN_FORMULE = re.compile(r"\bp\s*=\s*v\s*[x×*]\s*r\s*/\s*(\d(?:[\d .]{2,5}\d))(?!\d)")
_D_UN_AUTRE_PLAFOND = re.compile(r"\bavances?\b|\bretenue\b|\bdissimul")


class Penalites(NamedTuple):
    retard: Optional[str] = None                # « 1/1 000 du montant du marché par jour »
    source: Optional[dict] = None
    plafond: Optional[str] = None               # « 10 % »
    source_du_plafond: Optional[dict] = None
    sans_plafond: bool = False                  # le contrat écarte celui du CCAG, 10 % du marché
    majoree: Optional[str] = None               # « 150 € au-delà de 14 jours »
    bareme: tuple[str, ...] = ()                # « 200 », « 400 », « 1 000 » : les montants d'un jour, quand ils dépendent de celui du marché
    formule: Optional[str] = None               # « P = V x R / 1000 », écrite à côté du barème


def du_dossier(pieces: Collection, dite: Optional[str] = None) -> Penalites:
    """Ce que le CCAP, puis le règlement, écrivent des retards du chantier. `dite` : la pénalité que l'analyse a lue, dont il faut la source."""
    cherchee = _valeur(m) if (m := _MONTANT.search((dite or "").lower())) else None
    retard = source = plafond = source_du_plafond = majoree = formule = None
    bareme: tuple[str, ...] = ()
    ecarte = False
    for piece, texte, norme in textes_normalises(pieces, ("ccap", "rc")):
        if not bareme and (rangees := _bareme(norme)):
            bareme = tuple(_milliers(_entier(r["jour"])) for r in rangees)
            retard, majoree = f"De {bareme[0]} € à {bareme[-1]} € par jour, selon le montant du marché", None
            source = source_du_passage(piece, texte, rangees[0].start(), rangees[-1].end())
        if formule is None and (m := _EN_FORMULE.search(norme)):
            formule = f"P = V x R / {_entier(m[1])}"
        lues = sorted(_lues(norme), key=lambda l: (_valeur(l[1]) != cherchee, -l[0]))
        if lues and source is None:
            m = lues[0][1]
            retard, source, majoree = _dire(m, norme), source_du_passage(piece, texte, *m.span()), _majoree(m, norme)
        if plafond is None and (m := _plafond(norme)):
            plafond, source_du_plafond = f"{pourcentage(m[1])} %", source_du_passage(piece, texte, *m.span())
        ecarte = ecarte or _sans_plafond(norme)
    return Penalites(retard, source, plafond, source_du_plafond, plafond is None and ecarte, majoree, bareme, formule)


def _bareme(norme: str) -> list[re.Match]:
    """Les rangées qui se suivent sous un barème de pénalités de retard, trois au moins, dont le montant d'un jour ne fait que monter."""
    suite: list[re.Match] = []
    for ligne in _LIGNE_COURTE.finditer(norme):
        if not _UNE_TRANCHE.search(norme, *ligne.span()) or (m := _RANGEE_DE_BAREME.fullmatch(norme, *ligne.span())) is None:
            continue
        if suite and m.start() - suite[-1].end() > _ENTRE_RANGEES:
            if _est_un_bareme(norme, suite):
                break
            suite = []
        suite.append(m)
    return suite if _est_un_bareme(norme, suite) else []


def _est_un_bareme(norme: str, rangees: list[re.Match]) -> bool:
    jours = [int(_entier(r["jour"]) or 0) for r in rangees]
    if len(jours) < _RANGEES or jours != sorted(set(jours)):
        return False
    dessus = norme[max(0, rangees[0].start() - _SUR_LE_BAREME):rangees[0].start()]
    return "penalit" in dessus and "retard" in dessus and _JOUR.search(dessus) is not None


def en_clair(retard: str) -> str:
    """« P = V x R / 1000 » seul, comme l'analyse l'a relevé, se dit : un millième du montant des travaux en retard, par jour."""
    m = _EN_FORMULE.fullmatch(" ".join(sans_accents(retard).lower().split()).rstrip(" ."))
    return f"1/{_milliers(_entier(m[1]))} du montant des travaux en retard, par jour" if m else retard


def _lues(norme: str) -> list[tuple[int, re.Match]]:
    """Chaque montant par jour de retard, et combien on y parle du délai des travaux : dans ses propres mots, d'un montant à l'autre (un
    tableau n'a pas de phrases, et le nettoyage y voisine le retard du chantier), à défaut dans sa phrase, si ce n'est pas un tableau."""
    montants = list(_MONTANT.finditer(norme))
    bornes = [0, *(m.end() for m in montants)], [*(m.start() for m in montants), len(norme)]
    propres, lues = [], []
    for i, m in enumerate(montants):
        if _PAR_FAIT.match(norme, m.end()):
            continue
        avant, apres = _phrase(norme, m.start(), m.end())
        siens = norme[max(bornes[0][i], m.start() - len(avant)):m.start()] + m[0] + norme[m.end():min(bornes[1][i + 1], m.end() + len(apres))]
        titres = _UN_TITRE.findall(norme, max(bornes[0][i], m.start() - _TITRE), m.start())
        if _net(m, " ".join([*titres[-1:], siens])) >= 2 and "penalit" in norme[max(0, m.start() - _TITRE):m.end() + _APRES]:
            propres.append((2, m))
        phrase = avant + m[0] + apres
        if "penalit" in phrase and len(_MONTANT.findall(phrase)) <= _MONTANTS_D_UNE_PHRASE and _net(m, phrase) >= -1:
            lues.append((_net(m, phrase), m))
    return propres or lues


def _majoree(m: re.Match, norme: str) -> Optional[str]:
    """Ce que devient ce montant quand le retard dure : dans les mots qui le suivent, avant tout autre montant."""
    plus = _MAJOREE.search(norme, m.end(), m.end() + _SUITE)
    if not plus or not m["euros"] or _MONTANT.search(norme, m.end(), plus.start()) or int(_entier(plus["euros"])) <= int(_entier(m["euros"])):
        return None
    return f"{_milliers(_entier(plus['euros']))} € au-delà de {plus['jours']} jours"


def _net(m: re.Match, mots: str) -> int:
    if not (_RETARD.search(mots) and (m["part"] or _JOUR.search(mots))):       # « 1/3 000 du montant du marché » se compte toujours par jour
        return -9
    return 2 * bool(_DES_TRAVAUX.search(mots)) - 3 * bool(_D_AUTRE_CHOSE.search(mots)) - bool(_D_UNE_ETAPE.search(mots))


def dit_son_plafond(retard: str) -> bool:
    """« 1/3000 du montant par jour, plafond 10 % du HT », « 100 € par jour, sans plafond » : c'est déjà dit."""
    dit = sans_accents(retard).lower()
    return "plafon" in dit or _PLAFOND.search(dit) is not None


def _plafond(norme: str) -> Optional[re.Match]:
    for m in _PLAFOND.finditer(norme):
        avant, _ = _phrase(norme, m.start(), m.end())
        if "penalit" in avant and not _D_UN_AUTRE_PLAFOND.search(avant) and not _ECARTE.search(avant):
            return m
    return None


def _sans_plafond(norme: str) -> bool:
    """Le contrat dit que les pénalités n'en ont pas, dans sa phrase ou à la suite de celle qui les nomme (« Elles ne sont pas plafonnées »)."""
    for m in _NOMME_UN_PLAFOND.finditer(norme):
        avant, apres = _phrase(norme, m.start(), m.end())
        if _ECARTE.search(avant) and not _D_UN_AUTRE_PLAFOND.search(avant + apres) and "penalit" in norme[max(0, m.start() - _AVANT):m.start()] + apres:
            return True
    return False


def _phrase(norme: str, debut: int, fin: int) -> tuple[str, str]:
    avant, apres = norme[max(0, debut - _AVANT):debut], norme[fin:fin + _APRES]
    fins = [f.end() for f in _FIN_DE_PHRASE.finditer(avant)]
    suite = _FIN_DE_PHRASE.search(apres)
    return avant[fins[-1] if fins else 0:], apres[:suite.start() if suite else None]


def _valeur(m: re.Match) -> tuple[str, str]:
    """La même pour « 1/1000 » et « 1/1 000 », « 300 € » et « 300,00 € »."""
    if m["pour"]:
        return "pour", pourcentage(m["pour"])
    return ("part", _entier(m["part"])) if m["part"] else ("euros", _entier(m["euros"]))


def _entier(ecrit: str) -> str:
    return re.sub(r"\D", "", re.sub(r"[,.]\d{1,2}\s*$", "", ecrit)).lstrip("0")


def _dire(m: re.Match, norme: str) -> str:
    sorte, valeur = _valeur(m)
    montant = "du montant de la commande" if _DE_LA_COMMANDE.match(norme, m.end()) else "du montant du marché"
    if sorte == "pour":
        return f"{valeur} % {montant} par jour"
    nombre = _milliers(valeur)
    return f"1/{nombre} {montant} par jour" if sorte == "part" else f"{nombre} €{' HT' if m['ht'] else ''} par jour"


def _milliers(valeur: str) -> str:
    return f"{int(valeur or 0):,}".replace(",", " ")


def pourcentage(valeur: object) -> str:
    """« 5.0 » → « 5 », « 2.50 » → « 2,5 » : un pourcentage comme on l'écrit ; un texte (« 5 à 10 ») reste tel quel."""
    try:
        return f"{float(str(valeur).replace(',', '.')):g}".replace(".", ",")
    except ValueError:
        return str(valeur)
