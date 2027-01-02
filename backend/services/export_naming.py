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

Longueur imposée (« Les libellés de fichier doivent être courts (moins de 30 caractères) ») : les noms s'y tiennent, extension
comprise ; une pièce au nom trop long prend alors son nom bref (« 05_URSSAF.pdf »).
"""
import re
import unicodedata
from typing import NamedTuple, Optional

from models.project import TEXTE_PROVISOIRE, TYPE_DPGF, types_portant
from services import mots_cles
from services.formats_du_pli import sans_word
from services.lot_detector import lot_abrege
from services.pieces_demandees import est_un_devis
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


_SON_NUMERO = re.compile(r"^\d{1,2}(?:[._-]\d{1,2})?[\s_.)-]+(?=[^\W\d_]{2})(?!(?:ans?|années?|mois|exercices?|derni[eè]re?s?)(?![^\W_]))", re.IGNORECASE)


def sans_numero(nom: str) -> str:
    """« 03_DPGF » sans le numéro du dossier reçu : la pièce remise porte déjà son rang, et « 02_03_DPGF » en disait deux."""
    return _SON_NUMERO.sub("", nom)


def nom_de_la_reponse(debut: str, marche: str, lot: Optional[str], lot_id: Optional[str], *, fin: str = "", maximum: int) -> str:
    """« Reponse_AO_<marché>_<lot>_<jour et heure> ». Trop long : le lot est dit par son numéro, puis le nom du marché est coupé."""
    def assembler(marche: str, lot: str) -> str:
        return "_".join(p for p in (debut, marche, lot, fin) if p)

    entier = assembler(nom_propre(marche), nom_propre(lot) if lot else "")
    if len(entier) <= maximum:
        return entier
    lot = nom_propre(lot_abrege(lot, lot_id or ""), 25) if lot else ""
    return assembler(nom_propre(marche, maximum - len(assembler("", lot)) - 1), lot)


# Le nom court des pièces au libellé long, et les mots par lesquels un nom de fichier les dit sans reprendre leur libellé.
_NOMS_COURTS = {
    "dc1_template": "DC1", "dc2_template": "DC2", "dc4_template": "DC4", "dume": "DUME", "acte_engagement_template": "Acte d'engagement",
    "dpgf_template": "DPGF", "bpu_template": "BPU", "dqe_template": "DQE", "attestation_travaux": "Références de travaux",
    "chiffre_affaires": "Chiffre d'affaires", "bilans": "Bilans", "pouvoir": "Pouvoir", "qualibat_rge": "Certificats de qualification",
}
_AUTREMENT_DITS = {
    "dc1_template": ("dc1", "candidature"), "acte_engagement_template": ("ae", "attri1", "contrat"), "dpgf_template": ("cdpgf", "prix", "devis"),
    "bpu_template": ("bordereau", "prix", "devis"), "dqe_template": ("quantitatif", "prix", "devis"), "kbis": ("k bis", "registre"),
    "fiscal": ("dgfip", "impot", "3666"), "rc_civile": ("rc", "civile"), "rib": ("iban", "bancaire"), "pouvoir": ("delegation", "habilitation"),
    "attestation_travaux": ("chantier", "bonne execution"), "chiffre_affaires": ("ca", "bilan", "liasse"), "bilans": ("liasse", "comptes"), "effectifs": ("personnel",),
    "moyens_materiels": ("moyens",), "qualibat_rge": ("rge", "qualibat", "qualif"), "cibtp": ("conges",),
    "cahier": ("cctp", "ccap", "ccp", "ccag"),
}
# Des mots que portent trop de pièces pour en désigner une.
_VAGUES = frozenset("annexes assurance attestation attestations avec certificat certificats copie dans declaration derniers document documents entreprise "
                    "exercices formulaire indication liste pieces pour professionnelle professionnels technique techniques travaux vous votre dont lot des les "
                    "ses sur aux par une the ans".split())


# Quand le règlement borne la longueur des noms.
_NOMS_BREFS = {
    "kbis": "Kbis", "urssaf": "URSSAF", "fiscal": "Attestation_fiscale", "rib": "RIB", "rc_civile": "Assurance_RC", "decennale": "Assurance_decennale",
    "acte_engagement_template": "AE", "attestation_travaux": "References", "chiffre_affaires": "Chiffre_affaires", "effectifs": "Effectifs",
    "moyens_materiels": "Moyens_materiels", "qualibat_rge": "Qualifications", "cibtp": "Conges_payes", "pro_btp": "PRO_BTP", "planning": "Planning",
    "declaration_honneur": "Attestation_honneur", "attestation_visite_template": "Attestation_visite",
}


def nom_bref(type_: Optional[str]) -> Optional[str]:
    return _NOMS_BREFS.get(type_ or "") or _NOMS_COURTS.get(type_ or "")


def nom_court(type_: Optional[str], libelle: Optional[str]) -> str:
    """« DC1 », « RIB » ; sans nom court, le libellé de la ligne. Un prix demandé en devis ne se remet pas sous le nom de « DPGF »."""
    if type_ == TYPE_DPGF and est_un_devis(libelle):
        return "Devis"
    return _NOMS_COURTS.get(type_ or "") or libelle or ""


_SIGLE_FINAL = re.compile(r".{40,}\(([A-Z][A-Z0-9]{2,9})\)")


def par_son_sigle(libelle: str) -> str:
    """« Schéma d'organisation et de suivi de l'élimination des déchets (SOSED) » : un nom de fichier le couperait avant « déchets »."""
    m = _SIGLE_FINAL.fullmatch(libelle.strip())
    return m[1] if m else libelle


def nom_de_la_piece(type_: Optional[str], libelle: Optional[str], fichier: str) -> str:
    """Le nom de ce fichier s'il dit quelle pièce c'est ; sinon celui de la pièce : « scan_0012 », joint pour le RIB, se remet « RIB ».
    Un acheteur ouvre des dizaines de dossiers, et beaucoup de règlements demandent un nom qui identifie la pièce."""
    piece = nom_court(type_, libelle)
    # Sans mot qui la désigne (« Certificat »), le motif est vide et trouve toujours : le nom déposé reste.
    mots = [m[:7] for m in re.findall(r"[a-z0-9]{3,}", _norm(f"{piece} {libelle or ''}")) if m not in _VAGUES]
    dits = [*mots, *_AUTREMENT_DITS.get(type_ or "", ())]
    if piece and re.fullmatch(r"(?!ae$)[^\W\d_]{1,2}", fichier.strip(), re.I):        # « ca », « rc » : clair pour qui l'a écrit, pas pour l'acheteur
        return piece
    return fichier if not piece or mots_cles.motif(dits).search(re.sub(r"[^a-z0-9]+", " ", _norm(fichier))) else piece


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
    return _convention_en_liste(norm)


# « Par dossier la présentation sera la suivante : • Numérotation du document • Désignation du document • Nom de la société. A titre
# d'exemple : 1.1_ DC1_SOCIETE » : la règle est dite en liste, et l'exemple montre qu'elle nomme des fichiers.
_DU_DOCUMENT = r"(?: (?:du|de la|des|de chaque) (?:documents?|pieces?|fichiers?))"
_EN_LISTE = (
    ("", re.compile(rf"(?:numerotation|numero|n[°o])(?: d.ordre)?{_DU_DOCUMENT}?")),
    ("{piece}", re.compile(rf"(?:designation|nom|nature|intitule|libelle|titre|type){_DU_DOCUMENT}")),
    ("{entreprise}", re.compile(r"(?:(?:nom|raison sociale|denomination)(?: sociale)? (?:de la |de l.|du )(?:societe|entreprise|candidat|soumissionnaire)|raison sociale)")),
    ("{lot}", re.compile(r"(?:numero|n[°o]) (?:du |de )lot")),
)
_EXEMPLE = re.compile(r"(?m)^\W*(?:ex\w*\W+)?(\d{1,2}(?:\.\d{1,2})?)[_ -]+[a-z0-9 .'’-]{2,40}(?:_ ?[a-z0-9][a-z0-9 -]{0,40}){1,3}(?:\.\w{3,4})?\W*$")


def _convention_en_liste(norme: str) -> Optional[dict]:
    """La même règle, un élément par ligne. Il faut la pièce, l'entreprise ou le lot, et un exemple de nom juste dessous : sans lui, la
    liste peut être celle d'une page de garde."""
    brutes = norme.split("\n")
    lignes = [re.sub(r"^\W+|\W+$", "", ligne) if len(ligne) <= 80 else "" for ligne in brutes]          # un élément de la liste est court
    i = 0
    while i < len(lignes):
        suite: list[str] = []
        while i + len(suite) < len(lignes) and len(suite) < 5 and (
                trouve := next((nom for nom, motif in _EN_LISTE if motif.fullmatch(lignes[i + len(suite)])), None)) is not None:
            suite.append(trouve)
        dits = [nom for nom in suite if nom]
        if "{piece}" in dits and len(set(dits)) == len(dits) >= 2:
            exemple = _EXEMPLE.search("\n".join(ligne[:200] for ligne in brutes[i + len(suite):i + len(suite) + 5]))
            if exemple:
                return {"template": "_".join(dits), "raw": exemple[0].strip(), "pointe": "." in exemple[1]}
        i += max(len(suite), 1)
    return None


_ARCHIVE_AU_SIREN = re.compile(r"\bnommee?s?\W{1,4}(x{3}([-_. ]?)x{3}\2x{3}[a-z_-]{0,20})\.zip\b.{0,80}\bsiren\b")


def nom_de_l_archive(texte: Optional[str], siret: Optional[str]) -> Optional[str]:
    """« … compressé au format .zip et nommé « xxx-xxx-xxx-offre.zip », xxx correspondant au numéro de siren » : ce nom, avec celui de
    l'entreprise. None si le règlement n'en fixe pas, ou sans SIRET."""
    chiffres = re.sub(r"\D", "", siret or "")
    m = _ARCHIVE_AU_SIREN.search(" ".join(re.sub(r"-\s*\n\s*", "-", _norm(texte or "")).split()))
    if not m or len(chiffres) != 14:
        return None
    return m[2].join((chiffres[:3], chiffres[3:6], chiffres[6:9])) + m[1][9 + 2 * len(m[2]):]


_LONGUEUR = re.compile(r"\b(\d{2,3}) caracteres\b")
_NOM_DE_FICHIER = re.compile(r"\b(?:libelle|nom|nomme|intitule|denomination|nommage)e?s?\b[^.;]{0,60}\bfichiers?\b"
                             r"|\bfichiers?\b[^.;]{0,60}\b(?:libelle|nom|nomme|intitule|denomination)e?s?\b")
_EXTENSION = 5          # « .docx »
_LONGUEUR_MIN = 20      # en deçà, le nombre dit autre chose


def longueur_des_noms(texte: Optional[str]) -> Optional[int]:
    """Le nombre de caractères que le règlement accorde au nom d'un fichier, dit dans la même phrase."""
    norme = " ".join(_norm(texte or "").split())
    for m in _LONGUEUR.finditer(norme):
        phrase = re.split(r"[.;] ", norme[max(0, m.start() - 200):m.start()])[-1]
        if int(m.group(1)) >= _LONGUEUR_MIN and _NOM_DE_FICHIER.search(f"{phrase}{re.split(r'[.;](?: |$)', norme[m.end():m.end() + 120])[0]}"):
            return int(m.group(1))
    return None


# « Les noms des fichiers doivent comporter a minima l'éventuel numéro du lot concerné. »
_AVEC_LE_LOT = re.compile(r"\b(?:comport|conten|contien|mentionn|indiqu|precis|repren|repris|inclu|port|apparai|apparait|figur|rappel)\w*\b.{0,60}\b(?:numeros?|n[°o])"
                          r" ?(?:du|de|des|d.un) ?lots?\b|\b(?:numeros?|n[°o]) ?(?:du|de|des|d.un) ?lots?\b.{0,60}\b(?:figur|apparai|mentionn|indiqu|precis|repris|rappel)\w*")


def lot_dans_les_noms(texte: Optional[str]) -> bool:
    """Le règlement veut-il le numéro du lot dans le nom de chaque fichier ? Dit dans une même phrase."""
    phrases = (p for p in re.split(r"[.;:] ", " ".join(_norm(texte or "").split())) if "lot" in p and "fichier" in p)
    return any(_NOM_DE_FICHIER.search(p) and _AVEC_LE_LOT.search(p) and " pas " not in p for p in phrases)


def avec_le_lot(piece: str, lot: Optional[str]) -> str:
    """« Lot10_DC1 » ; un nom qui dit déjà ce lot (« DPGF - Lot N°10 ») reste le sien. `lot` : « lot10 »."""
    numero = re.fullmatch(r"lot0*(\d+[a-z]?)", lot or "")
    if not numero or re.search(rf"(?<![a-z])lots?[^a-z0-9]*(?:n[°o]?[^a-z0-9]*)?0*{numero[1]}(?![a-z0-9])", _norm(piece)):
        return piece
    return f"Lot{numero[1].upper()}_{piece}"


class Nommage(NamedTuple):
    """Ce que le règlement fixe des fichiers du pli : leur nom, et leur format quand Word n'en est pas."""
    convention: Optional[dict] = None
    longueur: Optional[int] = None
    sans_word: Optional[str] = None         # la phrase dont la liste de formats n'a pas Word
    lot: bool = False                       # le numéro du lot, dans le nom de chaque fichier
    archive: Optional[str] = None           # le nom du fichier .zip, fait du SIREN de l'entreprise

    @property
    def maximum(self) -> int:
        """Ce qui reste au nom, sans son extension : « moins de 30 » en laisse 24."""
        return min(FICHIER_MAX, self.longueur - _EXTENSION - 1) if self.longueur else FICHIER_MAX


def nommage_du_reglement(pieces, siret: Optional[str] = None) -> Nommage:
    """Les règles de nommage du règlement, seul dans son fichier ou réuni à d'autres pièces."""
    lisibles = (p for type_ in types_portant("rc") for p in pieces
                if p.type == type_ and p.extracted_text and not p.extracted_text.startswith(TEXTE_PROVISOIRE))
    reglement = next(lisibles, None)
    if not reglement:
        return Nommage()
    texte = reglement.extracted_text
    return Nommage(detect_naming_convention(texte), longueur_des_noms(texte), sans_word(texte), lot_dans_les_noms(texte),
                   nom_de_l_archive(texte, siret))


def apply_convention(template: str, *, lot: str, entreprise: str, piece: str, maximum: int = FICHIER_MAX) -> str:
    """Applique le template détecté avec des segments sanitisés. Trop long : le nom de la pièce garde la place qui reste."""
    def nom() -> str:
        return template.replace("{lot}", lot).replace("{entreprise}", entreprise).replace("{piece}", piece)

    # le nom de l'entreprise est le même sur toutes ses pièces : il ne se coupe pas selon la longueur de chacune
    lot, entreprise, piece = _sanitize_segment(lot), nom_propre(_sanitize_segment(entreprise), min(25, maximum // 2)), _sanitize_segment(piece)
    if len(nom()) > maximum:
        entier, lot, piece = piece, nom_propre(lot, min(12, maximum // 4)), ""
        piece = nom_propre(entier, max(maximum - len(nom()), 3))
    return nom()
