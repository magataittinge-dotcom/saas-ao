"""Les additifs et les réponses de l'acheteur : ce qu'il publie pendant la consultation, et qui l'emporte sur son dossier.

Un additif reporte la remise, change un critère, corrige une prescription ; des réponses aux questions précisent le reste. L'analyse les
lit après les autres pièces (`routers/analysis.py`), sous un en-tête qui dit ce qu'ils sont (`entete`). Leurs exigences s'ajoutent à celles
du dossier. Les faits du marché, eux, n'ont qu'une valeur : `corriger` remplace celle du dossier par celle de l'additif, sans s'en
remettre à l'IA. Une valeur qui n'est pas écrite dans l'additif, à côté des mots de son sujet, ne remplace rien. L'heure de la remise se lit
sans elle, qui ne rend que le jour (`services/remise.py`).

Reconnus à leur nom au dépôt (`en_est_un`) ; le client peut choisir ce type lui-même."""
import re
from collections.abc import Callable, Collection, Iterable
from datetime import date
from typing import Any, Optional

from models.project import TYPE_ADDITIF, types_portant
from services import remise
from services.critical_fields import (
    _MONTHS_FR, _excerpt_around, _position_d_origine, _strip_accents, _time_near_date, parse_french_date,
)
from services.document_tagger import mots_du_nom
from services.dpgf_ouvrages import est_tableur
from services.piece_scannee import MARQUE, marque

# ─── Le nom d'un fichier ──────────────────────────────────────────────────────

_CANDIDATS = r"(?:candidats?|entreprises?|soumissionnaires?|operateurs?)"
_QUESTIONS = re.compile(
    r" questions? (?:\w+ ){0,6}reponses? | reponses? (?:\w+ ){0,4}questions? | questions? (?:des|de|posees par) (?:\w+ )?" + _CANDIDATS
    + r" | q (?:et )?r | qr\d* (?!code )| faq ")
_ADDITIF = re.compile(
    r" (?:additifs?|addendums?|addenda|errat(?:a|ums?)) "
    # Un message à tous les candidats, un complément au dossier
    r"| (?:reponses?|informations?|infos?|messages?|notes?|courriers?|lettres?|avis|communiques?|precisions?|complements?|mails?|courriels?)"
    r" (?:\w+ ){0,4}(?:aux|tous les|attention des|pour les) (?:\w+ )?" + _CANDIDATS + r" "
    r"| (?:informations?|renseignements?|precisions?|reponses?) complementaires? "
    r"| complements? (?:d|de|du|au) (?:informations?|dossier|dce) | precisions? (?:\w+ ){0,3}(?:dce|dossier|consultation|questions?) "
    r"| (?:messages?|courriels?|mails?|courriers?) (?:de l )?(?:place|plateforme|acheteurs?|profil acheteur|pouvoir adjudicateur) "
    # Une date reportée, un dossier modifié
    r"| (?:report|prolongation|prorogation|decalage) (?:\w+ ){0,5}(?:dates?|delais?|dlro|remise|depot|echeance|limite|visites?) "
    r"| (?:avis|courriers?|lettres?|messages?|courriels?|mails?|notes?) de (?:report|prolongation|prorogation) "
    r"| nouvelles? (?:dates?|dlro|echeances?) | nouveaux? delais? "
    r"| (?:modif(?:ication)?s?|mises? a jour|maj) (?:\w+ ){0,3}(?:dce|dossier|reglement|consultation|dates?|delais?|dlro|pieces) ")
# « Rectificatif au CCTP » corrige le CCTP ; « CCTP rectificatif » est le nouveau CCTP, « DPGF rectificative » le nouveau tableau.
_RECTIFICATIF = re.compile(r" (?:rectificati|modificati)(?:fs?|ves?) ")
_PIECE = re.compile(r" (?:rc|rce|rdc|reglement|ccap|cctp|ccp|cahier|dpgf|bpu|dqe|bordereau|plans?|planning|notice) ")
_PERMIS = re.compile(r" (?:pc|permis|arretes?) ")
_DESSIN = re.compile(r"\.(?:dwg|dwf|dxf)$", re.IGNORECASE)


def repond(nom: str) -> bool:
    """Le nom dit-il des questions de candidats et leurs réponses ?"""
    return bool(_QUESTIONS.search(mots_du_nom(nom)))


def en_est_un(nom: str) -> bool:
    """Le nom dit-il un additif ? D'un tableur, seules des questions et réponses : « Additif n°1.xlsx » est un tableau de prix corrigé."""
    mots = mots_du_nom(nom)
    if repond(nom):
        return True
    if est_tableur(nom) or _DESSIN.search(nom):
        return False
    if _ADDITIF.search(mots):
        return True
    rectificatif = _RECTIFICATIF.search(mots)
    return bool(rectificatif and not _PIECE.search(mots[:rectificatif.start() + 1]) and not _PERMIS.search(mots))


# « Additif n°2 - lot 05 du 12-12-2026.pdf » : ni le lot ni la date ne sont son numéro.
_LOTS_ET_DATES = re.compile(r" (?:lots?(?: \d\d?[a-z]?)+|\d\d? \d\d? (?:\d{4}|\d\d)|\d{4} \d\d? \d\d?)(?= )")
_DATE_DU_NOM = re.compile(r" (?:(\d\d?) (\d\d?) (\d{4})|(\d{4}) (\d\d?) (\d\d?)) ")


def _jour(piece) -> date:
    return piece.uploaded_at.date() if piece.uploaded_at else date.min


def _rang(piece) -> tuple:
    """Le jour du dépôt, puis le numéro du nom, puis sa date : déposés d'un coup, « Additif n°1 » passe avant « Additif n°2 »."""
    mots = mots_du_nom(piece.file_name)
    numeros = re.findall(r"(?<!\d)\d\d?(?!\d)", _LOTS_ET_DATES.sub(" ", mots))
    d = _DATE_DU_NOM.search(mots)
    jour = (int(d[4]), int(d[5]), int(d[6])) if d and d[4] else (int(d[3]), int(d[2]), int(d[1])) if d else ()
    return _jour(piece), int(numeros[-1]) if numeros else 0, jour, str(piece.uploaded_at), str(piece.id)


def dans_l_ordre(pieces: Iterable) -> list:
    """Les additifs de ces pièces, du plus ancien au plus récent : le dernier l'emporte."""
    return sorted((p for p in pieces if p.type == TYPE_ADDITIF), key=_rang)


def d_abord(exigences: Iterable, pieces: Iterable) -> list:
    """Ces exigences, celles du dernier additif en tête : quand une seule doit compter, c'est la sienne."""
    rangs = {piece.file_name: rang for rang, piece in enumerate(dans_l_ordre(pieces), start=1)}
    return sorted(exigences, key=lambda exigence: -rangs.get(exigence.source_document, 0))


# ─── Ce que l'IA reçoit, et ce qu'elle en rend ────────────────────────────────

_DEBUT = "=== ADDITIF DE L'ACHETEUR — "
# Une ligne, remise en tête de chaque tranche : l'IA ne lit pas l'additif avec les autres pièces.
_FIN = (" — publié pendant la consultation, il corrige ou précise les autres pièces. N'en tire que ce qu'il dit, même si c'est peu ; "
        "dans des questions et réponses, seule la réponse de l'acheteur compte ===")
_PLUS_RECENTES = {"rc": " (le RC du dossier est plus récent que lui)", "ccap": " (le CCAP du dossier est plus récent que lui)"}


def entete(additif, pieces: Iterable) -> str:
    """L'en-tête de l'additif dans le texte d'une passe. Un RC ou un CCAP déposé un autre jour, après lui, ne se corrige pas par lui."""
    apres = {p.type for p in pieces if _jour(p) > _jour(additif)}
    notes = (note for type_, note in _PLUS_RECENTES.items() if not apres.isdisjoint(types_portant(type_)))
    return _DEBUT + additif.file_name + "".join(notes) + marque(additif) + _FIN + "\n"


def lire_entete(texte: str) -> Optional[tuple[str, frozenset]]:
    """D'un texte envoyé à l'IA : (nom de l'additif, types des pièces plus récentes que lui). None : ce n'est pas un additif."""
    ligne = texte.partition("\n")[0]
    if not (ligne.startswith(_DEBUT) and ligne.endswith(_FIN)):
        return None
    nom, recentes = ligne[len(_DEBUT):-len(_FIN)].removesuffix(MARQUE), set()
    for type_, note in reversed(_PLUS_RECENTES.items()):
        if nom.endswith(note):
            nom, recentes = nom.removesuffix(note), recentes | {type_}
    return nom, frozenset(recentes)


# ─── Les faits du marché, corrigés ────────────────────────────────────────────

_MOIS = {numero: nom for nom, numero in _MONTHS_FR.items()}
_VIDES = (None, "", [], {})
# Ces mots font d'une valeur l'ancienne : « au lieu du 17/12/2026, lire 18/12/2026 », « le 17/12/2026 à 12h00, est reportée au… ».
_ANCIENNE_AVANT = re.compile(r"(?:au lieu d|place d|et non|non pas|initialement|precedemment|anciennement|ancienne)[^.;\d]{0,60}$")
_ANCIENNE_APRES = re.compile(r"(?:\s*(?:a|avant)?\s*\d\d?\s?(?:heures?|h|:)\s?(?:\d\d)?)?[\s,»\")]*(?:est|sont|a ete|ont ete)\s+(?:\w+\s+)?"
                             r"(?:remplac|report|repouss|prolong|prorog|decal|modifi|port)")
# La fin d'une question, sans passer à un autre paragraphe : « … de 16 mois est-il maintenu ? »
_QUESTION = re.compile(r"(?:(?!\n\s*(?:\n|\d+\s?[.)°]|[-•*])|question|reponse)[^.!?]){0,200}\?")


class _Texte:
    """Le texte d'un additif, où se cherche la preuve d'une valeur."""

    def __init__(self, brut: str):
        self.brut, self.plie = brut, _strip_accents(brut.lower())

    def autour(self, m: re.Match) -> str:
        """Le passage du document où tombe une position du texte plié."""
        return _excerpt_around(self.brut, _position_d_origine(self.brut, m.start()), _position_d_origine(self.brut, m.end() - 1) + 1)

    def passage(self, valeur: str, sujet: str, autre: str = r"(?!)", portee: int = 250) -> Optional[str]:
        """Le passage qui dit cette valeur (un motif) de ce sujet : ni l'ancienne, ni celle que cite la question d'un candidat, ni celle
        d'un `autre` sujet, s'il est nommé plus près devant elle."""
        for m in re.finditer(valeur, self.plie):
            avant = self.plie[max(0, m.start() - portee):m.start()]
            nommes = list(re.finditer(rf"(?P<autre>{autre})|{sujet}", avant))
            du_sujet = not nommes[-1]["autre"] if nommes else re.search(sujet, self.plie[m.end():m.end() + portee])
            if du_sujet and not (_ANCIENNE_AVANT.search(avant) or _ANCIENNE_APRES.match(self.plie, m.end())
                                 or _QUESTION.match(self.plie, m.end())):
                return self.autour(m)
        return None


def _motif_date(jour: date) -> str:
    d, m, a = jour.day, jour.month, jour.year
    return (rf"(?<!\d)0?{d}\s?[/.\-]\s?0?{m}\s?[/.\-]\s?(?:{a}|{a % 100:02d})(?!\d)|(?<!\d){a}-{m:02d}-{d:02d}(?!\d)"
            rf"|(?<!\d)0?{d}(?:\s?er)?\s+{_MOIS[m]}\b(?:\s+{a}(?!\d)|(?!\s+\d{{4}}))")


def _motif_nombre(nombre: float, unite: str) -> str:
    entier, _, decimales = f"{nombre:g}".partition(".")
    return rf"(?<![\d.,/]){entier}" + (rf"[.,]{decimales}0*" if decimales else r"(?:[.,]0+)?") + rf"\)?\s*{unite}"


def _nombre(valeur: Any) -> Optional[float]:
    trouve = re.search(r"\d+(?:[.,]\d+)?", str(valeur))
    return float(trouve[0].replace(",", ".")) if trouve else None


def _quantites(valeur: Any) -> list[str]:
    """Le motif de chaque quantité d'une phrase, avec son unité : « 14 mois », « 1/3 000 par jour »."""
    dit = re.sub(r"(?<=\d)\s(?=\d{3}(?!\d))", "", _strip_accents(str(valeur or "").lower()))
    unites = {"€": "(?:€|euro)", "euro": "(?:€|euro)"}
    return [rf"(?<![\d.,/]){re.sub(r'(?<=[0-9])(?=(?:[0-9]{3})+(?![0-9]))', r'[ ]?', re.escape(n))}(?![\d/]|[.,]\d)"
            + (rf"\)?\s*{unites.get(u, u)}" if u else "")
            for n, u in re.findall(r"(\d+(?:[.,/]\d+)*)\s*(mois|semaine|jour|an(?![a-z])|annee|%|€|euro)?", dit)]


# (ce que l'IA propose, la valeur connue, l'additif) → (la nouvelle valeur, le passage qui la dit), ou None
Lecteur = Callable[[Any, Any, _Texte], Optional[tuple[Any, str]]]


def _date(sujet: str, autre: str = r"(?!)") -> Lecteur:
    def lire(propose, connue, texte):
        jour, connu = parse_french_date(str(propose or "")), parse_french_date(str(connue or ""))
        jour = jour and remise.dans_son_annee(jour, texte.plie, connu)
        if jour is None or jour == connu:
            return None
        passage = texte.passage(_motif_date(jour), sujet, autre)
        return passage and (jour.isoformat(), passage)
    return lire


def _quantite(sujet: str, autre: str) -> Lecteur:
    """Chaque quantité nouvelle est écrite, et l'une au moins est bien celle du sujet : « plafonnées à 15 % » ne dit pas les pénalités."""
    def lire(propose, connue, texte):
        connues = _quantites(connue)
        nouvelles = [q for q in _quantites(propose) if q not in connues]
        passage = next((p for q in nouvelles if (p := texte.passage(q, sujet, autre))), None)
        return (propose, passage) if passage and all(texte.passage(q, sujet) for q in nouvelles) else None
    return lire


def _heure(jour, connue, texte):
    """L'heure de la remise, à son jour du moment (`jour`)."""
    lue = remise.lire(texte.plie, parse_french_date(str(jour or "")))
    return (lue.heure, remise.extrait(texte.brut, lue)) if lue and lue.heure not in (None, connue) else None


def _nombre_de(sujet: str, unite: str) -> Lecteur:
    def lire(propose, connue, texte):
        nombre = _nombre(propose)
        if nombre is None or nombre == _nombre(connue):
            return None
        passage = texte.passage(_motif_nombre(nombre, unite), sujet)
        return passage and (propose, passage)
    return lire


def _validite(propose, connue, texte):
    """« 120 jours » s'écrit aussi « 4 mois »."""
    jours = _nombre(propose)
    en_mois = jours and jours % 30 == 0 and jours != _nombre(connue) and texte.passage(_motif_nombre(jours / 30, "mois"), "validite")
    return _nombre_de("validite", "jours?")(propose, connue, texte) or (en_mois and (propose, en_mois)) or None


def _variantes(propose, connue, texte):
    if not isinstance(propose, bool) or propose is connue:
        return None
    for m in re.finditer(r"(?:aucune )?variantes?\b[^.?]{0,80}?\b(?:autoris|admis|accept|permis|interdi)\w*", texte.plie):
        if bool(re.search(r"\b(?:pas|plus|non|aucune|interdi)", m[0])) is not propose and not _QUESTION.match(texte.plie, m.end()):
            return propose, texte.autour(m)
    return None


def _obligation(propose, connue, texte):
    """Une visite devient obligatoire, jamais l'inverse : l'IA ne lève pas une obligation. « La visite est-elle obligatoire ? Oui. »"""
    m = propose is True and not connue and re.search(r"visite[^.]{0,200}?obligatoire", texte.plie)
    return (True, texte.autour(m)) if m else None


REMISE, HEURE = "date_limite_reponse", "heure_limite_reponse"
# Un fait (« visite_site.date » : la date de la visite) : la pièce qui le porte d'ordinaire, et comment se lit sa nouvelle valeur.
_FAITS: dict[str, tuple[str, Lecteur]] = {
    "date_limite_reponse": ("rc", _date("limite|remise|depot|reception|plis|offres?|candidatures?|dlro|cloture|echeance",
                                        r"visite|question|renseignement|publication|reunion|ouverture(?:\s+des\s+(?:plis|offres))?|envoi")),
    "heure_limite_reponse": ("rc", _heure),
    "date_limite_questions": ("rc", _date("question|renseignement|demande|precision", "visite")),
    "visite_site.date": ("rc", _date("visite")),
    "visite_site.obligatoire": ("rc", _obligation),
    "validite_offres_jours": ("rc", _validite),
    "variantes_autorisees": ("rc", _variantes),
    "duree_marche": ("ccap", _quantite("duree|delais?", "prepar|garantie|parfait|validite|paiement|question|remise|offre")),
    "penalites_retard": ("ccap", _quantite("penalit", "plafon")),
    "retenue_garantie_pct": ("ccap", _nombre_de("retenue", r"(?:%|pour\s?cent)")),
    "conditions_paiement.delai_jours": ("ccap", _nombre_de("paiement|mandatement|paye", "jours?")),
    "conditions_paiement.avance_pct": ("ccap", _nombre_de("avance", r"(?:%|pour\s?cent)")),
}
CRITERES = "criteres_jugement"
CLE_INFOS = "additifs"
# Jamais repris sans preuve ; les deux premiers se contrôlent sur les pièces du dossier.
_PROUVES = frozenset({"points_a_eclaircir", "lieu_execution", CLE_INFOS, *(fait.partition(".")[0] for fait in _FAITS)})


def _valeur(infos: dict, fait: str) -> Any:
    cle, _, partie = fait.partition(".")
    valeur = infos.get(cle)
    return valeur if not partie else valeur.get(partie) if isinstance(valeur, dict) else None


def _poser(infos: dict, fait: str, valeur: Any) -> None:
    cle, _, partie = fait.partition(".")
    infos[cle] = {**(infos[cle] if isinstance(infos.get(cle), dict) else {}), partie: valeur} if partie else valeur


def _grille(criteres: Any) -> list[tuple[set, Optional[float]]]:
    return [({m for m in mots_du_nom(str(c.get("nom"))).split() if len(m) > 2} - {"des", "les"}, _nombre(c.get("poids")))
            for c in criteres or [] if isinstance(c, dict)]


def _meme_grille(a: list, b: list) -> bool:
    """Les mêmes critères aux mêmes poids, même nommés un peu autrement."""
    restants = list(b)
    for mots, poids in a:
        proche = max(restants, key=lambda critere: len(critere[0] & mots), default=(set(), None))
        if not proche[0] & mots or proche[1] != poids:
            return False
        restants.remove(proche)
    return not restants


def _criteres(proposes, connus, texte) -> Optional[tuple[list, str]]:
    """Une nouvelle grille, entière : au moins deux critères, cent au total, chaque poids écrit dans l'additif."""
    grille = _grille(proposes)
    poids = [p for _, p in grille if p is not None]
    if len(poids) < max(2, len(grille)) or abs(sum(poids) - 100) > 0.5 or _meme_grille(grille, _grille(connus)):
        return None
    passages = [texte.passage(_motif_nombre(p, r"(?!\d)"), "critere|ponderation|notation|jugement", portee=600) for p in poids]
    return ([c for c in proposes if isinstance(c, dict)], passages[0]) if all(passages) else None


def _change(traces: dict, fait: str, lire: Lecteur, propose: Any, connue: Any, piece: str, texte: _Texte) -> Optional[tuple]:
    """(la nouvelle valeur,) de ce fait, et sa trace ; None s'il ne change pas. Un additif qui revient à ce que disait le dossier lui rend
    sa valeur, et rien n'est plus changé ; un additif qui redit celle d'un autre en devient la source."""
    lu = lire(propose, connue, texte)
    if fait in traces:
        connue = traces[fait]["avant"]
        redit = lire(propose, connue, texte)
        if lu and redit is None:
            del traces[fait]
            return (connue,)
        lu = redit
    if lu is None:
        return None
    traces[fait] = {"source": {"document": piece, "page": None, "excerpt": lu[1]}, "avant": connue}
    return lu[:1]


def corriger(infos: Optional[dict], criteres: Optional[list], lectures: Iterable[dict], pieces: Collection = ()) -> tuple[dict, list]:
    """Les faits et les critères du marché, corrigés par ce que l'IA a lu des additifs, du plus ancien au plus récent. `pieces` : le règlement
    et le CCAP, qui disent l'heure de la remise ; `infos` ne la porte que si un additif la change.

    `infos["additifs"]` garde, pour chacun, l'additif qui le change et le passage qui le dit (écrits comme la source d'un champ critique), et
    la valeur que donnait le dossier, sans aucun additif : {"date_limite_reponse": {"source": {"document": "Additif n°1.pdf", "page": None,
    "excerpt": "… reportée au 17/01/2027 à 12h00"}, "avant": "2027-01-10"}}."""
    infos, criteres = dict(infos or {}), criteres or []
    if HEURE not in (infos.get(CLE_INFOS) or {}):
        du_reglement, _ = remise.du_dossier(pieces, parse_french_date(str(avant(infos, REMISE) or "")))
        infos[HEURE] = du_reglement.heure if du_reglement else None
    traces = dict(infos.pop(CLE_INFOS, None) or {})
    for lecture in lectures:
        piece, recentes = lire_entete(lecture["texte"])
        texte = _Texte(lecture["texte"].partition("\n")[2])
        proposes = lecture.get("infos_marche") if isinstance(lecture.get("infos_marche"), dict) else {}
        for fait, (porteuse, lire) in _FAITS.items():
            connue, propose = _valeur(infos, fait), infos.get(REMISE) if fait == HEURE else _valeur(proposes, fait)
            if (porteuse not in recentes or connue in _VIDES) and (nouvelle := _change(traces, fait, lire, propose, connue, piece, texte)):
                _poser(infos, fait, *nouvelle)
                if fait == "visite_site.date":          # les détails du dossier disaient l'ancienne
                    _poser(infos, "visite_site.details", _valeur(proposes, "visite_site.details"))
        if ("rc" not in recentes or not criteres) and (
                nouvelle := _change(traces, CRITERES, _criteres, lecture.get(CRITERES), criteres or None, piece, texte)):
            criteres = nouvelle[0] or []
        for fait, valeur in proposes.items():          # ce que le dossier ne disait pas
            if fait not in _PROUVES and valeur not in _VIDES and infos.get(fait) in _VIDES:
                infos[fait] = valeur
    if HEURE not in traces:
        del infos[HEURE]
    return infos | ({CLE_INFOS: traces} if traces else {}), criteres


def date_des_questions(infos: Optional[dict]) -> Optional[dict]:
    """La date limite des questions qu'un additif a changée, écrite comme par services/date_questions.py ; None sinon."""
    if not (lu := source(infos, "date_limite_questions")):
        return None
    jour = parse_french_date(infos["date_limite_questions"])
    return {"document": lu["document"], "page": lu.get("page"), "extrait": lu["excerpt"], "statut": "trouvee", "regle": "absolue", "date": jour.isoformat(),
            "heure": _time_near_date(lu["excerpt"], jour), "jours": None, "motif": None}


def source(infos: Optional[dict], fait: str) -> Optional[dict]:
    """La source d'un fait qu'un additif a changé ; None s'il vient du dossier."""
    trace = ((infos or {}).get(CLE_INFOS) or {}).get(fait)
    return trace["source"] if trace else None


def avant(infos: Optional[dict], fait: str) -> Any:
    """Ce que le dossier dit de ce fait, sans aucun additif."""
    trace = ((infos or {}).get(CLE_INFOS) or {}).get(fait)
    return trace["avant"] if trace else (infos or {}).get(fait)
