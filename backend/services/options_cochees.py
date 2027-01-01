"""Ce que l'acheteur a retenu d'une trame à cases : l'option laissée vide à côté d'une option cochée n'est pas dans son marché.

« ☒ Il n'est pas prévu de tranches / ☐ L'exécution de la tranche optionnelle est subordonnée… » : les deux s'écrivent dans la pièce, et un
lecteur par mots trouvait la seconde. ``retenues`` rend le même texte, même longueur, où cette option n'est plus que des blancs : les places
ne bougent pas.

Une option court jusqu'à la case ou au titre d'article suivants. La dernière ne garde ce qui suit sa première phrase que dans une alternative,
une cochée et une vide : après une liste à cocher, le texte reprend pour tout le monde. Un groupe dont rien n'est coché reste tel quel, c'est un
formulaire que l'entreprise remplira. Module pur."""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from typing import NamedTuple

# « X Le maître d'ouvrage a attribué… » : la coche écrite en lettre, sous une case vide.
_CASE = re.compile(r"[☒☑☐]|(?<=\n)[ \t]*(?:x(?=[ \t]+[A-ZÀ-Ý])|X(?=[ \t]+[^\W\d_]))")
_TITRE = re.compile(r"\n[ \t]*(?:\d{1,2}(?:\.\d{1,2})+\.?[ \t]*[:–-]?[ \t]*[^\W\d_]|\d{1,2}[ \t]?[.)–-][ \t]*[:–-]?[ \t]*[^\W\d_]|[a-zA-Z][ \t]?\)|[A-Z]\d?[ \t]?[–-][ \t]|(?i:article|chapitre|titre)[ \t]+[\dIVX])")
_PHRASE = re.compile(r"[.;:](?=\s)|\n(?=[ \t]*(?:\n|[A-ZÀ-Ý•▪\uf000-\uf0ff-]))")
_MAX = 3_000                                                            # au-delà, la fin de l'option n'a pas été vue


_CONSIGNE = ("Dans ces pièces, « ☒ » marque l'option que l'acheteur a retenue dans sa trame, « ☐ » celle qu'il n'a pas retenue. Quand un groupe porte une "
             "case « ☒ », ne tire ni exigence ni fait d'une option « ☐ », ni des lignes qui en dépendent jusqu'à la case ou au titre suivants ; ne cite "
             "pas le signe de la case dans un extrait. Un groupe dont aucune case n'est cochée reste à remplir par l'entreprise.\n\n")


class _Case(NamedTuple):
    place: int
    cochee: bool
    debut: int                       # ce qu'elle coche
    fin: int


def retenues(texte: str) -> str:
    """Le texte, de même longueur, sans les options que l'acheteur a laissées vides à côté d'une option cochée."""
    return _retenues(texte) if texte and "☐" in texte else texte


def consigne(texte: str) -> str:
    """À lire par l'IA avant ces pièces ; vide si aucune n'est une trame à cases remplie."""
    return _CONSIGNE if "☐" in texte and "☒" in texte else ""


@lru_cache(maxsize=16)
def _retenues(texte: str) -> str:
    morceaux, depuis = [], 0
    for groupe in _groupes(texte):
        if not any(c.cochee for c in groupe):
            continue
        for case in groupe:
            if not case.cochee and case.debut >= depuis:
                morceaux += [texte[depuis:case.debut], _blancs(texte[case.debut:case.fin])]
                depuis = case.fin
    return "".join([*morceaux, texte[depuis:]]) if morceaux else texte


def _blancs(option: str) -> str:
    """Un blanc par caractère. Restent les fins de ligne, et « … » ou « ½ », que les lecteurs développent en ôtant les accents : leurs places se
    comptent sur ce texte-là (``critical_fields._position_d_origine``)."""
    def seul(c: str) -> bool:
        return sum(not unicodedata.combining(x) for x in unicodedata.normalize("NFKD", c.lower())) == 1
    return option.translate({ord(c): " " for c in set(option) - {"\n"} if seul(c)})


def _groupes(texte: str) -> list[list[_Case]]:
    """Les cases qui se répondent : aucun titre d'article entre elles."""
    places = [(m.end() - 1, m[0].strip() != "☐") for m in _CASE.finditer(texte)]
    titres = [m.start() for m in _TITRE.finditer(texte)] + [len(texte)]
    groupes: list[list[tuple[int, bool]]] = []
    bornes: list[tuple[int, int]] = []                                   # le titre qui précède le groupe, celui qui le suit
    t = 0
    for place, cochee in places:
        avant = t
        while titres[t] <= place:
            t += 1
        if not groupes or t != avant or place - groupes[-1][-1][0] > _MAX:
            groupes.append([])
            bornes.append((titres[t - 1] if t else 0, titres[t]))
        groupes[-1].append((place, cochee))
    return [[_Case(place, cochee, *_ce_qu_elle_coche(texte, groupe, i, *borne)) for i, (place, cochee) in enumerate(groupe)]
            for groupe, borne in zip(groupes, bornes)]


def _ce_qu_elle_coche(texte: str, groupe: list[tuple[int, bool]], i: int, debut: int, fin: int) -> tuple[int, int]:
    """Ce qui la suit ; ce qui la précède sur sa ligne quand elle la ferme (« oui ☒ non ☐ »)."""
    place = groupe[i][0]
    ligne, bout = texte.rfind("\n", 0, place) + 1, texte.find("\n", place)
    bout = len(texte) if bout < 0 else bout
    avant = max(ligne, groupe[i - 1][0] + 1 if i else debut)
    if not texte[place + 1:bout].strip() and texte[avant:place].strip():
        return avant, place + 1
    if i + 1 < len(groupe):
        fin = groupe[i + 1][0]
        if fin < bout:
            return place, fin
    if i and groupe[i - 1][0] >= ligne:                                  # plusieurs sur la ligne : chacune y tient
        return place, bout
    seule = i + 1 == len(groupe) and not (len(groupe) == 2 and groupe[0][1])
    if seule or fin - place > _MAX:
        phrase = _PHRASE.search(texte, place + 2)
        return place, min(fin, phrase.end() if phrase else bout)
    return place, fin
