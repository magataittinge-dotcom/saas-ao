"""
Noms des fichiers que l'entreprise emporte : l'archive de sa réponse, ses pièces, le mémoire.

Courts : un chemin tient en 150 caractères, nom compris, sinon certaines plateformes de dépôt le refusent
(`controle_fichiers_zip.CHEMIN_MAX`, avec sa source) et Windows n'ouvre plus l'archive rangée dans quelques dossiers :
64 pour l'archive et le dossier qu'elle contient, 14 pour « 01_Candidature », 66 pour un fichier. L'objet d'un avis en fait
jusqu'à 500 : un nom trop long s'arrête après un mot entier.

Convention de nommage du RC (C13b) — détection + application déterministes.

Certains RC imposent un format de nommage des fichiers remis (ex.
« Les fichiers devront être nommés selon le format : NumLot_Entreprise_NomPiece »).
On détecte ce motif près des mots-clés de nommage et on le normalise en
template à placeholders {lot} / {entreprise} / {piece}.

Détection stricte : au moins deux segments reconnus dont {piece} — sinon
None et le nommage safe existant s'applique (jamais de renommage hasardeux).
"""
import re
import unicodedata
from typing import Optional

from models.project import TEXTE_PROVISOIRE, types_portant
from services.lot_detector import lot_abrege
from services.sans_accents import sans_accents

ARCHIVE_MAX = 64
FICHIER_MAX = 58        # sans l'extension, ni le « _2 » d'un second fichier du même nom

# « Rehabilitation_de_la » → « Rehabilitation »
_LIAISON = re.compile(r"(?:[_.\-](?:a|au|aux|d|de|des|du|en|et|l|la|le|les|ou|par|pour|sur))*[_.\-]*$", re.IGNORECASE)

_KEYWORD_CTX = re.compile(
    r"(?:nommage|nomme?e?s|denomination|intitules?)\s+(?:des\s+|selon\s+|suivant\s+)?"
    r"|fichiers?\s+(?:seront|devront)\s+(?:etre\s+)?nommes?",
)

# Segments d'un motif type "NumLot_Entreprise_NomPiece" → placeholders.
_SEGMENT_MAP = {
    "lot": "{lot}", "numlot": "{lot}", "nolot": "{lot}", "numerolot": "{lot}",
    "entreprise": "{entreprise}", "candidat": "{entreprise}",
    "societe": "{entreprise}", "raisonsociale": "{entreprise}",
    "piece": "{piece}", "nompiece": "{piece}", "document": "{piece}",
    "nomdocument": "{piece}", "nomdufichier": "{piece}", "fichier": "{piece}",
}

_UNDERSCORE_PATTERN = re.compile(r"\b([A-Za-z°]{2,}(?:_[A-Za-z°]{2,}){1,3})\b")


def _norm(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(c for c in nfkd if not unicodedata.combining(c))


def nom_propre(texte: str, maximum: int = 255) -> str:
    """Un nom sans accent, espace ni signe spécial ; plus long que `maximum`, arrêté après un mot entier."""
    nom = re.sub(r"_+", "_", re.sub(r"[^a-zA-Z0-9.\-]", "_", sans_accents(texte))).strip("_") or "document"
    if len(nom) <= maximum:
        return nom
    fin = max(nom.rfind(signe, 0, maximum + 1) for signe in "_-.")
    return _LIAISON.sub("", nom[:fin if fin >= maximum // 2 else maximum])


def nom_de_la_reponse(debut: str, marche: str, lot: Optional[str], lot_id: Optional[str], *, fin: str = "", maximum: int) -> str:
    """« Reponse_AO_<marché>_<lot>_<jour et heure> ». Trop long : le lot est dit par son numéro, puis le nom du marché est coupé."""
    def assembler(marche: str, lot: str) -> str:
        return "_".join(p for p in (debut, marche, lot, fin) if p)

    entier = assembler(nom_propre(marche), nom_propre(lot) if lot else "")
    if len(entier) <= maximum:
        return entier
    lot = nom_propre(lot_abrege(lot, lot_id or ""), 25) if lot else ""
    return assembler(nom_propre(marche, maximum - len(assembler("", lot)) - 1), lot)


def _sanitize_segment(value: str) -> str:
    """Valeur sûre pour un nom de fichier (accents/espaces/spéciaux → _)."""
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", sans_accents(value)).strip("_")
    return cleaned or "X"


def detect_naming_convention(rc_text: str) -> Optional[dict]:
    """Détecte une convention de nommage dans le texte du RC.

    Retourne {"template": "{lot}_{entreprise}_{piece}", "raw": "NumLot_..."}
    ou None si aucun motif fiable n'est trouvé."""
    if not rc_text:
        return None
    norm = _norm(rc_text)
    for kw in _KEYWORD_CTX.finditer(norm):
        window = norm[kw.end():kw.end() + 200]
        for m in _UNDERSCORE_PATTERN.finditer(window):
            segments = m.group(1).split("_")
            mapped = [_SEGMENT_MAP.get(_norm(seg).replace("°", "")) for seg in segments]
            if all(mapped) and "{piece}" in mapped and len(set(mapped)) >= 2:
                return {"template": "_".join(mapped), "raw": m.group(1)}
    return None


def convention_du_reglement(pieces) -> Optional[dict]:
    """La convention que fixe le règlement, seul dans son fichier ou réuni à d'autres pièces."""
    lisibles = (p for type_ in types_portant("rc") for p in pieces
                if p.type == type_ and p.extracted_text and not p.extracted_text.startswith(TEXTE_PROVISOIRE))
    reglement = next(lisibles, None)
    return detect_naming_convention(reglement.extracted_text) if reglement else None


def apply_convention(template: str, *, lot: str, entreprise: str, piece: str, maximum: int = FICHIER_MAX) -> str:
    """Applique le template détecté avec des segments sanitisés. Trop long : le nom de la pièce garde la place qui reste."""
    def nom() -> str:
        return template.replace("{lot}", lot).replace("{entreprise}", entreprise).replace("{piece}", piece)

    lot, entreprise, piece = _sanitize_segment(lot), _sanitize_segment(entreprise), _sanitize_segment(piece)
    if len(nom()) > maximum:
        entier, lot, entreprise, piece = piece, nom_propre(lot, 12), nom_propre(entreprise, 25), ""
        piece = nom_propre(entier, maximum - len(nom()))
    return nom()
