"""Où un mémoire parle-t-il de ceci ? Rapprochement de mots, sans IA, entre une demande du dossier et les passages du mémoire.

Sert à la relecture (sous-critères, exigences du règlement). Il dit qu'un passage ABORDE le sujet, jamais qu'il y répond : le lecteur juge.

Les mots gardés sont ceux qui disent le sujet : mêmes racines que ``memoire_criteres`` (accents, casse, pluriels), sans les mots de consigne
(« le candidat précisera les modalités… ») ni ceux de tout chantier (« exécution », « opération »). Des mots de même sens se valent
(« nuisances sonores » et « bruit »). Chaque mot pèse selon sa rareté dans ce mémoire : un mot qu'il n'écrit nulle part (« ventilation »
dans un mémoire de maçonnerie) pèse le plus, un mot de chaque page presque rien.

Un passage aborde la demande quand il porte, avec le titre et l'intertitre sous lesquels il se trouve, au moins ``PART_D_UN_PASSAGE`` du
poids de ses mots ; à défaut, quand les paragraphes d'un même intertitre en portent ensemble ``PART_D_UN_BLOC``. Une section entière ne
compte pas : trois pages de méthodologie contiennent la moitié de n'importe quelle phrase. Ce qui reste « [À COMPLÉTER] » n'aborde rien.
"""
from __future__ import annotations

import math
import re
from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass
from typing import Any, Iterable

from services.docx_exporter import _A_COMPLETER_RE
from services.memoire_criteres import _COURANTES, _racines
from services.structure_memoire import A_REGENERER, chapitres_du_memoire, texte_de

# Part du poids des mots de la demande que portent : le titre et l'intertitre ; un paragraphe sous les siens ; les paragraphes d'un intertitre.
ABORDE = (0.6, 0.6, 0.75)
S_EN_APPROCHE = (0.3, 0.4, 0.5)
_LIGNES_D_UN_BLOC = 15

# Verbes et noms de consigne, mots de tout marché : ils disent quoi faire, pas de quoi le mémoire parle.
_CONSIGNE = _racines(
    "candidat candidats soumissionnaire titulaire preciser precisera precise indiquer indiquera indication detailler detaillera decrire "
    "decrira description presenter presentera presentation fournir fournira fourni justifier justifiera justification justificatif "
    "justificative expliquer expliquera explicatif developper developpera exposer exposera mentionner mentionnera comprendre comprendra "
    "notamment modalite modalites memoire note cadre reponse repondre doit devra devront sera seront ensemble element "
    "elements dispositions disposition chaque toute tous permettant permettre envisagees envisages prevues prevus pts point points "
    "rediger redige redigera etablir etablie etablira produire remettre remise transmettre joindre utiliser exclusivement traiter assurer "
    "garantir limiter adopter prendre compte mener bien mission executer execution realiser realisation effectuer operation marche contrat "
    "consultation affecter affectes affectees mobiliser mobilises mettre principale principales sommaire facon maniere different "
    "differentes differents divers autre autres titre objet projet sein niveau type nature cas lieu lieux etat mode notation noter "
    "bareme sur sous egalement etc description descriptif lot lots bonne bon mises initial initiale initiales vis envers compte rendu "
    "candidature acheteur maitre ouvrage effectue maintenir forme deroulement gestion suite prealable pendant apres lie liee lies concernant "
    "correspondant cours liste fin vise visee action effet oeuvre etablissement traitement participation petit grand aussi ainsi compris "
    "comporter comportant contenir contenant attendre attendu attendue relatif relative demande demander nombre ajouter "
    "montrer montrera montrant demontrer demontrera demontrant coherent coherente coherence pertinent pertinente pertinence adequation appropriation "
    "valeur critere criteres noter notee notees juger jugee jugees apprecier appreciee"
)

# De même sens sur un chantier. Une racine peut être dans plusieurs groupes.
_MEMES = [_racines(groupe) for groupe in (
    "planning calendrier echeancier gantt programme", "operatoire methodologie methode procede", "phase phasage etape", "delai duree", "dechet gravat", "bruit sonore acoustique",
    "riverain voisin voisinage usager occupant", "hygiene sanitaire", "humain personnel effectif equipe ouvrier compagnon",
    "materiel engin outillage", "reference similaire", "fournisseur fourniture approvisionnement", "livraison approvisionnement",
    "controle autocontrole", "securite prevention", "qualification certification", "nuisance gene",
    "environnement ecologique durable", "intemperie meteo climatique", "coactivite coordination interface", "acces circulation",
)]
_VALANT: dict[str, frozenset[str]] = {}
for _groupe in _MEMES:
    for _r in _groupe:
        _VALANT[_r] = _VALANT.get(_r, frozenset()) | _groupe

# Ce qui suit une racine de quatre lettres dans un mot de la même famille : « étai(ement) », « coul(age) », pas « plan(cher) ».
_SUITE_DE_FAMILLE = re.compile(r"(?:age?|em(?:e|en)?|at[ei]?|er|ee|ur|ure|eur|i|ie|ion)$")
_INTERTITRE = re.compile(r"^\s*(?:#{1,6}\s|\*\*[^*]{3,120}\*\*\s*:?\s*$)")


@dataclass(frozen=True)
class Section:
    ancre: str       # « preambule » ou « sec-<clé> » (ancres de StepMemoire.tsx)
    titre: str
    texte: str
    chapitre: str = ""


def noms_des_sections(contenu: Any) -> dict[str, str]:
    """Le nom de chaque section de ce mémoire, rédigée ou non, par ancre."""
    return {"preambule": "Préambule"} | {f"sec-{s.cle}": s.lisible for chapitre in chapitres_du_memoire(contenu) for s in chapitre.sections}


def sections_du_memoire(contenu: dict[str, Any]) -> list[Section]:
    """Préambule puis les sections rédigées, dans l'ordre du document (mêmes sections que l'export)."""
    sections: list[Section] = []
    pre = contenu.get("preambule")
    if isinstance(pre, str) and pre.strip():
        sections.append(Section("preambule", "Préambule", pre))
    for chapitre in chapitres_du_memoire(contenu):
        titre = "" if chapitre.habituel else chapitre.titre       # « Présentation générale » ne dit le sujet d'aucune section
        sections += [Section(f"sec-{s.cle}", s.lisible, texte, titre) for s in chapitre.sections if (texte := texte_de(contenu, s))]
    return sections


# « Une note méthodologique », « un mémoire justificatif » : le nom du document demandé, pas son sujet.
_LE_DOCUMENT = re.compile(r"\b(?:m[ée]moire|note|notice)\s+(?:technique|m[ée]thodologique|justificati(?:f|ve)|explicati(?:f|ve))s?", re.I)
# « (30 % de la valeur technique) », « (sous-critère 2, 15 points) », « support du jugement de la valeur technique » : ce que vaut la demande.
_CE_QU_ELLE_VAUT = re.compile(
    r"\([^()]{0,80}\d\s?(?:%|points?\b|pts\b)[^()]{0,80}\)|\b(?:support|base)\s+d[ue]\s+jugement\b[^.;:]*|\bsur\s+la\s+base\s+(?:duquel|de\s+laquelle)\b[^.;:]*",
    re.I)


def mots_du_sujet(texte: str) -> frozenset[str]:
    """Les racines qui disent de quoi parle une demande ; vide quand elle ne dit rien de précis."""
    return frozenset(r for r in _racines(_LE_DOCUMENT.sub(" ", _CE_QU_ELLE_VAUT.sub(" ", texte))) if r not in _COURANTES and r not in _CONSIGNE)


def de_meme_famille(a: str, b: str) -> bool:
    """Deux racines d'un même mot : « evacu(és) » et « evacuat(ion) »."""
    if a == b:
        return True
    court, long_ = (a, b) if len(a) <= len(b) else (b, a)
    if not long_.startswith(court):
        return False
    if len(court) >= 5:
        return True
    return (len(court) == 4 and bool(_SUITE_DE_FAMILLE.match(long_[4:]))) or (len(court) == 3 and len(long_) == 4)


@dataclass(frozen=True)
class Passage:
    ancre: str
    section: str
    rang: int                       # rang du paragraphe dans sa section (lignes non vides)
    texte: str
    bloc: int                       # les paragraphes d'un même intertitre


class Memoire:
    """Les passages d'un mémoire, lus une fois pour toutes les demandes. ``postings`` : racine → passages qui la portent ; les racines de la
    même famille s'y trouvent par recherche dans le vocabulaire trié, jamais en relisant chaque passage."""

    def __init__(self, contenu: Any):
        self.passages: list[Passage] = []
        self.noms: dict[str, str] = {}
        self._attendus: list[tuple[str, frozenset[str]]] = []       # ce qu'un « [À COMPLÉTER : …] » attend, et dans quelle section
        propres: list[frozenset[str]] = []
        contextes: list[frozenset[str]] = []
        bloc = -1
        for s in sections_du_memoire(contenu if isinstance(contenu, dict) else {}):
            self.noms[s.ancre] = s.titre
            titre = _racines(s.chapitre, s.titre.split(" · ")[-1]) if s.ancre != "preambule" else frozenset()
            intertitre, rang, dans_le_bloc, bloc = frozenset(), 0, 0, bloc + 1
            for ligne in s.texte.split("\n"):
                if not ligne.strip():
                    continue
                self._attendus += [(s.ancre, frozenset(_racines(m.group()))) for m in _A_COMPLETER_RE.finditer(ligne)]
                racines = frozenset() if ligne.lstrip().startswith(A_REGENERER) else frozenset(_racines(_A_COMPLETER_RE.sub(" ", ligne)))
                if _INTERTITRE.match(ligne):
                    intertitre, dans_le_bloc, bloc = racines, 0, bloc + 1
                elif dans_le_bloc == _LIGNES_D_UN_BLOC:
                    dans_le_bloc, bloc = 0, bloc + 1
                dans_le_bloc += 1
                self.passages.append(Passage(s.ancre, s.titre, rang, ligne.strip(), bloc))
                propres.append(racines)
                contextes.append(titre | intertitre)
                rang += 1
        self._propres = self._index(propres)
        self._contextes = self._index(contextes)
        self._vocabulaire = sorted(self._propres.keys() | self._contextes.keys())
        self._cache: dict[str, tuple[frozenset[int], frozenset[int]]] = {}

    @staticmethod
    def _index(par_passage: list[frozenset[str]]) -> dict[str, set[int]]:
        index: dict[str, set[int]] = {}
        for i, racines in enumerate(par_passage):
            for r in racines:
                index.setdefault(r, set()).add(i)
        return index

    def _de_la_famille(self, racine: str) -> set[str]:
        voc, sortie = self._vocabulaire, set()
        j = bisect_left(voc, racine)
        while j < len(voc) and voc[j].startswith(racine):
            if de_meme_famille(racine, voc[j]):
                sortie.add(voc[j])
            j += 1
        sortie.update(court for k in range(3, len(racine)) if (court := racine[:k]) in self._propres.keys() | self._contextes.keys()
                      and de_meme_famille(court, racine))
        return sortie

    def _porteurs(self, racine: str) -> tuple[frozenset[int], frozenset[int]]:
        """(passages qui écrivent ce mot ou un mot de même sens, passages qui le portent par leur titre ou leur intertitre)."""
        if racine not in self._cache:
            famille = {t for r in _VALANT.get(racine, {racine}) for t in self._de_la_famille(r)}
            self._cache[racine] = (frozenset(i for t in famille for i in self._propres.get(t, ())),
                                   frozenset(i for t in famille for i in self._contextes.get(t, ())))
        return self._cache[racine]

    def cherche(self, sujet: Iterable[str]) -> tuple[Passage | None, bool, str | None]:
        """(passage, vrai) quand il aborde ce sujet ; (passage, faux) quand il s'en approche seulement ; sinon None et l'ancre de la section
        qui l'attend (« [À COMPLÉTER : norme d'émission de chaque engin] ») ou, à défaut, qui en écrit le plus de mots, s'il y en a une."""
        porteurs = {r: self._porteurs(r) for r in sujet}
        n = len(self.passages)
        poids = {r: 1 + math.log(1 + n / (1 + len(propres))) for r, (propres, _) in porteurs.items()}
        total = sum(poids.values())
        if not n or not total:
            return None, False, None
        seuls, titres, avec = Counter(), Counter(), Counter()
        blocs: dict[int, set[str]] = {}
        sections: dict[str, set[str]] = {}
        for r, (propres, contexte) in porteurs.items():
            for i in propres:
                seuls[i] += poids[r]
                sections.setdefault(self.passages[i].ancre, set()).add(r)
            for i in contexte:
                titres[i] += poids[r]
            for i in propres | contexte:
                avec[i] += poids[r]
                blocs.setdefault(self.passages[i].bloc, set()).add(r)
        du_bloc = {b: sum(poids[r] for r in racines) for b, racines in blocs.items()}

        def meilleur(ici: list[int], revient: int, part_du_titre: float, part: float, part_du_bloc: float) -> Passage | None:
            """Un titre qui dit le sujet mène à son premier paragraphe ; sinon le paragraphe qui en porte le plus."""
            sous_le_titre = [i for i in ici if titres[i] >= part_du_titre * total]
            if sous_le_titre:
                return self.passages[max(sous_le_titre, key=lambda i: (round(titres[i], 6), -i))]
            if len(porteurs) == 1:                    # un seul mot (« délai ») : la section doit y revenir
                ici = [i for i in ici if sum(1 for j in seuls if self.passages[j].ancre == self.passages[i].ancre) >= revient]
            bons = [i for i in ici if avec[i] >= part * total] or [i for i in ici if du_bloc[self.passages[i].bloc] >= part_du_bloc * total]
            return self.passages[max(bons, key=lambda i: (round(avec[i], 6), round(seuls[i], 6), -i))] if bons else None

        # Le préambule résume tout le mémoire : il ne sert qu'à défaut d'une partie qui aborde le sujet.
        ailleurs = [i for i in avec if self.passages[i].ancre != "preambule"]
        preambule = [i for i in avec if self.passages[i].ancre == "preambule"]
        for aborde, revient, parts in ((True, 2, ABORDE), (False, 1, S_EN_APPROCHE)):
            for ici in (ailleurs, preambule):
                if trouve := meilleur(ici, revient, *parts):
                    return trouve, aborde, None
        for ancre, attendu in self._attendus:
            if sum(p for r, p in poids.items() if any(de_meme_famille(v, a) for v in _VALANT.get(r, {r}) for a in attendu)) >= ABORDE[1] * total:
                return None, False, ancre
        rangs = {ancre: -rang for rang, ancre in enumerate(self.noms)}
        return None, False, max(sections, key=lambda a: (round(sum(poids[r] for r in sections[a]), 6), rangs[a]), default=None)
