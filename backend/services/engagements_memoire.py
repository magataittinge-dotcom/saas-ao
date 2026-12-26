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
from services.passages_memoire import Section, mots_du_sujet, noms_des_sections, sections_du_memoire

AU_PLUS = 30
_TEXTE, _FENETRE, _OCCURRENCES = 180, 160, 400

_EN_CHIFFRES = {mot: n for n, mots in enumerate(
    ("", "un une", "deux", "trois", "quatre", "cinq", "six", "sept", "huit", "neuf", "dix"), 0) for mot in mots.split()} | {
    "douze": 12, "quinze": 15, "vingt": 20, "trente": 30, "quarante-huit": 48}
_NOMBRE = r"(?:\d{1,3}|" + "|".join(sorted(_EN_CHIFFRES, key=len, reverse=True)) + ")"
_UNITE = r"(?:heures?|h|jours?|semaines?|mois|minutes?)"
_JOURS = r"(?:lundi|mardi|mercredi|jeudi|vendredi|samedi)s?"

_DUREE = re.compile(rf"\b({_NOMBRE})\s?({_UNITE})\b", re.I)
_DELAI = re.compile(rf"\b(?:sous|dans (?:les|un délai de|un délai maximal de)|en moins de|au plus tard|délai (?:maximal |maximum )?de)\s(?:{_NOMBRE})\s?{_UNITE}\b", re.I)
_FREQUENCE = re.compile(
    rf"\b(?:chaque|tous les|toutes les)\s(?:(?:soir|matin|midi|jour)s?|(?P<semaine>semaines?|{_JOURS})|(?P<mois>mois))\b"
    r"|\b(?:quotidien(?:ne)?s?|quotidiennement|journali(?:er|ère)s?|(?P<hebdo>hebdomadaires?|hebdomadairement)|(?P<mensuel>mensuel(?:le)?s?|mensuellement))\b"
    rf"|\b{_NOMBRE} fois par (?:jour|(?P<parsemaine>semaine)|(?P<parmois>mois))\b", re.I)
_EN_CONTINU = re.compile(r"\b24\s?h?\s?(?:/|sur)\s?24\b|\b7\s?j?\s?(?:/|sur)\s?7\b", re.I)
_TAUX = re.compile(r"(?<![\d,.])(\d{1,3}(?:[,.]\d{1,2})?)\s?%")
# Une fréquence ne promet rien sans l'acte qu'elle règle : « la sécurité au quotidien », « organiser le travail quotidien ».
_ACTE = re.compile(
    r"\b(?:auto-?contr[ôo]l|contr[ôo]l|vérifi|nettoy|balay|rang|ronde|inspect|visit|réuni|point|rapport|compte|relev|évacu|présen|passage|passe\b"
    r"|entretien|entreten|essai|mesur|arros|suivi|suit\b|alert|quart d.heure|causerie|sensibilis|encadr|bilan|livr|ferm|surveill)", re.I)
_DE_TAUX = re.compile(r"\b(?:valoris|recycl|réemploi|réutilis|tri\b|triés?|taux|satisfaction|conform|disponib|insertion)", re.I)

_PHRASE = re.compile(r"(?<=[.;!?])\s+(?=[A-ZÀ-Ý*])")
_MISE_EN_FORME = re.compile(r"\*\*|__|`|^\s*(?:[-*+•–]|\d{1,2}[.)])\s+", re.M)


class Valeur(NamedTuple):
    """Ce qui est promis : « 48 heure », « jour », « 70 % » ; et où la phrase le dit."""
    dite: str
    debut: int
    fin: int


def _duree(texte: str) -> str | None:
    m = _DUREE.search(texte)
    if not m:
        return None
    nombre = m[1].lower()
    return f"{int(nombre) if nombre.isdigit() else _EN_CHIFFRES[nombre]} {'heure' if m[2].lower() == 'h' else m[2].lower().rstrip('s')}"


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
    yield from (Valeur("en continu", *m.span()) for m in _EN_CONTINU.finditer(texte))
    yield from (Valeur(f"{m[1].replace('.', ',')} %", *m.span()) for m in _TAUX.finditer(texte))


class _Promesse(NamedTuple):
    section: Section
    texte: str
    valeur: str
    mots: frozenset[str]


def _phrases(section: Section) -> Iterable[tuple[str, str]]:
    """(la phrase, ce dont elle parle) : une case de tableau se lit avec la première de sa ligne, qui dit son sujet."""
    for ligne in section.texte.split("\n"):
        ligne = _A_COMPLETER_RE.sub(" ", ligne).strip()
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
    return " ".join(_MISE_EN_FORME.sub("", f"{sujet} : {phrase}" if sujet else phrase).split())


# « Nous évacuons », « il évacue », « l'évacuation » : ce qui reste du mot une fois sa terminaison retirée.
_TERMINAISON = re.compile(r"(?:on|at|ic|[aeio]+)$")


def _sujet(texte: str) -> frozenset[str]:
    """De quoi parle un passage, ses durées, ses fréquences et ses taux retirés : deux textes qui disent « 48 heures » ne parlent pas pour
    autant de la même chose."""
    for valeur in (_DUREE, _FREQUENCE, _EN_CONTINU, _TAUX):
        texte = valeur.sub(" ", texte)
    return frozenset(_TERMINAISON.sub("", mot) if len(mot) > 5 else mot for mot in mots_du_sujet(texte))


def _de_la_meme_chose(promise: frozenset[str], dite: frozenset[str]) -> bool:
    return len(promise & dite) >= min(2, len(promise), len(dite))


def _du_memoire(contenu: Any) -> list[_Promesse]:
    """Une promesse répétée ailleurs, avec la même valeur et les mêmes mots, ne compte qu'une fois : là où elle se lit d'abord."""
    promesses: list[_Promesse] = []
    for section in sections_du_memoire(contenu if isinstance(contenu, dict) else {}):
        for phrase, sujet in _phrases(section):
            valeurs = _promises(phrase)
            mots = _sujet(f"{sujet} {phrase}") if valeurs else frozenset()
            for valeur in valeurs:
                if not any(p.valeur == valeur.dite and _de_la_meme_chose(mots, p.mots) for p in promesses):
                    promesses.append(_Promesse(section, _extrait(phrase, sujet, valeur), valeur.dite, mots))
    return promesses


def a_confirmer(contenu: Any, sources: Iterable[str]) -> list[dict]:
    """``[{texte, ancre, section}]``, dans l'ordre du mémoire : ce qu'il promet et qu'aucune des ``sources`` ne donne."""
    promesses = _du_memoire(contenu)
    cherchees = {p.valeur for p in promesses}
    dites: dict[str, list[frozenset[str]]] = {valeur: [] for valeur in cherchees}
    for source in sources if promesses else ():
        for valeur, debut, fin in _ecrites(source):
            if valeur in cherchees and len(dites[valeur]) < _OCCURRENCES:
                dites[valeur].append(_sujet(source[max(0, debut - _FENETRE):fin + _FENETRE]))
    noms = noms_des_sections(contenu)
    return [{"texte": p.texte, "ancre": p.section.ancre, "section": noms.get(p.section.ancre)}
            for p in promesses if not any(_de_la_meme_chose(p.mots, mots) for mots in dites[p.valeur])][:AU_PLUS]
