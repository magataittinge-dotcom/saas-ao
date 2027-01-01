"""Un cahier des charges de tous les lots en un seul fichier, ramené au lot choisi.

Un CCTP de deux cent quarante pages réunit parfois les prescriptions communes et les clauses de dix lots. Lu en entier pour un seul, il coûte
dix fois trop, noie ses clauses sous celles des autres, et leur prête les siennes. Ses pages disent souvent leur lot : la ligne qui revient en
haut ou en bas de chacune (« CCTP DCE LOT 10 VRD et espaces verts »). Il se lit alors en deux pièces : les pages du lot, suivies de ce que les
clauses des autres mettent à sa charge (« regards en sorties de façades à la charge du lot VRD », « chaque entreprise trie ses déchets »), et
les pages d'aucun lot. D'autres cahiers n'ont que le titre de chaque partie, en haut d'une page (« LOT 3 AGENCEMENT ») : ils se partagent de
même quand tous les lots du règlement y ont le leur, un seul chacun et dans l'ordre. L'électricien et le plombier ont parfois leur propre
cahier, à côté de celui qui réunit les autres : ils n'en lisent alors que les pages communes et ce que les autres mettent à leur charge. Ce
cahier est parfois recopié à la fin du grand, sans dire son lot ailleurs qu'à sa couverture.

Dans le doute, le cahier entier : un lot oublié ne se verrait pas. Module pur : ni base, ni fichier, ni modèle."""
from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from itertools import groupby
from typing import Any, NamedTuple, Optional

from models.project import types_portant
from services.ai.dtu_autorises import LotCible, _mots
from services.document_tagger import est_commune, rattache_au_lot
from services.lots_cites import lots_cites
from services.titre_de_piece import PAGE

_LONG = 60_000                  # signes : un cahier plus court se lit d'un coup, en entier
_EN_HAUT, _EN_BAS = 8, 4        # lignes d'une page où se lit celle qui revient
_LIGNE_MAX = 160
_PREMIERES_PAGES = 3            # une couverture, un sommaire : le lot d'une suite de pages s'y annonce
_LOT_DIT = re.compile(r"\blots?\b[\s\"«»“”'’:°n(-]{0,6}(?P<suite>\w[^\n;:]{0,60})", re.IGNORECASE)
_MOTS_DU_LOT = 5                # « lot Voirie Réseaux Divers et espaces verts »
_AVANT, _APRES = 250, 500       # signes autour d'une mention : la phrase, et la liste qu'elle annonce
_AILLEURS_MAX = 25_000
_AILLEURS = ("=== CE QUE LES CLAUSES DES AUTRES LOTS DISENT DU LOT {}{} (même pièce ; « le présent lot » y désigne l'autre lot : n'en retiens "
             "que ce qui revient au lot {}, ou ce qui le touche) ===")
_DE_TOUS = re.compile(r"\b(?:tous les lots|chaque lot|toutes les entreprises|chaque entreprise|ensemble (?:du chantier|des (?:lots|entreprises|corps d['’ ]?[ée]tats?)))\b",
                      re.IGNORECASE)
# « LOT 2- MENUISERIES EXTERIEURES / MOB », « Lot - CLOISONS SECHES / », le titre d'une partie ; pas la ligne d'un sommaire, qui finit par sa page
_TITRE = re.compile(r"lots?\b\s*(?:n\s*[°ºo]\s*)?(?P<numero>\d{1,2}[a-z]?\b)?[\s:.–—-]*(?P<nom>[^\W\d].*)", re.IGNORECASE)
_AU_SOMMAIRE = re.compile(r"(?:\.{3,}|…|\t|\s{3,})\s*\d+\s*$|\.{4,}")
_ANNEXE = re.compile(r"annexes?\b", re.IGNORECASE)
# « 4.7 LOT N°08 – VENTILATION » dans une notice ou un rapport ; son chapitre va jusqu'au lot suivant, ou au chapitre 5
_CHAPITRE = re.compile(r"^[ \t]{0,8}(?:(?P<rang>\d{1,2}(?:\.\d{1,2}){0,3})[.)]?[ \t]{1,3})?(?P<titre>(?:lots?\b|[^\W\d_])[^\n]{1,140})$", re.IGNORECASE | re.MULTILINE)
_LOT_SEUL = re.compile(r"lots?\b\W*(?:n\W*)?\d{1,2}[a-z]?\W*", re.IGNORECASE)
_CHAPITRE_MIN = 1_000           # plus court, c'est la liste des lots ou une ligne de tableau


class _Partage(NamedTuple):
    commun: str
    du_lot: str


class _Part:
    """Une partie d'une pièce, qui se lit comme elle."""

    def __init__(self, piece: Any, texte: str, lots: list[str]) -> None:
        self._piece, self.extracted_text, self.related_lots = piece, texte, lots

    def __getattr__(self, nom: str) -> Any:
        return getattr(self._piece, nom)


def separer(pieces: Iterable, cible: Optional[LotCible]) -> list:
    """Les pièces du dossier, chaque cahier de tous les lots remplacé par les pages de ce lot, puis par celles d'aucun (rangées comme une
    pièce du lot 00)."""
    rendues, pieces = [], list(pieces)
    le_sien = [p for p in pieces if cible and p.type in types_portant("cctp") and list(p.related_lots or []) == [cible.numero]]
    for piece in pieces:
        partage = _partager(piece, cible, le_sien)
        if partage is None:
            rendues.append(piece)
        elif partage.du_lot:
            rendues.append(_Part(piece, partage.du_lot, [cible.numero]))
        if partage and partage.commun:
            rendues.append(_Part(piece, partage.commun, ["0"]))
    return rendues


def _partager(piece: Any, cible: Optional[LotCible], le_sien: list) -> Optional[_Partage]:
    texte = getattr(piece, "extracted_text", None) or ""
    if cible is None or not cible.autres or len(texte) < _LONG or piece.type not in types_portant("cctp") or not est_commune(piece.related_lots):
        return None
    pages = texte.split(PAGE)
    lots, de_tous = _lots_des_pages(pages, [cible.numero, *(numero for numero, _nom in cible.autres)]), False
    sans_lui = le_sien and 2 * len(set(filter(None, lots))) > len(cible.autres)       # la plupart des autres lots y ont leurs pages
    if cible.numero not in lots and not sans_lui:
        lots, de_tous = _lots_des_parties(pages, {cible.numero: cible.designation, **dict(cible.autres)}), True
        if cible.numero not in lots:
            return None
    # Un cahier qui n'a que des titres range aussi dans la partie d'un lot ce qui vaut pour tous (« travaux communs à l'ensemble du chantier »).
    deja = {_sans_blancs(page) for p in le_sien for page in (p.extracted_text or "").split(PAGE)}          # recopiée, une page se lit dans son cahier
    siennes = [page for page, lot in zip(pages, lots) if lot == cible.numero and _sans_blancs(page) not in deja]
    ailleurs = _a_sa_charge(pages, lots, cible, de_tous)
    if ailleurs:
        siennes += [_AILLEURS.format(cible.numero, ", OU DE TOUS" if de_tous else "", cible.numero), *ailleurs]
    return _Partage(PAGE.join(page for page, lot in zip(pages, lots) if lot is None).strip("\n"), PAGE.join(siennes))


# ─── Le lot de chaque page ────────────────────────────────────────────────────

def _sans_blancs(page: str) -> str:
    return "".join(page.split())


def _lots_des_pages(pages: list[str], numeros: list[str]) -> list[Optional[str]]:
    """Le lot que dit la ligne qui revient au bord de chaque page, ou None. Aucun si les pages d'un même lot ne se suivent pas : ce qui
    revient n'est alors pas le titre d'une partie."""
    bords = [_bords(page, numeros) for page in pages]
    lots: list[Optional[str]] = []
    for n, siens in enumerate(bords):
        voisins = (bords[n - 1] if n else set()) | (bords[n + 1] if n + 1 < len(bords) else set())
        dits = {lot for lot, _ligne in siens & voisins}
        lots.append(dits.pop() if len(dits) == 1 else None)
    suites = list(_suites(lots))
    for (avant, _, fin), (_rien, debut, apres), (suivant, _, _) in zip(suites, suites[1:], suites[2:]):
        if _rien is None and avant and suivant:
            lots[debut:apres] = [avant if avant == suivant else _annonce(pages[fin:apres], avant, suivant, numeros)] * (apres - debut)
    nommes = [lot for lot, _, _ in _suites(lots) if lot]
    return _finir(lots, pages, numeros) if len(nommes) == len(set(nommes)) > 1 else [None] * len(pages)


def _finir(lots: list[Optional[str]], pages: list[str], numeros: list[str]) -> list[Optional[str]]:
    """Les mêmes, avec les cahiers qui suivent le dernier lot et ne disent le leur qu'à leur couverture (« Lot 08 - Electricité ») : si tous les
    lots qui restent y ont la leur, une seule chacun et dans l'ordre."""
    fin = max(n for n, lot in enumerate(lots) if lot) + 1
    restent = [numero for numero in sorted(numeros, key=_rang) if numero not in lots]
    debuts = []
    for n in range(fin, len(pages)):        # une page qui en nomme plusieurs répète la liste des lots
        dits = {_seul_lot(ligne, numeros) for ligne in _lignes_du_bord(pages[n]) if _TITRE.fullmatch(ligne) and not _AU_SOMMAIRE.search(ligne)}
        debuts += [(n, lot) for lot in dits if len(dits) == 1 and lot in restent]
    return _etendre(lots, pages, debuts) if debuts and [lot for _n, lot in debuts] == restent else lots


def _etendre(lots: list[Optional[str]], pages: list[str], debuts: list[tuple[int, str]]) -> list[Optional[str]]:
    """Chaque partie va jusqu'au début de la suivante, la dernière jusqu'aux annexes."""
    suite = next((n for n in range(debuts[-1][0], len(pages)) if any(map(_ANNEXE.match, _lignes_du_bord(pages[n])))), len(pages))
    lots = list(lots)
    for (debut, lot), fin in zip(debuts, [*(n for n, _lot in debuts[1:]), suite]):
        lots[debut:fin] = [lot] * (fin - debut)
    return lots


def _lots_des_parties(pages: list[str], noms: dict[str, str]) -> list[Optional[str]]:
    """Le lot de chaque page d'après le titre de sa partie ; None avant la première, et partout s'il manque le titre d'un seul lot. Un titre
    resté seul au bas d'une page ouvre la suivante."""
    mots = {numero: _mots(nom) for numero, nom in noms.items()}
    debuts: list[tuple[int, str]] = []
    for n, page in enumerate(pages):
        lignes = [ligne.strip() for ligne in page.split("\n") if ligne.strip()]
        en_bas = max(_EN_HAUT, len(lignes) - _EN_BAS)
        for page_du_titre, bord in ((n, lignes[:_EN_HAUT]), (n + 1, lignes[en_bas:])):
            dits = {lot for ligne in bord if (lot := _titre_de_partie(ligne, mots))}
            if len(dits) > 1:
                return [None] * len(pages)
            debuts += [(page_du_titre, lot) for lot in dits]
    if [lot for _n, lot in debuts] != sorted(noms, key=_rang) or len(debuts) < 2:
        return [None] * len(pages)
    vides = [None] * len(pages)
    if any(debut >= fin for (debut, _lot), fin in zip(debuts, [*(n for n, _lot in debuts[1:]), len(pages)])):
        return vides
    return _etendre(vides, pages, debuts)


def _titre_de_partie(ligne: str, mots: dict[str, frozenset[str]]) -> Optional[str]:
    """Le lot de ce titre : son numéro, que son nom ne dément pas ; s'il n'en a pas, ou un que le règlement n'a pas, le seul dont le nom a
    tous ces mots."""
    m = _TITRE.fullmatch(ligne)
    if not m or len(ligne) > _LIGNE_MAX or _AU_SOMMAIRE.search(ligne):
        return None
    dits = _mots(m["nom"])
    nommes = [numero for numero, siens in mots.items() if dits and dits <= siens]
    numero = (lots_cites(f"lot {m['numero']}") or [""])[0] if m["numero"] else ""
    if numero not in mots:
        return nommes[0] if len(nommes) == 1 else None
    return numero if not nommes or numero in nommes else None


def chapitre_du_lot(texte: str, cible: Optional[LotCible]) -> Optional[tuple[int, int]]:
    """Où commence et finit, dans une notice ou un rapport, le chapitre que son titre donne à ce lot ; le plus long, None s'il n'y en a pas."""
    if cible is None or not cible.autres:
        return None
    mots = {numero: _mots(nom) for numero, nom in ((cible.numero, cible.designation), *cible.autres)}
    ouvert: Optional[tuple[int, list[int]]] = None
    chapitres: list[tuple[int, int]] = []
    for m in _CHAPITRE.finditer(texte):
        rang, d_un_lot = [int(n) for n in (m["rang"] or "").split(".") if n], m["titre"][:3].lower() == "lot"
        ligne_d_apres = texte[m.end() + 1:m.end() + 1 + _LIGNE_MAX].split("\n")[0]
        if not (d_un_lot or rang) or _AU_SOMMAIRE.search(m["titre"]) or _AU_SOMMAIRE.search(ligne_d_apres):
            continue
        if ouvert and (d_un_lot or _suit(rang, ouvert[1])):
            chapitres.append((ouvert[0], m.start()))
            ouvert = None
        titre = m["titre"].strip()
        if _LOT_SEUL.fullmatch(titre):              # « LOT 1 », et son nom sur la ligne d'après
            titre = f"{titre} {ligne_d_apres.strip()}"
        # « Lot VRD », sans numéro ni capitales, est une case de tableau ; « lot 08 justifie que… », une phrase
        en_titre = rang or titre.startswith("LOT") or re.match(r"L\w+\W+(?:[nN]\W*)?\d", titre)
        if d_un_lot and en_titre and _titre_de_partie(titre, mots) == cible.numero:
            ouvert = (m.start(), rang)
    chapitres += [(ouvert[0], len(texte))] if ouvert else []
    debut, fin = max(chapitres, key=lambda c: c[1] - c[0], default=(0, 0))
    return (debut, fin) if fin - debut >= _CHAPITRE_MIN else None


def _suit(rang: list[int], ouvert: list[int]) -> bool:
    """« 4.8 » et « 5 » suivent « 4.7 » ; « 4.7.1 » en fait partie, « 12 fixations par plaque » n'est pas un titre."""
    return any(rang == [*ouvert[:n], ouvert[n] + 1] for n in range(len(ouvert)))


def lots_par_page(texte: str) -> list[Optional[str]]:
    """Le lot de chaque page d'un cahier de tous les lots, parmi ceux que le bord de ses pages nomme ; None pour une page commune, ou partout si
    les pages ne disent pas leur lot."""
    pages = texte.split(PAGE)
    numeros = {cites[0] for page in pages for ligne in _lignes_du_bord(page) if len(cites := lots_cites(ligne)) == 1}
    return _lots_des_pages(pages, sorted(numeros, key=_rang))


def _lignes_du_bord(page: str) -> set[str]:
    lignes = [ligne.strip() for ligne in page.split("\n") if ligne.strip()]
    return {*lignes[:_EN_HAUT], *lignes[-_EN_BAS:]}


def _bords(page: str, numeros: list[str]) -> set[tuple[str, str]]:
    """(lot, ligne sans ses chiffres) des lignes du bord de la page qui ne nomment qu'un lot, « Page 3 / 12 » à part."""
    return {(lot, re.sub(r"\d+", "", ligne)) for ligne in _lignes_du_bord(page) if (lot := _seul_lot(ligne, numeros))}


def _seul_lot(ligne: str, numeros: list[str]) -> Optional[str]:
    if len(ligne) > _LIGNE_MAX or len(cites := lots_cites(ligne)) != 1:
        return None
    return next((numero for numero in numeros if rattache_au_lot(cites[0], numero, numeros)), None)


def _suites(lots: list[Optional[str]]) -> Iterator[tuple[Optional[str], int, int]]:
    """(lot, première page, page qui suit la dernière) de chaque suite de pages du même lot."""
    debut = 0
    for lot, groupe in groupby(lots):
        fin = debut + len(list(groupe))
        yield lot, debut, fin
        debut = fin


def _annonce(pages: list[str], avant: str, suivant: str, numeros: list[str]) -> Optional[str]:
    """Le lot de pages qui ne le disent pas à leur bord, entre celles des lots 8 et 10 : le 9, si leurs premières pages ne nomment que lui."""
    entre = {n for n in numeros if _rang(avant) < _rang(n) < _rang(suivant)}
    dits = {lot for page in pages[:_PREMIERES_PAGES] for ligne in page.split("\n") if (lot := _seul_lot(ligne.strip(), numeros))}
    return dits.pop() if len(entre) == 1 and dits == entre else None


def _rang(numero: str) -> tuple[int, str]:
    chiffres = re.match(r"\d*", numero)[0]
    return int(chiffres or 0), numero[len(chiffres):]


# ─── Ce que les autres lots disent de lui ─────────────────────────────────────

def _a_sa_charge(pages: list[str], lots: list[Optional[str]], cible: LotCible, de_tous: bool) -> list[str]:
    """Les passages des pages des autres lots qui nomment celui-ci, puis (`de_tous`) ceux qui parlent de tous, chacun sous la page d'où il vient. Une
    liste des lots que chaque chapitre recopie se lit une fois."""
    passages: list[tuple[int, int, str]] = []
    dits: set[str] = set()
    reste = _AILLEURS_MAX
    for mentions in (lambda page: [m.start() for m in _LOT_DIT.finditer(page) if _le_nomme(m["suite"], cible)],
                     lambda page: [m.start() for m in _DE_TOUS.finditer(page)] if de_tous else []):
        for n, (page, lot) in enumerate(zip(pages, lots), 1):
            if lot in (None, cible.numero):
                continue
            deja = [(debut, debut + len(texte)) for page_lue, debut, texte in passages if page_lue == n]
            for debut, fin in _autour(page, [place for place in mentions(page) if not any(a <= place <= b for a, b in deja)]):
                passage = page[debut:fin]
                if _sans_blancs(passage) in dits:
                    continue
                if len(passage) > reste:
                    break
                reste -= len(passage)
                dits.add(_sans_blancs(passage))
                passages.append((n, debut, passage))
    return [f"[Page {n}, clauses du lot {lots[n - 1]}]\n{passage.strip()}" for n, _debut, passage in sorted(passages)]


def _autour(page: str, mentions: list[int]) -> list[tuple[int, int]]:
    """Les lignes entières qui entourent ces mentions ; deux passages qui se touchent n'en font qu'un."""
    trouves: list[tuple[int, int]] = []
    for place in mentions:
        debut = page.rfind("\n", 0, max(0, place - _AVANT)) + 1
        fin = page.find("\n", place + _APRES)
        fin = len(page) if fin < 0 else fin
        if trouves and debut <= trouves[-1][1]:
            debut = trouves.pop()[0]
        trouves.append((debut, fin))
    return trouves


def _le_nomme(suite: str, cible: LotCible) -> bool:
    """« 10 », « VRD », « Voirie Réseaux Divers » désignent le lot 10, « Voiries Réseaux Divers - Espaces Verts » ; « technique » aucun."""
    if (cites := lots_cites(f"lot {suite}")):
        return cible.numero in cites
    mots = suite.split()[:_MOTS_DU_LOT]
    siens, autres = _mots(cible.designation), [_mots(nom) for _numero, nom in cible.autres]
    return any(dits <= siens and not any(dits <= d_un_autre for d_un_autre in autres)
               for n in range(1, len(mots) + 1) if (dits := _mots(" ".join(mots[:n]))))
