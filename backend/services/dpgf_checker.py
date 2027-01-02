"""Contrôle de forme d'un tableau de prix rempli par l'entreprise (DPGF, BPU, DQE), tableur ou Word : sans IA, et sans avis sur un prix.

Des faits, à leur ligne du tableur, ou sous leur désignation dans un Word : une ligne sans prix ou à 0 €, une cellule en erreur de calcul, un total affiché qui n'est pas la
somme de ses lignes, une ligne ou une quantité qui n'est plus celle de l'acheteur (`trame_des_prix`). Une ligne est à chiffrer quand elle porte une unité ou une quantité : un titre de chapitre, une note, un sous-total
n'en ont pas ; ou quand la même est chiffrée dans une autre tranche. Les colonnes se repèrent par l'en-tête, ou par ce qu'elles contiennent quand
l'acheteur ne les a pas titrées (`_sans_titres`) ; sans colonne d'unité ou de quantité et de prix reconnues, rien n'est vérifié (`nb_lignes` à 0, dit dans `notes`) : jamais de devinette. Lecture bloquante : à appeler hors de la boucle d'événements."""
import logging
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from itertools import combinations, islice, takewhile, zip_longest
from pathlib import Path
from typing import Callable, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple, Union

from services import additions_des_prix, extraction_processus, trame_des_prix
from services.accords import enumerer
from services.dpgf_ouvrages import MAX_COLONNES, ZONE_ENTETE, colonne_de_texte, nature, norm, onglets, texte_des_cellules, zone_des_intitules
from services.garde_archives import ArchiveDemesuree, controler_tableur
from services.journaux import fichier_sans_nom, motif
from services.lecture_ods import onglets_ods
from services.lots_cites import lots_cites
from services.pdfium_processus import TravailPdfiumEchoue
from services.tableur_formules import avertissement_formules, compter_formules_sans_valeur
from services.texte_libre import abreger

logger = logging.getLogger(__name__)

_MAX_LIGNES = 20_000        # lues par onglet
_ZEROS_POUR_UNE = 50        # quantités à zéro, pour une écrite, à partir desquelles ce zéro ne dit plus « rien à chiffrer »
_NOMMEES = 3                # lignes citées avec leur désignation ; au-delà, leurs numéros
_NOMMEES_WORD = 8           # un tableau Word n'a pas de numéros de ligne
_TABLEURS = (".xlsx", ".xlsm", ".xls", ".ods")
_TITRE_DE_LOT = 150         # caractères, au plus, du paragraphe qui l'annonce
_WORD = (".docx", ".doc", ".odt", ".rtf")
_PLAGES = 20                # numéros ou plages de numéros écrits dans une remarque
_REMARQUES = 20
_TOTAUX = 300               # totaux vérifiés par onglet, chacun contre autant de blocs au plus (un fichier hostile en aurait des milliers)
_SOUS_TITRE = 80            # au-delà, une phrase sous l'en-tête est une consigne, pas le titre d'une colonne
_ENTETES = 200              # lignes sans aucun nombre où un second en-tête est cherché
_CODE = re.compile(r"\d\.&")     # « 9 », « 9.& », « 9.T » : la colonne masquée d'un logiciel de métré, à côté des vrais numéros

# En-têtes, en texte normalisé (`norm` : minuscules, sans accents ni ponctuation ; « P.U.H.T. » devient « p u h t »).
_INTITULE = re.compile(r"^(?:n\w* (?:et )?)?(?:designations?|descripti(?:f|fs|on|ons)|libelles?|intitules?|natures?|ouvrages?|prestations?|denominations?)\b")
_REPERE = re.compile(r"^(?:n|no|num|numero|ref|reference|code|art|article|poste)\b")      # « N° de prix » : un numéro, pas un prix
_TVA = re.compile(r"\bt ?v ?a\b")
_TTC = re.compile(r"\bt ?t ?c\b|\btoutes taxes\b|\bnet a payer\b")
_HT = re.compile(r"\bh ?t\b|\bhors taxes?\b")
_UNITAIRE = re.compile(r"\bunitaires?\b|\bp ?u(?: ?h ?t)?\b|\blettres?\b")
_MONTANT = re.compile(r"\b(?:montants?|depenses?|tot(?:al|aux)?|global|somme)\b|\bp ?t(?: ?h ?t)?\b|^h ?t$")
_PRODUIT = re.compile(r"^produits?(?: (?:h ?t|hors taxes?|en euros?|€))*$")         # quantité × prix unitaire ; ailleurs, un article
_UNITE_COURANTE = re.compile(r"(?:u|ut|un|unites?|ens|ensembles?|ff?t?|forf|forfaits?|gl|global|m|ml|m l|m2|m3|kg|t|h|j|jours?|semaines?|mois|pm|p|pces?|pieces?)")
_UNITES_MIN = 5             # dans une même colonne, pour reconnaître un tableau de prix sans ses titres de colonnes
_COTE = re.compile(r"(?:m ?[23l]|l|h|lg|la?rg(?:eur)?|long(?:ueur)?|ep(?:aisseur)?|haut(?:eur)?|prof(?:ondeur)?|diam(?:etre)?)")
_PRIX = re.compile(r"€|\b(?:prix|couts?|valeur|h ?t|hors taxes?|euros?|chiffres?)\b")

# Lignes de calcul. Un ouvrage dont le nom y ressemble (« Nettoyage total du bâtiment », « Remise en état ») garde son unité : il reste à chiffrer.
_TOTAL = re.compile(r"^(?:sous |s )?tota(?:l|ux)\b|^montant (?:tot(?:al)?|global|h ?t|hors taxes?|du lot|des travaux|de la tranche)\b")
_TOTAL_AILLEURS = re.compile(r"\bsous tota(?:l|ux)\b|\btotal (?:general|h ?t|hors taxes?|du lot)\b|^prix (?:global|total)\b")
_LIGNE_DE_TVA = re.compile(r"^(?:montant |dont )?(?:de (?:la )?)?t ?v ?a\b")
_REMISE = re.compile(r"^(?:remise(?: commerciale| exceptionnelle| globale| de \d.*)?$|rabais|ristourne|escompte)\b")
# « Disjoncteur supplémentaire » est un ouvrage de la base ; « prestation supplémentaire », « travaux supplémentaires » sont des options.
_PSE = r"p ?s ?e(?: ?\d+)*"                                     # « PSE », « PSE 2 », « PSE10-1 »
_OPTION = re.compile(rf"\b(?:options?|optionnel\w*|variantes?|{_PSE}|plus value|moins value|non compris\w*|supplementaires? eventuel\w*"
                     r"|(?:prestations?|travaux|offres?) (?:techniques? )?supplementaires?)\b")
_PARTIE_EN_OPTION = re.compile(rf"^(?:tranches? optionnelles?|options?|variantes?|{_PSE}|prestations? supplementaires?|plus values?|moins values?)\b")
_SOUS_TOTAL_DE = re.compile(r"^(?:sous |s )?tota(?:l|ux)\b(?: (?:h ?t|hors taxes?|partiel|general|de|du|des|d|chapitre|poste|\d+)\b)*| (?:h ?t|hors taxes?)$")

# Ce qu'une cellule dit sans nombre.
_SANS_OBJET = re.compile(r"^(?:p ?m|pour memoire|memoire|sans objet|s ?o|neant|inclus\w*|compris\w*|offert\w*|gratuit\w*|voir|cf|hors lot|non concerne\w*"
                         r"|i ?p ?u|y ?c(?: compris)?|y compris)\b")          # « IPU » : inclus dans les prix unitaires ; « yc » : y compris
_POUR_MEMOIRE = re.compile(r"^(?:p m|pour memoire)\b")       # « P.M. Mise à disposition des échafaudages du lot 1 » : aucun prix n'y est attendu
_NOTE = re.compile(r"^(?:localisations?|nota|n ?b|y compris)\b")     # sous un intitulé, avant sa ligne de quantité : ne la nomme pas
_NE_PAS_CHIFFRER = re.compile(r"^ne pas (?:chiffrer|remplir|renseigner|completer)\b")
# « Article non défini qui fera l'objet d'un devis détaillant la main d'œuvre » : rien à y chiffrer au dépôt
_SUR_DEVIS = re.compile(r"\b(?:fera|feront|fait|font|faisant)\s+l\s+objet\s+d\s?(?:un\s+|e\s+)?devis\b")
_A_REMPLIR = re.compile(r"^(?:a (?:completer|remplir|renseigner|chiffrer|preciser|definir)|non chiffre\w*|n ?c)\b")
_BORDEREAU = re.compile(r"\b(?:bpu|bordereau)\b")          # à côté d'une DPGF ou d'un DQE, ses prix y sont déjà comptés
_MONNAIE = re.compile(r"€|\b(?:eur|euros?|h ?t|hors taxes?)\b")
_EN_LETTRES = re.compile(r"\b(?:deux|trois|quatre|cinq|six|sept|huit|neuf|dix|onze|douze|treize|quatorze|quinze|seize|vingts?|trente"
                         r"|quarante|cinquante|soixante|cents?|mille|millions?|un euro|centimes?)\b")
# « - Marque : », « Référence : » : l'acheteur attend ce que l'entreprise pose. Remplie, la ligne ne finit plus sur ses deux-points.
_MATERIEL = re.compile(r"^(?:marques?|references?|modeles?|types?|fabricants?)(?: (?:et|ou) (?:marques?|references?|modeles?|types?))?(?: (?:proposee?s?|retenue?s?))?$")
# « Marque et référence du produit proposé (à compléter par l'entreprise) » : une colonne que l'acheteur laisse à l'entreprise.
_A_L_ENTREPRISE = re.compile(r"\ba (?:completer|remplir|renseigner|preciser|indiquer) par (?:l (?:entreprise|entrepreneur)|le (?:candidat|soumissionnaire|fournisseur|titulaire))\b")
_ERREUR = re.compile(r"#\S.*|Err\s?:\s?\d+")
_SOMME_ECRITE = re.compile(r"\d\s*(?:€|eur)", re.IGNORECASE)                  # « [Non totalisé] 270.60 € »
_PAS_UNE_UNITE = re.compile(r"\b(?:signature|cachet|signe|bon pour|[lv]u et (?:approuve|accepte|verifie)|fait a|recapitulati\w*|a reporter|report)\b|^(?:le|date|fait|nom)\b[\s.:_…]*$")
_UN_ENSEMBLE = re.compile(r"^(?:ens\w*|e|f ?f?t?|fo?rf\w*|glob\w*|gl|lot)\b")          # l'unité d'un chapitre entier ; un mètre carré n'en est pas une
_UNE_PIECE = re.compile(r"^(?:u|ut|un\w*|pi?e?ces?)\b")
_NOMBRE_ECRIT = re.compile(r"[-+]?\d[\d\s.,]*(?=\s*(?:€|eur|h\.?\s?t\b|/|$))", re.IGNORECASE)


class _Colonnes(NamedTuple):
    designation: int
    intitules: range                # la désignation, et les colonnes sans titre qu'elle couvre
    mesures: Tuple[int, ...]        # unités et quantités
    unites: Tuple[int, ...]         # celles des unités seules
    quantites: bool                 # l'en-tête a une colonne de quantités
    unitaires: Tuple[int, ...]      # celles en chiffres à la fin : sans colonne de montants, un total s'écrit sous la dernière
    lettres: Tuple[int, ...]        # parmi les unitaires, celles où le prix se répète en toutes lettres
    montants: Tuple[int, ...]       # hors taxes
    a_l_entreprise: Tuple[Tuple[int, str], ...]     # « Marque (à compléter par l'entreprise) » : ni un ouvrage, ni une mesure, ni un prix
    titres: Tuple[str, ...]         # pour reconnaître l'en-tête répété en haut de chaque page
    hauteur: int                    # une ou deux lignes de tableur


class _Total(NamedTuple):
    numero: int
    montant: float
    borne: int
    option: bool


@dataclass
class _Onglet:
    nom: str
    word: bool = False
    lignes: int = 0
    prix: int = 0                                           # lignes dont un prix ou un montant est un nombre non nul
    sans_prix: List[Tuple[int, str]] = field(default_factory=list)
    a_zero: List[Tuple[int, str]] = field(default_factory=list)
    sans_montant: List[Tuple[int, str]] = field(default_factory=list)
    en_erreur: List[Tuple[int, str]] = field(default_factory=list)
    total_vide: List[Tuple[int, str]] = field(default_factory=list)     # le dernier total, quand aucun n'est rempli
    a_renseigner: List[Tuple[int, str]] = field(default_factory=list)   # « - Marque : », rien d'écrit
    a_l_entreprise: Dict[str, bool] = field(default_factory=dict)       # ses colonnes à elle, et si quelque chose y est écrit
    totaux_faux: List[str] = field(default_factory=list)
    total: Optional[float] = None
    a_un_total: bool = False                                # une colonne de montants : un total y est attendu (un bordereau n'en a pas)
    forfaits: bool = False                                  # des montants sans unité ni quantité : lus, jamais comptés
    hors_options: bool = False                              # `total` : celui de la base, des options chiffrées ont le leur
    ajout_avant_tva: bool = False                           # « Compte prorata 1,5 % » entre le total hors taxes et la TVA : lequel est l'offre ?
    sans_quantites: bool = False                            # l'acheteur les a laissées à zéro : le total ne dit rien de l'offre
    multiplie: str = ""                                     # « Total Chambre | ens | 12 | 16 650 » : un total compté douze fois
    rangees: List["_Rangee"] = field(default_factory=list)  # toutes, pour les comparer à celles de l'acheteur


@dataclass
class _Rangee:
    numero: int
    libelle: str
    cle: str                    # le libellé, sans accents ni numéro
    a_chiffrer: bool = False
    numero_de_prix: str = ""    # « 3.2.1 »
    muette: bool = False        # rien d'écrit après sa désignation
    quantites: Tuple[Optional[float], ...] = ()


def check_dpgf(file_path: Path, attente_s: Optional[float] = None, trame: Optional[Path] = None) -> dict:
    """Le rapport : `valid` (rien à relever), `warnings` (ce qui est à relire), `notes` (ce qui n'a pas été vérifié ou compté), `total_ht`
    (le total hors taxes du tableau, None s'il ne se lit pas sans doute possible), `nb_lignes` à chiffrer, dont `nb_lignes_remplies` et
    `nb_lignes_vides`. `attente_s` : le temps laissé à un processus de lecture pour se libérer. `trame` : le tableau vierge de l'acheteur,
    comparé à celui-ci quand les deux sont des tableurs, ou les deux des Word."""
    suffixe = file_path.suffix.lower()
    if suffixe == ".pdf":
        return _rapport(notes=["PDF : les prix ne s'y lisent pas cellule par cellule, la forme n'est pas vérifiée"])
    if suffixe in _WORD:
        return _check_word(file_path, attente_s, trame if trame and trame.suffix.lower() in _WORD else None)
    if suffixe not in _TABLEURS:
        return _rapport([f"Format non supporté : {suffixe}"])
    try:
        return extraction_processus.lire_hors_api(
            controler_classeur, file_path, str(trame) if trame and trame.suffix.lower() in _TABLEURS else None, attente_s=attente_s)
    except TravailPdfiumEchoue as e:        # délai, mémoire, serveur occupé : jamais relu dans l'API
        if trame and e.raison != "attente":
            return check_dpgf(file_path, attente_s)             # le fichier de l'acheteur y est peut-être pour tout
        return _non_lu(file_path, e, "Tableur non lisible en l’état : ouvrez-le dans votre tableur, enregistrez-le au format .xlsx, puis redéposez-le")


def _non_lu(chemin: Path, echec: TravailPdfiumEchoue, conseil: str) -> dict:
    logger.warning("Contrôle d'un tableau de prix interrompu (%s) : %s", fichier_sans_nom(chemin), echec.raison)
    if echec.raison == "attente":           # le fichier n'y est pour rien
        return _rapport(notes=["Forme non vérifiée : beaucoup de fichiers se lisaient au même moment. Redéposez ce tableau pour la vérifier"])
    return _rapport([conseil])


def _lire_tableur(chemin: Path) -> Tuple[List[_Onglet], int]:
    """(ses onglets de prix, le nombre de ses formules jamais calculées)."""
    controler_tableur(chemin)           # bombe de décompression : jamais ouverte
    lus: list = []
    ods = chemin.suffix.lower() == ".ods"
    feuilles = onglets_ods(chemin, lignes_vides_exactes=True, formules_sans_valeur=lus) if ods else onglets(chemin)
    releves = [o for o in (_lire_onglet(nom, lignes) for nom, lignes in feuilles) if o is not None]
    return releves, len(lus) if ods else compter_formules_sans_valeur(chemin)


def controler_classeur(chemin: str, trame: Optional[str] = None) -> dict:
    """Le rapport d'un tableur, lu dans le processus d'extraction."""
    file_path = Path(chemin)
    try:
        releves, sans_valeur = _lire_tableur(file_path)
    except Exception as e:
        logger.warning("Contrôle d'un tableau de prix impossible (%s) : %s", fichier_sans_nom(file_path), motif(e))
        # Seule la garde des archives écrit pour l'utilisateur ; ailleurs, le texte peut citer un chemin du serveur.
        suite = str(e) if isinstance(e, ArchiveDemesuree) else (
            "ouvrez-le dans votre tableur, enregistrez-le au format .xlsx, puis redéposez-le")
        return _rapport([f"Tableur non lisible en l’état : {suite}"])
    return _assembler(releves, sans_valeur, _de_l_acheteur(lambda: _lire_tableur(Path(trame))[0]) if trame else [], _additions(file_path))


def _additions(chemin: Path) -> Dict[str, List[str]]:
    """Par onglet, les lignes que son total oublie ou compte deux fois ; rien si ses formules ne se lisent pas."""
    try:
        return {a.onglet: additions_des_prix.phrases(a) for a in additions_des_prix.relire(str(chemin))}
    except Exception as e:
        logger.warning("Formules d'un tableau de prix non relues : %s", motif(e))
        return {}


def _de_l_acheteur(lire: Callable[[], List[_Onglet]]) -> List[_Onglet]:
    """Les tableaux de la trame ; aucun si elle ne se lit pas : celui de l'entreprise se contrôle quand même."""
    try:
        return [o for o in lire() if o.lignes]
    except Exception as e:
        logger.warning("Tableau de prix de l'acheteur non comparé : %s", motif(e))
        return []


def _lire_word(chemin: Path, attente_s: Optional[float]) -> List[_Onglet]:
    parties = _parties_du_word(extraction_processus.tableaux_du_fichier(chemin, attente_s))
    return [o for nom, lignes in parties.items() if (o := _lire_onglet(nom, lignes, word=True)) is not None]


def _check_word(chemin: Path, attente_s: Optional[float], trame: Optional[Path]) -> dict:
    conseil = "Tableaux non lisibles en l’état : ouvrez le fichier dans Word, enregistrez-le au format .docx, puis redéposez-le"
    try:
        releves = _lire_word(chemin, attente_s)
    except TravailPdfiumEchoue as e:
        return _non_lu(chemin, e, conseil)
    except Exception as e:              # abîmé, protégé
        logger.warning("Contrôle d'un tableau de prix Word impossible (%s) : %s", fichier_sans_nom(chemin), motif(e))
        return _rapport([conseil])
    return _assembler(releves, 0, _de_l_acheteur(lambda: _lire_word(trame, attente_s)) if trame else [])


def _parties_du_word(blocs: Iterable) -> Dict[str, List[list]]:
    """Les tableaux de prix de chaque lot, bout à bout, sous le titre qui l'annonce (« Lot n° 8 – Maçonnerie ») : un bordereau Word réunit
    souvent tous les lots. Un tableau sans en-tête continue le précédent s'il a le même nombre de colonnes ; un autre (signature, rabais
    sur catalogue) n'est pas un tableau de prix."""
    parties: Dict[str, List[list]] = {}
    noms: Dict[Tuple[str, ...], str] = {}
    nom, largeur = "", 0
    for bloc in blocs:
        if not isinstance(bloc, str) and len(remplies := [c for rangee in bloc for c in rangee if c]) == 1:
            bloc = remplies[0]          # un titre encadré
        if isinstance(bloc, str):
            if len(bloc) <= _TITRE_DE_LOT and re.match(r"lots? ", norm(bloc)) and (lots := tuple(lots_cites(bloc))):
                nom, largeur = noms.setdefault(lots, abreger(bloc, 60)), 0
            continue
        colonnes = max(map(len, bloc), default=0)
        if any(_colonnes(bloc, i, stricte=largeur > 0) for i in range(min(len(bloc), ZONE_ENTETE))) or colonnes == largeur > 0:
            largeur = colonnes
            parties.setdefault(nom, []).extend([*bloc, []])
    return parties


# ─── En-tête et colonnes ──────────────────────────────────────────────────────────

def _role(titre: str) -> Optional[str]:
    """Ce que porte une colonne, d'après son en-tête."""
    t = norm(titre)
    if nature(titre) in ("unite", "quantite"):
        return "mesure"
    if _INTITULE.match(t):
        return "designation"        # « Désignation des ouvrages et prix hors taxes » comprise
    if not t or _REPERE.match(t) or _SANS_OBJET.match(t) or _TVA.search(t) or (_TTC.search(t) and not _HT.search(t)):
        return None
    if _UNITAIRE.search(t):
        return "lettres" if re.search(r"\blettres?\b", t) else "unitaire"
    if _MONTANT.search(t):
        return "montant"
    if _PRIX.search(t):
        return "unitaire"
    return "designation" if nature(titre) in ("designation", "titre_lot") else None


def _textes(ligne: Sequence) -> List[str]:
    return [v if isinstance(v, str) else "" for v in ligne]


def _colonnes(lignes: List[list], i: int, stricte: bool) -> Optional[_Colonnes]:
    """Les colonnes, si la ligne i est l'en-tête d'un tableau de prix. `stricte` : la désignation doit y être titrée (un second tableau dans
    la feuille), sinon c'est la colonne la plus fournie en texte à gauche des unités."""
    titres = _textes(lignes[i])
    designation = next((j for j, t in enumerate(titres) if _role(t) == "designation"), None)
    hauteur = 1
    if designation is not None and i + 1 < len(lignes):         # « Prix HT » au-dessus de « Unitaire » et « Total »
        suite = lignes[i + 1]
        remplies = [j for j, v in enumerate(suite) if v not in (None, "")]
        if (remplies and all(j > designation and isinstance(suite[j], str) and len(suite[j]) <= _SOUS_TITRE for j in remplies)     # pas un « Nota : … »
                and any(_role(suite[j]) for j in remplies)):
            titres = [f"{haut} {bas}".strip() for haut, bas in zip_longest(titres, _textes(suite), fillvalue="")]
            hauteur = 2
    roles = [_role(t) for t in titres]
    for j in _hauteurs([norm(t) for t in titres], roles):
        roles[j] = None
    prix = [j for j, r in enumerate(roles) if r == "unitaire"]
    if "montant" not in roles and any(_UNITAIRE.search(norm(titres[j])) for j in prix[:-1]) and not _UNITAIRE.search(norm(titres[prix[-1]])):
        sien = norm(titres[prix[-1]])                           # « PU | Prix » : le second est le montant de la ligne
        for j in prix:                                          # « PU | Quantité | Prix | Quantité | Prix » : un montant par bâtiment
            if j == prix[-1] or (norm(titres[j]) == sien and nature(titres[j - 1]) == "quantite"):
                roles[j] = "montant"
    if "montant" not in roles and prix:
        roles = ["montant" if j > prix[-1] and _PRODUIT.match(norm(t)) else r for j, (t, r) in enumerate(zip(titres, roles))]
    mesures = [j for j, r in enumerate(roles) if r == "mesure"]
    if not mesures or not any(r in ("unitaire", "lettres", "montant") for r in roles):
        return None
    if designation is None and not stricte:
        designation = colonne_de_texte(lignes[i + 1:i + 1 + ZONE_ENTETE], avant=min(mesures), exclues=set())
    if designation is None:
        return None

    def de(*attendus: str) -> Tuple[int, ...]:
        return tuple(j for j, r in enumerate(roles) if r in attendus and j > designation)

    unitaires, montants = de("lettres") + de("unitaire"), de("montant")
    if not unitaires and not montants:
        return None
    quantites = any(nature(titres[j]) == "quantite" for j in mesures)
    unites = tuple(j for j in mesures if nature(titres[j]) == "unite" and j > designation)
    prises = {designation, *mesures, *(j for j, r in enumerate(roles) if r in ("unitaire", "lettres", "montant"))}
    a_l_entreprise = tuple((j, _sans_consigne(t)) for j, t in enumerate(titres) if j not in prises and _laissee_a_l_entreprise(norm(t)))
    return _Colonnes(designation, zone_des_intitules(titres, designation), tuple(mesures), unites, quantites, unitaires, de("lettres"), montants, a_l_entreprise,
                     tuple(norm(t) for t in titres), hauteur)


def _sans_titres(lignes: List[list]) -> Optional[Tuple[int, _Colonnes]]:
    """(indice du premier ouvrage, colonnes) d'un tableau dont l'acheteur n'a pas titré les colonnes : l'une ne dit que des unités, à droite
    des ouvrages ; la quantité la suit, puis le prix unitaire et le montant. Ce que l'entreprise a écrit doit le confirmer (quantité × prix =
    montant). Au moindre doute, rien."""
    textes = [(i, j, norm(v)) for i, ligne in enumerate(lignes) for j, v in enumerate(ligne) if isinstance(v, str) and v.strip()]
    unites = Counter(j for _i, j, t in textes if _UNITE_COURANTE.fullmatch(t))
    unite, combien = unites.most_common(1)[0] if unites else (0, 0)
    if combien < _UNITES_MIN:
        return None
    ouvrages = [i for i, j, t in textes if j == unite and _UNITE_COURANTE.fullmatch(t)]
    designation = colonne_de_texte(lignes[ouvrages[0]:], avant=unite, exclues=set())
    if designation is None or sum(j == unite and i >= ouvrages[0] for i, j, _t in textes) > 1.25 * combien:
        return None
    chiffres = [[_nombre(v) for v in [*lignes[i], None, None, None][unite + 1:unite + 4]] for i in ouvrages]
    avec_prix, avec_montant = [c for c in chiffres if c[1]], [c for c in chiffres if c[2]]
    justes = [c for c in chiffres if all(c) and abs(c[0] * c[1] - c[2]) <= max(0.02, 0.001 * abs(c[2]))]
    if avec_prix and (not avec_montant or len(justes) < 0.8 * sum(1 for c in avec_prix if c[2])):
        return None
    if not avec_prix and not avec_montant and any(c[0] for c in chiffres) and not any(c[0] == 1 for c in chiffres):
        return None                                         # « m² | 12,50 » : un prix, peut-être, et non une quantité
    return ouvrages[0], _Colonnes(designation, range(designation, designation + 1), (unite, unite + 1), (unite,), True, (unite + 2,), (), (unite + 3,),
                                  (), (), 0)


def _laissee_a_l_entreprise(titre: str) -> bool:
    return bool(_A_L_ENTREPRISE.search(titre) or (_MATERIEL.match(titre) and re.search(r"\bmarques?\b|\bfabricants?\b|\bpropose", titre)))


def _sans_consigne(titre: str) -> str:
    """« Marque et référence (à compléter par l'entreprise) » : son nom seul."""
    return abreger(" ".join(re.sub(r"\([^()]*\)", " ", titre).split()) or " ".join(titre.split()), 60)


def _hauteurs(titres: List[str], roles: list) -> List[int]:
    """« ML* | LRG* | LG* | HT* | M2* » : entre deux cotes, « HT » est une hauteur, quand une autre colonne dit un prix."""
    return [j for j, t in enumerate(titres) if t in ("ht", "h t") and any(r in ("montant", "unitaire") for k, r in enumerate(roles) if k != j)
            and any(_COTE.fullmatch(voisin) for voisin in titres[max(0, j - 1):j] + titres[j + 1:j + 2])]


def _entete_repetee(ligne: list, colonnes: _Colonnes) -> bool:
    memes = [j for j, titre in enumerate(colonnes.titres[:len(ligne)]) if titre and isinstance(ligne[j], str) and norm(ligne[j]) == titre]
    return len(memes) >= 2 and any(j in colonnes.unitaires + colonnes.montants for j in memes)


# ─── Cellules ─────────────────────────────────────────────────────────────────────

def _nombre(valeur) -> Optional[float]:
    """Un nombre, ou un nombre écrit : « 1 250,00 € HT », « 12,50 €/ml »."""
    if isinstance(valeur, str):
        ecrit = _NOMBRE_ECRIT.match(valeur.strip())
        if ecrit is None:
            return None
        entiers, virgule, decimales = re.sub(r"\s", "", ecrit.group()).replace(",", ".").rpartition(".")
        try:
            return float(entiers.replace(".", "") + virgule + decimales)
        except ValueError:
            return None
    if isinstance(valeur, bool) or not isinstance(valeur, (int, float)):
        return None
    return float(valeur) if math.isfinite(valeur) else None


def _prix(valeur, en_lettres: bool = False) -> Union[None, float, str]:
    """Une cellule de prix : un nombre, « lettres » (« douze euros »), « texte » (« inclus », « pour mémoire »…), « erreur » (« #VALEUR! »),
    ou None : rien n'y vaut un prix."""
    nombre = _nombre(valeur)
    if nombre is not None or not isinstance(valeur, str):
        return nombre
    if _ERREUR.fullmatch(valeur.strip()):
        return "erreur"
    t = norm(valeur)
    if en_lettres:
        return "texte" if _SANS_OBJET.match(t) else "lettres" if _EN_LETTRES.search(t) else 0.0 if "zero" in t else None
    return "texte" if not _A_REMPLIR.match(t) and len(re.sub(r"[^a-z]", "", _MONNAIE.sub("", t))) >= 2 else None


def _mots(cellules: list) -> List[str]:
    """Ce que les colonnes d'unité et de quantité portent d'écrit : ni un nombre, ni une somme, ni le bas d'un tableau (« TVA 20 % », cachet)."""
    return [v for v in cellules if isinstance(v, str) and _nombre(v) is None
            and not _SOMME_ECRITE.search(v) and not _PAS_UNE_UNITE.search(norm(v)) and not _genre([norm(v)], False)]


def _a_une_mesure(cellules: list) -> bool:
    """L'unité et la quantité d'une ligne : y a-t-il quelque chose à chiffrer ? Ni « pour mémoire », ni « inclus », ni une quantité à 0."""
    textes = _mots(cellules)
    if any(_SANS_OBJET.match(norm(t)) for t in textes):
        return False
    nombres = [n for n in map(_nombre, cellules) if n is not None]
    return any(nombres) if nombres else any(len(t.strip()) <= 40 and re.search(r"[^\W\d_]", t) for t in textes)


def _montant_deplace(ligne: list, colonnes: _Colonnes, genre: Optional[str], du_recapitulatif: Optional[int]) -> Optional[int]:
    """La colonne où une ligne sans prix écrit son montant, faute d'une case à lui : « Total H.T. : 3 177,30 » dans des cellules fusionnées
    de l'unité au montant. Un nombre n'est pas une unité ; sous une quantité ou un prix unitaire, il faut un total, ou la colonne d'un total."""
    if any(ligne[j] not in (None, "") for j in colonnes.montants):
        return None
    ecrits = [j for j in dict.fromkeys(colonnes.mesures + colonnes.unitaires) if j > colonnes.designation and ligne[j] not in (None, "")]
    if len(ecrits) > 1 and genre in ("total ht", "tva", "ttc"):     # « MONTANT TOTAL H.T. » écrit lui-même sous l'unité, sa désignation vide
        ecrits = [j for j in ecrits if not (isinstance(ligne[j], str) and _genre([norm(ligne[j])], False) == genre)]
    if len(ecrits) != 1 or _nombre(ligne[ecrits[0]]) is None:
        return None
    j = ecrits[0]
    return j if j in colonnes.unites or j == du_recapitulatif or genre in ("total ht", "tva", "ttc") else None


def _vider_les_quantites_a_etablir(lignes: List[list], colonnes: _Colonnes) -> bool:
    """Une colonne de quantités où l'acheteur n'a mis que des zéros est à remplir par l'entreprise, ou ne sert pas (un accord-cadre : seuls les
    prix unitaires comptent) : elle se lit comme vide. De même quand il en reste une oubliée parmi des centaines de zéros (vu : 367 zéros et un
    « 2 », les prix n'étaient plus vérifiés). Un zéro parmi des quantités dit, lui, qu'il n'y a rien à chiffrer. Rend vrai pour des centaines."""
    sans_quantites = False
    for j in set(colonnes.mesures) - set(colonnes.unites):
        ecrites = [(ligne, n) for ligne in lignes if j < len(ligne) and (n := _nombre(ligne[j])) is not None]
        nuls = [ligne for ligne, n in ecrites if not n]
        if len(ecrites) >= 2 and (len(ecrites) - len(nuls)) * _ZEROS_POUR_UNE <= len(nuls):
            for ligne in nuls:
                ligne[j] = None
            sans_quantites = sans_quantites or len(nuls) >= _ZEROS_POUR_UNE
    return sans_quantites


# ─── Un onglet ────────────────────────────────────────────────────────────────────

def _lire_onglet(nom: str, brutes: Iterable[Sequence], word: bool = False) -> Optional[_Onglet]:
    """Ce qu'un onglet contient, ou None s'il n'est pas un tableau de prix (page de garde, récapitulatif, planning)."""
    lignes = [list(l)[:MAX_COLONNES] for l in islice(brutes, _MAX_LIGNES)]
    debut = next(((i, c) for i in range(min(len(lignes), ZONE_ENTETE)) if (c := _colonnes(lignes, i, stricte=False))), None)
    debut = debut or (None if word else _sans_titres(lignes))
    if debut is None:
        return None
    i, colonnes = debut
    _sans_codes(lignes, colonnes.designation)
    onglet = _Onglet(nom, word)
    sommes: Dict[int, _Sommes] = defaultdict(_Sommes)       # une par colonne de montants (bâtiments, tranches)
    sans_quantite: List[Tuple[int, str]] = []               # un prix unitaire, ni quantité ni montant
    suite: List[_Rangee] = []
    intitule, essais = "", 0
    du_recapitulatif: Optional[int] = None                  # la colonne où un total s'écrit, quand ce n'est pas celle des montants
    en_option: Optional[str] = None                         # le numéro (ou "") du titre d'options sous lequel se trouvent les lignes
    hors_prix: Optional[str] = None                         # le numéro d'une ligne « ne pas chiffrer »
    sous_totaux: Dict[str, float] = {}                      # par chapitre, pour le récapitulatif
    un_total = False                                        # au moins un total porte un montant
    general: Optional[float] = None                         # « TOTAL GENERAL », écrit hors des colonnes des bâtiments qu'il additionne
    entete = lignes[i]
    i += colonnes.hauteur
    if i < len(lignes) and _numerote_les_colonnes(lignes[i]):
        i += 1
    onglet.sans_quantites = _vider_les_quantites_a_etablir(lignes[i:], colonnes)
    while i < len(lignes):
        ligne, numero = lignes[i], i + 1
        i += 1
        textes = [(j, norm(v)) for j, v in enumerate(ligne) if isinstance(v, str) and v.strip()]
        if (not textes and all(v in (None, "") for v in ligne)) or _entete_repetee(ligne, colonnes):
            continue
        if len(textes) >= 3 and essais < _ENTETES and not any(_nombre(v) for v in ligne):
            essais += 1
            if (autre := _colonnes(lignes, i - 1, stricte=True)) is not None:
                colonnes = autre
                i += autre.hauteur - 1
                onglet.sans_quantites = _vider_les_quantites_a_etablir(lignes[i:], colonnes) or onglet.sans_quantites
                continue

        ligne += [None] * (max(colonnes.mesures + colonnes.unitaires + colonnes.montants) + 1 - len(ligne))
        a_une_unite = any(re.search(r"[^\W\d_]", v) for v in _mots([ligne[j] for j in colonnes.mesures]))
        genre = _genre([re.sub(r"^(?:\d+ )+", "", t) for _, t in textes], a_une_unite)
        if len(colonnes.montants) == 1 and (deplace := _montant_deplace(ligne, colonnes, genre, du_recapitulatif)) is not None:
            ligne[colonnes.montants[0]], ligne[deplace] = ligne[deplace], None
            du_recapitulatif = deplace
        mesures = [ligne[j] for j in colonnes.mesures]
        unitaires = [_prix(ligne[j], j in colonnes.lettres) for j in colonnes.unitaires]
        montants = [_prix(ligne[j]) for j in colonnes.montants]
        chiffres = [u for u in unitaires if isinstance(u, float)]
        nombres = [m for m in montants if isinstance(m, float)]
        libelle = texte_des_cellules(ligne[colonnes.intitules.start:colonnes.intitules.stop])
        libelle = libelle or next((ligne[j] for j, _ in textes if j < min(colonnes.mesures)), "")
        rangee = _Rangee(numero, abreger(libelle, 60), re.sub(r"^(?:\d+ )+", "", norm(libelle)), numero_de_prix=_numero(ligne, colonnes),
                         quantites=tuple(_nombre(ligne[j]) for j in colonnes.mesures if j not in colonnes.unites))
        suite.append(rangee)
        libelle = rangee.libelle
        if rangee.numero_de_prix and en_option and not f"{rangee.numero_de_prix}.".startswith(f"{en_option}."):
            en_option = None
        option = en_option is not None or any(_OPTION.search(t) for _, t in textes)
        additionnes = {j: v if isinstance(v, float) else None for j, v in
                       (zip(colonnes.montants, montants) if colonnes.montants else [(colonnes.unitaires[-1], unitaires[-1])])}

        if genre:
            if "erreur" in unitaires + montants:
                onglet.en_erreur.append((numero, libelle or "total"))
            if genre.startswith("total") and a_une_unite and any(chiffres):
                onglet.multiplie = onglet.multiplie or libelle
            if genre.startswith("total") and colonnes.montants and not any(_nombre(v) for v in mesures):    # pas un total de quantités
                un_total = un_total or any(v not in (None, "") for v in montants) or "erreur" in unitaires         # cases fusionnées : il est à gauche
                onglet.total_vide = [(numero, libelle or "total")]
            for j, affiche in additionnes.items():
                sommes[j].calcul(genre, numero, affiche, option)
            if genre.startswith("total") and len(colonnes.montants) > 1 and not nombres:
                a_part = [p for v in ligne[colonnes.designation + 1:] if isinstance(p := _prix(v), float)]
                general = a_part[0] if len(a_part) == 1 else general
            if genre.startswith("total") and len(nombres) == 1 and (chapitre := _SOUS_TOTAL_DE.sub("", rangee.cle).strip()):
                sous_totaux[chapitre] = nombres[0]
            continue
        a_chiffrer = _a_une_mesure(mesures)
        if textes and not any(chiffres + nombres) and ligne[textes[0][0]].rstrip().endswith(":") and _MATERIEL.match(textes[0][1]):
            a_chiffrer = False                                  # la marque s'écrit souvent dans la colonne des unités
            if len(textes) == 1:
                onglet.a_renseigner.append((numero, ligne[textes[0][0]].strip(" -•.:\u00a0")))
        if any(isinstance(v, str) and _NE_PAS_CHIFFRER.match(norm(v)) for v in ligne):
            hors_prix = rangee.numero_de_prix or None
            a_chiffrer = False
        elif hors_prix and rangee.numero_de_prix.startswith(f"{hors_prix}.") and not any(chiffres + nombres):
            a_chiffrer = False
        if a_chiffrer and not any(chiffres + nombres) and (_titre_des_suivantes(ligne, lignes[i:], colonnes) or _est_une_consigne(ligne, colonnes)
                                                           or _SUR_DEVIS.search(rangee.cle)):
            a_chiffrer = False                                  # « 1.2.1 Sécurité | ens | 1 », puis « 1.2.1.1 » : ses lignes portent les prix
        if not a_chiffrer:                                      # un titre, une note, un forfait sans unité
            for j, montant in additionnes.items():
                sommes[j].titre(montant or 0.0, option)
            onglet.forfaits = onglet.forfaits or any(chiffres + nombres)
            if _PARTIE_EN_OPTION.match(rangee.cle) and not any(nombres):
                en_option = rangee.numero_de_prix
            elif len(nombres) == 1 and abs(sous_totaux.get(rangee.cle, nombres[0]) - nombres[0]) > 1.0:
                onglet.totaux_faux.append(f"{'Au' if word else f'Ligne {numero} : au'} récapitulatif, « {libelle} » ({_euros(nombres[0])}) n'est pas "
                                          f"son sous-total ({_euros(sous_totaux[rangee.cle])})")
            if libelle and not _NOTE.match(rangee.cle):
                intitule = libelle
            rangee.muette = all(v in (None, "") for j, v in enumerate(ligne) if j > colonnes.designation and j not in colonnes.intitules)
            continue

        rangee.a_chiffrer = True
        if not rangee.cle and intitule:                         # l'unité et la quantité seules, sous l'intitulé : c'est lui qui la nomme
            rangee.libelle, rangee.cle = intitule, re.sub(r"^(?:\d+ )+", "", norm(intitule))
        onglet.lignes += 1
        for j, titre in colonnes.a_l_entreprise:
            onglet.a_l_entreprise[titre] = onglet.a_l_entreprise.get(titre, False) or (j < len(ligne) and str(ligne[j] or "").strip() != "")
        for j, montant in additionnes.items():
            sommes[j].ligne(montant or 0.0, option, en_option is not None)
        citee = (numero, libelle or intitule)
        if "erreur" in unitaires + montants:
            onglet.en_erreur.append(citee)
        elif any(nombres):
            onglet.prix += 1
        elif any(chiffres) or "lettres" in unitaires:           # répété en lettres ou non, la pose « incluse » à côté ou non
            onglet.prix += 1
            if "texte" not in montants:
                quantifiee = any(_nombre(v) for v in mesures)
                (onglet.sans_montant if quantifiee and montants else sans_quantite).append(citee)
        elif "texte" in unitaires + montants:
            pass
        elif _POUR_MEMOIRE.match(rangee.cle):
            onglet.lignes -= 1
        elif chiffres or (nombres and not unitaires):
            onglet.a_zero.append(citee)
        else:
            onglet.sans_prix.append(citee)

    onglet.rangees = suite
    oubliees = _oubliees(suite)
    onglet.lignes += len(oubliees)
    onglet.sans_prix = sorted(onglet.sans_prix + oubliees)
    if colonnes.montants and len(sans_quantite) * 2 <= onglet.prix:     # ailleurs, les montants sont remplis : ceux-là restent à calculer
        onglet.sans_montant = sorted(onglet.sans_montant + sans_quantite)
    if onglet.sans_montant:     # « Quantité (Adp) | Quantité (Entps.) » : les montants se calculent avec la seconde, encore vide
        remplies = [any(q is not None for q in colonne) for colonne in zip(*(r.quantites for r in suite if r.a_chiffrer))]
        if any(remplies):
            vides = [j for j, remplie in zip((j for j in colonnes.mesures if j not in colonnes.unites), remplies) if not remplie]
            onglet.a_l_entreprise |= {abreger(titre, 60): False for j in vides if j < len(entete) and (titre := " ".join(_textes(entete)[j].split()))}
    verdicts = [sommes[j].verdict(lisible=j in colonnes.montants and colonnes.quantites, word=word) for j in sorted(sommes)]
    if colonnes.montants:       # une seule colonne de prix : rien ne dit qu'elle porte des montants plutôt que des prix unitaires
        onglet.a_un_total = True
        onglet.totaux_faux = [f for faux, _ in verdicts for f in faux] + onglet.totaux_faux
    totaux = [t for _, t in verdicts]
    if onglet.multiplie:                                    # ses lignes ne s'additionnent pas une à une : aucun total ne se vérifie
        onglet.totaux_faux, totaux = [], []
    if un_total:
        onglet.total_vide = []
    if totaux and None not in totaux and (len(totaux) == 1 or abs(totaux[-1] - sum(totaux[:-1])) <= 1.0):
        onglet.total = totaux[-1]                               # plusieurs colonnes : la dernière, si elle additionne les autres
        onglet.hors_options = sommes[max(sommes)].hors_options
    elif general and totaux and None not in totaux and abs(general - sum(totaux)) <= 1.0:
        onglet.total = general
        onglet.hors_options = any(s.hors_options for s in sommes.values())
    onglet.ajout_avant_tva = any(s.ajout_avant_tva for s in sommes.values())
    return onglet


def _sans_codes(lignes: List[list], designation: int) -> None:
    """Retire la colonne de codes qu'un logiciel de métré laisse, masquée, devant le tableau : « 9.& » n'est ni un numéro ni un libellé."""
    for j in range(designation):
        if sum(1 for l in lignes if j < len(l) and isinstance(l[j], str) and _CODE.fullmatch(l[j].strip())) >= 3:
            for l in lignes:
                if j < len(l):
                    l[j] = None


def _est_une_consigne(ligne: list, colonnes: _Colonnes) -> bool:
    """« L'entrepreneur devra signaler avant la signature du marché… », dans la colonne des numéros : des mots restés sous la case fusionnée,
    dont un dans la colonne des unités, ne font pas une ligne à chiffrer."""
    return (any(len(v) > _SOUS_TITRE for v in ligne[:colonnes.designation] if isinstance(v, str))
            and not any(_nombre(ligne[j]) for j in colonnes.mesures))


def _oubliees(suite: List[_Rangee]) -> List[Tuple[int, str]]:
    """Les lignes laissées vides d'une trame sans unité ni quantité : même libellé et même voisine qu'une ligne chiffrée (« DOE », après
    « Installation de chantier », dans quatre tranches sur cinq). Un titre, lui, revient aussi souvent que les lignes qu'il annonce."""
    def voisines(k: int) -> set:
        proches = ((rang, suite[k + rang].cle) for rang in (-1, 1) if 0 <= k + rang < len(suite))
        return {(suite[k].cle, rang, cle) for rang, cle in proches if cle}
    chiffrees = [k for k, r in enumerate(suite) if r.a_chiffrer and r.cle]
    connues = {v for k in chiffrees for v in voisines(k)}
    fois, vides = Counter(suite[k].cle for k in chiffrees), Counter(r.cle for r in suite if r.muette)

    parents = {r.numero_de_prix.rpartition(".")[0] for r in suite if r.a_chiffrer}

    def un_titre(k: int) -> bool:
        """« Réf. : », que l'entreprise complète ; « 3.2.1 Peinture », dont les lignes qui suivent n'ont pas de numéro ; « 1.3.2 Géotextile »,
        chiffré plus bas, après son descriptif, en « 1.3.2.1 Sous carports » et « 1.3.2.2 Hors carports »."""
        suivante = suite[k + 1] if k + 1 < len(suite) else None
        return suite[k].libelle.rstrip().endswith(":") or suite[k].numero_de_prix in parents - {""} or bool(
            suivante and suivante.a_chiffrer and (suivante.cle == suite[k].cle or suite[k].numero_de_prix and not suivante.numero_de_prix))
    return [(r.numero, r.libelle) for k, r in enumerate(suite)
            if r.muette and vides[r.cle] < fois[r.cle] and voisines(k) & connues and not un_titre(k)]


def _numerote_les_colonnes(ligne: list) -> bool:
    """« 1 | 2 | 3 | 4 | 5 = 3 x 4 », ou « A | B | C », sous l'en-tête."""
    reperes = [str(v).strip("() ").lower() for v in ligne if v not in (None, "")]
    rangs = [r[0] for r in reperes if re.fullmatch(r"(?:[a-z]|\d)(?:\.0)?(?:\s*=.*)?", r)]
    return len(rangs) >= 3 and len(rangs) == len(reperes) and rangs == sorted(set(rangs))


def _numero(ligne: list, colonnes: _Colonnes) -> str:
    """Le numéro d'une ligne, dans sa colonne (« 1.2.1 », « 1,2,1 ») ou en tête de sa désignation (« 1.2.1 Sécurité », jamais « 1,5 ml »)."""
    for j, v in enumerate(ligne[:colonnes.designation + 1]):
        if (m := re.match(r"\s*(\d+(?:[.,]\d+)*)" if j < colonnes.designation else r"\s*(\d+(?:\.\d+)*)(?![,\d])", "" if v is None else str(v))):
            return m.group(1).replace(",", ".")
    return ""


def _titre_des_suivantes(ligne: list, suivantes: List[list], colonnes: _Colonnes) -> bool:
    """Les lignes suivantes portent-elles un numéro de la même famille (« 1.2.1 », puis « 1.2.1.1 » ; « AR-3 », puis « AR-3a ») ?

    « Cloison, m² », puis « Plus-value pour plaques hydrofuges, m² » ; « Ascenseur, u », dont la suite décrit la cabine : ceux-là se chiffrent."""
    if not suivantes:
        return False
    ici, repere, apres = _numero(ligne, colonnes), _repere(ligne, colonnes), suivantes[0]
    if ici and _numero(apres, colonnes).startswith(f"{ici}."):
        unites = [norm(t) for t in _mots([v for j, v in enumerate(ligne) if j in colonnes.mesures])]
        chiffrees = [l for l in takewhile(lambda l: _numero(l, colonnes).startswith(f"{ici}."), suivantes)
                     if _a_une_mesure([v for j, v in enumerate(l) if j in colonnes.mesures])]
        if chiffrees and not _a_un_montant(ligne, colonnes) and all(_a_un_montant(l, colonnes) for l in chiffrees):
            return True             # leurs cases de montant calculent, la sienne est vide
        return bool(chiffrees) and all(_UN_ENSEMBLE.match(u) or (_UNE_PIECE.match(u) and len(chiffrees) > 1) for u in unites)
    return (repere[-1:].isdigit() and re.fullmatch(rf"{re.escape(repere)}[-. ]?[a-z]", _repere(apres, colonnes)) is not None
            and _a_une_mesure([v for j, v in enumerate(apres) if j in colonnes.mesures]))       # « 9 », puis « 9.L | Localisation : … » : une note


def _a_un_montant(ligne: list, colonnes: _Colonnes) -> bool:
    return any(j < len(ligne) and ligne[j] not in (None, "") for j in colonnes.montants)


def _repere(ligne: list, colonnes: _Colonnes) -> str:
    """Ce qu'écrit la colonne des numéros, telle quelle : « ar-3a »."""
    return next((str(v).strip().lower() for v in ligne[:colonnes.designation] if v not in (None, "")), "")


def _genre(textes: List[str], a_une_unite: bool) -> Optional[str]:
    """« total ht », « total » (sans dire lequel), « ttc », « tva », « remise » ; None : ce n'est pas une ligne de calcul."""
    for t in textes:
        if _TOTAL.match(t) or (not a_une_unite and _TOTAL_AILLEURS.search(t)):
            return "total ht" if _HT.search(t) else "ttc" if _TTC.search(t) else "tva" if _TVA.search(t) and "hors" not in t.split() else "total"
        if not a_une_unite:
            if _LIGNE_DE_TVA.match(t):
                return "tva"
            if _REMISE.match(t):
                return "remise"
            if _TTC.search(t):
                return "ttc"
    return None


_ADDITIONS = range(5)
_OPTIONS = 6                # parties en option dont un total « PSE comprises » se cherche


class _Sommes:
    """Les montants, additionnés de bloc en bloc : un total affiché est juste s'il est la somme de blocs qui finissent, ou commencent, à sa
    ligne, ou s'il reprend un total déjà affiché (récapitulatif). Cinq additions, parce que rien ne dit ce que l'acheteur compte : les
    lignes sans les options, toutes les lignes, de même avec les titres, et les lignes hors des parties en option, même celles qui disent
    « plus-value » ou « supplémentaires ». Un titre porte aussi un montant : un forfait sans unité
    (« DOE »), ou le total des lignes écrites sous lui."""

    def __init__(self) -> None:
        self._lignes = self._de_base = 0                        # toutes, puis sans les options
        self._seules = self._comprises = self._tout = self._tout_de_base = self._hors_parties = 0.0
        self._bornes: List[Tuple[float, float, float, float, float, int, int]] = [self._ici()]
        self._precedente = ""
        self._totaux: List[_Total] = []
        self._taxes = self._remise = self._libre = self._muet = False
        self._apres_remise: Optional[float] = None
        self.hors_options = self.ajout_avant_tva = False

    def _ici(self) -> Tuple[float, float, float, float, float, int, int]:
        return self._seules, self._comprises, self._tout, self._tout_de_base, self._hors_parties, self._de_base, self._lignes

    def _borner(self) -> None:
        self._bornes.append(self._ici())

    def ligne(self, montant: float, option: bool, en_partie: bool = False) -> None:
        self._lignes += 1
        self._de_base += not option
        self._tout += montant
        self._comprises += montant
        self._seules += 0.0 if option else montant
        self._hors_parties += 0.0 if en_partie else montant
        self._tout_de_base += 0.0 if option else montant
        self._taxes, self._precedente = False, "ligne"

    def titre(self, montant: float, option: bool = False) -> None:
        if self._precedente != "titre" or montant:
            self._borner()
        self._tout += montant
        self._tout_de_base += 0.0 if option else montant
        self._libre = self._libre or bool(montant)
        self._taxes, self._precedente = False, "titre"

    def calcul(self, genre: str, numero: int, affiche: Optional[float], option: bool) -> None:
        if genre == "remise":
            self._remise = True
        elif genre in ("tva", "ttc"):
            if genre == "tva" and not self._taxes and self._totaux:
                au_total = self._bornes[self._totaux[-1].borne]
                self.ajout_avant_tva |= au_total[-1] == self._lignes and self._tout - au_total[2] > 0.01
            self._taxes = True
        elif self._taxes and genre == "total":                  # après la TVA, un « total » est toutes taxes comprises
            pass
        elif affiche is None:
            self._muet = True
        elif self._remise:
            self._apres_remise = affiche
        else:
            if self._bornes[-1] != self._ici():
                self._borner()
            self._totaux.append(_Total(numero, affiche, len(self._bornes) - 1, option))
        self._precedente = genre

    @staticmethod
    def _reprise(t: _Total, deja: List[_Total], marge: float) -> Optional[int]:
        """« Total HT » qui additionne bien les sous-totaux affichés, alors que l'un d'eux est faux : la borne où commence le premier.
        Ce qu'il devrait dire est la somme des lignes depuis là, et non le sous-total le plus proche."""
        somme = 0.0
        for k in range(len(deja) - 1, -1, -1):
            somme += deja[k].montant
            if k < len(deja) - 1 and abs(t.montant - somme) <= marge:
                return deja[k - 1].borne if k else 0
        return None

    @staticmethod
    def _oublie(t: _Total, deja: List[_Total], marge: float) -> Optional[_Total]:
        """Le sous-total que « Total HT » n'additionne pas, quand il additionne tous les autres."""
        siens = [d for d in deja if not d.option]
        manque = sum(d.montant for d in siens) - t.montant
        oublies = [d for d in siens if d.montant and abs(d.montant - manque) <= marge]
        return oublies[0] if len(oublies) == 1 and not t.option else None

    @staticmethod
    def _options_comprises(de_base: Optional[float], deja: List[_Total]) -> List[float]:
        """« Montant des travaux, PSE comprises » : le total de la base, et celui d'une ou de plusieurs des parties en option."""
        if de_base is None:
            return []
        options = list(dict.fromkeys(d.montant for d in deja if d.option and d.montant))[:_OPTIONS]
        return [de_base + sum(choisies) for n in range(1, len(options) + 1) for choisies in combinations(options, n)]

    def verdict(self, lisible: bool, word: bool) -> Tuple[List[str], Optional[float]]:
        """(totaux qui ne sont pas la somme de leurs lignes, total hors taxes du tableau). `lisible` : il y a une colonne de montants, et
        des quantités : sans elles, additionner des prix « au m² » ou « à l'heure » ne donne le total de rien."""
        self._borner()
        marge = max(1.0, 0.01 * self._lignes)                   # les arrondis, ligne à ligne
        faux: List[str] = []
        total: Optional[float] = None
        de_base: Optional[float] = None
        deja: List[_Total] = []
        precedent, un_zero = 0, False                           # la borne du total d'avant ; un chapitre vide a déjà montré son 0
        for t in self._totaux[:_TOTAUX]:
            ici = self._bornes[t.borne]
            avant = [ici[k] - b[k] for b in self._bornes[max(0, t.borne - _TOTAUX):t.borne] + self._bornes[:1] for k in _ADDITIONS]
            apres = [b[k] - ici[k] for b in self._bornes[t.borne + 1:t.borne + 1 + _TOTAUX] if b[-1] > ici[-1] for k in _ADDITIONS]
            debut = self._bornes[precedent if precedent < t.borne or t.option else 0]       # juste après un sous-total, c'est le total de tout
            siennes = ici[1] - debut[1] - (ici[0] - debut[0] if t.option else 0.0)
            precedent = t.borne
            if t.montant:
                justes = any(abs(t.montant - s) <= marge for s in (*avant, *apres, *(d.montant for d in deja), *self._options_comprises(de_base, deja)))
            else:
                justes = un_zero = un_zero or siennes <= marge
            if not justes:                                      # une formule oublie des lignes plus souvent qu'elle n'en compte deux fois
                sommes = [s for k, s in enumerate(avant) if k % len(_ADDITIONS) < 2 and s] or avant
                if t.option and any(d.montant > t.montant for d in deja if not d.option):      # moins que la base : le total des seules options
                    sommes = [s for k in range(0, len(avant), len(_ADDITIONS)) if (s := avant[k + 1] - avant[k])] or sommes
                proche = min(sommes, key=lambda s: (s < t.montant, abs(t.montant - s))) if t.montant else siennes
                if (reprise := self._reprise(t, deja, marge)) is not None:
                    proche = ici[1] - self._bornes[reprise][1]
                oublie = None if word or reprise is not None else self._oublie(t, deja, marge)
                faux.append(f"{'Le' if word else f'Ligne {t.numero} : le'} total affiché ({_euros(t.montant)}) " + (
                    f"n'additionne pas celui de la ligne {oublie.numero} ({_euros(oublie.montant)})" if oublie else f"n'est pas la somme de ses lignes ({_euros(proche)})"))
            deja.append(t)
            if t.montant and ici[-1] == self._lignes and any(abs(t.montant - ici[k]) <= marge for k in _ADDITIONS):
                total = t.montant                               # il additionne tout le tableau, ou tout sauf ses options
                self.hors_options = min(abs(t.montant - ici[1]), abs(t.montant - ici[2])) > marge
            elif not t.option and t.montant and ici[5] == self._de_base and min(abs(t.montant - ici[0]), abs(t.montant - ici[3])) <= marge:
                de_base = t.montant                             # il additionne tout, sauf les options écrites après lui
        if total is None and de_base is not None:
            total, self.hors_options = de_base, True
        if self._remise:
            total = self._apres_remise
        elif lisible and not (self._totaux or self._muet or self._libre) and self._tout:
            total = self._tout
        return faux, None if total is None or self.ajout_avant_tva else round(total, 2)


# ─── Le rapport ───────────────────────────────────────────────────────────────────

def _euros(n: float) -> str:
    return f"{n:,.2f}".replace(",", "\u00a0").replace(".", ",") + "\u00a0€"


def _pluriel(n: int, un: str, plusieurs: str) -> str:
    return f"{n} {un if n == 1 else plusieurs}"


def _plages(numeros: List[int]) -> str:
    """« 2 à 4, 7, 9 et 10 »."""
    suites: List[List[int]] = []
    for n in numeros:
        if suites and n == suites[-1][-1] + 1:
            suites[-1].append(n)
        else:
            suites.append([n])
    dites = [d for s in suites for d in ([f"{s[0]} à {s[-1]}"] if len(s) > 2 else map(str, s))]
    if len(dites) > _PLAGES:
        return ", ".join(dites[:_PLAGES]) + "…"
    return enumerer(dites)


def _remarque(sujet: str, lignes: List[Tuple[int, str]], word: bool, ou: str = "du tableur") -> str:
    """Trois lignes se nomment ; au-delà, leurs numéros, pour les retrouver dans le tableur. Dans un Word, toujours leur désignation."""
    if word:
        noms = [f"« {libelle} »" for _, libelle in lignes[:_NOMMEES_WORD] if libelle]
        reste = len(lignes) - len(noms)
        return sujet + (f" : {', '.join(noms)}" if noms else "") + (f" et {_pluriel(reste, 'autre', 'autres')}" if noms and reste else "")
    if len(lignes) <= _NOMMEES:
        return f"{sujet} : " + ", ".join(f"ligne {n}" + (f" ({libelle})" if libelle else "") for n, libelle in lignes)
    return f"{sujet} : lignes {_plages([n for n, _ in lignes])} {ou}"


def _remarques(o: _Onglet) -> List[str]:
    dites = [_remarque(_pluriel(len(lignes), un, plusieurs), lignes, o.word) for lignes, un, plusieurs in (
        (o.sans_prix, "ligne sans prix", "lignes sans prix"),
        (o.a_zero, "ligne à 0 €", "lignes à 0 €"),
        (o.sans_montant, "ligne avec un prix unitaire et sans montant", "lignes avec un prix unitaire et sans montant"),
        (o.en_erreur, "cellule en erreur de calcul", "cellules en erreur de calcul"),
        (o.total_vide, "total à remplir", "totaux à remplir"),
        (o.a_renseigner, "marque ou référence à remplir", "marques ou références à remplir")) if lignes]
    vides = [f"« {titre} »" for titre, remplie in o.a_l_entreprise.items() if not remplie]
    return dites + ([f"{_pluriel(len(vides), 'colonne', 'colonnes')} à remplir par l'entreprise : {', '.join(vides)}"] if vides else []) + o.totaux_faux


def _sa_trame(o: _Onglet, trame: List[_Onglet]) -> Tuple[Optional[int], _Onglet]:
    """La feuille de l'acheteur que cet onglet remplit ; son rang est None quand aucune ne lui ressemble."""
    meme = [t for t in trame if norm(t.nom) == norm(o.nom)] or trame
    k = trame_des_prix.la_plus_proche(o.rangees, [t.rangees for t in meme])
    return k, meme[k or 0]


def _sans_les_oublis_de_l_acheteur(remplis: List[_Onglet], trame: List[_Onglet]) -> None:
    """« Soffites » a une unité dans une tranche et n'en a pas dans une autre : l'acheteur n'y attend pas de prix, l'entreprise n'a rien oublié."""
    for o in remplis if trame else []:
        sienne = _sa_trame(o, trame)[1].rangees
        avec_unite = {r.cle for r in sienne if r.a_chiffrer}
        nues = {(r.numero_de_prix, r.cle) for r in sienne if r.muette and r.cle in avec_unite}
        vues = {r.numero for r in o.rangees if r.muette and (r.numero_de_prix, r.cle) in nues}
        o.lignes -= sum(numero in vues for numero, _ in o.sans_prix)
        o.sans_prix = [citee for citee in o.sans_prix if citee[0] not in vues]


def _face_a_la_trame(remplis: List[_Onglet], trame: List[_Onglet]) -> Tuple[Dict[str, List[str]], List[str]]:
    """Par onglet rempli, ce qui n'est plus le tableau de l'acheteur : (à relire, à savoir)."""
    a_relire: Dict[str, List[str]] = {}
    a_savoir: List[str] = []
    for o in remplis if trame else []:
        k, sienne = _sa_trame(o, trame)
        ecarts = trame_des_prix.comparer(o.rangees, sienne.rangees)
        if k is None and len(remplis) > 1:              # une feuille de l'entreprise, à côté de celle de l'acheteur
            continue
        if ecarts.un_autre_tableau:
            combien = f"ne reprend aucune des {ecarts.attendues} lignes" if not ecarts.reprises else f"reprend {ecarts.reprises} des {ecarts.attendues} lignes"
            a_relire[o.nom] = [f"Ce tableau {combien} de celui de l'acheteur : vérifiez que c'est bien le sien, dans sa dernière version, que vous avez rempli"]
            continue
        a_relire[o.nom] = [_remarque(_pluriel(len(lignes), un, plusieurs), lignes, o.word, ou) for lignes, un, plusieurs, ou in (
            (ecarts.retirees, "ligne du fichier de l'acheteur ne se retrouve pas dans ce tableau",
             "lignes du fichier de l'acheteur ne se retrouvent pas dans ce tableau", "de son fichier"),
            (ecarts.quantites, "quantité différente de celle de l'acheteur", "quantités différentes de celles de l'acheteur", "du tableur"),
            (ecarts.libelles, "libellé différent de celui de l'acheteur", "libellés différents de ceux de l'acheteur", "du tableur")) if lignes]
        if ecarts.ajoutees:
            a_savoir.append(_remarque(_pluriel(len(ecarts.ajoutees), "ligne ajoutée à celles de l'acheteur", "lignes ajoutées à celles de l'acheteur"),
                                      ecarts.ajoutees, o.word))
    return a_relire, a_savoir


def _assembler(releves: List[_Onglet], sans_valeur: int, trame: List[_Onglet], additions: Optional[Dict[str, List[str]]] = None) -> dict:
    """Un classeur ou un bordereau de tous les lots n'est rempli que dans les onglets, ou les parties, de l'entreprise : les autres ne
    comptent pas, et le rapport le dit."""
    remplis = [o for o in releves if o.prix or o.forfaits]
    comptes = remplis or releves
    _sans_les_oublis_de_l_acheteur(remplis, trame)
    additions = additions or {}
    lignes = sum(o.lignes for o in comptes)
    alertes: List[str] = []
    notes: List[str] = []
    if sans_valeur:             # jamais recalculé : ses montants et ses totaux ne se lisent pas
        alertes.append(avertissement_formules(sans_valeur))
        for o in comptes:
            o.sans_montant, o.totaux_faux, o.total_vide, o.total = [], [], [], None
    if releves and not remplis:
        alertes.append("Aucun prix dans ce tableau : ce fichier est peut-être la trame de l'acheteur, pas votre version remplie")
    else:
        touches, ajouts = _face_a_la_trame(remplis, trame)
        alertes += [f"{'' if o.word else 'Onglet '}« {o.nom or 'Autres tableaux'} » : {r}" if len(comptes) > 1 else r
                    for o in comptes for r in _remarques(o) + additions.get(o.nom, []) + touches.get(o.nom, [])]
        notes += ajouts
        if any(additions.get(o.nom) for o in comptes):
            notes.append("Les formules du tableau sont le plus souvent celles de l'acheteur : signalez-le-lui avant la remise, ou corrigez-les si "
                         "son règlement le permet")
        elif any(o.totaux_faux and not o.word for o in comptes):
            notes.append("Un total qui ne tombe pas juste vient souvent d'une formule de la trame, qui oublie une ligne : vérifiez les cellules qu'elle additionne")
        if any(o.hors_options and o.total is not None for o in comptes):
            notes.append("Le total lu est celui de la base, sans les options ni les prestations supplémentaires")
        for o in (o for o in remplis if o.sans_quantites):
            o.total = None
            notes.append("Presque toutes les quantités de ce tableau sont à zéro : Synorix vérifie que chaque prix unitaire est écrit, et n'en retient pas le total")
        if any(o.ajout_avant_tva for o in comptes):
            notes.append("Un montant s'ajoute au total hors taxes avant la TVA (un compte prorata, par exemple) : Synorix ne retient pas de total pour ce "
                         "tableau, et ne le compare pas à celui de l'acte d'engagement")
        if not lignes:
            notes.append("Synorix ne reconnaît pas les lignes à chiffrer de ce tableau (une unité ou une quantité, et un prix) : la forme n'est pas vérifiée")
    if multiplie := next((o.multiplie for o in comptes if o.multiplie), ""):
        notes.append(f"« {multiplie} » est un total compté plusieurs fois : Synorix n'additionne pas ce tableau, ses totaux ne sont pas vérifiés")
    non_remplis = [o for o in releves if remplis and o.lignes and o not in remplis]
    vides = [f"« {o.nom or 'Autres tableaux'} »" for o in non_remplis]
    if vides:
        mots = ("Partie sans aucun prix, non comptée", "Parties sans aucun prix, non comptées") if non_remplis[0].word else (
            "Onglet sans aucun prix, non compté", "Onglets sans aucun prix, non comptés")
        notes.append(mots[len(vides) > 1]
                     + " : " + ", ".join(vides[:_NOMMEES]) + ("…" if len(vides) > _NOMMEES else ""))
    additionnes = [o for o in remplis if o.a_un_total or o.total is not None]
    totaux = [o.total for o in [o for o in additionnes if not _BORDEREAU.search(norm(o.nom))] or additionnes]
    return _rapport(alertes[:_REMARQUES], notes, total_ht=round(sum(totaux), 2) if totaux and None not in totaux else None,
                    lignes=lignes, vides=sum(len(o.sans_prix) + len(o.a_zero) for o in comptes))


def _rapport(alertes: Sequence[str] = (), notes: Sequence[str] = (), *, total_ht: Optional[float] = None, lignes: int = 0, vides: int = 0) -> dict:
    return {"valid": not alertes, "warnings": list(alertes), "notes": list(notes), "total_ht": total_ht,
            "nb_lignes": lignes, "nb_lignes_remplies": lignes - vides, "nb_lignes_vides": vides}
