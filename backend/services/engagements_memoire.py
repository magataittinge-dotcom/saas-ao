"""Les délais, fréquences et taux que le mémoire promet sans que rien ne les donne : ni le dossier, ni le profil, ni les réponses de « Rédiger ».

Retenu, le mémoire devient une pièce du marché : « contrôle de la clôture chaque soir » s'exige et se reproche. La rédaction a pour consigne de
n'écrire que ce qu'on lui donne ; ce contrôle montre le reste, pour que l'entreprise garde ce qu'elle tiendra. Des mots, sans IA : une
promesse est donnée quand une source écrit la même valeur dans un passage qui parle de la même chose.

Module pur : ni base, ni fichier, ni modèle."""
from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any, NamedTuple

from services.docx_exporter import _A_COMPLETER_RE
from services.limite_pages import _LETTRES, _MOTS
from services.memoire_markdown import en_clair
from services.passages_memoire import Section, mots_du_sujet, noms_des_sections, sections_du_memoire

AU_PLUS = 30
_TEXTE, _FENETRE, _OCCURRENCES = 180, 160, 400

_NOMBRE = rf"(?:\d{{1,3}}|{_MOTS}|une?)"
_UNITE = r"(?:heures?|h|jours?|semaines?|mois|minutes?)"
_JOURS = r"(?:lundi|mardi|mercredi|jeudi|vendredi|samedi)s?"

# « 8 (huit) jours », « QUINZE ( 15.) JOURS », « 24 (Vingt Quatre ) heures », « vingt-quatre (24) mois »
_DUREE = re.compile(rf"\b({_NOMBRE})\s?(?:\(\s?\w[\w -]{{0,20}}[.\s]{{0,2}}\)\s?)?({_UNITE})\b", re.I)
_DELAI = re.compile(rf"\b(?:sous|dans (?:les|un délai de|un délai maximal de)|en moins de|au plus tard|délai (?:maximal |maximum )?de)\s(?:{_NOMBRE})\s?{_UNITE}\b", re.I)
_FREQUENCE = re.compile(
    rf"\b(?:chaque|tous les|toutes les)\s(?:(?:soir|matin|midi|jour)s?|(?P<semaine>semaines?|{_JOURS})|(?P<mois>mois))\b"
    r"|\b(?:quotidien(?:ne)?s?|quotidiennement|journali(?:er|ère)s?|(?P<hebdo>hebdomadaires?|hebdomadairement)|(?P<mensuel>mensuel(?:le)?s?|mensuellement))\b"
    rf"|\b{_NOMBRE} fois par (?:jour|(?P<parsemaine>semaine)|(?P<parmois>mois))\b", re.I)
_PAR_JOUR = re.compile(r"\bpar (?:jour|(?P<semaine>semaine)|(?P<mois>mois))\b", re.I)       # « deux mesures de teneur en eau par jour »
_EN_CONTINU = re.compile(r"\b24\s?h?\s?(?:/|sur)\s?24(?:\s?h)?\b|\b7\s?j?\s?(?:/|sur)\s?7(?:\s?j)?\b", re.I)
_TAUX = re.compile(r"(?<![\d,.])(\d{1,3}(?:[,.]\d{1,2})?)\s?%")
# Une fréquence ne promet rien sans l'acte qu'elle règle : « la sécurité au quotidien », « organiser le travail quotidien ».
_ACTE = re.compile(
    r"\b(?:auto-?contr[ôo]l|contr[ôo]l|vérifi|nettoy|balay|rang|ronde|inspect|visit|réuni|point|rapport|compte|relev|évacu|présen|passage|passe\b"
    r"|entretien|entreten|essai|mesur|arros|suivi|suit\b|alert|quart d.heure|causerie|sensibilis|encadr|bilan|livr|(?:re)?ferm|surveill)", re.I)
# Un acte qui se reconnaît seul : deux textes qui disent « réunion » et « chaque semaine » parlent de la même ; « contrôle chaque jour » ne
# dit pas ce qui se contrôle.
_ACTE_PRECIS = re.compile(r"\b(?:présen(?=ts?\b|ce)|réuni|quart d.heure|causerie|passage|astreinte)", re.I)
_AUTOUR = 60
# « … par lettre recommandée sous 15 jours (CCAP) » : la phrase dit d'où vient la valeur, un mot commun suffit à la retrouver
_DU_DOSSIER = re.compile(r"\b(?:CCAP|CCTP|CCAG|CCP|RC|PGC|DPGF|règlement de (?:la )?consultation|articles? \d)")
_DE_TAUX = re.compile(r"\b(?:valoris|recycl|réemploi|réutilis|tri\b|triés?|taux|satisfaction|conform|disponib|insertion)", re.I)

_RESTE_A_COMPLETER = re.compile(rf"\s*[:,;–]?\s*(?:{_A_COMPLETER_RE.pattern})", _A_COMPLETER_RE.flags)     # avec ce qui l'annonce
_PHRASE = re.compile(r"(?<=[.;!?])\s+(?=[A-ZÀ-Ý*])")


class Valeur(NamedTuple):
    """Ce qui est promis : « 48 heure », « jour », « 70 % » ; et où la phrase le dit."""
    dite: str
    debut: int
    fin: int


def _duree(texte: str) -> str | None:
    m = _DUREE.search(texte)
    if not m:
        return None
    nombre = int(m[1]) if m[1].isdigit() else _LETTRES.get(m[1].lower().replace(" ", "-"), 1)      # « une »
    return f"{nombre} {'heure' if m[2].lower() == 'h' else m[2].lower().rstrip('s')}"


def _frequence(m: re.Match) -> str:
    if m["mois"] or m["mensuel"] or m["parmois"]:
        return "mois"
    return "semaine" if m["semaine"] or m["hebdo"] or m["parsemaine"] else "jour"


def _promises(phrase: str) -> list[Valeur]:
    """Les valeurs qui engagent, dans une phrase du mémoire."""
    trouvees = [Valeur(dite, *m.span()) for m in _DELAI.finditer(phrase) if (dite := _duree(m[0]))]
    trouvees += [Valeur("en continu", *m.span()) for m in _EN_CONTINU.finditer(phrase)]
    if _ACTE.search(phrase):
        trouvees += [Valeur(_frequence(m), *m.span()) for m in _FREQUENCE.finditer(phrase)]
    if _DE_TAUX.search(phrase):
        trouvees += [Valeur(f"{m[1].replace('.', ',')} %", *m.span()) for m in _TAUX.finditer(phrase)]
    return trouvees


def _ecrites(texte: str) -> Iterable[Valeur]:
    """Toutes les valeurs d'une source : ce qu'elle écrit suffit à la donner, quelle que soit la tournure."""
    yield from (Valeur(dite, *m.span()) for m in _DUREE.finditer(texte) if (dite := _duree(m[0])))
    yield from (Valeur(_frequence(m), *m.span()) for m in _FREQUENCE.finditer(texte))
    yield from (Valeur(m["semaine"] or m["mois"] or "jour", *m.span()) for m in _PAR_JOUR.finditer(texte.lower()))
    yield from (Valeur("en continu", *m.span()) for m in _EN_CONTINU.finditer(texte))
    yield from (Valeur(f"{m[1].replace('.', ',')} %", *m.span()) for m in _TAUX.finditer(texte))


class _Dit(NamedTuple):
    """De quoi parle le passage où une valeur est écrite."""
    mots: frozenset[str]
    actes: frozenset[str]       # les actes précis, tout près de la valeur


class _Promesse(NamedTuple):
    section: Section
    texte: str
    valeur: str
    dit: _Dit
    citee: bool                 # du dossier, dit la phrase


def _phrases(section: Section) -> Iterable[tuple[str, str]]:
    """(la phrase, ce dont elle parle) : une case de tableau se lit avec la première de sa ligne, qui dit son sujet."""
    for ligne in section.texte.split("\n"):
        ligne = _RESTE_A_COMPLETER.sub("", ligne).strip()
        if not ligne or ligne.startswith("#"):
            continue
        if ligne.startswith("|"):
            cases = [c.strip() for c in ligne.strip("|").split("|")]
            yield from ((case, cases[0]) for case in cases[1:])
        else:
            yield from ((phrase, "") for phrase in _PHRASE.split(ligne))


def _extrait(phrase: str, sujet: str, valeur: Valeur) -> str:
    """La phrase sans sa mise en forme ; longue, ce qui entoure la valeur."""
    if len(phrase) > _TEXTE:
        debut = max(0, min(valeur.debut - _TEXTE // 2, len(phrase) - _TEXTE))
        coupe = phrase[debut:debut + _TEXTE]
        if debut:
            coupe = "… " + coupe.partition(" ")[2]
        phrase = coupe if debut + _TEXTE >= len(phrase) else coupe.rpartition(" ")[0] + " …"
    return " : ".join(en_clair(texte) for texte in (sujet, phrase) if texte)


# « Nous évacuons », « il évacue », « l'évacuation » : ce qui reste du mot une fois sa terminaison retirée ; « refermée » se lit « fermée ».
_TERMINAISON = re.compile(r"(?:on|at|ic|[aeio]+)$")
_DE_NOUVEAU = re.compile(r"^re(?=[^\W\daeiouyh]\w{2})")


def _sujet(texte: str) -> frozenset[str]:
    """De quoi parle un passage, ses durées, ses fréquences et ses taux retirés : deux textes qui disent « 48 heures » ne parlent pas pour
    autant de la même chose."""
    for valeur in (_DUREE, _FREQUENCE, _EN_CONTINU, _TAUX):
        texte = valeur.sub(" ", texte)
    mots = (_DE_NOUVEAU.sub("", mot) for mot in mots_du_sujet(texte))
    return frozenset(_TERMINAISON.sub("", mot) if len(mot) > 5 else mot for mot in mots)


def _dit(texte: str, passage: str, valeur: Valeur) -> _Dit:
    """``passage`` : ce qui se lit autour de la valeur ; ``valeur`` : sa place dans ``texte``."""
    pres = texte[max(0, valeur.debut - _AUTOUR):valeur.fin + _AUTOUR]
    return _Dit(_sujet(passage), frozenset(m[0].lower() for m in _ACTE_PRECIS.finditer(pres)))


def _de_la_meme_chose(promise: _Dit, dite: _Dit, communs: int = 2) -> bool:
    if not promise.mots or promise.actes & dite.actes:
        return True
    return len(promise.mots & dite.mots) >= max(1, min(communs, len(promise.mots), len(dite.mots)))


def _du_memoire(contenu: Any) -> list[_Promesse]:
    """Une promesse répétée ailleurs, avec la même valeur et les mêmes mots, ne compte qu'une fois : là où elle se lit d'abord."""
    promesses: list[_Promesse] = []
    for section in sections_du_memoire(contenu if isinstance(contenu, dict) else {}):
        for phrase, sujet in _phrases(section):
            for valeur in _promises(phrase):
                dit = _dit(phrase, f"{sujet} {phrase}", valeur)
                if not any(p.valeur == valeur.dite and _de_la_meme_chose(dit, p.dit) for p in promesses):
                    promesses.append(_Promesse(section, _extrait(phrase, sujet, valeur), valeur.dite, dit, bool(_DU_DOSSIER.search(phrase))))
    return promesses


def a_confirmer(contenu: Any, sources: Iterable[str]) -> list[dict]:
    """``[{texte, ancre, section}]``, dans l'ordre du mémoire : ce qu'il promet et qu'aucune des ``sources`` ne donne."""
    promesses = _du_memoire(contenu)
    cherchees = {p.valeur for p in promesses}
    dites: dict[str, list[_Dit]] = {valeur: [] for valeur in cherchees}
    for source in sources if promesses else ():
        source = " ".join(source.split())            # « au plus tard 8 ⏎ jours » : un PDF coupe ses lignes n'importe où
        for valeur in _ecrites(source):
            if valeur.dite in cherchees and len(dites[valeur.dite]) < _OCCURRENCES:
                dites[valeur.dite].append(_dit(source, source[max(0, valeur.debut - _FENETRE):valeur.fin + _FENETRE], valeur))
    noms = noms_des_sections(contenu)
    # une phrase qui promet deux valeurs ne se lit qu'une fois
    restent = {(p.section.ancre, p.texte): None for p in promesses
               if not any(_de_la_meme_chose(p.dit, dit, 1 if p.citee else 2) for dit in dites[p.valeur])}
    return [{"texte": texte, "ancre": ancre, "section": noms.get(ancre)} for ancre, texte in restent][:AU_PLUS]
