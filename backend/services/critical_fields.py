"""
Bandeau critique de l'analyse (C5) — extraction structurée déterministe, 0 € API.

Pour chaque lot analysé, produit des champs structurés avec leur source :
    {"value": ..., "source": {"document", "page", "excerpt"} | None}

Priorité aux données déjà extraites par l'analyse (infos_marche,
criteres_jugement) ; à défaut, extraction regex CIBLÉE sur le RC/CCAP.
L'heure de la remise, que l'IA ne rend pas, et la visite obligatoire,
dont l'oubli fait écarter l'offre, se lisent toujours dans le texte
(services/remise.py, services/visite.py).
Un champ absent du DCE vaut null EXPLICITE — jamais inventé.
Un fait qu'un additif a changé a pour source le passage de l'additif
(services/additifs.py).

Limite connue : les textes extraits ne conservent pas les frontières de
pages → source.page est null pour les champs localisés par regex ; le
front ouvre alors le document avec surlignage de l'excerpt.
"""
import re
import unicodedata
from bisect import bisect_right
from collections.abc import Iterable, Iterator
from datetime import date
from functools import lru_cache
from itertools import islice
from typing import List, Optional

from models.project import TEXTE_PROVISOIRE, TYPE_AE, types_portant
from services import validite_offres
from services.lots_cites import en_tete, intitule, lots_cites
from services.options_cochees import retenues
from services.version_de_piece import recentes_d_abord

_MONTHS_FR = {
    "janvier": 1, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6,
    "juillet": 7, "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11,
    "decembre": 12,
}

_DATE_NUMERIC = re.compile(r'\b(\d{1,2})[/.](\d{1,2})[/.](\d{4})\b')
_DATE_ISO = re.compile(r'\b(\d{4})-(\d{2})-(\d{2})\b')
_DATE_TEXTUAL = re.compile(
    r'\b(\d{1,2})(?:er)?\s+(janvier|fevrier|mars|avril|mai|juin|juillet|aout|'
    r'septembre|octobre|novembre|decembre)\s+(\d{4})\b'
)
# « 12h00 », « 12 H », « 17 heures 30 min », « 9:30 », « 16 : 00 », « midi » ; ni « Article 5 : 12 mois », ni « après-midi ».
_HEURE = re.compile(
    r"(?<!\d)(?:(?<=\d{4}[.,])|(?<!\d[.,:]))(\d\d?)(?:\s?h(?:eures?)?(?:\s?(\d\d)(?:\s?m(?:i?n|inutes?))?)?|:(\d\d)(?::\d\d)?"
    r"|\s?:\s?(00|15|30|45)(?!\s?(?:%|€|euro|mois|jour|semaine|an|lot|m)))(?!\w)|(?<!apres.)\bmidi\b")


def _strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(c for c in nfkd if not unicodedata.combining(c))


def parse_french_date(raw: str) -> Optional[date]:
    """« 30/09/2026 », « 2026-09-30 », « 15 avril 2026 », « 1er février 2027 »."""
    if not raw:
        return None
    text = _strip_accents(raw.lower())
    m = _DATE_NUMERIC.search(text)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            return date(y, mo, d)
        except ValueError:
            return None
    m = _DATE_ISO.search(text)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    m = _DATE_TEXTUAL.search(text)
    if m:
        try:
            return date(int(m.group(3)), _MONTHS_FR[m.group(2)], int(m.group(1)))
        except (ValueError, KeyError):
            return None
    return None


def _heure_ecrite(m: Optional[re.Match]) -> Optional[str]:
    if m is None:
        return None
    heures, minutes = (12, 0) if m.group(1) is None else (int(m.group(1)), int(m.group(2) or m.group(3) or m.group(4) or 0))
    return f"{heures}h{minutes:02d}" if heures < 24 and minutes < 60 else None


def parse_heure(raw: Optional[str]) -> Optional[str]:
    """« 14:00 », « 14 h », « 14 heures 30 », « midi » : l'heure et rien d'autre, écrite « 14h00 » comme partout ici."""
    return _heure_ecrite(_HEURE.fullmatch(re.sub(r"\s*:\s*", ":", _strip_accents((raw or "").strip().lower()))))


CLE_DOSSIER = "_all"


def cle_lot(lot: Optional[str]) -> str:
    """La clé des champs critiques rangés par lot : le dossier entier (aucun lot choisi, ou « all ») n'en a qu'une,
    « _all », à l'écriture (fin d'analyse) comme à la lecture."""
    return CLE_DOSSIER if not lot or lot == "all" else lot


def champs_ranges(critical_fields, lot: Optional[str]) -> Optional[dict]:
    """Les champs rangés du lot, ou None ; le dossier entier relit aussi l'ancienne clé « all » (analyses d'avant
    l'unification)."""
    cache = critical_fields if isinstance(critical_fields, dict) else {}
    cle = cle_lot(lot)
    ranges = cache.get(cle)
    if ranges is None and cle == CLE_DOSSIER:
        ranges = cache.get("all")
    return ranges


def _field(value, source=None) -> dict:
    # Invariant : pas de source sans valeur.
    return {"value": value, "source": source if value is not None else None}


def _excerpt_around(text: str, match_start: int, match_end: int, radius: int = 80) -> str:
    start = max(0, match_start - radius)
    end = min(len(text), match_end + radius)
    return " ".join(text[start:end].split())


_NON_ASCII = re.compile(r"[^\x00-\x7f]")


@lru_cache(maxsize=16)
def _ecarts_de_normalisation(text: str) -> tuple:
    """Les caractères dont la forme normalisée (minuscules sans accents) n'a pas la longueur 1 : « ﬀ » → « ff »,
    « … » → « ... », un accent combinant → rien. Sans eux, une position lue dans le texte normalisé tombe à côté dans le
    texte d'origine, et l'extrait montré précède le fait (FIN-SRV : la clause des pénalités montrait l'article d'avant).
    Retourne (débuts dans le texte normalisé, (indice d'origine, longueur produite, écart cumulé) par caractère)."""
    debuts, points, ecart = [], [], 0
    for m in _NON_ASCII.finditer(text):
        i = m.start()
        n = len(_strip_accents(text[i].lower()))
        if n != 1:
            ecart += n - 1
            debuts.append(i + ecart - (n - 1))
            points.append((i, n, ecart))
    return tuple(debuts), tuple(points)


def _position_d_origine(text: str, k: int) -> int:
    """L'indice, dans `text`, du caractère qui a produit le rang `k` du texte normalisé."""
    debuts, points = _ecarts_de_normalisation(text)
    j = bisect_right(debuts, k) - 1
    if j < 0:
        return k
    i, n, ecart = points[j]
    if k < debuts[j] + n:
        return i
    return k - ecart


def textes_normalises(docs: Iterable, doc_types: Iterable[str]) -> Iterator[tuple]:
    """(pièce, son texte, le même en minuscules sans accents) pour chaque pièce lue, seule ou réunie à d'autres, dans l'ordre de `doc_types` :
    le CCAP fixe les pénalités, le règlement les critères, quel que soit celui qu'on a déposé en premier ; de deux règlements, le plus récent. Une
    option que l'acheteur n'a pas cochée n'y est que des blancs."""
    ordre = list(dict.fromkeys(type_ for piece in doc_types for type_ in types_portant(piece)))
    for doc in sorted(recentes_d_abord(d for d in docs if d.type in ordre), key=lambda d: ordre.index(d.type)):
        text = getattr(doc, "extracted_text", None) or ""
        if text and not text.startswith(TEXTE_PROVISOIRE):
            yield doc, text, _strip_accents(retenues(text).lower())


def source_du_passage(doc, text: str, debut: int, fin: int) -> dict:
    """La source d'un fait lu entre ces deux rangs du texte normalisé. Pas de page : le texte n'en garde pas les frontières."""
    return {"document": doc.file_name, "page": None,
            "excerpt": _excerpt_around(text, _position_d_origine(text, debut), _position_d_origine(text, max(debut, fin - 1)) + 1)}


# « 4-1- DELAI D'EXECUTION DES TRAVAUX 14 », « ARTICLE 4 ........ 6 » : une ligne du sommaire annonce un sujet, elle ne dit rien.
_POINTS_DE_CONDUITE = re.compile(r"[.…_·]{4}|(?:\. ){4}")
_FOLIO = re.compile(r"[^\d\s][ \t]+\d{1,3}\s*$")


def _au_sommaire(norm: str, rang: int) -> bool:
    """La ligne porte des points de conduite, ou finit par un folio comme l'une de ses voisines."""
    avant, apres = norm[max(0, rang - 400):rang].split("\n"), norm[rang:rang + 400].split("\n")
    ligne = avant[-1] + apres[0]
    voisines = avant[-2:-1] + apres[1:2]
    return bool(_POINTS_DE_CONDUITE.search(ligne) or _FOLIO.search(ligne) and any(_FOLIO.search(v) for v in voisines))


def _find_in_docs(docs: List, pattern: re.Pattern, doc_types=("rc", "ccap")):
    """Première occurrence du motif dans les documents ciblés, dans l'ordre de `doc_types` ; celle du sommaire à défaut d'une autre.

    Retourne (match, source_dict) ou (None, None)."""
    for doc, text, norm in textes_normalises(docs, doc_types):
        m = premiere = pattern.search(norm)
        while m and _au_sommaire(norm, m.start()):
            m = pattern.search(norm, m.start() + 1)            # la clause elle-même peut commencer dans la fin de ce passage
        if m := m or premiere:
            return m, source_du_passage(doc, text, *m.span())
    return None, None


def _locate_value(docs: List, needle: str, doc_types=("rc", "ccap")):
    """Source d'une valeur déjà extraite par l'analyse : on la retrouve dans
    le texte pour la sourcer (doc + excerpt)."""
    if not needle:
        return None
    _, source = _find_in_docs(docs, re.compile(re.escape(_strip_accents(needle.lower()))), doc_types)
    return source


# ─── Extracteurs ciblés ───────────────────────────────────────────────────────

def _time_near_date(excerpt: str, target: Optional[date] = None) -> Optional[str]:
    """« … le 30/09/2026 à 12h00 » → « 12h00 ».

    L'heure est cherchée juste après LA date visée (l'excerpt peut contenir
    d'autres dates — ex. celle de la visite — avec leur propre horaire)."""
    if not excerpt:
        return None
    norm = _strip_accents(excerpt.lower())
    anchor_end = None
    for m in list(_DATE_NUMERIC.finditer(norm)) + list(_DATE_TEXTUAL.finditer(norm)):
        parsed = parse_french_date(m.group(0))
        if target is None or parsed == target:
            anchor_end = m.end()
            if target is not None:
                break
    if anchor_end is None:
        return None
    m = _HEURE.search(norm, anchor_end, anchor_end + 45)      # quinze de plus que la portée : « 12 h 30 » ne se lit pas coupé
    return _heure_ecrite(m) if m and m.start() - anchor_end < 30 else None


_PIECES_DU_DELAI = ("ccap", "rc", TYPE_AE)
_DUREE = re.compile(r"(\d{1,3})\s*\)?\s*(?:(?:a|et|ou|-|–)\s*(\d{1,3})\s*)?(mois|semaine|jour)")
_DUREE_EN_LETTRES = re.compile(r"([a-z]+(?:-[a-z]+){0,3})\s+(?:mois|semaines?|jours?)\b")
_DU_DELAI, _D_UN_AUTRE = re.compile(r"\b(?:delais?|durees?)\b"), re.compile(r"\b(?:validite|paiement|garantie|parfait|preparation|questions?|remise|offres?)\b")
# « Tranche optionnelle 2 | Lots 4 et 5 | Ravalement de la façade Est | 18 mois » : le délai pour l'affermir
_D_UNE_TRANCHE = re.compile(r"\baffermissement\b|\btranches? (?:optionnelle|conditionnelle)")

# « Si la durée du marché est supérieure à 3 mois » : un seuil, pas la durée de ce marché.
_SEUIL = re.compile(r"\b(?:superieure?s?|inferieure?s?|(?:exced|depass)(?:e|ent|ant)|plus de|moins de|au.dela de)\b[^.;\d]{0,20}$")
_JUSQU_A_UNE_DATE = re.compile(r"\w*\s+(?:\w+\s+){0,2}avant\b")           # « réponses au plus tard six (6) jours avant la date limite »


def _source_du_delai(docs: List, valeur: str) -> Optional[dict]:
    """Le passage qui donne cette durée après avoir parlé d'un délai : « 12 mois » est aussi l'âge d'une garantie, et l'IA écrit « 8 à 12 semaines »
    ce que le règlement range dans un tableau (« 8 semaines 12 semaines »). À défaut, la clause du délai qui en donne un, écrit en lettres : celle
    qui donne un autre nombre (« un délai supérieur à trois (3) mois », « excède deux mois ») n'est pas sa source. De plusieurs passages, celui
    qui dit la valeur mot pour mot (« 18 mois pour l'ensemble des marchés »), sinon ses autres durées (« poste 1 : 3 mois ; poste 2 : 6 mois »)."""
    dite = " ".join(_strip_accents(valeur.lower()).replace("’", "'").split())
    durees = list(dict.fromkeys(d.groups() for d in _DUREE.finditer(dite)))
    if durees:
        ecrite, *autres = (re.compile(rf"\b0?{bas}\b" + (rf"[^.;]{{0,24}}?\b0?{haut}\b" if haut else "")
                                      + rf"\s*(?:\)\s*|\([^)\n]{{1,20}}\)\s*)?{unite}") for bas, haut, unite in durees)
        siens = set(_D_UN_AUTRE.findall(dite)) | ({"tranche"} if "tranche" in dite else set())        # « 3 mois, dont période de préparation »
        passages = []
        for doc, text, norm in textes_normalises(docs, _PIECES_DU_DELAI):
            for m in ecrite.finditer(norm):
                avant = norm[max(0, m.start() - 300):m.start()]
                sujets = set(_D_UN_AUTRE.findall(avant[-60:])) | ({"tranche"} if _D_UNE_TRANCHE.search(avant[-160:]) else set())
                if _DU_DELAI.search(avant) and not sujets - siens and not _SEUIL.search(avant) and not _JUSQU_A_UNE_DATE.match(norm, m.end()):
                    autour = " ".join(norm[max(0, m.start() - len(dite)):m.end() + len(dite) + 20].replace("’", "'").split())
                    note = dite in autour, sum(bool(autre.search(norm, max(0, m.start() - 600), m.end() + 600)) for autre in autres), not sujets
                    passages.append((note, doc, text, m.span()))
        if passages:
            _, doc, text, place = max(passages, key=lambda passage: passage[0])        # à égalité, le premier
            return source_du_passage(doc, text, *place)
    if source := _locate_value(docs, valeur, _PIECES_DU_DELAI):
        return source
    clause, source = _find_in_docs(docs, re.compile(r"delai\s+d\W{0,2}execution[^.]{0,120}?\b(?:mois|semaines?|jours?)\b"), _PIECES_DU_DELAI)
    return source if clause and _nombres_dits(clause[0]) <= _nombres_dits(dite) else None


def _nombres_dits(norm: str) -> set[int]:
    """Ceux d'une clause : en chiffres partout, en lettres devant l'unité (« excède deux mois »)."""
    from services.date_questions import NOMBRES
    en_lettres = {NOMBRES[m[1]] for m in _DUREE_EN_LETTRES.finditer(norm) if m[1] in NOMBRES}
    return en_lettres | {int(n) for n in re.findall(r"\d+", norm)}


def _validite_des_offres(docs: List, jours) -> dict:
    """La durée de validité telle que le règlement l'écrit (« 6 mois », « 120 (cent vingt) jours ») : l'IA la rend en jours, un nombre
    que le candidat ne retrouve pas dans la pièce. Non retrouvée : la durée de l'IA, sans source."""
    if not isinstance(jours, int) or isinstance(jours, bool) or jours <= 0:
        return _field(None)
    for doc, text, norm in textes_normalises(docs, validite_offres.PORTEUSES):
        if dite := next((d for d in validite_offres.durees(norm) if d.jours == jours), None):
            return _field(dite.ecrite, source_du_passage(doc, text, dite.debut, dite.fin))
    return _field(f"{jours} jours")


def _visite(infos: dict, docs: List, jour: Optional[date], criteres: Optional[list] = None, lot: Optional[str] = None) -> dict:
    """La visite du site : obligatoire si l'analyse, un additif ou une pièce du dossier le dit ; la manquer fait écarter l'offre. Elle a toujours une
    valeur (« non mentionnée » en est une), et une source quand une pièce en parle. `jours` : le règlement en propose plusieurs ; `sans` : les
    périodes où il n'en organise aucune ; `exigee_pour` : les seuls lots pour qui il l'exige, quand celui-ci n'en est pas ;
    `heures` : celle de chaque jour, quand le règlement l'écrit ; `ajoute` : celui de plus qu'un additif ouvre ; `limites` : jusqu'à quand elle se demande, s'annonce (sans délai : « sur
    inscription »), et se fait. `conseillee`, `compte` : ce que l'acheteur en a répondu à un candidat, pour ce lot, quand aucune pièce n'écrit qu'elle est obligatoire."""
    from services import additifs, date_questions, visite
    dite = infos.get("visite_site") or {}
    details, visite_date = dite.get("details") or "", dite.get("date")
    if not dite.get("obligatoire") and visite.d_un_marche_a_venir(details):
        details = ""
    oui = dite.get("obligatoire") if dite.get("obligatoire") or details or visite_date else None      # « false » seul ne dit rien
    deplacee = additifs.source(infos, "visite_site.date")
    sans = () if deplacee else visite.sans_visite_au_reglement(docs, jour)
    dits = (parse_french_date(visite_date or ""), next((j for j, *_ in visite.jours(details, jour)), None), parse_french_date(details))
    fermes = set() if deplacee else visite.jours_fermes(details, docs, jour)
    jour_dit = next((j for j in dits if j and j not in fermes and not any(a <= j <= b for a, b in (*sans, *visite.sans_visite(details, jour)))), None)
    confirmee = additifs.source(infos, "visite_site.obligatoire")
    autres = None if confirmee else visite.pour_d_autres_lots(docs, lot)
    lue, jour_lu, source, au_reglement = visite.du_dossier(docs, jour, jour_dit, au_reglement_seul=bool(autres), lot=lot)
    lue = lue or visite.lire(details)
    jour_dit = jour_lu or jour_dit
    visite_date = jour_dit.isoformat() if jour_dit else None if dits[0] else visite_date
    notee = _visite_notee(criteres)
    if autres:
        statut = "facultative"
    elif oui or lue and lue.statut == "obligatoire" and (oui is None or lue.net == visite.FERME):
        statut = "obligatoire"
    elif lue and lue.statut == "aucune" and not visite_date:
        statut = "aucune"
    else:
        statut = "facultative" if lue or details or visite_date or notee else "non_mentionnee"
    reponse = visite.reponse_de_l_acheteur(docs, lot) if not (confirmee or lue and lue.net == visite.FERME and not autres) else None
    if reponse:
        statut = reponse.statut
    valeur = {"statut": statut, "date": visite_date}
    if visite_date and not deplacee:                      # un additif qui la déplace n'en laisse qu'un
        proposes = visite.proposes_au_reglement(docs, jour, jour_dit)
        if proposes.dates:
            valeur |= {"date": proposes.dates[0].isoformat(), "jours": [j.isoformat() for j in proposes.dates], "periode": proposes.periode}
        if heures := visite.heures_au_reglement(docs, jour, proposes.dates or (jour_dit,)):
            valeur["heures"] = {j.isoformat(): dite for j, dite in sorted(heures.items())}
    elif jour_dit and (autres_jours := [j for j in visite.s_ajoutent(deplacee["excerpt"], docs, jour) if j != jour_dit]):
        tous = [j.isoformat() for j in sorted({*autres_jours, jour_dit})]
        valeur |= {"date": tous[0], "jours": tous, "periode": False, "ajoute": jour_dit.isoformat()}
    if sans and statut in ("obligatoire", "facultative"):
        valeur["sans"] = [[a.isoformat(), b.isoformat()] for a, b in sans]
    if statut in ("obligatoire", "facultative"):
        limites = date_questions.limites_de_visite([(d.file_name, d.extracted_text or "") for d in recentes_d_abord(docs) if d.type in types_portant("rc")], jour)
        if not any(limite["quoi"] in ("demande", "annonce") for limite in limites) and visite.sur_inscription(recentes_d_abord(docs)):
            limites = [{"quoi": "annonce"}, *limites]
        if limites:
            valeur["limites"] = limites
    if statut == "facultative" and notee:                 # personne n'y oblige, mais ne pas la faire coûte des points
        valeur["notee"] = True
    if reponse and statut == "facultative":
        valeur |= {cle: True for cle, dit in (("conseillee", reponse.conseillee), ("compte", reponse.compte)) if dit}
    elif (lue and visite.conseillee(lue) or autres and autres.conseillee) and statut == "facultative":
        valeur["conseillee"] = True
    elif statut == "facultative" and not autres and (ensuite := visite.conseillee_ensuite(docs, lot)):
        valeur["conseillee"] = True
        source = ensuite
    if autres and statut == "facultative":
        valeur["exigee_pour"] = intitule(f"Lot {n}" for n in autres.lots).lower()
        source = reponse and reponse.source or (source if lue and visite.conseillee(lue) else autres.source)
    elif au_reglement and not confirmee:                  # le règlement la conseille, une autre pièce l'exige : les deux se disent
        valeur["reglement"] = au_reglement.dit
    else:
        source = deplacee or confirmee or reponse and reponse.source or source
    if source is None and statut == "facultative":        # « ce point sera traité lors de la visite du site » : la phrase d'où l'IA la tient
        source = _find_in_docs(docs, _VISITE_EVOQUEE, ("rc", "ccap", "cctp", TYPE_AE))[1]
    return {"value": valeur, "source": source}


_VISITE_EVOQUEE = re.compile(r"\bvisites?\s+(?:prealables?\s+)?(?:du|des|de|sur)\s+(?:l[ae']s?\s*)?(?:site|lieux|place|batiments?|locaux|installations?)\b")
_CRITERES = re.compile(r"jugement\s+des\s+offres|criteres?\s+(?:de\s+|d\s*['’]\s*)(?:attribution|jugement|selection\s+des\s+offres|analyse)")
_NOMBRE = re.compile(r"(?<![\d.,])\d{1,3}(?:[.,]\d{1,2})?(?![\d.,]*\d)")
_MOT_DU_NOM = re.compile(r"[a-z]{4,}")
_SOUS_LE_TITRE = 1500                             # caractères : le tableau des critères tient dessous


def _source_des_criteres(docs: List, criteres: list) -> Optional[dict]:
    """Le titre sous lequel le règlement écrit les critères et leurs poids. Le même titre est aussi au sommaire, dont la numérisation brouille
    les points de conduite, et dans le passage sur la négociation. Aucun critère retrouvé dessous : le premier titre hors sommaire. Les champs
    critiques valent pour chaque lot : le tableau d'un seul ne passe pas devant celui des autres."""
    notes = [n for c in criteres if isinstance(c, dict) for n in (c, *(c.get("sous_criteres") or [])) if isinstance(n, dict)]
    attendus = [(set(_MOT_DU_NOM.findall(_strip_accents(str(n.get("nom") or "").lower()))), float(n["poids"]))
                for n in notes if isinstance(n.get("poids"), (int, float)) and not en_tete(str(n.get("nom") or ""))]
    for doc, text, norm in textes_normalises(docs, ("rc", "ccap")) if attendus else ():
        mieux, titre = (1, False), None
        for m in islice(_CRITERES.finditer(norm), 60):
            dessous = norm[m.end():m.end() + _SOUS_LE_TITRE]
            mots, nombres = set(_MOT_DU_NOM.findall(dessous)), {float(n.replace(",", ".")) for n in _NOMBRE.findall(dessous)}
            trouves = sum(poids in nombres and bool(nom & mots) for nom, poids in attendus)
            ligne = norm[max(0, m.start() - 200):m.start()].rpartition("\n")[2] + norm[m.start():m.end() + 200].partition("\n")[0]
            if (note := (trouves, len(lots_cites(ligne)) != 1)) >= mieux:       # à égalité, le titre le plus proche du tableau
                mieux, titre = note, m
        if titre:
            return source_du_passage(doc, text, *titre.span())
    return _find_in_docs(docs, _CRITERES)[1]


def _visite_notee(criteres: Optional[list]) -> bool:
    """Un critère ou un sous-critère porte sur la visite : « Visite sur site (4 points) »."""
    notes = [n for c in criteres or [] if isinstance(c, dict) for n in (c, *(c.get("sous_criteres") or [])) if isinstance(n, dict)]
    return any(re.search(r"\bvisites?\b", _strip_accents(str(n.get("nom") or "").lower())) for n in notes)


def accorder_visite(infos: dict, docs: List) -> dict:
    """Les faits du marché, la visite dite obligatoire quand une pièce l'écrit : l'IA l'a parfois lue facultative, et l'écran disait déjà le contraire."""
    dite = infos.get("visite_site") or {}
    if dite.get("obligatoire") or _visite(infos, docs, None)["value"]["statut"] != "obligatoire":
        return infos
    return {**infos, "visite_site": {"details": None, "date": None, **dite, "obligatoire": True}}


def build_critical_fields(infos_marche: Optional[dict], criteres_jugement: Optional[list],
                          docs: List, lot: Optional[str] = None) -> dict:
    """Champs critiques structurés + sources, pour le lot en cours d'analyse."""
    from services import additifs, date_questions, forme_marche, insertion_sociale, negociation, penalites, prestations_supplementaires, remise, signature_offre, tranches_optionnelles, usage_ia, variantes_permises
    infos = infos_marche or {}

    # ── Remise des offres : le jour de l'analyse, sinon celui du règlement ; l'heure d'un additif, sinon celle du règlement ──
    remise_value = None
    raw_deadline = infos.get(additifs.REMISE)
    du_dossier, remise_source = remise.du_dossier(docs, parse_french_date(additifs.avant(infos, additifs.REMISE) or ""))
    jour = parse_french_date(raw_deadline or "") or du_dossier and du_dossier.jour
    if jour:
        remise_value = {"date": jour.isoformat(), "heure": infos.get(additifs.HEURE) or (du_dossier.heure if du_dossier else None)}
        remise_source = (additifs.source(infos, additifs.REMISE) or additifs.source(infos, additifs.HEURE) or remise_source
                         or _locate_value(docs, raw_deadline))
        if (contredit := remise.jour_contredit(docs)) and contredit[1] == jour:
            remise_value["jour_ecrit"] = contredit[0]     # « lundi 16 février 2027 », un mardi
        if (annee := remise.annee_contredite(docs)) and annee.vraie == jour:      # « 15 janvier 2026 », et la visite est le 2 décembre 2026
            remise_value["annee_ecrite"] = {"annee": annee.ecrite.year, "preuve": annee.preuve}
    elif raw_deadline:                                    # « courant mars »
        remise_value, remise_source = {"date": raw_deadline, "heure": None}, _locate_value(docs, raw_deadline)

    # ── Date limite des questions : celle d'un additif, sinon celle du texte ; un jour que l'analyse donne et que le texte n'écrit pas ne compte pas ──
    questions_value, questions_source = None, None
    raw_questions = infos.get("date_limite_questions")
    dite = parse_french_date(raw_questions or "")
    lu = additifs.date_des_questions(infos)
    if lu is None:
        pieces = [(d.file_name, getattr(d, "extracted_text", None) or "")
                  for d in sorted(recentes_d_abord(docs), key=lambda d: 0 if (getattr(d, "type", "") or "") in types_portant("rc") else 1)
                  if (getattr(d, "type", "") or "") in types_portant("rc", "ccap")]
        lu = date_questions.trouver_date_questions(pieces, parse_french_date((remise_value or {}).get("date") or ""), dite)
    if lu["statut"] == "trouvee" and lu["regle"] != "reponse_acheteur":       # la date de réponse de l'acheteur n'est pas celle des questions
        questions_value, questions_source = lu["date"], {"document": lu["document"], "page": None, "excerpt": lu["extrait"]}
    elif raw_questions and not dite:                                          # « dix jours avant »
        questions_value, questions_source = raw_questions, _locate_value(docs, raw_questions)

    # ── Critères de notation (analyse) ───────────────────────────────────────
    criteres_value = criteres_jugement or None
    criteres_source = additifs.source(infos, additifs.CRITERES)
    if criteres_value and not criteres_source:
        criteres_source = _source_des_criteres(docs, criteres_value)

    # ── Pénalités : montant/jour + plafond ───────────────────────────────────
    penalites_value = penalites_source = None
    lues = penalites.du_dossier(docs, infos.get("penalites_retard"))
    retard = infos.get("penalites_retard") or lues.retard
    if retard or lues.plafond:
        penalites_value = {"retard": retard, "plafond": lues.plafond and f"{lues.plafond} du montant du marché"}
        penalites_source = additifs.source(infos, "penalites_retard") or lues.source or lues.source_du_plafond or _locate_value(docs, retard or "", ("ccap", "rc"))

    # ── Délai d'exécution ─────────────────────────────────────────────────────
    delai_value = infos.get("duree_marche") or None
    delai_source = additifs.source(infos, "duree_marche") or (_source_du_delai(docs, delai_value) if delai_value else None)

    # ── Validité des offres : dans l'unité du règlement ──────────────────────
    validite = _validite_des_offres(docs, infos.get("validite_offres_jours"))
    if validite["value"] and (d_un_additif := additifs.source(infos, "validite_offres_jours")):
        validite = _field(f"{infos['validite_offres_jours']} jours", d_un_additif)

    imposees = prestations_supplementaires.du_dossier(recentes_d_abord(docs))

    return {
        "date_limite_remise": _field(remise_value, remise_source),
        "date_limite_questions": _field(questions_value, questions_source),
        "visite_site": _visite(infos, docs, jour, criteres_jugement, lot),
        "criteres": _field(criteres_value, criteres_source),
        "penalites": _field(penalites_value, penalites_source),
        "delai_execution": _field(delai_value, delai_source),
        "validite_offres": validite,
        "usage_ia": _field(*usage_ia.du_dossier(docs)),
        "signature_offre": _field(*signature_offre.du_dossier(recentes_d_abord(docs))),
        "forme_marche": _field(*forme_marche.du_dossier(recentes_d_abord(docs))),
        "prestations_supplementaires": _field(*imposees),
        "options": _field(*((None, None) if imposees[0] else prestations_supplementaires.options_prevues(recentes_d_abord(docs), lot))),
        "variantes": _field(*((None, None) if additifs.source(infos, "variantes_autorisees") else variantes_permises.du_dossier(recentes_d_abord(docs)))),
        "variantes_exigees": _field(*prestations_supplementaires.variantes_exigees(recentes_d_abord(docs))),
        "insertion": _field(*insertion_sociale.du_dossier(recentes_d_abord(docs))),
        "negociation": _field(*negociation.du_dossier(recentes_d_abord(docs))),
        "tranches_optionnelles": _field(*tranches_optionnelles.du_dossier(recentes_d_abord(docs))),
    }
