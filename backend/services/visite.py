"""La visite du site, lue dans le règlement sans l'IA : obligatoire, facultative ou aucune, et son jour.

Avant la première analyse, ou quand l'IA n'en dit rien, seul le texte peut le dire ; une visite obligatoire manquée fait écarter l'offre.
Un règlement en parle à plusieurs endroits : le sommaire, un titre, le critère noté, l'attestation à joindre. Chaque phrase est lue à part, et
la plus nette l'emporte : une visite « obligatoire » pour quelques lots l'est ; « conseillée », elle ne devient pas obligatoire parce que son
attestation est à joindre ; un titre ne dit que son sujet.

Un cahier des clauses qui l'exige avant l'offre l'emporte sur un règlement qui la conseille ou n'en dit rien : la faire ne coûte qu'un
déplacement, la manquer peut coûter le marché. Le désaccord des deux pièces est rendu avec le reste (`Dossier.reglement`). Un cahier commun
qui ne l'exige que de lots nommés (« Les entreprises des lots suivants : ») n'oblige pas les autres."""
import re
from collections.abc import Collection, Iterator
from datetime import date, timedelta
from itertools import islice
from string import ascii_lowercase
from typing import NamedTuple, Optional

from models.project import TEXTE_PROVISOIRE, TYPE_ADDITIF, TYPE_AE, types_portant
from services.document_tagger import est_commune
from services.critical_fields import _HEURE, _MONTHS_FR, _excerpt_around, _heure_ecrite, _strip_accents
from services.lots_cites import lots_cites
from services.options_cochees import retenues
from services.remise import _JOUR, jour_avant
from services.version_de_piece import recentes_d_abord

_VISITE = re.compile(r"\b(?:visite(?:s|\(s\))?|visitée?s?|visiter|se rendre sur (?:place|(?:le )?site|les lieux))(?!\w)", re.I)
# « Lorsque les documents de la consultation d'un marché subséquent prévoient une visite » : celle d'un contrat à venir, pas de cette remise.
A_VENIR = re.compile(r"\bmarches?\s+subsequents?\b|\bchaque\s+(?:bon\s+de\s+)?commande\b", re.I)
_CANDIDAT = re.compile(r"\b(?:candidats?|soumissionnaires?|concurrents?|consultation|soumission|offres?)\b", re.I)
# Celle d'un regard, d'un médecin ou d'un chantier en cours n'est pas celle du site avant l'offre.
_AUTRE_AVANT = re.compile(
    r"(?:\b(?:regards?|trappes?|tampons?|chambres?|boites?|portes?|cartes?|bouches?|galeries?|puits|cheminees?|echelles?|orifices?) de\s+"
    r"|\breunions?\s+(?:de\s+\w+\s+)?(?:et\s?/\s?ou|et|ou)\s+(?:(?:aux|des|les)\s+)?)$", re.I)
_AUTRE_APRES = re.compile(
    r"\s+(?:(?:medical|periodique|annuel|trimestriel|mensuel|hebdomadaire|domiciliaire|inopinee|contradictoire)"
    r"|(?:d.|de )(?:entretien|inspection|controle|maintenance|operation|reception|securite|conformite)"
    r"|(?:du |de l.|des |de la )(?:coordonnateur|coordinateur|controleur|inspect|medecin|organisme|csps|commission))", re.I)


def fin_de_phrase(reponse: str) -> re.Pattern:
    """La fin d'une phrase, dans un texte sans accents : un point (pas celui de « M. Martin »), un paragraphe, une puce, un titre numéroté, ou un
    titre court suivi d'une majuscule. Ce que ce titre annonce reste avec lui : `reponse` dit comment il commence (« Visite du site » puis
    « Sans objet »)."""
    return re.compile(
        r"(?<!\bM)(?<!\bMM)(?<!\bMme)(?<!\btel)(?<!\bart)[.!?;](?=\s)|\n\s{0,20}\n"
        r"|\n(?=\s{0,20}(?:[-–—•*▪◦➢]\s|\d{1,2}\s?[.)–-]|\d{1,2}(?:\.\d{1,2})+|(?i:article)\s))"
        rf"|(?:(?<=\n)|(?<=\A))[^\n]{{1,60}}\n(?=\s{{0,20}}(?!(?i:{reponse})\b)[A-Z])")


_FIN = fin_de_phrase("obligatoire|facultati|optionnel|conseill|recommand|preconis|sans objet|neant|oui|non|aucun|pas de|libre")
_OBLIGE = r"(?:obligatoires?|une obligation|exigee?s?|requises?|imperati(?:f|ve)s?|imposee?s?|indispensables?)"
_ADJECTIF = re.compile(rf"\b{_OBLIGE}\b", re.I)
_NIE = re.compile(
    rf"\bnon[\s-]{_OBLIGE}\b|\b(?:pas|ni|nullement|plus|sans|aucune?)\s(?:(?!visit)[\w'’]+\s){{0,4}}?(?:{_OBLIGE}|tenue?s?)\b"
    rf"|\b{_OBLIGE}\s*[:?]?\s*(?:\W\s*oui\W{{0,4}})?non\b", re.I)
# « Lors de la visite, le port du casque est obligatoire », « visite sur rendez-vous obligatoire ».
_AUTRE_SUJET = re.compile(r",\s*(?:la|le|les|l.|une?)\s?(?!visit)[a-z]|\b(?:transmission|signature|dematerialisation)\b"
                          r"|\b(?:inscription|reservation|rendez.vous)\s+(?:est\s+|sont\s+)?$", re.I)
_OBLIGATION_DE = re.compile(
    r"\b(?:obligat\w+|imperati\w+|exige\w*|impose\w*)(?:,[^,.;:]{1,60},)?(?:[\s'’]+(?:de|d|du|des|a|aux?|la|l|les|une?|cette|effectuer|proceder|realiser|faire|participer|assister|avoir"
    r"|se|rendre|sur|place|pour|prealable(?:ment)?|visiter|candidats?|soumissionnaires?|entreprises?|concurrents?)){0,8}[\s'’]+$", re.I)
_SANCTION = re.compile(r"\b(?:irregul|irrecev|elimin|rejet|ecart(?:e|er)|(?:sous|a) peine|ne (?:ser|pourr)\w+ (?:pas |etre ){0,2}(?:examin|analys|retenu|accept|pris))", re.I)
_MANQUE = re.compile(r"\b(?:sans|pas|non|defaut|absence|faute|peine)\b", re.I)
_LIBRE = re.compile(r"\b(?:facultati|optionnel|conseill|recommand|preconis|souhaitable|souhaitee|invite|peu(?:t|vent)\b|pourr|possib|libre|encourag|loisible)", re.I)
_CONDITION = re.compile(r"\b(?:si|s.il|lorsqu\w*|en cas de|le cas echeant|eventuel\w*|souhait\w+|desir\w+|toute demande)\b", re.I)
_IL_FAUT = re.compile(r"\b(?:doi(?:t|vent)|devr(?:a|ont)|tenue?s?|convient)\b(?:(?!\b(?:demande|contact|attester|rendez)\b)[^.;:]){0,60}$", re.I)
_DOIT_ETRE = re.compile(r"[^.;:]{0,80}\b(?:doi(?:t|vent)|devr(?:a|ont))\s+(?:\w+ment\s+)?(?:etre|avoir lieu|se faire)\b", re.I)
_FAITE = re.compile(r"\b(?:avoir|ayant|aient|ait|ont|aura|auront|a|ete)\s+(?:(?!(?:une?|l[ae]s?|cette|sa|leur|de)\b)\w+\s+){0,2}$", re.I)   # « réputé avoir visité »
_ATTESTATION = re.compile(r"\b(?:attestation|certificat|justificatif)s?\s+de\s+$", re.I)
_A_JOINDRE = re.compile(r"\b(?:joi(?:gn|nd|nt)|fourni|remett|produi)", re.I)
_AUCUNE_AVANT = re.compile(r"\b(?:aucune\s+(?:\w+\s+){0,2}|pas\s+(?:(?!visit)\w+\s+){0,3}(?:de\s+|d.\s?))$", re.I)
_AUCUNE_APRES = re.compile(r"(?:\s+(?:du|de|des|sur)\s+(?:l[ae]s?\s+)?\w+)?\s*[:|–-]?\s*(?:sans objet|neant|non\b|aucune|(?-i:S(?:ans|ANS))(?=\s*(?:[\n|]|$)))"      # « Visite sur site | Sans », la case d'un tableau
                           r"|[^.;:,]{0,50}\bn(?:.est|e sera) pas (?:prevu|organis|programm|envisag|propos)", re.I)
_SAUF = re.compile(r"\b(?:autre|nouvelle|supplementaire|dehors|hors|apres|avant|individuelle|sans rendez|week|samedi|dimanche)\b", re.I)
# Devant un jour, dans sa phrase : ce qui en fait celui d'autre chose, ou celui de la visite. Un titre numéroté ouvre un autre sujet.
_AUTRE_JOUR = re.compile(r"\b(?:offres?|plis?|candidatures?|remises?|receptions?|depots?|questions?|renseignements?|publi\w+|demarrage|travaux"
                         r"|reglement|page|version|edition|decrets?|lois?|arretes?)\b")
_SON_JOUR = re.compile(r"\bvisit(?:e|es|er)\b|\b(?:aur(?:a|ont) lieu|fixee?s?|organis\w+|prevue?s?|programm\w+|rendez.vous|deroul\w+|dates?|creneaux?|possibles?)\b")
# « Il ne sera pas effectué de visites du 23/12 au 3/01 », « tous les jours sauf le 5 » : un jour sans visite. « Aucune visite sauf le 5 » : le seul.
_PAS_DE_VISITE = re.compile(
    r"\b(?:aucune\s+(?:\w+\s+){0,2}|pas\s+(?:(?!visit)\w+\s+){0,3}(?:de\s+|d.\s?))visites?\b"
    r"|\bvisites?\b[^.;:,]{0,40}\b(?:(?:ne\s|n.)\w+\s(?:pas|plus)\s(?:lieu|etre|assur|organis|effectu|realis|possib|programm)|suspendu|interrompu|impossible)")
_SAUF_CE_JOUR = re.compile(r"\b(?:sauf|exception|hormis|fermeture|fermee?s?|conges?)\b")
_FERMETURE = re.compile(r"\b(?:ferme(?:e|s|es|ture)?|conges?)\b")                      # « NOTA : le site est fermé du… », sous la visite
_SEULS_JOURS = re.compile(r"\b(?:sauf|exception|hormis|hors|dehors|autres?|que)\b")
_FIN_DE_PHRASE = re.compile(r"(?<!\bm)(?<!\bmme)[.!?;](?=\s)")
_TITRE = re.compile(r"\n\s{0,20}(?:(?i:article)\s+\d|\d{1,2}(?:\.\d{1,2})+(?!\d)|\d{1,2}\s?[.)–-]\s{0,3}[A-Z])")
# « Du lundi 1er au vendredi 12 février », « les 9 et 11 février » : ce qui précède le dernier jour écrit, quand il porte seul le mois.
_SEMAINE = r"(?:(?:\w+di|dimanche)\s+)?"
_JOUR_SEUL = (rf"{_SEMAINE}(\d\d?)(?:\s?er)?(?!\d)(?:\s+({'|'.join(_MONTHS_FR)})(?:\s+\d{{4}})?|\s?[/.-]\s?(\d\d?)(?:\s?[/.-]\s?\d{{2,4}})?)?"
              r"(?:\s+\(?inclus\)?|\s+(au\s+soir)|\s+au\s+matin)?")
_DEPUIS = re.compile(rf"\b(?:du|entre\s+le|a\s+partir\s+du|depuis\s+le)\s+{_JOUR_SEUL}\s+(?:au|et\s+le|jusqu.au)\s+{_SEMAINE}$")
_A_COMPTER_DE = re.compile(rf"\b(?:apres|depuis|a\s+partir\s+d|a\s+compter\s+d)(?:\s+l)?[eu]\s+{_SEMAINE}$")          # « aucune visite après le 15 » : le 15 reste possible
_ET_LES = re.compile(rf"(?<![\d./])((?:{_SEMAINE}\d\d?(?:\s?er)?\s*(?:,|/|\bet\b|\bou\b)\s*(?:(?:et|ou)\s+)?(?:les?\s+)?)+){_SEMAINE}$")
_AU_PLUS_TARD = re.compile(r"\b(?:avant|plus\s+tard|jusqu.au|limite|a\s+partir\s+du|a\s+compter\s+du)\b[^.;:]{0,20}$")     # une limite n'est pas un rendez-vous
_LIGNE_DE_JOUR = re.compile(rf"[^\S\n]*\n\s*(?:(?:[>•·▪➢*–-]|o(?=\s))\s*)?(?:(?:et|ou)\s+)?(?:(?:les?|au)\s+)?{_SEMAINE}")      # « > Le mardi », avant « 19 janvier »
# Après un jour, l'heure du rendez-vous et celles qui la suivent.
_AVANT_L_HEURE = re.compile(r"[\s,;:(–-]{0,4}(?:(?P<partir>a\s+partir\s+de\s+|des\s+)|a\s+|de\s+|entre\s+)?")
# « 9 h - 12 h » est une plage ; un tiret à la ligne ouvre le créneau suivant
_HEURE_SUIVANTE = re.compile(r"(?:(?P<plage>\s*(?:a|jusqu.a)\b|[^\S\n]*[–-])|\s*(?:,|/|\bet\b|\bou\b|\bpuis\b))\s*(?:a\s+)?")
_AU_CRENEAU_SUIVANT = re.compile(rf"[^\n]{{0,25}}\n[^\w\n]{{0,8}}{_SEMAINE}")
_APRES_LE_JOUR, _HEURES_MAX = 80, 4
_A_UNE_HEURE = re.compile(r"à \d\d?\u00a0h(?:\u00a0\d\d)?(?:(?:, | ou )\d\d?\u00a0h(?:\u00a0\d\d)?)*")
_INSCRIPTION = re.compile(r"\bs.inscri(?:re|r\w+|v\w+)\b(?![^.]{0,60}\b(?:plateforme|profil|place)\b)|\bsur (?:inscription|rendez.vous)\b|\binscription (?:prealable|obligatoire)"
                          r"|\b(?:prendre|prise de|convenir d.un|solliciter un) rendez.vous\b|\brendez.vous (?:prealable|a prendre)")
_CONSEILLEE = re.compile(r"\b(?:conseill|recommand|pr[eé]conis|souhaitable|(?:est|sont|fortement|vivement)\s+(?:\w+\s+)?souhait[eé]|incit[eé]|encourag|vivement\s+invit|fortement\s+invit)", re.I)
_PORTEE, _SUITE, _MENTIONS = 260, 500, 300        # en signes : de part et d'autre du mot, du mot à son jour ; mentions lues dans une pièce, au plus
FERME, _AFFIRME = 5, 2                             # « obligatoire » ; la phrase dit un statut, pas seulement qu'il y a une visite


class Visite(NamedTuple):
    """Ce que dit une phrase : son statut, de 0 (un sommaire) à 5 (« obligatoire ») s'il est net, sa place dans le texte, ses mots, sans accents, et
    ceux d'avant « visite »."""
    statut: str
    net: int
    debut: int
    fin: int
    phrase: str
    avant: str


def d_un_marche_a_venir(phrase: str) -> bool:
    return bool(A_VENIR.search(_strip_accents(phrase)))


def _statut(mot: str, avant: str, apres: str) -> Optional[tuple[str, int]]:
    """De ce qui précède et de ce qui suit « visite » dans sa phrase."""
    phrase, si = avant + mot + apres, _CONDITION.search(avant)
    aucune = _AUCUNE_AVANT.search(avant) or _AUCUNE_APRES.match(apres)
    sans = _NIE.sub(" ", apres)                                                 # « n'est pas obligatoire pour le lot 1 mais obligatoire pour le lot 2 »
    adjectif, obligation, sanction = _ADJECTIF.search(sans), _OBLIGATION_DE.search(_NIE.sub(" ", avant)), _SANCTION.search(phrase)
    if not si and not aucune and (
            adjectif and not _AUTRE_SUJET.search(sans[:adjectif.start()]) or obligation
            or sanction and _MANQUE.search(phrase[:sanction.end()]) and not _MANQUE.search(phrase[len(avant):sanction.start()])):
        return "obligatoire", FERME
    if _FAITE.search(avant) and mot.lower() != "visiter":
        return ("obligatoire", 3) if _IL_FAUT.search(avant) else None
    if _NIE.search(phrase) or _LIBRE.search(phrase) or aucune and (adjectif or obligation):
        return "facultative", 4
    if not si and (_IL_FAUT.search(avant) or _DOIT_ETRE.match(apres) or _ATTESTATION.search(avant) and _A_JOINDRE.search(phrase)):
        return "obligatoire", 3
    if aucune and not _SAUF.search(phrase):
        return "aucune", 2
    return "facultative", 0 if "...." in apres else 1


def _phrases(texte: str, reglement: bool = True) -> Iterator[Visite]:
    texte = retenues(texte)
    for m in islice(_VISITE.finditer(texte), _MENTIONS):
        avant, apres = _strip_accents(texte[max(0, m.start() - _PORTEE):m.start()]), _strip_accents(texte[m.start():m.end() + _PORTEE])
        avant = avant[max((fin.end() for fin in _FIN.finditer(avant)), default=0):]
        suite = _FIN.search(apres)
        apres = apres[m.end() - m.start():suite.end() if suite else None]
        if (_AUTRE_AVANT.search(avant) or _AUTRE_APRES.match(apres)        # ensuite : « le titulaire devra se rendre sur place »
                or not (reglement and m[0][0] in "vV" or _CANDIDAT.search(avant + apres))):
            continue
        lu = _statut(m[0], avant, apres)
        if lu and not (d_un_marche_a_venir(avant + apres) and not (reglement and lu[0] == "obligatoire")):
            yield Visite(*lu, m.start(), m.end() + min(len(apres), 120), avant + m[0] + apres, avant)


def lire(texte: str, reglement: bool = True) -> Optional[Visite]:
    """Ce que cette pièce dit de la visite du site ; None si elle n'en parle pas. Hors du règlement, seule compte celle qu'on y dit
    obligatoire pour remettre une offre : un cahier des clauses parle aussi des visites du chantier."""
    lue = max(_phrases(texte, reglement), key=lambda v: (v.net, bool(_CONSEILLEE.search(v.phrase))), default=None)      # le titre ne la conseille pas
    return lue if reglement or lue and lue.net == FERME else None


class Jours(NamedTuple):
    """Les jours où le règlement propose la visite : chacun, ou le premier et le dernier d'une `periode`."""
    dates: tuple[date, ...] = ()
    periode: bool = False


def jours(texte: str, remise: Optional[date] = None) -> Iterator[tuple[date, int, int]]:
    """Les jours où ce règlement dit la visite du site, avant la remise des offres, et leur place dans le texte."""
    return ((jour, debut, fin) for jour, debut, fin, _, sans in _jours_ecrits(texte, remise) if not sans)


def sans_visite(texte: str, remise: Optional[date] = None) -> tuple[tuple[date, date], ...]:
    """Les jours où ce texte dit qu'aucune visite n'aura lieu, chacun par son premier et son dernier : « du 23/12 inclus au 3/01 inclus »."""
    lus: dict[tuple[date, date], tuple[date, date]] = {}
    for jour, place, fin, devant, sans in _jours_ecrits(texte, remise):
        if sans and (debut := _depuis(devant, jour)):
            # « fermé du 18 au soir jusqu'au 4 au matin » : du 19 au 3. Le règlement ne précise le matin qu'une fois sur deux.
            rouvre = re.search(re.escape(texte[place:fin]) + r"\s+au\s+matin\b", texte)
            lus[debut, jour] = (debut + timedelta(days=bool(_DEPUIS.search(devant)[4])), jour - timedelta(days=bool(rouvre)))
        elif sans and not _A_COMPTER_DE.search(devant):
            lus |= {(j, j): (j, j) for j in _ecrits_ensemble(devant, jour)}
    return tuple(sorted(dits for (a, b), dits in lus.items() if dits[0] <= dits[1] and not any(c <= a and b <= d and (a, b) != (c, d) for c, d in lus)))


def jours_fermes(details: str, pieces: Collection, remise: Optional[date] = None) -> set[date]:
    """Les jours que l'analyse ou le règlement n'écrivent que pour dire une fermeture : « fermé du 18/12 au soir » ne propose pas le 18."""
    textes = (f"Visite : {details}", *(p.extracted_text or "" for p in pieces if p.type in types_portant("rc")))
    ecrits = {(jour, sans) for texte in textes for jour, _, _, _, sans in _jours_ecrits(texte, remise)}
    return {jour for jour, sans in ecrits if sans and (jour, False) not in ecrits}


def sans_visite_au_reglement(pieces: Collection, remise: Optional[date] = None) -> tuple[tuple[date, date], ...]:
    """Ceux du règlement ; de deux, le plus récent parle seul."""
    return next((lus for p in recentes_d_abord(pieces) if p.type in types_portant("rc") and not (p.extracted_text or "").startswith(TEXTE_PROVISOIRE)
                 and (lus := sans_visite(p.extracted_text or "", remise))), ())


def proposes_au_reglement(pieces: Collection, remise: Optional[date] = None, jour: Optional[date] = None) -> Jours:
    """Les jours proposés par le règlement ; aucun s'il ne donne pas celui qu'on connaît déjà (`jour`)."""
    for p in pieces:
        if p.type in types_portant("rc") and not (p.extracted_text or "").startswith(TEXTE_PROVISOIRE):
            lus = proposes(p.extracted_text or "", remise)
            if len(lus.dates) > 1 and (jour is None or (lus.dates[0] <= jour <= lus.dates[1] if lus.periode else jour in lus.dates)):
                return lus
    return Jours()


_EN_PLUS = re.compile(r"\bvisites?\s+(?:\w+\s+){0,2}(?:complementaire|supplementaire|additionnelle)s?\b|\b(?:date|jour|creneau|creneaux)s?\s+(?:de\s+visites?\s+)?(?:complementaire|supplementaire)s?\b")


def s_ajoutent(passage: str, pieces: Collection, remise: Optional[date] = None) -> tuple[date, ...]:
    """Les jours du règlement, quand l'acheteur en ouvre un de plus : « une visite complémentaire est possible le lundi 14 décembre » ne retire pas
    les deux premiers, et qui les a faits n'a rien à refaire."""
    if not _EN_PLUS.search(_strip_accents(passage).lower()):
        return ()
    lus = next((lus for p in recentes_d_abord(pieces) if p.type in types_portant("rc") and not (p.extracted_text or "").startswith(TEXTE_PROVISOIRE)
                and (lus := proposes(p.extracted_text or "", remise)).dates), Jours())
    return () if lus.periode else lus.dates


def proposes(texte: str, remise: Optional[date] = None) -> Jours:
    """Tous les jours proposés : « jeudi 11 juillet ou jeudi 18 juillet », « les 9 et 11 février », « du lundi 1er au vendredi 12 février ». N'en
    montrer qu'un ferait croire la visite manquée le lendemain. Une date limite pour la faire n'en est pas un."""
    dates: set[date] = set()
    for jour, _, _, devant, sans in _jours_ecrits(texte, remise):
        if sans:
            continue
        if debut := _depuis(devant, jour):
            return Jours((debut, jour), periode=True)
        if _AU_PLUS_TARD.search(devant):
            continue
        dates |= _ecrits_ensemble(devant, jour)
    return Jours(tuple(sorted(dates)))


def heures(texte: str, remise: Optional[date] = None) -> dict[date, str]:
    """L'heure écrite après chaque jour de visite : « à 14 h », « de 9 h à 12 h », « à 10 h ou 14 h ». Un jour répété d'une ligne à l'autre, un
    créneau par ligne, les dit tous. Rien pour un jour que le règlement écrit ailleurs avec une autre heure : l'écran renvoie au passage."""
    ecrits = {}                 # par place : la même ligne se lit depuis chaque « visite » qui la précède
    for jour, debut, fin, devant, sans in _jours_ecrits(texte, remise):
        zone = _strip_accents(texte[debut:fin + _APRES_LE_JOUR]).lower()
        if not sans and (ecrit := _JOUR.search(zone)) and (dite := _heure_dite(zone, ecrit.end())):
            ecrits[debut] = jour, fin, dite, _ecrits_ensemble(devant, jour)
    lues: dict[date, list[str]] = {}
    precedent = None
    for debut, (jour, fin, dite, ensemble) in sorted(ecrits.items()):
        suite = bool(precedent and precedent[0] == jour and _AU_CRENEAU_SUIVANT.fullmatch(_strip_accents(texte[precedent[1]:debut]).lower()))
        for j in ensemble:
            dites = lues.setdefault(j, [])
            if suite and dites and all(_A_UNE_HEURE.fullmatch(d) for d in (dites[-1], dite)):
                dites[-1] = " ou ".join((dites[-1].replace(" ou ", ", "), dite[2:]))
            elif dite not in dites:
                dites.append(dite)
        precedent = jour, fin
    return {jour: dites[0] for jour, dites in lues.items() if len(dites) == 1}


def _heure_dite(suite: str, apres: int) -> Optional[str]:
    avant = _AVANT_L_HEURE.match(suite, apres)
    m, dites, plage = _HEURE.match(suite, avant.end()), [], False
    while m and (heure := _heure_ecrite(m)) and len(dites) < _HEURES_MAX:
        h, minutes = heure.split("h")
        dites.append(f"{h}\u00a0h" if minutes == "00" else f"{h}\u00a0h\u00a0{minutes}")
        lien = _HEURE_SUIVANTE.match(suite, m.end())
        plage = plage or bool(lien and lien["plage"])
        m = lien and _HEURE.match(suite, lien.end())
    if not dites or plage and len(dites) != 2:
        return None
    if plage:
        return f"de {dites[0]} à {dites[1]}"
    return ("à partir de " if avant["partir"] else "à ") + " ou ".join(filter(None, (", ".join(dites[:-1]), dites[-1])))


def heures_au_reglement(pieces: Collection, remise: Optional[date], jours_dits: Collection[date]) -> dict[date, str]:
    """Celles des jours retenus, au premier règlement qui en donne une."""
    for p in pieces:
        if p.type in types_portant("rc") and not (p.extracted_text or "").startswith(TEXTE_PROVISOIRE):
            if lues := {jour: dite for jour, dite in heures(p.extracted_text or "", remise).items() if jour in jours_dits}:
                return lues
    return {}


def sur_inscription(pieces: Collection) -> bool:
    """Le règlement ne laisse pas venir sans prévenir : « s'inscriront au préalable », « sur rendez-vous »."""
    for p in pieces:
        if p.type in types_portant("rc") and not (p.extracted_text or "").startswith(TEXTE_PROVISOIRE):
            texte = retenues(p.extracted_text or "")
            for v in _phrases(texte):
                suite = _strip_accents(texte[v.debut:v.debut + _SUITE])
                titre = _TITRE.search(suite)
                if _INSCRIPTION.search(v.avant.lower() + suite[:titre.start() if titre else None].lower()):
                    return True
    return False


def _ecrits_ensemble(devant: str, jour: date) -> set[date]:
    """« Les 9, 11 et 18 février » : le 18, et ceux qui le précèdent."""
    avant = _ET_LES.search(_JOUR.sub("§", devant))             # « le jeudi 04/02 et le mardi 09/02 » : le 04/02 s'est déjà lu, ce n'est ni le 4 ni le 2
    return {jour, *(d for n in re.findall(r"\d+", avant[1] if avant else "") if (d := _meme_mois(jour, n)) and d < jour)}


def _depuis(devant: str, jour: date) -> Optional[date]:
    """Le premier jour de la période que `jour` termine."""
    m = _DEPUIS.search(devant)
    debut = m and _meme_mois(jour, m[1], _MONTHS_FR.get(m[2]) or int(m[3] or 0))
    return debut if debut and debut < jour else None


def _meme_mois(jour: date, numero: str, mois: Optional[int] = None) -> Optional[date]:
    """Le « 11 » de « les 11 et 18 juillet » ; le « 28 décembre » de « du 28 décembre au 8 janvier » est de l'année d'avant."""
    mois = mois or jour.month
    try:
        return jour.replace(jour.year - (mois > jour.month), mois, int(numero))
    except ValueError:
        return None


def _jours_ecrits(texte: str, remise: Optional[date]) -> Iterator[tuple[date, int, int, str, bool]]:
    """Chaque jour écrit près de « visite », sa place, ce qui le précède dans sa phrase, et si c'est un jour sans visite."""
    texte = retenues(texte)
    for v in _phrases(texte):
        suite = _strip_accents(texte[v.debut:v.debut + _SUITE])
        titre = _TITRE.search(suite)
        suite = suite[:titre.start() if titre else None].lower()
        fins, liste = [0, *(fin.end() for fin in _FIN_DE_PHRASE.finditer(suite))], None
        for m in _JOUR.finditer(suite):
            phrase = max(fin for fin in fins if fin <= m.start())
            suivante = min((fin for fin in fins if fin >= m.end()), default=len(suite))
            devant = suite[phrase:m.start()]
            dite = devant if phrase else v.avant.lower() + devant
            if liste and phrase == liste[0] and _LIGNE_DE_JOUR.fullmatch(devant) and not _AUTRE_JOUR.search(suite, m.end(), suivante):
                devant, dite = liste[1:]                    # « > Le jeudi 14 à 14 h. > Le mardi 19 à 14 h » : le point ne finit pas la liste
            jour = jour_avant(suite, m, remise)
            if jour and (remise is None or jour < remise) and (_SON_JOUR.search(devant) or _FERMETURE.search(devant)) and not _AUTRE_JOUR.search(devant):
                yield jour, v.debut + m.start(), v.debut + m.end(), devant, _sans(dite)
                liste = (suivante, devant, dite)


def _sans(dite: str) -> bool:
    return not _SEULS_JOURS.search(dite) if _PAS_DE_VISITE.search(dite) else bool(_SAUF_CE_JOUR.search(dite))


class Reglement(NamedTuple):
    """Ce que le règlement écrit de la visite qu'une autre pièce impose : « conseillée », « facultative » ou « aucune ». `exigee_pour` : les seuls
    lots pour qui il l'exige."""
    dit: str
    source: dict
    exigee_pour: tuple[str, ...] = ()


class Dossier(NamedTuple):
    lue: Optional[Visite] = None
    jour: Optional[date] = None
    source: Optional[dict] = None
    reglement: Optional[Reglement] = None


def _lues(pieces: Collection, porteuses: Collection, reglement: bool) -> list[tuple[Visite, str, str]]:
    return [(lue, p.file_name, p.extracted_text) for p in pieces
            if p.type in porteuses and not (p.extracted_text or "").startswith(TEXTE_PROVISOIRE) and (lue := lire(p.extracted_text or "", reglement))]


def _source(nom: str, texte: str, debut: int, fin: int) -> dict:
    return {"document": nom, "page": None, "excerpt": _excerpt_around(texte, debut, fin)}


def conseillee(lue: Visite) -> bool:
    return lue.statut == "facultative" and bool(_CONSEILLEE.search(lue.phrase))


# « Il n'est pas imposé de visite sur site. Toutefois, elle est recommandée pour les lots 01 – terrassements et 02 – gros œuvre : »
_ELLE_EST_CONSEILLEE = re.compile(r"\b(?:toutefois|cependant|neanmoins|mais)\b[\s,]{0,4}(?:elle|celle-ci|cette\s+visite|une\s+visite|la\s+visite)\s+(?:est|reste|demeure)\s+(?:\w+\s+){0,2}"
                                  r"(?:conseill|recommand|preconis|souhait)[^.;:]{0,240}")
_UN_DES_LOTS = re.compile(r"(?:\blots?\s*(?:n\s?[°o]\s?)?|\bet\s+|,\s*)0?(\d{1,2})\b")      # « les lots 01 – terrassements et lot 02 »


def conseillee_ensuite(pieces: Collection, lot: Optional[str]) -> Optional[dict]:
    """La phrase qui, juste après celle qui laisse la visite libre, la recommande à ce lot, ou à tous ; None s'il n'y en a pas."""
    numero = next(iter(lots_cites(lot or "")), None)
    for lue, nom, texte in _lues(recentes_d_abord(pieces), types_portant("rc"), True):
        suite = _ELLE_EST_CONSEILLEE.search(_strip_accents(texte[lue.debut:lue.fin + _PORTEE].lower())) if lue.statut == "facultative" else None
        lots = {*lots_cites(suite[0]), *_UN_DES_LOTS.findall(suite[0])} if suite else set()
        if suite and (numero in lots or not re.search(r"\blots?\b", suite[0])):
            return _source(nom, texte, lue.debut + suite.start(), lue.debut + suite.end())
    return None


def du_dossier(pieces: Collection, remise: Optional[date] = None, jour: Optional[date] = None, au_reglement_seul: bool = False, lot: Optional[str] = None) -> Dossier:
    """Ce que le dossier dit de la visite, son jour (`jour` s'il est déjà connu et que le texte le dit, dans son année), et sa source, écrite
    comme celle d'un champ critique : le passage du jour, sinon la phrase. Le règlement parle d'abord (de deux, le plus récent), sauf si une autre pièce exige la visite et
    pas lui : la source est alors ce qui l'exige, et `reglement` ce qu'il en écrit, s'il l'écrit. `au_reglement_seul` : les autres pièces ne
    l'exigent que d'autres lots (`pour_d_autres_lots`). `lot` : un règlement qui ne l'exige que pour d'autres ne l'exige pas de lui."""
    pieces = recentes_d_abord(pieces)
    au_reglement = _lues(pieces, types_portant("rc"), True)
    ailleurs = None if au_reglement_seul else pour_d_autres_lots([p for p in pieces if p.type in types_portant("rc")], lot)
    au_reglement_suffit = au_reglement_seul or not ailleurs and any(lue.statut == "obligatoire" for lue, *_ in au_reglement)
    exigee = [] if au_reglement_suffit else _lues(pieces, types_portant("ccap", "cctp", TYPE_AE), False)
    if not (lues := exigee or au_reglement):
        return Dossier()
    dits = [(j, debut, fin, nom, texte) for _, nom, texte in au_reglement + exigee for j, debut, fin in jours(texte, remise)
            if jour is None or (j.month, j.day) == (jour.month, jour.day)]
    lue, nom, texte = max(lues, key=lambda l: l[0].net)
    lu = dits[0][0] if dits else None
    if not (exigee and au_reglement):
        return Dossier(lue, lu, _source(*dits[0][3:], *dits[0][1:3]) if dits else _source(nom, texte, lue.debut, lue.fin))
    if ailleurs:
        return Dossier(lue, lu, _source(nom, texte, lue.debut, lue.fin),
                       Reglement("conseillée" if ailleurs.conseillee else "facultative", ailleurs.source, tuple(ailleurs.lots)))
    rc, nom_rc, texte_rc = max(au_reglement, key=lambda l: l[0].net)
    dit = "aucune" if rc.statut == "aucune" else "conseillée" if conseillee(rc) else "facultative"
    return Dossier(lue, lu, _source(nom, texte, lue.debut, lue.fin),
                   Reglement(dit, _source(nom_rc, texte_rc, rc.debut, rc.fin)) if rc.net >= _AFFIRME else None)


# ── Ce que l'acheteur répond aux candidats ──────────────────────────────────────

class Reponse(NamedTuple):
    """« La visite est très fortement recommandée pour les lots suivants et impactera fortement la note finale » : ce qu'un additif dit de la
    visite, pour un lot. `compte` : la faire, ou non, entre dans l'analyse des offres."""
    statut: str
    conseillee: bool
    compte: bool
    source: dict


_LOTS_SUIVANTS, _AUTRES_LOTS = re.compile(r"\blots?(?:\s+suivants?\b|(?=\s*:?\s*$))"), re.compile(r"\bautres\s+lots\b")
_LIGNES_D_UNE_LISTE, _LIGNES_D_UN_BAS_DE_PAGE = 80, 5
_CONSEIL = r"\b(?:conseill|recommand|preconis|souhait)"
_AUX_AUTRES, _SOUS_LA_LISTE = re.compile(rf"{_CONSEIL}[^.;:]{{0,60}}\bautres\s+lots\b|\bautres\s+lots\b[^.;:]{{0,80}}{_CONSEIL}", re.I), 1500
_LIGNE_DE_LOT, _UN_MOT = re.compile(r"[^\w\n]{0,8}lots?(?![^\W\d_])[^\n]*", re.I), re.compile(r"\w")      # une puce restée seule ne finit pas la liste
_ENTRE_EN_COMPTE = re.compile(r"\b(?:note|notation|notee?s?|criteres?|jugement|analyse|classement|appreciation)\b")
_SANS_EFFET = re.compile(r"\b(?:sans|aucune?|pas|ni|n')\b[^.;:]{0,40}\b(?:note|notation|notee?s?|criteres?|jugement|analyse|classement|appreciation|incidence|impact)\b")
# « La visite est très fortement recommandée », « Les visites ne sont pas obligatoires » ; ni « lors de la visite, … », ni une question.
_SON_STATUT = re.compile(rf"\bvisites?\b[^.;:?,]{{0,60}}?\b(?:est|sont|reste\w*|demeure\w*|sera|seront)\b[^.;:?,]{{0,40}}\b(?:conseill|recommand|preconis|facultati|optionnel|{_OBLIGE}\b)", re.I)


def reponse_de_l_acheteur(pieces: Collection, lot: Optional[str]) -> Optional[Reponse]:
    """Ce que le plus récent des additifs qui en parle répond de la visite, pour ce lot (« lot3 » ; None : tout le dossier, la phrase la plus
    exigeante). Il répond à un candidat que le règlement laissait dans le doute."""
    numero = next(iter(lots_cites(lot or "")), None)
    for piece in recentes_d_abord([p for p in pieces if p.type == TYPE_ADDITIF]):
        texte = piece.extracted_text or ""
        dites = [(lue, _ses_lots(texte, lue)) for lue in _phrases(texte) if _SON_STATUT.search(lue.phrase) and not lue.phrase.rstrip(" »\"").endswith("?")]
        nommes = set().union(*(lots for _, lots in dites if lots))
        siennes = [lue for lue, lots in dites if numero is None or lots is None or numero in lots or not lots and numero not in nommes]
        if siennes:
            rendues = [_repondue(piece.file_name, texte, lue) for lue in siennes]
            return max(rendues, key=lambda r: (r.statut == "obligatoire", r.conseillee, r.compte))
    return None


def _ses_lots(texte: str, lue: Visite) -> Optional[set[str]]:
    """Les lots à qui s'adresse cette phrase ; un ensemble vide : « les autres lots » ; None : tous."""
    phrase = lue.phrase.lower()
    if _AUTRES_LOTS.search(phrase):
        return set()
    if dessus := _lots_au_dessus(texte, lue):
        return dessus | set(lots_cites(phrase))
    if not (suivants := _LOTS_SUIVANTS.search(phrase)):
        return set(lots_cites(phrase)) or None
    lots: set[str] = set()
    debut = lue.debut - len(lue.avant) + suivants.end()
    for ligne in texte[debut:].split("\n")[1:]:
        if _UN_MOT.search(ligne) and not _LIGNE_DE_LOT.match(ligne):
            break
        lots.update(lots_cites(ligne)[:1])
    return lots or set(lots_cites(phrase)) or None


def _lots_au_dessus(texte: str, lue: Visite) -> set[str]:
    """« Les entreprises des lots suivants : / - Lot n°01 / - Lot n°02 / devront obligatoirement effectuer une visite » : la phrase commence à la
    dernière puce, les autres lots sont au-dessus d'elle."""
    if not _LIGNE_DE_LOT.match(lue.avant.lstrip()):
        return set()
    lots: set[str] = set()
    for ligne in reversed(texte[:lue.debut - len(lue.avant)].split("\n")[-_LIGNES_D_UNE_LISTE:]):
        if _UN_MOT.search(ligne) and not _LIGNE_DE_LOT.match(ligne):
            break
        lots.update(lots_cites(ligne)[:1])
    return lots


class AutresLots(NamedTuple):
    """« Il est obligatoire de faire une visite des lieux pour les lots : LOT 01, LOT 02… » : ceux-là, et la phrase qui les dit. `conseillee` :
    « … et fortement recommandée pour les autres lots », sous la liste."""
    lots: list[str]
    source: dict
    conseillee: bool = False


def pour_d_autres_lots(pieces: Collection, lot: Optional[str]) -> Optional[AutresLots]:
    """Les lots pour qui le règlement, ou un cahier commun à tous, exige la visite, si ce n'est jamais celui-ci. Dans le doute, rien : une phrase
    qui l'exige sans dire pour qui, le cahier de ce lot qui l'exige aussi, et elle reste obligatoire."""
    numero = next(iter(lots_cites(lot or "")), None)
    if numero is None:
        return None
    exigences = _exigences(pieces, types_portant("rc"), True) + _exigences(pieces, types_portant("ccap", "cctp", TYPE_AE), False)
    siens = {numero, numero.rstrip(ascii_lowercase)}
    if not exigences or any(not lots or siens & {n for dit in lots for n in (dit, dit.rstrip(ascii_lowercase))} for *_, lots in exigences):
        return None
    phrase, piece, _ = exigences[0]
    return AutresLots(sorted(set().union(*(lots for *_, lots in exigences)), key=lambda n: (int(n.rstrip(ascii_lowercase)), n)),
                      _source(piece.file_name, piece.extracted_text, phrase.debut, phrase.fin),
                      any(_AUX_AUTRES.search(_strip_accents(p.extracted_text[v.debut:v.debut + _SOUS_LA_LISTE])) for v, p, _ in exigences))


def _exigences(pieces: Collection, porteuses: Collection, reglement: bool) -> list[tuple[Visite, object, Optional[set[str]]]]:
    """Chaque phrase qui exige la visite, et les lots qu'elle nomme ; le cahier d'un lot ne parle que de lui."""
    return [(v, p, _lots_enumeres(p.extracted_text, v) if reglement or est_commune(getattr(p, "related_lots", None)) else None)
            for p in pieces if p.type in porteuses and not (p.extracted_text or "").startswith(TEXTE_PROVISOIRE)
            for v in _phrases(p.extracted_text or "", reglement) if v.statut == "obligatoire" and (reglement or v.net == FERME)]


def _lots_enumeres(texte: str, lue: Visite) -> Optional[set[str]]:
    """Comme `_ses_lots`, et jusqu'au bout d'une liste que coupe un bas de page : ceux de la page suivante ne sont pas dispensés."""
    lots, suivants = _ses_lots(texte, lue), _LOTS_SUIVANTS.search(lue.phrase.lower())
    if not lots or not suivants:
        return lots
    silence = 0
    for ligne in texte[lue.debut - len(lue.avant) + suivants.end():].split("\n")[1:_LIGNES_D_UNE_LISTE]:
        if _LIGNE_DE_LOT.match(ligne):
            lots, silence = lots | set(lots_cites(ligne)[:1]), 0
        elif _UN_MOT.search(ligne):
            silence += 1
        if silence > _LIGNES_D_UN_BAS_DE_PAGE:
            break
    return lots


def _repondue(nom: str, texte: str, lue: Visite) -> Reponse:
    phrase = lue.phrase.lower()
    return Reponse(lue.statut, bool(_CONSEILLEE.search(phrase)), bool(_ENTRE_EN_COMPTE.search(phrase) and not _SANS_EFFET.search(phrase)),
                   _source(nom, texte, lue.debut, lue.fin))
