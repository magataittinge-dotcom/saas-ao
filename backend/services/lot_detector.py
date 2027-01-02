import re
import logging
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from models.project import TEXTE_PROVISOIRE, types_portant
from services import extraction_processus
from services.document_processor import EXTENSIONS_TEXTE
from services.journaux import fichier_sans_nom, motif
from services.lots_cites import lots_cites
from services.lots_tableur import (
    _NOT_A_LOT_LABEL, _NUMERO_DE_MARCHE, LotDetection, _famille, _intitule, _lot_id_from_raw, _normalize, _numero, _piece_generale, _sans_colonnes,
    _sort_key, detect_lots_from_excel,
)
from services.pdfium_processus import TravailPdfiumEchoue
from services.type_de_piece import d_apres_le_nom, de_l_existant, explique

logger = logging.getLogger(__name__)

# ─── Regex patterns ────────────────────────────────────────────────────────────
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
# Se cherche ligne par ligne : « capacité financière du candidat Lot ⏎ 1 Déclarations de banques » ne nomme pas le lot 1, ni « CCTP Lot N ⏎ ° 06.1 »
# un lot N, ni « LOT N°: 1 ».
_LOT_LINE = re.compile(
    r'(?:^|[\s\-–—:])lot(?![^\W\d_])\s*(?:num[eé]ro|[nN°º]*)\s*(\d{1,2}(?:\.\d{1,2})?[A-Za-z]?|(?!n\s*(?:[°º]|$))[A-Za-z])\b.{0,80}',
    re.IGNORECASE,
)
# Tableau PDF aplati VERTICALEMENT (format réel RC Gueux) :
#   LOT ⏎ INTITULE ⏎ 01 ⏎ Démolition… ⏎ 02 ⏎ Etanchéité…
_LOT_NUM_ALONE = re.compile(r'^\s*(\d{1,2})\s*$')
# « Lot 1 : 507110000-2 Services d'entretien… /4330000-9 Travaux de… » : la nomenclature du lot (huit chiffres, souvent mal recopiés),
# pas son nom. Elle ne le nomme que si le dossier ne le fait nulle part.
_CODE_CPV = re.compile(r'\b\d{7,9}\s?-\s?\d[\s:–—-]{0,4}')
# Sous le nom du lot, une ligne par code : « 01 Ventilation ⏎ 45331210-1 : Travaux d'installation de ventilation ». Elle coupait le
# tableau après son premier lot.
_LIGNE_CPV = re.compile(r'\s?\d{8}-\d\s?[:–—-]?\s?[^\W\d_]')
# Formule de signature « A Paris, le 12 mars 2026 », « À Lyon le … » : jamais une ligne de lot.
_LIEU_DATE = re.compile(r'^\s*[AÀà]\s+\S.{0,40}?,?\s+le\s+\d', re.IGNORECASE)
_RC_MARKER = re.compile(
    r'r[eè]glement\s+de\s+la\s+consultation|MARCHE\s+PASSE\s+PAR\s+LOTS|'
    r'alloti|lots\s+s[eé]par[eé]s',
    re.IGNORECASE,
)
# Annexe / allotissement filenames (AMÉLIORATION 5)
_ANNEXE_FNAME = re.compile(
    r'annexe|allotissement|liste.{0,6}lots|sommaire|alloti',
    re.IGNORECASE,
)


# ─── Helpers ──────────────────────────────────────────────────────────────────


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
    par une tabulation. Hors de l'API, comme lui."""
    try:
        return "\n".join(extraction_processus.pages_du_fichier(path, path.name, attente_s=extraction_processus.pdfium_processus.attente_extraction_s()))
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
    try:
        return "\n".join(t for t in extraction_processus.pages_pdf(path, max_pages) if t)
    except TravailPdfiumEchoue as e:
        logger.warning("Lecture des premières pages interrompue (%s)", e.raison)
        return ""
    except Exception as e2:
        logger.debug("PDF extraction failed (%s): %s", fichier_sans_nom(path), motif(e2))
        return ""


# ─── Les lots que nomme un tableau de prix ────────────────────────────────────

def _lots_du_tableur(chemin: Path) -> List[Dict]:
    """Lus hors de l'API (délai, plafond de mémoire) ; [] si le classeur n'en sort pas : jamais relu ici."""
    try:
        return extraction_processus.lire_hors_api(detect_lots_from_excel, chemin, lot=True)
    except TravailPdfiumEchoue as e:
        logger.warning("Lots d'un tableur non lus (%s) : %s", fichier_sans_nom(chemin), e.raison)
        return []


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


_TIRET_AU_BOUT = re.compile(r'\w\s?[-–—]\s*$')
# « Département des ⏎ Côtes d'Armor » : un nom ne finit pas là
_LIAISON_AU_BOUT = re.compile(r"(?:\b(?:et|de|du|des|à|au|aux|en|la|les?|pour|sur)|\b[dl]['’])\s*$")
_TITRE_DE_PIECE = re.compile(
    r"(?:r[eè]glement|cahier|acte|bordereau|d[eé]composition|d[eé]tail|march[eé]|consultation|dossier|ma[iî]tre|plans?|notice|avis"
    r"|(?:rc|ccap|cctp|ccp|ae|dce|dpgf|bpu|dqe)\b)", re.IGNORECASE)


def _suivant(lignes: List[str], i: int, ouvre_un_lot) -> Optional[int]:
    """La ligne du lot suivant, si elle vient dans les trois après celle du lot, `i`."""
    return next((k for k in range(i + 1, min(i + 4, len(lignes))) if ouvre_un_lot(lignes[k])), None)


def _avec_la_suite(label: str, lignes: List[str], debut: int, suivant: Optional[int]) -> str:
    """Un intitulé écrit sur deux ou trois lignes, dans une colonne étroite : celles qui le séparent du lot suivant. Plus de deux, ou un
    numéro parmi elles, c'est un saut de page.

    Le dernier lot n'a pas de suivant. La ligne d'après n'y finit l'intitulé que si celle du lot est pleine et qu'elle s'ouvre sur une
    minuscule ou une parenthèse ; un tiret ouvre une autre liste. Ou si celle du lot finit sur un tiret (« Lot 6 – Maçonnerie – », puis
    « Pierre de taille » : le titre d'une page de garde), sauf devant une phrase ou le nom de la pièce."""
    if suivant is None:
        ligne = lignes[debut].strip() if debut < len(lignes) else ""
        if (_TIRET_AU_BOUT.search(label) and ligne[:1].isupper() and len(ligne) <= _LIGNE_PLEINE and ligne[-1] not in ".:;"
                and not _TITRE_DE_PIECE.match(ligne)):
            return f"{label} {ligne}"
        if _LIAISON_AU_BOUT.search(label) and ligne[:1].isalpha() and not _TITRE_DE_PIECE.match(ligne):
            return f"{label} {ligne}"
        return f"{label} {ligne}" if len(label) >= _LIGNE_PLEINE and _POURSUIT.match(ligne) and ligne[0] not in "-–—,/&+" else label
    entre = [l.strip() for l in lignes[debut:suivant] if l.strip()]
    if len(entre) > 2 or any(l[0].isdigit() for l in entre):
        return label
    for ligne in entre:
        if not (_suite_d_intitule(label) or _POURSUIT.match(ligne)):
            break
        label = f"{label} {ligne}"
    return label


_PARTIES_MAX = 8


def _avec_ses_parties(label: str, numero: str, dessous: List[str]) -> str:
    """« Macro-lot 02 Fluide: 2a - CVC », puis « 2b – CFO-CFA » à la ligne : « Fluide (2a CVC, 2b CFO-CFA) ». Un seul lot, que le nom de
    sa première partie donnait pour celui du chauffagiste."""
    numero, parties = numero.lstrip("0"), []
    ouvre = re.compile(rf"0?{re.escape(numero)}\s?([a-h])(?![^\W_])[\s:.)–—-]*(?=[^\W\d_]{{2}})")
    premiere = re.search(rf"(?<![^\W_]){ouvre.pattern}", label)
    if premiere:
        label, parties = label[:premiere.start()], [(premiere[1], label[premiere.end():])]
    for ligne in dessous:
        ligne = ligne.lstrip(" \t•*·–—-")
        if not (lue := ouvre.match(ligne)) or lue[1] != chr(ord("a") + len(parties)):
            break
        parties.append((lue[1], ligne[lue.end():]))
    if len(parties) < 2 or parties[0][0] != "a":
        return label if not premiere else f"{label}{premiere[0]}{parties[0][1]}"
    dites = ", ".join(f"{numero}{lettre} {nom.strip(' ,;:.–—-')}" for lettre, nom in parties)
    return f"{label} ({dites})" if (label := label.strip(" ,;:(–—-")) else dites


def _sans_les_parties_d_un_lot(lots: List["LotDetection"]) -> List["LotDetection"]:
    """« DPGF macro-lot 2a.xlsx » est une pièce du lot 02 quand le règlement ne fait pas du 2a un lot, ou l'écrit dans l'intitulé du 02."""
    du_reglement = {d.id: d.nom for d in lots if "rc_text" in d.sources}

    def en_est_une(lot: "LotDetection") -> bool:
        lu = re.fullmatch(r"lot((\d{1,2})[a-z])", lot.id)
        nom = lu and du_reglement.get(f"lot{lu[2]}")
        return bool(nom) and (lot.id not in du_reglement or re.search(rf"\b0?{lu[1]}\b", nom) is not None)
    return [d for d in lots if not en_est_une(d)]


def _paires_verticales(scan_lines: List[str], debut: int) -> List[tuple]:
    """(numéro, intitulé) des lots écrits une cellule par ligne, sous l'en-tête qui finit avant `debut`.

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
        pairs.append((r[0], _avec_la_suite(label, scan_lines, j, suite)))
        if suite is None:
            break
        i = suite
    return pairs if len(pairs) >= 3 or [int(numero) for numero, _ in pairs] == [1, 2] else []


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
# Le délai et le montant d'un lot, retournés à la ligne sous son nom : « 12 mois à compter de la notification », « 90 000,00 € HT »
_DELAI_OU_MONTANT = re.compile(r"(?:mois|semaines?|jours?|ann[ée]es?|ans?)\b|(?:H\.?\s?T|TTC)\b\W*$", re.IGNORECASE)


def _lot_du_tableau(raw_id: str, label: str) -> Optional[LotDetection]:
    lot_id, label = _lot_id_from_raw(raw_id), _intitule(re.sub(rf"(?i)^\s*lots?\s*(?:n\s?[°o]\s*)?0*{re.escape(raw_id.lstrip('0'))}\b[\s.:)–—-]*(?=\S)", "", label))      # « 1 | LOT 01 Échafaudages »
    if not lot_id or _piece_generale(lot_id, label):
        return None
    return LotDetection(id=lot_id, nom=f"Lot {raw_id} — {label}" if label else f"Lot {raw_id}", confidence=90, sources=["rc_table", "rc_text"])


def _lots_en_rangees(lignes: List[str], debut: int, motif: re.Pattern) -> List[LotDetection]:
    """Une rangée par ligne, à partir de `debut`, jusqu'à trois lignes de suite qui n'en sont pas."""
    lots: Dict[str, LotDetection] = {}
    lettres: List[tuple] = []   # (lettre, ligne, lot) — validées après coup
    manquees = 0
    for i in range(debut, len(lignes)):
        rangee = motif if motif.match(lignes[i]) else _LOT_TABLE_ROW_ALPHA
        m = rangee.match(lignes[i])
        texte = _COLONNE_DEVANT.sub('', m.group(2)) if m else ""
        if not m or (_NOMBRE.match(texte) and not _NUMERO_DE_MARCHE.match(texte)) or _PROSE.match(texte) or _DELAI_OU_MONTANT.match(texte):
            if lignes[i].strip():
                manquees += 1
                if manquees >= 3:
                    break
            continue
        manquees = 0
        det = _lot_du_tableau(m.group(1), _avec_la_suite(_sans_colonnes(texte), lignes, i + 1, _suivant(lignes, i, rangee.match)))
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
    lots = (_lot_du_tableau(numero, label) for numero, label in _paires_verticales(lignes, debut))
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
# … ou sur une seconde, qui ne fait que les séparer : « … divisées en 14 lots. Chaque lot fera l'objet d'un marché. »
_FINIT_SUR_LES_LOTS = re.compile(r'\blots?\b(?:[^.,;?!]{0,60}|\s?\.\s+(?:chaque|ces)\s+lots?\b[^.;?!]{0,60}\.?\s*)$', re.IGNORECASE)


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


def _sans_bords_de_page(texte: str) -> str:
    """Sans l'en-tête ni le pied que chaque page répète (« Version 2 du … », « Page 3 sur 13 ») : trois lignes entre le lot 11 et le lot 12
    arrêtaient la liste. Une ligne qui parle de lots reste."""
    pages = [page.split("\n") for page in texte.split("\n\n\n")]
    bords = []                                                          # (page, ligne, sa forme sans ses nombres)
    for n, page in enumerate(pages):
        pleines = [i for i, ligne in enumerate(page) if ligne.strip()]
        bords += [(n, i, re.sub(r"\d+", "#", " ".join(page[i][:300].lower().split()))) for i in sorted({*pleines[:4], *pleines[-4:]})]
    fois = Counter(forme for _, forme in {(n, forme) for n, _, forme in bords})
    for n, i, forme in bords:
        if fois[forme] >= 3 and "lot" not in forme and re.search(r"[a-z]{3}", forme):
            pages[n][i] = ""
    return "\n\n\n".join("\n".join(page) for page in pages)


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
    scan_lines = [re.sub(r'[^\S\t]+', ' ', ligne[:2000]) for ligne in _sans_bords_de_page(text).splitlines()[:nombre]]
    scan_lines = _sans_nomenclature(scan_lines)

    du_tableau, annonces = _lots_des_tableaux(scan_lines), _lots_sous_l_annonce(scan_lines)
    return (max(du_tableau, annonces, key=len) or _lots_cites(scan_lines, reglement)      # à nombre égal, ceux du tableau
            or _lots_sans_numero(scan_lines))


def _lots_cites(lignes: List[str], reglement: bool) -> List[LotDetection]:
    """Les lots que le texte cite : « Lot 1 : Gros œuvre », « Lot A », « Lot 3 et 4 ». Le nom vient d'un titre, sinon de la ligne d'en dessous
    (dans un règlement), sinon de la première phrase qui cite le lot."""
    lignes = [morceau for ligne in _colonnes_recousues(_numero_a_cote(lignes)) for morceau in _un_lot_par_ligne(ligne)]
    dessous = _noms_dessous(lignes) if reglement else {}
    lots: Dict[str, LotDetection] = {}
    rangs: Dict[str, int] = {}      # 2 : un titre ; 1 : la ligne d'en dessous, ou une parenthèse ; 0 : une phrase, ou rien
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

            dedans = ligne.count("(", 0, m.start()) > ligne.count(")", 0, m.start())
            if dedans:
                reste = _jusqu_a_la_parenthese(reste)
            nom = _ET_LE_LOT.sub("", reste.lstrip(' \t.:—-–'))
            nomenclature = bool(_CODE_CPV.match(nom))
            if nomenclature:
                nom = next(filter(None, (morceau.strip(' /') for morceau in _CODE_CPV.split(nom))), "")
            titre = not nomenclature and (
                bool(_OUVRE_UN_NOM.match(reste)) or (nom[:1].isupper() and bool(_OUVRE_LA_LIGNE.match(ligne))))
            phrases = _FIN_DE_PHRASE.split(nom or dessous.get(i, ""))
            label = _sans_colonnes(phrases[0])
            if len(phrases) == 1 and (len(label) >= _LIGNE_PLEINE or _TIRET_AU_BOUT.search(label)):
                label = _avec_la_suite(label, lignes, i + 1, _suivant(lignes, i, _LOT_LINE.search))
            label = _intitule(_avec_ses_parties(label, m.group(1), lignes[i + 1:i + 1 + _PARTIES_MAX]))
            # « Critères de jugement, lot n° 1 : ........ 11 », au sommaire ; « CCTC - Lot 0, version A du 11/12/2026 »
            if len(re.findall(r'[^\W\d_]', label)) < 2 or _VERSION.match(label):
                label = ""
            if _piece_generale(lot_id, label):
                continue
            # « MARCHÉ DE TRAVAUX (Lot 1 et 3 : Travaux ; Lot 2 : Fournitures) » : la liste, plus bas, les nomme
            rang = 0 if not label else 2 if nom and titre and not dedans else 1 if not nom or titre else 0
            for numero, lid in ids_lot:
                if rang > rangs.get(lid, -1) or (rang == rangs[lid] == 2 and _OUVRE_LA_LIGNE.match(ligne)
                                                 and _mieux_ecrit(label, _designation(lots[lid].nom))):
                    rangs[lid] = rang
                    lots[lid] = LotDetection(
                        id=lid, nom=f"Lot {numero} — {label}" if label else f"Lot {numero}", confidence=80, sources=["rc_text"],
                        avec=[autre for _, autre in ids_lot] if len(ids_lot) > 1 and not nomenclature else [],
                    )
    return list(lots.values())


_VERSION = re.compile(r'(?:version|indice|ind|r[eé]v(?:ision)?)\b\W*(?:\w{1,3}(?:$|\W+(?:du|en|au)\b)|$)', re.IGNORECASE)


def _longs_mots(texte: str) -> set:
    return set(re.findall(r'[a-z]{4,}', texte))


def _mieux_ecrit(nom: str, connu: str) -> bool:
    """« Maçonnerie » dit « MACONNERIE » avec sa cédille ; un autre nom ne prend pas la place du premier, ni le même coupé par une colonne
    étroite (« Ravalement de », pour « RAVALEMENT DE FACADE »)."""
    lu, dit = (re.sub(r'[^a-z0-9]+', ' ', _normalize(texte)).strip() for texte in (nom, connu))
    return connu.isupper() and not nom.isupper() and not dit.startswith(f"{lu} ") and bool(_longs_mots(lu) & _longs_mots(dit))


# Un point finit la phrase, sauf dans un nombre ou un sigle (« V.R.D. Les travaux comprennent… »).
_FIN_DE_PHRASE = re.compile(r'(?<!\d)(?<!\b[A-Z])\.(?!\d)|(?<=\b[A-Z]\.)\s+(?=[A-ZÀ-Ý][a-zà-ÿ])')

# « Lot 3 et 4 », « Lot 3 et lot 4 » : la suite « et 4 » après le premier numéro.
_LOT_ET_SUIVANT = re.compile(r'\s+(?:et|&)\s+(?:lot\s*n?°?\s*)?(\d{1,2}[A-Za-z]?)\b', re.IGNORECASE)

# « Pour le lot 01 – Désamiantage et 04 – Couverture : … » : le nom du premier s'arrête au second.
_ET_LE_LOT = re.compile(r'(?:\s(?:et|&)|[,/])\s(?:n°\s?)?\d{1,2}[A-Za-z]?\s?[:–—]\s.*')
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


def _colonnes_recousues(lignes: List[str]) -> List[str]:
    """« LOT N°01 ⏎ LOT N°02 ⏎ LOT N°03 ⏎ DÉSAMIANTAGE ⏎ GROS ŒUVRE ⏎ PEINTURE » : la colonne des numéros, puis celle des noms. Chaque nom revient
    à côté de son numéro s'il y en a autant que de lots, ni plus ni moins."""
    def est_un_nom(ligne: str) -> bool:
        nom = ligne.strip()
        return (3 <= len(nom) <= 90 and nom[0].isupper() and nom[-1] not in ".:;" and not _LOT_LINE.match(nom)
                and not _PAS_UN_NOM.match(nom) and not _MOTS_NON_METIER.match(nom))
    sortie, i = list(lignes), 0
    while i < len(sortie):
        fin = i
        while fin < len(sortie) and len(sortie[fin]) <= 40 and (seul := _LOT_SEUL.fullmatch(sortie[fin])) and seul.group("numero"):
            fin += 1
        nombre = fin - i
        noms = sortie[fin:fin + nombre]
        if nombre >= 2 and len(noms) == nombre and all(map(est_un_nom, noms)):
            apres = sortie[fin + nombre] if fin + nombre < len(sortie) else ""
            if not est_un_nom(apres) or all(nom.isupper() for nom in noms) and not apres.isupper():
                sortie[i:fin + nombre] = [f"{numero.strip()} : {nom.strip()}" for numero, nom in zip(sortie[i:fin], noms)]
        i = max(fin, i + 1)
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
    ouverte = "( " * (bool(tetes) and profondeurs[0] > 0)
    return [_sans_liaison(f"{ouverte if a else ''}{ligne[a:b]}") for a, b in zip(bornes, bornes[1:])] if coupes else [ligne]


def _jusqu_a_la_parenthese(texte: str) -> str:
    """« Fournitures) N°2026-307 » → « Fournitures » : jusqu'à la parenthèse qui ferme celle ouverte avant."""
    profondeur = 0
    for i, signe in enumerate(texte):
        profondeur += (signe == "(") - (signe == ")")
        if profondeur < 0:
            return texte[:i]
    return texte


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
    sources: Dict[str, str] = {}
    for nom in filenames:
        for numero in _lots_du_nom(nom):
            source = "filename" if _piece_d_un_lot(nom) else "nom_de_plan"
            sources[numero] = "filename" if sources.get(numero) == "filename" else source
    return [LotDetection(id=f"lot{numero}", nom=f"Lot {numero}", confidence=55, sources=[source]) for numero, source in sources.items()]


_COMMENCE_PAR_UN_LOT = re.compile(r"[\W\d_]*lots?(?![^\W\d_])", re.I)


def _piece_d_un_lot(filename: str) -> bool:
    """« CCTP lot 4.pdf », « Lot 4 - Plomberie.pdf ». « Esquisse lot 6 et 7.pdf », « Plan lot 14.pdf » montrent aussi bien les parcelles d'un
    lotissement : à eux seuls, ils n'ajoutent pas un lot à ceux du règlement (`lot_fallback.finaliser_lots`)."""
    return d_apres_le_nom(filename) not in ("autre", "plan", "information") or bool(_COMMENCE_PAR_UN_LOT.match(filename))


def _lots_du_nom(filename: str) -> List[str]:
    """« CCTP lot 00.pdf » porte les clauses de tous les lots : il n'en nomme aucun."""
    return [numero for numero in lots_cites(filename) if numero != "0"]


# ─── Multi-source merging (AMÉLIORATION 10) ───────────────────────────────────

def _noms_du_rc(dets: List[LotDetection], doc_type: str) -> None:
    """Le règlement de consultation fait foi pour les noms : à confiance égale, son
    libellé prime sur celui du CCAP ou d'une autre pièce. Une note (« Déroulé général ») en
    dit le nom à sa façon, même en tableau : il passe après."""
    ecart = 5 if doc_type in types_portant("rc") else -10 if doc_type == "autre" else 0
    for d in dets if ecart else ():
        d.nom_confidence = d.confidence + ecart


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


def pieces_du_marche(documents) -> list:
    """Un DOE a les lots de son chantier, une note explicative ceux de ses exemples : pas ceux du marché."""
    return [d for d in documents if not de_l_existant(d.file_name) and not explique(d.file_name)]


def detect_all_lots(
    documents,
    uploads_root: Optional[Path] = None,
    on_progress: Optional[Any] = None,
) -> List[Dict]:
    """
    Analyse ALL document sources and return merged lot detections.

    on_progress(pct, detail) is called at each step to report progress.
    """
    documents = pieces_du_marche(documents)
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
                raw = _lots_du_tableur(excel_path)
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
    merged = _sans_les_parties_d_un_lot(_merge_detections(excel_dets, text_dets, filename_dets))

    merged = _rapprocher_onglets(merged)
    real_lots = [d for d in merged if not d.id.startswith(("lot_sheet_", "lot_nom_"))]
    if real_lots:
        merged = real_lots

    merged = _departager_lots_jumeaux(merged, documents, onglets)
    _noms_sans_doublon(merged)
    if len(merged) == 1 and set(merged[0].sources) <= _D_UN_NOM_DE_FICHIER and any(map(_dit_sans_lots, documents)):
        return []                   # « La consultation n'est pas décomposée en lots », et un seul onglet « Lot 01 GC. T.F. » au tableau de prix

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

# « La présente consultation fait l'objet d'un lot unique : - Lot n°6 : Menuiseries », « Le présent contrat a pour objet le lot n°6 » : un seul, même
# quand les plans joints portent les numéros des autres (« Lot N°20-CVC01 »). Dans le règlement seulement : un acte d'engagement peut être propre à un lot.
_UN_SEUL_NOMME = r"lot\s+(?:n\W{0,3})?\d{1,2}[a-z]?\b(?!\s*(?:,|;|et|a|au|ou)\s*(?:les?\s+)?(?:lots?\s+)?(?:n\W{0,3})?\d)"
_UN_SEUL_LOT = re.compile(rf"\blot\s+unique\s*:\s*\W{{0,4}}{_UN_SEUL_NOMME}"
                          rf"|\b(?:consultation|marche|contrat|accord-cadre)\s+a\s+pour\s+objet\s+(?:la\s+relance\s+du\s+|le\s+){_UN_SEUL_NOMME}")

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
    for doc in prioritized:
        if (getattr(doc, "type", "") or "") in types_portant("rc") and _UN_SEUL_LOT.search(_normalize(getattr(doc, "extracted_text", None) or "")):
            return 1
    return None


# « En cas d'allotissement », « en cas de non-allotissement » : les formulaires du ministère prévoient les deux, ils ne disent rien du marché.
_ALLOTISSEMENT_EN_CAS = re.compile(r"\ben\s+cas\s+d(?:'|e\s+)(?:non[\s-]+)?allot\w+")
# « n'est pas alloti », « il n'est pas prévu de décomposition en lots », « Allotissement : NON », « lot unique » : le marché n'a pas de lots ;
# « porte sur un marché unique de travaux de peinture » non plus, sauf « un marché unique par lot ».
_ALLOTISSEMENT_NIE = re.compile(
    r"\b(?:non|pas|sans|aucun)[\s-]+(?:l'|d'|\w+\s+)?allot\w+"
    r"|\b(?:pas|sans|aucune?)\s+(?:\w+\s+){0,3}(?:decompo|divis|decoup|repart|scind|separ|fractionn)\w*\s+en\s+(?:\w+\s+)?lots?\b"
    r"|\bpas\s+l'objet\s+d'(?:une?\s+)?(?:allot\w+|(?:decompo|divis|decoup|repart|separ|fractionn)\w*\s+en\s+lots\b)"
    r"|\ballotissement\s*[:\-]?\s*(?:non|neant|sans\s+objet)\b"
    r"|\b(?:porte\s+sur|attribution\s+d'|(?:conclu\s+)?sous\s+(?:la\s+)?forme\s+d')\s*un\s+marche\s+unique\b(?!\s+(?:par|pour|regroup|comprenant)\b)"
    r"|(?<!pas passe en )(?<!pas en )(?<!pas un )\blot\s+unique\b(?!\s*:\s*\W{0,4}lot\s+(?:n\W{0,3})?\d)")
_ALLOTISSEMENT_AFFIRME = re.compile(rf"\b(?:est|sont)\s+(?:\w+\s+)?allot\w+|\blots?\s+suivants\b|\ben\s+{_COMBIEN}\s+lots?\b")
# « au lot n°…… » : un blanc à remplir, pas un lot.
_LOT_CITE = re.compile(r"\ballot\w+|\blots?\s+(?:n\s*°?\s*)?\d")


def mentions_allotissement(text: str) -> bool:
    """Le texte parle-t-il d'un marché alloti ? (déclencheur du filet si 0 lot)
    Un dossier qui dit n'avoir pas de lots n'en parle pas, même sous un titre « Allotissement » : pas d'appel IA. Se demande au dossier
    entier : la phrase qui le dit est souvent dans une seule de ses pièces."""
    if not text:
        return False
    norm = _ALLOTISSEMENT_EN_CAS.sub(" ", _normalize(text.replace("’", "'")))
    reste, nie = _ALLOTISSEMENT_NIE.subn(" ", norm)
    return bool(_ALLOTISSEMENT_AFFIRME.search(reste) or (not nie and _LOT_CITE.search(reste)))


# ─── Class interface ──────────────────────────────────────────────────────────

_D_UN_NOM_DE_FICHIER = frozenset({"excel", "filename", "nom_de_plan"})


def _dit_sans_lots(doc) -> bool:
    """Le règlement dit que le marché n'a pas de lots, et rien d'autre."""
    if (getattr(doc, "type", "") or "") not in types_portant("rc"):
        return False
    norm = _ALLOTISSEMENT_EN_CAS.sub(" ", _normalize((doc.extracted_text or "").replace("’", "'")))
    return bool(_ALLOTISSEMENT_NIE.search(norm)) and not _ALLOTISSEMENT_AFFIRME.search(_ALLOTISSEMENT_NIE.sub(" ", norm))


class LotDetector:
    """Detect construction lots from DCE documents."""

    def detect(self, docs, uploads_root: Optional[Path] = None, on_progress: Optional[Any] = None) -> List[Dict]:
        return detect_all_lots(docs, uploads_root, on_progress=on_progress)
