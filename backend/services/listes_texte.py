"""Lire une liste dans le texte d'une pièce du dossier : repères, sous-listes, lignes pliées, sauts de page.

Un texte sorti d'un PDF n'a plus de mise en page : une phrase trop longue y est coupée n'importe où, le tiret est parfois seul
sur sa ligne, un pied de page et un en-tête tombent au milieu de la liste. Module pur : ni base, ni fichier, ni modèle.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import NamedTuple

from services.options_cochees import retenues


def fond(texte: str) -> str:
    """Minuscules sans accents, MÊME LONGUEUR que le texte (les positions restent celles de l'original). La table de
    correspondance est faite sur les caractères DISTINCTS du texte : rapide même sur un règlement de plusieurs centaines de
    milliers de caractères."""
    def un(c: str) -> str:
        bas = c.lower().replace("’", "'")
        if len(bas) != 1:
            return c
        d = unicodedata.normalize("NFKD", bas)
        return d[0] if d and ord(d[0]) < 128 else bas
    table = {ord(c): un(c) for c in set(texte or "")}
    return (texte or "").translate(table)


# ── Repères ───────────────────────────────────────────────────────────────────

TIRETS = "-–—−‐‑"
# Ronds, carrés, flèches, coches ; les puces des polices de symboles (Wingdings) sortent des PDF en zone privée.
PUCES = "•·●*▪■◼□◻❑❒❏☐▢►▶▸‣○◦➢➤➔→⇒✓✔❖◆♦"
CLASSE_PUCES = re.escape(TIRETS + PUCES) + "\uf000-\uf0ff"          # à mettre entre crochets dans une expression
_MEME_PUCE = {**dict.fromkeys(TIRETS, "-"), **dict.fromkeys("•·●\uf0b7", "•")}
_RE_PUCE = re.compile(rf"\s*([{CLASSE_PUCES}])\s*")
_RE_ROND = re.compile(r"\s*o\s+(?=\S)")
_RE_NUMERO = re.compile(r"\s*\(?(\d{1,2}(?:\.\d{1,2}){0,3})(?:\s*([.)/°:–—-])[\s.)/°:–—-]*|\s+)(?=([^\W\d_]|[«\"“(\[])|$)")
_RE_NUMERO_EN_CASES = re.compile(r"\s*(\d{1,2})\t(\d{1,2})\t\s*(?=[^\W\d_a-z]|[«\"“(\[])")
_RE_SOUS_LETTRE = re.compile(r"\s*((?:[A-Z]|[IVX]{2,5})(?:\.\d{1,2}){1,3})(?:\s*[.)/:–—-])?[\s.)/:–—-]+(?=[^\W\d_]|[«\"“(\[])")
_RE_LETTRE = re.compile(r"\s*\(?([A-Za-z])\s?([.)/–—-])(?:\s+|$)")
_RE_ROMAIN = re.compile(r"\s*([IVX]{1,5})\s*(?:([.)/:–—-])[\s.)/:–—-]*|\s+(?=[A-ZÀ-Ý]{2}))")
_RE_MOT = re.compile(r"\s*(chapitre|partie|rubrique|thematique|theme|point|volet|section|item|paragraphe|(?:sous\s?-?\s?)?critere)\s+(?:n\s?°\s?)?"
                     r"(\d{1,2}(?:\.\d{1,2}){0,2}|[ivx]{1,4}|[a-h])(?![\w'])[\s.:)–—-]*")


class Repere(NamedTuple):
    genre: str               # ce qui distingue un niveau d'un autre : « 1. », « 1) », « 2. » pour « 2.4 », « a) », une puce
    rang: int | None         # None : une puce
    ecrit: str = ""          # « 1.1.2 », « II », « b »


def _romain(lettres: str) -> int:
    v = [{"I": 1, "V": 5, "X": 10}[c] for c in lettres.upper()] + [0]
    return sum(-a if a < b else a for a, b in zip(v, v[1:]))


INTITULE_MAX = 160             # lettres d'une ligne qui sert de titre sans numéro ni capitales


def intitule_de_groupe(ligne: str, suivante: Iterable[Repere]) -> bool:
    """« Thématiques : », au-dessus d'une liste dont les numéros (re)commencent à 1. `suivante` : ce qui ouvre la ligne d'après."""
    return (ligne.endswith(":") and len(ligne) <= INTITULE_MAX and not reperes(ligne)[0]
            and any(r.rang == 1 and r.ecrit == "1" for r in suivante))


def reperes(ligne: str) -> tuple[list[Repere], str]:
    """Ce qui ouvre la ligne : ``(repères possibles, reste)``. « I. » se lit de deux façons (chiffre romain, lettre) : la
    suite de la liste tranche (``Niveaux``)."""
    if m := _RE_PUCE.match(ligne):
        puce, reste = m.group(1), ligne[m.end():].strip()
        if puce in TIRETS and (reste[:1] in (*TIRETS, "_") or not reste and ligne.strip() != puce):
            return [], ligne.strip()                                    # un trait de séparation
        return [Repere(_MEME_PUCE.get(puce, puce), None)], reste
    if m := _RE_ROND.match(ligne):
        return [Repere("o", None)], ligne[m.end():].strip()
    if m := _RE_NUMERO_EN_CASES.match(ligne):                               # un tableau : « 2 | 1 | Moyens humains » est le 2.1
        chemin, dernier = m.groups()
        return [Repere(f"{chemin}.", int(dernier), f"{chemin}.{dernier}")], ligne[m.end():].strip()
    if m := _RE_NUMERO.match(ligne):
        numero, ponctuation, suite = m.groups()
        if not (ponctuation or "\t" in m.group(0) or suite and not suite.islower()):
            return [], ligne.strip()                                    # « 3 semaines »
        chemin, _, dernier = numero.rpartition(".")
        genre = f"{chemin}." if chemin else f"1{'-' if ponctuation in tuple('–—-') else ponctuation or ' '}"
        return [Repere(genre, int(dernier), numero)], ligne[m.end():].strip()
    if m := _RE_SOUS_LETTRE.match(ligne):                                   # « A.1 Gestion des déchets », « II.3 – Délais »
        chemin, _, dernier = m.group(1).rpartition(".")
        return [Repere(f"{chemin}.", int(dernier), m.group(1))], ligne[m.end():].strip()
    if m := _RE_MOT.match(fond(ligne[:40])):
        mot, ecrit = m.groups()
        dernier = ecrit.rpartition(".")[2]
        rang = int(dernier) if dernier.isdigit() else _romain(ecrit) if set(ecrit) <= set("ivx") else ord(ecrit) - 96
        return [Repere("sous-critere" if mot.startswith("sous") else mot, rang, ecrit.upper())], ligne[m.end():].strip()       # « Sous- critère »
    trouves, reste = [], ligne.strip()
    if m := _RE_ROMAIN.match(ligne):
        trouves.append(Repere(f"I{m.group(2) or ' '}", _romain(m.group(1)), m.group(1)))
        reste = ligne[m.end():].strip()
    if m := _RE_LETTRE.match(ligne):
        lettre, ponctuation = m.groups()
        trouves.append(Repere(f"{'a' if lettre.islower() else 'A'}{ponctuation}", ord(lettre.lower()) - 96, lettre))
        reste = ligne[m.end():].strip()
    return trouves, reste


def sans_etiquette(titre: str) -> str:
    """« Sous-critère 2 : Moyens humains » : « Moyens humains »."""
    m = _RE_MOT.match(fond(titre[:40]))
    return titre[m.end():].strip() or titre if m else titre


# « 2.1    10 points » : le repère d'un sous-critère et ses points, son titre vient à la ligne
_NOTE_SEULE = re.compile(r"\W*(?:total\W+|notee?\W+(?:sur\W+)?)?\d{1,3}(?:[.,]\d{1,2})?\s*(?:%|pts?\b|points?\b)(?:\s*(?:au )?maxi?(?:mum)?)?\W*$")


# ── Les places d'un cadre à remplir ───────────────────────────────────────────

_A_REMPLIR = r"(?:partie |zone |case |cadre )?a (?:completer|remplir|renseigner|preciser)\b"
# « [Cadre à remplir par l'entreprise) » : vu aussi fermé de travers
_PLACE = re.compile("|".join(rf"[{a}]\s*{_A_REMPLIR}[^{a}{b}]{{0,80}}[{b}]" for a, b in ((r"\[", r"\])"), (r"(", r")\]"), ("<", ">"), ("«", "»"))))
# Ce que Word écrit dans un champ encore vide : « Cliquez ou appuyez ici pour entrer du texte. »
_INVITE = r"(?:(?:cliquez|appuyez)\b[^\n]{0,60}?\btexte\b|click (?:or tap )?here to enter text\b)\.?"
_PLACE = re.compile(f"{_PLACE.pattern}|{_INVITE}")
_REPONSE = r"(?:votre |vos )?reponses?(?: (?:du |de l'|de la |des )?(?:candidat|soumissionnaire|entreprise|entrepreneur)s?)?\W*"
_PLACE_NUE = re.compile(rf"\W*(?:{_A_REMPLIR}.{{0,60}}|{_REPONSE})$")
_REPONSE_SEULE = re.compile(rf"\W*{_REPONSE}$")
_CONSIGNE = re.compile(
    r"(?:D[ée]cri(?:re|vez)|D[ée]fini(?:r|ssez)|Fourni(?:r|ssez)|Joi(?:ndre|gnez)|(?:Pr[ée]cis|Indiqu|Pr[ée]sent|List|Identifi|"
    r"D[ée]taill|Expliqu|Justifi|Expos|Mentionn|Renseign|Donn|D[ée]montr|Compl[ée]t|Argument|D[ée]velopp|Cit|Explicit|Illustr|Propos|[ÉE]num[ée]r)"
    r"e[rz])\s")
_CONSIGNE_COLLEE = re.compile(rf"(?<=[^\W\d_)»]) (?={_CONSIGNE.pattern})")


def est_une_note(texte: str) -> bool:
    """« 10 points », « TOTAL 25 POINTS », « 40 % » : rien d'autre."""
    return bool(_NOTE_SEULE.match(fond(texte[:60])))


def places_a_remplir(texte: str) -> list[tuple[int, int]]:
    """Où l'acheteur écrit « [À compléter par l'entreprise] », et où Word invite à entrer du texte : ces mots s'en vont quand la réponse arrive."""
    return [m.span() for m in _PLACE.finditer(fond(texte))]


def a_remplir(case: str) -> bool:
    """La case ne dit que cela, entre crochets ou non (« A COMPLETER PAR LE CANDIDAT », « Réponse du candidat : »)."""
    plie = fond(case).strip()
    return bool(_PLACE.fullmatch(plie) or _PLACE_NUE.match(plie))


def invite_a_ecrire(ligne: str) -> bool:
    """« Cliquez ou appuyez ici pour entrer du texte. », seule sur sa ligne."""
    return bool(re.fullmatch(_INVITE, fond(ligne).strip()))


def annonce_la_reponse(ligne: str) -> bool:
    """« Réponse du candidat : », seule sur sa ligne."""
    return bool(_REPONSE_SEULE.match(fond(ligne).strip()))


def est_une_consigne(texte: str) -> bool:
    """« Décrire les méthodes retenues… »"""
    return bool(_CONSIGNE.match(texte))


def titre_et_consigne(case: str) -> tuple[str, str]:
    """« Modes opératoires Décrire les méthodes retenues… » : une case de cadre où la consigne suit le titre, sans ponctuation."""
    m = _CONSIGNE_COLLEE.search(case, 0, 200)
    return (case[:m.start()].strip(), case[m.end():].strip()) if m else (case.strip(), "")


_MAX_NIVEAUX = 6


class Niveaux:
    """Les niveaux ouverts d'une liste : « 1. », sous lui « 1.1 », sous lui un tiret. ``placer`` dit à quelle profondeur va une
    ligne, ou None quand son repère ne suit rien (« 7. » après « 2. » : l'article suivant du règlement).

    ``trous`` : la liste peut sauter des numéros (un acheteur retire des rubriques de son modèle)."""

    def __init__(self, trous: bool = False) -> None:
        self.ouverts: list[Repere] = []
        self.trous = trous

    def placer(self, possibles: Iterable[Repere], essai: bool = False) -> int | None:
        for regle in (self._suite, self._sous_numero, self._premier, self._autre_ponctuation):
            for repere in possibles:
                if (i := regle(repere)) is not None:
                    if not essai:
                        genre = self.ouverts[i].genre if regle == self._autre_ponctuation else repere.genre
                        self.ouverts[i:] = [repere._replace(genre=genre)]
                    return i
        return None

    def _suite(self, repere: Repere) -> int | None:
        """La même liste continue, au plus profond."""
        for i in reversed(range(len(self.ouverts))):
            ouvert = self.ouverts[i]
            if ouvert.genre == repere.genre and (
                    repere.rang is None or ouvert.rang < repere.rang <= ouvert.rang + (4 if self.trous else 1)):
                return i
        return None

    def _sous_numero(self, repere: Repere) -> int | None:
        """« 2.1 » ouvre les sous-numéros de « 2 », sans titre « 2 » il va à côté de « 1.3 ». Dans un cadre, « 2.4 » peut être le premier ;
        ailleurs, « 6.2 - Visites sur site » après le point 6 d'une liste est l'article suivant du règlement."""
        if "." not in repere.ecrit:
            return None
        chemin = repere.ecrit.rpartition(".")[0]
        for i, ouvert in enumerate(self.ouverts):
            if ouvert.ecrit == chemin:
                return i + 1 if self.trous or repere.rang == 1 or i + 1 < len(self.ouverts) else None
        if not self.ouverts:
            return 0 if self.trous or repere.rang == 1 else None
        return 0 if self.trous and self.ouverts[0].ecrit.count(".") == repere.ecrit.count(".") else None

    def _premier(self, repere: Repere) -> int | None:
        ouvre = repere.rang in (None, 1) or self.trous and not self.ouverts        # un cadre peut commencer par sa rubrique 2
        return len(self.ouverts) if ouvre and "." not in repere.ecrit and len(self.ouverts) < _MAX_NIVEAUX else None

    def _autre_ponctuation(self, repere: Repere) -> int | None:
        """« 1 – », puis « 2. » : le même niveau, écrit autrement."""
        for i in reversed(range(len(self.ouverts))):
            ouvert = self.ouverts[i]
            if ouvert.ecrit.isdigit() and repere.ecrit.isdigit() and repere.rang == ouvert.rang + 1:
                return i
        return None


# ── Lignes ────────────────────────────────────────────────────────────────────

_BLANCS = re.compile(r"[\W_]+")
_PASSAGE_MIN = 12                    # en dessous, « Voir dans le dossier » ne cherche pas un passage (services/pdf_ancre.py)


class Ligne(NamedTuple):
    debut: int
    fin: int
    brut: str
    plie: str                        # la même, passée par ``fond``
    reperes: list[Repere]
    reste: str                       # sans son repère


class Texte:
    """Un texte, le même sans accents, ni capitales, ni les options laissées vides à côté d'une option cochée (mêmes positions), et ses lignes
    qui reviennent (en-tête, pied de page)."""

    def __init__(self, texte: str) -> None:
        self.brut, self.plie = texte, fond(retenues(texte))
        self._lues: dict[int, Ligne] = {}
        self._comptes: Counter[str] | None = None
        self._flux: str | None = None

    def unique(self, debut: int, fin: int) -> bool:
        """Ce passage n'est écrit qu'une fois dans le texte (lettres et chiffres seuls), et il est assez long pour être retrouvé."""
        if self._flux is None:
            self._flux = _BLANCS.sub("", self.plie)
        cherche = _BLANCS.sub("", self.plie[debut:fin])
        return len(cherche) >= _PASSAGE_MIN and self._flux.find(cherche, self._flux.find(cherche) + 1) < 0

    def _ligne(self, debut: int) -> Ligne:
        fin = self.brut.find("\n", debut)
        fin = len(self.brut) if fin < 0 else fin
        brut = self.brut[debut:fin].rstrip()
        return Ligne(debut, fin, brut, self.plie[debut:fin].rstrip(), *(reperes(brut) if brut else ([], "")))

    def lignes(self, debut: int, combien: int) -> list[Ligne]:
        """Les lignes à partir de cette position (la première peut être un bout de ligne). Chacune n'est analysée qu'une fois."""
        sortie: list[Ligne] = []
        while debut <= len(self.brut) and len(sortie) < combien:
            if debut not in self._lues:
                self._lues[debut] = self._ligne(debut)
            sortie.append(self._lues[debut])
            debut = sortie[-1].fin + 1
        return sortie

    def revient(self, ligne: Ligne) -> bool:
        """La ligne figure ailleurs, à ses chiffres près : « Commune de X – page 3 »."""
        if self._comptes is None:
            self._comptes = Counter(self._cle(x) for x in self.brut.split("\n") if len(x) < 200)
        return len(ligne.brut) < 200 and self._comptes[self._cle(ligne.brut)] > 1

    @staticmethod
    def _cle(ligne: str) -> str:
        return re.sub(r"\d+", "#", " ".join(ligne.split()))


# ── Phrases ───────────────────────────────────────────────────────────────────

FIN_DE_PHRASE = re.compile(r"[:;]|[.!?](?=\s|$)")
FIN_FORTE = re.compile(r"[.!?;](?=\s|$)")                       # « Mémoire technique : 20 pages » est une seule phrase
_ABREGE = re.compile(r"(?:\b(?:art|cf|ex|p|pp|al|m|mm|st|ste|ref|env|max|min|tel|no|num|inc|n)|n°)$")
_ARTICLE_DE_CODE = re.compile(r"\b[lrd]\.\s*\d{3}")                    # « L. 2141-1 », « R. 2143-6 », « D. 8222-5 »
_NUMERO_SEUL = re.compile(r"\s*\(?(?:\d{1,2}|[a-z]|[ivx]{1,5})$")


def abrege(t: Texte, point: int) -> bool:
    """Le point d'une abréviation : « 20 pages max. hors annexes », « l'article L. 2141-1 »."""
    return bool(_ABREGE.search(t.plie[max(0, point - 6):point]) or _ARTICLE_DE_CODE.match(t.plie, max(0, point - 1)))


def _numero(t: Texte, ligne: int, point: int) -> bool:
    """Le point du numéro qui ouvre la ligne : « 2. Un mémoire technique »."""
    return point - ligne < 12 and bool(_NUMERO_SEUL.match(t.plie[ligne:point]))


def debut_de_phrase(t: Texte, a: int, fins: re.Pattern[str] = FIN_DE_PHRASE) -> int:
    """Où commence la phrase qui contient la position ``a`` : après une ponctuation forte, une ligne vide, ou au début d'une
    ligne à puce."""
    plancher, fin = max(0, a - 500), a
    while True:
        debut = max(t.brut.rfind("\n", plancher, fin) + 1, plancher)
        for m in reversed(list(fins.finditer(t.brut, debut, fin))):
            if not abrege(t, m.start()) and not _numero(t, debut, m.start()):
                return m.end()
        ligne = t.brut[debut:a].partition("\n")[0]
        if debut == plancher or reperes(ligne)[0] or not t.brut[t.brut.rfind("\n", plancher, debut - 1) + 1:debut - 1].strip():
            return debut
        fin = debut - 1


def fin_de_phrase(t: Texte, b: int, longueur: int = 400) -> int:
    """Où elle finit, son signe compris : une ponctuation forte, une ligne vide, une ligne à puce, ou ``longueur`` caractères."""
    limite, debut = min(len(t.brut), b + longueur), b
    while True:
        fin = t.brut.find("\n", debut, limite)
        fin = limite if fin < 0 else fin
        for m in FIN_FORTE.finditer(t.brut, debut, fin):
            if not abrege(t, m.start()):
                return m.end()
        suivante = t.brut[fin + 1:fin + 200].partition("\n")[0]
        if fin == limite or not suivante.strip() or reperes(suivante)[0]:
            return fin
        debut = fin + 1


_LIAISON = re.compile(r"(?:\b(?:de|des|du|d'|la|le|les|l'|et|ou|a|au|aux|en|par|pour|sur|avec|dans|un|une|son|sa|ses|leur|leurs|que|qui|"
                      r"sous|vers|sans|selon|entre)|[-,(/])\s*$")
_NOUVELLE_PHRASE = re.compile(r"(?:le|la|les|l'|un|une|il|elle|ils|elles|ce|cet|cette|ces|en|pour|dans|tout|toute|tous|aucun|aucune|si|a|"
                              r"nb|nota|attention|chaque|seul|seuls|seules|conformement|sauf|sont|merci|on|afin)\b")
_ARTICLE = re.compile(r"\W*(?:\d{1,2}\W+)?(?:article|titre|annexe)\s+[\divx]")
_PAGE = re.compile(r"\bpage\s*\d|\b\d{1,3}\s*(?:/|sur)\s*\d{1,3}$|^\W*\d{1,3}\W*$")
_SOMMAIRE = re.compile(r"(?:\.{4}|…{2}|_{4}|(?:\. ){4})\s*\d{0,3}$")
_FIN_NOTEE = re.compile(r"\d\s*(?:%|pts?\.?|points?)\s*\)?$")
MAX_TITRE = 600


def suit(avant: str, ligne: str, pleine: bool, souple: bool = True) -> bool:
    """``ligne`` est la fin de la phrase commencée par ``avant`` (une ligne pliée), et non un nouveau paragraphe. ``pleine`` :
    ``avant`` va jusqu'au bord de la page. ``souple`` : une minuscule suffit."""
    fin = fond(avant[-40:]).rstrip()
    if _ARTICLE_DE_CODE.search(f"{fin[-3:]} {ligne[:3]}"):       # « … l'article L.⏎243-15 du code »
        return True
    if fin.endswith((";", ".", ":", "!", "?")) or _FIN_NOTEE.search(fin):
        return False
    if _LIAISON.search(fin):
        return True
    if not ligne[0].isupper():
        return souple or pleine
    return pleine and len(avant) >= 60 and not ligne.endswith(":") and not _NOUVELLE_PHRASE.match(fond(ligne[:40]))


def titre_d_article(ligne: Ligne) -> bool:
    return bool(_ARTICLE.match(ligne.plie[:60]))


def pied_de_page(ligne: Ligne) -> bool:
    return len(ligne.brut) < 200 and bool(_PAGE.search(ligne.plie))


def ligne_de_sommaire(ligne: Ligne) -> bool:
    """« 5. Mémoire technique ............ 7 »"""
    return bool(_SOMMAIRE.search(ligne.brut[-12:]))


def en_capitales(titre: str) -> bool:
    lettres = [c for c in titre if c.isalpha()]
    return len(lettres) >= 5 and sum(c.isupper() for c in lettres) >= 0.8 * len(lettres)


# ── La liste ──────────────────────────────────────────────────────────────────

@dataclass
class Rubrique:
    """Un élément de liste : son niveau (0 : le premier), son numéro écrit en entier (« 1.2 », « II.B », vide pour une puce), son
    titre et les lignes écrites dessous."""
    niveau: int
    numero: str
    titre: str
    debut: int
    fin: int
    fin_titre: int = 0
    texte: list[str] = field(default_factory=list)
    case: bool = False                      # une rangée du cadre de l'acheteur, dont l'autre colonne attend la réponse


def _apres_la_page(t: Texte, lignes: list[Ligne], i: int, niveaux: Niveaux) -> int | None:
    """Où la même liste reprend après un saut de page : entre les deux, seulement un pied de page et un en-tête."""
    inconnues = 0
    for j in range(i, min(i + 9, len(lignes))):
        ligne = lignes[j]
        if not ligne.brut:
            continue
        connue = t.revient(ligne)
        if ligne.reperes and ligne.reste and not connue and niveaux.placer(ligne.reperes, essai=True) is not None:
            return j
        if titre_d_article(ligne) or ligne.brut.endswith((":", ".", ";")):
            return None
        if not (connue or pied_de_page(ligne)):
            inconnues += 1
            if inconnues > 2 or len(ligne.brut) > 100:
                return None
    return None


# « Les fiches techniques des produits proposés   Non » : une pièce du tableau « Libellés | Signature », pas la suite du point d'au-dessus.
_RANGEE_SIGNEE = re.compile(r"[\w)»]\s+(?:Oui|Non)\s*$")


def _reprend(parent: Iterable[Repere], possibles: Iterable[Repere]) -> bool:
    """La ligne continue la liste dont l'annonce fait partie : même puce, ou numéro suivant."""
    return any(p.genre == r.genre and (r.rang is None or r.rang == p.rang + 1) for p in parent for r in possibles)


def lire_liste(t: Texte, lignes: list[Ligne], parent: Iterable[Repere] = (), largeur: int = 0,
               cadre: bool = False) -> list[Rubrique]:
    """Les éléments de la liste qui commence à la première de ces lignes, sous-éléments compris ; vide si elle n'a pas de repère.

    ``parent`` : le repère de la ligne qui annonce la liste (« 2. Mémoire technique : » ; « 3. » n'en fait pas partie).
    ``largeur`` : celle des lignes qui précèdent, pour reconnaître une ligne pliée.
    ``cadre`` : tout le texte est la liste, rien ne la termine, et ce qui suit un titre est la consigne de sa rubrique."""
    niveaux = Niveaux(trous=cadre)
    rubriques: list[Rubrique] = []
    numeros: list[str] = []                                    # celui de chaque niveau ouvert
    largeur = max(largeur, *(len(x.brut) for x in lignes[:60])) if lignes else 0
    avant, coupure, dessous, i = "", False, 0, 0               # dessous : combien de lignes sous le dernier titre
    while i < len(lignes):
        ligne = lignes[i]
        i += 1
        if not ligne.brut:
            coupure = True
            continue
        if ligne_de_sommaire(ligne):
            if cadre:
                continue
            break
        article = titre_d_article(ligne)
        profondeur = None
        if ligne.reperes and (cadre or not article):
            if niveaux.ouverts and niveaux.ouverts[0].genre != ligne.reperes[0].genre and _reprend(parent, ligne.reperes):
                break                                          # la liste d'où vient l'annonce reprend
            profondeur = niveaux.placer(ligne.reperes)
        if profondeur == 0 and not cadre and rubriques and en_capitales(ligne.reste) and not en_capitales(rubriques[0].titre):
            break                                              # « 5. JUGEMENT DES OFFRES » après « 4. Planning »
        if profondeur == 0 and rubriques and rubriques[0].titre[:1].islower() and ligne.reste[:1].isupper() and _reprend(parent, ligne.reperes):
            break                                              # « - Les fiches techniques » après « - la méthodologie ; - le planning »
        if profondeur is not None:
            ecrit = niveaux.ouverts[profondeur].ecrit
            del numeros[profondeur:]
            numeros.append(f"{numeros[-1]}.{ecrit}" if ecrit and "." not in ecrit and numeros and numeros[-1] else ecrit)
            titre = "" if cadre and est_une_note(ligne.reste) else ligne.reste
            rubriques.append(Rubrique(profondeur, numeros[-1], titre, ligne.debut, ligne.fin, ligne.fin))
            avant, coupure, dessous = ligne.brut, False, 0
            continue
        if not rubriques:
            if cadre:
                continue
            suite = _apres_la_page(t, lignes, i - 1, niveaux) if pied_de_page(ligne) or t.revient(ligne) else None
            if suite is None:
                break
            i = suite                                          # l'annonce est la dernière ligne de sa page
            continue
        derniere = rubriques[-1]
        if not derniere.titre:                                 # le repère était seul sur sa ligne
            derniere.titre, derniere.fin, derniere.fin_titre = ligne.brut.strip(), ligne.fin, ligne.fin
            avant, coupure = ligne.brut, False
            continue
        if not cadre and (ligne.reperes or _RANGEE_SIGNEE.search(ligne.brut)):
            break                                              # le titre suivant du règlement, ou la pièce suivante de son tableau
        rangee = "\t" in ligne.brut and "\t" not in avant       # le tableau sous le titre, pas sa suite
        if (not dessous and not coupure and not article and not rangee and len(derniere.titre) < MAX_TITRE
                and suit(avant, ligne.brut.strip(), len(avant) >= 0.8 * largeur, souple=not cadre)):
            derniere.titre, avant = f"{derniere.titre} {ligne.brut.strip()}", ligne.brut
            derniere.fin = derniere.fin_titre = ligne.fin
            continue
        numerotee = niveaux.ouverts[0].rang is not None
        if not cadre and (article or coupure or pied_de_page(ligne) or not numerotee and t.revient(ligne)):
            suite = None if article else _apres_la_page(t, lignes, i - 1, niveaux)
            if suite is None:
                break
            i, coupure = suite, False
            continue
        if not cadre and (dessous >= 25 or not (numerotee or derniere.titre.endswith(":"))):
            break
        derniere.texte.append(ligne.brut.strip())
        derniere.fin, dessous, coupure = ligne.fin, dessous + 1, False
    return rubriques
