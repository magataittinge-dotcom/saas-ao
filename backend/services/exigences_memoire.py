"""B4 (PLAN § 7.3, reste) — chaque exigence de contenu technique du règlement pointe vers le paragraphe du mémoire
qui la traite, sinon « À couvrir ». Déterministe, sans IA, recalculé à chaque lecture (rien n'est écrit).

Quelles exigences : celles que l'analyse a classées « offre » (documents et contenu de l'offre) ou
« critères de notation », lues dans le RÈGLEMENT (le routeur garde celles dont le document source est un RC), avec
leur source. Sont écartées avant tout calcul : les pièces et formulaires (DC1, DC2, DUME, acte d'engagement, DPGF,
attestations…), la forme (nombre de pages, format, police), et tout ce qui parle de prix (frontière chiffrage :
``memoire_criteres._est_prix``). Une exigence générale (« la valeur technique de l'offre »), sans mot précis, se lit
sur l'ensemble du mémoire : elle n'est pas listée (même règle que les sous-critères).

Le rapprochement : MÊME normalisation que ``memoire_criteres`` (accents, casse, ligatures, pluriels et féminins,
racine de 7 lettres, mots vides, mots d'usage courant du BTP), plus les verbes et noms de consigne du règlement
(« le candidat précisera les modalités… ») qui ne désignent aucun contenu. Deux racines se valent si elles sont
égales ou si l'une commence l'autre (4 lettres au moins ; « évacués » / « évacuation »).

  • Un paragraphe (ligne non vide d'une section) traite l'exigence quand il porte au moins la moitié de ses mots
    précis (et au moins deux, sauf exigence d'un seul mot) : le paragraphe qui en porte le plus, puis le premier.
  • À défaut, une section qui, à elle seule, en porte la moitié : son paragraphe qui en porte le plus.
  • Le préambule, qui résume tout le mémoire, ne sert qu'à défaut d'une partie qui traite l'exigence.
  • Sinon : « À couvrir », avec la section la plus proche (celle qui en porte le plus, s'il y en a une).

Mots positifs seulement : « Traitée », « À couvrir » ; jamais « manquant », « incomplet » ni « absent ».
"""
from __future__ import annotations

import re
from bisect import bisect_left
from collections import Counter
from typing import Any, Iterable

from services.limite_pages import fixe_une_longueur
from services.memoire_criteres import _COURANTES, _est_prix, _racines, _sans_accents
from services.relecture_memoire import sections_du_memoire

TRAITEE = "traitee"
A_COUVRIR = "a_couvrir"
_LIBELLES = {TRAITEE: "Traitée", A_COUVRIR: "À couvrir"}
CATEGORIES_CONTENU = ("offre", "criteres_notation")
_EXTRAIT = 160
_TEXTE = 400

# Verbes et noms de consigne : ils disent ce que le candidat doit faire, pas de quoi le mémoire parle.
_CONSIGNE = _racines(
    "candidat candidats soumissionnaire titulaire preciser precisera precise indiquer indiquera detailler detaillera "
    "decrire decrira presenter presentera presentation fournir fournira justifier justifiera expliquer expliquera "
    "developper developpera exposer exposera mentionner mentionnera comprendre comprendra notamment modalite "
    "modalites memoire note methodologique cadre reponse doit devra devront sera seront ensemble element elements "
    "dispositions disposition chaque toute tous permettant permettre envisagees envisages prevues prevus "
    "pts point points"
)

# Pièces, formulaires et forme : ce n'est pas le contenu du mémoire.
_PIECE_OU_FORME = re.compile(
    r"\b(?:dc\s?1|dc\s?2|dc\s?4|dume|acte\s+d.?\s?engagement|ae|dpgf|bpu|dqe|kbis|urssaf|attestations?|"
    r"certificats?\s+(?:fiscal|social)|signe[es]?|signature|formats?|police|a4|a3|exemplaires?|cle\s+usb|"
    r"plateforme|profil\s+(?:d.?\s?)?acheteur|plis?|fichiers?|dossiers?\s+electroniques?|nommer|nommage|"
    r"renseignements?\s+complementaires|questions?\s+ecrites?)\b")


# Une exigence qui fixe une longueur est de pure forme, sauf si elle dit aussi quoi écrire.
_LONGUEUR = _racines(
    "page feuille recto verso format total volume taille nombre maximum maximal maxi limite limiter depasser depassera exceder excedera "
    "annexe sommaire garde couverture matieres hors compris comprise inclus incluse"
)
_DIT_QUOI = re.compile(r"\b(?:decri|detaill|precis|expliqu|expos|developp|justifi|indiqu|mentionn|presente|compren[da]|contien|contenant)")


def _racines_contenu(texte: str) -> frozenset[str]:
    """Les mots précis de l'exigence, ce dont le mémoire doit parler. « Le mémoire ne dépassera pas 20 pages, hors annexes » n'en a aucun."""
    racines = frozenset(r for r in _racines(texte) if r not in _COURANTES and r not in _CONSIGNE)
    if not fixe_une_longueur(texte):
        return racines
    return racines - _LONGUEUR if _DIT_QUOI.search(_sans_accents(texte)) or elements_de_liste(texte) else frozenset()


def _meme_racine(a: str, b: str) -> bool:
    if a == b:
        return True
    court, long_ = (a, b) if len(a) <= len(b) else (b, a)
    if len(court) >= 4:
        return long_.startswith(court)
    return len(court) == 3 and len(long_) == 4 and long_.startswith(court)


def _suffit(n: int, total: int) -> bool:
    if total == 1:
        return n == 1
    return n >= 2 and 2 * n >= total


def est_contenu_technique(e: dict) -> bool:
    """Exigence de contenu de l'offre technique (catégorie, pas de pièce, de forme ni de prix), avec une source."""
    texte = str(e.get("texte") or "").strip()
    if not texte or e.get("categorie") not in CATEGORIES_CONTENU or not e.get("source"):
        return False
    norm = _sans_accents(texte)
    if _est_prix(texte) or _PIECE_OU_FORME.search(norm):
        return False
    return bool(_racines_contenu(texte))


def _paragraphes(contenu: Any) -> list[tuple[str, str, int, str, frozenset[str]]]:
    """(ancre, titre de section, rang du paragraphe dans la section, texte, racines) — ordre du document."""
    sortie = []
    for s in sections_du_memoire(contenu if isinstance(contenu, dict) else {}):
        rang = 0
        for ligne in s.texte.split("\n"):
            if not ligne.strip():
                continue
            sortie.append((s.ancre, s.titre, rang, ligne.strip(), frozenset(_racines(ligne))))
            rang += 1
    return sortie


def _extrait(texte: str) -> str:
    return texte if len(texte) <= _EXTRAIT else texte[:_EXTRAIT].rsplit(" ", 1)[0] + " …"


def elements_de_liste(texte: str) -> list[str]:
    """Une exigence qui énumère (« un mémoire comprenant : A, B, C ») : ses éléments, chacun relié à part. Sinon []."""
    if ":" not in texte:
        return []
    suite = texte.split(":", 1)[1]
    elements = [m.strip(" .;-–") for m in re.split(r"[,;]|\s[-–]\s|\n", suite)]
    elements = [m for m in elements if _racines_contenu(m)]
    return elements if len(elements) >= 2 else []


class _Memoire:
    """Les paragraphes et sections du mémoire, lus une fois pour toutes les exigences.

    P2-2 (relecture du 12/11) — index des racines du mémoire : pour une racine d'exigence, les paragraphes qui portent
    une racine équivalente (``_meme_racine``) se trouvent par quelques recherches (égalité, préfixes de la racine,
    racines qui la prolongent par ``bisect`` dans le vocabulaire trié), au lieu de la comparer à toutes les racines de
    chaque paragraphe et de chaque section (200 exigences sur 33 pages : 20 s avant, sous 1 s après). Même résultat
    que l'ancien calcul (tests/test_exigences_memoire_index.py le compare sur des cas variés)."""

    def __init__(self, contenu: Any):
        self.paragraphes = _paragraphes(contenu)
        self.par_section: dict[str, frozenset[str]] = {}
        self.titres: dict[str, str] = {}
        postings: dict[str, list[int]] = {}
        for i, (ancre, titre, _rang, _texte, racines) in enumerate(self.paragraphes):
            self.par_section[ancre] = self.par_section.get(ancre, frozenset()) | racines
            self.titres[ancre] = titre
            for r in racines:
                postings.setdefault(r, []).append(i)
        self.ordre = {a: k for k, a in enumerate(self.par_section)}
        self._postings = postings
        self._vocabulaire = sorted(postings)
        self._cache: dict[str, tuple[frozenset[int], frozenset[str]]] = {}

    def _equivalentes(self, r: str) -> set[str]:
        """Les racines du mémoire ``t`` telles que ``_meme_racine(r, t)``."""
        voc, postings, n = self._vocabulaire, self._postings, len(r)
        sortie = {r} if r in postings else set()
        if n >= 3:
            # t prolonge r : 4 lettres au moins pour r ; ou r de 3 lettres et t de 4.
            j = bisect_left(voc, r)
            while j < len(voc) and voc[j].startswith(r):
                if n >= 4 or len(voc[j]) == 4:
                    sortie.add(voc[j])
                j += 1
        # r prolonge t : t de 4 lettres au moins ; ou t de 3 lettres et r de 4.
        sortie.update(r[:k] for k in range(4, n) if r[:k] in postings)
        if n == 4 and r[:3] in postings:
            sortie.add(r[:3])
        return sortie

    def _porteurs(self, r: str) -> tuple[frozenset[int], frozenset[str]]:
        """(paragraphes, sections) qui portent une racine équivalente à ``r`` — calculés une fois par racine."""
        if r not in self._cache:
            paragraphes = frozenset(i for t in self._equivalentes(r) for i in self._postings[t])
            self._cache[r] = (paragraphes, frozenset(self.paragraphes[i][0] for i in paragraphes))
        return self._cache[r]

    def relier(self, cible: frozenset[str]) -> dict:
        """``{statut, libelle, ancre, section, paragraphe, extrait}`` pour un ensemble de racines."""
        total = len(cible)
        par_paragraphe: Counter[int] = Counter()
        par_section: Counter[str] = Counter()
        for r in cible:
            paragraphes, sections = self._porteurs(r)
            par_paragraphe.update(paragraphes)
            par_section.update(sections)
        # Seuls comptent les paragraphes et sections qui portent au moins une racine (``_suffit`` exige n >= 1) ;
        # à égalité, le premier dans l'ordre du document (comme l'ancien ``max`` sur (n, -rang)).
        notes = [(n, -i) for i, n in par_paragraphe.items()]
        sections_notees = [(n, -self.ordre[a], a) for a, n in par_section.items()]
        # Le préambule résume tout le mémoire : il ne sert qu'à défaut d'une partie qui traite l'exigence.
        for avec_preambule in (False, True):
            meilleur = max((x for x in notes if avec_preambule or self.paragraphes[-x[1]][0] != "preambule"),
                           default=None)
            if meilleur and _suffit(meilleur[0], total):
                return _lien(self.paragraphes[-meilleur[1]])
            proche = max((s for s in sections_notees if avec_preambule or s[2] != "preambule"), default=None)
            if proche and _suffit(proche[0], total):
                dans = max(x for x in notes if self.paragraphes[-x[1]][0] == proche[2])
                return _lien(self.paragraphes[-dans[1]])
        proche = max(sections_notees, default=None)
        ancre = proche[2] if proche and proche[0] > 0 else None
        return {"statut": A_COUVRIR, "libelle": _LIBELLES[A_COUVRIR], "ancre": ancre,
                "section": self.titres.get(ancre or ""), "paragraphe": None, "extrait": None}


def _lien(p: tuple) -> dict:
    return {"statut": TRAITEE, "libelle": _LIBELLES[TRAITEE], "ancre": p[0], "section": p[1], "paragraphe": p[2],
            "extrait": _extrait(p[3])}


def relier_exigences(contenu: Any, exigences: Iterable[dict]) -> list[dict]:
    """``exigences`` : ``[{id, texte, categorie, source}]`` dans l'ordre du règlement. Rend une ligne par exigence de
    contenu technique : ``{id, texte, source, statut, libelle, ancre, section, paragraphe, extrait, elements}``.

    Une exigence qui énumère (« comprenant : A, B, C ») est « Traitée » quand CHACUN de ses éléments l'est ; ses
    ``elements`` disent lesquels (``{texte, statut, libelle, ancre, section, paragraphe, extrait}``) et la ligne
    pointe vers le premier élément à couvrir, sinon vers le premier élément."""
    memoire = _Memoire(contenu)
    lignes: list[dict] = []
    vues: set[frozenset[str]] = set()
    for e in exigences:
        if not est_contenu_technique(e):
            continue
        cible = _racines_contenu(e["texte"])
        if cible in vues:
            continue
        vues.add(cible)
        elements = [{"texte": t[:_TEXTE], **memoire.relier(_racines_contenu(t))}
                    for t in elements_de_liste(str(e["texte"]))]
        if elements:
            a_couvrir = [x for x in elements if x["statut"] == A_COUVRIR]
            tete = {k: v for k, v in (a_couvrir[0] if a_couvrir else elements[0]).items() if k != "texte"}
        else:
            tete = memoire.relier(cible)
        lignes.append({"id": e.get("id"), "texte": str(e["texte"]).strip()[:_TEXTE], "source": e.get("source"),
                       **tete, "elements": elements})
    return lignes


def resume(lignes: list[dict]) -> dict:
    """Le bloc ``exigences`` de la relecture."""
    traitees = sum(1 for l in lignes if l["statut"] == TRAITEE)
    return {"lignes": lignes, "traitees": traitees, "a_couvrir": len(lignes) - traitees}
