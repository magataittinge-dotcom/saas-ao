"""Les pièces que le règlement annonce dans le dossier de consultation, et que le dépôt n'a pas.

Un acheteur range parfois une pièce ailleurs sur son profil, ou l'oublie : l'entreprise s'en aperçoit au moment de chiffrer, quand la date
des questions est passée. Le règlement donne la liste (« Contenu du dossier de consultation ») : sans IA, chaque pièce connue de cette
liste est cherchée parmi les fichiers déposés, à son type, à son nom, puis en tête de ses pages (un seul PDF en réunit parfois plusieurs).

Dans le doute, rien : une pièce prise pour une autre ne se signale pas, une annexe sans nom non plus, ni ce que l'acheteur remettra plus
tard (« sous réserve », « à l'attributaire »). Module pur : ni base, ni fichier, ni modèle."""
import re
from collections.abc import Collection, Iterable
from itertools import islice
from typing import NamedTuple, Optional

from models.project import TYPE_ADDITIF, TYPE_AE, TYPE_CADRE, TYPE_DPGF, TYPES_GRILLES_DE_PRIX, types_portant
from services.accords import enumerer
from services.document_tagger import PIECES_D_UN_LOT
from services.listes_texte import CLASSE_PUCES, Texte, fond, ligne_de_sommaire, titre_d_article
from services.texte_libre import abreger
from services.titre_de_piece import PAGE, page_du_rang
from services.type_de_piece import en_mots
from services.version_de_piece import recentes_d_abord


class Piece(NamedTuple):
    nom: str                    # comme il se dit dans une phrase
    annonce: str                # en tête d'un élément de la liste
    types: tuple[str, ...]      # les types de fichier qui la portent
    trace: str                  # dans le nom d'un fichier, ou en tête de l'une de ses pages
    en_page: str = ""           # en tête d'une page, quand ses mots y ont d'autres emplois (« dans le cadre de »)


_PIECES = {
    "ccap": Piece("le cahier des clauses administratives (CCAP)", r"cahier d\w+ clauses (?:administratives|particulieres)|ccap|ccp\b",
                  types_portant("ccap"), r"clauses administratives|ccap|ccp"),
    "cctp": Piece("le cahier des clauses techniques (CCTP)", r"cahiers? d\w+ clauses techniques|cctp",
                  types_portant("cctp"), r"clauses techniques|cctp|cct|descriptif"),
    "ae": Piece("l’acte d’engagement (AE)", r"(?:cadre d[e'] ?)?(?:l')?acte d'engagement|ae\b|attri ?1", (TYPE_AE,), r"acte d engagement|ae|attri ?1"),
    "prix": Piece("le tableau des prix à remplir (DPGF, BPU ou DQE)",
                  r"(?:cadre d[eu] ?)?(?:la )?decomposition d[ue]s? prix|c?dpgf|bordereau d(?:es?|u) prix|bpu|detail (?:quantitatif|estimatif)|dqe",
                  (TYPE_DPGF, *TYPES_GRILLES_DE_PRIX), r"decomposition|c?dpgf|bordereau|bpu|detail (?:quantitatif|estimatif)|dqe|quantitatif|metres?"),
    "cadre": Piece("le cadre de mémoire technique", r"cadre (?:d[eu] )?(?:reponse|memoire)|(?:trame|modele) d[eu] memoire", (TYPE_CADRE,),
                   r"cadre|trame|memoire", r"(?:cadre|trame|modele) (?:d \w+ |d\w+ )?(?:reponse|memoire)|memoire (?:technique|justificatif|methodologique)"),
    "planning": Piece("le planning prévisionnel", r"planning|calendrier", ("planning",), r"planning|calendrier|phasage"),
    "plans": Piece("les plans", r"(?:dossier d[eu] )?plans?\b(?! (?:general|particulier|de prevention|de retrait|d'assurance|de recolement))", ("plan",),
                   r"plans?|profils?|coupes?|facades?"),
    "pgc": Piece("le plan général de coordination (PGC)", r"plan general (?:simplifie )?de coordination|pgc", ("pgc_sps",),
                 r"plan general (?:simplifie )?de coordination|pgc|pgcsps"),
    "amiante": Piece("le diagnostic amiante", r"(?:diagnostic|reperage|rapport|dossier|recherche|constat)s? [^,;]{0,40}amiante|amiante\b|dta\b|daat\b|raat\b", (),
                     r"amiante|dta|daat|raat"),
    "plomb": Piece("le diagnostic plomb", r"(?:diagnostic|reperage|rapport|recherche|constat)s? [^,;]{0,40}plomb|plomb\b|crep\b", (), r"plomb|crep"),
    "sol": Piece("l’étude de sol", r"(?:etude|rapport|mission|diagnostic|reconnaissance)s? [^,;]{0,30}(?:geotechnique|sols?\b)", (), r"geotech\w*|sols?|g[1-5]\w*"),
    "rict": Piece("le rapport initial du contrôleur technique (RICT)", r"rapport initial (?:de|du) control|(?:controle technique ?[:(–-]? ?)?rict\b", (), r"rict|control\w+ technique"),
    "declaration": Piece("le modèle de déclaration ou d’attestation de candidature",
                         r"(?:modele d[e'] ?|cadre d[e'] ?)?(?:l')?(?:attestation|declaration) (?:et declaration )?(?:de )?(?:candidature|sur l'honneur)", (),
                         r"honneur|candidature|attestation|declaration"),
}
# « CCTP08-SOLS.pdf » est le cahier des revêtements de sols : du nom d'une pièce d'un lot, seuls ces mots disent l'étude de sol
_TRACES_AU_LOT = {"sol": re.compile(r" (?:geotech\w*|g[1-5]\w*) ")}
# L'article défini, un numéro, une puce, « Pièce n° 3 : » devant le nom de la pièce
_DEVANT = rf"[\s{CLASSE_PUCES}]*(?:(?:piece|document|annexe)? ?(?:n ?° ?)?\d{{1,2}}(?:\.\d{{1,2}}){{0,2}} ?[.):–-]?\s+|[a-z][.)]\s+)?(?:(?:le|la|les|un|une|des) |l')?(?:present\w? )?"
_ANNONCES = {code: re.compile(rf"{_DEVANT}(?:{piece.annonce})") for code, piece in _PIECES.items()}
_TRACES = {code: re.compile(rf" (?:{piece.trace}) ") for code, piece in _PIECES.items()}
_EN_PAGE = {code: re.compile(rf" (?:{piece.en_page or piece.trace}) ") for code, piece in _PIECES.items()}

# Ce qui ouvre la liste : son titre, ou la phrase qui l'annonce
_DOSSIER = r"(?:dossier\s+(?:de\s+)?(?:la\s+)?(?:presente\s+)?consultation(?:\s+des\s+(?:entreprises|operateurs\s+economiques))?|d\.?c\.?e\.?)"
_LISTE = re.compile(
    rf"\b(?:contenu|composition|constitution)\s+du\s+{_DOSSIER}"
    rf"|\b{_DOSSIER}(?:\s*\([^)\n]{{1,20}}\))?(?:\s+[^\s.;:]+){{0,8}}?\s+(?:compren\w+|comport\w+|contien\w+|(?:est\s+)?(?:compos|constitu)\w+)\b")
# La liste est finie : ce que l'entreprise doit remettre, ou le retrait et la modification du dossier
_FIN = re.compile(
    r"\ba\s+(?:produire|remettre|fournir|joindre)\b|presentation\s+des\s+(?:candidatures|offres|propositions)"
    r"|(?:contenu|constitution|composition)\s+d(?:e\s+l'|es?\s+|u\s+)(?:dossier\s+d(?:e\s+|'))?(?:offre|pli|enveloppe|candidature)"
    rf"|modifications?\s+(?:de\s+detail\s+)?(?:du|au)\s+dossier|\b(?:il|{_DOSSIER})\s+(?:est|sera)\s+(?:remis|telecharge|disponible|mis\s+a\s+disposition)")
# Annoncée pour plus tard, ou pas pour cette consultation
_PAS_ENCORE = re.compile(r"sous reserve|le cas echeant|eventuel|s'il y a lieu|sans objet|neant|non applicable|attributaire|titulaire|sera (?:remis|transmis|communiqu)"
                         r"|seront (?:remis|transmis|communiqu)|ajoutee?s? (?:au dossier|des )|des (?:son|leur|sa) (?:etablissement|reception|obtention)|ulterieurement|consultable|sur (?:simple )?demande|apres (?:la )?(?:notification|attribution)")
_PUCE = re.compile(rf"\s*(?:[{CLASSE_PUCES}]|\d{{1,2}}[\s.)-]|[A-Z]|$)")      # l'élément d'après
_LIGNES = 60
_DEBUTS = 50
_ELEMENTS = re.compile(r"[;,]|\bet\b")
MIN_ANNONCEES = 3               # une liste ; en dessous, une phrase qui cite deux pièces
_TETE_DE_PAGE = 300
_CLAUSES = {TYPE_AE, TYPE_ADDITIF, *types_portant("rc", "ccap", "cctp")}


class Annonce(NamedTuple):
    code: str
    nom: str
    extrait: str                # la ligne du règlement


def _jusqu_au_bout(ligne: str, suivantes: list) -> str:
    """« Le plan général de coordination, ajouté au » / « dossier dès son établissement ; » : l'élément se finit à la ligne."""
    for suite in suivantes:
        if ligne.rstrip()[-1:] in tuple(".;:") or _PUCE.match(suite.brut) or any(motif.match(suite.plie) for motif in _ANNONCES.values()):
            break
        ligne = f"{ligne.rstrip()} {suite.plie.strip()}"
    return ligne


def _du_reglement(texte: str) -> tuple[int, dict[str, str]]:
    """La liste du règlement qui annonce le plus de pièces : (où elle commence, {pièce : sa ligne})."""
    t = Texte(texte)
    meilleure: tuple[int, dict[str, str]] = (0, {})
    for m in islice(_LISTE.finditer(t.plie), _DEBUTS):
        if ligne_de_sommaire(next(iter(t.lignes(t.plie.rfind("\n", 0, m.start()) + 1, 1)))):
            continue
        trouvees: dict[str, str] = {}
        lignes = list(t.lignes(m.end(), _LIGNES))
        for i, ligne in enumerate(lignes):
            if i and (titre_d_article(ligne) or _FIN.search(ligne.plie)):
                break
            for element in _ELEMENTS.split(ligne.plie.partition(" : ")[2] or ligne.plie if i == 0 else ligne.plie):
                code = next((code for code, motif in _ANNONCES.items() if motif.match(element)), None)
                if code and code not in trouvees:
                    dite = _jusqu_au_bout(ligne.plie, lignes[i + 1:i + 3])
                    trouvees[code] = "" if _PAS_ENCORE.search(dite) else abreger(" ".join(ligne.brut.split()), 200)
        if len(trouvees) > len(meilleure[1]):
            meilleure = m.start(), trouvees
    return meilleure


def _porte(piece, codes: set[str], liste: int) -> set[str]:
    """Les pièces cherchées que ce fichier contient : à son nom, sinon en tête de ses pages. Des clauses citent les autres pièces au fil
    du texte : une ligne doit alors commencer par le nom de la pièce. `liste` : où commence celle du règlement, -1 pour un autre fichier."""
    traces = {**_TRACES, **_TRACES_AU_LOT} if piece.type in PIECES_D_UN_LOT else _TRACES
    trouvees = {code for code in codes if traces[code].search(en_mots(piece.file_name))}
    debut = 0
    for page in piece.extracted_text.split(PAGE):
        fin = debut + len(page) + len(PAGE)
        if not debut <= liste < fin:
            tete = page[:_TETE_DE_PAGE]
            lignes = fond(tete).split("\n") if piece.type in _CLAUSES else ()
            mots = "" if lignes else en_mots(tete)
            trouvees |= {code for code in codes - trouvees
                         if (any(_ANNONCES[code].match(ligne) for ligne in lignes) if lignes else _EN_PAGE[code].search(mots))}
        debut = fin
    return trouvees


class Absentes(NamedTuple):
    document: str               # le règlement qui les annonce
    page: Optional[int]
    pieces: list[Annonce]


def absentes(pieces: Collection) -> Optional[Absentes]:
    """Les pièces que le règlement annonce et que le dépôt n'a pas. Rien tant qu'un fichier reste à lire."""
    if any(p.extracted_text is None for p in pieces):
        return None
    for reglement in recentes_d_abord(p for p in pieces if p.type in types_portant("rc")):
        debut, annoncees = _du_reglement(reglement.extracted_text)
        if len(annoncees) < MIN_ANNONCEES:
            continue
        types = {p.type for p in pieces}
        a_chercher = {code for code, extrait in annoncees.items() if extrait and types.isdisjoint(_PIECES[code].types)}
        if a_chercher:
            for p in pieces:
                a_chercher -= _porte(p, a_chercher, debut if p is reglement else -1)
        trouvees = [Annonce(code, _PIECES[code].nom, extrait) for code, extrait in annoncees.items() if code in a_chercher]
        return Absentes(reglement.file_name, page_du_rang(reglement.file_name, reglement.extracted_text, debut), trouvees) if trouvees else None
    return None


_LES_DEMANDE = re.compile(r" (?:transm\w+|communiqu\w+|fourni\w*|joindre|mettre a disposition|mis(?:es?)? a disposition|telecharg\w+|publier|publies?) ")


def a_demander(a: Absentes, questions: Iterable[str]) -> Optional[Absentes]:
    """Ces pièces, sans celles qu'une question de l'analyse demande déjà à l'acheteur ; « préciser le phasage » n'en demande aucune."""
    demandes = [mots for mots in map(en_mots, questions) if _LES_DEMANDE.search(mots)]
    restent = [p for p in a.pieces if not any(_TRACES[p.code].search(mots) for mots in demandes)]
    return a._replace(pieces=restent) if restent else None


_FEMININES = {"sol"}


def question(a: Absentes) -> dict:
    """Celle à poser à l'acheteur, au format des « Points à éclaircir » (services/points_eclaircir.py)."""
    la = "les" if len(a.pieces) > 1 or a.pieces[0].nom.startswith("les ") else "la" if a.pieces[0].code in _FEMININES else "le"
    return {
        "question": f"Le règlement annonce, parmi les pièces du dossier de consultation, {enumerer([p.nom for p in a.pieces])}, que nous ne trouvons pas "
                    f"dans les fichiers à télécharger : pourriez-vous nous {la} transmettre, ou nous indiquer où {la} télécharger ?",
        "pourquoi": f"Synorix ne {la} reconnaît pas parmi vos fichiers. Regardez d'abord sur le profil d'acheteur.",
        "source_document": a.document, "source_page": a.page, "extrait": a.pieces[0].extrait,
    }
