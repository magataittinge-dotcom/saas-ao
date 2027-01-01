"""Un tableau de prix à remplir, quand l'acheteur en demande un sans donner de trame.

Une petite commune demande souvent un « devis détaillé valant DPGF » et ne joint aucun tableau. Les lignes viennent alors des articles de son
cahier des charges, dans son ordre et avec ses mots : les chapitres qui se disent « description des ouvrages » (ou des travaux) ; sans eux, et
si le cahier n'est qu'à ce lot, tous, sauf les généralités. Une quantité n'est reprise que si l'article la dit telle (« Surface indicative : 110 m² ») et n'en dit qu'une. Ce
qui se dit en option se chiffre à part, hors du total. Aucun prix, aucun taux de TVA : ce sont ceux de l'entreprise. Dans le doute, pas de
ligne : le tableau sort avec des lignes vides.

Module pur : ni base, ni fichier, ni modèle."""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from itertools import groupby, pairwise
from typing import NamedTuple

from models.project import types_portant
from services.ai.cahier_des_lots import chapitre_du_lot, separer
from services.ai.dtu_autorises import LotCible
from services.document_tagger import d_un_seul_lot
from services.listes_texte import fond
from services.lots_cites import lots_cites

_TITRE = re.compile(
    r"^[ \t]{0,12}(?:[a-z\d]{1,2}\)[ \t]{1,3})?(?:(?P<mot>chapitre|article|art\.|titre|partie)\s{1,3})?(?P<rang>\d{1,2}(?:[.\-]\d{1,2}){0,5})[ \t]{0,3}[.)]?[ \t]{0,3}"
    r"(?:[-–—:][ \t]{0,3})?(?P<titre>[^\W\d_][^\n]{2,150})$", re.IGNORECASE | re.MULTILINE)
_DECRIT = re.compile(r"\b(?:descripti(?:on|f)s?|designations?)\b(?! d\w* limites?\b)(?:\s+\w+){0,2}?\s+(?:des?|du|d)\b.{0,12}\b(?:ouvrages?|travaux|prestations?)\b")
# Un article qui ne décrit aucun ouvrage se reconnaît à son premier mot : « massifs d'éclairage (interface lot 2) » en est un. Dans le doute, il reste.
_GENERAL = re.compile(
    r"(?:(?:les?|la|l)\s)?(?:generalites?|limites?|textes?|normes?|normalisations?|reglementations?|documents?|objets?|exigences?|prescriptions?|qualites?|"
    r"etendues?|principes?|hypotheses?|remarques?|nota|consistance|presentation|preambule|definitions?|conditions|obligations?|responsabilites?|garanties?|"
    r"receptions?|references?|rappels?|particularites?|classements?|situation climatique|contexte|coordination|interfaces?|phasage|delais?|planning|sommaire|loi|regles?|connaissances?|conformites?|decompositions?|zones? d|bases? d\w+ calculs?|"
    r"prestations? a la charge|dispositions?|diagnostics?|sujetions?|provenances?|specifications?|comptes? prorata|tenue de chantier|prise de possession)\b")
# Ce qu'un article dit de son ouvrage, sous un titre à lui : l'ouvrage est au-dessus.
_ATTRIBUT = re.compile(
    r"(?:localisations?|emplacements?|situations?|mise en (?:oeuvre|œuvre)|pose|fixations?|mode de metre|metres?|unites?|descripti(?:on|f)s?(?: techniques?)?(?: detaillee?s?)?(?: d\w+ (?:ouvrages?|travaux|prestations?))?(?: et localisations?)?|caracteristiques?.*|"
    r"materiaux|materiels?|finitions?|dimensions?|composition|nature|performances?|entretien|execution|support|essais?|controles?|marque|type|teintes?|coloris|"
    r"quincailleries?|accessoires|fourniture|dosages?|epaisseurs?)\s*:?")
# « Les durées et temps de travail déterminés en application de l'article R. 4412-118 », « Deux visites seront prévues » : la liste numérotée de ce
# qu'un plan de retrait contient ou de ce que l'entreprise doit, pas celle des ouvrages.
_PHRASE = re.compile(r"(?:les?|la|l'|une?|des|chaque|tou(?:s|tes?)|etre)[ ].{56,}|l'.{58,}|.*\b(?:devr(?:a|ont)|doi(?:t|vent)|ser(?:a|ont))\b.*", re.DOTALL)
_EN_OPTION = re.compile(r"\b(?:options?|optionnel(?:le)?s?|pse|variantes?|prestations?(?:\(s\))? supp?lementaires?)\b")
_QUANTITE = re.compile(
    r"\b(?:surface|lin[ée]aire|quantit[ée]|volume|longueur|nombre)s?(?:\s+(?:indicati\w+|estim[ée]e?s?|pr[ée]visionnel\w*|approximati\w+|totale?s?|environ)){0,2}\s*:\s*"
    r"(?:environ\s+)?(?P<n>\d{1,3}(?:[ \u00a0]\d{3})+|\d{1,6})(?P<d>[.,]\d{1,3})?\s*(?P<u>m2|m²|m3|m³|ml|m|u|ens|kg|t|ha)(?![\w²³])", re.IGNORECASE)
_UNITES = {"m2": "m²", "m3": "m³", "u": "U", "ens": "Ens"}
_SAUT = 4                     # « 4.3 » puis « 4.5 » : l'acheteur a retiré un article
LIGNES_MAX, _LIGNES_MIN = 300, 4


_CAHIERS = types_portant("cctp")


class Ligne(NamedTuple):
    numero: str
    titre: str
    section: bool             # un titre au-dessus d'autres lignes : rien à chiffrer
    option: bool
    quantite: float | None = None
    unite: str | None = None


class _Article(NamedTuple):
    rang: tuple[int, ...]
    numero: str
    titre: str
    debut: int
    fin: int
    chapitre: int             # combien de « CHAPITRE » avant lui : leurs articles repartent de 1
    revient: bool             # le même numéro et le même titre ailleurs, hors du sommaire


def lignes_du_lot(pieces: Iterable, cible: LotCible | None) -> list[Ligne]:
    """Les ouvrages que décrivent les cahiers des charges du lot, sous leurs titres ; vide si rien n'est sûr. Un cahier qui n'est qu'à lui passe avant
    un cahier de tous, et deux cahiers de tous qui décrivent des ouvrages sont peut-être ceux d'autres lots, mal rangés."""
    lus: dict[bool, list[list[Ligne]]] = {True: [], False: []}
    for piece in separer(pieces, cible):
        if piece.type not in _CAHIERS or not (texte := piece.extracted_text or ""):
            continue
        au_lot = d_un_seul_lot(piece.related_lots)
        chapitre, numero = chapitre_du_lot(texte, cible), cible and cible.numero
        # son chapitre dans un cahier de tous ; dans le sien, ce chapitre peut n'en être que le début, ou ce qui suit une page de garde trompeuse
        textes = [texte[slice(*chapitre)]] if chapitre else []
        textes += [texte] if au_lot or not chapitre else []
        for tout in (False, True) if au_lot else (False,):
            if lignes := max((lignes_du_cahier(t, numero, tout) for t in textes), key=len):
                lus[au_lot].append(lignes)
                break
    lignes = [ligne for du_cahier in lus[True] for ligne in du_cahier] or (lus[False][0] if len(lus[False]) == 1 else [])
    ouvrages = [ligne for ligne in lignes if not ligne.section]
    if 3 * sum(_PHRASE.fullmatch(fond(ligne.titre)) is not None for ligne in ouvrages) > len(ouvrages):
        return []
    return lignes if _LIGNES_MIN <= len(ouvrages) and len(lignes) <= LIGNES_MAX else []


def options_non_decrites(lignes: Iterable[Ligne], dites: Iterable[str]) -> list[str]:
    """Des options que le règlement nomme, celles qu'aucun article ne décrit : « Parking Nord (option) » est « Réfection parking Nord »."""
    decrites = [mots for ligne in lignes if ligne.option and (mots := _mots(ligne.titre))]
    return [dite for dite in dict.fromkeys(dites) if not any(mots <= _mots(dite) or _mots(dite) <= mots for mots in decrites)]


def _mots(texte: str) -> frozenset[str]:
    return frozenset(mot for mot in re.findall(r"[a-z\d]{3,}", fond(texte)) if not _EN_OPTION.fullmatch(mot) and mot not in _MOTS_VIDES)


_MOTS_VIDES = frozenset({"les", "des", "aux", "pour", "sur", "par", "avec", "sans", "sous", "dans"})


def lignes_du_cahier(texte: str, lot: str | None = None, tout: bool = False) -> list[Ligne]:
    """Celles d'un seul cahier. ``lot`` : le numéro du lot, « 2 ». ``tout`` : aucun chapitre ne se dit « description des ouvrages », et le cahier
    n'est qu'à ce lot ; ce qui n'est pas une généralité est un ouvrage."""
    articles, parties, fin = _articles(texte), [], -1
    decrivent = [i for i, a in enumerate(articles) if _DECRIT.search(fond(a.titre)) and not ((cites := lots_cites(a.titre)) and lot and lot not in cites)]
    if len({(articles[i].numero, fond(articles[i].titre)) for i in decrivent}) < len(decrivent):
        return []                                # le même chapitre, lot après lot : rien ne dit lequel est le nôtre (ses articles : `revient`)
    for i in decrivent:
        article = articles[i]
        if i <= fin:
            continue
        dedans = [a for a in articles[i + 1:] if a.chapitre == article.chapitre and (not article.rang or a.rang[:len(article.rang)] == article.rang)]
        if dedans:
            fin = articles.index(dedans[-1])
            parties.append((article, dedans))
    if not decrivent and tout:
        for _, du_chapitre in groupby(articles, key=lambda a: a.chapitre):
            premier, *autres = du_chapitre
            if premier.rang:
                parties.append((None, [premier, *autres]))
            elif not _GENERAL.match(fond(premier.titre)):
                parties.append((premier, autres))
    if any(2 * sum(a.revient for a in dedans) > len(dedans) for _, dedans in parties):
        return []
    lues = [(titre, lignes) for titre, dedans in parties if (lignes := _en_lignes(texte, dedans))]
    return [ligne for titre, lignes in lues
            for ligne in (*([Ligne(titre.numero, titre.titre, True, False)] if titre and len(lues) > 1 else []), *lignes)]


def _articles(texte: str) -> list[_Article]:
    """Les titres numérotés, dans l'ordre : ni ceux du sommaire quand ils reviennent plus bas, ni « 12 rue des Lilas », ni « 35 cm de sol fini »,
    qui ne suivent pas le titre d'avant."""
    sommaires = _sommaires(texte)
    trouves = [m for m in _TITRE.finditer(texte) if not any(debut <= m.start() < fin for debut, fin in sommaires)]
    derniers = {_cle(m): i for i, m in enumerate(trouves)}
    sommaire = _au_sommaire(texte, trouves)
    combien = Counter(_cle(m) for i, m in enumerate(trouves) if i not in sommaire)
    gardes: list[tuple[re.Match[str], tuple[int, ...], int]] = []
    ouvert: tuple[int, ...] = ()
    chapitre = 0
    for i, m in enumerate(trouves):
        rang, mot = tuple(int(n) for n in re.split(r"[.\-]", m["rang"])), (m["mot"] or "").lower()
        if i in sommaire and derniers[_cle(m)] != i or not _est_un_titre(m["titre"], rang, mot):
            continue
        if mot and not mot.startswith("art"):
            chapitre, ouvert = chapitre + 1, ()
            gardes.append((m, (), chapitre))
        elif _suit(rang, ouvert) or mot and len(rang) == 1 or rang == ouvert and len(rang) > 1 and _cle(m) != _cle(gardes[-1][0]):    # deux « 1.2.2 »
            ouvert = rang
            gardes.append((m, rang, chapitre))
    titres = [_entier(texte, m) for m, _, _ in gardes]
    pages = [int(fin[1]) for titre in titres if (fin := _PAGE.search(titre))]
    if len(pages) > max(2, len(titres) // 2) and sum(a <= b for a, b in pairwise(pages)) > 0.9 * (len(pages) - 1):     # ses titres ne sont
        titres = [_PAGE.sub("", titre) for titre in titres]                                                            # numérotés qu'au sommaire
    fins = [m.start() for m, _, _ in gardes[1:]] + [len(texte)]
    return [_Article(rang, m["rang"], titre, m.end(), fin, dans, combien[_cle(m)] > 1) for (m, rang, dans), titre, fin in zip(gardes, titres, fins)]


_MENE_A_UNE_PAGE = re.compile(r"(?:[._]{3,}|…)[\s._…]*(?:[Pp]ages?[ \t]*)?\d{0,3}[ \t]*$|^[ \t]*\d[\d.]*[ \t].{3,150}(?:\t|[ \u00a0]{3,})\d{1,3}[ \t]*$", re.MULTILINE)
_D_UN_MEME_SOMMAIRE = 1_500   # signes entre deux de ses lignes : des titres longs, un haut de page
_PAGE = re.compile(r"[\s._…]+(\d{1,3})$")
_A_LA_SUITE, _ENTRE_DEUX = 3, 90               # titres l'un sous l'autre, sans rien entre eux que la fin d'un titre long
_DEBUT_DU_TITRE = 24


def _sommaires(texte: str) -> list[tuple[int, int]]:
    """Où sont les lignes qui mènent à une page (« 6.4 Désignation des ouvrages ……… 12 »), avec la ligne d'avant : le début d'un titre long."""
    zones: list[tuple[int, int, int]] = []
    for m in _MENE_A_UNE_PAGE.finditer(texte):
        debut = texte.rfind("\n", 0, max(0, texte.rfind("\n", 0, m.start()))) + 1
        combien = 1
        if zones and m.start() - zones[-1][1] < _D_UN_MEME_SOMMAIRE:
            debut, _, avant = zones.pop()
            combien += avant
        zones.append((debut, m.end(), combien))
    return [(debut, fin) for debut, fin, combien in zones if combien >= _A_LA_SUITE]      # « Fournisseur : …… » n'en est pas un


def _au_sommaire(texte: str, trouves: list[re.Match[str]]) -> set[int]:
    """Des titres l'un sous l'autre : entre la plupart, rien qu'un numéro de page. Des articles d'une ligne n'en sont pas."""
    debut, dedans, vides = 0, set(), 0
    for i in range(1, len(trouves) + 1):
        entre = texte[trouves[i - 1].end():trouves[i].start()] if i < len(trouves) else None
        if entre is None or len(entre) > _ENTRE_DEUX:
            dedans |= set(range(debut, i)) if i - debut >= _A_LA_SUITE and 2 * vides > i - debut - 1 else set()
            debut, vides = i, 0
        else:
            vides += not re.search(r"[^\W\d_]", entre)
    return dedans


def _cle(m: re.Match[str]) -> tuple[str, str]:
    """Un titre long va à la ligne, pas au même mot au sommaire et dans le texte : ses premiers mots suffisent."""
    return m["rang"], fond(" ".join(_PAGE.sub("", m["titre"].rstrip()).split()))[:_DEBUT_DU_TITRE]


def _entier(texte: str, m: re.Match[str]) -> str:
    """Un titre qui va à la ligne, avec sa suite : elle commence par une minuscule."""
    titre = m["titre"].strip()
    suite = texte[m.end() + 1:m.end() + 1 + _SUITE_MAX].split("\n")[0].strip()
    if len(titre) > _TITRE_LONG and titre[-1] not in ".:;" and suite[:1].islower():
        titre = f"{titre} {suite}"
    return _LOCALISATION.sub("", " ".join(titre.split())).rstrip(" :.;,")


_TITRE_LONG, _SUITE_MAX = 50, 120
_LOCALISATION = re.compile(r"\s+Localisation\s*:?\s*$")


_DANS_UNE_RUE = re.compile(r"(?:bis|ter|quater)\b", re.IGNORECASE)      # « 2 bis, avenue des Lilas »


def _est_un_titre(titre: str, rang: tuple[int, ...], mot: str) -> bool:
    titre = titre.strip()
    if len(titre) > 60 and titre[-1] in ".;," or _DANS_UNE_RUE.match(titre):
        return False
    return bool(mot) or len(rang) > 1 or titre[0].isupper() and not titre.endswith((".", ";", ","))


def _suit(rang: tuple[int, ...], ouvert: tuple[int, ...]) -> bool:
    """« 4.3 », « 4.5 » ou « 5 » suivent « 4.2 », comme « 4.2.1 » ; « 1 » et « 35 » non. Le premier titre est cru."""
    if not ouvert:
        return rang[-1] <= _SAUT
    i = next((i for i, (a, b) in enumerate(zip(rang, ouvert)) if a != b), min(len(rang), len(ouvert)))
    if i == len(rang):
        return False
    return 0 < rang[i] - (ouvert[i] if i < len(ouvert) else 0) <= _SAUT and all(n <= _SAUT for n in rang[i + 1:])


def _en_lignes(texte: str, articles: list[_Article]) -> list[Ligne]:
    gardes: list[_Article] = []
    ecarte: tuple[int, ...] | None = None
    for a in articles:
        if ecarte is not None and a.rang[:len(ecarte)] == ecarte:
            continue
        ecarte = None
        dit = fond(a.titre)
        if _GENERAL.match(dit):
            ecarte = a.rang
            continue
        if _ATTRIBUT.fullmatch(dit) and len(a.rang) > 1:
            continue
        gardes.append(a)
    sortie: list[Ligne] = []
    en_option: list[tuple[int, ...]] = []
    for a, suivant in zip(gardes, [*gardes[1:], None]):
        section = suivant is not None and len(suivant.rang) > len(a.rang) and suivant.rang[:len(a.rang)] == a.rang
        if _EN_OPTION.search(fond(a.titre)):
            en_option.append(a.rang)
        option = any(a.rang[:len(rang)] == rang for rang in en_option)
        quantite, unite = (None, None) if section else _quantite(texte[a.debut:a.fin], a.titre)
        sortie.append(Ligne(a.numero, a.titre, section, option, quantite, unite))
    return sortie


def _quantite(article: str, titre: str) -> tuple[float | None, str | None]:
    """Celle que l'article dit être la sienne, s'il n'en dit qu'une."""
    dites = {(m["n"] + (m["d"] or ""), fond(m["u"])) for m in _QUANTITE.finditer(f"{titre}\n{article}")}
    if len(dites) != 1:
        return None, None
    (nombre, unite), = dites
    return float(re.sub(r"[ \u00a0]", "", nombre).replace(",", ".")), _UNITES.get(unite, unite)
