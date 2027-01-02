"""La forme du marché, lue sans IA : un accord-cadre à bons de commande (sa durée, ses reconductions, son maximum) ou des tranches.

Le délai d'exécution n'en dit rien : dans un accord-cadre, chaque commande a le sien. Or c'est ce qui engage l'entreprise pour quatre
ans, souvent sans aucun montant garanti. Synorix lit ces faits et leur passage ; il n'en tire aucun avis."""
from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from itertools import islice
from typing import Optional

from models.project import TYPE_AE, types_portant
from services.accords import accord
from services.listes_texte import Texte, en_capitales, ligne_de_sommaire
from services.rc_article import phrase_entiere

BONS, SUBSEQUENTS, TRANCHES = "bons_de_commande", "marches_subsequents", "tranches"

# Toutes ces expressions se lisent sur un texte sans accents ni capitales, aux positions de l'original.
# « Les marchés à bons de commande » (un logiciel de facturation les cite tous) et « du marché, de la tranche considérée ou du bon de commande »
# (les pénalités du CCAG), ou « les montants fermes du marché (tranches fermes, bons de commande notifiés) », ne disent rien de celui-ci.
_ACCORD = r"(?:accords?[\s–—-]{1,3}cadres?|(?:marche|presents marches)(?: publics?)?(?: de travaux)?)"
_FORMES = (
    (BONS, re.compile(rf"\b{_ACCORD}\b(?:(?!\bpas\b|\btranches?\b|\bsubsequents?\b)[^.;:]){{0,120}}?\bbons\s+de\s+commandes?\b")),
    # « L'accord-cadre avec maximum, mixte : ⏎ - Bons de commande pour les prix du BPU. ⏎ - Marché subséquent pour les prix hors BPU (devis). »
    (BONS, re.compile(rf"\b{_ACCORD}\b[^.;:]{{0,80}}?\bmixte\b[^.;]{{0,60}}?\bbons?\s+de\s+commandes?\b")),
    (SUBSEQUENTS, re.compile(r"\baccords?[\s–—-]{1,3}cadres?\b[^.;:]{0,120}?\bmarches?\s+subsequents?\b")),
)
# … ou « Les prestations non prévues au BPU feront l'objet de marchés subséquents » : ce que le bordereau ne chiffre pas passe par un devis
_AU_BORDEREAU = r"(?:hors|non\s+prevue?s?\s+(?:au|dans\s+le))\s+(?:bpu|bordereau)\b"
_HORS_BORDEREAU = re.compile(rf"\bmarches?\s+subsequents?\b[^.;]{{0,80}}?\b{_AU_BORDEREAU}|\b{_AU_BORDEREAU}[^.;]{{0,80}}?\bmarches?\s+subsequents?\b")
# « Le présent marché constitue un marché ordinaire », « Forme du contrat : marché ordinaire » : dit, le reste du dossier ne le contredit plus.
# Une case à cocher (« ☐ Marché ordinaire ☒ Accord-cadre ») ou un choix (« un marché ordinaire ou un accord-cadre ») ne le dit pas.
_ORDINAIRE = re.compile(r"\b(?:constitue|est|agit|objet|concerne|(?:forme|type|nature)s? (?:de |du |d.)?(?:marche|contrat)s?)\b"
                        r"(?:(?!\b(?:pas|ni|accords?)\b)[^.;☐□☒☑]){0,40}?\bmarches?(?:\s+publics?)?\s+(?:ordinaire|simple)s?\b(?!\s*(?:/|,|ou\b))")
_SANS_OBJET = re.compile(r"\b(?:sans\s+objet|neant|non\s+concerne|non\s+applicable)\b")
_NIE = re.compile(r"\b(?:pas|aucune?|ni|sans)\b[^.;]{0,40}$")

_EN_LETTRES = {"un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "six": 6, "sept": 7, "huit": 8, "neuf": 9, "dix": 10,
               "douze": 12, "vingt-quatre": 24, "trente-six": 36, "quarante-huit": 48}
_LETTRES = "|".join(sorted((m.replace("-", r"[\s-]") for m in _EN_LETTRES), key=len, reverse=True))


def _nombre(nom: str) -> str:
    """« 3 », « trois », « trois (3) » : le chiffre entre parenthèses l'emporte."""
    return rf"(?P<{nom}>\d{{1,2}}|{_LETTRES})(?:\s*\(\s*(?P<{nom}_ch>\d{{1,2}})\s*\))?"


_RECONDUIRE = re.compile(r"\b(?:reconduct\w+|reconduits?|renouvel\w+)\b")
_FOIS = tuple(re.compile(motif) for motif in (
    rf"\b{_nombre('n')}\s+fois\b", rf"\breconductions?\s*:\s*{_nombre('n')}\b",
    rf"\b{_nombre('n')}\s+(?:reconductions?|renouvellements?|periodes?\s+(?:de\s+reconduction|supplementaires?|successives?))\b"))
# « Durée maximale de l'accord-cadre : quatre ans, reconductions comprises » n'est pas la période ferme.
_INITIALE = re.compile(rf"\b(?:periode|duree)\b(?:(?!\b(?:maxim|total|global))[^.;,(]){{0,60}}?(?:\bde|\ba|\bd'|:)\s*{_nombre('n')}\s+(?P<unite>ans?|annees?|mois)\b")
# « 3 ans renouvelable 1 fois pour 1 an pour une durée totale de 4 ans », dans la case « Durée » d'un tableau
_PUIS_RECONDUIT = re.compile(rf"\b{_nombre('n')}\s+(?P<unite>ans?|annees?|mois)\b[\s,]*(?:(?:fermes?|est|puis)\s+){{0,2}}(?:tacitement\s+)?(?:reconductible|renouvelable)s?\b")
# « Durée | 12 mois – 3 reconductions soit 48 mois »
_PUIS_N_FOIS = re.compile(rf"\bduree\W{{1,5}}{_nombre('n')}\s+(?P<unite>ans?|annees?|mois)\s*[–—+,(-]\s*(?:\d{{1,2}}|{_LETTRES})\s+(?:reconductions?|renouvellements?)\b")
_EN_TOUT = re.compile(rf"\bduree\s+(?:maxim|total|global)\w*\b[^.;,(]{{0,60}}?(?:\bde|\ba|:)\s*{_nombre('n')}\s+(?P<unite>ans?|annees?|mois)\b[^.;]{{0,40}}?\breconductions?\b")
# « Quelle que soit la date de commencement, il se terminera le 31 décembre 2027. Il est reconductible trois fois. »
_JUSQU_AU = re.compile(r"\b(?:se\s+termin\w+|prend\w*\s+fin|s.acheve\w*|expire\w*|arrive\w*\s+a\s+echeance|jusqu.au)\s+(?:le\s+|au\s+)?"
                       r"(?P<jour>\d{1,2}(?:er)?\s+(?:janvier|fevrier|mars|avril|mai|juin|juillet|aout|septembre|octobre|novembre|decembre)\s+20\d\d|\d\d/\d\d/20\d\d)\b")
# « La durée de validité de l'accord-cadre est de 36 mois », ou la case d'un tableau : « Durée 36 mois ».
_DU_CONTRAT = (
    re.compile(rf"\bduree\s+(?:(?:de\s+validite|globale|totale|maximale)\s+)?(?:de\s+l.accord[\s–—-]{{1,3}}cadre|du\s+(?:present\s+)?(?:marche|contrat))\s+"
               rf"(?:est|:)\s*(?:fixee\s+a\s+|de\s+)?{_nombre('n')}\s+(?P<unite>ans?|annees?|mois)\b"),
    re.compile(rf"^[^\w\n]*duree[^\S\n|:]*[|:]?[^\S\n]*{_nombre('n')}[^\S\n]+(?P<unite>ans?|annees?|mois)[^\w\n]*$", re.M),
)
# « En cas d'absence de réponse non justifiée aux marchés subséquents, le titulaire encourt une pénalité de 500 € »
_SANS_REPONSE = re.compile(r"\b(?:absence|defaut)\s+(?:de\s+)?(?:reponse|(?:remise\s+d.\s?)?offre)\b[^.;€]{0,160}?\bpenalite\b(?:(?!\bjour)[^.;€]){0,60}?"
                           r"(?P<montant>\b\d[\d .\u00a0\u202f]{0,9}(?:,\d\d)?)\s*(?:€|euros?)(?:\s*(?P<taxe>h\.?t|ttc|t\.t\.c))?(?![^.;\n]{0,20}\bjour)")
_CONCLU = re.compile(r"\b(?:conclus?e?s?|passee?s?|etablie?s?)\b[^.;]{0,60}?\b(?=(?:periode|duree)\b)")
# « Une durée maximale de reconduction de 3 ans » n'est pas la durée totale.
_TOTALE = re.compile(rf"\b(?:total\w*|maxim\w+|globale|exced\w+|depass\w+|comprises?|soit)\b(?:(?!\breconduct)[^.;]){{0,60}}?\b{_nombre('n')}\s+(?P<unite>ans?|annees?|mois)\b")
# « Ils pourront par ailleurs prendre la forme d'un accord-cadre à bons de commande » : les marchés à venir, pas celui-ci.
_EVENTUELLE = re.compile(r"\bp(?:eut|euvent|ourra|ourront)\b[^.;]{0,40}\bforme\s+(?:d.|de)\s*(?:un\s+|des\s+)?$")
_LIGNE_MAX = 300
_PASSAGES = 40                                # un règlement parle une dizaine de fois de sa durée
_PASSAGE_MAX = 400                            # au-delà, une citation ne se retrouve plus d'un coup d'œil
_AUTOUR = 320                                 # la durée et ses reconductions tiennent en deux phrases

_CHIFFRES = r"(?:\d{1,3}(?:[ .\u00a0\u202f]\d{3})+|\d{4,9})(?:[,.]\d{2})?"
_MONTANT = rf"(?P<montant>{_CHIFFRES})\s*(?:€|euros?)(?:\s*(?P<taxe>h\.?t|ttc|t\.t\.c))?"
_UN_MONTANT = re.compile(_MONTANT)
_SANS_MINIMUM = re.compile(r"\b(?:sans|aucun|pas\s+de)\s+(?:montant\s+)?(?:minimum|mini)\b")
# « Les montants minimum et maximum sont les suivants : ⏎ - Montant minimum annuel : 250 000 € » : chaque montant est à son propre mot
# « une avance est due quand le montant minimum est supérieur à 50 000 € » ne le chiffre pas.
_MINIMUM = re.compile(rf"\b(?:montant\s+minim\w+|minimum)\b(?:(?!\bmaxim|\b(?:superieur|inferieur))[^.;€]){{0,80}}?{_MONTANT}")
_MAXIMUM = re.compile(rf"\b(?:montants?\s+maxim\w+|maximum)\b(?:(?!\bminim|\b(?:superieur|inferieur))[^.;€]){{0,120}}?{_MONTANT}")
# « Montant minimum HT sur 3 ans | Montant maximum HT sur 3 ans ⏎ 50 000.00 € | 500 000,00 € » : deux en-têtes, puis leurs deux cases
_EN_TABLEAU = re.compile(rf"\bmontants?\s+minim\w+\b(?P<sur_mini>[^.;:€]{{0,50}}?)\bmontants?\s+maxim\w+\b(?P<sur_maxi>[^.;:€]{{0,50}}?)\s"
                         rf"(?P<mini>{_CHIFFRES})\s*€[^\S\n]*(?:h\.?t\.?)?[\s|]*(?P<maxi>{_CHIFFRES})\s*€")
# « Pour le lot n°01 – Quartiers nord ⏎ Période | Minimum HT | Maximum HT ⏎ 1 | 1 000,00 € | 90 000,00 € ⏎ Total | 1 000,00 € | 90 000,00 € »,
# ou un seul tableau, « Lot(s) | Minimum HT | Maximum HT », une rangée par lot
_SOMME = rf"(?:{_CHIFFRES}|\d{{1,3}}(?:[,.]\d{{2}})?)"
_RANGEE_DE_MONTANTS = re.compile(rf"[\s|]*\b(?P<nom>\d{{1,2}}|total)[\s|]+(?P<mini>{_SOMME})\s*€[\s|]+(?P<maxi>{_SOMME})\s*€")
_TETE_DE_MONTANTS = re.compile(r"\b(?:periodes?|(?P<lots>lots?)(?:\(s\))?)[\s|]+minimum\s*(?P<taxe>h\.?t|ttc)?\.?[\s|]+maximum\s*(?:h\.?t|ttc)?\.?[\s|]*\n")
_LOT_AU_DESSUS = re.compile(r"(?:^|\n)\W{0,4}(?:pour\s+le\s+)?lot\s*(?:n\s?[°o]?\s*)?0*(?P<lot>\d{1,3})\b[^\n]{0,200}\n\W*$")
_PERIODE = re.compile(r"\bsur\s+(?P<n>\d{1,2})\s+(?P<unite>ans?|mois)\b")
_PAR_AN = re.compile(r"\b(?:annuels?|par\s+an|par\s+periode)\b")
_MAXIMUM_PAR_LOT = re.compile(r"\bmaxim\w+\b[^.;€]{0,80}?\blots?\b")
# « attribué à trois opérateurs économiques au maximum », « nombre maximal de titulaires : 3 », « un maximum de 4 titulaires »
_RETENUS = r"(?:titulaires|attributaires|operateurs\s+economiques|entreprises|prestataires)"
_TITULAIRES = tuple(re.compile(motif) for motif in (
    rf"\b(?:attribue\w*|conclu\w*|passe\w*|retien\w+|retenu\w*|multi\W?attributaires?)\b[^.;:]{{0,60}}?\b{_nombre('n')}\s+{_RETENUS}\b",
    rf"\bnombre\s+(?:maxi\w+\s+)?(?:de\s+|d.)(?:titulaires|attributaires)\b[^.;:\d]{{0,30}}?[:=]?\s*{_nombre('n')}\b",
    rf"\bmaximum\s+(?:de\s+)?{_nombre('n')}\s+(?:titulaires|attributaires)\b"))
_PLUSIEURS = re.compile(r"\bmulti\W?attributaires?\b")
_LIGNE_DE_LOT = re.compile(rf"^\W{{0,4}}lot\s*(?:n\s?°?\s*)?(?P<lot>\d{{1,3}})\b(?P<nom>[^\n€]{{0,120}}?){_MONTANT}", re.M)
# « Lot n°2 - Logements - Agence des Pins - montant maximum ⏎ 90 000,00 € HT » : le maximum de chaque lot, dans son intitulé
_MAXIMUM_DE_SON_LOT = re.compile(rf"\blot\s*(?:n\s?[°o]?\s*)?0*(?P<lot>\d{{1,3}})\b(?:(?!\blots?\b|€)[^;]){{0,250}}?\bmontants?\s+maxim\w+\W{{0,5}}(?:de\s+)?{_MONTANT}")
_LISTE_DES_LOTS = 2500                        # caractères après « un maximum pour chaque lot à savoir : »

# « une tranche ferme et 3 tranches optionnelles », ou celles-ci seules : « Le présent marché comporte les deux (2) tranches optionnelles suivantes »
_TRANCHES = re.compile(r"(?:\btranche\s+ferme\b[^.;:]{0,60}?|\b(?:comport|comprend|compren|prevoi|compos|decompos)\w*\s+(?:(?:les|de|en|egalement|aussi)\s+){0,2})"
                       rf"\b{_nombre('n')}\s+tranches?\s+(?:optionnelle|conditionnelle)s?\b")

# « Tranche optionnelle 1 | Lots 4 et 5 | Ravalement… » : un tableau range les tranches par lot ; « déclinée en tranches optionnelles sur
# 7 lots (n° 3, 4 et 9) ». Un autre lot n'en a pas.
_NUMEROS = r"(?P<lots>\d{1,2}(?!\d|[a-z])(?:\s*(?:,|;|&|\bet\b)\s*\d{1,2}(?!\d|[a-z]))*)"
_LES_LOTS = rf"lots?\s*\(?\s*(?:n\s?[°o]?s?\s*)?{_NUMEROS}"
_TRANCHE_DU_LOT = re.compile(rf"\btranche\s+(?:optionnelle|conditionnelle)\s+(?:n\s?[°o]?\s*)?(?P<n>\d{{1,2}})\b(?:[\s|:–—-]{{1,6}}{_LES_LOTS})?")
_TRANCHES_SUR_DES_LOTS = re.compile(rf"\btranches?\s+(?:optionnelle|conditionnelle)s?\s+(?:sur|pour)\s+(?:les?\s+)?(?:\d{{1,2}}\s+)?{_LES_LOTS}")


# « Opérations comprises entre 50 000.01€ HT et 100 000.00€ HT : un rabais de 5% », « une remise de 3 % pour toute commande supérieure à 20 000 € »
_TAUX = r"\b(?:rabais|remise|ristourne|reduction)\b[^.;\n%€]{0,40}?(?P<taux>\d{1,2}(?:[,.]\d{1,2})?)\s*%"
_TAXE = r"(?:\s*(?P<taxe>h\.?t|ttc|t\.t\.c)\b)?"
_DE_A = (rf"\bentre\s+(?P<de>{_CHIFFRES})\s*(?:€|euros?)?(?:\s*(?:h\.?t|ttc)\b)?\.?\s+et\s+(?P<a>{_CHIFFRES})\s*(?:€|euros?){_TAXE}",
         rf"\b(?:superieure?s?\s+(?:ou\s+egale?s?\s+)?a|au[\s-]dela\s+de|a\s+partir\s+de)\s+(?P<de>{_CHIFFRES})\s*(?:€|euros?){_TAXE}")
_RABAIS = tuple(re.compile(motif) for bornes in _DE_A for motif in (rf"{bornes}[^.;\n%€]{{0,40}}{_TAUX}", rf"{_TAUX}[^.;\n%€]{{0,80}}{bornes}"))
_UNE_COMMANDE = re.compile(r"\b(?:commandes?|devis|operations?|bons?)\b")
_AU_CHOIX = re.compile(r"\b(?:propos\w+|consent\w+|peut|pourra|eventuel\w*|souhait\w+)\b")          # l'entreprise l'offre, l'acheteur ne l'impose pas


def _chiffre(m: re.Match, nom: str = "n") -> Optional[int]:
    ecrit = m[f"{nom}_ch"] or m[nom]
    if not ecrit:
        return None
    return int(ecrit) if ecrit.isdigit() else _EN_LETTRES.get(re.sub(r"\s", "-", ecrit))


def _duree(m: Optional[re.Match]) -> Optional[str]:
    """« 1 an », « 48 mois », comme le dossier l'écrit."""
    n = m and _chiffre(m)
    if not n:
        return None
    unite = "mois" if m["unite"] == "mois" else "ans" if n > 1 else "an"
    return f"{n} {unite}"


def _montant(m: re.Match) -> str:
    return _en_euros(m["montant"]) + {"h": " HT", "t": " TTC"}.get((m["taxe"] or " ")[0], "")


def _en_euros(ecrit: str) -> str:
    """« 50 000.00 », « 50.000,00 » : 50 000 €."""
    entiers, centimes = re.fullmatch(r"(.*?)(?:[,.](\d{2}))?", ecrit).groups()
    return f"{int(re.sub(r'[^0-9]', '', entiers)):,}".replace(",", " ") + (f",{centimes}" if centimes and centimes != "00" else "") + " €"


def _du_tableau(m: re.Match, cle: str) -> str:
    """Le montant de sa case, et ce que son en-tête en dit : « HT sur 3 ans »."""
    entete = m[f"sur_{cle}"]
    periode = _PERIODE.search(entete)
    sur = "" if not periode else f" sur {periode['n']} {periode['unite']}" if (periode["n"], periode["unite"][:2]) != ("1", "an") else " par an"
    return _en_euros(m[cle]) + (" HT" if re.search(r"\bh\.?\s?t\b", entete) else "") + (sur or " par an" * bool(_PAR_AN.search(entete)))


def _titre(t: Texte, position: int) -> bool:
    """Un titre du sommaire (« ACCORD-CADRE A BONS DE COMMANDE 16 ») ou une parenthèse de titre."""
    debut = t.brut.rfind("\n", max(0, position - _LIGNE_MAX), position) + 1
    if t.plie.endswith("(", 0, position):
        return True
    if not debut and position > _LIGNE_MAX or len(t.brut[debut:debut + _LIGNE_MAX].partition("\n")[0]) == _LIGNE_MAX:
        return False                          # une phrase, pas un titre
    ligne = t.lignes(debut, 1)[0]
    return ligne_de_sommaire(ligne) or en_capitales(ligne.brut) and ligne.brut[-1:].isdigit()


def _dites(t: Texte, motif: re.Pattern[str]) -> Iterator[re.Match]:
    """Les passages qui le disent vraiment : ni un titre du sommaire, ni « Quantités (accord-cadre à bons de commande) : sans objet »."""
    for m in motif.finditer(t.plie):
        if not (_titre(t, m.start()) or _SANS_OBJET.search(t.plie, m.end(), m.end() + 60) or _NIE.search(t.plie[max(0, m.start() - 60):m.start()])):
            yield m


def _duree_et_reconductions(t: Texte) -> tuple[dict, Optional[re.Match]]:
    """(la durée ferme, si elle se reconduit, combien de fois, la durée totale, où c'est écrit)"""
    for m in islice(_dites(t, _RECONDUIRE), _PASSAGES):
        debut = max(0, m.start() - _AUTOUR)
        zone = t.plie[debut:m.end() + _AUTOUR]
        initiale = _PUIS_RECONDUIT.search(zone) or _PUIS_N_FOIS.search(zone) or _INITIALE.search(zone)
        if terme := initiale or _JUSQU_AU.search(zone):
            fois = next((f for motif in _FOIS if (f := motif.search(zone))), None)
            duree = _duree(initiale) if initiale else f"jusqu’au {t.brut[debut + terme.start('jour'):debut + terme.end('jour')]}"
            return {"duree": duree, "reconductible": True, "reconductions": fois and _chiffre(fois),
                    "duree_totale": _duree(_TOTALE.search(zone, terme.end()) or _EN_TOUT.search(t.plie))}, m
    for m in islice(_CONCLU.finditer(t.plie), _PASSAGES):
        if initiale := _INITIALE.match(t.plie, m.end()):
            return {"duree": _duree(initiale), "reconductible": False}, initiale
    if dite := next((m for motif in _DU_CONTRAT for m in _dites(t, motif)), None):
        return {"duree": _duree(dite), "reconductible": False}, dite
    return {}, None


def _en_colonnes(t: Texte) -> dict:
    """Le minimum et le maximum écrits en deux colonnes, pour toute la durée : la ligne « Total » des périodes, ou la seule période. Un tableau
    par lot, sous le nom du lot, ou une rangée par lot ; un seul tableau sans lot : les montants du marché. Au moindre doute, rien."""
    lus: dict[str, tuple[str, str]] = {}
    for tete in islice(_TETE_DE_MONTANTS.finditer(t.plie), _PASSAGES):
        rangees, fin = [], tete.end()
        while m := _RANGEE_DE_MONTANTS.match(t.plie, fin):
            rangees.append(m)
            fin = m.end()
        total = next((r for r in rangees if r["nom"] == "total"), rangees[0] if len(rangees) == 1 else None)
        lot = _LOT_AU_DESSUS.search(t.plie, max(0, tete.start() - _LIGNE_MAX), tete.start())
        siens = ({f"lot{int(r['nom'])}": r for r in rangees if r["nom"] != "total"} if tete["lots"]
                 else {f"lot{int(lot['lot'])}" if lot else "": total})
        if None in siens.values() or not siens or siens.keys() & lus.keys():
            return {}
        taxe = {"h": " HT", "t": " TTC"}.get((tete["taxe"] or " ")[0], "")
        lus |= {cle: (_en_euros(r["mini"]) + taxe, _en_euros(r["maxi"]) + taxe) for cle, r in siens.items()}
    minimums = {cle: mini for cle, (mini, _) in lus.items() if not mini.startswith("0 €")}
    montants = {"sans_minimum": bool(lus) and not minimums, "minimum": minimums.get("")}
    if "" in lus:
        return {**montants, "maximum": lus[""][1]} if len(lus) == 1 else {}
    return {**montants, "minimums": minimums, "maximums": {cle: maxi for cle, (_, maxi) in lus.items()}} if lus else {}


def _maximums(t: Texte) -> dict:
    """Le maximum de chaque lot, ou celui du marché."""
    siens = {(int(m["lot"]), _montant(m)) for m in islice(_MAXIMUM_DE_SON_LOT.finditer(t.plie), _PASSAGES)}
    if len(siens) > 1:                                # deux maximums pour un lot : lequel ?
        return {"maximums": {f"lot{lot}": montant for lot, montant in sorted(siens)}} if len({lot for lot, _ in siens}) == len(siens) else {}
    for m in islice(_MAXIMUM_PAR_LOT.finditer(t.plie), _PASSAGES):
        lignes = list(_LIGNE_DE_LOT.finditer(t.plie, m.end(), m.end() + _LISTE_DES_LOTS))
        if lignes:                                    # deux montants sur la ligne d'un lot : un minimum, un maximum, dans un ordre qu'on ignore
            seul = not any(_UN_MONTANT.search(t.plie, x.end(), max(x.end(), t.plie.find("\n", x.end()))) for x in lignes)
            return {"maximums": {f"lot{int(x['lot'])}": _montant(x) for x in lignes}} if seul else {}
    if m := _EN_TABLEAU.search(t.plie):
        return {"maximum": _du_tableau(m, "maxi")}
    if m := _MAXIMUM.search(t.plie):
        return {"maximum": _par_an(t, m)}
    return {}


def _par_an(t: Texte, m: re.Match) -> str:
    return _montant(m) + (" par an" if _PAR_AN.search(t.plie, m.start(), m.end() + 30) else "")


def _titulaires(t: Texte) -> dict:
    """Combien d'entreprises l'accord-cadre retient : `plusieurs`, et leur nombre au plus quand le dossier le chiffre."""
    n = next((n for motif in _TITULAIRES for m in islice(_dites(t, motif), _PASSAGES) if (n := _chiffre(m)) and n > 1), None)
    return {"plusieurs": True, "titulaires": n} if n or any(_dites(t, _PLUSIEURS)) else {}


def _accord_cadre(t: Texte) -> tuple[Optional[dict], Optional[re.Match]]:
    for forme, motif in _FORMES:
        if m := next((m for m in _dites(t, motif) if not _EVENTUELLE.search(t.plie[max(0, m.start() - 60):m.start()])), None):
            duree, ou = _duree_et_reconductions(t)
            return {"forme": forme, **duree, **_titulaires(t), **_montants(t), **_sans_reponse(t, forme),
                    **({"hors_bordereau": True} if forme == BONS and _HORS_BORDEREAU.search(t.plie) else {})}, ou or m
    return None, None


def _sans_reponse(t: Texte, forme: str) -> dict:
    """Ce que coûte une consultation laissée sans réponse, quand chaque besoin en donne une."""
    m = next(_dites(t, _SANS_REPONSE), None) if forme == SUBSEQUENTS else None
    return {"penalite_sans_reponse": _montant(m)} if m else {}


def _montants(t: Texte) -> dict:
    """Le minimum et le maximum. Sous deux en-têtes de colonnes, la première somme qui suit « Maximum HT » est un minimum : le tableau ou rien."""
    if _TETE_DE_MONTANTS.search(t.plie):
        return {"sans_minimum": False, "minimum": None, **_en_colonnes(t)}
    return {**_maximums(t), **_minimum(t)}


def _minimum(t: Texte) -> dict:
    if _SANS_MINIMUM.search(t.plie):
        return {"sans_minimum": True, "minimum": None}
    tableau, phrase = _EN_TABLEAU.search(t.plie), _MINIMUM.search(t.plie)
    return {"sans_minimum": False, "minimum": _du_tableau(tableau, "mini") if tableau else _par_an(t, phrase) if phrase else None}


def _rabais(t: Texte) -> list[dict]:
    """Le rabais que l'acheteur impose selon le montant de la commande. Deux taux pour le même montant : rien."""
    lus: dict[tuple, str] = {}
    for motif in _RABAIS:
        for m in motif.finditer(t.plie):
            debut = t.plie.rfind("\n", max(0, m.start() - _LIGNE_MAX), m.start()) + 1
            ligne = t.plie[debut:m.end()]
            if not _UNE_COMMANDE.search(ligne) or _AU_CHOIX.search(ligne) or _NIE.search(t.plie[debut:m.start()]):
                continue
            bornes = m.groupdict()
            taxe = {"h": " HT", "t": " TTC"}.get((m["taxe"] or " ")[0], "")
            de, a = _en_euros(m["de"]), _en_euros(bornes["a"]) + taxe if bornes.get("a") else None
            taux = m["taux"].replace(".", ",") + " %"
            if lus.setdefault((de if a else de + taxe, a), taux) != taux:
                return []
    return [{"de": de, "a": a, "taux": taux} for (de, a), taux in lus.items()]


def _rabais_du_dossier(pieces: Iterable) -> dict:
    """Le premier, du règlement, du CCAP puis de l'acte d'engagement, qui en impose un ; un acte par lot : les mêmes dans chacun."""
    for type_ in ("rc", "ccap", TYPE_AE):
        types = types_portant(type_) if type_ != TYPE_AE else (TYPE_AE,)
        lus = [_rabais(Texte(texte)) for piece in pieces if (getattr(piece, "type", "") or "") in types and (texte := getattr(piece, "extracted_text", None))]
        lus = [lu for lu in lus if lu] if type_ != TYPE_AE else lus
        if lus and lus[0] and all(lu == lus[0] for lu in lus):
            return {"rabais": lus[0], "rabais_piece": type_}
    return {}


def _par_lot(t: Texte) -> tuple[Optional[dict], Optional[re.Match]]:
    """Combien de tranches optionnelles a chaque lot, quand le dossier range chacune par lot. Une seule dont il ne dit pas les lots : rien."""
    lignes = list(_dites(t, _TRANCHE_DU_LOT))
    rangees: dict[str, set[int]] = {}
    for m in lignes:
        for lot in re.findall(r"\d+", m["lots"] or ""):
            rangees.setdefault(m["n"], set()).add(int(lot))
    if rangees and rangees.keys() == {m["n"] for m in lignes}:
        lots = sorted({lot for siens in rangees.values() for lot in siens})
        return {f"lot{lot}": sum(lot in siens for siens in rangees.values()) for lot in lots}, next(m for m in lignes if m["lots"])
    if not lignes and (m := next(_dites(t, _TRANCHES_SUR_DES_LOTS), None)):
        return {f"lot{int(lot)}": None for lot in re.findall(r"\d+", m["lots"])}, m
    return None, None


def du_dossier(pieces: Iterable) -> tuple[Optional[dict], Optional[dict]]:
    """(ce que le règlement, à défaut le CCAP, dit de la forme du marché, où il le dit) ; (None, None) pour un marché ordinaire.

    Un formulaire national écrit « marché ou accord-cadre » pour tout le monde : l'acte d'engagement ne dit pas la forme, seulement les
    montants d'un accord-cadre que les deux autres annoncent sans les chiffrer."""
    ordinaire, accord_cadre, source = False, None, None
    for type_ in ("rc", "ccap"):
        for piece in pieces:
            texte = getattr(piece, "extracted_text", None)
            if (getattr(piece, "type", "") or "") not in types_portant(type_) or not texte:
                continue
            t = Texte(texte)
            if accord_cadre:                          # le reste de ce qui l'engage est parfois dans une autre pièce
                lu, ou = _accord_cadre(t)
                if lu and lu["forme"] == accord_cadre["forme"] and _completer(accord_cadre, lu):
                    source = _source(piece, t, ou)
                continue
            ordinaire = ordinaire or any(_dites(t, _ORDINAIRE))
            lu, ou = (None, None) if ordinaire else _accord_cadre(t)
            if lu is None and (ou := next(_dites(t, _TRANCHES), None)):
                lu = {"forme": TRANCHES, "optionnelles": _chiffre(ou)}
            if lu is None or lu["forme"] == TRANCHES:
                par_lot, tableau = _par_lot(t)
                if par_lot:
                    lu, ou = {"forme": TRANCHES, "optionnelles": None, "par_lot": par_lot}, tableau
            if lu and lu["forme"] == TRANCHES:
                return lu, _source(piece, t, ou)
            if lu:
                accord_cadre, source = lu, _source(piece, t, ou)
    if accord_cadre:
        actes = [lu for piece in pieces if getattr(piece, "type", "") == TYPE_AE and getattr(piece, "extracted_text", None)
                 and (lu := _en_colonnes(Texte(piece.extracted_text)))]
        if actes and all(lu == actes[0] for lu in actes):              # un acte par lot, chacun son maximum : lequel vaut pour le lot ouvert ?
            avant = dict(accord_cadre)
            _completer(accord_cadre, {"sans_minimum": False, "minimum": None, **actes[0]})
            if accord_cadre != avant:
                accord_cadre["montants_acte"] = True                   # la source dit où lire la durée ; eux sont ailleurs
        accord_cadre |= _rabais_du_dossier(pieces)
    return accord_cadre, source


def _source(piece, t: Texte, ou: re.Match) -> dict:
    passage = phrase_entiere(t, ou.start(), ou.end())[0]
    if len(passage) > _PASSAGE_MAX:                   # la case d'un tableau : aucun point ne la sépare des suivantes
        passage = " ".join(t.brut[t.brut.rfind("\n", 0, ou.start()) + 1:t.brut.find("\n", ou.end()) % (len(t.brut) + 1)].split())
    return {"document": piece.file_name, "page": None, "excerpt": passage}


def _completer(accord_cadre: dict, autre: dict) -> bool:
    """Ce que la première pièce ne dit pas, la suivante le dit ; vrai quand c'est là qu'il faut aller lire (la durée, à défaut les montants)."""
    sans_duree = not accord_cadre.get("duree")
    sans_maximum = not accord_cadre.keys() & {"maximum", "maximums"}
    sans_minimum = not (accord_cadre["sans_minimum"] or accord_cadre["minimum"] or accord_cadre.get("minimums"))
    groupes = [(sans_duree, ("duree", "reconductible", "reconductions", "duree_totale")), (sans_maximum, ("maximum", "maximums")),
               (sans_minimum, ("sans_minimum", "minimum", "minimums")), (not accord_cadre.get("plusieurs"), ("plusieurs", "titulaires")),
               (not accord_cadre.get("penalite_sans_reponse"), ("penalite_sans_reponse",)), (not accord_cadre.get("hors_bordereau"), ("hors_bordereau",))]
    pris: dict = {}
    for manque, cles in groupes:
        dit = {cle: autre[cle] for cle in cles if cle in autre}          # un groupe se prend entier : qui lit la durée lit aussi ses reconductions
        if manque and any(dit.values()):
            pris |= dit
    accord_cadre.update(pris)
    return "duree" in pris or sans_duree and bool(pris.keys() - {"penalite_sans_reponse", "hors_bordereau"})


_CADRE_REDACTION = (
    "{un_par_un} : ni chantier unique, ni quantités ni dates d'ensemble. Décris une commande courante, de la demande de l'acheteur à la facture "
    "(relevé sur place, devis, planification, exécution, contrôle, réception), les interventions urgentes, plusieurs commandes à la fois, et la "
    "continuité de l'équipe pendant toute la durée du contrat. Jamais de calendrier en semaines, de phasage ni de « durée du chantier » qui "
    "couvriraient le contrat entier : dans la fiche commune, CALENDRIER donne les étapes d'une commande courante, avec les délais que le dossier "
    "ou l'entreprise fixe. Le « délai » des VARIABLES CHANTIER, s'il y est, est celui d'une commande courante.")
_REDACTION = {
    BONS: ("accord-cadre à bons de commande", _CADRE_REDACTION.format(un_par_un="Les travaux se commandent un par un, au fil du contrat")),
    SUBSEQUENTS: ("accord-cadre à marchés subséquents", _CADRE_REDACTION.format(un_par_un="Chaque besoin donne lieu à un marché de plus, au fil du contrat")),
}


def pour_la_redaction(pieces: Iterable, lot: Optional[str] = None) -> str:
    """Ce que la rédaction doit savoir de la forme du marché : sans elle, un accord-cadre de quatre ans se raconte comme un seul chantier,
    avec un planning en semaines. Vide pour un marché ordinaire. Les montants n'y sont pas : le mémoire n'en parle jamais."""
    lu = du_lot({"value": du_dossier(pieces)[0]}, lot)["value"]
    if not lu:
        return ""
    if lu["forme"] == TRANCHES:
        n = lu["optionnelles"]
        return (f"FORME DU MARCHÉ : une tranche ferme et {accord(n, 'tranche optionnelle', 'tranches optionnelles') if n else 'des tranches optionnelles'}. "
                "Seule la tranche ferme est certaine, l'acheteur lance ou non les autres : dis ce que le lot fait dans chacune, et comment l'équipe "
                "reprend après une attente. Ne promets rien qui suppose que toutes soient lancées.")
    nom, consigne = _REDACTION[lu["forme"]]
    duree = lu.get("duree")
    if duree and lu["reconductible"]:
        duree += " reconductible" + (f" {lu['reconductions']} fois" if lu["reconductions"] else "") + (
            f" ({lu['duree_totale']} au plus)" if lu["duree_totale"] else "")
    return f"FORME DU MARCHÉ : {nom}{f', {duree}' if duree else ''}. {consigne}"


def du_lot(champ: Optional[dict], lot: Optional[str]) -> Optional[dict]:
    """Le même fait, avec les seuls montants du lot ouvert, ou ses seules tranches : rien pour un lot qui n'en a pas."""
    valeur = (champ or {}).get("value")
    if valeur and (par_lot := valeur.get("par_lot")):
        reste = {k: v for k, v in valeur.items() if k != "par_lot"}
        if not (numero := re.match(r"lot0*(\d+)", lot or "")):
            return {**champ, "value": reste}
        cle = f"lot{numero[1]}"                       # le lot 5a a les tranches du lot 5
        return {**champ, "value": {**reste, "optionnelles": par_lot[cle]}} if cle in par_lot else {**champ, "value": None, "source": None}
    if not valeur or "maximums" not in valeur:
        return champ
    reste = {k: v for k, v in valeur.items() if k not in ("maximums", "minimums")}
    maximum, minimum = valeur["maximums"].get(lot or ""), (valeur.get("minimums") or {}).get(lot or "")
    return {**champ, "value": {**reste, **({"minimum": minimum} if minimum else {}),
                               **({"maximum": maximum, "maximum_du_lot": True} if maximum else {})}}
