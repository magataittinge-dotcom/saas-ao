"""Les lots que nomme un tableau de prix (DPGF, BPU, DQE en .xlsx, .xlsm, .xls ou .ods) : ses onglets, son titre, ses cellules, et les
tranches qu'il porte. Sans IA.

S'exécute dans le processus d'extraction, qui n'a le droit de lire que `backend/services` et les pièces : ce module et ce qu'il importe
ne connaissent ni la base ni les modèles. Le nom d'un lot s'y écrit comme dans le règlement (`lot_detector`, qui réunit les sources)."""
import logging
import re
from dataclasses import dataclass, field
from itertools import islice
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

from services.journaux import fichier_sans_nom, motif
from services.lecture_xls import feuilles_xls, ouvrir_xls
from services.lecture_xlsx import ouvrir_xlsx
from services.sans_accents import sans_accents
from services.texte_libre import abreger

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
# Un document général n'est JAMAIS un lot (bug réel : « Lot 00 — ANNEXE AUX
# PRESCRIPTIONS COMMUNES GÉNÉRALES » détecté depuis un titre de CCTP).
# « Gros œuvre et ouvrages annexes », lui, en est un.
_NOT_A_LOT_LABEL = re.compile(
    r'^[\W_]*annexe|\bannexe\s+(?:aux?\b|à\b|n\W|\d)|prescriptions?\s+communes?|g[eé]n[eé]ralit[eé]s'
    r'|^[\W_]*(?:cahier\s+des\s|c\.?\s?c\.?\s?t\.?\s?[cpg]\b)|\b(?:clauses|dispositions)\s+(?:techniques\s+|administratives\s+)?communes\b',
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
# les suit est encore une colonne. Un prix ne doit jamais atteindre la page de garde du mémoire. Les heures d'insertion (« 210 h »)
# finissent la ligne ; « Dépannage 24 h/24 » est un intitulé.
_AUTRE_COLONNE = re.compile(
    r'(?<![\s\-–—:(|])[\s\-–—:(|]*(?:\b\d{1,3}(?:[\s.]?\d{3})*(?:,\d{1,2})?\s*(?:€|euros?\b)|(?:\bCPV\b\W*)?\b\d{8}(?:-\d)?\b).*$'
    r'|\s+(?!24\b)(?:\d{1,3}[\s.]\d{3}|\d{2,4})\s?(?:h|heures?)\s*$',
    re.IGNORECASE,
)
# « Façades – sans montant minimum et avec montant maximum 6 000 000 € » : les bornes de l'accord-cadre ne sont pas le nom du lot.
_SES_BORNES = re.compile(r"\s*[-–—,;:(]\s*(?:(?:(?:sans|avec)\s+(?:un\s+)?)?(?:montant\s+)?(?:minimum|maximum)\b|(?:sans|avec|montant)\s+(?:mini|maxi)\b(?!-)|montant\s*$).*$", re.IGNORECASE)
# « Lot 01 — 913 26 96 Peinture » : le numéro que l'acheteur donne au marché du lot, six chiffres au moins.
_NUMERO_DE_MARCHE = re.compile(r'[\s:–—-]*(?=(?:[\s./-]?\d){6})\d[\d\s./:–—-]+(?=[^\W\d_]{2})')
_LOT_CELL_CONTENT = re.compile(r'\blot\s*n?[°º]?\s*(\d{1,2}(?:\.\d{1,2})?[A-Za-z]?)\b', re.IGNORECASE)
# Tranche detection in Excel headers (AMÉLIORATION 7)
# Le mot « tranche » est obligatoire : « Ferme type F1 » (charpente) n'est pas une tranche.
_TRANCHE_HEADER = re.compile(
    r'\btranches?\b\s*(?:ferme|optionnel\w*|condition\w*)?',
    re.IGNORECASE,
)


@dataclass
class LotDetection:
    id: str          # "lot1", "lot1a", "lot_nom_maconnerie", etc.
    nom: str         # "Lot 1 — Gros œuvre"
    confidence: int  # 0–100
    sources: List[str] = field(default_factory=list)
    tranches: List[str] = field(default_factory=list)  # AMÉLIORATION 7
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
        return d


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
    # « chaque lot X X X » : les croix d'un tableau ; « Lot X : … » : un blanc à remplir, ou le lot 10 en chiffres romains. Jamais le 24e.
    if re.match(r'^[A-WYZ]$', raw):
        return f"lot{_alpha_to_num(raw)}"
    return None


def _sans_colonne_index(libelle: str) -> str:
    """« Etanchéité - Couverture BT 49 » → « Etanchéité - Couverture »."""
    return _COLONNE_INDEX.sub('', libelle)


_INTITULE_MAX = 120


def _sans_colonnes(texte: str) -> str:
    """La seule colonne de l'intitulé : la première cellule d'une rangée (les autres suivent une tabulation), sans l'index, l'estimation
    ni le code CPV lus sur la même ligne."""
    cellule = next((c for c in texte.split('\t') if c.strip(' :—–-')), '')
    libelle = _sans_colonne_index(_SES_BORNES.sub('', _AUTRE_COLONNE.sub('', re.sub(r'\s+', ' ', cellule[:4 * _INTITULE_MAX]))))
    numero = _NUMERO_DE_MARCHE.match(libelle)
    return libelle[numero.end():] if numero else libelle


# « Établissements : Établissements - Département des Côtes d'Armor » : la colonne de l'objet répète celle du lot
_NOM_REPETE = re.compile(r'^([^\W\d_][^:\n]{2,60}?)\s*:\s*(?=\1\b)', re.IGNORECASE)

_POINT_FINAL = re.compile(r'(?<=[^\W\d_]{4})\.$')     # « Côtes d'Armor. » ; « etc. » garde le sien


def _intitule(texte: str) -> str:
    """La désignation d'un lot telle qu'elle s'affiche, jusque sur la page de garde du mémoire : entière et seule ; au-delà de
    120 caractères, coupée au dernier mot et finie par « … »."""
    libelle = _sans_colonnes(texte).strip(' ,;:—–-_')
    entre_guillemets = re.fullmatch(r'[«“"(]\s*([^«»“”"()]+?)\s*[»”")]', libelle)
    libelle = entre_guillemets.group(1) if entre_guillemets else libelle
    libelle = _POINT_FINAL.sub("", _NOM_REPETE.sub("", libelle))
    return abreger(libelle[:1].upper() + libelle[1:], _INTITULE_MAX)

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
        ouvert_ici = wb is None
        wb = wb or ouvrir_xlsx(str(path), data_only=True)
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
            try:
                wb = ouvrir_xlsx(str(path), data_only=True)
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
            for det, titre in cellules.values():
                connu = lots.setdefault(det.id, det)
                if titre and " — " not in connu.nom:          # l'onglet « Lot 2 », dont le tableau s'intitule « LOT 2 — Peinture »
                    connu.nom = det.nom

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
