"""La remise des offres, lue dans le texte d'une pièce : son jour et son heure. L'IA ne rend que le jour, et une heure manquée coûte le marché.

Un dossier donne des heures de toutes sortes : la visite, l'ouverture des plis, l'accueil de la mairie. Celle de la remise est écrite à côté de
son jour (« vendredi 15 janvier 2027 à 12h00 »), ou seule après les mots qui la disent (« l'heure limite de dépôt des plis est avancée à 12h00 »).
De plusieurs heures écrites pour la même remise, la plus tôt : se tromper dans l'autre sens ferait déposer trop tard."""
import re
from bisect import bisect_left, bisect_right
from collections.abc import Collection, Iterable, Iterator
from datetime import date, timedelta
from typing import NamedTuple, Optional

from models.project import TEXTE_PROVISOIRE, TYPE_ADDITIF, types_portant
from services.accords import jour_en_lettres
from services.critical_fields import (
    _HEURE,
    _MONTHS_FR,
    _excerpt_around,
    _heure_ecrite,
    _position_d_origine,
    _strip_accents,
    parse_french_date,
)
from services.heure_paris import aujourdhui
from services.options_cochees import retenues
from services.version_de_piece import recentes_d_abord

_PLIS = r"(?:plis?|offres?|candidatures?|enveloppes?|propositions?)"
# « 06.11.14.18.78 » est un numéro de téléphone, pas le 6 novembre 2014.
_JOUR = re.compile(
    r"(?<![\dh])(?:(\d{4})-(\d\d)-(\d\d)|(?<!\b\d\d[.\-]\d\d[.\-])(\d\d?)\s?[/.\-]\s?(\d\d?)\s?[/.\-]\s?(\d{4}|\d\d(?![.\-]\d\d\b))"
    rf"|(\d\d?)(?:\s?er)?\s+({'|'.join(_MONTHS_FR)})\b(?:\s+(\d{{4}}))?"
    # « le jeudi 03/12 » : sans son année, deux nombres ne font un jour qu'après celui de la semaine
    r"|(?:(?<=di )|(?<=di\n)|(?<=di le )|(?<=dimanche ))(\d\d?)/(0?[1-9]|1[0-2])(?!\s?[/.\-]?\d))(?!\d)")
SEMAINE = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")
_JOUR_DIT = re.compile(rf"\b({'|'.join(SEMAINE)})\s*,?\s*(?:le\s+)?$")
# Ce que nomme le texte devant une heure ou un jour : un rendez-vous qui peut tomber le jour de la remise, un autre sujet, la remise, ou un mot
# qui vaut pour tous.
_SUJET = re.compile(
    rf"(?P<rendez_vous>\bouvertures?\s+(?:publique\s+)?(?:des|du|de)\s+{_PLIS}|\bouvertures?(?=\s*:)|\bouvert(?:e?s)?(?=\s+(?:le|en)\b)|\bseances?\b"
    r"|\bvisit(?:e|er|es)\b|\breunions?\b|\bcommissions?\b|\bjurys?\b|\bauditions?\b|\bentretiens?\b|\bsoutenances?\b|\brendez.vous\b"
    rf"|\bretraits?\b|\bretirer\b|\btelecharg\w+|\bcles?\b|\b(?:examen|analyse|jugement|selection|classement|choix|validite)\s+(?:des|du|de)\s+{_PLIS})"
    r"|(?P<autre>\bquestions?\b|\brenseignements?\b|\bprecisions?\b|\bdemandes?\s+d.\s?informations?|\bpubli(?:ee?s?|cations?)\b"
    rf"|\bmises?\s+en\s+ligne\b|\bparution\b|\benvois?\b(?!\s+(?:des|du|de)\s+(?:\w+\s+)?{_PLIS})|\bnegociations?\b|\bnotification\b"
    r"|\bechantillons?\b|\bmaquettes?\b|\bprototypes?\b|\bdemarrage\b)"
    r"|(?P<vague>\bappels?\s+d.\s?offres?\b|\blimites?\b|\breceptions?\b|\brecue?s?\b|\becheances?\b|\bclotures?\b|\bdelai de rigueur\b)"
    rf"|(?P<remise>\b{_PLIS}\b|\bdlro\b|\bremis(?:e?s?)\b(?!\s+en\b)|\bremettre\b|\bdepots?\b|\bdepos(?:er|ee?s?)\b|\bsoumissions?\b"
    r"|\bparven(?:ir|ue?s?)\b|\btransm(?:is(?:e?s?|sion)|ettre)\b)")
# D'une heure écrite sans son jour, ces mots, plus près d'elle que la remise, disent une autre heure.
_AILLEURS = re.compile(r"\b(?:ouvert|ouvre|horaires\b|accueil|bureaux?|permanence|assistance|telephon|joignable|standard|chantier|travaux|livr|feu\b|interven|coupure)")
_AMENEE = re.compile(r"(?:\b(?:a|avant|lire|soit|est|par|limites?|heures?|fixees?|maximum|tard|desormais|devien(?:t|nent))|[:=,(>«“\"–—-])\s*$")
_DUREE = re.compile(r"\s?(?:/|par\b)")
_PUIS_LE_JOUR = re.compile(r"[\s,)]*(?:au plus tard\s*,?\s*)?(?:(?:le|du)\s+)?(?:\w+di\s+)?")
_PLAGE = re.compile(r"\s?(?:-|–|—|a|jusqu.a|et)\s?")
# L'heure, ou le jour, qu'un additif remplace.
_CHANGER = r"(?:avanc|report|repouss|prolong|prorog|decal|modifi|chang|ramen|recul|remplac|annul|pass|port)"
_AUTRE_PHRASE = re.compile(rf"[.!?]\s+(?!(?:celles?|cette (?:heure|date|limite)|reponse|lire|soit|au lieu|la nouvelle|l.heure)\b"
                           rf"|(?:elle|il)\s+(?:est|reste|passe)\s+(?:\w+\s+)?(?:fix|mainten|{_CHANGER}))")
_ANCIENNE_AVANT = re.compile(
    r"(?:\b(?:au lieu d|place d|et non|non pas|non plus|initialement|precedemment|anciennement|anciennes?\b|etai(?:t|ent)\b|n(?:.est|e sont) (?:pas|plus)\b)"
    r"(?:(?!\b(?:lire|midi)\b)[^.;\d]){0,120}"
    rf"|\bremplac(?:e|ent|ant)\s(?!par\b)[^.;:\d]{{0,60}}|\b{_CHANGER}\w*\b[^.;:\d]{{0,60}}\b(?:de|du)\s+(?:\w+di\s+)?)$")
_ANCIENNE_APRES = re.compile(
    rf"(?:\s?\([^)]{{0,40}}\))?[\s,»\")]*(?:(?:est|sont|a ete|ont ete)\s+(?:\w+\s+)?{_CHANGER}|devien|passe(?:nt)?\s+a\b|initialement\b|remplace)")
# La fin d'une question, sans passer à un autre paragraphe : « … est-elle maintenue à 12h00, comme au règlement ? »
_QUESTION = re.compile(r"(?:(?!\n\s{0,20}(?:\n|\d+\s?[.)°]|[-•*])|question|reponse)[^.!?]){0,200}\?")
_LIMITE = re.compile(r"\b(?:limites?|plus tard|avant|jusqu.au|delais?|dlro|echeances?|clotures?|rigueur)\b")
# « Aucun pli ne pourra être réceptionné entre le 24/12/2026 et le 03/01/2027 » : l'acheteur est fermé, ce n'est pas la remise.
_ENTRE_LE = re.compile(r"\b(?:entre|du|de)\s+(?:le\s+)?(?:\w+di\s+)?$")
_ET_LE = re.compile(r"[\w\s,]{0,20}?\b(?:et|au|jusqu.au)\s+(?:le\s+)?(?:\w+di\s+)?")
_SANS_RECEPTION = re.compile(r"\b(?:aucune?|ne|ferme(?:e?s?|tures?)|conges?|interrup\w+)\b|\bn.(?:est|y)\b")
_AUCUN_PLI = re.compile(rf"\baucune?\s+{_PLIS}\b(?:(?!\b(?:apres|avant|passee?|depass|posterieur|ulterieur|plus tard|jusqu)|\bau.dela\b)[^.;])*$")
_REFERENCE = re.compile(r"\b(?:lois?|decrets?|arretes?|ordonnances?|circulaires?|directives?|versions?|editions?|indices?|n°)(?!\w)")
_PORTEE, _ECART = 250, 45          # en signes : du sujet à son jour, du jour à son heure
_DIT_AUTRE_CHOSE = ("autre", "rendez_vous")
_AVANT_LA_REMISE = re.compile(r"visit|question|renseignement|precision")
_LOIN = timedelta(days=120)        # entre la visite et la remise, au plus


class Remise(NamedTuple):
    """Une remise écrite : son jour, son heure (« 12h00 » ; None si seul le jour est dit), et la place de son passage dans le texte plié."""
    jour: Optional[date]
    heure: Optional[str]
    debut: int
    fin: int


def _limite(m: re.Match) -> Optional[str]:
    """L'heure écrite, si l'on peut y remettre une offre : « coupe-feu 2 heures » et « sous 48 heures » n'en sont pas."""
    heure = _heure_ecrite(m)
    return heure if heure and int(heure.partition("h")[0]) >= 6 else None


def _jour(m: re.Match) -> tuple[Optional[int], int, int]:
    a, mois, j = (m[1], m[2], m[3]) if m[1] else (m[6], m[5], m[4]) if m[4] else (m[9], _MONTHS_FR[m[8]], m[7]) if m[7] else (None, m[11], m[10])
    return (int(a) + (2000 if len(a) == 2 else 0) if a else None), int(mois), int(j)


def _date(m: re.Match) -> Optional[date]:
    try:
        return date(*_jour(m)) if _jour(m)[0] else None
    except ValueError:                          # le 31 février
        return None


def jour_dit(plie: str, m: re.Match) -> Optional[str]:
    """« mardi », écrit devant « 23 juillet »."""
    dit = _JOUR_DIT.search(plie, max(0, m.start() - 20), m.start())
    return dit and dit[1]


def le_plus_sur(jour: date, dit: str) -> date:
    """Des deux jours que peut vouloir dire « lundi 16 », un mardi, le plus tôt : le lundi d'avant, ou le 16 quand ce jour ne vient qu'après."""
    ecart = (jour.weekday() - SEMAINE.index(dit)) % 7
    return jour - timedelta(days=ecart) if ecart <= 3 else jour


def jour_en(annee: int, m: re.Match, dit: Optional[str]) -> Optional[date]:
    """Ce jour, cette année-là, s'il existe et tombe bien le jour de la semaine que dit le texte."""
    try:
        jour = date(annee, *_jour(m)[1:])
    except ValueError:                          # le 29 février d'une année qui n'en a pas
        return None
    return jour if dit in (None, SEMAINE[jour.weekday()]) else None


def jour_avant(plie: str, m: re.Match, remise: Optional[date]) -> Optional[date]:
    """Le jour d'un rendez-vous qui précède la remise ; écrit sans son année (« jeudi 11 juillet »), le dernier avant elle."""
    annee, *du_mois = _jour(m)
    if annee is None and remise:
        return jour_en(remise.year - (du_mois > [remise.month, remise.day]), m, jour_dit(plie, m))
    return _date(m)


def _sans_annee(plie: str, m: re.Match, connu: Optional[date] = None) -> Optional[date]:
    """« Mardi 23 juillet », écrit sans son année : celle où il tombe un mardi, à un an près d'aujourd'hui. Sans ce mardi, la plus proche du jour
    `connu` qu'il remplace ; None s'il n'en remplace aucun."""
    dit, autour = jour_dit(plie, m), connu or aujourdhui()
    if _jour(m)[0] or not (dit or connu):
        return None
    return min(filter(None, (jour_en(autour.year + ecart, m, dit) for ecart in (-1, 0, 1))), key=lambda jour: abs(jour - autour), default=None)


def dans_son_annee(jour: date, plie: str, connu: Optional[date] = None) -> date:
    """Ce jour, rendu par l'IA, dans l'année que dit le texte. Elle ne sait pas quand elle lit : un jour écrit sans son année lui en fait
    deviner une."""
    ecrits = [m for m in _JOUR.finditer(plie) if _jour(m)[1:] == (jour.month, jour.day)]
    if any(_jour(m)[0] == jour.year for m in ecrits):
        return jour
    return next(filter(None, (_sans_annee(plie, m, connu) for m in ecrits)), jour)


def mal_datee(texte: str, jour: Optional[date]) -> bool:
    """« Date limite de remise des plis : 13/01/2026 », quand la remise est le 13/01/2027 : l'année d'avant, recopiée par erreur en fin d'année."""
    plie = _strip_accents((texte or "").lower())
    if jour is None or not any(m["remise"] for m in _SUJET.finditer(plie)):
        return False
    return {_jour(m) for m in _JOUR.finditer(plie)} == {(jour.year - 1, jour.month, jour.day)}


def _est_le(m: re.Match, jour: date) -> bool:
    a, mois, j = _jour(m)
    return (mois, j) == (jour.month, jour.day) and a in (None, jour.year)


class _Lecture:
    """Le texte plié (minuscules sans accents) d'une pièce, et où il écrit des jours, des heures et des sujets."""

    def __init__(self, plie: str):
        self.plie = plie
        self.jours, self.heures, self.sujets = (list(motif.finditer(plie)) for motif in (_JOUR, _HEURE, _SUJET))
        self._fins, self._debuts = [m.end() for m in self.jours], [m.start() for m in self.sujets]

    def _devant(self, avant: int, du_jour: bool) -> Optional[re.Match]:
        """Le sujet nommé en dernier avant cette place ; à défaut, un mot qui vaut pour tous."""
        vague = None
        for i in range(bisect_left(self._debuts, avant) - 1, -1, -1):
            m = self.sujets[i]
            if m.end() < avant - _PORTEE:
                break
            if m.lastgroup in ("remise", "rendez_vous") or m.lastgroup == "autre" and not du_jour:
                return m
            vague = vague or (m if m.lastgroup == "vague" else None)
        return vague

    def _derriere(self, apres: int) -> Optional[re.Match]:
        """Le premier sujet nommé après cette place, dans la même phrase."""
        i = bisect_left(self._debuts, apres)
        for m in self.sujets[i:i + 6]:
            if m.start() > apres + 120 or _AUTRE_PHRASE.search(self.plie, apres, m.start()):
                break
            if m.lastgroup != "vague":
                return m
        return None

    def _sujet(self, debut: int, fin: int, du_jour: bool) -> Optional[re.Match]:
        """De quoi parle le texte à cette place. `du_jour` : au jour de la remise, où l'on ne pose plus de questions ; seul un autre
        rendez-vous peut y tomber."""
        devant = self._devant(debut, du_jour)
        if devant and devant.lastgroup != "vague":
            return devant
        derriere = self._derriere(fin)
        return derriere if devant is None or derriere and derriere.lastgroup == "remise" else devant

    def _son_jour(self, h: re.Match) -> Optional[re.Match]:
        """Le jour qu'une heure accompagne : « le 15/01/2027, avant 12h00 », « à 12h00 le vendredi 15 janvier 2027 »."""
        i = bisect_right(self._fins, h.start())
        if i and h.start() - self._fins[i - 1] <= _ECART and not any(
                m.lastgroup in _DIT_AUTRE_CHOSE for m in self.sujets[bisect_left(self._debuts, self._fins[i - 1]):bisect_left(self._debuts, h.start())]):
            return self.jours[i - 1]
        if i < len(self.jours) and self.jours[i].start() - h.end() <= _ECART and _PUIS_LE_JOUR.fullmatch(self.plie, h.end(), self.jours[i].start()):
            return self.jours[i]
        return None

    def _ancienne(self, debut: int) -> bool:
        return bool(_ANCIENNE_AVANT.search(self.plie[max(0, debut - 200):debut]))

    def _remplacee(self, *debuts: int, fin: int) -> bool:
        """L'ancienne valeur, ou celle que cite la question d'un candidat."""
        return bool(any(map(self._ancienne, debuts)) or _ANCIENNE_APRES.match(self.plie, fin) or _QUESTION.match(self.plie, fin))

    def _en_plage(self, i: int) -> bool:
        """« de 9h00 à 12h00 », « 14h - 17h » : des heures d'ouverture. « Avancée de 16h00 à 12h00 » n'en est pas une."""
        for a, b in ((i - 1, i), (i, i + 1)):
            if (a >= 0 and b < len(self.heures) and _PLAGE.fullmatch(self.plie, self.heures[a].end(), self.heures[b].start())
                    and not self._ancienne(self.heures[a].start())):
                return True
        return False

    def a_l_heure(self, jour: Optional[date], sans_sujet: bool) -> Iterator[Remise]:
        """Les heures de la remise de ce jour, telles que le texte les écrit."""
        for i, h in enumerate(self.heures):
            heure = _limite(h)
            if heure is None or self._en_plage(i) or _DUREE.match(self.plie, h.end()):
                continue
            son_jour = self._son_jour(h)
            if son_jour and not (jour and _est_le(son_jour, jour)):
                continue
            debut, fin = min(h.start(), son_jour.start() if son_jour else h.start()), max(h.end(), son_jour.end() if son_jour else 0)
            seconde = son_jour and i and self.heures[i - 1].start() >= son_jour.end()      # « prévue le 15/01 à 12h00, reportée à 17h00 »
            if self._remplacee(h.start(), h.start() if seconde else debut, fin=h.end()):
                continue
            sujet = self._sujet(debut, fin, bool(son_jour))
            if sujet is None and not (son_jour and sans_sujet) or sujet and sujet.lastgroup in _DIT_AUTRE_CHOSE:
                continue
            if son_jour is None and not self._amenee(sujet, h):
                continue
            yield _passage(jour, heure, debut, fin, sujet)

    def au_jour(self, jour: date, sans_sujet: bool) -> Iterator[Remise]:
        """Où le texte dit ce jour de remise."""
        for m in self.jours:
            if _est_le(m, jour):
                sujet = self._sujet(m.start(), m.end(), True)
                if sujet.lastgroup not in _DIT_AUTRE_CHOSE if sujet else sans_sujet:
                    yield _passage(jour, None, m.start(), m.end(), sujet)

    def premier_jour(self) -> Optional[date]:
        """Le premier jour, écrit avec son année ou son jour de la semaine, que le texte donne pour limite à la remise, dans la phrase qui parle
        d'elle : un règlement cite aussi des arrêtés, et porte sa propre date en bas de page."""
        for i, m in enumerate(self.jours):
            sujet, jour = self._devant(m.start(), False), _date(m) or _sans_annee(self.plie, m)
            if sujet is None or sujet.lastgroup in _DIT_AUTRE_CHOSE or sujet.end() < m.start() - 150 or jour is None or self._ferme(i, sujet):
                continue
            tout_pres = sujet.lastgroup == "remise" and m.start() - sujet.end() <= 40
            if ((tout_pres or _LIMITE.search(self.plie, max(0, sujet.start() - 60), m.start())) and not self._remplacee(m.start(), fin=m.end())
                    and not any(motif.search(self.plie, sujet.end(), m.start()) for motif in (_REFERENCE, _AUTRE_PHRASE))):
                return jour
        return None

    def _ferme(self, i: int, sujet: re.Match) -> bool:
        """Le début d'une période, jamais une limite ; ou un jour où l'acheteur ne reçoit rien."""
        debut = self.jours[i].start()
        if self._ouvre_une_periode(i) or _AUCUN_PLI.search(self.plie, max(0, sujet.start() - 80), debut):
            return True
        return i > 0 and self._ouvre_une_periode(i - 1) and bool(_SANS_RECEPTION.search(self.plie, max(0, sujet.start() - 80), self.jours[i - 1].start()))

    def _ouvre_une_periode(self, i: int) -> bool:
        m, suivant = self.jours[i], self.jours[i + 1] if i + 1 < len(self.jours) else None
        return bool(suivant and _ENTRE_LE.search(self.plie, max(0, m.start() - 25), m.start()) and _ET_LE.fullmatch(self.plie, m.end(), suivant.start()))

    def _amenee(self, sujet: re.Match, h: re.Match) -> bool:
        """Sans son jour, une heure ne compte que dans la phrase qui parle de la remise, dite comme une limite."""
        if sujet.start() > h.start():
            return True
        return bool(_AMENEE.search(self.plie, max(0, h.start() - 25), h.start())
                    and not _AILLEURS.search(self.plie, sujet.end(), h.start()) and not _AUTRE_PHRASE.search(self.plie, sujet.end(), h.start()))


def _passage(jour: Optional[date], heure: Optional[str], debut: int, fin: int, sujet: Optional[re.Match]) -> Remise:
    """Du mot qui dit la remise, s'il est tout près, à son heure."""
    if sujet:
        debut, fin = min(debut, sujet.start()) if sujet.start() > debut - 150 else debut, max(fin, sujet.end())
    return Remise(jour, heure, debut, fin)


def _plus_tot(remises: Iterable[Remise]) -> Optional[Remise]:
    return min((r for r in remises if r.heure), key=lambda r: (len(r.heure), r.heure), default=None)


def lire(plie: str, jour: Optional[date] = None, sans_sujet: bool = False) -> Optional[Remise]:
    """La remise que dit ce texte plié, à ce jour s'il est connu. Son heure est None quand il ne l'écrit pas. `sans_sujet` : une pièce qui
    fixe la remise ; son jour y est le sien, même sans un mot qui le redise."""
    lecture = _Lecture(plie)
    jour = jour or lecture.premier_jour()
    return _plus_tot(lecture.a_l_heure(jour, sans_sujet)) or (next(lecture.au_jour(jour, sans_sujet), None) if jour else None)


def extrait(texte: str, remise: Remise) -> str:
    """Le passage du document d'où elle vient."""
    return _excerpt_around(texte, _position_d_origine(texte, remise.debut), _position_d_origine(texte, remise.fin - 1) + 1)


class AnneeContredite(NamedTuple):
    """Une remise écrite avec l'année d'avant : le jour écrit, le vrai, ce qui le prouve, et la source du jour écrit."""
    ecrite: date
    vraie: date
    preuve: str
    source: dict


def annee_contredite(pieces: Collection) -> Optional[AnneeContredite]:
    """« Le pli doit être déposé avant le 15 janvier 2026 », quand la visite est le 2 décembre 2026 : en fin d'année, l'année s'écrit de travers,
    et l'AO se montrait clos. Une visite et les questions viennent avant la remise, jamais après. Sans cette preuve, la date écrite reste."""
    remise, source = du_dossier(pieces)
    if remise is None or remise.jour is None or (remise.jour.month, remise.jour.day) == (2, 29):
        return None
    ecrite, vraie = remise.jour, remise.jour.replace(year=remise.jour.year + 1)
    avant = []                                                      # les jours de visite et de question, et ce qui s'y fait
    for plie in (_strip_accents((p.extracted_text or "").lower()) for p in pieces if p.type in types_portant("rc")):
        lecture = _Lecture(plie)
        if any(_date(m) == vraie and (sujet := lecture._sujet(m.start(), m.end(), True)) and sujet.lastgroup == "remise" for m in lecture.jours):
            return AnneeContredite(ecrite, vraie, f"il écrit aussi le {jour_en_lettres(vraie)}", source)
        avant += [(jour, sujet[0].startswith("visit")) for m in lecture.jours if (jour := _date(m)) and (sujet := lecture._devant(m.start(), False)) and _AVANT_LA_REMISE.match(sujet[0])
                  and not any(motif.search(plie, sujet.end(), m.start()) for motif in (_REFERENCE, _AUTRE_PHRASE))]
    if not avant or min(avant)[0] <= ecrite or not vraie - _LOIN <= (dernier := max(avant))[0] < vraie:
        return None
    return AnneeContredite(ecrite, vraie, ("la visite y est prévue le " if dernier[1] else "les questions s'y posent jusqu'au ") + jour_en_lettres(dernier[0]), source)


def dater(infos: Optional[dict], pieces: Iterable) -> dict:
    """Les faits que l'IA a lus, la remise dans l'année que dit le règlement, ou dans la vraie quand il se contredit."""
    infos, pieces = dict(infos or {}), list(pieces)
    jour = parse_french_date(str(infos.get("date_limite_reponse") or ""))
    for texte in (p.extracted_text or "" for p in pieces if jour and p.type in types_portant("rc")):
        if (dite := dans_son_annee(jour, _strip_accents(texte.lower()))) != jour:
            infos["date_limite_reponse"], jour = dite.isoformat(), dite
            break
    if jour and (contredite := annee_contredite(pieces)) and jour == contredite.ecrite:
        infos["date_limite_reponse"] = contredite.vraie.isoformat()
    return infos


def jour_contredit(pieces: Collection) -> Optional[tuple[str, date, dict]]:
    """« lundi 16 février 2027 », un mardi : (« lundi », le 16 février, sa source). None quand le règlement l'écrit aussi avec son vrai jour, qui
    dit lequel des deux est la faute, ou quand un additif redonne la remise."""
    remise, source = du_dossier(pieces)
    reglements, additifs = ([_strip_accents((p.extracted_text or "").lower()) for p in pieces if p.type in types]
                            for types in (types_portant("rc"), (TYPE_ADDITIF,)))
    if remise is None or any(map(lire, additifs)):
        return None
    dits = [dit for plie in reglements for m in _JOUR.finditer(plie) if _est_le(m, remise.jour) and (dit := jour_dit(plie, m))]
    return (dits[0], remise.jour, source) if dits and SEMAINE[remise.jour.weekday()] not in dits else None


def du_dossier(pieces: Collection, jour: Optional[date] = None) -> tuple[Optional[Remise], Optional[dict]]:
    """La remise que fixe le règlement, ou le CCAP s'il n'en dit pas l'heure ; et sa source, écrite comme celle d'un champ critique. Sans
    `jour`, seul le règlement le dit, le plus récent s'il y en a deux. Un `jour` qu'il écrit avec l'année d'avant garde son heure et sa source."""
    lues = []
    for porteuse in ("rc", "ccap") if jour else ("rc",):
        for piece in recentes_d_abord(pieces):
            texte = piece.extracted_text or ""
            if piece.type in types_portant(porteuse) and not texte.startswith(TEXTE_PROVISOIRE):
                lue = lire(_strip_accents(retenues(texte).lower()), jour, sans_sujet=porteuse == "rc")
                lues += [(lue, piece.file_name, texte)] if lue else []
        if any(lue.heure for lue, *_ in lues):
            break
    if not lues:
        contredite = annee_contredite(pieces) if jour else None
        return du_dossier(pieces, contredite.ecrite) if contredite and contredite.vraie == jour else (None, None)
    retenue = _plus_tot(lue for lue, *_ in lues if lue.jour == lues[0][0].jour) or lues[0][0]
    nom, texte = next((nom, texte) for lue, nom, texte in lues if lue is retenue)
    return retenue, {"document": nom, "page": None, "excerpt": extrait(texte, retenue)}
