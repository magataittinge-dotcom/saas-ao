"""Où et comment se lit un passage cité du RC (bloc 9, tranche 4) — lecture déterministe : son article, sa phrase entière, et la
signature qu'une colonne du règlement lui demande.

La signature (ou la phase, la condition) d'une pièce est lue dans un extrait du
règlement de la consultation (source_in_rc). Pour que l'utilisateur retrouve le
passage, l'écran cite l'article : le dernier intitulé d'article qui précède
l'extrait dans le texte du document. Rien n'est deviné : si aucun intitulé ne
précède l'extrait, ou si l'extrait est introuvable, la réponse est None et
l'écran ne cite que le document et la page.

Intitulés reconnus (une ligne, 120 caractères au plus) :
  • « Article 5 — … », « ARTICLE 5.2 : … », « Art. 5.2 … » ;
  • « 5.2 Présentation des candidatures », « 8-5.3 – Sécurité des travailleurs » (numéro à points ou à tirets, sans
    ponctuation finale).
Un simple élément de liste (« 1. Un extrait Kbis ») n'est pas un article.
"""
import re
import unicodedata
from bisect import bisect_right
from typing import Optional

from services.listes_texte import FIN_FORTE, Texte, debut_de_phrase, fin_de_phrase, fond, suit
from services.texte_libre import abreger

_ARTICLE = re.compile(r"^(?:article|art\.?)\s+(\d+(?:[.\-]\d+)*)\b\s*[-–—:.)]*\s*(.*)$", re.IGNORECASE)
_NUMERO_COMPOSE = re.compile(r"^(\d{1,2}(?:[.\-]\d{1,2}){1,3})(?:\s*[-–—:.)]\s*|\s+)([A-ZÀ-ÖØ-Þ][^\n]*)$")
_LONGUEUR_MAX = 120
_SONDE = 90   # caractères de l'extrait cherchés dans le texte
# Le tableau des pièces d'un règlement : « Libellés | Signature », puis une ligne par pièce, qui finit par « Oui » ou « Non ».
_COLONNE_SIGNATURE = re.compile(r"(?:libelles?|pieces?|documents?|designations?|intitules?|formulaires?)\b.{0,60}\bsign(?:atures?|es?)"
                                r"(?: (?:obligatoire|requise|exigee|demandee))?(?: ?\(?oui ?/ ?non\)?)?")
_REPONSE = re.compile(r"(?:^|(?<=\s))(?<!\bou )(oui|non)$")      # « qu'ils soient ou non⏎intégrés » n'en est pas une
_LIGNES_DU_TABLEAU, _LIGNES_D_UNE_PIECE = 80, 8


def _blancs(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("’", "'")).strip()


def _plie(s: str) -> str:
    s = unicodedata.normalize("NFKD", _blancs(s).casefold())
    return "".join(c for c in s if not unicodedata.combining(c))


def _intitule(ligne: str) -> Optional[str]:
    ligne = _blancs(ligne)
    if not ligne or len(ligne) > _LONGUEUR_MAX:
        return None
    m = _ARTICLE.match(ligne)
    if m:
        titre = m.group(2).strip(" -–—:.")
        return f"Article {m.group(1)}" + (f" — {titre}" if titre else "")
    m = _NUMERO_COMPOSE.match(ligne)
    if m and not ligne.endswith((";", ",", ".")):
        return f"Article {m.group(1)} — {m.group(2).rstrip(' :')}"
    return None


def _sans_coupes(passage: str) -> str:
    """D'un seul tenant, sans la puce qui l'ouvre ni la virgule qui la suit : « les sous-⏎traitants », « - une assurance ; »."""
    return re.sub(r"^[^\w«([]+", "", " ".join(re.sub(r"(?<=\w)-\n\s*(?=[a-zà-ÿ])", "-", passage).split())).rstrip(" ;,")


class LecteurRc:
    """Un document lu une fois (texte plié ligne à ligne), interrogé pour chaque extrait."""

    def __init__(self, texte: Optional[str]):
        self._texte = Texte(texte or "")
        self._lignes = (texte or "").splitlines()
        self._flux, self._debuts = "", []
        for ligne in self._lignes:
            self._debuts.append(len(self._flux))
            self._flux += _plie(ligne) + " "

    def _trouver(self, extrait: str) -> Optional[re.Match]:
        """Le passage. S'il revient, celui qui l'écrit avec les mêmes capitales (« La décomposition du prix… » dans la liste des pièces du
        dossier, « La Décomposition du Prix… » dans celle de l'offre), sinon le premier."""
        mots = fond(extrait).split()
        lus = list(re.finditer(r"\s+".join(map(re.escape, mots)), self._texte.plie)) if mots else []
        return next((m for m in lus if self._texte.brut[m.start():m.end()].split() == extrait.split()), lus[0] if lus else None)

    def article_avant(self, extrait: Optional[str]) -> Optional[str]:
        """« Article 5.2 — Présentation des candidatures », ou None."""
        if not self._lignes or not extrait:
            return None
        sonde = _plie(extrait)[:_SONDE].strip()
        if len(sonde) < 15:
            return None
        if lu := self._trouver(extrait):
            k = len((self._texte.brut[:lu.start()] + "x").splitlines()) - 1
        elif (pos := self._flux.find(sonde)) >= 0:
            k = bisect_right(self._debuts, pos) - 1
        else:
            return None
        for i in range(k, -1, -1):
            trouve = _intitule(self._lignes[i])
            if trouve:
                return trouve
        return None

    def phrase(self, extrait: str, maximum: int) -> tuple[str, Optional[str]]:
        """L'extrait jusqu'aux bouts de sa phrase, et ce que la colonne « Signature » du règlement en dit (« oui », « non », None).

        L'analyse le copie court, et s'arrête où la ligne du PDF s'arrête (« elles doivent être accompagnées d'une »). Tel quel s'il
        n'est pas retrouvé. Trop longue, la phrase garde son début s'il laisse lire l'extrait et sa suite, sinon elle commence à lui, et se coupe à un mot."""
        lu = self._trouver(extrait)
        if lu is None:
            return extrait, None
        texte, debut, fin = self._texte, lu.start(), self._fin(lu.end())
        signature, reponse = self._signature(lu.start(), lu.end())
        fin = min(fin, reponse)
        if texte.brut[debut].islower():
            debut = debut_de_phrase(texte, debut, FIN_FORTE)
        entiere = _sans_coupes(texte.brut[debut:fin])
        if len(entiere) <= maximum or len(_sans_coupes(texte.brut[debut:lu.end()])) < maximum * .6:
            return abreger(entiere, maximum), signature
        parenthese = texte.brut.rfind("(", debut, lu.start())
        if parenthese >= 0 and ")" not in texte.brut[parenthese:lu.start()]:       # « (attestation⏎sur l'honneur fournie par la société…) »
            return abreger(_sans_coupes(texte.brut[parenthese + 1:fin]).rstrip(".").removesuffix(")"), maximum), signature
        suite = "… " if debut < lu.start() else ""
        return suite + abreger(_sans_coupes(texte.brut[lu.start():fin]), maximum - len(suite)), signature

    def _signature(self, debut: int, fin: int) -> tuple[Optional[str], int]:
        """La réponse de la colonne « Signature » à la ligne du tableau qui porte ce passage, et où elle est écrite."""
        rien = None, len(self._texte.brut)
        au_dessus = self._texte.plie[:debut].split("\n")[:-1][-_LIGNES_DU_TABLEAU:]
        for ligne in reversed(au_dessus):
            if _intitule(ligne):
                return rien
            if _COLONNE_SIGNATURE.fullmatch(_blancs(ligne)):
                break
        else:
            return rien
        for ligne in self._texte.lignes(self._texte.brut.rfind("\n", 0, fin) + 1, _LIGNES_D_UNE_PIECE):
            reponse = _REPONSE.search(ligne.plie)
            if reponse:
                return reponse[1], ligne.debut + reponse.start()
            if not ligne.brut.strip() or _intitule(ligne.brut):
                break
        return rien

    def _fin(self, apres: int) -> int:
        """La fin de la phrase, sans passer à la ligne suivante d'un tableau ou d'une liste sans puces."""
        texte = self._texte
        fin = fin_de_phrase(texte, apres - 1)
        for ligne in texte.lignes(texte.brut.rfind("\n", 0, apres) + 1, 8):
            if ligne.fin >= fin:
                return fin
            suivante = texte.lignes(ligne.fin + 1, 1)[0].brut.lstrip()
            if ligne.fin >= apres and not suit(ligne.brut, suivante, pleine=False):
                return ligne.fin
        return fin


def article_avant(texte: Optional[str], extrait: Optional[str]) -> Optional[str]:
    """Un seul extrait : voir LecteurRc pour en lire plusieurs dans le même document."""
    return LecteurRc(texte).article_avant(extrait)
