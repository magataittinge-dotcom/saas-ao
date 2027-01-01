"""La date limite des questions à l'acheteur, lue dans le règlement sans l'IA.

Elle y est écrite en jour (« les questions parviennent au plus tard le 12/03/2027 ») ou comptée depuis la remise (« … 10 jours avant la date
limite de réception des offres »). Les mêmes mots, dans la même page, disent jusqu'à quand l'acheteur répond, modifie le dossier, fait visiter
ou reçoit les offres : chaque délai est lu dans sa phrase, et ne compte que s'il est celui des questions. Quand le règlement ne donne que le
délai de réponse de l'acheteur, il est rendu pour ce qu'il est (`reponse_acheteur`).

Jamais de date inventée : ce qui ne se compte pas sans deviner (jours ouvrés, ouvrables ou francs, remise inconnue) est « à vérifier », avec
sa phrase. L'article R2132-6 du Code de la commande publique fait répondre l'acheteur six jours au plus tard avant la remise aux demandes
reçues en temps utile ; une date plus précoce, écrite au règlement, l'emporte (`RAPPEL_REGLE`)."""
import re
from collections.abc import Iterable, Iterator
from datetime import date, timedelta
from itertools import islice
from typing import NamedTuple, Optional

from models.project import TEXTE_PROVISOIRE
from services.critical_fields import _HEURE, _MONTHS_FR, _heure_ecrite, _position_d_origine, _strip_accents
from services.options_cochees import retenues
from services.remise import SEMAINE, _JOUR, _est_le, jour_avant
from services.titre_de_piece import page_du_rang
from services.visite import fin_de_phrase

RAPPEL_REGLE = (
    "Le Code de la commande publique (article R2132-6) prévoit que l'acheteur répond aux demandes de renseignements "
    "complémentaires faites en temps utile six jours au plus tard avant l'échéance du dépôt des offres. "
    "Si le règlement de la consultation fixe une date plus précoce pour les questions, c'est celle-ci qu'il faut respecter."
)
_UNITES = ("un", "deux", "trois", "quatre", "cinq", "six", "sept", "huit", "neuf", "dix", "onze", "douze", "treize", "quatorze", "quinze", "seize",
           "dix-sept", "dix-huit", "dix-neuf", "vingt", "vingt et un", "vingt-deux", "vingt-trois", "vingt-quatre", "vingt-cinq", "vingt-six",
           "vingt-sept", "vingt-huit", "vingt-neuf", "trente")
NOMBRES = {mot: n for n, mot in enumerate(_UNITES, 1)} | {"une": 1, "vingt-et-un": 21}
_JOUR_DE_SEMAINE = rf"(?:{'|'.join(SEMAINE)})"

# La remise des offres, d'où un délai se compte ; ni celle d'un chantier, ni celle des questions.
_OFFRES = r"(?:offres?|plis?|candidatures?|propositions?|soumissions?|projets|reponses?|dossiers?|consultation)"
_AILLEURS = (r"(?:travaux|chantiers?|visites?|livraisons?|demarrage|commencement|execution|paiements?|factures?|interventions?|garantie|reunions?"
             r"|questions?|ouverture|validite)")
_REMISE = (
    r"(?:(?:la|le|les|ladite|cette)\s+|l.\s?)?(?:meme\s+)?(?:(?:dates?|jour|heures?|terme|fin|limites?|delais?|remises?|receptions?|depots?|echeances?"
    rf"|clotures?|expiration)\b(?:(?!\b{_AILLEURS}\b)[^.;:,]){{0,120}}?\b{_OFFRES}\b"
    r"|(?:date(?:\s+et\s+(?:l.\s?)?heure)?\s+limites?(?:\s+(?:de|pour)\s+(?:(?:la|leur)\s+)?(?:remise|reception|depot))?"
    r"|(?:date\s+(?:de\s+|d.\s?))?(?:echeance|cloture)|(?:(?<=ette )|(?<=dite )|(?<=meme ))date)\b(?!\s+(?:de|d.|du|des|pour|fixee?)\b)|dlro\b)")
_DELAI = (
    rf"(?:(?<![\w-])|(?<=[\s(])\()(?P<n>\d{{1,3}}|{'|'.join(sorted(NOMBRES, key=len, reverse=True))})(?:\s?(?:i?eme|e)\b)?"
    r"(?:\s*\([\w\s-]{1,20}\)|\s?\))?\s*(?P<unite>jours?|semaines?|heures?|h)\b"
    r"(?P<precision>(?:[\s,(]+(?:calendaires?|ouvres?|ouvrables?|francs?|pleins?|au\s+plus\s+tard|au\s+moins|au\s+minimum|minimum|maximum)\b[,)]?){0,4})")
_RELATIVE = re.compile(rf"{_DELAI}\s+(?:avant|preced[ae]nt)\s+{_REMISE}")
_UNE = r"(?:(?:la|cette|sa|leur|chaque|une|toute)\s+)?"
_AVANT_LA_VISITE = re.compile(rf"{_DELAI}\s+(?:avant|preced[ae]nt)\s+(?:{_UNE}(?:date|jour|venue)\s+(?:(?:prevue?|fixee?|retenue?|choisie?|souhaitee?)\s+)?(?:de|pour)\s+)?{_UNE}visites?\b")

# Ce que nomme une phrase : une question, la réponse, un renseignement (demandé ou donné, selon le verbe), ou autre chose.
_COMPLEMENT = r"(?:renseign|inform|precis|eclairc|complement|clarif|explic|detail|document)\w*(?:\s+(?:complementaires?|supplementaires?))?"
_DES_CANDIDATS = r"(?:candidat|entreprise|soumission|concurrent|operateur)"
_DE = r"\s+(?:ecrites?\s+)?(?:de|d.|du|des)\s*"
_SUJET = re.compile(
    rf"(?P<autre>\bdemandes?{_DE}(?!{_COMPLEMENT}|{_DES_CANDIDATS})\w+|\bmodif\w+|\brectifi\w+|\bse reserve\w*|\bvisit(?:e|es|er)\b|\breunions?\b"
    r"|\bnegociations?\b|\bechantillons?\b|\bmaquettes?\b|\b(?:offres?|plis?|candidatures?|propositions?)\b)"
    r"|(?P<reponse>\brepon(?:ses?|d\w*)\b)"
    rf"|(?P<question>\b(?:questions?|questionnements?|interrogations?|observations?)\b|\bdemandes?{_DE}{_COMPLEMENT}"
    rf"|\b(?:demandes|(?<!\ba )(?:la|une|toute|cette|leur|sa|chaque|aucune|votre)\s+(?:\w+\s+)?demande)\b(?!{_DE}(?:(?:la|une)\s+)?(?:visit|rendez)))"
    r"|(?P<renseignement>\brenseignements?\b|\b(?:informations?|precisions?|eclaircissements?|complements?)\b)")
_VERBE = re.compile(
    r"\b(?:est|sont|ser(?:a|ont)|serai(?:t|ent)|doi(?:t|vent)|devr(?:a|ont)|peu(?:t|vent)|pourr(?:a|ont)|ont|aur(?:a|ont)|aient"
    r"|(?:pos|adress|envoy|formul|depos|sollicit|demand|communiqu|publi|apport)er(?:a|ont)?|(?:pos|adress|envoi|formul|depos|sollicit|demand)ent"
    r"|transmett(?:re|ent|ra|ront)|fourni(?:r|ra|ssent)|remett(?:re|ent)|obtenir|parven(?:ir|iennent)|parvien(?:nent|dront|dra)|interven(?:ir|iennent)"
    r"|intervien(?:t|dra|dront)|fai(?:t|re)|font|feront|visiter|enverra)\b")
_OBJET = re.compile(r"(?:\W|\b(?:leurs?|toutes?|ses|des|les|une?|la|l|de|d|eventuelles?|aucune|ces|cette|sa|vos|votre|objet)\b)*")
_COUPE = re.compile(rf"[,:()]|{_VERBE.pattern}")
_POSEE = re.compile(r"\b(?:posee|recue|parvenue|formulee|transmise|adressee|envoyee|deposee|faite|emise|presentee|arrivee|enregistree|exprimee|soumise)s?\b")
_DONNE = re.compile(r"(?<!\bs.)\b(?:communiqu|envoy|enverr|fourni|transm|adress|donn|publi|diffus|apport|remis)\w*|\bmis(?:es?)? en ligne\b")
# Le candidat agit : le renseignement est demandé, il n'est pas donné.
_AGIT = re.compile(
    rf"\b(?:{_DES_CANDIDATS}\w*(?:\s+economiques?)?|ils?)\s+(?:\w+\s+){{0,4}}?"
    r"(?:doi|devr|peu|pourr|adress|transm|envo|fer|fon|sollicit|demand|formul|pos|souhait|desir)"
    r"|\b(?:adress|envoy|transm)\w*\s+(?:\w+\s+){0,2}?(?:au|a l.|a la)\s*(?:acheteur|pouvoir|maitr|mairie|service|personne)")
# Devant un jour : ce qui en fait une limite.
_MOIS = "|".join(_MONTHS_FR)
_AU_PLUS_TARD = re.compile(
    rf"\b(?:au plus tard|avant|jusqu.au?|d.ici|soit|apres|au.dela|passe|posterieure?s? au|(?:fixe|arrete|limite|cloture|reporte)e?s? (?:au|le|a)|clos(?:es?)? le"
    rf"|(?:\d{{4}}|{_MOIS})(?: inclus)? au)\b(?:\W|\b(?:le|la|du|au|a|pour|date|minuit|{_JOUR_DE_SEMAINE})\b)*$")
_DERNIER_DELAI = re.compile(r"[\s,(]*(?:(?:a\s+)?(?:\d\d?\s?[h:]\s?\d{0,2}|midi)[\s,)]*)?(?:au plus tard|dernier delai|delai de rigueur)\b")
_INTITULE = re.compile(r"\b(?:limites?|delais?|cloture|fin|derniere?s?|echeance|terme)\b[^.;]*$")
_DEUX_POINTS = re.compile(rf"[^.;:\t\d]{{0,40}}[:\t]\s*(?:(?:le|{_JOUR_DE_SEMAINE})\s+)*")
_PUIS_L_HEURE = re.compile(r"[\s,(–—-]*(?:(?:a|avant|jusqu.a|au plus tard)\s+)*")
# Une phrase qui commence par son délai, ou par « elles », parle de ce que nomme le titre ou la phrase d'avant.
_SANS_SUJET = re.compile(
    r"(?:\W*(?:elles?|celles?.ci|ces dernieres)\b.*"
    r"|(?:\W|\b(?:par|ecrit|et|ou|soit|dans|sous|un|delai|de|au|plus|moins|tard|le|avant|jusqu|a|minimum|la|date|du|limites?|heures?"
    rf"|{_JOUR_DE_SEMAINE})\b)*)$", re.S)
_FIN = fin_de_phrase(rf"(?:le )?{_JOUR_DE_SEMAINE}|le \d+|au plus tard|jusqu|avant")
_AVANT, _APRES, _DELAIS = 600, 320, 2_000          # en signes, de part et d'autre d'un délai ; délais lus dans une pièce, au plus
_REPONSE_LEGALE, _LOIN = 6, timedelta(days=200)     # la réponse de l'acheteur, en jours ; une question se pose dans les mois d'avant la remise
_BLANCS = re.compile(r"\s+")


class _Delai(NamedTuple):
    """Un délai du texte plié, sa phrase (son début et sa fin, ce qui le précède et le suit) et ce qui est écrit avant elle."""
    m: re.Match
    debut: int
    fin: int
    avant: str
    apres: str
    plus_haut: str


def _delais(sans: str, plie: str) -> Iterator[_Delai]:
    # Les offres nommées par « avant la date limite de remise des offres » ne sont pas ce dont parle la phrase.
    masque = _RELATIVE.sub(lambda m: "§" * len(m[0]), plie)

    def en_ligne(debut: int, fin: int) -> str:
        return _BLANCS.sub(lambda m: "\t" if "\t" in m[0] else " ", masque[debut:fin])

    trouves = [*islice(_RELATIVE.finditer(plie), _DELAIS), *islice(_JOUR.finditer(plie), _DELAIS)]
    for m in sorted(trouves, key=lambda m: m.start()):
        base = max(0, m.start() - _AVANT)
        debut = base + max((fin.end() for fin in _FIN.finditer(sans[base:m.start()])), default=0)
        suite = _FIN.search(sans[m.end():m.end() + _APRES])
        fin = m.end() + suite.end() if suite else min(len(plie), m.end() + _APRES)
        yield _Delai(m, debut, fin, en_ligne(debut, m.start()), en_ligne(m.end(), fin), en_ligne(base, debut))


def _dernier(motif: re.Pattern, texte: str) -> Optional[re.Match]:
    return max(motif.finditer(texte), key=re.Match.start, default=None)


def _attachee(suite: str) -> bool:
    """« … aux demandes reçues au plus tard » : le délai est celui de ce participe, pas du verbe de la phrase."""
    posee = _POSEE.search(suite)
    return bool(posee and "temps utile" not in suite and not _VERBE.search(suite, posee.end())
                and (not _VERBE.search(suite, 0, posee.start()) or re.search(r"\bqu[ie]\b", suite[:posee.start()])))


def _tete(noms: list[re.Match], avant: str) -> str:
    """Ce que nomme le groupe qui finit par le dernier de ces noms : « les réponses aux questions des candidats » sont des réponses."""
    groupe = [noms[-1]]
    for nom in reversed(noms[:-1]):
        if _COUPE.search(avant, nom.end(), groupe[0].start()):
            break
        groupe.insert(0, nom)
    return "reponse" if any(nom.lastgroup == "reponse" for nom in groupe) else groupe[0].lastgroup


def _sujet(d: _Delai, court: bool) -> Optional[str]:
    """Ce dont ce délai est la limite. `court` : pas plus long que celui de la réponse de l'acheteur."""
    noms = list(_SUJET.finditer(d.avant))
    if not noms:
        nom = _SUJET.search(d.apres)                                                    # « jusqu'au 12 mars pour poser leurs questions »
        if nom is None and _SANS_SUJET.match(d.avant):
            nom = _dernier(_SUJET, d.plus_haut)
        nature = nom and nom.lastgroup
    elif _attachee(d.avant[noms[-1].end():]) and not (court and any(nom.lastgroup == "reponse" for nom in noms)):
        nature = noms[-1].lastgroup
    else:
        verbe = _dernier(_VERBE, d.avant)
        suivants = [nom for nom in noms if verbe and nom.start() >= verbe.end()]
        if suivants and _OBJET.fullmatch(d.avant, verbe.end(), suivants[0].start()):    # « poser leurs questions lors de la visite »
            noms = suivants[:1]
        elif len(suivants) < len(noms):                                                 # « les questions sont posées lors de la visite »
            noms = noms[:len(noms) - len(suivants)]
        nature = _tete(noms, d.avant)
    if nature == "renseignement":
        return "reponse" if _DONNE.search(d.avant + d.apres) and not _AGIT.search(d.avant) else "question"
    return nature


def _compte(m: re.Match) -> Optional[int]:
    """Les jours d'un délai ; None s'il est en heures qui ne font pas des jours."""
    n = NOMBRES.get(m["n"]) or int(m["n"])
    if m["unite"][0] == "h":
        return n // 24 if n % 24 == 0 else None
    return n * 7 if m["unite"][0] == "s" else n


def _calendaires(m: re.Match) -> Optional[int]:
    """Les jours d'un délai qui se compte sans le calendrier du marché."""
    return None if re.search(r"ouvr|franc", m["precision"]) else _compte(m)


def _relatif(m: re.Match, regle: str, remise: Optional[date]) -> dict:
    jours = _calendaires(m)
    lu = {"statut": "a_verifier", "regle": regle, "date": None, "heure": None, "jours": _compte(m)}
    if jours is None:
        return {**lu, "motif": "Délai en jours ouvrés, francs ou en heures : à compter selon le calendrier du marché."}
    if remise is None:
        return {**lu, "motif": "La date de remise des offres n'est pas connue : le calcul n'est pas possible."}
    return {**lu, "statut": "trouvee", "date": (remise - timedelta(days=jours)).isoformat(), "motif": None}


def _absolu(d: _Delai, plie: str, remise: Optional[date]) -> Optional[dict]:
    """Un jour écrit, s'il existe et précède la remise."""
    jour = jour_avant(plie, d.m, remise)
    if jour is None or remise and not timedelta(0) < remise - jour < _LOIN:
        return None
    heure = _heure_ecrite(_HEURE.match(d.apres, _PUIS_L_HEURE.match(d.apres).end()))
    return {"statut": "trouvee", "regle": "absolue", "date": jour.isoformat(), "heure": heure, "jours": None, "motif": None}


def _est_limite(d: _Delai) -> bool:
    nom = _dernier(_SUJET, d.avant)
    return bool(_AU_PLUS_TARD.search(d.avant[-80:]) or _DERNIER_DELAI.match(d.apres) or _INTITULE.search(d.avant[-200:])
                or nom and _DEUX_POINTS.fullmatch(d.avant, nom.end())
                or not d.avant.strip() and _INTITULE.search(d.plus_haut[-120:].rstrip(" .:")))


def _extrait(texte: str, plie: str, d: _Delai) -> str:
    """La phrase du délai, entre deux mots si elle est longue."""
    debut, fin = d.debut, d.fin
    if debut < d.m.start() - 250:
        debut = plie.find(" ", d.m.start() - 250, d.m.start()) + 1 or d.m.start()
    if fin > d.m.end() + 150:
        fin = max(plie.rfind(" ", d.m.end(), d.m.end() + 150), d.m.end())
    return " ".join(texte[_position_d_origine(texte, debut):_position_d_origine(texte, fin - 1) + 1].split())


def _lire(nom: str, texte: str, remise: Optional[date], dite: Optional[date]) -> Iterator[tuple[bool, dict]]:
    """Les délais des questions et de la réponse de l'acheteur, dans l'ordre de cette pièce ; vrai devant celui que seule l'IA dit être le bon."""
    sans = _strip_accents(retenues(texte))
    plie = sans.lower()
    for d in _delais(sans, plie):
        relatif, confirme = d.m.re is _RELATIVE, dite and d.m.re is _JOUR and _est_le(d.m, dite)
        if not (relatif or confirme or _est_limite(d)):
            continue
        sujet = _sujet(d, relatif and (_compte(d.m) or 0) <= _REPONSE_LEGALE)
        if sujet == "question" or sujet == "reponse" and relatif or sujet is None and confirme:
            lu = _relatif(d.m, "reponse_acheteur" if sujet == "reponse" else "relative", remise) if relatif else _absolu(d, plie, remise)
            if lu:
                yield sujet is None, {**lu, "document": nom, "page": page_du_rang(nom, texte, _position_d_origine(texte, d.m.start())), "extrait": _extrait(texte, plie, d)}


_VISITE = re.compile(r"(?:\bdemandes?\s+(?:de\s+|d.)(?:(?:une|la)\s+)?)?\bvisit(?:e|es|er)\b")
_AU_SUJET_DE_LA_VISITE = re.compile(r"\b(?:attestation|certificat|justificatif|comptes?.rendu|rapport|suite)s?\s+(?:de|d.|a)\s*(?:la\s+)?$")
_NE_NOMME_RIEN = re.compile(r"modif|rectifi|se reserve")
_NEGATION = re.compile(r"\b(?:aucune?|pas|ni|plus de)\b")
_JUSQU_AU = re.compile(rf"\b(?:(?P<apres>apres|au.dela|passe)|au plus tard|jusqu.au|avant|limite)\b(?:\W|\b(?:le|du|au|est|fixee|{_JOUR_DE_SEMAINE})\b)*$")
_PREVENIR = re.compile(r"\b(?:demand|rendez.vous|inscri|contact|sollicit|transm|communiqu|envo[iy]|adress|preven|inform|signal|confirm|annonc)")
_QUESTION = re.compile(r"\b(?:questions?|renseignements?)\b")
_PASSAGES_VISITE = 20
_DEMANDEE = re.compile(r"\b(?:demand|rendez.vous|inscri|contact|sollicit|reserv(?!e le droit))")
_SANS_AU_PLUS_TARD = re.compile(r"[\s,(]*\b(?:au\s+)?(?:plus\s+tard|moins|minimum|maximum)\b[,)]?", re.I)


def _delai_ecrit(texte: str, m: re.Match) -> str:
    """« 8 jours calendaires », comme le dossier l'écrit ; « trois (3) jours » : « 3 jours »."""
    ecrit = " ".join(texte[_position_d_origine(texte, m.start()):_position_d_origine(texte, m.end("precision") - 1) + 1].split())
    return re.sub(r"^[^\W\d][\w-]*(?: et un)? ?\( ?(\d+) ?\)", r"\1", _SANS_AU_PLUS_TARD.sub("", ecrit))


def _a_annoncer(texte: str, plie: str) -> Optional[dict]:
    """« Transmettre au plus tard trois (3) jours avant la date de la visite une demande d'accès » : sans elle, la visite est perdue."""
    for m in islice(_AVANT_LA_VISITE.finditer(plie), _PASSAGES_VISITE):
        debut = max(plie.rfind(".", max(0, m.start() - 300), m.start()) + 1, m.start() - 300, 0)
        fin = plie.find(".", m.end(), m.end() + 200)
        phrase = plie[debut:fin if fin > 0 else m.end() + 200]
        if _PREVENIR.search(phrase) and not _QUESTION.search(phrase):
            return {"quoi": "annonce", "delai": _delai_ecrit(texte, m), "jours": _calendaires(m)}
    return None


def limites_de_visite(pieces: Iterable[tuple[str, str]], remise: Optional[date]) -> list[dict]:
    """Jusqu'à quand la visite se demande (`quoi` : « demande »), et jusqu'à quand elle se fait (« visite »), tel que l'écrit la première pièce qui
    le dit : `delai`, avec ses `jours` s'ils se comptent, avant la remise ; ou `date`. « Toute demande de visite formulée moins de 8 jours
    calendaires avant la date limite de remise des offres ne sera pas prise en compte. » Et combien de temps avant elle il faut prévenir
    (« annonce »)."""
    lues: dict[str, dict] = {}
    for _, texte in pieces:
        if not texte or texte.startswith(TEXTE_PROVISOIRE):
            continue
        sans = _strip_accents(retenues(texte))
        plie = sans.lower()
        for d in _delais(sans, plie):
            relatif, borne = d.m.re is _RELATIVE, _JUSQU_AU.search(d.avant)
            # « Jusqu'au 15 », « aucune visite après le 15 » ; pas « aucune visite avant le 4 », ni « du 4 au 15 ».
            if not (relatif or borne and bool(borne["apres"]) == bool(_NEGATION.search(d.avant))) or _sujet(d, False) != "autre":
                continue
            phrase = d.avant if _SUJET.search(d.avant) else d.plus_haut                    # « Elle devra être effectuée au plus tard… »
            noms = [nom for nom in _SUJET.finditer(phrase) if not _NE_NOMME_RIEN.match(nom[0])]
            nom = noms and noms[0 if phrase is d.avant else -1]
            if not nom or not _VISITE.match(nom[0]) or _AU_SUJET_DE_LA_VISITE.search(phrase[:nom.start()]):
                continue
            if relatif:
                lue = {"delai": _delai_ecrit(texte, d.m), "jours": _calendaires(d.m)}
            else:
                lue = (absolu := _absolu(d, plie, remise)) and {"date": absolu["date"]}
            if lue:
                lues.setdefault("demande" if _DEMANDEE.search(d.avant + d.apres) else "visite", lue)
        if annonce := _a_annoncer(texte, plie):
            lues["annonce"] = annonce
        if lues:
            break
    return [{"quoi": quoi, **lues[quoi]} for quoi in ("demande", "annonce", "visite") if quoi in lues]


def trouver_date_questions(pieces: Iterable[tuple[str, str]], date_remise: Optional[date], dite: Optional[date] = None) -> dict:
    """La date limite des questions que disent ces pièces (nom, texte), la première d'abord : le règlement, puis le CCAP.

    `dite` : celle qu'a lue l'IA, retenue si le texte l'écrit. Rend toujours `statut`, « trouvee » (`date`, `regle` : « absolue », « relative » ou
    « reponse_acheteur ») ou « a_verifier » (`motif` ; `extrait` si une formule est écrite sans pouvoir se compter)."""
    # Celle des questions avant celle de la réponse ; une date avant une formule, ce que dit la phrase avant ce que dit l'IA, le règlement avant
    # le CCAP ; puis la plus tôt, et celle qui donne son heure.
    lus = [((lu["regle"] == "reponse_acheteur", lu["statut"] != "trouvee", de_l_ia, place, lu["date"] or "", lu["heure"] is None), lu)
           for place, (nom, texte) in enumerate(pieces) if texte and not texte.startswith(TEXTE_PROVISOIRE)
           for de_l_ia, lu in _lire(nom, texte, date_remise, dite)]
    if lus:
        return min(lus, key=lambda lue: lue[0])[1]
    return {"statut": "a_verifier", "regle": None, "date": None, "heure": None, "jours": None, "document": None, "page": None, "extrait": None,
            "motif": "Aucune date limite des questions n'est lisible dans le règlement."}
