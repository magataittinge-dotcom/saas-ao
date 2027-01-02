"""Ce que la rédaction lit du dossier de l'acheteur.

Les clauses techniques du lot d'abord, entières ; celles de tous les lots, sans les articles d'un autre ; le règlement, les ouvrages du
tableau de prix, le planning, l'étude de sol, les rapports et les notices ; enfin le texte des plans. Une pièce trop longue pour sa place
garde ce que l'analyse en a cité pour ce lot, et ce qui l'entoure, ou son début et le chapitre titré pour ce lot. Une pièce que la
rédaction n'a pas est nommée : le mémoire ne prétend pas s'en être servi.

N'y entre jamais (décision du 25/10/2026) : une grille de prix, un tableur, une estimation de l'acheteur, une pièce remplie par
l'entreprise. Module pur : ni base, ni fichier, ni modèle.
"""
from __future__ import annotations

import re
from bisect import bisect_left
from collections import defaultdict
from collections.abc import Iterable
from typing import NamedTuple, Optional

from models.project import DCE_TEMPLATE_TYPES, TYPE_ADDITIF, TYPE_AE, TYPE_CADRE, TYPE_REUNIES, types_portant
from services import additifs, corps_metier
from services.ai.cahier_des_lots import chapitre_du_lot, separer
from services.ai.dtu_autorises import LotCible, decouper_articles, lot_cible, rattache_article
from services.document_tagger import d_un_seul_lot, mots_du_nom
from services.exigences_du_lot import texte_du_lot
from services.options_cochees import consigne
from services.piece_scannee import avis, marque, pages_non_lues
from services.pieces_en_double import sans_les_doubles
from services.pieces_lues import envoyable
from services.type_de_piece import texte_public


class _Part(NamedTuple):
    """La place d'une famille de pièces, en signes."""
    par_piece: int
    en_tout: int


# Dans l'ordre où la rédaction les lit. Un énorme dossier s'arrête à 485 000 signes, un petit part entier.
_CADRE, _TECHNIQUE, _REGLEMENT, _OUVRAGES, _PLANNING, _SOL, _RAPPORTS, _ENGAGEMENT, _CCAP, _AUTRES, _PLANS = range(11)
_PARTS = {
    _CADRE: _Part(20_000, 40_000),           # ce que l'acheteur attend case par case (vu : 14 000 signes) ; coupé, ses derniers chapitres n'y étaient plus
    _TECHNIQUE: _Part(140_000, 180_000),
    _REGLEMENT: _Part(40_000, 40_000),
    _OUVRAGES: _Part(15_000, 15_000),
    _PLANNING: _Part(10_000, 15_000),
    _SOL: _Part(45_000, 45_000),
    _RAPPORTS: _Part(20_000, 60_000),
    _ENGAGEMENT: _Part(6_000, 6_000),
    _CCAP: _Part(12_000, 12_000),
    _AUTRES: _Part(5_000, 30_000),
    _PLANS: _Part(4_000, 20_000),
}
_MAX_ADDITIF, _MAX_ADDITIFS = 10_000, 20_000
_PLACE_MIN = 500                # en dessous, ce qui reste n'apprend rien
_DESSIN_MIN = 200               # un planning ou un plan dessiné ne rend que ses étiquettes
_NOMS_MAX = 40
_ARTICLES_MAX = 2_000            # au-delà, ce ne sont pas des articles

_CLAUSES_TECHNIQUES = types_portant("cctp")
_FAMILLES = {
    TYPE_CADRE: _CADRE, **dict.fromkeys(_CLAUSES_TECHNIQUES, _TECHNIQUE), "rc": _REGLEMENT, "planning": _PLANNING,
    **dict.fromkeys(("diagnostic", "pgc_sps", "notice"), _RAPPORTS), TYPE_AE: _ENGAGEMENT, "ccap": _CCAP, "plan": _PLANS,
}
_TITRES = {
    TYPE_CADRE: "CADRE DE MÉMOIRE DE L'ACHETEUR", TYPE_REUNIES: "PIÈCES RÉUNIES EN UN FICHIER", "rc": "RÈGLEMENT DE LA CONSULTATION",
    TYPE_AE: "ACTE D'ENGAGEMENT", "planning": "PLANNING DE L'ACHETEUR", "diagnostic": "RAPPORT", "notice": "NOTICE",
    "pgc_sps": "PLAN GÉNÉRAL DE COORDINATION (SÉCURITÉ)", "plan": "TEXTE RELEVÉ SUR UN PLAN, SANS LE DESSIN", "autre": "DOCUMENT", "information": "DOCUMENT",
}
_ECARTEES = frozenset(DCE_TEMPLATE_TYPES) - {TYPE_CADRE, TYPE_AE} | {"avis"}      # à remplir, des prix, ou déjà dit par le règlement
_ESTIMATION = re.compile(r" (?:estimati(?:on|f|ve)s?|prix|chiffrages?|budgets?) ")
_ETUDE_DE_SOL = re.compile(r" (?:geotechni(?:que|e)s?|sondages?|g[1-5](?:avp|pro|exe|pgc)?|(?:etudes?|rapports?|missions?) (?:de |du |des )?sols?) ")
_EXECUTION = frozenset({"technique", "planning"})
_COUPE = "\n[…]\n"
_NON_LUES = ("=== PIÈCES DU DOSSIER QUE TU N'AS PAS ===\n{}\n"
             "N'écris jamais les avoir étudiées ou prises en compte, et n'en donne aucune donnée.")


def _famille(piece) -> Optional[int]:
    """None : la rédaction n'a pas à la connaître."""
    type_, nom = piece.type or "autre", mots_du_nom(piece.file_name)
    if type_ in _ECARTEES or type_ == TYPE_ADDITIF or getattr(piece, "is_user_completed", False):
        return None
    if type_ == "diagnostic" and _ETUDE_DE_SOL.search(nom):
        return _SOL
    if type_ in ("autre", "information") and (_ESTIMATION.search(nom) or texte_public(piece.file_name or "", piece.extracted_text or "")):
        return None
    return _FAMILLES.get(type_, _AUTRES)


def _places(texte: str, citations: Iterable[str]) -> list[int]:
    """Où ces citations commencent dans la pièce ; l'analyse les y a relevées mot pour mot."""
    return sorted({place for citation in citations if (place := texte.find(citation)) >= 0})


def _sans_les_autres_lots(texte: str, lot: Optional[LotCible], citations: list[str]) -> str:
    """Une pièce commune, sans les articles titrés pour un autre lot. Le titre peut tromper (la liste des lots, une limite de prestations) :
    un article où l'analyse a trouvé quelque chose pour ce lot reste, et la pièce entière si elle n'y a rien trouvé."""
    places, articles = _places(texte, citations), decouper_articles(texte)
    if lot is None or not places or len(articles) > _ARTICLES_MAX:
        return texte
    tous = ((lot.numero, lot.designation), *lot.autres)
    autres = [LotCible(numero, nom, tuple(l for l in tous if l[0] != numero)) for numero, nom in lot.autres]
    gardes, fin = [], 0
    for article in articles:
        cite = bisect_left(places, article.debut) < bisect_left(places, article.fin)
        if not cite and any(rattache_article(article.titre, autre) for autre in autres):
            gardes.append(texte[fin:article.debut])
            fin = article.fin
    return _COUPE.join(morceau for morceau in (*gardes, texte[fin:]) if morceau.strip())


def _a_sa_place(texte: str, citations: Iterable[str], place: int, lot: Optional[LotCible]) -> str:
    """La pièce, ou ce que l'analyse en a cité et ce qui l'entoure, autant qu'il en tient. Si elle n'en a rien cité (elle ne lit ni les notices
    ni les rapports) : le début, puis le chapitre titré pour ce lot (« 4.7 LOT 07 – VENTILATION »), sur les trois quarts de la place au plus."""
    if len(texte) <= place:
        return texte
    places = _places(texte, citations)
    if not places:
        debut, fin = chapitre_du_lot(texte, lot) or (0, 0)
        fin = min(fin, debut + place * 3 // 4)
        avant = place - (fin - debut)
        return _COUPE.join((texte[:avant], texte[debut:fin])) if debut > avant else texte[:place]

    def passages(largeur: int) -> list[tuple[int, int]]:
        trouves: list[tuple[int, int]] = []
        for p in places:
            debut, fin = max(0, p - largeur // 4), min(len(texte), p + largeur)
            if trouves and debut <= trouves[-1][1]:
                debut = trouves.pop()[0]
            trouves.append((debut, fin))
        return trouves

    tient, trop = 0, len(texte)
    while trop - tient > 1:
        largeur = (tient + trop) // 2
        if sum(fin - debut for debut, fin in passages(largeur)) <= place:
            tient = largeur
        else:
            trop = largeur
    return _COUPE.join(texte[debut:fin] for debut, fin in passages(tient))


def _additifs_en_tete(pieces: list) -> list[str]:
    """Les additifs, avant les pièces qu'ils corrigent, du plus ancien au plus récent ; s'ils sont trop longs, les plus récents."""
    gardes, reste = [], _MAX_ADDITIFS
    for piece in reversed(additifs.dans_l_ordre(p for p in pieces if envoyable(p))):
        extrait = piece.extracted_text[:min(_MAX_ADDITIF, reste)]
        reste -= len(extrait)
        gardes += [additifs.entete(piece, pieces) + extrait] if extrait else []
    return gardes[::-1]


def texte_du_dossier(pieces: list, ouvrages: Optional[str] = None, *, lot: Optional[str] = None, nom_du_lot: Optional[str] = None,
                     lots_detectes: Optional[list] = None, exigences: Iterable = (), plannings: Optional[dict] = None) -> str:
    """``pieces`` : celles de ce lot, études et plans compris (``get_documents_for_lot(…, avec_info=True)``). ``ouvrages`` : la liste lue
    dans le tableau de prix (``services/dpgf_ouvrages.py``). ``exigences`` : celles que l'analyse a relevées pour ce lot. ``plannings`` :
    par identifiant de pièce, les tâches et les semaines d'un planning dessiné, à la place de ses étiquettes."""
    cible = lot_cible(lot, nom_du_lot, lots_detectes)
    citees: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for exigence in exigences:
        if citation := getattr(exigence, "source_excerpt", None):
            citees[exigence.source_document or ""].append((exigence.category, citation))

    pieces = separer(sans_les_doubles(pieces), cible)
    familles: dict[int, list] = defaultdict(list)
    non_lues, dessines = [], plannings or {}
    for piece in pieces:
        famille = _famille(piece)
        if famille is None:
            continue
        texte = (piece.extracted_text or "").strip()
        if getattr(piece, "id", None) in dessines:
            familles[_PLANNING].append(piece)
        elif (not envoyable(piece) or famille in (_PLANNING, _PLANS) and len(texte) < _DESSIN_MIN
                or famille == _SOL and not corps_metier.touche_au_sol(nom_du_lot)):
            non_lues.append(piece.file_name)
        else:
            familles[famille].append(piece)
    familles[_TECHNIQUE].sort(key=lambda p: not d_un_seul_lot(p.related_lots))
    familles[_RAPPORTS].sort(key=lambda p: len(p.extracted_text))       # les plus courts d'abord : plus de rapports entiers

    parts = _additifs_en_tete(pieces)
    for famille, (par_piece, en_tout) in _PARTS.items():
        if famille == _OUVRAGES and ouvrages:
            parts.append(ouvrages[:par_piece])
        reste = en_tout
        for piece in familles[famille]:
            if reste < _PLACE_MIN:
                non_lues.append(piece.file_name)
                continue
            texte = dessines.get(getattr(piece, "id", None)) or piece.extracted_text
            relevees = citees[piece.file_name]
            citations = [c for categorie, c in relevees if famille != _CCAP or categorie in _EXECUTION] or [c for _categorie, c in relevees]
            if famille == _TECHNIQUE and not d_un_seul_lot(piece.related_lots):
                texte = _sans_les_autres_lots(texte, cible, citations)
            elif famille in (_REGLEMENT, _CCAP):
                texte = texte_du_lot(texte, lot, lots_detectes)
            extrait = _a_sa_place(texte, citations, min(par_piece, reste), cible)
            reste -= len(extrait)
            titre = "ÉTUDE DE SOL" if famille == _SOL else _TITRES.get(piece.type or "autre", (piece.type or "").upper())
            parts.append(f"=== {titre}{marque(piece)} — {piece.file_name} ===\n{extrait}")
            if pages := pages_non_lues(piece):
                non_lues.append(f"{piece.file_name}, {pages}")
    if non_lues:
        noms = [*non_lues[:_NOMS_MAX], *([f"et {n} autres"] if (n := len(non_lues) - _NOMS_MAX) > 0 else [])]
        parts.append(_NON_LUES.format("\n".join(f"- {nom}" for nom in noms)))
    texte = "\n\n".join(parts)
    return avis(texte) + consigne(texte) + texte
