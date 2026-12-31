"""Une archive rangée par dossiers : ce que son dossier dit d'une pièce, et que son nom ne dit pas.

Un AO garde ses pièces à plat. De « Lot 1/CCTP.pdf » et « Lot 2/CCTP.pdf », il restait « CCTP.pdf » et « CCTP (2).pdf », lus tous deux pour
chaque lot ; de « Plans/A-101.pdf », une pièce à classer. Le nom de la pièce garde donc :
- son lot : « CCTP - Lot 2.pdf ». Le même fichier copié dans plusieurs lots n'est qu'une pièce, commune à tous ou à ceux-là ;
- le dossier qui la distingue d'une autre de même nom : « DPGF - Bâtiment A.xlsx ».
Quand son nom ne dit pas son type, elle prend celui de son dossier.

Pur : ni base, ni fichier. Les noms ne dépendent que de l'archive : la même, déposée de nouveau, donne les mêmes."""
import os
import re
from collections import defaultdict
from collections.abc import Sequence

from services.document_tagger import assign_document_lots
from services.file_storage import NOM_MAX
from services.lots_cites import intitule, lots_cites
from services.type_de_piece import EXISTANT, d_apres_le_nom, de_l_existant, en_mots, range_l_existant

Dossiers = tuple[str, ...]          # du plus large, l'archive elle-même, au plus proche

_ETIQUETTE_MAX = 60


# ─── Les lots ─────────────────────────────────────────────────────────────────

_COMMUN = re.compile(
    r" (?:pieces?|documents?|dossiers?|fichiers?|clauses?|prescriptions?|cctp|dpgf|ae|lots?) commun(?:e?s)? | communs? (?:a|aux) "
    r"|^ (?:\d+ )*communs? $| tce | tous corps d etat ")


# « Lot 00 - Désamiantage » en est peut-être un vrai : le règlement le dira (`pieces_numerotees.attacher`). « Lot 00 - Généralités », jamais.
_LOT_ZERO_NOMME = re.compile(r" lots? ?(?:n ?)?0+ (?!.*\bgeneral).*[a-z]{4}")


def _est_commune(nom: str) -> bool:
    mots = en_mots(nom)
    return bool(_COMMUN.search(mots)) or ("0" in lots_cites(nom) and not _LOT_ZERO_NOMME.search(mots))


def _dossier_du_lot(dossiers: Dossiers) -> str:
    """Le plus proche qui cite un lot ; "" : aucun, ou des pièces communes à tous."""
    dossier = next((d for d in reversed(dossiers) if lots_cites(d) or _est_commune(d)), "")
    return "" if _est_commune(dossier) else dossier


def lots_de(nom: str, dossiers: Dossiers) -> set[str]:
    """Les lots pour qui ce fichier est rangé : ceux que cite son nom, sinon son dossier. Vide : tous, ou rien ne le dit."""
    return set(lots_cites(nom) or lots_cites(_dossier_du_lot(dossiers)))


# ─── Les noms ─────────────────────────────────────────────────────────────────

_NUMEROS = re.compile(r"(?: \(\d+\))*$")
_DEVANT = re.compile(r"^[\W_]*(?:\d{1,2}(?:\.\d{1,2})*(?:[a-z]?\s*[-–_.)]+\s*|\s+))+(?=.*[^\W\d_])", re.IGNORECASE)      # « 02 - Bâtiment A »


def _avec(nom: str, *etiquettes: str) -> str:
    """« CCTP (1).pdf » et « Lot 2 » → « CCTP - Lot 2 (1).pdf »"""
    corps, extension = os.path.splitext(nom)
    fin = _NUMEROS.search(corps).start()
    suite = "".join(f" - {etiquette}" for etiquette in etiquettes if etiquette) + corps[fin:] + extension
    return corps[:min(fin, NOM_MAX - len(suite))].rstrip() + suite


def _etiquette(dossiers: Sequence[str]) -> str:
    """« 02_Bâtiment A », « Prix » → « Bâtiment A - Prix »"""
    texte = " - ".join(" ".join(_DEVANT.sub("", d).replace("_", " ").split()) for d in dossiers)
    return texte if len(texte) <= _ETIQUETTE_MAX else texte[:_ETIQUETTE_MAX].rsplit(" ", 1)[0].rstrip(" -")


def nommer(pieces: Sequence[tuple[str, Sequence[Dossiers]]]) -> list[tuple[str, str]]:
    """Le nom et le type de chaque pièce, d'après le nom qu'elle porte et tous les endroits où l'archive la range. Celles qui décrivent des
    ouvrages existants, « DOE.zip/Lot 6/Cahier technique.pdf », ne sont pas de ce marché : ni leur type ni leur lot ne se lisent."""
    debut = int(any(d_apres_le_nom(nom) in ("rc", "ccap") for nom, _ in pieces))       # « Refonte des DOE.zip » qui porte un règlement
    existantes = [all(any(map(range_l_existant, place[debut:])) for place in rangee) for _, rangee in pieces]
    du_marche = iter(_nommer([piece for piece, existante in zip(pieces, existantes) if not existante]))
    return [(nom if de_l_existant(nom) else _avec(nom, EXISTANT), "information") if existante else next(du_marche)
            for (nom, _), existante in zip(pieces, existantes)]


def _nommer(pieces: Sequence[tuple[str, Sequence[Dossiers]]]) -> list[tuple[str, str]]:
    if not pieces:
        return []
    recus, places = [nom for nom, _ in pieces], [rangee for _, rangee in pieces]
    types = [d_apres_le_nom(nom, rangee[0]) for nom, rangee in pieces]
    # « Ecole lot 5.zip », et le dossier de ce nom qu'elle contient souvent : ainsi nommés par un client que seul ce lot intéresse, ils
    # rangent aussi les pièces des autres. Ce que toutes ont au-dessus d'elles ne dit leur lot que si rien d'autre n'en cite.
    racine = os.path.commonprefix([place for rangee in places for place in rangee])
    tous = {lot for texte in {*recus, *(d for rangee in places for place in rangee for d in place[len(racine):])} for lot in lots_cites(texte)}
    if tous <= (du_dessus := set(lots_cites(_dossier_du_lot(racine)))):
        tous = du_dessus
    else:
        places = [[place[len(racine):] for place in rangee] for rangee in places]

    noms, du_lot = [], []
    for nom, type_, rangee in zip(recus, types, places):
        dossiers = [_dossier_du_lot(place) for place in rangee]
        du_lot.append(intitule(dossiers) if all(dossiers) else "")
        lots = lots_cites(du_lot[-1])
        # Un règlement, un CCAP, un plan, un nom qui dit déjà son lot : l'étiquette n'y changerait rien.
        muette = type_ in ("rc", "ccap") or assign_document_lots(nom, type_) != ["all"] or _est_commune(nom) or (len(lots) > 1 and set(lots) == tous)
        noms.append(nom if muette else _avec(nom, du_lot[-1]))

    jumelles = defaultdict(list)
    for i, nom in enumerate(noms):
        jumelles[nom.casefold()].append(i)
    for groupe in jumelles.values():
        for i, dossiers in zip(groupe, _qui_separent([places[i][0] for i in groupe])):
            lots = du_lot[i] if noms[i] != recus[i] or any(map(lots_cites, dossiers)) else ""
            nom = _avec(recus[i], _etiquette([d for d in dossiers if not lots_cites(d)]), lots)
            # Le dossier ne change pas ce que le nom dit déjà : « CCTP Lot 2 - 3e étage.pdf » citerait le lot 3.
            if lots_cites(nom) in (lots_cites(noms[i]), lots_cites(lots)) and d_apres_le_nom(nom) in (d_apres_le_nom(recus[i]), types[i]):
                noms[i] = nom
    return list(zip(noms, types))


def _qui_separent(chemins: list[Dossiers]) -> list[Dossiers]:
    """De chaque chemin, les dossiers que les autres n'ont pas tous : « DCE/Bâtiment A/Prix », « DCE/Bâtiment B/Prix » → les bâtiments."""
    debut = len(os.path.commonprefix(chemins))
    fin = min(len(os.path.commonprefix([chemin[::-1] for chemin in chemins])), min(map(len, chemins)) - debut)
    return [chemin[debut:len(chemin) - fin] for chemin in chemins]
