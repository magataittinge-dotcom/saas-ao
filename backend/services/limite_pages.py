"""La limite de pages que l'acheteur fixe au mémoire technique, lue SANS IA dans les textes du dossier.

Un mémoire trop long peut faire écarter l'offre. La limite se lit donc partout où l'acheteur l'écrit (règlement, cadre de mémoire,
additif), et seulement celle du mémoire : « note de présentation (2 pages maximum) », « lettre de motivation d'une page » ou « le
présent règlement comporte 17 pages » n'en sont pas. Dans le doute, rien : une limite lue trop petite gâcherait le mémoire.

On part de chaque « pages », on lit sa phrase : un nombre, un maximum, et de quoi l'on parle. Une phrase qui ne le dit pas (« Ce
document est limité à 20 pages ») se comprend avec ce qui la précède. Module pur : ni base, ni fichier, ni modèle.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable, Sequence
from itertools import islice
from pathlib import PurePath
from typing import Literal, NamedTuple

from services.accords import mot
from services.listes_texte import (
    FIN_FORTE, Ligne, Texte, debut_de_phrase, en_capitales, fin_de_phrase, fond, pied_de_page, reperes, titre_d_article,
)
from services.lots_cites import lots_cites

MAX_EXTRAIT = 300
_MAX_PAGES = 5_000           # « pages » regardées dans un même texte
_MAX_PHRASES = 300           # phrases lues de près
_AVANT = 2_000               # ce qu'on relit au-dessus d'une phrase qui ne dit pas de quoi elle parle
_MAX_SANS_NOM = 6            # lignes qui n'y nomment aucun document, avant de renoncer
PAGES_MAX = 300
_BORNES = range(2, PAGES_MAX + 1)      # en dehors, ce n'est pas la longueur d'un mémoire
_PETITE = 4                  # si courte, la phrase doit nommer le mémoire
_CELLE_D_UN_MORCEAU = 10     # « Ce document » sous une liste, « Nombre de pages » dans un cadre : en dessous, il peut s'agir d'une rubrique


# ── Les nombres ───────────────────────────────────────────────────────────────
# Toutes les expressions de ce module se lisent sur une phrase sans accents ni capitales, aux espaces simples.

def _en_lettres() -> dict[str, int]:
    """« douze », « trente-cinq », « quatre-vingts »."""
    petits = ("un deux trois quatre cinq six sept huit neuf dix onze douze treize quatorze quinze seize dix-sept dix-huit "
              "dix-neuf").split()
    mots = {mot: n for n, mot in enumerate(petits, 1)}
    for dizaine, valeur in (("vingt", 20), ("trente", 30), ("quarante", 40), ("cinquante", 50), ("soixante", 60)):
        mots |= {dizaine: valeur, f"{dizaine}-et-une": valeur + 1} | {f"{dizaine}-{petits[n - 1]}": valeur + n for n in range(2, 10)}
    return mots | {"soixante-dix": 70, "quatre-vingts": 80, "quatre-vingt": 80, "quatre-vingt-dix": 90, "cent": 100}


_LETTRES = _en_lettres()
_ENVIRONS = {"dizaine": 10, "douzaine": 12, "quinzaine": 15, "vingtaine": 20, "trentaine": 30, "quarantaine": 40, "cinquantaine": 50,
             "soixantaine": 60, "centaine": 100}
_MOTS = "|".join(sorted((mot.replace("-", "[- ]") for mot in _LETTRES if mot != "un"), key=len, reverse=True))
_N = rf"(?:\d{{1,3}}|{_MOTS})"
# « trente (30) pages », « 15 à 20 pages », « les 20 premières pages », « la 20e page », « une vingtaine de pages »
_NOMBRE_AVANT = re.compile(
    rf"(?<![\w.,°/-])(?P<de>\d{{1,3}} ?(?:a|et|ou|-|–|/) ?|(?:{_MOTS}) (?:a|et|ou) )?"
    rf"(?P<n>{_N})(?: ?\( ?(?P<p>{_N}) ?\))?(?: ?(?P<rang>i?e|i?emes?|premieres?))?$"
    rf"|\b(?P<aine>{'|'.join(_ENVIRONS)}) de$")
# « nombre maximum de pages : 20 »
_NOMBRE_APRES = re.compile(
    rf"(?<![\w.,°/-])(?P<n>{_N})(?: ?\( ?(?P<p>{_N}) ?\))?(?![\w%°]| ?(?:points?|pts?|euros?|jours?|mois|lots|cm|mm)\b)")


def _valeur(ecrit: str) -> int:
    return int(ecrit) if ecrit.isdigit() else _LETTRES[ecrit.replace(" ", "-")]


# ── Ce qui se compte ou non ───────────────────────────────────────────────────

_TERMES = {
    "garde": r"(?:pages? de (?:garde|presentation|titre)|couvertures?|premiere page)",
    "sommaire": r"(?:(?:page de )?sommaires?|tables? des matieres)",
    "annexes": r"(?:annexes?|fiches? (?:techniques?|produits?|materiaux)|documentations?(?: techniques?)?|c\.?v\.?s?\b|curriculum\w*|"
               r"references?|plannings?|plans?|certificats?|attestations?|photos?|schemas?|illustrations?|cartes? grises?)",
}
_TERME = f"(?:{'|'.join(_TERMES.values())})"
_DET = r"(?:(?:les?|la|l'|des?|du|d'|ses|leurs?|eventuel(?:le)?s?|toutes?) ?)*"
_SUITE = rf"{_DET}{_TERME}(?:(?: ?, ?(?:et |ou )?| et | ou |/){_DET}{_TERME})*"
_EXCLUES = (r"(?:non (?:compris|inclus|compte|comptabilise|decompte)\w*|exclu(?:e?s?|ses?)|"
            r"(?:ne |n')(?:sont|seront|est|sera|entrent|rentrent) pas (?:[\w' ]{1,40}? )?(?:compt|compris|inclus|decompt)\w*)")
_INCLUSES = r"(?:comprise?s?|incluse?s?|(?:sont|seront|est|sera) (?:comprise?s?|incluse?s?|compte?e?s?|comptabilise?e?s?))"
_APRES_LES_TERMES = re.compile(rf"(?P<termes>{_SUITE}) (?:(?P<sans>{_EXCLUES})|(?P<avec>{_INCLUSES}))\b")
_HORS = (r"(?:hors|hormis|sauf|excepte\w*|non (?:compris|compte|comptabilise)\w*|en dehors d\w+|sans (?:compter|prendre en compte|tenir compte d\w+)|"
         r"a l'exc(?:lusion|eption) d\w+|sans(?= (?:les? |la )?(?:annexe|page|sommaire)))")
_AVANT_LES_TERMES = re.compile(rf"\b(?:(?P<avec>y compris|incluant|et(?= (?:ses|leurs) [^\0]*\0))|(?P<sans>{_HORS}))\b")
_JUSTE_HORS = re.compile(rf"\b{_HORS} ?$")
_PLUS_LES_TERMES = re.compile(rf"\+ ?(?={_DET}{_TERME})")                                   # « 20 pages + annexes »
_BORNE = re.compile(                                                                       # où s'arrête ce que « hors » énumère
    r"[).;:\0]|\d|\bn'|\b(?:est|sont|sera|seront|ne|doit|doivent|devra|devront|peut|pourra|se|limite\w*|maxi\w*|max|pour|au format|"
    rf"sous format|format|recto|police)\b|,(?! ?{_DET}{_TERME})")


def _comptes(phrase: str) -> tuple[str, set[str], set[str]]:
    """(la phrase sans ces précisions, ce qui ne compte pas, ce qui compte) : « hors page de garde, sommaire et annexes »."""
    sans: set[str] = set()
    avec: set[str] = set()

    def ranger(termes: str, hors: bool) -> None:
        (sans if hors else avec).update(nom for nom, terme in _TERMES.items() if re.search(rf"\b{terme}", termes))

    def suffixe(m: re.Match[str]) -> str:
        # « hors page de garde, annexes comprises » : seul ce qui suit la virgule est compris
        debut = m["termes"].rfind(",") + 1 if _JUSTE_HORS.search(m.string[max(0, m.start() - 40):m.start()]) else 0
        ranger(m["termes"][debut:], bool(m["sans"]))
        return m["termes"][:debut] + " "

    phrase = _PLUS_LES_TERMES.sub(" hors ", _APRES_LES_TERMES.sub(suffixe, phrase))
    morceaux, i = [], 0
    for m in _AVANT_LES_TERMES.finditer(phrase):
        if m.start() < i:
            continue
        borne = _BORNE.search(phrase, m.end())
        enumeres = list(re.finditer(rf"\b{_TERME}", phrase[m.end():min(borne.start() if borne else len(phrase), m.end() + 160)]))
        if enumeres:
            fin = m.end() + enumeres[-1].end()
            ranger(phrase[m.end():fin], bool(m["sans"]))
            morceaux += [phrase[i:m.start()], " "]
            i = fin
    return "".join(morceaux) + phrase[i:], sans - avec, avec


# ── Le maximum ────────────────────────────────────────────────────────────────

_LIEN = (r"(?:pas|jamais|en aucun cas|imperativement|strictement|ou egale?s?|fixee?s?|est|sont|sera|soit|a|au|aux|de|d|des|les?|la|un|une|en|"
         r"total|nombre|maximum|maximale?|volume|seuil|plafond|format)")
_PLAFOND_AVANT = re.compile(
    # « ne devra pas dépasser », « est limité à un total de », « jusqu'à »
    r"\b(?:depass\w+|exced\w+|limit\w+|plafonn\w+|restrein\w+|maxi(?:mum|mums|male?s?|maux)?|max|jusqu'a|au[- ]dela|au plus|pas plus|plus de|"
    rf"inferieure?s?|superieure?s?)\b(?:\W+{_LIEN}\b){{0,7}}\W*$"
    # « limiter leur mémoire technique à »
    r"|\blimit(?:er?|ez|ent|era|eront|ant) (?:sa|son|leurs?|votre|vos|les?|la|ce|cette) (?:[\w'-]+ ){1,7}a\W*$"
    # « taille maximale du mémoire : », « la limite du mémoire est de »
    r"|\b(?:taille|longueur|volume|nombre(?: de pages?)?|total) maxi?m\w+ [^.;\d]{0,90}$|\blimite (?:de|du|pour) [^.;\d]{0,60}(?:\ba|\bde|:) ?$")
_FIXE = re.compile(rf"\b(?:limit\w+|maxim\w+|nombre de pages)\b.{{0,120}}\b(?:fixe|porte|ramene|reduit)e?s?(?:\W+{_LIEN}\b){{0,4}}\W*$")
_NOMBRE_DE = re.compile(r"\b(?:nombre|total)(?: (?:total|max\w*))* de$")
_FORMAT = (r"(?:[ ,;()/+-]|\b(?:au format|format|sous format|en|de type|a ?[345]|recto|verso|r ?/ ?v|simples?|faces?|dactylographiees?|"
           r"numerotees?|imprimees?|portrait|paysage|au total|et|ou)\b)*")
_MAX = r"(?:(?:au (?:grand )?)?max(?:i(?:mum|mums|male?s?)?)?\b|au plus\b)"
_PLAFOND_APRES = re.compile(rf"{_FORMAT}(?:{_MAX}|a ne pas (?:depasser|exceder)\b|(?:est|sont|constitue\w*) (?:un|le) maximum\b)")
_PLANCHER_AVANT = re.compile(
    r"\b(?:au moins|(?:au )?mini(?:mum)?|min|a minima|(?:pas|ni) (?:\w+ ){0,3}inferieure?s?(?: ou egale?s?)? a)\W*(?:de\W*)?$"
    r"|(?<!ne )\b(?:peut|peuvent|pourra|pourront) (?:depasser|exceder)\W*(?:les )?$")
_PLANCHER_APRES = re.compile(rf"{_FORMAT}(?:(?:au )?mini(?:mum)?\b|au moins\b|min\b)")
_CONSEIL = re.compile(r"\b(?:conseill|recommand|souhait|indicati|preconis|de preference|idealement|si possible)")
_ENVIRON = re.compile(r"\benviron\b")
_SEULES = re.compile(r"\b(?:seule?s?|seulement|uniquement|que les|limit\w+|borner\w*)\b")
_AU_DELA = re.compile(r"\bau[- ]dela d(?:e|u|es)(?: les?| la)?$")
_AU_DELA_APRES = re.compile(rf"(?:[\w']+ ){{0,6}}?au[- ]dela d(?:e|u|es) (?:la |les )?(?P<n>{_N})(?: ?i?e(?:me)?s?\b)?")
_RECTO_VERSO = re.compile(rf"{_FORMAT}(?<=verso)")
_SOIT = re.compile(rf"[^.;]{{0,60}}?\bsoit (?P<n>{_N}) pages?\b")
# Ce qu'une phrase qui fixe une longueur contient forcément : le premier tri, rapide.
_INDICE = re.compile(r"\b(?:max|limit|plafonn|restrein|exced|depass|jusqu|au[- ]dela|premieres|pas plus|au plus|plus de|inferieur|superieur|"
                     r"environ|entre|(?:fixe|porte|ramene|reduit)e?s? a)|aine de|\d ?(?:a|et|-|–|/) ?\d")


class _Longueur(NamedTuple):
    pages: int
    conseil: bool          # « conseillé », « environ » : pas une règle
    ferme: bool            # un maximum est écrit ; sinon la phrase doit nommer le mémoire
    devant: str            # la phrase jusqu'au nombre


def _longueur(avant: str, mot: str, apres: str) -> _Longueur | None:
    """Le nombre de pages que fixe la phrase « avant [pages] apres », s'il est dit au plus."""
    conseil = bool(_CONSEIL.search(avant[-90:]) or _CONSEIL.search(apres[:70]))
    if m := _NOMBRE_AVANT.search(avant):
        devant = avant[:m.start()].rstrip(" (")
        if m["aine"]:
            return _Longueur(_ENVIRONS[m["aine"]], True, bool(_PLAFOND_AVANT.search(devant.removesuffix(" une"))), devant)
        n = _valeur(m["p"] or m["n"])
        if _PLANCHER_AVANT.search(devant) or _PLANCHER_APRES.match(apres) or devant.endswith("soit"):
            return None
        if m["rang"]:
            return _Longueur(n, conseil, True, devant) if _AU_DELA.search(devant) or _SEULES.search(devant[-60:]) else None
        if mot.startswith("feuill"):
            soit = _SOIT.match(apres)
            n = max(n, _valeur(soit["n"])) if soit else 2 * n if _RECTO_VERSO.match(apres) else n
        ferme = bool(_PLAFOND_AVANT.search(devant) or _PLAFOND_APRES.match(apres) or _FIXE.search(devant))
        environ = bool(_ENVIRON.search(devant[-12:]) or apres.startswith("environ"))
        return _Longueur(n, conseil or environ, ferme, devant) if ferme or m["de"] or environ else None
    if m := _AU_DELA_APRES.match(apres):                        # « les pages au-delà de la 20e ne seront pas lues »
        return _Longueur(_valeur(m["n"]), conseil, True, avant)
    if _NOMBRE_DE.search(avant) and (m := _NOMBRE_APRES.search(apres[:160])):
        entre, suite = apres[:m.start()], apres[m.end():].removeprefix(" pages")
        if "max" in avant[-40:] or _PLAFOND_AVANT.search(entre) or _FIXE.search(f"nombre de pages {entre}") or _PLAFOND_APRES.match(suite):
            return _Longueur(_valeur(m["p"] or m["n"]), conseil, True, f"{avant} {entre}")
    return None


# ── De quoi parle la phrase ───────────────────────────────────────────────────

_SORTE = r"(?:technique|methodologique|justificati(?:f|ve)|explicati(?:f|ve)|technico[- ]\w+)s?"
_MORCEAU = r"(?:partie|chapitre|item|rubrique|volet|theme|paragraphe|point|question|section|critere|reponse|sous[- ](?:critere|partie|chapitre))"
# un autre mémoire, demandé à part, ou que l'exécution du marché demande (« mémoire en réclamation »)
_AUTRE_MEMOIRE = (
    r"memoires? (?:(?:de|du|d'|en|sur|relatif) ?(?:au |a la |la |le |l')?)?(?:developpement durable|environnement\w*|social\w*|"
    r"societal\w*|r\.?s\.?e\b|insertion|financier\w*|hygiene|securite|presentation|candidature|administratif\w*|reclamation|defense|depenses|"
    r"frais|travaux)")
_NOM = re.compile(
    rf"(?<![\w-])(?:(?P<autre_memoire>{_AUTRE_MEMOIRE})|"
    r"(?P<memoire>memoires?\b|(?:cadres?|trame) (?:de|du) (?:memoire|reponse)s?)|"
    rf"(?P<second>(?:notes?|notices?|dossiers?|documents?|propositions?|reponses?|offres?) {_SORTE})\b|"
    r"(?P<autre>(?:notes?|notices?|lettres?|courriers?|(?<!en )annexes?|c\.?v\.?s?|curriculum\w*|fiches?|plannings?|calendriers?|syntheses?|"
    r"presentations?(?! d(?:u|e|es) (?:l'|la |son |votre )?(?:memoire|offre|document|dossier))|resumes?|references?|candidatures?|"
    r"organigrammes?|plaquettes?|books?|portfolios?|rapports?|planches?|plans?|certificats?|attestations?|reglement|r\.?c\b\.?|"
    r"c\.?c\.?[at]\.?p\b\.?|c\.?c\.?p\b\.?|d\.?c\.?e\b\.?|d\.?p\.?g\.?f\b\.?|dossiers? de \w+|acte d'engagement|bordereaux?|devis|"
    r"descriptifs?|photos?|schemas?|tableaux?|listes?|methodologies?|projets?|esquisses?|programmes?|procedures?|demarches?|exemples?|"
    r"comptes?[- ]rendus?|supports?)\b|"
    # un morceau du mémoire : « chaque partie », « sous-critère 2 »
    rf"(?:(?:chaque|chacune? des|par|cette?|la|le|une?) {_MORCEAU}s?|{_MORCEAU}s? (?:n ?° ?)?\d+)\b))")
# « dans son mémoire technique, le candidat… » : le mémoire n'est pas le sujet.
_DANS = re.compile(r"\b(?:de|du|des|d'|a|au|aux|dans|pour|par|avec|sur|en|selon|outre|hors|sans|sous|via|suivant|conformement) ?"
                   r"(?:les?|la|l'|son|sa|ses|leurs?|ce|cette|un|une|votre|vos|toutes?|chaque)? ?$")
_COMPLEMENT = re.compile(r" (?:de presentation )?(?:d(?:e|u|es)|sur|relati\w+ aux?) ?(?:l'|la |le |les |son |sa |leur |votre |ce |cette )?")
_VERBE = re.compile(
    r"\b(?:est|sont|sera|seront|doit|doivent|devra|devront|devrait|peut|pourra|pourront|saurait|se limite\w*|(?:excede|depasse)(?:ra|ront|nt)?|"
    r"(?:comporte|comprend|compte|totalise|represente|reste)(?:ra)?|contien(?:t|dra)|tien(?:t|dra)|fera|fait|aura|auront)\b")
_QUI = re.compile(r"\b(?:qui|que|dont|lequel|laquelle|lesquels|lesquelles)\b")
_POUR = re.compile(rf"{_FORMAT}(?:{_MAX}\W*)?(?:pour|concernant|constituant|formant|tenant lieu de) "
                   r"(?:chaque |les? |la |l'|ce |cette |son |leur |un |une |du |de )*")
_LOT = re.compile(r"(?:tous |chacun |des |autres )*(?:lots?|ensemble|tout|offre)\b")
# « 2 pages maximum chacun », « 5 pages au plus par critère » ; « par lot » : le mémoire entier.
_CHACUN = re.compile(rf"{_FORMAT}(?:{_MAX}\W*)?(?:chacune?s?\b|par (?!(?:lot|candidat|entreprise|soumissionnaire|groupement|offre)))")
_ENTREE = (r"(?:(?:toutefois|attention|nb|n\.b\.|nota(?: bene)?|important|remarque|rappel|oui|non|reponse|r|par ailleurs|en outre|de plus|a noter|"
           r"il est (?:rappele|precise|demande))\b\W*(?:que |de |d')?)*")
_SEUL = re.compile(rf"\W*{_ENTREE}\W*$")                                                     # « 20 pages maximum »
_LE_DOCUMENT = re.compile(rf"\W*{_ENTREE}(?:(?:le|ce|cet|l'|la) ?)?(?P<present>present )?(?:document|dossier|cadre|ensemble|tout|fichier)\b")
_SANS_SUJET = re.compile(                                                                  # « Nombre de pages : », « Il », « Limité à »
    rf"\W*{_ENTREE}(?:(?:il|elle|celui[- ]ci|celle[- ]ci|ce dernier|cette derniere|l'analyse|la lecture|le pouvoir adjudicateur|l'acheteur)\b|"
    r"(?:les? |la |l'|leur |son |sa )?(?:nombre|longueur|taille|volume|format|limite|limitation|maximum)\b|"
    r"(?:seules?|pages?|premieres|maxi|max|limitee?s?|ne|n'|sera|est|devra|doit|etre|faire|pas plus)\b|(?:comport|depass|exced)|"
    r"(?:les|toute)(?: page| premiere|$)|au[- ]dela|(?:en|de|sur|a)$)")

# « Ce plan d'actions environnementales (2 pages maximum) », dans le cadre qui s'intitule ainsi
_CE_NOM = re.compile(rf"\W*{_ENTREE}(?:cet?|cette|l[ea] presente?) (?=(?P<nom>[a-z][^.;:(]*))")
_LETTRES_SEULES = re.compile(r"[a-z]+")
# « Partie limitée à 2 pages dans le mémoire » : le mémoire y est cité, la limite est celle de la partie
_UN_MORCEAU_BORNE = re.compile(rf"\W*{_ENTREE}(?:(?:cette|cet?|la|le) )?(?!reponse){_MORCEAU} (?:(?:est|sera|doit etre|devra etre) )?(?:limitee?|plafonnee?|restreinte?|bornee?)\b")
_TITRE_DE_CE_MEMOIRE = r"^[^\w\n]{{0,9}}(?:(?:trame|modele|cadre)s? (?:d[eu] )?){{0,2}}{}[^\w\n]*$"
_TITRE = 1_500               # où se lit le titre d'un cadre, depuis son début
_MOTS_DU_TITRE = 3

_Sujet = Literal["memoire", "autre", "sans", "seul"]


def _genre(nom: re.Match[str], second: bool) -> _Sujet:
    """``second`` : le dossier ne dit jamais « mémoire » ; sa « note méthodologique » en est un."""
    return "memoire" if nom.lastgroup == "memoire" or nom.lastgroup == "second" and second else "autre"


def _sujet(devant: str, apres: str, second: bool, cadre: bool = False) -> _Sujet:
    """De quoi parle la phrase : du mémoire, d'un autre document (ou on ne sait pas) ; ou elle ne le dit pas : « ce document », « il »,
    « nombre de pages : » (``sans``), et rien d'autre que le nombre (``seul``)."""
    if _CHACUN.match(apres):
        return "autre"
    if m := _POUR.match(apres):                                 # « 2 pages maximum pour la présentation »
        if nom := _NOM.match(apres, m.end()):
            return _genre(nom, second)
        if not _LOT.match(apres, m.end()):
            return "autre"
    if noms := list(_NOM.finditer(devant)):
        suite = devant[noms[-1].end():]
        verbe = _VERBE.search(suite)
        if verbe is None or _QUI.search(suite, 0, verbe.start()):
            nom = noms.pop()                                    # « une note de 2 pages », « un mémoire qui ne dépassera pas… »
            while noms and _COMPLEMENT.fullmatch(devant, noms[-1].end(), nom.start()):
                nom = noms.pop()                                # « une note de présentation du mémoire (2 pages) » : la note
            return _genre(nom, second)
        clause = [n for n in noms if n.start() > devant.rfind(":", 0, noms[-1].end() + verbe.start())] or noms
        return _genre(next((n for n in clause if not _DANS.search(devant[:n.start()][-24:])), clause[0]), second)
    if _UN_MORCEAU_BORNE.match(devant):
        return "autre"
    nom = next(_NOM.finditer(apres[:120]), None)                # « 20 pages maximum (mémoire technique) »
    if nom and _genre(nom, second) == "memoire" and not _VERBE.search(apres, 0, nom.start()):
        return "memoire"
    if _SEUL.match(devant):
        return "seul"
    if m := _LE_DOCUMENT.match(devant):                         # au règlement, « le présent document » est le règlement
        return "memoire" if cadre else "autre" if m["present"] else "sans"
    return "sans" if _SANS_SUJET.match(devant) else "autre"


def _se_nomme(t: Texte, devant: str) -> bool:
    """La phrase d'un cadre parle de lui par son titre ; « Le mémoire environnemental ne devra pas dépasser 3 pages », sous « CADRE DE MÉMOIRE
    ENVIRONNEMENTAL »."""
    if autre := next((n["autre_memoire"] for n in _NOM.finditer(devant) if n["autre_memoire"]), None):
        return re.search(_TITRE_DE_CE_MEMOIRE.format(re.escape(autre)), t.plie[:_TITRE], re.M) is not None
    m = _CE_NOM.match(devant)
    mots = _LETTRES_SEULES.findall(m["nom"])[:_MOTS_DU_TITRE] if m else []
    return len(mots) == _MOTS_DU_TITRE and any(_LETTRES_SEULES.findall(ligne[:120])[:_MOTS_DU_TITRE] == mots for ligne in t.plie[:_TITRE].split("\n"))


_MEMOIRE = re.compile(rf"(?<![\w-])(?<!pour )(?!{_AUTRE_MEMOIRE})memoires?\b")
_ANNONCE = re.compile(r":\s*$|\b(?:compren|comport|contien|conten|precis|detaill|decri|present|expos|indiqu|inclu|suivant)")


def _sous_entendu(t: Texte, debut: int, seul: bool, pages: int, second: bool, cadre: bool) -> bool:
    """La phrase ne dit pas de quoi elle parle : est-ce du mémoire ? On le lit dans ce que nomme la phrase d'avant, sinon le titre ou la
    phrase qui ouvre la liste au-dessus ; dans une liste de documents (« - Un mémoire, - Une note »), c'est le dernier cité. ``seul`` : la
    ligne ne dit que « 20 pages maximum », elle parle de celle du dessus."""
    if cadre and not seul and pages >= _CELLE_D_UN_MORCEAU:
        return True
    plancher, fin, sautees, documents, sans_nom, rien = max(0, debut - _AVANT), debut, set(), False, 0, True
    while fin > plancher:
        debut = max(t.brut.rfind("\n", plancher, fin - 1) + 1, plancher)
        brut = t.brut[debut:fin].rstrip()                       # la première s'arrête où commence la phrase
        ligne = Ligne(debut, fin, brut, t.plie[debut:fin].rstrip(), *reperes(brut))
        texte, fin = " ".join(ligne.plie.split()), debut
        if not texte or pied_de_page(ligne) or len(brut) < 120 and t.revient(ligne) and not _MEMOIRE.search(texte):
            continue
        rien = False
        phrases = [phrase for phrase in reversed(FIN_FORTE.split(texte)) if phrase.strip()]
        if seul and phrases and not texte.endswith("."):
            return _sujet(phrases[0], "", second) == "memoire"
        puce = next((r.genre for r in ligne.reperes if "." not in r.ecrit), None)
        nom = next((n for phrase in phrases if (n := _NOM.search(phrase))), None)
        if nom is None:
            sautees.add(puce)
            sans_nom += puce is None
            if cadre or sans_nom > _MAX_SANS_NOM or titre_d_article(ligne) or en_capitales(ligne.reste):
                return False
            continue
        du_memoire = _genre(nom, second) == "memoire"
        if puce and not du_memoire:
            sautees.add(puce)
            documents = True
            continue
        if not du_memoire or documents and pages < _CELLE_D_UN_MORCEAU:
            return False
        if puce:
            return puce not in sautees
        return not documents or bool(_ANNONCE.search(texte)) or len(texte) - len(nom.group(0)) < 30
    return cadre and rien                                       # « 15 pages maximum » en tête du cadre


# ── Le texte ──────────────────────────────────────────────────────────────────

class _Lue(NamedTuple):
    pages: int
    conseil: bool
    nomme: bool                  # la phrase nomme le mémoire
    sans: frozenset[str]
    avec: frozenset[str]
    lots: frozenset[str]         # vide : tous
    debut: int
    fin: int
    dit: int                     # où le nombre de pages est écrit en entier


_PAGES = re.compile(r"\b(?:pages?|feuilles?|feuillets?)\b|(?:(?<=\d )|(?<=\bun ))a ?4\b")          # « 1 A4 maximum »
# « - Planning », puis « Ce document est limité à… » à la ligne : une nouvelle phrase.
_A_LA_LIGNE = re.compile(r"\n\s*(?=(?:Ce|Cet|Cette|Le|La|L['’]|Les|Il|Elle|Un|Une|Pour|Dans|Tout|Chaque|Seules|Au-delà|Celui|Celle|En|Si|Ne|Nombre|"
                         r"Longueur|Volume|Format|Taille|Limite|Limité)\b)")
_NUMERO = re.compile(r"\W*(?:\d{1,2}(?:\.\d{1,2})* ?[.)/–-] ?|[a-z] ?[.)] )?")
_POUR_LE_LOT = re.compile(rf"{_FORMAT}(?:{_MAX}\W*)?(?:pour|par) (?=(?:tous |chacun |des |les? |l'|chaque |autres |ensemble )*lots?\b)")
_TITRE_DE_LOT = re.compile(r"\W*(?:pour (?:le|les) )?lots?\b")
# « 15 pages pour le lot 1 et 25 pages pour le lot 2 », « … ; pour le lot 2, à 30 pages » : la même règle, un autre lot.
_DE_MEME = re.compile(rf"\W*(?:{_MAX}\W*)?(?:(?:et )?(?:pour )?(?:les? )?(?:autres )?lots?\b[\w ,°:]{{0,60}}?\W*)?(?:et )?(?:a |de )?(?P<n>{_N})$")


def _lots(devant: str, apres: str) -> frozenset[str]:
    """« 15 pages pour le lot 1 », « lot 2 : 30 pages » ; vide : tous, ou « les autres lots »."""
    if m := _POUR_LE_LOT.match(apres):
        ici = re.split(rf"\bet (?:a|de) |;|(?:,|\bet)? ?\(?{_N}\)? pages?\b", apres[m.end():m.end() + 120])[0]
    else:
        ici = re.split(rf"\b{_N} ?\)? pages?\b", devant)[-1][-290:]
    return frozenset(lots_cites(ici))


def _lots_au_dessus(t: Texte, debut: int) -> frozenset[str]:
    """Le lot du titre qui précède (« LOT 2 : GROS ŒUVRE »), quand le règlement donne une limite par lot."""
    for ligne in reversed(t.brut[max(0, debut - 6_000):debut].split("\n")[:-1]):
        if len(ligne) < 200 and _TITRE_DE_LOT.match(fond(ligne[:40])) and (lots := lots_cites(ligne)):
            return frozenset(lots)
    return frozenset()


def _phrase(t: Texte, m: re.Match[str], second: bool, cadre: bool, derniere: _Lue | None) -> _Lue | None:
    """La longueur que fixe la phrase où ce « pages » est écrit, si c'est celle du mémoire. ``derniere`` : celle qui a été lue juste avant."""
    debut, fin = debut_de_phrase(t, m.start(), FIN_FORTE), fin_de_phrase(t, m.end())
    if t.brut[fin - 1:fin] == "?":
        return None
    debut += max((saut.end() for saut in _A_LA_LIGNE.finditer(t.brut[debut:m.start()])), default=0)
    # « hors annexes » se lit d'un trait, de part et d'autre du mot « pages » ; aucun texte lu ne contient ce zéro (``sans_controles``).
    avant, _, apres = " ".join(f"{t.plie[debut:m.start()]} \0 {t.plie[m.end():fin]}".split()).partition("\0")
    entiere, sans, avec = _comptes(f"{avant}\0{apres}")
    avant, _, apres = (" ".join(x.split()) for x in entiere.partition("\0"))
    lue = _longueur(avant, m.group(0), apres)
    if lue is None:
        if (derniere and derniere.lots and not t.brut[derniere.fin:debut].strip() and (n := _DE_MEME.match(_PAGES.split(avant)[-1]))
                and (lots := _lots(avant[:-len(n["n"])], apres))):
            return derniere._replace(pages=_valeur(n["n"]), lots=lots, debut=debut, fin=fin, dit=m.end())
        return None
    if lue.pages not in _BORNES:
        return None
    sujet = _sujet(_NUMERO.sub("", lue.devant, count=1), apres, second, cadre)
    if cadre and sujet == "autre" and not _CHACUN.match(apres) and not _POUR.match(apres) and _se_nomme(t, lue.devant):
        sujet = "memoire"
    if sujet != "memoire" and not (sujet != "autre" and lue.ferme and lue.pages >= _PETITE
                                   and _sous_entendu(t, debut, sujet == "seul", lue.pages, second, cadre)):
        return None
    if n := _APRES_LES_TERMES.search(" ".join(t.plie[fin:fin + 300].split())):                  # « Les annexes ne sont pas comptées. »
        _, aussi_sans, aussi_avec = _comptes(n.group(0))
        sans, avec = sans | aussi_sans - avec, avec | aussi_avec - sans
    return _Lue(lue.pages, lue.conseil, sujet == "memoire", frozenset(sans), frozenset(avec), _lots(lue.devant, apres), debut, fin,
                m.end())


def _lues(t: Texte, second: bool, cadre: bool) -> list[_Lue]:
    candidats = (m for m in islice(_PAGES.finditer(t.plie), _MAX_PAGES) if _INDICE.search(t.plie, max(0, m.start() - 160), m.end() + 160))
    lues: list[_Lue] = []
    for m in islice(candidats, _MAX_PHRASES):
        if lue := _phrase(t, m, second, cadre, lues[-1] if lues else None):
            lues.append(lue)
    return lues


def _retenue(t: Texte, lues: list[_Lue], lot: frozenset[str]) -> _Lue | None:
    """Celle du lot, à défaut celle de tous ; la plus sûre ; entre deux valeurs, la plus petite ; dite deux fois, la plus précise (« hors annexes »)."""
    if len({lue.pages for lue in lues}) > 1:
        lues = [lue if lue.lots else lue._replace(lots=_lots_au_dessus(t, lue.debut)) for lue in lues]
    a_tous = [lue for lue in lues if not lue.lots]
    gardees = [lue for lue in lues if lue.lots & lot] or a_tous if lot else a_tous or lues
    return min(gardees, key=lambda lue: (lue.conseil, not lue.nomme, lue.pages, not (lue.sans or lue.avec)), default=None)


def _precision(sans: Collection[str], avec: Collection[str]) -> str:
    """« hors page de garde et sommaire », « annexes comprises » : ce que l'acheteur compte ou non, quand il le dit."""
    hors = [nom for terme, nom in (("garde", "page de garde"), ("sommaire", "sommaire"), ("annexes", "annexes")) if terme in sans]
    dit = [f"hors {', '.join(hors[:-1])} et {hors[-1]}" if len(hors) > 1 else f"hors {hors[0]}"] if hors else []
    return ", ".join([*dit, *(["annexes comprises"] if "annexes" in avec else [])])


def depassement(pages: int, limite: dict | None) -> str | None:
    """« 25 pages pour 20 au plus, hors page de garde » : ce que dit un mémoire de ``pages`` pages comptées, trop long pour sa limite ;
    « 3 pages pour 2 au plus dans « CRT » » quand c'est celle d'un des fichiers de l'acheteur."""
    if not limite or not limite["pages"] or pages <= limite["pages"]:
        return None
    ou = f" dans «\u00a0{limite['nom']}\u00a0»" if limite.get("nom") else "" if limite["source"] else " dans votre plan"
    admis = f"{limite['pages']} {mot(limite['pages'], 'conseillée', 'conseillées') if limite.get('conseil') else 'au plus'}{ou}"
    return ", ".join(filter(None, (f"{pages} pages pour {admis}", limite.get("precision"))))


def choix_en_vigueur(limite: dict | None, choix: dict | None) -> dict | None:
    """La longueur que l'entreprise a choisie (``{pages, dossier}``, ``models/plan_memoire.py``), tant qu'elle vaut : une limite que le
    dossier change ensuite l'emporte."""
    du_dossier = limite["pages"] if limite else None
    return choix if choix and choix["dossier"] == du_dossier and choix["pages"] != (du_dossier or 0) else None


def limite_retenue(limite: dict | None, choix: dict | None) -> dict | None:
    """La limite que suit le mémoire : celle du dossier, ou celle de l'entreprise, alors sans source ; ce que l'acheteur compte ou non
    reste vrai."""
    choix = choix_en_vigueur(limite, choix)
    if not choix:
        return limite
    limite = (limite or {}).get("en_tout") or limite
    du_dossier = limite if limite and not limite.get("fichiers") else {"sans": [], "avec": [], "precision": ""}
    return {**du_dossier, "pages": choix["pages"], "conseil": False, "source": None} if choix["pages"] else None


def sans_fichiers(limite: dict | None) -> dict | None:
    """La même, pour un mémoire écrit d'un seul tenant et non dans les fichiers de l'acheteur : elle vaut pour le tout. Celle d'un chapitre
    reste la sienne."""
    return limite if not limite or limite.get("chapitres") else {cle: valeur for cle, valeur in limite.items() if cle != "fichiers"}


# Six pages au plus : la page de garde et le sommaire en prendraient le tiers, et le mémoire de trois pages n'en aurait qu'une à dire.
PRESENTATION_COURTE = 6


class Presentation(NamedTuple):
    """Ce que la mise en page habituelle met devant le texte. Sans page de garde, un bandeau nomme le marché et l'entreprise."""
    garde: bool = True
    sommaire: bool = True


def presentation(limite: dict | None) -> Presentation:
    """Quand les pages sont si peu nombreuses, il ne reste devant le texte que ce que l'acheteur ne compte pas."""
    if not limite or limite.get("chapitres") or limite["pages"] > PRESENTATION_COURTE:
        return Presentation()
    return Presentation("garde" in limite["sans"], "sommaire" in limite["sans"])


def _par_fichier(chacun: list[dict]) -> dict:
    """« 2 pages au plus » écrit dans chacun des fichiers à remplir : le total, et ce que chacun admet."""
    dits = [f for f in chacun if f["pages"]]
    precisions = [", ".join(filter(None, (f"{f['pages']} dans «\u00a0{f['nom']}\u00a0»", f["precision"]))) for f in dits]
    return {"pages": sum(f["pages"] for f in dits), "sans": [], "avec": sorted({terme for f in dits for terme in f["avec"]}),
            "conseil": all(f["conseil"] for f in dits), "precision": ", et ".join(filter(None, (", ".join(precisions[:-1]), precisions[-1]))),
            "source": dits[0]["source"], "fichiers": chacun}


_TITRE_NUMEROTE = re.compile(r"[^\w\n]*(?:\d{1,2}(?:\.\d{1,2})*|[ivx]{1,4}|[a-h])\s?[.):/–—-]+\s?\w")


def _sans_celles_des_chapitres(t: Texte, lues: list[_Lue]) -> list[_Lue]:
    """« 1 – Méthodologie », puis « Le document (10 pages A4 max) présentera… », et de même sous le titre suivant : deux documents, ce sont les
    chapitres. Un seul, c'est le mémoire."""
    def sous_un_titre(lue: _Lue) -> bool:
        dessus = [ligne for ligne in t.plie[max(0, lue.debut - 600):lue.debut].split("\n") if ligne.strip()][-3:]
        return bool(_LE_DOCUMENT.match(t.plie, lue.debut)) and any(_TITRE_NUMEROTE.match(ligne) for ligne in dessus)
    siennes = [lue for lue in lues if sous_un_titre(lue)]
    return [lue for lue in lues if lue not in siennes] if len(siennes) > 1 else lues


def limite_de_pages(textes: Iterable[dict], lot: str | None = None, fichiers: Sequence[tuple[str, Collection[str]]] = ()) -> dict | None:
    """La limite de pages du mémoire : ``{pages, sans, avec, conseil, precision, source}``, ou None si le dossier n'en dit rien.

    ``textes`` : ``[{texte, source, cadre?}]``, le premier qui en donne une l'emporte. ``cadre`` : le cadre de mémoire, dont « ce
    document » est le mémoire lui-même. ``lot`` : le lot ouvert, quand l'acheteur donne une limite par lot. ``sans`` / ``avec`` : ce qui
    ne compte pas, ou compte (``garde``, ``sommaire``, ``annexes``). La source porte l'``extrait`` qui la dit, sauf si elle a déjà le sien.

    ``fichiers`` : (document, chapitres du plan) de chacun des cadres que l'acheteur donne à remplir ensemble. Une limite écrite dans l'un
    d'eux est la sienne, pas celle des autres : ``fichiers`` dit alors ce que chacun admet, ``{nom, chapitres, pages, …}``, sans ``pages``
    pour celui qui n'en dit rien ; ``pages`` en fait le total."""
    lus = [(Texte(e.get("texte") or ""), e) for e in textes]
    second = not any(_MEMOIRE.search(t.plie) for t, _ in lus)
    numeros = frozenset(lots_cites(lot or ""))

    def lire(ici: Iterable[tuple[Texte, dict]]) -> dict | None:
        return next((_dite(t, e, retenue) for t, e in ici if (retenue := _retenue(t, _sans_celles_des_chapitres(t, _lues(t, second, bool(e.get("cadre")))), numeros))), None)

    limite = lire(lus)
    if not limite:
        return None
    if len(fichiers) < 2 or (limite["source"] or {}).get("document") not in [document for document, _ in fichiers]:
        if limite["sans"] or limite["avec"]:
            return limite
        memes = (m for lu in lus if (m := lire([lu])) and (m["pages"], m["conseil"]) == (limite["pages"], limite["conseil"]))
        return next((m for m in memes if m["sans"] or m["avec"]), limite)       # « 2 pages » au cadre, « 2 pages (hors page de garde) » au règlement
    return _par_fichier([
        {"pages": None, "sans": [], "avec": [], "conseil": False, "precision": "", "source": None,
         **(lire(x for x in lus if (x[1].get("source") or {}).get("document") == document) or {}),
         "nom": PurePath(document).stem, "chapitres": list(chapitres)} for document, chapitres in fichiers])


# ── Celle de chaque chapitre ──────────────────────────────────────────────────

_UNE = re.compile(r"\bune(?: seule)? ?$")
_ENTRE_PARENTHESES = re.compile(r"[(\[][^)\]]*$")
_CLAUSE = re.compile(r"(?:.*[:;,>)\n–—]|.* - )", re.S)            # « Moyens humains : 2 pages maximum », « Phasage (circulation, commerces) 20 pages max. »
_PAR_MORCEAU = re.compile(r"[(\[]([^()\[\]]*[/;][^()\[\]]*)[)\]]")   # « (effectifs > 1 page max. / matériels > 3 pages max.) »
_BAREME = r"\d{1,3}(?:[.,]\d{1,2})? ?(?:points?|pts?|%)"
_FIN_DU_TITRE = re.compile(rf"{_FORMAT}+(?:{_MAX}|conseillees?\b|recommandees?\b)?{_FORMAT}+[\W_]*+(?:{_BAREME}[\W_]*+)?(?:(?<=[.] ).*)?")     # la phrase d'après n'y change rien
_NU = re.compile(rf"[:([–-] ?{_N}$")                               # « Méthodologie (5 pages) »
_CE_CHAPITRE = re.compile(rf"\W*{_ENTREE}(?:cet?|cette|l[ea] presente?) {_MORCEAU}\b")
_LIGNES_DESSOUS = 12


def _au_bout(titre: str, libelle: str = "") -> dict | None:
    """La longueur qu'une ligne donne en dernier, pour ce qu'elle nomme et pour rien d'autre : « 2.1 Moyens humains : 2 pages maximum »,
    mais pas « Moyens humains (CV d'une page maximum) ». Sans ``libelle``, la ligne ne dit qu'elle : « Limité à 2 pages »."""
    t = Texte(titre)
    trouvees = list(islice(_PAGES.finditer(t.plie), 20))
    if not trouvees:
        return None
    m = next((m for m in trouvees if _NOMBRE_AVANT.search(_UNE.sub("1", " ".join(t.plie[:m.start()].split())))), trouvees[-1])
    avant, _, apres = f"{_UNE.sub('1 ', t.plie[:m.start()])}\0{t.plie[m.end():]}".partition("\0")
    entiere, sans, avec = _comptes(f"{' '.join(avant.split())} \0 {' '.join(apres.split())}")
    avant, _, apres = (" ".join(x.split()) for x in entiere.partition("\0"))
    lue = _longueur(avant, m.group(0), apres) or (_Longueur(_valeur(n["n"]), bool(_CONSEIL.search(apres)), True, avant[:n.start()])
                                                  if _NU.search(avant) and (n := _NOMBRE_AVANT.search(avant)) and not n["rang"] else None)
    if lue is None or not 1 <= lue.pages <= PAGES_MAX or not (_FIN_DU_TITRE.fullmatch(apres) or _NOMBRE_DE.search(avant)):
        return None
    clause = _ENTRE_PARENTHESES.search(avant) or _CLAUSE.match(avant) if libelle else None
    if clause is None:
        dit = _NUMERO.sub("", lue.devant, count=1).strip()
        propre = libelle and dit == fond(libelle) or _CE_CHAPITRE.match(dit) or _UN_MORCEAU_BORNE.match(dit) or _sujet(dit, apres, False) in ("seul", "sans")
    else:
        dit = clause.group(0)[1:] if clause.re is _ENTRE_PARENTHESES else avant[clause.end():]
        propre = _CE_CHAPITRE.match(dit) or _sujet(_NOMBRE_AVANT.sub("", dit).rstrip(" ("), apres, False) in ("seul", "sans")
    if not propre:
        return None
    return {"pages": lue.pages, "sans": sorted(sans), "avec": sorted(avec), "conseil": lue.conseil, "precision": _precision(sans, avec)}


def _par_morceau(titre: str) -> dict | None:
    """La somme de celles que le titre donne à chacun de ses morceaux, tous limités : « (effectifs > 1 page max. / matériels > 3 pages max.) »."""
    for m in _PAR_MORCEAU.finditer(titre):
        morceaux = [_au_bout(morceau, morceau) for morceau in re.split("[/;]", m[1])]
        if all(morceaux):
            return {"pages": sum(lue["pages"] for lue in morceaux), "sans": sorted({x for lue in morceaux for x in lue["sans"]}),
                    "avec": sorted({x for lue in morceaux for x in lue["avec"]}), "conseil": all(lue["conseil"] for lue in morceaux),
                    "precision": ""}
    return None


def _son_titre(texte: str, libelle: str) -> str:
    """Depuis ce titre, écrit en dernier : l'extrait d'un titre court commence à celui d'avant."""
    debuts = list(re.finditer(r"\W+".join(re.findall(r"\w+", fond(libelle))[:6]), fond(texte)))
    return texte[debuts[-1].start():] if debuts else ""


def _de_ce_document(partie: dict) -> dict | None:
    """« Le document (10 pages A4 max) présentera la méthodologie », première ligne sous le titre."""
    t = Texte((partie.get("details") or "").split("\n")[0])
    lue = next(iter(_lues(t, False, True)), None) if _LE_DOCUMENT.match(t.plie) else None
    return lue and {"pages": lue.pages, "sans": sorted(lue.sans), "avec": sorted(lue.avec), "conseil": lue.conseil, "precision": _precision(lue.sans, lue.avec),
                    "source": {**partie["source"], "extrait": _extrait(t, lue)[:MAX_EXTRAIT]}}


# « 3.1 PASSIF », et dans la même case « Note de motivation (1 A4 maximum) : compétences, moyens » : cette note est toute la réponse
_TOUTE_LA_REPONSE = re.compile(r"\W*(?:une? )?(?:note|fiche|lettre|document|texte|presentation)\b([^.:;()\n]{0,120})\([^()\n]{0,40}\)(?=\s*:)")


def _du_chapitre(partie: dict) -> dict | None:
    """Celle que dit son titre, ou une ligne qui ne dit qu'elle, dessous. Deux lignes, ou des sous-rubriques : on ne sait plus de quoi."""
    source, details = partie["source"], (partie.get("details") or "").split("\n")
    if source.get("type") == "exigence":                          # les mots de l'analyse, pas ceux d'un titre
        return None
    libelle = partie["libelle"].removesuffix("…")
    if lue := next(filter(None, (_par_morceau(titre) or _au_bout(titre, libelle)
                                 for titre in (_son_titre(ecrit, libelle) for ecrit in (source.get("extrait") or "", details[0])))), None):
        return {**lue, "source": source}
    if partie.get("case") and (note := _TOUTE_LA_REPONSE.match(fond(details[0]))) and (lue := _au_bout(ecrite := details[0][:note.end()], details[0][:note.end(1)])):
        return {**lue, "source": {**source, "extrait": ecrite[:MAX_EXTRAIT]}}
    dessous = [] if partie.get("sous") else [(ligne, lue) for ligne in details[:_LIGNES_DESSOUS] if (lue := _au_bout(ligne))]
    return {**dessous[0][1], "source": {**source, "extrait": dessous[0][0][:MAX_EXTRAIT]}} if len(dessous) == 1 else None


_D_UN_ENSEMBLE = re.compile(rf"\W*{_ENTREE}(?:(?:cette|cet?|la|le) )?(?:partie|critere|volet|theme)\b")


def _de_l_ensemble(ligne: str) -> dict | None:
    """« Partie limitée à 2 pages dans le mémoire (annexes comprises). », écrite seule sous les titres qu'elle borne."""
    t = Texte(ligne)
    if not (_UN_MORCEAU_BORNE.match(t.plie) or _CE_CHAPITRE.match(t.plie)) or not (m := _PAGES.search(t.plie)):
        return None
    fin = fin_de_phrase(t, m.end())
    entiere, sans, avec = _comptes(" ".join(f"{t.plie[:m.start()]} \0 {t.plie[m.end():fin]}".split()))
    avant, _, apres = (" ".join(x.split()) for x in entiere.partition("\0"))
    lue = _longueur(avant, m.group(0), apres)
    return {"pages": lue.pages, "sans": sorted(sans), "avec": sorted(avec), "conseil": lue.conseil, "precision": _precision(sans, avec),
            "extrait": ligne[:fin].strip()[:MAX_EXTRAIT]} if lue and 1 <= lue.pages <= PAGES_MAX else None


def _des_ensembles(ensembles: Iterable[dict]) -> Iterable[dict]:
    """Celles qu'une ligne donne aux titres qui la précèdent : à tous ceux du critère si elle dit « partie », au dernier si elle dit « chapitre »
    ou si elle ne laissait pas une demi-page à chacun."""
    for e in ensembles:
        if lue := _de_l_ensemble(e["ligne"]):
            siens = e["chapitres"] if _D_UN_ENSEMBLE.match(fond(e["ligne"])) and 2 * lue["pages"] >= len(e["chapitres"]) else e["chapitres"][-1:]
            source = {**e["source"], "extrait": lue.pop("extrait")}
            yield {**lue, "nom": e["nom"] if len(siens) > 1 else e["dernier"], "chapitres": siens, "source": source}


def limite_par_chapitre(parties: Iterable[dict], nommer: Callable[[str], str] = str, ensembles: Iterable[dict] = ()) -> dict | None:
    """La longueur que l'acheteur fixe à certains chapitres : « 2.1 Moyens humains : 2 pages maximum ». Les autres restent libres. Rendue comme `limite_de_pages` : ``fichiers`` a une entrée par chapitre limité, ``pages`` en
    fait le total, et ``chapitres`` (``[{id, nom, pages}]``) dit à l'écran qu'elle ne vaut pas pour le tout.

    ``parties`` : celles de la liste qui donne le plan (`parties_annoncees.listes_du_memoire`) ; ``nommer`` : le titre court de l'une ;
    ``ensembles`` : les lignes qui en bornent plusieurs à la fois (`trame_des_notes`), ``{ligne, chapitres, nom, dernier, source}``."""
    parties = list(parties)
    documents = {p["id"]: lue for p in parties if p["source"].get("type") != "exigence" and (lue := _de_ce_document(p))}
    limites = [{**lue, "nom": nommer(p["libelle"]), "chapitres": [p["id"]]} for p in parties
               if (lue := _du_chapitre(p) or (documents.get(p["id"]) if len(documents) > 1 else None))]
    dites = {c for l in limites for c in l["chapitres"]}
    limites += [l for l in _des_ensembles(ensembles) if not dites.intersection(l["chapitres"])]
    return _des_chapitres(limites) if limites else None


def avec_celle_du_tout(chapitres: dict | None, du_tout: dict | None) -> dict | None:
    """« 25 pages maximum » au règlement, « 10 pages » sous deux chapitres du cadre et « 5 pages » sous un troisième : les deux tiennent. Celle
    de tout le mémoire va sous ``en_tout``, et ``pages`` est la sienne. Les fichiers à remplir ensemble ont déjà chacun la leur. Plus petite que
    la somme des chapitres du même document, ce n'est que celle de l'un d'eux, mal lue."""
    if not chapitres or not du_tout or du_tout.get("fichiers"):
        return du_tout or chapitres
    if du_tout["pages"] < chapitres["pages"] and (du_tout["source"] or {}).get("document") == (chapitres["source"] or {}).get("document"):
        return chapitres
    return {**chapitres, "pages": du_tout["pages"], "en_tout": du_tout}


def _des_chapitres(limites: list[dict]) -> dict:
    return {"pages": sum(f["pages"] for f in limites), "sans": [], "avec": sorted({terme for f in limites for terme in f["avec"]}),
            "conseil": all(f["conseil"] for f in limites), "precision": "", "source": limites[0]["source"], "fichiers": limites,
            "chapitres": [{"id": f["chapitres"][0], "nom": f["nom"], "pages": f["pages"], "avec": f["chapitres"][1:]} for f in limites]}


def pour_ces_chapitres(limite: dict | None, presents: Collection[str]) -> dict | None:
    """La même, sans les chapitres que ce mémoire n'a pas ; celle de tout le mémoire, ou None, quand il n'en a aucun."""
    if not limite or not limite.get("chapitres"):
        return limite
    siens = [{**f, "chapitres": restent} for f in limite["fichiers"] if (restent := [c for c in f["chapitres"] if c in presents])]
    return avec_celle_du_tout(_des_chapitres(siens) if siens else None, limite.get("en_tout"))


def chapitres_limites(limite: dict | None) -> list[str]:
    """Ceux qui ont chacun leur limite : l'export les commence en haut d'une page, pour qu'elle se vérifie d'un coup d'œil."""
    return [c["id"] for c in (limite or {}).get("chapitres") or []]


_FIN_DE_LIGNE = re.compile(r"[^\n]{0,60}(?!\S)")


def _extrait(t: Texte, lue: _Lue) -> str:
    """La phrase lue. Trop longue (un tableau de pièces sans ponctuation), la ligne du nombre de pages et ce qui la précède : il doit s'y lire."""
    if len(" ".join(t.brut[lue.debut:lue.dit].split())) <= MAX_EXTRAIT:
        return " ".join(t.brut[lue.debut:lue.fin].split())[:MAX_EXTRAIT]
    ligne = _FIN_DE_LIGNE.match(t.brut, lue.dit, lue.fin)
    return " ".join(t.brut[lue.debut:ligne.end() if ligne else lue.dit].split())[-MAX_EXTRAIT:].partition(" ")[2]


def _dite(t: Texte, e: dict, retenue: _Lue) -> dict:
    extrait = _extrait(t, retenue)
    return {"pages": retenue.pages, "sans": sorted(retenue.sans), "avec": sorted(retenue.avec), "conseil": retenue.conseil,
            "precision": _precision(retenue.sans, retenue.avec),
            "source": {**source, "extrait": source.get("extrait") or extrait} if (source := e.get("source")) else None}


def fixe_une_longueur(texte: str) -> bool:
    """Cette exigence dit combien de pages, de quoi que ce soit : une règle de forme, pas un contenu."""
    t = Texte(texte[:5_000])
    for m in islice(_PAGES.finditer(t.plie), 20):
        debut, fin = debut_de_phrase(t, m.start(), FIN_FORTE), fin_de_phrase(t, m.end())
        lue = _longueur(" ".join(t.plie[debut:m.start()].split()), m.group(0), " ".join(t.plie[m.end():fin].split()))
        if lue and lue.ferme:
            return True
    return False
