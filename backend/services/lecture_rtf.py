"""Le texte d'un .rtf, lu dans le fichier lui-même : ni LibreOffice, ni attente. Des bailleurs sociaux donnent ainsi leur cadre de mémoire,
leur DC1 et leur DC2, et bien des « .doc » en sont.

Un RTF est une suite de mots (« \\par »), de lettres et de groupes entre accolades ; à sa fin, un groupe rend la mise en forme qu'il a reçue.
Même forme que le texte d'un .docx : le corps se marque comme celui d'un ancien Word, et `lecture_doc.en_lignes` le met en lignes. Les
numéros de liste que Word y a écrits et les cases à cocher sont gardés ; les images, les en-têtes, les notes, le texte supprimé ou masqué, non."""
from __future__ import annotations

import re
from collections.abc import Iterator
from typing import List, NamedTuple, Optional, Union

from services import cases_dessinees
from services.lecture_doc import CELLULE, PARAGRAPHE, RANGEE, SOUS_CELLULE, SOUS_PARAGRAPHE, SOUS_RANGEE, en_lignes, rangees

SIGNATURE = b"{\\rtf"
_PROFONDEUR_MAX = 2000
_JETON = re.compile(r"\\([a-zA-Z]+)(-?\d{1,9})? ?|\\'([0-9a-fA-F]{2})|\\(.)|([{}])|([^\\{}\r\n]+)|[\r\n]+|\\", re.S)
_DEBUT_DE_GROUPE = re.compile(r"[\r\n]*(\\\*)?[\r\n]*(?:\\([a-zA-Z]+))?")
_ACCOLADE = re.compile(r"\\bin(\d{1,9}) ?|\\.|[{}]", re.S)
_POLICE, _JEU = re.compile(r"\\f(\d{1,6})"), re.compile(r"\\fcharset(\d{1,3})")

# Rien de ces groupes ne s'affiche dans le corps. D'un groupe « {\* » inconnu non plus : c'est la règle du format.
_SANS_TEXTE = frozenset(
    "colortbl stylesheet info pict header headerl headerr headerf footer footerl footerr footerf footnote nonesttables shprslt nonshppict "
    "listtable listoverridetable revtbl sp xe tc".split())
_A_LIRE = frozenset("shppict shpinst shpgrp do fldinst formfield nesttableprops".split())
_MUETS = frozenset({"formfield", "nesttableprops"})         # lus pour l'état d'une case ou une fin de rangée, jamais pour leur texte
_NUMEROS, _ZONES, _CHAMP = frozenset({"listtext", "pntext"}), frozenset({"shptxt", "dptxbxtext"}), "fldinst"
_SIGNES = {"tab": "\t", "line": "\x0b", "emdash": "—", "endash": "–", "bullet": "•", "lquote": "‘", "rquote": "’", "ldblquote": "“",
           "rdblquote": "”", "emspace": " ", "enspace": " ", "qmspace": " ", "page": "\x0c", "column": "\x0c", "sect": "\x0c"}
_ECHAPPES = {"~": "\u00a0", "_": "-", "\r": "\r", "\n": "\r", "\\": "\\", "{": "{", "}": "}"}
_JEUX = {77: "mac_roman", 161: "cp1253", 162: "cp1254", 177: "cp1255", 178: "cp1256", 186: "cp1257", 204: "cp1251", 238: "cp1250"}
_PAGES = re.compile(r"125[0-8]|437|850|852|874")
_DE_SYMBOLES, _D_ORIGINE = 2, 25            # une police de symboles ; une case laissée dans son état d'origine


class RtfIllisible(ValueError):
    """Pas un RTF, ou des groupes imbriqués sans fin."""


class _Etat(NamedTuple):
    groupe: str = ""
    muet: bool = False
    cache: bool = False             # masqué, ou supprimé par le suivi des modifications
    police: int = -1
    a_sauter: int = 1               # signes de remplacement écrits après chaque « \\u »
    en_tableau: bool = False
    profondeur: int = 1


def est_un_rtf(tete: bytes) -> bool:
    return tete[:5] == SIGNATURE


def texte_rtf(octets: bytes) -> str:
    """Le texte de ce .rtf ; lève si le fichier n'en est pas un."""
    return en_lignes(_Lecteur(octets).lire())


def rangees_rtf(octets: bytes) -> Iterator[Union[str, List[str]]]:
    """Dans l'ordre : un paragraphe, ou une rangée de tableau, chaque cellule à sa place, vide comprise."""
    return rangees(_Lecteur(octets).lire())


class _Lecteur:
    def __init__(self, octets: bytes):
        if not est_un_rtf(octets):
            raise RtfIllisible("autre format que RTF")
        self._source, self._etat, self._pile = octets.decode("latin-1"), _Etat(), []
        self._polices: dict = {}                    # numéro → (jeu de caractères, nom)
        self._page = "cp1252"
        self._sorties: list = [[]]                  # le corps, puis le numéro ou la zone de texte en cours
        self._zones: list = []                      # elles attendent la fin de la ligne où elles sont ancrées
        self._a_sauter = 0
        self._champ: dict = {}                      # « ffres », « ffdefres » : l'état de la case à cocher en cours
        self._numero: Optional[int] = None          # où s'est écrit le numéro du paragraphe en cours

    def lire(self) -> str:
        place = 0
        while jeton := _JETON.match(self._source, place):
            place = jeton.end()
            mot, nombre, hexa, signe, accolade, texte = jeton.groups()
            saut, self._a_sauter = self._a_sauter, 0
            if accolade == "{":
                place = self._ouvrir(place)
            elif accolade:
                self._fermer()
            elif mot == "bin":
                place += max(0, int(nombre or 0))
            elif mot:
                self._mot(mot, None if nombre is None else int(nombre))
            elif hexa or texte:
                lettres = chr(int(hexa, 16)) if hexa else texte
                self._a_sauter = max(0, saut - len(lettres))
                self._ecrire(self._lettres(lettres[saut:]))
            elif signe:
                self._ecrire(_ECHAPPES.get(signe, ""))
            else:
                self._a_sauter = saut               # un retour à la ligne du fichier ne compte pas
        while self._pile:                           # fichier coupé
            self._fermer()
        self._ecrire("\r")
        self._poser_les_zones()
        corps = "".join(self._sorties[0]).encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
        return cases_dessinees.serrer(corps)

    def _ouvrir(self, place: int) -> int:
        """Entre dans un groupe, ou le passe d'un coup : les images font des Mo de chiffres."""
        ignorable, nom = _DEBUT_DE_GROUPE.match(self._source, place).groups()
        if nom == "fonttbl":
            fin = self._fin_du_groupe(place)
            for fiche in self._source[place:fin].split(";"):
                if (numero := _POLICE.search(fiche)) and (jeu := _JEU.search(fiche)):
                    self._polices[int(numero[1])] = int(jeu[1]), fiche[jeu.end():]
            return fin
        if nom in _SANS_TEXTE or ignorable and nom not in _A_LIRE:
            return self._fin_du_groupe(place)
        if len(self._pile) >= _PROFONDEUR_MAX:
            raise RtfIllisible("groupes imbriqués sans fin")
        self._pile.append(self._etat)
        if nom in _NUMEROS or nom in _ZONES or nom == _CHAMP:
            self._sorties.append([])
            self._etat = _Etat(nom)
            self._champ = {}
        else:
            self._etat = self._etat._replace(groupe=nom or "", muet=self._etat.muet or nom in _MUETS)
        return place

    def _fin_du_groupe(self, place: int) -> int:
        """Juste après l'accolade qui ferme le groupe ouvert avant `place`."""
        profondeur = 1
        while profondeur and (m := _ACCOLADE.search(self._source, place)):
            place = m.end() + int(m[1] or 0)
            profondeur += {"{": 1, "}": -1}.get(m[0], 0)
        return len(self._source) if profondeur else place

    def _fermer(self) -> None:
        if not self._pile:
            return
        groupe, self._etat = self._etat.groupe, self._pile.pop()
        if groupe in _NUMEROS:
            if numero := "".join(self._sorties.pop()).strip():
                self._numero = len(self._sorties[-1])
                self._sorties[-1].append(f"{numero} " if numero in "☒☐" or numero != "o" and re.search(r"[^\W_]", numero) else "- ")
        elif groupe in _ZONES:
            self._zones.append("".join(self._sorties.pop()))
        elif groupe == _CHAMP and "FORMCHECKBOX" in "".join(self._sorties.pop()):
            etat = self._champ.get("ffres", _D_ORIGINE)
            self._ecrire(cases_dessinees.COCHEE if (self._champ.get("ffdefres") if etat == _D_ORIGINE else etat) else cases_dessinees.VIDE)

    def _poser_les_zones(self) -> None:
        if len(self._sorties) == 1 and self._zones:
            self._sorties[0] += [f"{zone}\r" for zone in self._zones]
            self._zones = []

    def _finir_le_paragraphe(self, dans_une_case: bool) -> None:
        """Word numérote aussi un paragraphe vide ; seule une case de tableau montre un numéro tout seul (« 1 | Gros œuvre »)."""
        place, self._numero = self._numero, None
        sortie = self._sorties[-1]
        if place is not None and place < len(sortie) and not "".join(sortie[place + 1:]).strip() and not (dans_une_case and sortie[place] != "- "):
            sortie[place] = ""

    def _ecrire(self, texte: str) -> None:
        if texte and not self._etat.muet and not self._etat.cache:
            self._sorties[-1].append(texte)

    def _lettres(self, texte: str) -> str:
        jeu = self._polices.get(self._etat.police, (0, ""))[0]
        if jeu == _DE_SYMBOLES:
            return "".join(c if c.isspace() else self._symbole(0xF000 + ord(c)) for c in texte)
        return texte if texte.isascii() else texte.encode("latin-1", "replace").decode(_JEUX.get(jeu, self._page), "replace")

    def _symbole(self, code: int) -> str:
        """Le dessin d'une police de symboles : une case, une puce de liste, ou rien."""
        police = self._polices.get(self._etat.police, (0, ""))[1]
        return cases_dessinees.glyphe(code, lambda: police) or ("•" if self._etat.groupe in _NUMEROS else "")

    def _mot(self, mot: str, n: Optional[int]) -> None:
        etat = self._etat
        if mot == "u" and n is not None:
            code = n % 0x10000
            self._ecrire(self._symbole(code) if 0xF000 <= code <= 0xF0FF else chr(code))
            self._a_sauter = etat.a_sauter
        elif mot == "uc":
            self._etat = etat._replace(a_sauter=max(0, n or 0))
        elif mot == "f" and n is not None:
            self._etat = etat._replace(police=n)
        elif mot == "plain":
            self._etat = etat._replace(police=-1, cache=False)
        elif mot in ("v", "deleted"):
            self._etat = etat._replace(cache=n != 0)
        elif mot == "pard":
            self._etat = etat._replace(en_tableau=False, profondeur=1)
        elif mot == "intbl":
            self._etat = etat._replace(en_tableau=True)
        elif mot == "itap":
            self._etat = etat._replace(en_tableau=bool(n), profondeur=n or 1)
        elif mot == "par":
            self._finir_le_paragraphe(etat.en_tableau)
            self._ecrire("\r" if not etat.en_tableau else SOUS_PARAGRAPHE if etat.profondeur > 1 else PARAGRAPHE)
            if not etat.en_tableau:
                self._poser_les_zones()
        elif mot in ("cell", "nestcell"):
            self._finir_le_paragraphe(True)
            self._sorties[-1].append(CELLULE if mot == "cell" else SOUS_CELLULE)
        elif mot in ("row", "nestrow"):
            self._sorties[-1].append(RANGEE if mot == "row" else SOUS_RANGEE)
            if mot == "row":
                self._poser_les_zones()
        elif mot == "mac" or mot == "ansicpg" and _PAGES.fullmatch(str(n)):
            self._page = "mac_roman" if mot == "mac" else f"cp{n}"
        elif mot in ("ffres", "ffdefres"):
            self._champ[mot] = n
        elif mot in _SIGNES:
            self._ecrire(_SIGNES[mot])
