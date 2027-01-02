"""Le plan du mémoire quand le dossier en donne les chapitres, dans l'ordre de l'acheteur et sous ses titres.

Une offre peut être rejetée parce que son mémoire ne suit pas le cadre imposé. Le plan proposé suit donc le cadre de mémoire
joint au dossier, à défaut la liste que le règlement annonce (« le mémoire technique comprendra : … »), à défaut les sous-critères
qu'il note, un chapitre chacun : celui qui note trouve chaque réponse à sa place. Les parties du modèle s'y rangent :

- une sous-rubrique de l'acheteur devient une partie du chapitre, sous son titre à lui ; un chapitre sans sous-rubrique garde les
  parties du modèle qui traitent son sujet (``services/sujets_memoire.py``) ; ce que le modèle ne traite pas donne une partie nouvelle ;
- une partie du modèle ne sert qu'une fois : deux parties sur le même sujet se répéteraient ;
- ce que le dossier demande ailleurs (cahier des charges, additif) garde la partie du modèle qui le traite, dans le chapitre le plus
  proche ; de même un sous-critère noté que rien ne sert encore, qui a son propre chapitre quand aucun cadre n'est imposé ;
- les autres parties du modèle y sont aussi, décochées : l'entreprise les ajoute d'un geste.

Module pur, sans IA. Les clés du contenu (``partie_a.references``…) ne changent pas : seuls l'ordre et les titres sont ceux de
l'acheteur.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from services.listes_texte import CLASSE_PUCES, fond, sans_etiquette
from services.lots_cites import lots_cites
from services.memoire_criteres import _THEMES, _racines, _racines_precises, detailles, id_du_critere, unites_precises
from services.notes_remises import cles_de
from services.parties_annoncees import MAX_DETAILS, MAX_EXTRAIT, VERBE_DE_TETE, libelle
from services.plan_memoire import (
    MAX_CHAPITRES, MAX_TITRE, NOTE, _partie, _partie_d_une_attendue, parties_de_base, rattacher_criteres, redit_un_chapitre, titres_demandes,
    valider,
)
from services import trame_des_notes
from services.signature_demandee import sans_dire_signe
from services.sujets_memoire import Sujet, dans_le_temps, sujets

_MIN_RUBRIQUES = 3                          # une liste plus courte ne fait pas un plan ; deux suffisent à un cadre joint
_MAX_SOUS, _MAX_SOUS_A_PUCES = 15, 8        # au-delà, les sous-rubriques restent dans la demande du chapitre
_MAX_RUBRIQUES = 36                         # chapitres et sous-rubriques réunis (vu : dix chapitres et vingt-cinq puces, dans quarante pages)
_MAX_PROPOSEES = 50                         # sur les 60 parties d'un plan : l'entreprise peut encore en ajouter


# ── Titres ────────────────────────────────────────────────────────────────────

_ARTICLE = re.compile(r"(?:l'|(?:les?|la|une?|des|ses|son|sa|leurs?|votre|vos|notre|nos)\s)")
_CANDIDAT = re.compile(
    r"(?:chaque\s|les?\s|la\s|l')(?:candidat|entreprise|entrepreneur|soumissionnaire)s?\s(?:\w+\s){0,2}?"
    r"(?:\w+(?:[eid]ra|[eid]ront|er|ire|dre)|presente|precise|indique|detaille|decrit|expose|explique|joint|fournit|remet)\s")
_ENTREE = re.compile(
    r"(?:(?:une?|des|les|la)\s)?(?:notes?|indications?|precisions?|informations?|renseignements?|explications?|elements?)\s"
    r"(?:\w+\s){0,2}?(?:concernant|indiquant|precisant|decrivant|presentant|detaillant|expliquant|relati(?:f|ve)s?\s(?:a|aux?)|sur|"
    r"suite\s(?:a|aux?)|quant\s(?:a|aux?))\s|la\spresentation\sd'une\s(?=liste\s)|(?:la\s)?(?:completude|transmission|fourniture|remise)\s(?:du\s|des\s|de\s(?:la\s|l')|d')")
_INDIQUANT = r"indiquant|mentionnant|precisant|explicitant|decrivant|detaillant"
_PRECISE = rf"\s(?:{_INDIQUANT}|avec|notamment|y\scompris)\s"
_DETAIL = re.compile(rf",{_PRECISE}|\s(?:{_INDIQUANT})\s")     # « … des déchets mentionnant les destinations, natures et tonnages »
_COUPE = re.compile(rf"\s*[,(;]|{_PRECISE}|\sainsi\sque\s"
                    r"|\squi\s(?:sera|seront|est|sont)\s|\sque\s(?:le\s|la\s|l')(?:fournisseur|candidat|titulaire|entreprise|soumissionnaire)\s"
                    r"|\s(?:specifiquement\s)?(?:dedie|affecte)e?s?\s(?:au\s|a\s(?:la\s|l'|ce\s|cette\s))(?:chantier|marche|operation|projet)\b"
                    r"|\s(?:afin\s(?:de|d')|pour\s(?:assurer|garantir|permettre|(?:le\s)?respect))\b"
                    r"|\s(?:prevu|utilise|employe|necessaire)e?s?\s(?:pour|a)\s(?:l'|(?:les?|la)\s?)(?:realisation|execution|prestations?|travaux|chantier|\.$)")
_INCISE = re.compile(r"\s(?:et|ou),")         # « … et, le cas échéant, … »
# « la composition et la provenance des matériaux » : l'article du premier nom tombe, celui des suivants aussi.
_LE = r"(?:l'|(?:les?|la|une?|des)\s)"
_EN_CHAINE = re.compile(rf"\w+(?:\s\w+)?(?:(?:,|\set|\sainsi\sque)\s{_LE}\w+\b)+")
_APRES_LE_LIEN = re.compile(rf"(?<=\s){_LE}")
_DERNIER_MOT = re.compile(r"(?<=\set\s)(?:l'|(?:les?|la)\s)(?=\w+$)")          # « maîtrise des consommations et le suivi »
_PRECISION = re.compile(r"(?<=.{12})\s*\([^()]*\)[\s.;,]*$")   # « … (indiquer la durée de disponibilité des pièces de rechange) » : dit à la rédaction
_ENUMERATION = re.compile(r"\s*\([^()]*[,;…][^()]*\)")      # « Moyens humains (nombre, rôle, compétences…) et matériels »
_AU_MILIEU = re.compile(r"(?<=\w)\s*\([^()]*\)\s*(?=(?:et|ou)\s)")          # « Complétude du dossier technique (fiches en outre) et cohérence avec… »
_POSSESSIF = {"à ses ": "aux ", "de ses ": "des "}           # « la réponse à ses contraintes » : à lui seul, un titre ne dit pas de qui
_TITRE_LONG = 80
_DEUX_TITRES, _TIRET = 100, re.compile(r"\s[-–—]\s")
_EXACT_LONG = 120           # au-delà, les mots mêmes de l'acheteur s'arrêtent à un groupe de mots ; sans coupe possible, ils restent entiers


# « Moyens spécifiques proposés concernant la propreté, la sécurité et l'hygiène du chantier » : trop long, il se titre par son sujet.
_CONCERNANT = re.compile(r"(?:(?:les?|la|des)\s)?(?:moyens|dispositions|mesures|methodes|procedures|engagements)\s(?:\w+\s){0,4}?concernant\s(?=(?:l'|(?:les?|la)\s)\w)")


# Ce qu'un règlement note s'écrit parfois en phrase : « L'entreprise atteste respecter le planning joint au DCE et / ou raccourcit ses délais ».
_S_ENGAGE = re.compile(r"(?:chaque\s|les?\s|la\s|l')(?:candidat|entreprise|entrepreneur|soumissionnaire)s?\s"
                       r"(?:(?:atteste|garantit|assure|certifie|s'engage)\s(?:(?:a|de)\s)?(?:(?P<respecte>respecter\s)|(?:le\s|au\s|du\s)(?=respect\b))|s'engage\ssur\s)")
_DU = {"le ": "du ", "les ": "des ", "la ": "de la ", "l'": "de l'"}
_OU_IL_FAIT = re.compile(r"\s(?:et|ou|et\s?/\s?ou)\s(?:il\s|elle\s)?[a-z]{4,}(?:t|e)\s(?:ses|son|sa|les?|la)\s")
_EST_JUGE = re.compile(r"\s(?:est|sont|soient|soit)\s(?:(?:bien|suffisamment|parfaitement)\s)?(?:coherent|adapte|suffisant|conforme|adequat|pertinent|compatible|clair)e?s?\b")
_QUALITE_DU_MEMOIRE = re.compile(r"(?:la\s)?(?:qualite|pertinence|clarte|precision|contenu)\s(?:du\s|de\s(?:la\s|l'))(?:memoire|note|offre)(?:\s(?:technique|methodologique))?\s*\((?P<quoi>[^()]{8,70})\)$")


def _sans_la_phrase(titre: str) -> str:
    """« Les moyens humains et matériels alloués au chantier sont cohérents avec cet engagement » se titre par ce qui est jugé."""
    if (m := _QUALITE_DU_MEMOIRE.match(fond(titre))) and len(dits := [dit for brut in re.split(r"[,;]", titre[m.start("quoi"):m.end("quoi")]) if (dit := brut.strip(" .…"))]) > 1:
        return f"{', '.join(dits[:-1])} et {dits[-1]}"
    if juge := _EST_JUGE.search(fond(titre), 10):
        titre = titre[:juge.start()]
    if m := _S_ENGAGE.match(fond(titre)):
        reste = titre[m.end():]
        if fait := _OU_IL_FAIT.search(fond(reste), 10):
            reste = reste[:fait.start()]
        article = next((a for a in _DU if fond(reste).startswith(a)), None) if m["respecte"] else None
        return f"Respect {_DU[article]}{reste[len(article):]}" if article else reste
    return titre


def titre_court(libelle: str, exact: bool = False) -> str:
    """Le titre d'une rubrique dans le mémoire. ``exact`` (cadre de l'acheteur) : ses mots, tels quels. Dans une phrase du
    règlement : « Des indications concernant la provenance des principales fournitures et, éventuellement, … » se titre
    « Provenance des principales fournitures ». Un titre trop long s'arrête à la fin d'un groupe de mots."""
    titre = libelle
    if not exact:
        titre = _sans_la_phrase(titre)
        for motif in (_CANDIDAT, VERBE_DE_TETE, _ENTREE, *([_CONCERNANT] if len(titre) > _TITRE_LONG else []), _ARTICLE):
            if m := motif.match(fond(titre)):
                titre = titre[m.end():]
        if chaine := _EN_CHAINE.match(fond(titre)):
            for m in reversed(list(_APRES_LE_LIEN.finditer(chaine.group(0)))):
                titre = titre[:m.start()] + titre[m.end():]
        if m := _DERNIER_MOT.search(fond(titre)):
            titre = titre[:m.start()] + titre[m.end():]
        titre = _PRECISION.sub("", _ENUMERATION.sub("", titre))
        titre = re.sub(r"\b(?:à|de) ses (?=\w)", lambda dit: _POSSESSIF[dit.group(0)], titre)
        if len(titre) > _TITRE_LONG:
            titre = _AU_MILIEU.sub(" ", titre)
        titre = sans_dire_signe(titre)          # « Transmission du planning d'exécution signé par l'entreprise » : « Planning d'exécution »
    if titre.endswith("…") or len(titre) > (_EXACT_LONG if exact else _TITRE_LONG):
        plie = fond(titre)
        incise = _INCISE.search(plie, 25)
        fins = [m.start() for m in _COUPE.finditer(plie, 25, incise.start() if incise else len(plie))]
        fins += [incise.start()] if incise else []
        if len(titre) > _DEUX_TITRES:                         # « Méthodologie – organisation des prestations - Phasage à préciser en lien avec… »
            fins += [m.start() for m in _TIRET.finditer(plie, 25)]
        if fins and (detail := _DETAIL.search(plie, 25)):     # « Planning par phase, avec chemin critique, cadences… » : rien de l'énumération
            fins = [f for f in fins if f <= detail.start()] or fins
        court = titre[:max((f for f in fins if f <= _TITRE_LONG), default=fins[0])] if fins else ""
        if court and exact and not titre.endswith("…") and sujets(titre) and not sujets(court):
            pass                            # « Dispositions arrêtées par l'entreprise | pour garantir la qualité des prestations… » : lesquelles ?
        elif court:
            titre = court
        elif titre.endswith("…") and (fin := plie.rfind(" et ", 25)) > 0:          # « … correspondant aux produits et prestations… »
            titre = titre[:fin]
        if titre.count("(") > titre.count(")"):
            titre = titre[:titre.rfind("(")]
    titre = titre.strip(" ,;:.")
    return titre[:1].upper() + titre[1:MAX_TITRE]


# ── La liste qui donne les chapitres ──────────────────────────────────────────

_POINTS = re.compile(r"\d\s*(?:%|/|pts?\b|points?\b)|\bsur\s+\d|(?<![.…\s])\s+\d{1,3}$", re.I | re.M)      # pas « Délai ........ 6 » d'un sommaire
_LIGNES_DESSOUS = 24                        # douze points, sur deux lignes chacun
_LIGNES_D_UN_NOM = 3                        # un sous-critère s'écrit sur trois lignes au plus
_MOTS_RETROUVES = 0.75                      # l'analyse abrège parfois son nom : les trois quarts de ses mots le retrouvent


_PUCE = re.compile(rf"(?:[{CLASSE_PUCES}]|o(?=\s))\s*(?=\w)")
_UN_LOT, _UN_CRITERE = re.compile(r"\blots?\b(?:[\s\d,]|\b(?:et|ou|à)\b)*", re.I), re.compile(r"(?:le |sous[- ]?)?crit[eè]re\b", re.I)
_SON_TITRE = re.compile(r"\W*(?:(?:sous[- ]?)?crit[eè]re\b|\d)", re.I)            # « 1.3 Techniques et fiches produits », et non « - Fiches techniques des produits »


def _dit_dessous(note: str, lignes: list[str], noms: list[frozenset[str]], lot: str | None) -> list[str]:
    """« 1.2 Moyens humains : » puis « - Personne référente au chantier », « - CV de l'équipe chantier » : ce que l'acheteur note sous ce titre,
    sans ce qu'il ne note que pour d'autres lots. Une puce qui a ses propres points, ou la même que celle du titre, est un autre sous-critère."""
    dits: list[str] = []
    for ligne in lignes:
        if puce := _PUCE.match(ligne):
            dit = ligne[puce.end():]
            racines = _racines(dit)
            if puce[0][0] == note[:1] or _POINTS.search(_UN_LOT.sub("", dit)) or _UN_CRITERE.match(dit) or any(len(r & racines) >= _MOTS_RETROUVES * len(r) for r in noms):
                break
            dits.append(dit)
        elif dits and re.match(r"[a-zà-öø-ÿ(]", ligne):              # la suite de la puce
            dits[-1] += " " + ligne
        else:
            break
    return _pour_ce_lot(dits, lot)


def _pour_ce_lot(dits: list[str], lot: str | None) -> list[str]:
    numero = next(iter(lots_cites(lot or "")), None)
    return [dit for dit in dits if not (numero and _UN_LOT.search(dit) and (cites := lots_cites(dit)) and numero not in cites)]


def _sources_des_notes(noms: list[str], textes: Iterable[dict], lot: str | None = None) -> list[tuple[dict, list[str]]]:
    """Pour chaque sous-critère, le passage où l'acheteur le note : les lignes qui en portent le plus de mots, avec leurs points de
    préférence. Sans pièce si aucune ne les porte. Puis les points qu'il énumère dessous."""
    trouves: list[tuple[tuple, dict, list[str]]] = [((_MOTS_RETROUVES,), {"document": None, "page": None, "extrait": ""}, [])] * len(noms)
    cherchees = [courtes if len(courtes := _racines(nom.partition("(")[0])) > 1 else _racines(nom) for nom in noms]
    utiles = frozenset().union(*cherchees)
    for x in textes:
        lignes = [(ligne.strip(), _racines(ligne) & utiles) for ligne in x["texte"].split("\n") if ligne.strip()]
        for i in range(len(lignes)):
            for n in range(1, min(_LIGNES_D_UN_NOM, len(lignes) - i) + 1 if lignes[i][1] else 0):
                portees = frozenset().union(*(racines for _ligne, racines in lignes[i:i + n]))
                passage = "\n".join(ligne for ligne, _racines_ in lignes[i:i + n])[:MAX_EXTRAIT]
                points = bool(_POINTS.search(passage))
                for k, racines in enumerate(cherchees):
                    rang = (len(racines & portees) / len(racines), bool(_SON_TITRE.match(passage)), len(racines & lignes[i][1]), points, -n)
                    if rang > trouves[k][0] and racines & lignes[i][1]:
                        trouves[k] = (rang, {**x["source"], "extrait": passage}, [ligne for ligne, _racines_ in lignes[i + n:i + n + _LIGNES_DESSOUS]])
    return [({**source, "type": NOTE}, _dit_dessous(source["extrait"], suite, [r for r in cherchees if r != siennes], lot))
            for (_rang, source, suite), siennes in zip(trouves, cherchees)]


_ENTRE_PARENTHESES = re.compile(r"\(([^()]{20,})\)?\s*$")
_ENUMERES, _ENUMERE_LONG = range(3, _MAX_SOUS_A_PUCES + 1), 90


def points_enumeres(nom: str) -> list[str]:
    """« Organisation des travaux (reconnaissance du chantier, identification des contraintes, méthodologie, planning prévisionnel…) » : ce que
    celui qui note cherche sous ce titre, point par point. Une parenthèse qui précise un mot (« bruit, poussières, circulation, propreté ») n'en est pas."""
    m = _ENTRE_PARENTHESES.search(nom)
    dits = [dit for brut in re.split(r"[,;]", m[1]) if (dit := libelle(brut.strip(" .…")))] if m else []
    if len(dits) not in _ENUMERES or 2 * sum(" " in dit for dit in dits) < len(dits) or any(len(dit) > _ENUMERE_LONG or re.search(r"\d", dit) for dit in dits) or 2 * sum(bool(sujets(dit)) for dit in dits) < len(dits):
        return []
    return dits


def liste_des_notes(criteres: Any, textes: Iterable[dict] = (), lot: str | None = None) -> dict:
    """Les sous-critères que le règlement note, hors prix, à la forme d'une liste de ``parties_annoncees.listes_du_memoire`` : ils font le
    plan quand ils détaillent l'essentiel de la note (``plan``). ``textes`` : ceux du règlement et de ses additifs, où l'acheteur les écrit,
    avec les points qu'il énumère dessous, sauf ceux des autres lots que ``lot``."""
    unites, textes = unites_precises(criteres)[:MAX_CHAPITRES], list(textes)
    noms = [nom for _critere, nom, _poids in unites]
    sources = _sources_des_notes(noms, textes, lot)
    trame, ecrite = next(((lue, x["source"]) for x in textes if (lue := trame_des_notes.lire(noms, x["texte"]))), (None, None))
    if trame := trame if not any(dessous for _source, dessous in sources) else None:          # sans puce, sous les mêmes titres
        sources = [({**ecrite, "type": NOTE, "extrait": titre[:MAX_EXTRAIT]}, siens) if (siens := _pour_ce_lot(points, lot)) else source
                   for source, titre, points in zip(sources, trame.titres, trame.points)]
    parties = {}
    for (critere, nom, poids), (source, dessous) in zip(unites, sources):
        i = id_du_critere(critere, nom)
        points = [] if trame else [dit for brut in dessous if (dit := libelle(brut))] or points_enumeres(nom)      # une trame : six lignes sur un seul planning, pas six parties
        parties[i] = {"id": i, "libelle": libelle(sans_etiquette(nom)) or nom[:MAX_TITRE], "numero": "", "details": "\n".join(f"- {dit}" for dit in dessous)[:MAX_DETAILS],
                      "poids": poids, "source": source,
                      "sous": [{"id": f"{i}_{rang}", "libelle": dit, "numero": "", "details": "", "case": False, "source": source} for rang, dit in enumerate(points, 1)]}
    en_sous_criteres = any(n >= 2 for n in Counter(critere for critere, nom, _poids in unites if nom != critere).values())
    return {"cadre": False, "plan": en_sous_criteres and len(parties) >= _MIN_RUBRIQUES and detailles(criteres), "memoire": True, "jointes": False, "notes": True,
            "parties": list(parties.values()), "ensembles": _ensembles(unites, trame.fin, ecrite) if trame else []}


def _ensembles(unites: list[tuple], fin: dict[int, str], source: dict) -> list[dict]:
    """« Partie limitée à 2 pages » : la ligne, et les chapitres qu'elle peut borner. Sous le dernier titre d'un critère, tous ceux de ce critère."""
    sortie = []
    for k, ligne in fin.items():
        critere, dernier, _poids = unites[k]
        siens = [id_du_critere(critere, nom) for c, nom, _p in unites if c == critere]
        sien = id_du_critere(critere, dernier)
        sortie.append({"ligne": ligne, "source": {**source, "type": NOTE}, "nom": titre_court(critere), "dernier": titre_court(dernier),
                       "chapitres": siens if sien == siens[-1] else [sien]})
    return sortie


_MOTS_REDITS = 0.6                          # deux titres qui partagent plus que cette part de leurs mots disent la même chose


def _redite(rubrique: dict, autres: Iterable[dict]) -> bool:
    mots = _racines(rubrique["libelle"])
    return any(rubrique["id"] == a["id"] or len(mots & (siens := _racines(a["libelle"]))) > _MOTS_REDITS * min(len(mots), len(siens)) for a in autres)


def cadres_reunis(cadres: Iterable[dict]) -> list[dict]:
    """Les cadres joints au dossier qui font ensemble le plan, dans l'ordre de leurs numéros. Un acheteur en donne parfois un par critère
    (« Annexe critère 2 », « Annexe critère 3 »), tous à remplir ; le même cadre en deux formats, ou celui d'un autre lot, n'en est pas un
    de plus. Sans numéro, le mémoire technique vient avant le mémoire environnemental. ``cadres`` : leurs listes, celle qu'on suit d'abord
    en premier ; ``groupe`` dit celles qui vont ensemble, ``a_cote`` celle qui ne fait que compléter : elle vient en dernier."""
    donnes = [l for l in cadres if l["plan"]]
    premier = next((l for l in donnes if len(l["parties"]) >= 2), donnes[0] if donnes else None)
    suivis = [premier] if premier else []
    for liste in donnes:
        if premier and liste["groupe"] == premier["groupe"] and not any(_redite(p, x["parties"]) for x in suivis for p in liste["parties"]):
            suivis.append(liste)
    if sum(len(l["parties"]) for l in suivis) < 2:
        return []
    numeros = [[int(n) for n in p["numero"].split(".") if n.isdecimal()] for l in suivis for p in l["parties"][:1]]
    if all(numeros) and len(suivis) > 1:
        suivis = [l for _, l in sorted(zip(numeros, suivis), key=lambda x: x[0])]
    else:
        suivis.sort(key=lambda l: "environnement" in fond(l["parties"][0]["source"].get("document") or ""))     # le technique d'abord
    return sorted(suivis, key=lambda l: bool(l.get("a_cote")))


def liste_du_plan(listes: list[dict]) -> dict | None:
    """Le cadre de mémoire joint au dossier, sinon la première liste des parties du mémoire, sinon les sous-critères notés, sinon une liste
    qui ne dit pas tout (« notamment »), sinon les documents à joindre au mémoire. Celle d'une pièce technique (``plan`` faux) ne donne pas
    le plan : ses demandes se rangent dans les chapitres."""
    donnees = [l for l in listes if l["plan"]]
    completes = [l for l in donnees if len(l["parties"]) >= _MIN_RUBRIQUES]
    notees = [l for l in completes if l.get("notes")]
    annoncees = [l for l in completes if not l.get("notes") and not l["jointes"] and not _d_une_note(l, notees)]
    ecrites = [l for l in annoncees if l["memoire"] and not _relevee(l)]
    entieres = [l for l in annoncees if not l.get("partielle") and not (ecrites and _relevee(l))]
    cadres = [l for l in donnees if l["cadre"] and len(l["parties"]) >= 2]
    return next(iter([*cadres, *_du_memoire_d_abord(entieres), *notees, *_du_memoire_d_abord(annoncees), *completes]), None)


def _d_une_note(liste: dict, notees: list[dict]) -> bool:
    """« • Qualité du mémoire technique (matériaux, procédés, mise en œuvre) » : ces mots précisent un des sous-critères notés, ils ne sont pas
    les chapitres de tout le mémoire."""
    dits = [fond(p["libelle"]) for p in liste["parties"]]
    return any(all(dit in extrait for dit in dits) for l in notees for p in l["parties"] if (extrait := fond(p["source"].get("extrait") or "")))


def _relevee(liste: dict) -> bool:
    """La liste vient d'une exigence, redite avec les mots de l'IA : elle ne passe jamais devant celle qu'écrit le règlement."""
    return liste["parties"][0]["source"].get("type") == "exigence"


def _du_memoire_d_abord(listes: list[dict]) -> list[dict]:
    """Celle du mémoire lui-même avant celle d'une note à part."""
    return sorted(listes, key=lambda l: not l["memoire"])


def _sous_rubriques(parties: list[dict]) -> dict[str, list[dict]]:
    """Celles qui deviennent des parties, par chapitre : numérotées, ou quelques puces, sans dépasser un plan lisible."""
    gardees = {p["id"]: p["sous"] for p in parties
               if 2 <= len(p["sous"]) <= (_MAX_SOUS if p["sous"][0]["numero"] else _MAX_SOUS_A_PUCES)}
    while gardees and len(parties) + sum(map(len, gardees.values())) > _MAX_RUBRIQUES:
        del gardees[max(gardees, key=lambda i: len(gardees[i]))]
    return gardees


_ENUMERE = re.compile(r"[,;/+]|\bet\b")
_MATERIAUX = re.compile(r"\b(?:materiaux|produits|fournitures)\b(?:\s(?:proposes|proposees|employes|employees|utilises|utilisees|mis(?:es)?\sen\s(?:oeuvre|œuvre)))?")
_SOUS_TRAITANCE = re.compile(r"\bsous-?\s?trait")


_GERER = _racines("gestion maitrise")        # la « gestion des accès » n'est pas voisine de celle des déchets


# ── Le rangement ──────────────────────────────────────────────────────────────

@dataclass(eq=False)
class _Chapitre:
    id: str
    titre: str
    sujets: list[Sujet]                     # de quoi parle son titre
    sous: list[dict]                        # les sous-rubriques qui deviennent des parties
    parties: list[dict] = field(default_factory=list)
    si_variante: bool = False

    def cite(self, cle: str) -> bool:
        """Son titre, ou celui d'une sous-rubrique, parle du sujet de cette partie du modèle, ou d'un sujet voisin."""
        dits = [*self.sujets, *(s for r in self.sous for s in sujets(r["libelle"]))]
        return any(cle == s.principale or cle in (*s.gardees, *s.jumelles, *s.proches) for s in dits)


# Où iraient les parties du modèle qu'aucun chapitre de l'acheteur n'appelle ; le client les ajoute, ou non.
_CHAPITRES_EN_PLUS = {"partie_a": "Présentation de l’entreprise", "partie_b": "Conduite du chantier", "partie_c": "Méthodologie et moyens"}


class _Rangement:
    def __init__(self, liste: dict):
        sous = _sous_rubriques(liste["parties"])
        self.exact, self.demandees = liste["cadre"], liste["parties"]
        self.libres = {p["cle"]: p["titre"] for p in parties_de_base()}
        self.ajouts = 0
        self.dites: list[frozenset[str]] = []               # ce que demandent les listes déjà rangées, mot pour mot
        self.chapitres: list[_Chapitre] = []
        for p in liste["parties"]:
            titre = titre_court(p["libelle"], self.exact)
            if any(c.titre == titre for c in self.chapitres):
                titre = p["libelle"]
            self.chapitres.append(_Chapitre(p["id"], titre, sujets(p["libelle"]), sous.get(p["id"], []), si_variante="condition" in p))
        # Le sujet d'un chapitre lui revient : la sous-rubrique « Analyse du planning » d'un autre ne le prend pas. De deux chapitres, à celui
        # qui en parle le mieux : les déchets à « Gérer les déchets », pas à « La propreté du chantier » qui le précède.
        self.reservees: dict[str, _Chapitre] = {}
        for cle in {s.principale for c in self.chapitres for s in c.sujets}:
            self.reservees[cle] = max((c for c in self.chapitres if any(s.principale == cle for s in c.sujets)), key=lambda c: (
                len((mots := _racines(c.titre)) & _racines(self.libres[cle])), bool(mots & _THEMES[cle])))

    def _prendre(self, c: _Chapitre, cles: tuple[str, ...], titre: str | None = None, attendue: str | None = None,
                 debut: bool = False) -> bool:
        """Range dans le chapitre la première de ces parties du modèle qui est libre ; faux s'il n'y en a pas."""
        for cle in cles:
            if cle in self.libres and self.reservees.get(cle, c) is c:
                habituel = self.libres.pop(cle)
                if titre and not self.exact and " " not in titre and not _racines(titre) & _racines(habituel):
                    titre = None                            # « Bruit » ne dit pas tout ce que traite « Environnement »
                c.parties.insert(0 if debut else len(c.parties), _partie(cle, titre or habituel, attendue, {"id": c.id, "titre": c.titre}))
                return True
        return False

    def _ajouter(self, c: _Chapitre, titre: str, attendue: str | None) -> None:
        self.ajouts += 1
        famille = _partie_d_une_attendue(_racines_precises(titre))
        c.parties.append(_partie(f"{famille}.ajout_{self.ajouts}", titre, attendue, {"id": c.id, "titre": c.titre}))

    def plan(self) -> list[dict]:
        return [p for c in self.chapitres for p in c.parties]

    def rubriques(self) -> None:
        """Les rubriques de l'acheteur."""
        for c in self.chapitres:
            premiers = {dits[0].principale for r in c.sous if (dits := sujets(r["libelle"]))}
            for r in c.sous:
                titre, dits = titre_court(r["libelle"], self.exact), sujets(r["libelle"])
                # « Provenance des matériaux recyclés », les fournisseurs déjà dits ailleurs : pas les déchets, par où commence la rubrique d'après
                dits = [s for s in dits if s is dits[0] or s.principale not in premiers]
                # « Méthodologie » / « L'organisation et la méthodologie pour réaliser les prestations » : la méthodologie, sauf si une autre la traite
                dits.sort(key=lambda s: s.principale in premiers or s.principale != c.sujets[0].principale if c.sujets else False)
                if not any(self._prendre(c, (s.principale, *s.jumelles), titre, r["id"]) for s in dits):
                    self._ajouter(c, titre, r["id"])
        for c in self.chapitres:
            if c.sous:                      # ce que son titre demande et qu'aucune sous-rubrique ne traite : d'abord en introduction
                for s in () if all(r["case"] for r in c.sous) else c.sujets:        # un tableau à remplir n'a pas de case pour elle
                    intro = not any(p["titre"] == c.titre for p in c.parties)
                    self._prendre(c, (s.principale,), c.titre if intro else None, debut=intro)
            else:
                self._remplir(c)
            if not c.parties:
                self._ajouter(c, c.titre, c.id)
            des_variantes = {r["id"] for r in c.sous if "condition" in r}           # hors du plan, à ajouter par qui en propose une
            for p in c.parties:
                p["retiree"] = c.si_variante or p["attendue"] in des_variantes

    def _remplir(self, c: _Chapitre) -> None:
        """Un chapitre sans sous-rubrique : les parties du modèle qui traitent ses sujets ; quand un autre les a prises, leur jumelle."""
        for s in c.sujets:
            if not [cle for cle in s.gardees if self._prendre(c, (cle,))] and s.principale not in {p["cle"] for p in c.parties}:
                self._prendre(c, s.jumelles)
        if len(c.parties) == 1:
            c.parties[0]["titre"] = c.titre

    def _proche(self, racines: frozenset[str], cle: str, du_groupe: _Chapitre | None = None) -> _Chapitre:
        """Le chapitre qui parle du même sujet, à défaut des mêmes mots, à défaut celui de la liste d'où vient la demande, à défaut celui des
        parties voisines. Une demande que le modèle ne connaît pas (« Gestion des accès au chantier ») va plutôt avec la méthodologie."""
        famille = cle.split(".")[0] + "."
        racines = racines - _GERER

        def voisins(c: _Chapitre) -> tuple[int, int]:
            siennes, methodologie = sum(p["cle"].startswith(famille) for p in c.parties), any(p["cle"] == "partie_c.methodologie" for p in c.parties)
            return (methodologie, siennes) if cle in ("partie_b.", "partie_c.") else (siennes, methodologie)

        return max(self.chapitres, key=lambda c: (c.cite(cle), self._en_commun(racines, c), c is du_groupe, voisins(c)))

    def _de_la_liste(self, demandes: list[dict]) -> _Chapitre | None:
        """Le chapitre dont parlent le plus souvent les demandes d'une même liste : « autocontrôles, prévention, DOE, réception » va tout entier
        à « Qualité, sécurité et réception », le DOE aussi. Aucun quand la liste parle de tout."""
        parts: dict[str, float] = defaultdict(float)            # une demande dont parlent trois chapitres compte pour un tiers dans chacun
        for d in demandes:
            dits, racines = sujets(d["libelle"]), _racines_precises(titre_court(d["libelle"])) - _GERER
            siens = [c.id for c in self.chapitres if any(c.cite(s.principale) for s in dits) or self._en_commun(racines, c)]
            for identifiant in siens:
                parts[identifiant] += 1 / len(siens)
        meilleur = max(self.chapitres, key=lambda c: parts[c.id])
        return meilleur if parts[meilleur.id] > max(1, sum(parts.values()) / 2) else None

    @staticmethod
    def _en_commun(racines: frozenset[str], c: _Chapitre) -> int:
        return len(racines & _racines_precises(" ".join([c.titre, *(r["libelle"] for r in c.sous)])))

    def _garder(self, cles: tuple[str, ...], racines: frozenset[str], attendue: str | None = None, titre: str | None = None,
                du_groupe: _Chapitre | None = None) -> None:
        cle = next((c for c in cles if c in self.libres), None)
        if cle:
            self.reservees.pop(cle, None)
            self._prendre(self._proche(racines, cle, du_groupe), (cle,), titre, attendue)

    def autres_demandes(self, demandes: list[dict]) -> None:
        """Ce que le dossier demande dans une autre liste que celle qui est suivie."""
        chapitres = titres_demandes(self.demandees)
        demandes = [d for d in demandes if not redit_un_chapitre(d, chapitres)]
        du_groupe = self._de_la_liste(demandes)
        for d in demandes:
            titre, dits = titre_court(d["libelle"]), sujets(d["libelle"])
            racines = _racines_precises(titre)          # « Une note établie suite à… » ne dit rien du sujet
            placees = {p["cle"] for p in self.plan()}
            for s in dits:
                if not placees & {s.principale, *s.jumelles}:
                    self._garder((s.principale, *s.jumelles), racines, d["id"], titre if len(dits) == 1 else None, du_groupe)
            titres = [_racines_precises(t) for t in {x for p in self.plan() for x in (p["titre"], p["chapitre"]["titre"])}]
            # « Durabilité des équipements » ne dit pas leur réparabilité
            deja_dite = any(racines <= t if dans_le_temps(d["libelle"]) else 2 * len(racines & t) >= len(racines) for t in titres)
            deja_dite = deja_dite or any(racines <= dite for dite in self.dites)         # « Évacuation », après « l'évacuation et la traçabilité »
            if not dits and not deja_dite and len(placees) + len(self.libres) < _MAX_PROPOSEES:
                self._ajouter(self._proche(racines, _partie_d_une_attendue(racines) + ".", du_groupe), titre, d["id"])
        self.dites += [_racines_precises(d["libelle"]) for d in demandes]

    def a_part(self, demandes: list[dict]) -> None:
        """« Un chapitre spécifique à chaque PSE » : le leur, après tous les autres. Plus de place : dans le chapitre le plus proche."""
        ouvertes = demandes[:max(0, MAX_CHAPITRES - len(self.chapitres))]
        for d in ouvertes:
            self.chapitres.append(chapitre := _Chapitre(d["id"], d["libelle"], [], []))
            self._ajouter(chapitre, chapitre.titre, d["id"])
        self.autres_demandes(demandes[len(ouvertes):])

    def d_une_note(self, nom: str, demandes: list[dict]) -> None:
        """« Note environnementale. Cette note indiquera : … », à remettre à côté du mémoire : son chapitre, du même nom, d'où elle se tire
        entière (``notes_remises``). Le mémoire qui a déjà un chapitre sur ce sujet range ses points comme les autres."""
        cles = cles_de(nom)
        if self.exact or len(self.chapitres) >= MAX_CHAPITRES or any(c.cite(cle) for c in self.chapitres for cle in cles):
            return self.autres_demandes(demandes)
        self.chapitres.append(chapitre := _Chapitre(id_du_critere("à remettre à part", nom), nom, sujets(nom), []))
        for d in demandes:
            titre = titre_court(d["libelle"])
            if not self._prendre(chapitre, tuple(cle for s in sujets(d["libelle"]) for cle in (s.principale, *s.jumelles) if cle in cles), titre, d["id"]):
                self._ajouter(chapitre, titre, d["id"])

    def criteres(self, criteres: Any) -> None:
        """Les sous-critères du règlement que rien ne sert encore : dans le chapitre qui parle du même sujet, sinon dans le leur. Un cadre imposé
        ne reçoit pas de chapitre de plus : le plus proche les prend."""
        def a_couvrir() -> list[tuple[str, str]]:
            return [(c["critere"], c["nom"]) for c in rattacher_criteres(self.plan(), criteres, self.demandees)["a_couvrir"]]

        for critere, nom in a_couvrir():
            avant = len(self.plan())
            if avant >= _MAX_PROPOSEES or (critere, nom) not in a_couvrir():
                continue                                    # une partie gardée à l'instant pour un autre le sert aussi
            dits, racines = sujets(nom), _racines_precises(nom)
            directes = [cle for s in dits for cle in (s.principale, *s.jumelles)]
            if self.exact or len(self.chapitres) >= MAX_CHAPITRES or any(ch.cite(cle) for ch in self.chapitres for cle in directes):
                voisines = sorted((cle for cle in self.libres if racines & _THEMES[cle]), key=lambda cle: -len(racines & _THEMES[cle]))
                self._garder((*directes, *voisines), racines)
                if len(self.plan()) == avant:
                    self._ajouter(self._proche(racines, _partie_d_une_attendue(racines) + "."), titre_court(nom), None)
            else:
                self._ouvrir(critere, nom, dits)
        if not self.exact:
            self._tous_les_sujets(criteres)

    def _ouvrir(self, critere: str, nom: str, dits: list[Sujet]) -> None:
        self.chapitres.append(chapitre := _Chapitre(id_du_critere(critere, nom), titre_court(nom), dits, []))
        self._remplir(chapitre)
        if not chapitre.parties:
            self._ajouter(chapitre, chapitre.titre, chapitre.id)

    def _materiaux(self, nom: str) -> None:
        """« Qualité des moyens matériels et des matériaux proposés » : la partie « En cas de sous-traitance, préciser les entreprises », seule
        à tenir le sujet des fournisseurs, n'en présente aucun. Ils ont la leur, avec le matériel."""
        titres = [fond(p["titre"]) for p in self.plan()]
        note = _MATERIAUX.search(fond(nom))
        if note and "partie_a.fournisseurs" not in self.libres and any(map(_SOUS_TRAITANCE.search, titres)) and not any(
                _MATERIAUX.search(t) or "fournisseur" in t for t in titres):
            titre = nom[note.start():note.end()]
            self._ajouter(self._proche(_racines_precises(titre), "partie_c.materiels"), titre[:1].upper() + titre[1:], None)

    def _tous_les_sujets(self, criteres: Any) -> None:
        """« Moyens humains et matériels, références équivalentes » : servi par l'équipe, le sous-critère note aussi le reste. « Méthodologie
        pour respecter le planning » : servi par les mots de la méthodologie, son sujet est le délai."""
        def traite(s: Sujet) -> bool:
            return any(p["cle"] in (s.principale, *s.gardees, *s.jumelles) or s.principale in {d.principale for d in sujets(p["titre"])}
                       for p in self.plan())

        for critere, nom, _poids in unites_precises(criteres):
            self._materiaux(nom)
            dits = sujets(nom)
            absents = [s for s in dits if not traite(s)]
            if absents and absents == dits and len(self.chapitres) < MAX_CHAPITRES and not any(c.cite(s.principale) for c in self.chapitres for s in dits):
                self._ouvrir(critere, nom, dits)            # « Méthodologie de réalisation des travaux », que seuls les « Effectifs » servaient, par un mot
                continue
            if not _ENUMERE.search(nom):                    # « Rôle des sous-traitants » : un seul sujet, vu sous deux mots
                absents = absents[:1] if len(absents) == len(dits) else []
            for s in absents:
                if not traite(s):
                    self._garder((s.principale, *s.jumelles), _racines_precises(nom))

    def pieces_a_part(self, noms: Iterable[str]) -> None:
        """« SOPAQ », « SOGED », demandés chacun dans son fichier : le dossier les tire du mémoire (`notes_remises`), dont le plan garde donc la
        partie, même quand aucun critère ne la note, avec la méthodologie à défaut d'un chapitre du même sujet. Un cadre imposé n'en reçoit pas."""
        methodologie = next((c for c in self.chapitres if any(p["cle"] == "partie_c.methodologie" for p in c.parties)), None)
        for nom in noms if not self.exact else ():
            for s in sujets(nom):
                cles = (s.principale, *s.jumelles)
                if not any(p["cle"] in cles for p in self.plan()) and not any(c.cite(s.principale) for c in self.chapitres):
                    self._garder(cles, _racines_precises(nom), du_groupe=methodologie)

    def reste(self) -> None:
        """Les autres parties du modèle, décochées, dans le chapitre le plus proche. Celle dont aucun chapitre ne parle (l'organigramme, quand
        l'acheteur ne demande que ses délais de livraison) ouvrirait un chapitre de plus, à la fin ; un cadre imposé n'en reçoit pas."""
        proches = {cle: self._proche(_THEMES[cle], cle) for cle in self.libres}
        if not self.exact and len(self.chapitres) + len(_CHAPITRES_EN_PLUS) <= MAX_CHAPITRES:
            en_plus = {famille: _Chapitre(f"chap_{rang}", titre, [], []) for rang, (famille, titre) in enumerate(_CHAPITRES_EN_PLUS.items(), 1)}
            proches = {cle: c if c.cite(cle) or self._en_commun(_THEMES[cle] - _GERER, c) else en_plus[cle.split(".")[0]] for cle, c in proches.items()}
            self.chapitres += [c for c in en_plus.values() if c in proches.values()]
        for cle, c in proches.items():
            self.reservees.pop(cle, None)
            self._prendre(c, (cle,))
            c.parties[-1]["retiree"] = True


def proposer(criteres: Any, listes: list[dict], a_part: Iterable[str] = ()) -> list[dict] | None:
    """Le plan proposé dans les chapitres de l'acheteur, ou None quand le dossier n'en donne pas (le plan est alors celui du
    modèle, ``plan_memoire.proposer``). ``listes`` : ``parties_annoncees.listes_du_memoire``, et ``liste_des_notes`` ; ``a_part`` : les pièces
    que le dossier tire du mémoire."""
    liste = liste_du_plan(listes)
    if liste is None:
        return None
    r = _Rangement(liste)
    r.rubriques()
    en_chapitre = [] if liste["cadre"] else [autre for autre in listes if autre.get("chapitre")]
    for autre in listes:
        if autre is not liste and not autre.get("notes") and not any(autre is x for x in en_chapitre):
            r.d_une_note(nom, autre["parties"]) if (nom := autre.get("note")) and len(autre["parties"]) > 1 else r.autres_demandes(autre["parties"])
    r.criteres(criteres)
    for autre in en_chapitre:
        r.a_part(autre["parties"])
    r.pieces_a_part(a_part)
    r.reste()
    return valider(r.plan())
