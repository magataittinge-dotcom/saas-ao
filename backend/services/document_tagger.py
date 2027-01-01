"""
Document tagging: assign each DCE document to its relevant lots,
and filter documents before AI analysis.
"""

import re
import logging
import unicodedata
from typing import List, Optional

from models.project import DCE_TEMPLATE_TYPES, PIECES_REUNIES, TYPE_ADDITIF, TYPE_AE, TYPE_CADRE, TYPES_GRILLES_DE_PRIX
from services.lots_cites import dit_tous_les_lots, lot_du_titre, lots_cites

logger = logging.getLogger(__name__)

# ─── Informational document detection ─────────────────────────────────────────

# Motifs en MOTS ENTIERS sur le nom normalisé (mots_du_nom) : avant, des
# sous-chaînes (« plomb » dans « Plomberie », « coupe » dans « coupe-feu »).
_INFO_MOTS = re.compile(
    r' (?:diag(?:nostics?|nostiques?)?|amiante|plomb|crep|dat|carrez|energetiques?'
    r'|geotechni(?:que|ques|e)|pgc|ppsps|rict|icpe|acoustiques?|vibrations?|vibratoires?'
    r'|sondages?) '
    r'| rapports? (?:de |du |d )?sols? ')
# Pas de motif « notice de sécurité » (décision du 26/10) : la notice de sécurité
# incendie sert au chapitre « sécurité » du mémoire, elle reste dans son contexte.
_PLAN_MOTS = re.compile(
    r' (?:plans?|coupes?(?! feu )|facades?|niveaux?|elevations?|implantations?) '
    r'| rez de chaussee ')
_PLAN_EXTENSIONS = re.compile(r'\.(?:dwg|dwf|dxf)$', re.IGNORECASE)

# Pièces qui portent les exigences d'un lot : le type décide, jamais le nom.
_TYPES_DE_LOT = frozenset({"cctp", TYPE_ADDITIF, *PIECES_REUNIES, *DCE_TEMPLATE_TYPES})


def mots_du_nom(file_name: str) -> str:
    """« Lot05_Façade-ITE.pdf » → « lot05 facade ite pdf », entre deux espaces."""
    texte = unicodedata.normalize("NFKD", file_name or "")
    texte = "".join(c for c in texte if not unicodedata.combining(c)).lower()
    return " " + " ".join(re.sub(r"[^a-z0-9]+", " ", texte).split()) + " "


# ─── Main tagging function ─────────────────────────────────────────────────────

def assign_document_lots(file_name: str, doc_type: str) -> List[str]:
    """
    Assign relevance tags to a DCE document.

    Returns one of:
    - ["all"]   : relevant to every lot (RC, CCAP, AE, or whole-DCE Excel DPGF)
    - ["info"]  : informational only — never sent to AI analysis
    - ["N"]     : specific to lot N  (e.g. "5", "13", "1a")
    - ["N","M"] : relevant to multiple specific lots (« CCTP lots 1 à 3 »)
    """
    # ── Always-include types ───────────────────────────────────────────────────
    if doc_type in ('rc', 'ccap'):
        return ['all']

    # ── Le type décide avant le nom (bloc 2) ──────────────────────────────────
    # CCTP, additifs et pièces à remplir (AE, DPGF, BPU, DQE, DC1…) : propres au lot
    # que leur nom cite, sinon communs (classeur de tous les lots : l'onglet est
    # choisi à l'analyse). Jamais « info » : sur Gueux, le CCTP et la DPGF du
    # lot 10 « Plomberie » passaient pour un diagnostic plomb.
    if doc_type in _TYPES_DE_LOT:
        return _lot_ou_commun(file_name)

    # ── Plan type ─────────────────────────────────────────────────────────────
    if doc_type == 'plan':
        return ['info']

    # ── Autres pièces : motifs de nom, en mots entiers ────────────────────────
    mots = mots_du_nom(file_name)
    if _INFO_MOTS.search(mots) or _PLAN_MOTS.search(mots) or _PLAN_EXTENSIONS.search(file_name):
        return ['info']

    # ── Generic lot detection (sinon : commun à tous les lots) ────────────────
    return _lot_ou_commun(file_name)


PIECES_D_UN_LOT = frozenset({"cctp", TYPE_AE, TYPE_CADRE, *TYPES_GRILLES_DE_PRIX})
# « Lot 00 – Désamiantage », quand le règlement en fait un vrai lot (`services/pieces_numerotees.py`) : l'étiquette « 0 » dit une pièce commune.
LOT_ZERO = "lot0"


def lots_de_la_piece(piece) -> List[str]:
    """Les lots d'une pièce du dossier : ceux que dit son nom, à défaut celui qu'elle porte en titre. « AE_02.docx » est l'acte d'engagement
    du lot 2 : donné à tous, il se remplissait aussi pour les autres."""
    lots = assign_document_lots(piece.file_name, piece.type)
    if lots != ["all"] or piece.type not in PIECES_D_UN_LOT or lots_cites(piece.file_name) or dit_tous_les_lots(piece.file_name):
        return lots
    lot = lot_du_titre(piece.extracted_text or "")
    return [lot] if lot else lots


def _lot_ou_commun(file_name: str) -> List[str]:
    """Lot cité par le nom, sinon commun. Le lot 00 / 0 est commun à tous les
    lots (« lot 00 Généralités » : prescriptions communes ; sur Gueux,
    126 000 caractères jamais analysés quand il était rattaché au lot « 0 »),
    sauf dans un dossier qui a un lot 0 (`pieces_numerotees.attacher`)."""
    nums = lots_cites(file_name)
    return nums if nums and '0' not in nums else ['all']


def est_commune(tags) -> bool:
    """Étiquettes d'une pièce commune à tous les lots : aucune, « all », ou le
    lot 0 (étiquette « 0 » / « 00 » posée avant le bloc 2 ; `LOT_ZERO` en est un vrai)."""
    return not tags or 'all' in tags or any(t.strip() in ('0', '00') for t in tags)


def d_un_seul_lot(tags) -> bool:
    return not est_commune(tags) and len(tags) == 1


def concerne_tous_les_lots(tags, lots_du_rc) -> bool:
    """Commune, ou d'un nom qui cite un à un tous les lots du dossier : « CCTP lots 1 à 5.pdf » quand il y en a cinq."""
    return est_commune(tags) or (len(tags) > 1 and bool(lots_du_rc) and all(
        any(rattache_au_lot(t, _normalize_lot_num(lot), lots_du_rc) for t in tags) for lot in lots_du_rc))


# ─── Lot number normalization ──────────────────────────────────────────────────

def _normalize_lot_num(s: str) -> str:
    """
    Normalize a lot identifier to a plain string for comparison.
    "lot4" → "4", "lot04" → "4", "05" → "5", "1A" → "1a", "lot01a" → "1a"
    """
    s = s.strip().lower()
    if s.startswith('lot'):
        s = s[3:].lstrip('_- ')
    return re.sub(r'^0+(?=\d)', '', s)   # zéros de tête retirés, sous-lots compris


def ids_des_lots(project) -> list[str]:
    """Les lots que le règlement définit (« lot1 »…), pour `rattache_au_lot`."""
    return [lot["id"] for lot in project.lots_detectes or [] if isinstance(lot, dict) and lot.get("id")]


def rattache_au_lot(etiquette: str, cible: str, lots_du_rc=None) -> bool:
    """L'étiquette d'une pièce désigne-t-elle le lot `cible` (normalisé) ?

    Sous-lots (décision du 25/10) : si le RC ne définit que le lot 01, une pièce
    « 01a » ou « 01b » se rattache au lot 01 ; si le RC définit lui-même 01a et
    01b comme des lots, ils restent séparés. À l'inverse, une pièce « 01 » vaut
    pour 01a et 01b quand le RC n'a pas de lot 01 : aucun lot ne la lisait.
    `lots_du_rc` : identifiants des lots du projet (« lot1 »…), ou None si
    inconnus (aucun rattachement)."""
    t = _normalize_lot_num(etiquette)
    if t == cible:
        return True
    entier, sous_lot = sorted((t, cible), key=len)
    if lots_du_rc is None or not re.fullmatch(r'\d+[a-z]', sous_lot) or sous_lot[:-1] != entier:
        return False
    return t not in {_normalize_lot_num(l) for l in lots_du_rc if l}


# ─── Document filtering ────────────────────────────────────────────────────────

def get_documents_for_lot(documents, selected_lot: Optional[str], lots_du_rc=None, avec_info: bool = False) -> list:
    """
    Filter project documents to those relevant for the selected lot.

    Args:
        documents : iterable of ProjectDocument ORM objects
        selected_lot : lot id like "lot4", "lot05", "all", or None
        lots_du_rc : ids des lots du projet (sous-lots, voir rattache_au_lot)
        avec_info : les études, les rapports et les plans aussi, sauf ceux dont le nom cite d'autres lots (l'analyse s'en passe, pas
            la rédaction)

    Returns:
        filtered list — if selected_lot is None/"all", all non-info docs are returned.
    """
    if not selected_lot or selected_lot == 'all':
        return [d for d in documents if avec_info or not _is_info_only(d)]

    target = _normalize_lot_num(selected_lot)

    result = []
    for doc in documents:
        tags = doc.related_lots   # list[str] | None

        if tags is None or est_commune(tags):
            # Non étiquetée (ancienne), « all », ou lot 0 : commune à tous les lots.
            result.append(doc)
            continue

        # Pure info → skip
        if all(t == 'info' for t in tags):
            nommes = lots_cites(doc.file_name) if avec_info else []
            if avec_info and (not nommes or any(rattache_au_lot(n, target, lots_du_rc) for n in nommes)):
                result.append(doc)
            continue

        # Check if any tag matches target lot
        if any(rattache_au_lot(t, target, lots_du_rc) for t in tags if t != 'info'):
            result.append(doc)

    return result


def d_autres_lots(documents, lots, lots_du_rc) -> list:
    """Celles de ces pièces qui ne concernent aucun de ces lots : « Contrat Lot 4.doc » pour le lot 6."""
    documents = list(documents)
    concernees = {d.id for lot in lots for d in get_documents_for_lot(documents, lot, lots_du_rc)}
    return [d for d in documents if d.id not in concernees]


def _is_info_only(doc) -> bool:
    """True if doc is tagged exclusively as informational."""
    tags = doc.related_lots or []
    return bool(tags) and all(t == 'info' for t in tags)
