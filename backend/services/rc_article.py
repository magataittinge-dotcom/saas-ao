"""Où et comment se lit un passage cité du RC (bloc 9, tranche 4) — lecture déterministe : son article, sa phrase entière, et la
signature qu'une colonne du règlement, ou la phrase qui annonce ses pièces, lui demande.

La signature (ou la phase, la condition) d'une pièce est lue dans un extrait du
règlement de la consultation (source_in_rc). Pour que l'utilisateur retrouve le
passage, l'écran cite l'article : le dernier intitulé d'article qui précède
l'extrait dans le texte du document. Rien n'est deviné : si aucun intitulé ne
précède l'extrait, ou si l'extrait est introuvable, la réponse est None et
l'écran ne cite que le document et la page.

Intitulés reconnus (une ligne, 120 caractères au plus) :
  • « Article 5 — … », « ARTICLE 5.2 : … », « Art. 5.2 … » ;
  • « 5.2 Présentation des candidatures », « 8-5.3 – Sécurité des travailleurs » (numéro à points ou à tirets, sans
    ponctuation finale) ;
  • « 6 - Présentation des candidatures », quand le sommaire annonce le même titre ;
  • « Présentation des candidatures », quand le sommaire l'annonce au n° 6 : Word et LibreOffice numérotent d'eux-mêmes, leur texte n'en
    garde rien.
Un simple élément de liste (« 1. Un extrait Kbis ») n'est pas un article, un critère numéroté « 2.3 » au milieu de l'article 8 non
plus : les numéros d'un document montent.
"""
import re
import unicodedata
from bisect import bisect_left, bisect_right
from collections.abc import Callable
from itertools import takewhile
from typing import Optional

from services.listes_texte import FIN_FORTE, Texte, debut_de_phrase, fin_de_phrase, fond, suit
from services.signature_demandee import demandes_du_pli, extrait_exige_signature
from services.texte_libre import abreger

_ARTICLE = re.compile(r"^(?:article|art\.?)\s+(\d+(?:[.\-]\d+)*)\b\s*[-–—:.)]*\s*(.*)$", re.IGNORECASE)
# « 11.2Eléments constitutifs de l'offre » : l'espace de certains PDF se perd à la lecture
_NUMERO_COMPOSE = re.compile(r"^(\d{1,2}(?:[.\-]\d{1,2}){1,3})(?:\s*[-–—:.)]\s*|\s+|(?=[A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ]{2}))([A-ZÀ-ÖØ-Þ][^\n]*)$")
_AU_SOMMAIRE = re.compile(r"(?:\s*(?:\.{3,}|…|_{3,})[\s.…_]*(?:\d{1,3})?|\s+\d{1,3})$")       # au bout d'une ligne du sommaire ; la page peut manquer
_NUMERO_SEUL = re.compile(r"^(\d{1,2})\s*[-–—:.)]\s*([A-ZÀ-ÖØ-Þ][^\n]*)$")
_RENVOI = re.compile(r"(?:\t|\.{3,}|…|_{3,})[\s.…_]*\d{1,3}\s*$")     # le bout d'une ligne de sommaire, sans confusion possible
_SOMMAIRE_MIN = 4        # lignes ; en dessous, un tableau qui finit par des nombres
_LONGUEUR_MAX = 120
_SONDE = 90   # caractères de l'extrait cherchés dans le texte
_AUTOUR = 200   # et ceux qui l'entourent, comparés à la citation affichée
# Le tableau des pièces d'un règlement : « Libellés | Signature », puis une ligne par pièce, qui finit par « Oui » ou « Non ».
_COLONNE_SIGNATURE = re.compile(r"(?:libelles?|pieces?|documents?|designations?|intitules?|formulaires?)\b.{0,60}\bsign(?:atures?|es?)"
                                r"(?: (?:obligatoire|requise|exigee|demandee))?(?: ?\(?oui ?/ ?non\)?)?")
_REPONSE = re.compile(r"(?:^|(?<=\s))(?<!\bou )(oui|non)$")      # « qu'ils soient ou non⏎intégrés » n'en est pas une
_LIGNES_DU_TABLEAU, _LIGNES_D_UNE_PIECE = 80, 8
# « Un dossier complet comprenant les pièces énumérées aux articles 5.1 et 5.2, datées et signées », « les pièces suivantes, signées : ».
_SIGNEES = re.compile(r"\b(?:pieces|documents|formulaires|imprimes)\b(?:[^.;:]|(?<=\d)\.(?=\d)){0,200}?\bsigne?es\b")
_ARTICLES_CITES = re.compile(r"\b(?:articles?|paragraphes?|points?|rubriques?)\s+(\d[\d.]*(?:\s*(?:,|et|a)\s*\d[\d.]*)*)")
_LISTE_ANNONCEE = re.compile(r"\bsuivante?s\b|\bci-(?:dessous|apres)\b|:$")
# Le même règlement dit ailleurs qu'elle ne l'est pas au dépôt : les deux se contredisent, rien n'est demandé.
_NON_EXIGEE = re.compile(r"\bsign(?:es?|ees?|atures?)\b[^.;:]{0,80}?\b(?:n'est|ne sont|ne sera|n'a|pas|non)\b[^.;:]{0,30}?"
                         r"\b(?:exigee?s?|obligatoires?|requise?s?|demandee?s?|necessaires?|imposee?s?|etre)\b"
                         # « L'absence de la signature électronique n'entraînera pas l'élimination du candidat, invité à signer en cas d'attribution »
                         r"|\b(?:absence|defaut|invalidite)\b[^.;:]{0,60}?\bsignature\b[^.;:]{0,40}?\bn'entrain\w+\s+pas\b")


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


def _numero(intitule: Optional[str]) -> str:
    """« 5.2 » pour « Article 5.2 — Présentation des candidatures »."""
    m = re.match(r"Article (\d+(?:[.\-]\d+)*)", intitule or "")
    return m[1].replace("-", ".") if m else ""


def _du_sommaire(lignes: list[str]) -> dict[int, tuple[str, str]]:
    """Les lignes du sommaire : {rang: (l'intitulé de l'article, son titre plié)}."""
    lues, nus = {}, {}
    for k, ligne in enumerate(lignes):
        if len(ligne) > 3 * _LONGUEUR_MAX or not (renvoi := _RENVOI.search(ligne)):
            continue
        seul = _blancs(ligne[:renvoi.start()])
        if intitule := _intitule(seul) or (m := _NUMERO_SEUL.match(seul)) and f"Article {m[1]} — {m[2].rstrip(' :')}":
            if titre := intitule.partition(" — ")[2]:
                lues[k] = intitule, _plie(titre)
        elif re.match(r"[^\W\d_]{2}", seul):
            nus[k] = seul.rstrip(" :")
    return {**lues, **_comptes(lues, nus)}


def _comptes(lues: dict[int, tuple[str, str]], nus: dict[int, str]) -> dict[int, tuple[str, str]]:
    """Word numérote seul les titres du premier rang, et le PDF perd ce numéro (« CONTENU DES OFFRES…… 10 », puis « 11.1 Dispositions générales ») :
    il se compte, quand chaque article numéroté du sommaire tombe sous le compte."""
    comptes, rang = {}, 0
    for k in sorted({*lues, *nus}):
        if k in nus:
            rang += 1
            comptes[k] = f"Article {rang} — {nus[k]}", _plie(nus[k])
        elif int(_numero(lues[k][0]).split(".")[0]) != rang:
            return {}
    return comptes if len(lues) >= _SOMMAIRE_MIN else {}


def _sans_numero(lignes: list[str], sommaire: dict[int, tuple[str, str]], numerotes: dict[int, str]) -> dict[int, str]:
    """Les articles dont le corps du document n'écrit que le titre. Un titre qui revient (« Copie de sauvegarde », au milieu d'une adresse) ne
    compte pas : les articles se suivent dans l'ordre du sommaire, et la plus longue suite l'emporte."""
    corps = max(sommaire) + 1
    ecrits = {_numero(intitule) for k, intitule in numerotes.items() if k >= corps}
    rangs: dict[str, list[int]] = {}
    annonces = [(intitule, titre) for intitule, titre in sommaire.values() if _numero(intitule) not in ecrits]
    for rang, (_, titre) in enumerate(annonces):
        rangs.setdefault(titre, []).append(rang)
    bouts: list[int] = []                                   # le plus petit dernier rang d'une suite de chaque longueur
    suites: list[tuple[int, int, Optional[int]]] = []       # (ligne, rang, maillon d'avant)
    ou: list[int] = []
    for k in range(corps, len(lignes)):
        if k in numerotes or not lignes[k].strip() or len(lignes[k]) > 2 * _LONGUEUR_MAX:
            continue
        for rang in reversed(rangs.get(_plie(lignes[k].strip().rstrip(" :.")), ())):
            place = bisect_left(bouts, rang)
            suites.append((k, rang, ou[place - 1] if place else None))
            bouts[place:place + 1], ou[place:place + 1] = [rang], [len(suites) - 1]
    lus, maillon = {}, ou[-1] if ou else None
    while maillon is not None:
        k, rang, maillon = suites[maillon]
        numero, _, titre = annonces[rang][0].partition(" — ")
        lus[k] = f"{numero} — {_blancs(lignes[k]).rstrip(' :.') if titre.isupper() else titre}"        # en capitales au sommaire : celui du corps
    return lus


def _articles(lignes: list[str]) -> dict[int, Optional[str]]:
    """L'intitulé que porte chaque ligne qui ouvre un article ; None où le sommaire finit : son dernier article n'est pas celui de la suite."""
    sommaire = _du_sommaire(lignes)
    lus = _numerotes(lignes)
    if len(sommaire) >= _SOMMAIRE_MIN:
        lus = {max(sommaire) + 1: None, **lus, **_sans_numero(lignes, sommaire, lus)}
    return lus


def _numerotes(lignes: list[str]) -> dict[int, str]:
    """Ceux dont la ligne porte le numéro."""
    lus: dict[int, str] = {}
    titres: dict[str, str] = {}             # par numéro, dans la suite en cours : une annexe qui repart à 1 en ouvre une autre
    annonces: set[str] = set()
    avant: list[int] = []
    dernier: list[int] = []                 # et celui d'avant : « 11.11 », lu pour « 11.1.1 », ne cache pas le 11.1.2
    quittee: Optional[tuple] = None         # la suite que laisse un « 1.1 » sans le mot « article »
    for k, ligne in enumerate(lignes):
        intitule = _intitule(ligne)
        if intitule is None:
            seul = _blancs(ligne)
            titre = _AU_SOMMAIRE.sub("", seul)
            if (m := _NUMERO_SEUL.match(seul)) and len(titre) <= _LONGUEUR_MAX:
                if titre != seul:
                    annonces.add(_plie(titre))
                elif _plie(seul) in annonces:
                    lus[k] = _intitule(m[2]) or f"Article {m[1]} — {m[2].rstrip(' :')}"
                    avant, dernier = dernier, [int(m[1])]
            continue
        numero, titre = _numero(intitule), _plie(_AU_SOMMAIRE.sub("", intitule).partition(" — ")[2])
        connu, rang = titres.get(numero), [int(n) for n in numero.split(".")]
        redit = connu is not None and (titre.startswith(connu) or connu.startswith(titre))
        if quittee and not redit and rang > quittee[3] and rang[0] - quittee[3][0] in (0, 1) and rang[0] - dernier[0] not in (0, 1):
            debut, titres, avant, dernier = quittee         # l'article 6 suit le 5.2 : « 1.1 Méthodologie », « 1.2 Moyens »… étaient ses sous-critères
            lus, quittee = {n: dit for n, dit in lus.items() if n < debut}, None
        if not redit and not (rang > dernier or avant < rang < dernier):
            if numero not in ("1", "1.1"):
                continue
            quittee = None if _ARTICLE.match(_blancs(ligne)) or not dernier else (k, titres, avant, dernier)
            titres = {}
        titres.setdefault(numero, titre)
        lus[k], avant, dernier = intitule, dernier, rang
    return lus


def _dans(article: str, parent: str) -> bool:
    return bool(parent) and (article == parent or article.startswith(parent + "."))


def sans_articles(texte: str, ecarter: Callable[[str], bool]) -> str:
    """Le texte sans les articles dont le titre est à ``ecarter``, ni leurs sous-articles."""
    lignes, gardes, retire = texte.split("\n"), [], ""
    articles = _articles(lignes)
    for k, ligne in enumerate(lignes):
        if k in articles:
            numero = _numero(articles[k])
            if not _dans(numero, retire):
                retire = numero if ecarter((articles[k] or "").partition(" — ")[2]) else ""
        if not retire:
            gardes.append(ligne)
    return "\n".join(gardes)


def _sans_coupes(passage: str) -> str:
    """D'un seul tenant, sans la puce qui l'ouvre ni la virgule qui la suit : « les sous-⏎traitants », « - une assurance ; »."""
    return re.sub(r"^[^\w«([]+", "", " ".join(re.sub(r"(?<=\w)-\n\s*(?=[a-zà-ÿ])", "-", passage).split())).rstrip(" ;,")


def phrase_entiere(texte: Texte, debut: int, fin: int) -> tuple[str, int]:
    """(la phrase qui porte ce passage, sans l'intitulé d'article écrit au-dessus d'elle, où elle finit)."""
    fin, depart = fin_de_phrase(texte, fin), debut_de_phrase(texte, debut, FIN_FORTE)
    lignes, la_sienne = texte.brut[depart:fin].split("\n"), texte.brut.count("\n", depart, debut)      # un titre écrit plus bas n'est pas le sien
    dernier_titre = max((i for i, ligne in enumerate(lignes[:-1]) if i <= la_sienne and _intitule(ligne)), default=-1)
    return _sans_coupes("\n".join(lignes[dernier_titre + 1:])), fin


class LecteurRc:
    """Un document lu une fois (texte plié ligne à ligne), interrogé pour chaque extrait."""

    def __init__(self, texte: Optional[str]):
        self._texte = Texte(texte or "")
        self._lignes = (texte or "").splitlines()
        self._flux, self._debuts = "", []
        self._articles: Optional[dict[int, Optional[str]]] = None
        self._ensembles: Optional[list[tuple[str, int, str, list[str]]]] = None
        self._pli: Optional[list[tuple[str, frozenset[str]]]] = None
        for ligne in self._lignes:
            self._debuts.append(len(self._flux))
            self._flux += _plie(ligne) + " "

    def _trouver(self, extrait: str, citation: Optional[dict] = None) -> Optional[re.Match]:
        """Le passage. S'il revient, celui que l'écran montre (`citation`, services/pdf_ancre.py), entouré des mêmes mots ; sinon celui qui
        l'écrit avec les mêmes capitales (« La décomposition du prix… » dans la liste des pièces du dossier, « La Décomposition du
        Prix… » dans celle de l'offre), sinon le premier."""
        lus = self._passages(extrait)
        if citation and len(lus) > 1:
            voisins = [self._voisins(m, citation) for m in lus]
            lus = [m for m, n in zip(lus, voisins) if n == max(voisins)]
        return next((m for m in lus if self._texte.brut[m.start():m.end()].split() == extrait.split()), lus[0] if lus else None)

    def _passages(self, extrait: str) -> list[re.Match]:
        mots = fond(extrait).split()
        return list(re.finditer(r"\s+".join(map(re.escape, mots)), self._texte.plie)) if mots else []

    def _voisins(self, lu: re.Match, citation: dict) -> int:
        """Combien de mots, avant et après ce passage, sont ceux de la citation."""
        plie, avant, apres = self._texte.plie, fond(citation.get("avant") or "").split(), fond(citation.get("apres") or "").split()
        cotes = ((reversed(avant), reversed(plie[max(0, lu.start() - _AUTOUR):lu.start()].split())), (apres, plie[lu.end():lu.end() + _AUTOUR].split()))
        return sum(sum(1 for _ in takewhile(lambda paire: paire[0] == paire[1], zip(*cote))) for cote in cotes)

    def article_avant(self, extrait: Optional[str], citation: Optional[dict] = None) -> Optional[str]:
        """« Article 5.2 — Présentation des candidatures », ou None."""
        if not self._lignes or not extrait:
            return None
        sonde = _plie(extrait)[:_SONDE].strip()
        if len(sonde) < 15:
            return None
        if lu := self._trouver(extrait, citation):
            k = len((self._texte.brut[:lu.start()] + "x").splitlines()) - 1
        elif (pos := self._flux.find(sonde)) >= 0:
            k = bisect_right(self._debuts, pos) - 1
        else:
            return None
        return self._article_de(k)

    def _article_de(self, k: int) -> Optional[str]:
        if self._articles is None:
            self._articles = _articles(self._lignes)
        return next((self._articles[i] for i in range(k, -1, -1) if i in self._articles), None)

    def phrase(self, extrait: str, maximum: int, citation: Optional[dict] = None) -> tuple[str, Optional[str]]:
        """L'extrait jusqu'aux bouts de sa phrase, et ce que la colonne « Signature » du règlement en dit (« oui », « non », None).

        L'analyse le copie court, et s'arrête où la ligne du PDF s'arrête (« elles doivent être accompagnées d'une »). Tel quel s'il
        n'est pas retrouvé. Trop longue, la phrase garde son début s'il laisse lire l'extrait et sa suite, sinon elle commence à lui, et se coupe à un mot."""
        lu = self._trouver(extrait, citation)
        if lu is None:
            return extrait, None
        texte, debut, fin = self._texte, lu.start(), self._fin(lu.end())
        signature, reponse = self._signature(lu.start(), lu.end())
        if signature is None:                        # citée dans la liste du dossier, elle a sa ligne dans le tableau de l'offre
            ailleurs = {self._signature(m.start(), m.end())[0] for m in self._passages(extrait)} - {None}
            signature = ailleurs.pop() if len(ailleurs) == 1 else None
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

    def signature_d_ensemble(self, extrait: str, citation: Optional[dict] = None) -> Optional[str]:
        """La phrase qui veut signées toutes les pièces d'une liste ou d'un article, quand ce passage en fait partie."""
        lu = self._trouver(extrait, citation)
        if lu is None:
            return None
        article = _numero(self.article_avant(extrait, citation))
        for phrase, fin, sien, cites in self._demandes_d_ensemble():
            if any(_dans(article, cite) for cite in cites) or not cites and fin <= lu.start() and (article == sien or _dans(article, sien)):
                return phrase
        return None

    def signature_du_pli(self, type_: Optional[str] = None) -> Optional[str]:
        """La phrase qui veut signé tout ce que le candidat remet ; pour un type de pièce, quand elle le vise."""
        if self._pli is None:
            texte = self._texte
            self._pli = [(_sans_coupes(texte.brut[debut:fin_de_phrase(texte, fin - 1)]) if texte.brut[debut].isupper()
                          else phrase_entiere(texte, debut, fin - 1)[0], vises)
                         for debut, fin, vises in (demandes_du_pli(texte.plie) if not _NON_EXIGEE.search(texte.plie) else ())]
        return next((phrase for phrase, vises in self._pli if type_ is None or type_ in vises), None)

    def _demandes_d_ensemble(self) -> list[tuple[str, int, str, list[str]]]:
        """[(la phrase, où elle dit « signées », son article, les articles qu'elle cite)]"""
        if self._ensembles is None:
            texte, self._ensembles = self._texte, []
            for m in _SIGNEES.finditer(texte.plie) if not _NON_EXIGEE.search(texte.plie) else ():
                phrase, fin = phrase_entiere(texte, m.start(), m.end() - 1)
                lue = fond(phrase)
                cites = [n.rstrip(".") for liste in _ARTICLES_CITES.findall(lue) for n in re.findall(r"\d[\d.]*", liste)]
                if (cites or _LISTE_ANNONCEE.search(lue + texte.plie[fin:fin + 2].strip()[:1])) and extrait_exige_signature(phrase):
                    ligne = texte.brut.count("\n", 0, m.start())
                    self._ensembles.append((phrase, m.end(), _numero(self._article_de(ligne)), cites))
        return self._ensembles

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
            if not ligne.brut.strip() or _intitule(ligne.brut) or _COLONNE_SIGNATURE.fullmatch(_blancs(ligne.plie)):
                break                               # une phrase entre deux tableaux n'a pas la réponse du suivant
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
