import re
import logging
from itertools import islice
from pathlib import Path
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

from models.project import TEXTE_PROVISOIRE, types_portant
from services.document_processor import EXTENSIONS_TEXTE, texte_word
from services.journaux import fichier_sans_nom, motif
from services.lecture_xls import feuilles_xls, ouvrir_xls
from services.lots_cites import lots_cites
from services.sans_accents import sans_accents
from services.texte_libre import abreger
from services.type_de_piece import de_l_existant

logger = logging.getLogger(__name__)

# ─── BTP Families ─────────────────────────────────────────────────────────────
BTP_FAMILIES: List[Tuple[int, str, List[str]]] = [
    (1,  "VRD / Voirie et Réseaux Divers",            ["vrd", "voirie", "terrassement", "reseaux divers", "assainissement", "viabilisation", "reseau sec", "reseau humide"]),
    (2,  "Gros œuvre",                                ["gros oeuvre", "gros-oeuvre", "maconnerie", "beton arme", "structure", "fondations", "ferraillage", "banche"]),
    (3,  "Charpente",                                  ["charpente", "ossature bois", "charpente bois", "lamelle colle", "charpente metallique"]),
    (4,  "Couverture / Étanchéité",                   ["couverture", "etancheite", "zinguerie", "toiture", "ardoise", "tuile", "bac acier"]),
    (5,  "Façades / Ravalement",                      ["facade", "bardage", "ravalement", "isolation thermique par exterieur", "ite", "enduit facade"]),
    (6,  "Menuiseries extérieures",                   ["menuiserie ext", "menuiseries exterieures", "aluminium", "menuiserie aluminium", "menuiserie pvc", "vitrage", "fenetre", "baie vitree", "porte exterieure", "rideau metallique"]),
    (7,  "Serrurerie / Métallerie",                   ["serrurerie", "metallerie", "garde-corps", "garde corps", "portail", "cloture metallique", "escalier metallique"]),
    (8,  "Plâtrerie / Faux-plafonds",                 ["platrerie", "doublage", "faux-plafond", "faux plafond", "cloison", "isolation interieure", "laine de verre"]),
    (9,  "Menuiseries intérieures",                   ["menuiserie int", "menuiseries interieures", "boiserie", "placards", "porte interieure", "bloc porte"]),
    (10, "Peinture / Revêtements muraux",             ["peinture", "revetement mural", "papier peint", "toile de verre"]),
    (11, "Carrelage / Faïence",                       ["carrelage", "faience", "granit", "marbre", "pierre naturelle"]),
    (12, "Sols souples",                              ["sol souple", "moquette", "parquet", "linoleum", "stratifie", "sols bois"]),
    (13, "Plomberie / Sanitaires",                    ["plomberie", "sanitaire", "robinetterie", "plomberie-sanitaire", "eau chaude sanitaire", "ecs"]),
    (14, "CVC (Chauffage-Ventilation-Climatisation)", ["chauffage", "ventilation", "climatisation", "cvc", "pac", "plancher chauffant", "radiateur", "vmc"]),
    (15, "Électricité courants forts",                ["electricite", "courants forts", "cfo", "tableau electrique", "eclairage", "distribution electrique"]),
    (16, "Courants faibles / SSI",                    ["courants faibles", "courant faible", "ssi", "cfa", "surete", "controle acces", "securite incendie", "reseau informatique"]),
    (17, "Ascenseurs / Élévateurs",                   ["ascenseur", "elevateur", "monte-charge", "monte charge", "nacelle"]),
    (18, "Espaces verts / Paysage",                   ["espaces verts", "paysage", "paysagisme", "vegetaux", "engazonnement", "plantations"]),
]

# ─── Regex patterns ────────────────────────────────────────────────────────────

_IGNORE_SHEETS = re.compile(
    r'^(sommaire|recap|recapitulatif|total|couverture|garde|notice|'
    r'dpgf|bpu|dqe|bordereau|feuil\d*|sheet\d*|onglet\d*)$',
    re.IGNORECASE,
)
# Un onglet nommé par ces seuls mots, « Page de garde », « Marché », « DPGF chiffrage », range le tableau : ce n'est pas un lot.
_ONGLET_GENERAL = re.compile(
    r'^\W*(?:(?:sommaire|recap\w*+|totaux|total|couverture|page|garde|de|du|des|la|le|et|notice|marche|descriptif|chiffrage|detail\w*+|estimatif'
    r'|quantitatif|synthese|general\w*+|prix|offre|legende|c?dpgf|bpu|dqe|bordereau|feuille|\d++)[\W_]*+)+$',
)
_LOT_TABLE_HEADER = re.compile(
    r'(?:n[°o]?\s*\.?\s*lot|lot\s*n[°o]?|num[eé]ro\s*lot|liste\s+des\s+lots|'
    r'd[eé]signation\s+des\s+lots|intitul[eé]\s+des?\s+lots?|'
    r'^\s*lots?(?:\(s\))?\s+(?:d[eé]signations?|intitul[eé]s?|libell[eé]s?)\b)',
    re.IGNORECASE,
)
# Table row: numeric or alpha lot id (AMÉLIORATION 6)
_LOT_TABLE_ROW_NUM   = re.compile(r'^\s*(\d{1,2})\s{1,6}(\S.+)')
# Une lettre suivie d'un tiret est un titre de rubrique de formulaire
# (« D - Présentation du candidat » du DC1), pas une ligne du tableau des lots.
_LOT_TABLE_ROW_ALPHA = re.compile(r'^\s*([A-Z])\s{1,6}(?![-–—])(\S.+)')
# Inline lot patterns with letter support (AMÉLIORATION 6)
# Pas de lettre après lot : « PAR LOTS SEPARES » ne doit pas se décomposer en
# « Lot » + « S » (fantôme « Lot S » constaté sur le RC Gueux). « LOT1 » en est un.
# Une tranche (ferme, optionnelle) n'est PAS un lot : deux notions distinctes.
# Se cherche ligne par ligne : « capacité financière du candidat Lot ⏎ 1 Déclarations de banques » ne nomme pas le lot 1.
_LOT_LINE = re.compile(
    r'(?:^|[\s\-–—:])lot(?![^\W\d_])\s*(?:num[eé]ro|[nN°º]*)\s*(\d{1,2}(?:\.\d{1,2})?[A-Za-z]?|[A-Za-z])\b.{0,80}',
    re.IGNORECASE,
)
# Tableau PDF aplati VERTICALEMENT (format réel RC Gueux) :
#   LOT ⏎ INTITULE ⏎ 01 ⏎ Démolition… ⏎ 02 ⏎ Etanchéité…
_LOT_NUM_ALONE = re.compile(r'^\s*(\d{1,2})\s*$')
# Un document général n'est JAMAIS un lot (bug réel : « Lot 00 — ANNEXE AUX
# PRESCRIPTIONS COMMUNES GÉNÉRALES » détecté depuis un titre de CCTP).
# « Gros œuvre et ouvrages annexes », lui, en est un.
_NOT_A_LOT_LABEL = re.compile(
    r'^\W*annexe|\bannexe\s+(?:aux?\b|à\b|n\W|\d)|prescriptions?\s+communes?|g[eé]n[eé]ralit[eé]s'
    r'|^\W*(?:cahier\s+des\s|c\.?\s?c\.?\s?t\.?\s?[cpg]\b)|\b(?:clauses|dispositions)\s+(?:techniques\s+|administratives\s+)?communes\b',
    re.IGNORECASE,
)
# Le « lot 00 » est d'ordinaire ce qui vaut pour tous les autres ; « Lot 00 — Désamiantage » en est un.
_POUR_TOUS_LES_LOTS = re.compile(r'\btous\s+(?:les\s+)?(?:lots|corps)\b|\bTCE\b|\bcommun', re.IGNORECASE)


def _piece_generale(lot_id: str, label: str) -> bool:
    return bool(_NOT_A_LOT_LABEL.search(label)) or (lot_id == "lot0" and (not label or bool(_POUR_TOUS_LES_LOTS.search(label))))


# Colonne d'index de révision des prix accolée à l'intitulé. Le tableau des lots
# du CCAP, lu rangée par rangée sur une seule ligne (pdfium), donne
# « 02 - Etanchéité - Couverture BT 49 », « 08 - Peinture – Sol souple 50% BT 46
# + 50% BT10 » : ce libellé, plus long que celui du RC, gagnait la fusion
# (_best_label garde le plus long). Index BT (bâtiment) ou TP (travaux publics) :
# sigle en capitales, numéro, suffixe éventuel (BT16b, TP10a), part en % éventuelle.
_INDEX_REVISION = (
    r'(?:\d{1,3}(?:[.,]\d+)?\s*%\s*)?(?:(?i:index|indice)\s+)?'
    r'(?<![^\W\d_])(?:BT|TP)\s*\d{1,2}[a-z]?'
)
_COLONNE_INDEX = re.compile(
    rf'(?<![\s\-–—:(])[\s\-–—:(]*{_INDEX_REVISION}(?:\s*(?:[+/,&]|et)\s*{_INDEX_REVISION})*[\s)]*$'
)
# Les autres colonnes lues sur la ligne du lot : l'estimation de l'acheteur (« 45 000 € HT »), le code CPV (« 45261210-9 »). Ce qui
# les suit est encore une colonne. Un prix ne doit jamais atteindre la page de garde du mémoire.
_AUTRE_COLONNE = re.compile(
    r'(?<![\s\-–—:(|])[\s\-–—:(|]*(?:\b\d{1,3}(?:[\s.]?\d{3})*(?:,\d{1,2})?\s*(?:€|euros?\b)|(?:\bCPV\b\W*)?\b\d{8}(?:-\d)?\b).*$',
    re.IGNORECASE,
)
# « Lot 1 : 507110000-2 Services d'entretien… /4330000-9 Travaux de… » : la nomenclature du lot (huit chiffres, souvent mal recopiés),
# pas son nom. Elle ne le nomme que si le dossier ne le fait nulle part.
_CODE_CPV = re.compile(r'\b\d{7,9}\s?-\s?\d[\s:–—-]{0,4}')
# Sous le nom du lot, une ligne par code : « 01 Ventilation ⏎ 45331210-1 : Travaux d'installation de ventilation ». Elle coupait le
# tableau après son premier lot.
_LIGNE_CPV = re.compile(r'\s?\d{8}-\d\s?[:–—-]?\s?[^\W\d_]')
# « Lot 01 — 913 26 96 Peinture » : le numéro que l'acheteur donne au marché du lot, six chiffres au moins.
_NUMERO_DE_MARCHE = re.compile(r'[\s:–—-]*(?=(?:[\s./-]?\d){6})\d[\d\s./:–—-]+(?=[^\W\d_]{2})')
# Formule de signature « A Paris, le 12 mars 2026 », « À Lyon le … » : jamais une ligne de lot.
_LIEU_DATE = re.compile(r'^\s*[AÀà]\s+\S.{0,40}?,?\s+le\s+\d', re.IGNORECASE)
_RC_MARKER = re.compile(
    r'r[eè]glement\s+de\s+la\s+consultation|MARCHE\s+PASSE\s+PAR\s+LOTS|'
    r'alloti|lots\s+s[eé]par[eé]s',
    re.IGNORECASE,
)
_LOT_CELL_CONTENT = re.compile(r'\blot\s*n?[°º]?\s*(\d{1,2}(?:\.\d{1,2})?[A-Za-z]?)\b', re.IGNORECASE)
# Tranche detection in Excel headers (AMÉLIORATION 7)
# Le mot « tranche » est obligatoire : « Ferme type F1 » (charpente) n'est pas une tranche.
_TRANCHE_HEADER = re.compile(
    r'\btranches?\b\s*(?:ferme|optionnel\w*|condition\w*)?',
    re.IGNORECASE,
)
# Annexe / allotissement filenames (AMÉLIORATION 5)
_ANNEXE_FNAME = re.compile(
    r'annexe|allotissement|liste.{0,6}lots|sommaire|alloti',
    re.IGNORECASE,
)


# ─── Data model ────────────────────────────────────────────────────────────────

@dataclass
class LotDetection:
    id: str          # "lot1", "lot1a", "lot_nom_maconnerie", etc.
    nom: str         # "Lot 1 — Gros œuvre"
    confidence: int  # 0–100
    sources: List[str] = field(default_factory=list)
    tranches: List[str] = field(default_factory=list)  # AMÉLIORATION 7
    description_long: str = ""   # 200-char excerpt around the lot heading
    # Confiance du NOM affiché (la fusion garde le nom le mieux sourcé, pas le plus
    # long). None : celle de la détection.
    nom_confidence: Optional[int] = None
    # « Lot 3 et 4 » : les identifiants cités ensemble par le RC (interne, pas sérialisé).
    avec: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict:
        d: Dict[str, Any] = {
            "id": self.id,
            "nom": self.nom,
            "confidence": self.confidence,
            "sources": list(self.sources),
        }
        if self.tranches:
            d["tranches"] = list(self.tranches)
        if self.description_long:
            d["description_long"] = self.description_long
        return d


# ─── Helpers ──────────────────────────────────────────────────────────────────

def _normalize(text: str) -> str:
    """Lowercase + strip diacritics + collapse whitespace."""
    return re.sub(r'\s+', ' ', sans_accents(text).lower()).strip()


def _sort_key(lot_id: str) -> tuple:
    """Sort key: numeric part first, then alpha suffix."""
    m = re.match(r'lot(\d+)([A-Za-z]?)', lot_id)
    if m:
        return (int(m.group(1)), m.group(2).upper())
    # Alpha lot: lotA, lotB…
    m2 = re.match(r'lot([A-Za-z])$', lot_id)
    if m2:
        return (ord(m2.group(1).upper()) - ord('A') + 100, '')
    return (999, '')


def _is_ignored_sheet(name: str) -> bool:
    return bool(_IGNORE_SHEETS.match(_normalize(name)))


def _numero(lot_id: str) -> str:
    """« lot2 », « lot2a » → « 2 » ; « lot_sheet_electricite » → « »."""
    m = re.match(r'lot(\d+)', lot_id)
    return m.group(1) if m else ""


def _alpha_to_num(letter: str) -> str:
    """Convert lot letter A→1, B→2, … Z→26."""
    return str(ord(letter.upper()) - ord('A') + 1)


def _lot_id_from_raw(raw: str) -> Optional[str]:
    """Convert raw lot identifier to canonical lot_id.
    Returns None for invalid/ambiguous IDs (e.g. lowercase single letter from 'lots'→'s')."""
    raw = raw.strip()
    sous_lot = re.match(r'^(\d{1,2})\.(\d{1,2})$', raw)
    if sous_lot and 1 <= int(sous_lot.group(2)) <= 26:
        return f"lot{sous_lot.group(1).lstrip('0') or '0'}{chr(96 + int(sous_lot.group(2)))}"   # 7.1 → lot7a
    if re.match(r'^\d{1,2}[A-Za-z]?$', raw):
        num = raw.lstrip("0") or "0"
        return f"lot{num.lower()}"      # « Lot 1A » du règlement et « lot 1a » d'un fichier : le même
    # Single alpha: only accept uppercase (e.g. "Lot A", "Lot B")
    # Reject lowercase like 'n' from "Lot n°4" or 's' from "lots"
    if re.match(r'^[A-Z]$', raw):
        return f"lot{_alpha_to_num(raw)}"
    return None


def _lignes_alpha_valides(lignes: List[tuple]) -> List[tuple]:
    """Lots « par lettres » d'un tableau : seule la plus longue suite de lettres qui
    se suivent (A, B, C…) compte, et au moins deux. Une lettre isolée est un mot :
    « A Paris, le 12 mars 2026 » (signature) n'est pas la ligne du lot A.
    `lignes` : (lettre, ligne, détection) dans l'ordre du texte."""
    meilleure: List[tuple] = []
    courante: List[tuple] = []
    for entree in lignes:
        lettre, ligne = entree[0].upper(), entree[1]
        if _LIEU_DATE.match(ligne):
            continue
        if courante and ord(lettre) == ord(courante[-1][0].upper()) + 1:
            courante.append(entree)
        else:
            courante = [entree]
        if len(courante) > len(meilleure):
            meilleure = list(courante)
    return meilleure if len(meilleure) >= 2 else []


def _sans_colonne_index(libelle: str) -> str:
    """« Etanchéité - Couverture BT 49 » → « Etanchéité - Couverture »."""
    return _COLONNE_INDEX.sub('', libelle)


_INTITULE_MAX = 120


def _sans_colonnes(texte: str) -> str:
    """La seule colonne de l'intitulé : la première cellule d'une rangée (les autres suivent une tabulation), sans l'index, l'estimation
    ni le code CPV lus sur la même ligne."""
    cellule = next((c for c in texte.split('\t') if c.strip(' :—–-')), '')
    libelle = _sans_colonne_index(_AUTRE_COLONNE.sub('', re.sub(r'\s+', ' ', cellule[:4 * _INTITULE_MAX])))
    numero = _NUMERO_DE_MARCHE.match(libelle)
    return libelle[numero.end():] if numero else libelle


def _intitule(texte: str) -> str:
    """La désignation d'un lot telle qu'elle s'affiche, jusque sur la page de garde du mémoire : entière et seule ; au-delà de
    120 caractères, coupée au dernier mot et finie par « … »."""
    libelle = _sans_colonnes(texte).strip(' ,;:—–-')
    entre_guillemets = re.fullmatch(r'[«“"(]\s*([^«»“”"()]+?)\s*[»”")]', libelle)
    libelle = entre_guillemets.group(1) if entre_guillemets else libelle
    return abreger(libelle[:1].upper() + libelle[1:], _INTITULE_MAX)


def _has_label_body(nom: str) -> bool:
    """« Lot 06 — Plaquisterie » → True ; « Lot 06 » nu → False."""
    body = re.sub(r'^lot\s*\d+(?:\.\d+)?[a-z]?\s*[—\-–:]?\s*', '', nom or '', flags=re.IGNORECASE).strip()
    return len(body) >= 3


def _best_label(nom_a: str, nom_b: str, prefer_a: bool = True) -> str:
    """
    AMÉLIORATION 10: pick the more descriptive name.
    Strip leading 'Lot XX — ' prefix before comparing length.
    In case of tie, prefer `nom_a` if prefer_a else `nom_b`.
    """
    def _label_body(nom: str) -> str:
        return re.sub(r'^lot\s*\d+(?:\.\d+)?[a-z]?\s*[—\-–:]\s*', '', nom, flags=re.IGNORECASE).strip()

    body_a = _label_body(nom_a)
    body_b = _label_body(nom_b)

    if len(body_b) > len(body_a):
        return nom_b
    if len(body_a) > len(body_b):
        return nom_a
    return nom_a if prefer_a else nom_b


# ─── Le texte d'un Word ────────────────────────────────────────────────────────

def _texte_word(path: Path) -> str:
    """Le même que l'extraction au dépôt (B3) : paragraphes et tableaux dans
    l'ordre du document, cellules fusionnées lues une fois, cellules séparées
    par une tabulation."""
    try:
        return texte_word(path)
    except Exception as e:
        logger.debug("Lecture d'un Word impossible (%s) : %s", fichier_sans_nom(path), motif(e))
        return ""


# ─── PDF text extraction (limited pages) (AMÉLIORATION 8) ─────────────────────

def _extract_pdf_text_limited(path: Path, max_pages: int = 30) -> str:
    """Texte des max_pages premières pages d'un PDF, pour la détection des lots : le
    lecteur du dépôt (pypdfium2, services/pdf_lecture), pages non vides jointes.

    Fichier DÉPOSÉ : lu dans le processus pdfium (plafond de mémoire, délai), pas dans l'API. Si ce
    travail échoue (délai, mémoire, plantage, attente), le texte est vide : on ne relit jamais dans
    l'API un PDF qui vient de faire tomber le processus. PDFium ne lit pas le fichier : repli pypdf,
    lui aussi dans le processus (PyPDF2 est EOL — S3.6)."""
    from services import extraction_processus
    from services.pdfium_processus import TravailPdfiumEchoue
    try:
        return "\n".join(t for t in extraction_processus.pages_pdf(path, max_pages) if t)
    except TravailPdfiumEchoue as e:
        logger.warning("Lecture des premières pages interrompue (%s)", e.raison)
        return ""
    except Exception as e2:
        logger.debug("PDF extraction failed (%s): %s", fichier_sans_nom(path), motif(e2))
        return ""


# ─── ODS support (AMÉLIORATION 1) ─────────────────────────────────────────────

def _get_ods_sheet_names(file_path: str) -> List[str]:
    """Return sheet names from an .ods file (lu sans odfpy, bloc 2)."""
    try:
        from services.lecture_ods import onglets_ods
        return [nom for nom, _lignes in onglets_ods(file_path)]
    except Exception as e:
        logger.error("Erreur lecture ODS (%s) : %s", fichier_sans_nom(file_path), motif(e))
        return []


_LIGNES_DE_TITRE = 15
_LIGNES_MAX = 2000           # d'un onglet : le reste ne nomme plus de tranche
_COLONNE = re.compile(r'\s*(?:d[eé]signation|libell[eé]|unit[eé]|u\.?\s*$|q(?:t|uantit)|p\.?\s?u\b|prix|montant)', re.IGNORECASE)      # deux : l'en-tête


def _lots_des_cellules(lignes: Iterable[Sequence]) -> Iterator[Tuple[LotDetection, bool]]:
    """Les lots que nomment les quatre premières colonnes d'un onglet, et si c'est son titre : où qu'ils soient au-dessus de l'en-tête
    du tableau, puis en tête d'une cellule (« LOT 02 — Charpente »). « Sur attente du lot 13 », dans un ouvrage, n'en est pas un."""
    au_dessus = True
    for i, ligne in enumerate(islice(lignes, 500)):
        haut = i < _LIGNES_DE_TITRE
        au_dessus = au_dessus and haut and sum(isinstance(v, str) and bool(_COLONNE.match(v)) for v in ligne) < 2
        for valeur in list(ligne)[:4]:
            texte = valeur.strip() if isinstance(valeur, str) else ""
            m = _LOT_CELL_CONTENT.search(texte) if 0 < len(texte) <= 120 else None
            if not m:
                continue
            en_tete = not re.search(r'[^\W\d_]', texte[:m.start()])
            suite = texte[m.end():]
            label = _intitule(suite if len(re.findall(r'[^\W\d_]', suite)) >= 3 else _LOT_CELL_CONTENT.sub('', texte))
            lot_id = _lot_id_from_raw(m.group(1))
            if lot_id and (en_tete or au_dessus) and not _piece_generale(lot_id, label):
                yield LotDetection(id=lot_id, nom=f"Lot {m.group(1)} — {label}" if label else f"Lot {m.group(1)}", confidence=65,
                                   sources=["excel"]), en_tete and haut


# ─── Les tranches d'un tableau de prix ────────────────────────────────────────

_TRANCHES_MAX = 8
_TRANCHE = re.compile(r"tranche\s+(ferme|optionnelle|conditionnelle)(?:\s+n?\W?\s?(\d{1,2}))?\b", re.IGNORECASE)


def _detect_tranches_in_excel(file_path: str, sheet_names: List[str], wb=None) -> List[str]:
    """Les tranches que nomme le tableau, dans son en-tête ou en titre de section jusqu'en bas (« Tranche optionnelle 1 ») :
    ["Tranche ferme : école", "Tranche optionnelle 1"]. Le premier onglet qui en porte les dit toutes."""
    tranches: Dict[object, str] = {}
    try:
        for lignes in _onglets_utiles(file_path, sheet_names, wb):
            for i, ligne in enumerate(islice(lignes, _LIGNES_MAX)):
                for valeur in ligne:
                    texte = " ".join(valeur.split()) if isinstance(valeur, str) else ""
                    if not 3 < len(texte) < 80:
                        continue
                    nommee = _TRANCHE.match(texte)
                    if nommee or (i < 10 and _TRANCHE_HEADER.search(texte)):
                        sorte = nommee.group(1).lower() if nommee else ""
                        cle = (sorte, nommee.group(2)) if sorte == "ferme" or (nommee and nommee.group(2)) else texte.lower()
                        tranches.setdefault(cle, texte)
            if tranches:
                break
    except Exception as e:
        logger.debug("Tranche detection failed (%s): %s", fichier_sans_nom(file_path), motif(e))
    return list(tranches.values())[:_TRANCHES_MAX]


# ─── Excel single-sheet cell content scan ─────────────────────────────────────

def _onglets_utiles(file_path: str, sheet_names: List[str], wb=None) -> Iterator[Iterable[Sequence]]:
    """Les lignes de chaque onglet, sauf un sommaire ou une page de garde. `wb` : classeur déjà ouvert par l'appelant (.xlsx/.xls)."""
    path = Path(file_path)
    noms = {nom for nom in sheet_names if not _is_ignored_sheet(nom)}
    if path.suffix.lower() == ".ods":
        from services.lecture_ods import onglets_ods
        yield from (lignes for nom, lignes in onglets_ods(file_path) if nom in noms)
    elif path.suffix.lower() == ".xls":
        yield from ((ws.row_values(r) for r in range(ws.nrows)) for ws in feuilles_xls(wb or ouvrir_xls(path)) if ws.name in noms)
    else:                     # .xlsx, .xlsm : le même format
        import openpyxl
        ouvert_ici = wb is None
        wb = wb or openpyxl.load_workbook(str(path), read_only=True, data_only=True)
        try:
            yield from (ws.iter_rows(values_only=True) for ws in wb.worksheets if ws.title in noms)
        finally:
            if ouvert_ici:
                wb.close()


def _scan_excel_cell_content_for_lots(file_path: str, sheet_names: List[str], wb=None) -> Dict[str, Tuple[LotDetection, bool]]:
    """{lot: (détection, nommé par un titre ou non)}, lu dans les cellules d'un classeur (≤2 onglets utiles)."""
    lots: Dict[str, Tuple[LotDetection, bool]] = {}
    try:
        for lignes in _onglets_utiles(file_path, sheet_names, wb):
            for det, titre in _lots_des_cellules(lignes):
                deja = lots.get(det.id)
                lots[det.id] = (deja[0], deja[1] or titre) if deja else (det, titre)
    except Exception as e:
        logger.debug("Excel cell content scan failed (%s): %s", fichier_sans_nom(file_path), motif(e))
    return lots


# ─── Excel / ODS sheet detection ──────────────────────────────────────────────

def _famille(texte: str) -> Optional[int]:
    """Famille de métier (BTP_FAMILIES) du premier métier que nomme un intitulé, ou None : « Électricité – tranchées et voirie » est
    un lot d'électricité. Mots entiers : « ite » n'est plus trouvé dans « electricite »."""
    norm = _normalize(texte or "")
    nommes = []
    for num, _label, keywords in BTP_FAMILIES:
        for kw in keywords:
            fin = r'[a-z]*' if kw.endswith((" ext", " int")) else r'(?:s|x)?(?![a-z0-9])'
            if m := re.search(rf'(?<![a-z0-9]){re.escape(kw)}{fin}', norm):
                nommes.append((m.start(), num))
    return min(nommes)[1] if nommes else None


def _rapprocher_onglets(merged: List["LotDetection"]) -> List["LotDetection"]:
    """Relie un lot désigné par son seul onglet (lot_sheet_*) au lot numéroté du RC qui
    a le même métier, s'il n'y en a qu'un. Par l'intitulé, jamais par le rang."""
    numerotes = [d for d in merged if not d.id.startswith(("lot_sheet_", "lot_nom_"))]
    restants: List[LotDetection] = []
    for d in merged:
        if d.id.startswith("lot_sheet_"):
            fam = _famille(d.nom)
            cible = [n for n in numerotes if fam is not None and _famille(n.nom) == fam]
            if len(cible) == 1:
                for src in d.sources:
                    if src not in cible[0].sources:
                        cible[0].sources.append(src)
                        cible[0].confidence = min(100, cible[0].confidence + 15)
                continue
        restants.append(d)
    return restants


_ONGLET_D_UN_METIER, _ONGLET_SANS_METIER = 70, 40        # la confiance dit d'où vient le lot


def _sheet_to_detection(sheet_name: str) -> Optional[LotDetection]:
    """Map a single sheet name to a LotDetection, or None if irrelevant."""
    name = sheet_name.strip()
    if not name or _is_ignored_sheet(name):
        return None

    # Explicit "Lot N" / "Lot NA" in sheet name
    m = re.search(r'\blot\s*[nN°º]*\s*(\d{1,2}(?:\.\d{1,2})?[A-Za-z]?)\b', name, re.IGNORECASE)
    if m:
        raw_id = m.group(1)
        lot_id = _lot_id_from_raw(raw_id)
        label = _intitule(re.sub(r'(?i)lot\s*[nN°º]*\s*\d+(?:\.\d+)?[a-z]?[\s:\-–—]*', '', name))
        if _piece_generale(lot_id, label):
            return None
        nom = f"Lot {raw_id} — {label}" if label else f"Lot {raw_id}"
        return LotDetection(id=lot_id, nom=nom, confidence=85, sources=["excel"])

    if _ONGLET_GENERAL.match(_normalize(name)):
        return None

    # Onglet nommé par un métier (« Electricité », « Plomberie ») : le RANG de la famille
    # BTP n'est pas un numéro de lot (avant : Electricité devenait le lot 5 « Façades »).
    # Lot désigné par son nom ; _rapprocher_onglets le relie au lot du RC qui porte le
    # même métier.
    if _famille(name) is not None:
        safe_key = re.sub(r'[^a-z0-9]', '_', _normalize(name))[:20]
        return LotDetection(id=f"lot_sheet_{safe_key}", nom=_intitule(name), confidence=_ONGLET_D_UN_METIER, sources=["excel"])

    # Synthetic fallback
    if len(name) >= 4 and not name.isdigit():
        safe_key = re.sub(r'[^a-z0-9]', '_', _normalize(name))[:20]
        return LotDetection(id=f"lot_sheet_{safe_key}", nom=_intitule(name), confidence=_ONGLET_SANS_METIER, sources=["excel"])

    return None


def detect_lots_from_excel(file_path: str) -> List[Dict]:
    """
    Parse sheet names (and cell content) from an Excel or ODS file.
    AMÉLIORATION 1: supports .xls, .xlsx, .ods
    AMÉLIORATION 3: catches password-protected files with clear warning
    AMÉLIORATION 7: detects tranches in cell headers
    Returns list of dicts {id, nom, confidence, sources, tranches?}.
    """
    path = Path(file_path)
    if not path.exists():
        logger.warning("Fichier spreadsheet introuvable : %s", fichier_sans_nom(file_path))
        return []
    try:
        from services.garde_archives import controler_tableur
        controler_tableur(path)   # bombe de décompression : jamais ouverte
    except Exception as e:
        logger.warning("Tableur non ouvert pour la détection des lots (%s) : %s", fichier_sans_nom(path), motif(e))
        return []

    suffix = path.suffix.lower()
    if suffix == ".xlsm":     # classeur avec macros : même format qu'un .xlsx
        suffix = ".xlsx"
    sheet_names: List[str] = []
    # Classeur ouvert UNE fois et transmis aux scans (avant : 3 ouvertures, soit
    # 3 lectures complètes des chaînes partagées — 44 s sur les 6 DPGF de Gueux).
    wb = None

    # ── Read sheet names ───────────────────────────────────────────────────────
    try:
        if suffix == ".xls":
            import xlrd
            try:
                wb = ouvrir_xls(path)
                sheet_names = wb.sheet_names()
            except xlrd.biffh.XLRDError as e:
                err_str = str(e).lower()
                if "password" in err_str or "encrypted" in err_str or "workbook" in err_str:
                    logger.warning("Fichier Excel protégé par mot de passe : %s", fichier_sans_nom(path))
                    return [{"id": "!!", "nom": "Fichier Excel protégé — ouvrez-le et renvoyez-le sans protection",
                             "confidence": 0, "sources": ["error"]}]
                raise

        elif suffix == ".xlsx":
            import openpyxl
            try:
                wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
                sheet_names = wb.sheetnames
            except Exception as e:
                err_str = str(e).lower()
                if "password" in err_str or "encrypted" in err_str or "protected" in err_str or "invalid file" in err_str:
                    logger.warning("Fichier Excel protégé par mot de passe : %s", fichier_sans_nom(path))
                    return [{"id": "!!", "nom": "Fichier Excel protégé — ouvrez-le et renvoyez-le sans protection",
                             "confidence": 0, "sources": ["error"]}]
                raise

        elif suffix == ".ods":
            sheet_names = _get_ods_sheet_names(file_path)
            if not sheet_names:
                return []

        else:
            return []

    except Exception as e:
        logger.error("Erreur lecture spreadsheet (%s) : %s", fichier_sans_nom(file_path), motif(e))
        return []

    logger.info("Tableur %s : %d onglet(s)", fichier_sans_nom(path), len(sheet_names))

    try:
        # ── Strategy A: sheet names ────────────────────────────────────────────
        lots: Dict[str, LotDetection] = {}
        onglets = [det for det in map(_sheet_to_detection, sheet_names) if det]
        # Un onglet sans numéro ni métier (« Variante bois ») n'est un lot que parmi d'autres nommés par le leur
        metiers = sum(det.confidence == _ONGLET_D_UN_METIER for det in onglets) >= 2
        for det in onglets:
            if metiers or det.confidence != _ONGLET_SANS_METIER:
                lots.setdefault(det.id, det)

        # ── Strategy B: cell content scan (≤2 non-ignored sheets) ─────────────
        non_ignored = [s for s in sheet_names if not _is_ignored_sheet(s)]
        if len(non_ignored) <= 2:
            cellules = _scan_excel_cell_content_for_lots(file_path, sheet_names, wb=wb)
            if len(non_ignored) == 1 and any(titre for _, titre in cellules.values()):
                # Une trame reprise d'un autre dossier : l'onglet dit encore « lot 04 », le titre du tableau « LOT 02 ».
                lots = {i: d for i, d in lots.items() if i in cellules or not _numero(i)}
            for det, _titre in cellules.values():
                lots.setdefault(det.id, det)

        # ── AMÉLIORATION 7: detect tranches ───────────────────────────────────
        tranches = _detect_tranches_in_excel(file_path, sheet_names, wb)
        if tranches:
            logger.info("Tableur %s : %d tranche(s) détectée(s)", fichier_sans_nom(path), len(tranches))
            # Attach tranches to all detected lots from this file
            for det in lots.values():
                det.tranches = tranches

        return [d.to_dict() for d in sorted(lots.values(), key=lambda x: _sort_key(x.id))]
    finally:
        if suffix == ".xlsx" and wb is not None:
            wb.close()


# ─── Text detection ────────────────────────────────────────────────────────────

# Les deux colonnes qui font un tableau des lots : le numéro (« N° du lot », « Lot(s) », « Lot n° ») et l'intitulé (« Désignation »,
# « Corps d'état »…), dans l'un ou l'autre ordre ; « N° | Désignation du lot » en est un aussi. Rien d'autre que des titres de colonnes :
# une phrase n'ouvre pas un tableau.
_COLONNE_NUMERO = r"(?:(?:num[eé]ros?|n[°ºo]s?\.?)\s?(?:d(?:e|u|es)\s)?lots?|lots?\s?(?:\(s\))?\s?(?:n[°ºo]s?\.?)?)"
_COLONNE_INTITULE = r"(?:intitul[eé]s?|d[eé]signations?|libell[eé]s?|d[eé]nominations?|descriptions?|natures?|objets?|travaux|corps\sd\W?\s?[eé]tats?)"
_AUTRE_ENTETE = r"(?:(?:codes?\s)?cpv|(?:montants?|estimations?)(?:\s[^\s.;:?!]+){0,2})"      # entre les deux : « Lot | CPV | Désignation »
_ENTETE_DU_TABLEAU = re.compile(
    rf"(?:{_COLONNE_NUMERO}[ |]+(?:{_AUTRE_ENTETE}[ |]+)?{_COLONNE_INTITULE}|(?:num[eé]ro|n[°ºo]|r[eé]f(?:[eé]rence)?)\s?\.?[ |]+(?:{_COLONNE_INTITULE}\s(?:d(?:e|u|es)\s)?)?lots?"
    rf"|{_COLONNE_INTITULE}(?:\sd(?:e|u|es)\slots?)?[ |]+{_COLONNE_NUMERO})(?!\w)[^.;:?!]{{0,80}}",
    re.IGNORECASE,
)


def _apres_les_entetes(lignes: List[str]) -> List[int]:
    """La ligne qui suit chaque en-tête du tableau des lots, écrit sur une ligne ou une cellule par ligne (trois au plus). Sans cet en-tête,
    une suite « 1 ⏎ OBJET… ⏎ 2 ⏎ CONDITIONS… » est un sommaire. Il y en a un par page quand le tableau en couvre plusieurs."""
    courtes = [" ".join(ligne.split()) if len(ligne) <= 160 else "." for ligne in lignes]
    fins = []
    for i in range(len(courtes)):
        fin = next((i + k for k in (1, 2, 3) if courtes[i] and _ENTETE_DU_TABLEAU.fullmatch(" ".join(courtes[i:i + k]).strip())), None)
        if fin is not None:
            fins.append(fin)
    return fins


def _suite_d_intitule(label: str) -> bool:
    """Le libellé se poursuit-il sur la ligne suivante ? Oui s'il finit sur un tiret ou
    un connecteur (« Cloisons – Doublages – »)."""
    return bool(re.search(r'(?:[-–—,/&]|\b(?:et|de|du|des|d|à|en))\s*$', label.strip(), re.IGNORECASE))


# Une ligne qui poursuit celle du dessus s'ouvre sur un tiret, une virgule, une parenthèse ou une minuscule (« page 4 » : un pied de page).
_POURSUIT = re.compile(r'[-–—,/&+(]|(?!page\b)[a-zà-öø-ÿœ]')


# Hors d'un tableau, une ligne plus courte n'a pas été coupée par la marge : ce qui la suit n'est pas la fin de l'intitulé.
_LIGNE_PLEINE = 40


def _suivant(lignes: List[str], i: int, ouvre_un_lot) -> Optional[int]:
    """La ligne du lot suivant, si elle vient dans les trois après celle du lot, `i`."""
    return next((k for k in range(i + 1, min(i + 4, len(lignes))) if ouvre_un_lot(lignes[k])), None)


def _avec_la_suite(label: str, lignes: List[str], debut: int, suivant: Optional[int]) -> str:
    """Un intitulé écrit sur deux ou trois lignes, dans une colonne étroite : celles qui le séparent du lot suivant. Plus de deux, ou un
    numéro parmi elles, c'est un saut de page.

    Le dernier lot n'a pas de suivant. La ligne d'après n'y finit l'intitulé que si celle du lot est pleine et qu'elle s'ouvre sur une
    minuscule ou une parenthèse ; un tiret ouvre une autre liste."""
    if suivant is None:
        ligne = lignes[debut].strip() if debut < len(lignes) else ""
        return f"{label} {ligne}" if len(label) >= _LIGNE_PLEINE and _POURSUIT.match(ligne) and ligne[0] not in "-–—,/&+" else label
    entre = [l.strip() for l in lignes[debut:suivant] if l.strip()]
    if len(entre) > 2 or any(l[0].isdigit() for l in entre):
        return label
    for ligne in entre:
        if not (_suite_d_intitule(label) or _POURSUIT.match(ligne)):
            break
        label = f"{label} {ligne}"
    return label


def _paires_verticales(scan_lines: List[str], debut: int) -> List[tuple]:
    """(numéro, intitulé, index de la ligne du libellé) des lots écrits une cellule par ligne, sous l'en-tête qui finit avant `debut`.

    Conditions : numéros croissants (un saut est permis si la rangée suit immédiatement), au moins trois rangées, ou les seuls lots 1
    et 2. Tolère, entre deux rangées, un intitulé sur deux lignes et quelques lignes de saut de page (en-tête ou pied de page, numéro de
    page) : on reprend à la rangée suivante."""
    n = len(scan_lines)

    def rangee(i: int):
        """(numéro, première ligne du libellé) si la ligne i ouvre une rangée."""
        if i + 1 >= n:
            return None
        m = _LOT_NUM_ALONE.match(scan_lines[i])
        nxt = scan_lines[i + 1].strip()
        if m and nxt and not _LOT_NUM_ALONE.match(nxt) and not nxt[0].isdigit() and len(nxt) >= 3:
            return m.group(1), nxt
        return None

    def suivante(i: int, attendu: int):
        """Index de la rangée n° `attendu` dans les 5 lignes à partir de i, ou None."""
        for j in range(i, min(i + 5, n)):
            r = rangee(j)
            if r and int(r[0]) == attendu:
                return j
        return None

    i = debut
    while i < n and rangee(i) is None:
        i += 1   # lignes d'introduction éventuelles entre l'en-tête et la 1re rangée
        if i - debut > 6:
            return []
    pairs: List[tuple] = []
    while i < n:
        r = rangee(i)
        if r is None:
            break
        numero, label = int(r[0]), r[1]
        j = i + 2
        suite = suivante(j, numero + 1)
        if suite is None:
            # Numéro qui saute (lot 12 absent de la liste : « 11 » puis « 13 ») : accepté
            # seulement s'il suit immédiatement, sans ligne parasite entre les deux.
            suivant = rangee(j)
            if suivant and int(suivant[0]) > numero:
                suite = j
        pairs.append((r[0], _avec_la_suite(label, scan_lines, j, suite), i + 1))
        if suite is None:
            break
        i = suite
    return pairs if len(pairs) >= 3 or [int(numero) for numero, _, _ in pairs] == [1, 2] else []


def _extract_description_excerpt(line_idx: int, lines: List[str]) -> str:
    """Take a 250-char excerpt after the line at line_idx.

    Use case: when we just spotted "Lot 5 — Façade" we grab the next ~3
    non-empty lines so the UI can show a hint of the CCTP description
    under the title. Excerpt is stripped to a clean sentence.
    """
    chunks: List[str] = []
    total = 0
    for line in lines[line_idx + 1: line_idx + 12]:
        s = line.strip()
        if not s:
            if chunks:
                break
            continue
        # Skip lines that look like the next lot heading.
        if _LOT_LINE.match(s) or _LOT_TABLE_ROW_NUM.match(s) or _LOT_NUM_ALONE.match(s):
            break
        chunks.append(s)
        total += len(s)
        if total >= 220:
            break
    excerpt = " ".join(chunks).strip()
    if len(excerpt) > 250:
        excerpt = excerpt[:247].rstrip() + "…"
    return excerpt


# « 01 Gros œuvre », « 1 - Gros œuvre », « 1. Gros œuvre », « • 1) Gros œuvre ». Sous un en-tête sûr seulement : ailleurs, « 3. Durée du
# marché » est un article.
_RANGEE = re.compile(r'^[\s•*·–—-]*(\d{1,2})(?:\s{1,6}|\s?[.):–—-]\s{0,3})(\S.+)')
# Le code CPV ou l'estimation, quand leur colonne vient avant celle de l'intitulé.
_COLONNE_DEVANT = re.compile(
    r'^[\s\-–—:|]*(?:(?:CPV\W{0,3})?\d{8}(?:-\d)?|\d{1,3}(?:[\s.]?\d{3}){0,3}(?:,\d{1,2})?\s?(?:€|euros?\b)(?:\s?H\.?T\b\.?)?)[\s\-–—:|]+(?=[^\W\d_])',
    re.IGNORECASE,
)

_NOMBRE = re.compile(r'\d+(?![^\W\d_])')      # « 45 | 000 € », « 1 | .1 Objet » ; « 1er étage » est un intitulé


# « … les articles R. 2122- ⏎ 7 du Code de la commande publique » : une phrase coupée par la marge, pas la rangée du lot 7
_PROSE = re.compile(r"(?:du|des?|d['’]|l['’]|les?|la|et|ou|aux?|à|en|par|pour|sur|dans)(?:\b|(?<=['’]))")


def _lot_du_tableau(raw_id: str, label: str, lignes: List[str], i: int) -> Optional[LotDetection]:
    lot_id, label = _lot_id_from_raw(raw_id), _intitule(label)
    if not lot_id or _piece_generale(lot_id, label):
        return None
    return LotDetection(id=lot_id, nom=f"Lot {raw_id} — {label}" if label else f"Lot {raw_id}", confidence=90, sources=["rc_table", "rc_text"],
                        description_long=_extract_description_excerpt(i, lignes))


def _lots_en_rangees(lignes: List[str], debut: int, motif: re.Pattern) -> List[LotDetection]:
    """Une rangée par ligne, à partir de `debut`, jusqu'à trois lignes de suite qui n'en sont pas."""
    lots: Dict[str, LotDetection] = {}
    lettres: List[tuple] = []   # (lettre, ligne, lot) — validées après coup
    manquees = 0
    for i in range(debut, len(lignes)):
        rangee = motif if motif.match(lignes[i]) else _LOT_TABLE_ROW_ALPHA
        m = rangee.match(lignes[i])
        texte = _COLONNE_DEVANT.sub('', m.group(2)) if m else ""
        if not m or (_NOMBRE.match(texte) and not _NUMERO_DE_MARCHE.match(texte)) or _PROSE.match(texte):
            if lignes[i].strip():
                manquees += 1
                if manquees >= 3:
                    break
            continue
        manquees = 0
        det = _lot_du_tableau(m.group(1), _avec_la_suite(_sans_colonnes(texte), lignes, i + 1, _suivant(lignes, i, rangee.match)), lignes, i)
        if det is None:
            continue
        if rangee is _LOT_TABLE_ROW_ALPHA:
            lettres.append((m.group(1), lignes[i], det))
        else:
            lots.setdefault(det.id, det)
    for _lettre, _ligne, det in _lignes_alpha_valides(lettres):
        lots.setdefault(det.id, det)
    return list(lots.values())


def _lots_en_colonnes(lignes: List[str], debut: int) -> List[LotDetection]:
    """Une cellule par ligne, comme un PDF rend souvent un tableau : « 01 ⏎ Démolition… ⏎ 02 ⏎ Étanchéité »."""
    lots = (_lot_du_tableau(numero, label, lignes, i) for numero, label, i in _paires_verticales(lignes, debut))
    return [det for det in lots if det]


# Au-delà, ce n'est plus un règlement : chaque en-tête fait relire tout ce qui le suit.
_ENTETES_MAX = 10


def _lots_des_tableaux(lignes: List[str]) -> List[LotDetection]:
    """Les lots de chaque tableau qui en porte l'en-tête, et de la première ligne qui parle d'une liste de lots. Un en-tête sûr annonce
    deux lots au moins ; le premier tableau qui nomme un lot fait foi."""
    surs = _apres_les_entetes(lignes)[:_ENTETES_MAX]
    large = next((i + 1 for i, ligne in enumerate(lignes) if _LOT_TABLE_HEADER.search(ligne)), None)
    lots: Dict[str, LotDetection] = {}
    for debut in sorted({*surs, large} - {None}):
        trouves = _lots_en_rangees(lignes, debut, _RANGEE) if debut in surs else []
        if len(trouves) < 2:
            trouves = _lots_en_colonnes(lignes, debut) if debut in surs else []
        if not trouves and debut == large:
            trouves = _lots_en_rangees(lignes, debut, _LOT_TABLE_ROW_NUM)
            # « 2 Allotissement : liste des lots ⏎ 3 Durée du marché » : l'article suivant du sommaire, pas le lot 3.
            if trouves and lignes[debut - 1].lstrip()[:1].isdigit() and trouves[0].id != "lot1":
                trouves = []
        for det in trouves:
            lots.setdefault(det.id, det)
    return list(lots.values())


# La phrase qui ouvre la liste finit sur les lots : « … répartis en 3 lots désignés ci-dessous : ».
_FINIT_SUR_LES_LOTS = re.compile(r'\blots?\b[^.,;?!]{0,60}$', re.IGNORECASE)


def _lots_sous_l_annonce(lignes: List[str]) -> List[LotDetection]:
    """« Les travaux sont répartis en 3 lots : ⏎ 1 – Gros œuvre ⏎ 2 – Charpente ⏎ 3 – Plomberie » : autant de lignes numérotées que la
    phrase en annonce, ni plus ni moins."""
    for debut, nombre in _annonces(lignes)[:_ENTETES_MAX]:
        for lots in (_lots_en_rangees(lignes, debut, _RANGEE), _lots_en_colonnes(lignes, debut)):
            if nombre > 1 and [det.id for det in lots] == [f"lot{n}" for n in range(1, nombre + 1)]:
                return lots
    return []


def _annonces(lignes: List[str]) -> List[Tuple[int, int]]:
    """(ligne d'après, nombre de lots) pour chaque phrase qui annonce des lots et finit dessus."""
    fins = [i for i, ligne in enumerate(lignes) if _FINIT_SUR_LES_LOTS.search(ligne[-120:])]
    nombres = [(i + 1, extract_announced_lot_count(" ".join(lignes[max(0, i - 1):i + 1])[-400:])) for i in fins]
    return [(debut, nombre) for debut, nombre in nombres if nombre]


def debuts_de_liste(lignes: List[str]) -> List[int]:
    """Les lignes où une liste de lots peut commencer : après l'en-tête d'un tableau, après la phrase qui les annonce."""
    return sorted({*_apres_les_entetes(lignes), *(debut for debut, _ in _annonces(lignes))})


def _sans_nomenclature(lignes: List[str]) -> List[str]:
    """Sans les lignes de code CPV, ni la fin de leur libellé : « 45262522-6 Travaux de ⏎ maçonnerie. »"""
    gardees: List[str] = []
    coupee = False
    for ligne in lignes:
        if _LIGNE_CPV.match(ligne):
            coupee = not ligne.rstrip().endswith(".")
        elif coupee and ligne.strip()[:1].islower():
            coupee = False
        else:
            gardees.append(ligne)
            coupee = False
    return gardees


def _detect_lots_from_rc_text(text: str, doc_type: str) -> List[LotDetection]:
    """Extract lots from document text (RC, CCAP, or any doc with RC markers)."""
    reglement = doc_type in (*types_portant("rc"), "ccap") or bool(_RC_MARKER.search(text[:5000]))
    nombre = 500 if reglement else 200
    # Des lignes bornées, sans suite de blancs : les motifs relisent une suite autant de fois qu'elle a de signes, et tout le serveur
    # attend pendant ce temps. « Lot » suivi de 20 000 espaces l'arrêtait dix secondes ; le double, quatre fois plus.
    scan_lines = [re.sub(r'[^\S\t]+', ' ', ligne[:2000]) for ligne in text.splitlines()[:nombre]]
    scan_lines = _sans_nomenclature(scan_lines)

    return (_lots_des_tableaux(scan_lines) or _lots_sous_l_annonce(scan_lines) or _lots_cites(scan_lines, reglement)
            or _lots_sans_numero(scan_lines))


def _lots_cites(lignes: List[str], reglement: bool) -> List[LotDetection]:
    """Les lots que le texte cite : « Lot 1 : Gros œuvre », « Lot A », « Lot 3 et 4 ». Le nom vient d'un titre, sinon de la ligne d'en dessous
    (dans un règlement), sinon de la première phrase qui cite le lot."""
    lignes = [morceau for ligne in _numero_a_cote(lignes) for morceau in _un_lot_par_ligne(ligne)]
    dessous = _noms_dessous(lignes) if reglement else {}
    lots: Dict[str, LotDetection] = {}
    rangs: Dict[str, int] = {}      # 2 : un titre ; 1 : la ligne d'en dessous ; 0 : une phrase, ou rien
    for i, ligne in enumerate(lignes):
        for m in _LOT_LINE.finditer(ligne):
            lot_id = _lot_id_from_raw(m.group(1))
            if lot_id is None:
                continue
            # Le motif s'arrête à 80 caractères (un autre lot suit parfois sur la ligne) ; l'intitulé va jusqu'à ce lot, ou jusqu'au bout.
            reste = ligne[m.end(1):m.end()] + re.match(r'(?i)(?:(?!\blot\b).)*', ligne[m.end():]).group(0)

            # « Lot 3 et 4 : Menuiseries » : deux lots qui portent la même désignation.
            ids_lot = [(m.group(1), lot_id)]
            if suite := _LOT_ET_SUIVANT.match(reste):
                autre = _lot_id_from_raw(suite.group(1))
                if autre and autre != lot_id:
                    ids_lot.append((suite.group(1), autre))
                reste = reste[suite.end():]

            nom = reste.lstrip(' \t.:—-–')
            nomenclature = bool(_CODE_CPV.match(nom))
            if nomenclature:
                nom = next(filter(None, (morceau.strip(' /') for morceau in _CODE_CPV.split(nom))), "")
            titre = not nomenclature and (
                bool(_OUVRE_UN_NOM.match(reste)) or (nom[:1].isupper() and bool(_OUVRE_LA_LIGNE.match(ligne))))
            phrases = _FIN_DE_PHRASE.split(nom or dessous.get(i, ""))
            label = _sans_colonnes(phrases[0])
            if len(phrases) == 1 and len(label) >= _LIGNE_PLEINE:
                label = _avec_la_suite(label, lignes, i + 1, _suivant(lignes, i, _LOT_LINE.search))
            label = _intitule(label)
            # « Critères de jugement, lot n° 1 : ........ 11 », au sommaire ; « CCTC - Lot 0, version A du 11/12/2026 »
            if len(re.findall(r'[^\W\d_]', label)) < 2 or _VERSION.match(label):
                label = ""
            if _piece_generale(lot_id, label):
                continue
            rang = 0 if not label else 2 if nom and titre else 1 if not nom else 0
            for numero, lid in ids_lot:
                if rang > rangs.get(lid, -1) or (rang == rangs[lid] == 2 and _OUVRE_LA_LIGNE.match(ligne)
                                                 and _mieux_ecrit(label, _designation(lots[lid].nom))):
                    rangs[lid] = rang
                    lots[lid] = LotDetection(
                        id=lid, nom=f"Lot {numero} — {label}" if label else f"Lot {numero}", confidence=80, sources=["rc_text"],
                        description_long=_extract_description_excerpt(i, lignes),
                        avec=[autre for _, autre in ids_lot] if len(ids_lot) > 1 and not nomenclature else [],
                    )
    return list(lots.values())


_VERSION = re.compile(r'(?:version|indice|ind|r[eé]v(?:ision)?)\b\W*(?:\w{1,3}(?:$|\W+(?:du|en|au)\b)|$)', re.IGNORECASE)


def _mieux_ecrit(nom: str, connu: str) -> bool:
    """« Maçonnerie » dit « MACONNERIE » avec sa cédille ; un autre nom ne prend pas la place du premier."""
    mots, connus = (set(re.findall(r'[a-z]{4,}', _normalize(texte))) for texte in (nom, connu))
    return connu.isupper() and not nom.isupper() and bool(mots & connus)


# Un point finit la phrase, sauf dans un nombre ou un sigle (« V.R.D. Les travaux comprennent… »).
_FIN_DE_PHRASE = re.compile(r'(?<!\d)(?<!\b[A-Z])\.(?!\d)|(?<=\b[A-Z]\.)\s+(?=[A-ZÀ-Ý][a-zà-ÿ])')

# « Lot 3 et 4 », « Lot 3 et lot 4 » : la suite « et 4 » après le premier numéro.
_LOT_ET_SUIVANT = re.compile(r'\s+(?:et|&)\s+(?:lot\s*n?°?\s*)?(\d{1,2}[A-Za-z]?)\b', re.IGNORECASE)

# « Lot 2 : », « lot n° 2 – », « lot 2 « » : un numéro suivi de son intitulé.
_TETE_DE_LOT = re.compile(r'(?<![^\W\d_])lot(?![^\W\d_])\s*[nN°º]*\s*\d{1,2}(?:\.\d{1,2})?[A-Za-z]?\s*[:–—«-]\s*(?=\S)', re.IGNORECASE)


# « Lot 1 : gros œuvre », et « Lot 1 Gros œuvre » en tête de ligne, sont des titres ; « le lot 1 doit être fini avant… » est une phrase.
_OUVRE_UN_NOM = re.compile(r'\s*[:—–«“"(-]')
_OUVRE_LA_LIGNE = re.compile(r'[\s\-–—•*·]*lot\b', re.IGNORECASE)
_LOT_SEUL = re.compile(r'[\s\-–—•*·]*lot\s?(?:num[eé]ro|n?[°ºo]?\.?)\s?(?P<numero>\d{1,2}(?:\.\d{1,2})?[a-z]?)?\s?[:.–—-]?\s?', re.IGNORECASE)
# Ce qui suit « Lot 1 » à la ligne sans en être le nom : une autre colonne, une réponse de formulaire, un article.
_PAS_UN_NOM = re.compile(
    r"(?:oui|non|n[ée]ant|sans\s+objet|obligatoire|facultati|conseill|recommand|montant|prix|estim|date|d[ée]lai|dur[ée]e|quali|visite|crit[èe]re"
    r"|pond[ée]r|mini|maxi|candidat|titulaire|attribu|total|variante|tranche|option|code|cpv|article|page|m\.|mme)", re.IGNORECASE)


def _numero_a_cote(lignes: List[str]) -> List[str]:
    """« Lot ⏎ 1 ⏎ Gros œuvre », une cellule par ligne : le numéro revient à côté du mot."""
    sortie: List[str] = []
    for ligne in lignes:
        seul = _LOT_SEUL.fullmatch(sortie[-1]) if sortie and len(sortie[-1]) <= 40 else None
        if seul and not seul.group("numero") and _LOT_NUM_ALONE.match(ligne):
            sortie[-1] = f"{sortie[-1].rstrip()} {ligne.strip()}"
        else:
            sortie.append(ligne)
    return sortie


def _noms_dessous(lignes: List[str]) -> Dict[int, str]:
    """« Lot 1 ⏎ Gros œuvre ⏎ Lot 2 ⏎ Charpente » : le nom est sous le numéro, comme un PDF rend souvent un tableau. Le nom par index de la
    ligne « Lot 1 » ; deux lots au moins, de noms différents, sinon ce n'est pas la liste des lots."""
    noms: Dict[int, str] = {}
    premiers: Dict[str, str] = {}
    for i, ligne in enumerate(lignes):
        seul = _LOT_SEUL.fullmatch(ligne) if len(ligne) <= 40 else None
        if not seul or not seul.group("numero"):
            continue
        j = next((k for k in range(i + 1, min(i + 3, len(lignes))) if lignes[k].strip()), i)
        nom = lignes[j].lstrip(' \t:—–-').rstrip()
        if j > i and len(nom) >= 3 and (nom[0].isupper() or nom[0] in '«“"') and not (
                _PAS_UN_NOM.match(nom) or _MOTS_NON_METIER.match(nom) or _LOT_LINE.match(nom)):
            noms[i] = _avec_la_suite(nom, lignes, j + 1, _suivant(lignes, j, _LOT_LINE.search))
            premiers.setdefault(seul.group("numero").lstrip("0"), _normalize(noms[i]))
    return noms if len(premiers) >= 2 and len(set(premiers.values())) == len(premiers) else {}


def _un_lot_par_ligne(ligne: str) -> List[str]:
    """« Trois lots : lot 1 : gros œuvre, lot 2 : façades et lot 3 : peinture » → une ligne par lot : les suivants se perdaient dans le
    nom du premier. Un lot cité entre parenthèses (« hors lot 6 : peinture ») n'ouvre pas de ligne."""
    tetes = [m.start() for m in _TETE_DE_LOT.finditer(ligne)]
    profondeurs = [ligne.count("(", 0, t) - ligne.count(")", 0, t) for t in tetes]
    coupes = [t for t, p in zip(tetes[1:], profondeurs[1:]) if p == profondeurs[0]]
    bornes = [0, *coupes, len(ligne)]
    return [_sans_liaison(ligne[a:b]) for a, b in zip(bornes, bornes[1:])] if coupes else [ligne]


def _sans_liaison(texte: str) -> str:
    """« Lot 2 : façades, et » → « Lot 2 : façades »."""
    texte = texte.rstrip(' \t,;/|–—-')
    return texte[:-3].rstrip(' \t,;/|–—-') if texte.lower().endswith(' et') else texte

# Ligne de liste : « - Lot Maçonnerie », « Lot Couverture zinc ». Le mot qui suit « Lot »
# doit commencer par une majuscule (un métier), pas par un article ni « unique ».
_LOT_SANS_NUMERO = re.compile(
    r"[\s\-–—•*·]*(?i:lot)\s+(?!(?i:unique|n\W|\d)\b)([A-ZÀ-ÖØ-Þ][^.:;]{2,58})\s*")
_MOTS_NON_METIER = re.compile(r"^(?:(?:Le|La|Les|De|Du|Des|Un|Une|Voir|Cf|Selon)\b|Concern)", re.IGNORECASE)


def _lots_sans_numero(scan_lines: List[str]) -> List[LotDetection]:
    """« Lot Maçonnerie », « Lot Couverture zinc » listés sans numéro. Deux au moins :
    une mention isolée (« le lot Maçonnerie ») est une phrase, pas une liste de lots.
    L'identifiant vient du métier (lot_nom_<métier>), jamais d'un numéro inventé."""
    trouves: Dict[str, LotDetection] = {}
    for ligne in scan_lines:
        m = _LOT_SANS_NUMERO.fullmatch(ligne)
        label = re.sub(r'\s+', ' ', m.group(1)).strip(' -–—') if m else ""
        if not label or _MOTS_NON_METIER.match(label) or _NOT_A_LOT_LABEL.search(label):
            continue
        cle = re.sub(r'[^a-z0-9]', '_', _normalize(label))[:30].strip('_')
        if cle:
            trouves.setdefault(f"lot_nom_{cle}", LotDetection(
                id=f"lot_nom_{cle}", nom=f"Lot — {label}", confidence=60, sources=["rc_text"]))
    return list(trouves.values()) if len(trouves) >= 2 else []


# ─── Filename detection ───────────────────────────────────────────────────────

def _detect_lots_from_filenames(filenames: List[str]) -> List[LotDetection]:
    """Detect lots referenced directly in file names (confidence 55)."""
    return [LotDetection(id=f"lot{numero}", nom=f"Lot {numero}", confidence=55, sources=["filename"])
            for numero in dict.fromkeys(n for nom in filenames for n in _lots_du_nom(nom))]


def _lots_du_nom(filename: str) -> List[str]:
    """« CCTP lot 00.pdf » porte les clauses de tous les lots : il n'en nomme aucun."""
    return [numero for numero in lots_cites(filename) if numero != "0"]


# ─── Multi-source merging (AMÉLIORATION 10) ───────────────────────────────────

def _noms_du_rc(dets: List[LotDetection], doc_type: str) -> None:
    """Le règlement de consultation fait foi pour les noms : à confiance égale, son
    libellé prime sur celui du CCAP ou d'une autre pièce."""
    if doc_type in types_portant("rc"):
        for d in dets:
            d.nom_confidence = d.confidence + 5


def _rang_nom(nom: str, sources: List[str], confiance: int) -> tuple:
    """Rang d'un libellé de lot : (nom qui dit quelque chose, vient du RC, confiance
    de la source). Le plus long ne gagne plus qu'à rang égal : un libellé de CCAP
    ou de cellule qui s'allonge d'une clause ne prend pas la place du tableau du RC."""
    return (_has_label_body(nom), "rc_text" in sources, confiance)


def _merge_detections(*source_lists: List[LotDetection]) -> List[LotDetection]:
    """
    Merge lot detections from multiple sources.
    Nom : celui de la source la mieux classée (voir _rang_nom) ; à rang égal, le
    plus descriptif (libellé le plus long), puis le premier rencontré.
    Confidence: +15 per additional source confirmation (max 100).
    """
    merged: Dict[str, LotDetection] = {}
    rangs: Dict[str, tuple] = {}   # lot → rang du nom retenu

    for source_list in source_lists:
        for det in source_list:
            conf_nom = det.nom_confidence if det.nom_confidence is not None else det.confidence
            rang = _rang_nom(det.nom, det.sources, conf_nom)
            if det.id not in merged:
                merged[det.id] = LotDetection(
                    id=det.id,
                    nom=det.nom,
                    confidence=det.confidence,
                    sources=list(det.sources),
                    tranches=list(det.tranches),
                    description_long=det.description_long,
                    nom_confidence=conf_nom,
                    avec=list(det.avec),
                )
                rangs[det.id] = rang
                continue

            existing = merged[det.id]
            for src in det.sources:
                if src not in existing.sources:
                    existing.sources.append(src)
                    existing.confidence = min(100, existing.confidence + 15)

            # Le RC est la SOURCE DE VÉRITÉ des noms (conflit réel : Excel mal
            # étiqueté vs liste officielle du RC) ; à rang égal, le plus
            # descriptif gagne (AMÉLIORATION 10).
            if rang > rangs[det.id]:
                existing.nom, rangs[det.id] = det.nom, rang
                existing.nom_confidence = conf_nom
            elif rang == rangs[det.id]:
                existing.nom = _best_label(existing.nom, det.nom, prefer_a=True)

            # Pick the longest description excerpt across sources.
            if len(det.description_long) > len(existing.description_long):
                existing.description_long = det.description_long

            for a in det.avec:
                if a not in existing.avec:
                    existing.avec.append(a)

            # Merge tranches
            for t in det.tranches:
                if t not in existing.tranches:
                    existing.tranches.append(t)

    return sorted(merged.values(), key=lambda x: _sort_key(x.id))


# ─── « Lot 3 et 4 » : un lot ou deux, jamais deux lots du même nom ───────────

_NUM_LOT = r'(?:\d{1,2}(?:\.\d{1,2})?[a-z]?|[A-Z])'
# « Lot 3 — », « Lots 3 et 4 — », « Lot 7.1 — », « Lot A — », « Lot 3 » nu, « Lot — » ;
# la désignation est ce qui suit.
_PREFIXE_LOT = re.compile(
    rf'^\s*(?i:lots?)\s*(?P<num>{_NUM_LOT})?(?:\s*(?:,|(?i:et)|&)\s*{_NUM_LOT})*\s*(?:[—–:-]\s*|$)')
# Ancien repli « Menuiseries — lot 3 » : plus produit, toujours lu (noms déjà enregistrés).
_SUFFIXE_REPLI = re.compile(r'\s*[—–-]\s*lot\s+\S+$', re.IGNORECASE)
_FICHIER_APRES_LOT = re.compile(
    r'(?<![^\W\d_])lot\s*n?°?\s*\d{1,2}(?:\.\d{1,2})?[a-z]?(?:\s*(?:et|&)\s*\d{1,2}[a-z]?)?\b(?P<suite>.*)$',
    re.IGNORECASE)
_MOTS_DE_PIECE = re.compile(
    r'\b(?:cctp|dpgf|bpu|dqe|ccap|cctg|ccag|ae|dc[12]|bordereau|d[ée]composition|descriptif'
    r'|prix|unitaires?|global|forfaitaire|pi[èe]ces?|[ée]crites?|ind(?:ice)?\.?\s*\w|v\d+|vf)\b', re.IGNORECASE)


def _designation(nom: str) -> str:
    """« Lot 3 — Menuiseries », « Lots 3 et 4 — Menuiseries », « Menuiseries — lot 3 »
    → « Menuiseries » ; « Lot 3 » nu → ''."""
    corps = _PREFIXE_LOT.sub('', nom or '', count=1)
    return _SUFFIXE_REPLI.sub('', corps).strip()


def _numero_du_nom(nom: str, lot_id: str) -> str:
    m = _PREFIXE_LOT.match(nom or '')
    return (m.group('num') if m and m.group('num') else lot_id.removeprefix('lot')) or lot_id


def lot_abrege(nom: str, lot_id: str) -> str:
    """« Lots 3 et 4 — Menuiseries » → « Lots 3 et 4 » ; le lot3 que le client appelle « Menuiseries » → « Lot 3 ». Un lot sans numéro
    garde son nom."""
    prefixe = _PREFIXE_LOT.match(nom)
    if prefixe and prefixe.group('num'):
        return prefixe.group(0).strip(' —–:-')
    numero = re.fullmatch(r'lot(\d.*)', lot_id)
    return f"Lot {numero.group(1)}" if numero else nom


def _designation_de_fichier(file_name: str) -> str:
    """Ce qui suit « Lot N » dans le nom d'une pièce, sans les mots de pièce :
    « CCTP Lot 03 Menuiseries extérieures.pdf » → « Menuiseries extérieures »."""
    stem = re.sub(r'(?: ?\(\d+\))*\.(?:pdf|docx?|xls[xm]?|ods|odt)$', '', file_name or '', flags=re.IGNORECASE).replace('_', ' ')
    m = _FICHIER_APRES_LOT.search(stem)
    if not m:
        return ''
    suite = _MOTS_DE_PIECE.sub(' ', m.group('suite'))
    suite = re.sub(r'\s+', ' ', suite).strip(' -–—,.;:()')
    return (suite[0].upper() + suite[1:]) if len(re.findall(r'[^\W\d_]', suite)) >= 3 else ''


def _departager_lots_jumeaux(merged: List[LotDetection], documents, onglets) -> List[LotDetection]:
    """« Lot 3 et 4 : Menuiseries » dans le RC. On suit les pièces :
    - aucune pièce propre à chacun des lots (CCTP, DPGF, BPU… dont le nom ne cite que
      le lot 3 ou que le lot 4) → UN lot, identifiant du premier numéro, dont le nom
      dit qu'il couvre les deux ;
    - chacun a ses pièces → deux lots, aux noms tirés de ces pièces quand ils
      diffèrent ; sinon le repli de _noms_sans_doublon."""
    from services import document_tagger as DT

    groupes = []
    for d in merged:
        if d.avec:
            g = {d.id, *d.avec}
            if g not in groupes:
                groupes.append(g)
    if not groupes:
        return merged

    exclusives: List[tuple] = []   # (numéro normalisé, nom de fichier)
    for doc in documents:
        tags = DT.assign_document_lots(doc.file_name, getattr(doc, 'type', 'autre') or 'autre')
        if len(tags) == 1 and tags[0] not in ('all', 'info'):
            exclusives.append((DT._normalize_lot_num(tags[0]), doc.file_name))

    for groupe in groupes:
        membres = sorted((d for d in merged if d.id in groupe), key=lambda x: _sort_key(x.id))
        if len(membres) < 2:
            continue
        noms_pieces: Dict[str, str] = {}
        avec_pieces = set()
        for m in membres:
            cle = DT._normalize_lot_num(m.id)
            fichiers = [f for n, f in exclusives if n == cle]
            tabs = [nom for i, nom in onglets if i == m.id]
            if fichiers or tabs:
                avec_pieces.add(m.id)
            noms_pieces[m.id] = next(
                (x for x in [_designation_de_fichier(f) for f in fichiers] + [_designation(t) for t in tabs] if x), '')

        if len(avec_pieces) == len(membres):
            # Deux lots (ou plus). Noms des pièces seulement s'ils sont tous là et tous différents.
            noms = [_normalize(noms_pieces[m.id]) for m in membres]
            if all(noms) and len(set(noms)) == len(noms):
                for m in membres:
                    m.nom = f"Lot {_numero_du_nom(m.nom, m.id)} — {noms_pieces[m.id]}"
            continue

        # Un seul lot : le premier numéro porte l'identifiant, le nom dit qu'ils sont ensemble.
        premier, autres = membres[0], membres[1:]
        numeros = [_numero_du_nom(m.nom, m.id) for m in membres]
        liste = f"{', '.join(numeros[:-1])} et {numeros[-1]}"
        corps = _designation(premier.nom)
        premier.nom = f"Lots {liste} — {corps}" if corps else f"Lots {liste}"
        for a in autres:
            premier.confidence = max(premier.confidence, a.confidence)
            for src in a.sources:
                if src not in premier.sources:
                    premier.sources.append(src)
            for t in a.tranches:
                if t not in premier.tranches:
                    premier.tranches.append(t)
            if len(a.description_long) > len(premier.description_long):
                premier.description_long = a.description_long
        premier.avec = []
        merged = [d for d in merged if not any(d is a for a in autres)]
    return merged


def _noms_sans_doublon(merged: List[LotDetection]) -> None:
    """Invariant de detect_all_lots : jamais deux lots du même nom.
    Les lots qui partagent une désignation prennent le format de partout dans Synorix,
    numéro d'abord : « Lot 3 — Menuiseries » (et non « Menuiseries — lot 3 »). Si deux
    noms restent identiques (même numéro lu dans le nom), l'identifiant les départage."""
    par_designation: Dict[str, List[LotDetection]] = {}
    for d in merged:
        corps = _designation(d.nom)
        if corps:
            par_designation.setdefault(_normalize(corps), []).append(d)
    for lots in par_designation.values():
        if len(lots) > 1:
            for d in lots:
                d.nom = f"Lot {_numero_du_nom(d.nom, d.id)} — {_designation(d.nom)}"
    par_nom: Dict[str, List[LotDetection]] = {}
    for d in merged:
        par_nom.setdefault(_normalize(d.nom), []).append(d)
    for lots in par_nom.values():
        if len(lots) > 1:
            for d in lots:
                d.nom = f"{d.nom} ({d.id})"


# ─── Main entry point ─────────────────────────────────────────────────────────

TYPES_QUI_DISENT_LES_LOTS = frozenset({*types_portant("rc", "ccap"), "avis", "information", "autre"})


def _dit_les_lots(doc) -> bool:
    """Le texte de cette pièce peut-il porter la liste des lots ? Pas celui d'un cadre de mémoire ou d'un formulaire, dont les titres
    numérotés (« 1 – Mode opératoire ») se liraient comme un tableau de lots, ni celui d'un CCTP, qui cite les autres lots."""
    return (getattr(doc, 'type', None) or 'autre') in TYPES_QUI_DISENT_LES_LOTS or bool(_ANNEXE_FNAME.search(doc.file_name))


def detect_all_lots(
    documents,
    uploads_root: Optional[Path] = None,
    on_progress: Optional[Any] = None,
) -> List[Dict]:
    """
    Analyse ALL document sources and return merged lot detections.

    on_progress(pct, detail) is called at each step to report progress.
    """
    documents = [d for d in documents if not de_l_existant(d.file_name)]      # un DOE a les lots de son chantier, pas ceux du marché
    dernier: list = [None]

    def _report(pct: int, detail: str) -> None:
        # Rien de neuf (même pourcentage, même libellé) → pas de rappel : le scan
        # des noms en faisait un par fichier (93 sur Gueux), chacun écrit en base.
        if not on_progress or dernier[0] == (pct, detail):
            return
        dernier[0] = (pct, detail)
        try:
            on_progress(pct, detail)
        except Exception:
            pass

    # ── Step 1: Scan filenames (0% → 5%) — interpolated per file ───────────
    filenames: List[str] = [doc.file_name for doc in documents]
    total_files = max(len(filenames), 1)
    for i in range(total_files):
        # Smooth ramp 0 → 5 instead of a single 5% jump.
        pct = int(((i + 1) / total_files) * 5)
        _report(pct, "Synorix regarde le nom des pièces…")
    filename_dets = _detect_lots_from_filenames(filenames)

    # ── Step 2: Analyse RC / CCAP / DOCX text (5% → 10%) — per file ────────
    text_dets: List[LotDetection] = []
    words = [d for d in documents if d.file_name.lower().endswith(EXTENSIONS_TEXTE) and _dit_les_lots(d)]
    if words:
        for i, doc in enumerate(words):
            pct = 5 + int(((i + 1) / len(words)) * 5)
            _report(pct, "Synorix cherche les lots dans le règlement…")
            doc_type = getattr(doc, 'type', 'autre') or 'autre'
            # Le fichier ne se lit ici que si le dépôt ne l'a pas encore fait
            text_to_scan = doc.extracted_text
            if text_to_scan is None or text_to_scan.startswith(TEXTE_PROVISOIRE):
                chemin = uploads_root / doc.file_url.removeprefix("/uploads/") if uploads_root and doc.file_url else None
                text_to_scan = _texte_word(chemin) if chemin and chemin.exists() else ""
            if text_to_scan:
                dets = _detect_lots_from_rc_text(text_to_scan, doc_type)
                _noms_du_rc(dets, doc_type)
                text_dets.extend(dets)
    else:
        # Aucun Word : la barre avance quand même.
        _report(10, "Synorix cherche les lots dans le règlement…")

    # ── Step 3: Analyse spreadsheets / DPGF (10% → 20%) — per file ────────
    excel_dets: List[LotDetection] = []
    onglets: List[tuple] = []   # (id, nom) des lots lus dans les onglets / cellules
    spreadsheet_docs = [
        d for d in documents
        if d.file_name.lower().endswith((".xls", ".xlsx", ".xlsm", ".ods"))
    ]
    excel_total = max(len(spreadsheet_docs), 1)
    if spreadsheet_docs:
        for i, doc in enumerate(spreadsheet_docs):
            pct = 10 + int(((i + 1) / excel_total) * 10)
            _report(pct, "Synorix cherche les lots dans les tableaux de prix…")
            du_nom = _lots_du_nom(doc.file_name)
            excel_dets.extend(LotDetection(id=f"lot{n}", nom=f"Lot {n}", confidence=75, sources=["excel"]) for n in du_nom)
            if uploads_root and doc.file_url:
                rel = doc.file_url.removeprefix("/uploads/")
                excel_path = uploads_root / rel
                raw = detect_lots_from_excel(str(excel_path))
                numeros = {_numero(d["id"]) for d in raw} - {""}
                if du_nom and len(numeros) == 1 and not numeros & {_numero(f"lot{n}") for n in du_nom}:
                    raw = [d for d in raw if not _numero(d["id"])]      # « DPGF LOT 02.xls », dont le seul onglet dit « lot 04 »
                for d in raw:
                    onglets.append((d["id"], d["nom"]))
                    excel_dets.append(LotDetection(
                        id=d["id"], nom=d["nom"],
                        confidence=d.get("confidence", 70),
                        sources=d.get("sources", ["excel"]),
                        tranches=d.get("tranches", []),
                    ))
    else:
        _report(20, "Synorix cherche les lots dans les tableaux de prix…")

    # ── Step 4: Scan PDF content (20% → 95%) ───────────────────────────────
    pdfs_to_scan = [d for d in documents if d.file_name.lower().endswith(".pdf") and _dit_les_lots(d)]

    total_pdfs = len(pdfs_to_scan)
    if total_pdfs == 0:
        _report(90, "Synorix cherche les lots dans les pièces…")
    for idx, doc in enumerate(pdfs_to_scan):
        # Report on every doc for small DCEs, every 3 for large ones — same
        # rate as before but with a wider range (20→90 instead of 25→90).
        if total_pdfs <= 10 or idx % 3 == 0 or idx == total_pdfs - 1:
            pct = 20 + int((idx / max(total_pdfs, 1)) * 70)
            _report(pct, f"Synorix cherche les lots dans les pièces ({idx + 1}\u00a0sur\u00a0{total_pdfs})…")

        doc_type = getattr(doc, 'type', 'autre') or 'autre'
        text_to_scan = doc.extracted_text or ""

        # Placeholder text = no useful content, skip unless key doc
        is_placeholder = text_to_scan.startswith("[document volumineux")
        if is_placeholder and doc_type in types_portant("rc", "ccap"):
            # Key doc with placeholder — re-read from disk (first 10 pages only)
            if uploads_root and doc.file_url:
                rel = doc.file_url.removeprefix("/uploads/")
                pdf_path = uploads_root / rel
                if pdf_path.exists():
                    text_to_scan = _extract_pdf_text_limited(pdf_path, max_pages=10)
        elif is_placeholder:
            continue  # Skip non-key large PDFs entirely

        if text_to_scan and not text_to_scan.startswith("[document volumineux"):
            dets = _detect_lots_from_rc_text(text_to_scan, doc_type)
            _noms_du_rc(dets, doc_type)
            text_dets.extend(dets)

    # ── Step 5: Consolidation (95%) ───────────────────────────────────────────
    _report(95, "Synorix rapproche les lots trouvés…")
    merged = _merge_detections(excel_dets, text_dets, filename_dets)

    merged = _rapprocher_onglets(merged)
    real_lots = [d for d in merged if not d.id.startswith(("lot_sheet_", "lot_nom_"))]
    if real_lots:
        merged = real_lots

    merged = _departager_lots_jumeaux(merged, documents, onglets)
    _noms_sans_doublon(merged)

    return [d.to_dict() for d in merged]


# ─── Nombre de lots ANNONCÉ dans le RC (C3 — déterministe, 0 € API) ───────────

# « divisé en 13 lots », « réparti en deux lots », « alloti en 5 (cinq) lots », « comporte 8 lots »…
_EN_LETTRES = {mot: n for n, mot in enumerate(
    "deux trois quatre cinq six sept huit neuf dix onze douze treize quatorze quinze seize dix-sept dix-huit dix-neuf vingt".split(), 2)}
_COMBIEN = rf"(?P<n>\d{{1,2}}|{'|'.join(sorted(_EN_LETTRES, key=len, reverse=True))})(?:\s*\(\s*[\w-]+\s*\))?"
_ANNOUNCED_PATTERNS = [
    re.compile(
        r'(?:divis\w+|decompos\w+|allot\w+|repart\w+|compos\w+|decoup\w+|scind\w+)'
        rf'\s+en\s+{_COMBIEN}\s+lots?\b'
    ),
    # « comprend 2 tranches et 4 lots » : le nombre de lots est celui qui suit « et ».
    re.compile(
        r'(?:comporte|comprend|constitue\s+de|fait\s+l.objet\s+de)\s+(?:[\w-]+\s+tranches?\s+(?:\w+\s+)?et\s+)?'
        rf'{_COMBIEN}\s+lots?\b'
    ),
    re.compile(rf'\b{_COMBIEN}\s+lots?\s+(?:suivants|designes|definis|separes|distincts|ci-(?:dessous|apres))\b'),
    # « Allotissement : 5 lots », « décomposition en lots : 6 lots »
    re.compile(rf'allotissement\s*[:\-]\s*{_COMBIEN}\s+lots?\b'),
    re.compile(
        rf'(?:decompos\w+|division|repartition|allotissement)\s+en\s+lots?\s*[:\-]\s*{_COMBIEN}\s+lots?\b'
    ),
]

_ANNOUNCED_MAX = 60  # au-delà, valeur aberrante pour un DCE BTP


def extract_announced_lot_count(text: str) -> Optional[int]:
    """Nombre de lots annoncé dans le texte du RC/CCAP, ou None.

    Purement regex — sert de référence objective pour déclencher (ou non)
    le filet IA : détectés ≠ annoncés = échec objectif de la détection."""
    if not text:
        return None
    norm = _normalize(text)
    for pattern in _ANNOUNCED_PATTERNS:
        m = pattern.search(norm)
        if m:
            count = _EN_LETTRES.get(m.group('n')) or int(m.group('n'))
            if 1 <= count <= _ANNOUNCED_MAX:
                return count
    return None


def extract_announced_from_docs(documents) -> Optional[int]:
    """Scanne les documents (RC/CCAP en priorité) pour le nombre annoncé."""
    prioritized = sorted(
        documents,
        key=lambda d: 0 if (getattr(d, "type", "") or "") in types_portant("rc", "ccap") else 1,
    )
    for doc in prioritized:
        text = getattr(doc, "extracted_text", None) or ""
        if text.startswith("[document volumineux"):
            continue
        count = extract_announced_lot_count(text)
        if count is not None:
            return count
    return None


# « n'est pas alloti », « marché non alloti », « sans allotissement » : le marché
# n'est PAS alloti. Un seul mot (au plus) sépare la négation du verbe.
_ALLOTISSEMENT_NIE = re.compile(r"\b(?:non|pas|sans|aucun)\s+(?:\w+\s+)?allot\w+")


def mentions_allotissement(text: str) -> bool:
    """Le texte parle-t-il d'un marché alloti ? (déclencheur du filet si 0 lot)
    Un marché « non alloti » ou « lot unique » n'en parle pas : pas d'appel IA."""
    if not text:
        return False
    norm = _ALLOTISSEMENT_NIE.sub(" ", _normalize(text.replace("’", "'")))
    return bool(re.search(rf'\ballot\w+|\blots?\s+(?:n\s*°|\d|suivants)\b|\ben\s+{_COMBIEN}\s+lots?\b', norm))


# ─── Class interface ──────────────────────────────────────────────────────────

class LotDetector:
    """Detect construction lots from DCE documents."""

    def detect(self, docs, uploads_root: Optional[Path] = None, on_progress: Optional[Any] = None) -> List[Dict]:
        return detect_all_lots(docs, uploads_root, on_progress=on_progress)
