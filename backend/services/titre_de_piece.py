"""Le type d'une pièce, lu dans son texte quand son nom ne le dit pas : « Lot 3 Façades.pdf », « Document1.pdf ».

Deux signes le disent : un titre, seul en tête de page (« CAHIER DES CLAUSES / TECHNIQUES PARTICULIÈRES », « CCTP - Lot n°3 »), et la ligne
qui revient au bord des pages (« CCAP - Réhabilitation de l'école - Page 3 sur 20 »). Une phrase, un sommaire, la liste des pièces du
marché n'en sont pas. À défaut, les titres de ses articles. Dans le doute, rien : le dossier porte aussi les papiers de l'entreprise, et
prise à tort pour des clauses, une pièce serait lue par l'analyse ; restée « Autre », elle est demandée au client."""
import re
from collections import Counter
from collections.abc import Iterator
from typing import NamedTuple, Optional

from models.project import PIECES_REUNIES, TYPE_ADDITIF, TYPE_AE, TYPE_CCP, TYPE_DPGF, TYPES_GRILLES_DE_PRIX
from services import additifs
from services.cahiers_acheteur import se_dit_acte
from services.dpgf_ouvrages import est_tableur, est_un_tableau_de_prix, porte_des_prix
from services.sans_accents import sans_accents
from services.type_de_piece import (
    CAHIER_DES_CHARGES, D_INFORMATION, cite_une_annexe, clauses_citees, d_apres_le_nom, de_l_existant, en_mots, est_un_word, reunion, texte_public,
    un_releve,
)

PAGE = "\n\n\n"            # entre deux pages d'un PDF (`document_processor`) ; un Word n'en a pas
_TETE_DE_GARDE = 40         # lignes : la première page porte l'acheteur, l'objet, puis le titre
_TETE_DE_PAGE = 12
PAGES_DE_GARDE = 5          # une couverture en image, un sommaire : le premier titre vient ensuite
_LIGNE_MAX = 200
_TITRE_MAX = 150
_LIGNES_D_UN_WORD = 20_000

# ─── Les titres ───────────────────────────────────────────────────────────────

# En toutes lettres : ils se reconnaissent sur toute page
_ENTIERS = (
    ("rc", r"reglement (?:particulier )?(?:de |d )?(?:la |l )?(?:consultation|appel d offres?|concours|mise en concurrence)"),
    (TYPE_CCP, r"cahier des clauses (?:particulieres|administratives et (?:des clauses )?techniques|techniques et administratives)"),
    ("ccap", r"(?:cahier des )?clauses administratives(?: particulieres| speciales)?(?! generales)"),
    ("cctp", r"(?:cahier des )?(?:clauses|prescriptions|specifications) techniques particulieres|cahier des (?:clauses|prescriptions|specifications) techniques(?! generales)"),
    (TYPE_AE, r"acte d engagement\d?"),
)
# En première page seulement, ou au bord des pages
_SIGLES = (("rc", r"lettre (?:de )?consultation"), (TYPE_CCP, rf"ccp|ccatp|{CAHIER_DES_CHARGES}"), ("ccap", r"ccap"),
           ("cctp", r"cctp|cctc|cct|cahier des charges techniques|devis descriptif|descriptif (?:technique|des (?:travaux|ouvrages))"
                    r"|notice (?:descriptive|technique) (?:des |du )(?:travaux|ouvrages|lots?)"), (TYPE_AE, r"attri ?1|ae valant"))
# « autre » : une pièce qu'aucun type ne nomme, et qui parle des autres
_AUTRES = (
    ("avis", r"(?:avis de?|aapc)(?!.* valant )"),
    ("dc4_template", r"dc ?4|declaration de sous traitance"),
    ("information", r"(?:bordereau|liste|nomenclature|sommaire) (?:des |du |de )(?:pieces|documents|plans|lots|dossier)(?! (?:a|pour|justificatives|exigees|demandees) )"),
    ("autre", r"rapport (?:d analyse|de presentation)|proces verbal"
              r"|(?:bordereau|liste|nomenclature|sommaire) (?:des |du |de )(?!prix |questions )\w+"
              # L'entreprise, ses fournisseurs
              r"|devis(?! (?:descriptif|quantitatif|estimatif))|facture|contrat de sous traitance|conditions generales|avis technique"
              r"|document technique d application|compte rendu|notes? de (?:lecture|visite)"),
    ("dc1_template", r"dc ?1|lettre de candidature"),
    ("dc2_template", r"dc ?2|declaration du candidat"),
    (TYPE_DPGF, r"(?:cadre de )?(?:(?:la )?decomposition d[ue]s? prix(?: global)?(?: et)?(?: forfaitaire)?|c?dpgf)"),
    ("bpu_template", r"bordereau des? prix(?: unitaires?)?|bpu"),
    ("dqe_template", r"(?:detail|devis) (?:quantitatif|estimatif)(?: et)?(?: (?:quantitatif|estimatif))?|dqe"),
    ("cadre_reponse", r"cadre (?:d[eu] )?(?:reponse|memoire)(?: technique)?|(?:trame|modele) d[eu] memoire"),
    ("attestation_visite_template", r"(?:attestation|certificat|fiche|bon) de visite"),
    ("pgc_sps", r"plan general (?:simplifie )?de coordination"),
    ("diagnostic", r"rapport initial de controle technique|rapport de reperage des materiaux et produits contenant de l amiante"
                   r"|rapport (?:\w+ ){0,3}(?:amiante|plomb|geotechnique|diagnostic|reperage)"
                   r"|(?:etude|mission) geotechnique|etude de sols?|diagnostic|constat de risque d exposition au plomb"),
    ("notice", r"notice (?:de |d )?(?:securite|accessibilite|acoustique|thermique|architecturale|paysagere|environnementale|hydraulique)"),
)
# Devant un titre, sur sa ligne : « Pièce n°2 : CCAP », « Marché public de travaux - CCAP », « Lot 3 - Façades - CCTP »
_DEVANT = (r"^ (?:(?:[^§]{0,100}§ ){0,2}|(?:piece|document|volume)(?: \w+)? (?:n )?\d{1,2} |dce |mapa |marches? (?:publics? )?(?:de )?(?:travaux )?"
           r"|(?:avis|aapc) (?:\w+ ){0,8}valant )")
_CLAUSES = tuple((type_, rang, re.compile(rf"{_DEVANT}(?:{motif}) ")) for rang, familles in ((1, _ENTIERS), (0, _SIGLES)) for type_, motif in familles)
_AUTRES_TITRES = tuple((type_, 0, re.compile(rf"{_DEVANT}(?:{motif}) ")) for type_, motif in _AUTRES)
_MEMOIRE = ("cadre_reponse", 0, re.compile(rf"{_DEVANT}memoire (?:technique|justificatif) "))       # en PDF, ce serait celui d'une entreprise
# Ce qui peut suivre un titre sans en faire une phrase
_SUITE = re.compile(
    r" (?:(?:particulieres?|communes?|simplifiees?|global|forfaitaire|unitaires?|quantitatif|estimatif|technique|et|rc|ae|ccap|cctp|ccp|cct|ccatp|dpgf"
    r"|bpu|dqe|pgc|sps) )*(?:(?:§|valant|relati\w+|commun\w*|(?:du )?lots?|n|(?:du )?marche|(?:de |des )?travaux|des entreprises|ses annexes|version|indice"
    r"|tranche|phase) .*)?")
_SEPARE = re.compile(r"\s+[-–—|]+\s+|[(/|]")
_PONCTUEE = re.compile(r"(?:[;,:]|%\)?|(?<![A-Z.])\.)\s*$|\.{4}|…")          # « Mémoire technique : 40 % » est un critère
_DEVANT_UN_TITRE = frozenset("(«\"“'[_|=")      # tout autre signe ouvre l'élément d'une liste
# Des pièces que l'on nomme ensemble ; d'autres titres qui se suivent font une liste.
_ENSEMBLE = ({TYPE_CCP, *PIECES_REUNIES[TYPE_CCP]}, TYPES_GRILLES_DE_PRIX)


class _Titre(NamedTuple):
    ligne: int
    pieces: tuple[str, ...]
    rang: int               # 0 : un sigle ; 1 : en toutes lettres ; 2 : en toutes lettres et en capitales



def page_du_rang(nom: str, texte: str, rang: int) -> Optional[int]:
    """La page de ce rang du texte ; None pour un Word, dont le texte ne dit pas ses pages."""
    return texte.count(PAGE, 0, rang) + 1 if nom.lower().endswith(".pdf") else None

def _en_titre(ligne: str) -> str:
    """« C.C.A.P. – Marché de travaux » → « ccap § marche de travaux »"""
    return " § ".join(en_mots(partie).strip() for partie in _SEPARE.split(ligne) if partie.strip(" )_=-"))


def _titre(lignes: list[str], mots: list[str], i: int, familles) -> Optional[_Titre]:
    """Le titre qui commence à cette ligne, et tient sur trois au plus."""
    if len(lignes[i]) > _TITRE_MAX or not (lignes[i][0].isalnum() or lignes[i][0] in _DEVANT_UN_TITRE):
        return None
    ensemble = f" {' '.join(mots[i:i + 3])} "
    type_, rang, trouve = next(((type_, rang, trouve) for type_, rang, motif in familles if (trouve := motif.match(ensemble))), ("", 0, None))
    if trouve is None:
        return None
    derniere, longueur = i, len(mots[i]) + 2
    while longueur < trouve.end():
        derniere += 1
        longueur += len(mots[derniere]) + 1
    capitales, reste = all(ligne.upper() == ligne for ligne in lignes[i:derniere + 1]), ensemble[trouve.end() - 1:longueur]
    clause = familles is _CLAUSES
    if _PONCTUEE.search(lignes[derniere]) or not (capitales or _SUITE.fullmatch(reste) or (not clause and len(reste.split()) <= 8)):
        return None
    if not clause:
        return _Titre(i, (type_,), 0)
    if any(cite_une_annexe(f" {m} ") for m in mots[max(0, i - 3):derniere + 4]):
        return None                             # « Annexe n°1 au / règlement de la consultation »
    citees = [piece for piece in clauses_citees(ensemble[:longueur].replace(" § ", " ")) if piece != type_]
    return _Titre(i, (type_, *citees), rang + 1 if rang and capitales else rang)


def _titres(lignes: list[str], familles) -> Iterator[_Titre]:
    """Les titres de ces lignes, sans ceux qui se suivent de près sous des types différents : c'est une liste de pièces."""
    mots = [_en_titre(ligne) for ligne in lignes]
    vus = {i: titre for i in range(len(lignes)) if (titre := _titre(lignes, mots, i, familles))}
    for i, titre in vus.items():
        voisins = {piece for j in range(i - 5, i + 6) if j in vus for piece in vus[j].pieces}
        if voisins <= set(titre.pieces) or any(voisins <= pieces for pieces in _ENSEMBLE):
            yield titre


def _annonce(garde: list[str], word: bool) -> str:
    """Ce que cette première page dit être, avant tout titre de clauses : un additif, un DC1, « autre » pour un avis ; "" : rien."""
    clause = next((titre.ligne for titre in _titres(garde, _CLAUSES)), len(garde))
    familles = (*_AUTRES_TITRES, _MEMOIRE) if word else _AUTRES_TITRES
    autre = next((titre for titre in _titres(garde, familles) if titre.ligne <= clause), _Titre(clause, ("",), 0))
    # Un additif s'y dit avec les mots d'un nom de fichier : « Réponses aux questions des candidats ». « 8 - Renseignements complémentaires »
    # est l'article d'un règlement.
    if any(len(ligne) <= 90 and ligne[0].isalnum() and not (_PONCTUEE.search(ligne) or _ARTICLE.match(ligne)) and additifs.en_est_un(ligne)
           for ligne in garde[:min(autre.ligne + 1, 15)]):
        return TYPE_ADDITIF
    return autre.pieces[0]


# ─── Les lignes qui reviennent au bord des pages ──────────────────────────────

_AU_BORD = tuple((type_, re.compile(f" (?:{motif}) ")) for type_, motif in (*_ENTIERS, *_SIGLES))
# « RC » seul est aussi un rez-de-chaussée, ou les initiales de quelqu'un : il faut que le texte parle de consultation.
_RC_SEUL = re.compile(r"^ rc | rc $")
# L'annexe d'une pièce, le pied d'une lettre à en-tête (« RC Lyon 123 456 »), l'en-tête d'un tableau (« Art. CCTP - Désignation - U - Quantité »)
_PAS_UN_BORD = re.compile(r" (?:annexes?|sous traitan\w+|attestation|assurances?|decennale|responsabilite|police|capital|siren|siret|tva|tel|telephone|ape|naf"
                          r"|rcs|designation|quantites?|qte|unites?|prix|montant|pu) ")


def _bords(pages: list[list[str]]) -> list[list[str]]:
    """Page après page, les clauses que cite une ligne qui revient en haut ou en bas des pages, ses chiffres mis à part."""
    par_page = [dict.fromkeys(f" {' '.join(re.sub(r'[0-9]+', ' ', en_mots(ligne)).split())} " for ligne in (*lignes[:3], *lignes[-3:]))
                for lignes in pages]
    fois = Counter(bord for bords in par_page for bord in bords)
    minimum = 3 if len(pages) > 3 else 2
    consultation = sum("consultation" in ligne.lower() for lignes in pages[:8] for ligne in lignes) >= 3
    motifs = (*_AU_BORD, ("rc", _RC_SEUL)) if consultation else _AU_BORD
    citees = {bord: sorted((trouve.start(), type_) for type_, motif in motifs if (trouve := motif.search(bord))) for bord, n in fois.items()
              if n >= minimum and not _PAS_UN_BORD.search(bord)}
    return [[piece for bord in bords for _, piece in citees.get(bord, ())] for bords in par_page]


# ─── À défaut de titre, ses articles ──────────────────────────────────────────

# « 15 janvier 2027 - Additif n°1 » : une date
_ARTICLE = re.compile(r"^(?:article\s+)?(?:\d{1,2}|[IVX]{1,4})(?:\.\d{1,2})*[\s\-–—.:)]+(?=[^\W\d])(?!\w+ \d{4}\b)", re.IGNORECASE)
_CCAG = re.compile(r"C\.?C\.?A\.?G|clauses administratives g[ée]n[ée]rales|P ?03[- ]?001", re.IGNORECASE)
_ARTICLES = {type_: tuple(re.compile(f"^ {motif} ") for motif in motifs) for type_, motifs in (
    ("rc", (r"objet (?:et etendue )?de la consultation", r"conditions (?:generales )?de la consultation", r"(?:contenu |composition )?(?:du )?dossier de consultation",
            r"presentation des (?:candidatures|offres|propositions|plis)", r"(?:conditions d envoi|remise|reception) (?:\w+ ){0,3}(?:plis|offres|candidatures)",
            r"(?:examen|jugement|selection|analyse) des (?:candidatures|offres)", r"criteres (?:de |d )", r"renseignements complementaires")),
    ("ccap", (r"(?:dispositions|stipulations) (?:generales|contractuelles)", r"pieces (?:contractuelles|constitutives)", r"(?:garanties financieres|retenue de garantie)",
              r"avances?", r"(?:modalites de )?reglement des comptes", r"penalites", r"resiliation", r"(?:prix|variation des? prix)",
              r"assurances?", r"derogations? (?:au|aux) ")),
    ("cctp", (r"generalites", r"(?:prescriptions|specifications) (?:techniques )?(?:generales|particulieres|communes)", r"descripti(?:on|f) des (?:ouvrages|travaux|prestations)",
              r"(?:consistance|etendue|definition|nature) des (?:travaux|ouvrages|prestations)", r"limites? de prestations?",
              r"(?:normes|textes|documents|reglements) (?:et |de |techniques |applicables )", r"(?:nature|qualite|provenance) (?:\w+ ){0,3}materiaux",
              r"(?:mise en oeuvre|execution des (?:travaux|ouvrages))", r"(?:relations?|coordination|liaisons?|interfaces?) avec les autres (?:lots|corps)",
              r"(?:essais|controles?) et (?:essais|controles?)", r"(?:travaux preparatoires|installations? de chantier|nettoyage)")),
)}


def _d_apres_les_articles(pages: list[list[str]]) -> dict[str, int]:
    """Une couverture en image, un titre perdu : « 1 - Objet de la consultation », « 5 - Présentation des offres »… sont d'un règlement.
    Ceux d'un CCAP sont aussi ceux d'un contrat de vente ou d'assurance, qui ne cite pas le CCAG ; ceux d'un CCTP, ceux d'une fiche technique ou
    d'un mémoire d'entreprise, que rien n'en distingue."""
    titres = {en_mots(ligne[trouve.end():]) for page in pages[:8] for ligne in page[:400]
              if len(ligne) <= 100 and (trouve := _ARTICLE.match(ligne))}
    nombres = Counter({type_: sum(any(motif.match(titre) for titre in titres) for motif in motifs) for type_, motifs in _ARTICLES.items()})
    (premier, n), (_second, suivant), _ = nombres.most_common()
    sur = premier == "rc" or (premier == "ccap" and any(_CCAG.search(ligne) for page in pages for ligne in page))
    return {premier: 1} if sur and n >= 4 and n >= 2 * suivant else {}


# ─── Le type ──────────────────────────────────────────────────────────────────

_ECRITE = re.compile(r"[^\W_]")


def _pages(nom: str, texte: str) -> list[list[str]]:
    """Les lignes de chaque page qui en a ; un Word n'en est qu'une."""
    pages = texte.split(PAGE) if nom.lower().endswith(".pdf") else [texte]
    lignes = ([ligne.strip()[:_LIGNE_MAX] for ligne in page.splitlines() if _ECRITE.search(ligne)] for page in pages)
    return [page for page in lignes if page]


def _autre_en_tete(lignes: list[str], piece: str) -> bool:
    """La page où ce bord paraît se titre autrement : « … CCAP » en pied de l'annexe d'un règlement, recopié d'un autre fichier."""
    mots = [_en_titre(ligne) for ligne in lignes]
    return any(m.startswith("annexe ") or ((titre := _titre(lignes, mots, i, _CLAUSES)) and titre.rang == 2 and piece not in titre.pieces)
               for i, m in enumerate(mots))


def _clauses(pages: list[list[str]], connue: str = "") -> dict[str, int]:
    """Les clauses de ce texte, dans l'ordre, et le rang de leur meilleur titre (2 : sans équivoque). `connue` : celle que dit déjà son nom."""
    vues, dementis = {connue: 0} if connue else {}, set()
    for numero, (lignes, bords) in enumerate(zip(pages, _bords(pages))):
        if numero == PAGES_DE_GARDE:
            vues = vues or _d_apres_les_articles(pages)
        seule = len(pages) == 1
        for titre in _titres(lignes[:_LIGNES_D_UN_WORD if seule else _TETE_DE_PAGE if numero else _TETE_DE_GARDE], _CLAUSES):
            en_tete = numero < PAGES_DE_GARDE and titre.ligne < _TETE_DE_GARDE and (numero == 0 or titre.rang > 0)
            if (titre.rang == 2 and vues) or (en_tete and not vues):
                vues |= {piece: max(vues.get(piece, 0), titre.rang) for piece in titre.pieces}
        dementis |= {piece for piece in bords if piece not in vues and _autre_en_tete(lignes[:_TETE_DE_PAGE], piece)}
        vues |= dict.fromkeys((piece for piece in bords if piece not in dementis), 2)
    return vues or _d_apres_les_articles(pages)


_CLAUSES_LUES = frozenset({"rc", "ccap", "cctp", TYPE_CCP})
_CONSULTE = re.compile(r"consultation|appel\s+d.offres|candidat", re.IGNORECASE)
_TEXTE_LU = 500             # caractères : moins, la pièce est un scan, son texte ne dit rien

# Un Word de l'acheteur que l'entreprise rédige et qui sera noté est un cadre de réponse, quel que soit son titre : « Les entreprises devront
# produire ce plan d'actions complété […], il constituera un critère d'analyse des offres. »
_ECRIT_PAR_LE_CANDIDAT = re.compile(
    r"\b(?:candidats?|entreprises?|soumissionnaires?)\b[^.]{0,160}?\b(?:devr(?:a|ont)|doi(?:t|vent)) (?:\w+ ){0,2}(?:produire|completer|renseigner|remplir|rediger)\b"
    r"|\b(?:redig|complet|renseign|rempl)\w* par (?:l.entreprise|le candidat|le soumissionnaire)\b")
_NOTE = re.compile(r"\bcriteres? (?:d.analyse|d.attribution|de (?:jugement|notation|selection)|d.evaluation)\b|\bjugement des offres\b")
_TETE_DU_CADRE = 6_000      # caractères : ses consignes sont en tête
# « CRT Topo.pdf » : ce que le titulaire suit, et non le cadre où l'entreprise répond.
_CAHIER_TECHNIQUE = re.compile(r"\bcahier des (?:realisations|recommandations|regles|references|ressources) techniques\b")
_TETE_DU_CAHIER = 1_500


# « Cahier des charges » est le contrat d'une petite commune, clauses et travaux ensemble, ou les règles techniques d'un maître d'ouvrage
# (« Cahier des charges - Partie 4 - Terrassement »), à côté d'un vrai CCAP : lues comme un contrat, elles passaient deux fois à l'analyse.
_DU_CONTRAT = tuple(re.compile(motif) for motif in (
    r"\bc\.?c\.?a\.?g\b|clauses administratives generales", r"retenue de garantie", r"(?<!en )\bavance (?:forfaitaire|de|est)\b", r"\bresiliation\b",
    r"\bacomptes?\b|\bdecomptes?\b", r"\bprix (?:fermes?|revisables?)\b|\brevision des prix\b", r"\bassurance decennale\b|\bresponsabilite civile\b",
    r"\bdelais? (?:global )?d.execution\b|\bduree du marche\b", r"\bconsultation\b|\bcandidats?\b|\bremise des offres\b"))
_TEXTE_D_UN_CAHIER = 8_000


def _cahier_technique(nom: str, texte: str) -> bool:
    """Un « cahier des charges » qui ne dit du contrat ou de la consultation qu'un mot au plus (« les plans annexés à la consultation »). Dans
    le doute, non : il se lit alors pour les deux."""
    mots, lu = en_mots(nom), " ".join(sans_accents(texte).lower().split())
    return (len(texte) > _TEXTE_D_UN_CAHIER and bool(re.search(CAHIER_DES_CHARGES, mots))
            and set(clauses_citees(re.sub(CAHIER_DES_CHARGES, " ", mots))) <= {"cctp"} and sum(bool(motif.search(lu)) for motif in _DU_CONTRAT) < 2)


def _cadre_a_rediger(texte: str) -> bool:
    tete = " ".join(sans_accents(texte[:_TETE_DU_CADRE]).lower().split())
    return bool(_NOTE.search(tete) and _ECRIT_PAR_LE_CANDIDAT.search(tete))


# Le carnet d'un architecte ne porte que le nom de l'opération ; chaque page y dit son dessin et son échelle : « COUPE AA - EXISTANTE - 1:100 ».
_ECHELLE = r"(?<![\d:/,.])1 ?[:/] ?(?:[125]0{1,3}|5|25|75|125|150|250)(?![\d/]| \d{3})"
_DESSIN_A_L_ECHELLE = re.compile(
    rf"\b(?:plans?|coupes?|facades?|elevations?|details?|reperages?|calepinages?|toitures?|niveaux?|perspectives?)\b.{{0,80}}?{_ECHELLE}|\bech(?:elle|\.)? ?:? ?(?:{_ECHELLE}|1 ?[:/] ?[12](?![\d/]))")
_CARNET = 3                 # pages dessinées : moins, une notice qui montre un plan en a autant


def _carnet_de_dessins(pages: list[list[str]]) -> bool:
    dessinees = sum(any(_DESSIN_A_L_ECHELLE.search(sans_accents(ligne).lower()) for ligne in page) for page in pages)
    return dessinees >= _CARNET and 3 * dessinees >= 2 * len(pages)


def apres_lecture(nom: str, type_: str, texte: str) -> str:
    """Le type de cette pièce une fois son texte lu. Celui que le client a choisi reste, comme celui de son dossier dans une archive.
    Un nom qui dit déjà des clauses est cru, et complété : « CCAP.pdf » qui porte aussi le CCTP réunit les deux. Un nom de plan ou de
    notice cède à un titre sans équivoque."""
    if de_l_existant(nom) or type_ != d_apres_le_nom(nom) or type_ not in {"autre", "cadre_reponse", "dqe_template", *_CLAUSES_LUES, *D_INFORMATION}:
        return type_
    if type_ == "dqe_template":                 # les mesures d'un géomètre, sans un prix à donner
        return "information" if est_tableur(nom) and texte.strip() and un_releve(nom) and not porte_des_prix(texte) else type_
    if type_ == "cadre_reponse":
        return "autre" if _CAHIER_TECHNIQUE.search(" ".join(sans_accents(texte[:_TETE_DU_CAHIER]).lower().split())) else type_
    if est_tableur(nom):
        return TYPE_DPGF if type_ in ("autre", "notice") and est_un_tableau_de_prix(texte) else type_
    pages = _pages(nom, texte)
    if not pages:
        return type_
    if type_ in ("autre", "information") and texte_public(nom, texte):
        return "information"
    if type_ == "rc" and len(texte) > _TEXTE_LU and not _CONSULTE.search(texte):
        return "autre"                          # « RC Dupont.pdf », « Règlement facture 12.pdf »
    if type_ in _CLAUSES_LUES:
        reunie = reunion([piece for piece in _clauses(pages, type_) if piece != TYPE_AE])
        return "cctp" if reunie == TYPE_CCP == type_ and _cahier_technique(nom, texte) else reunie

    if type_ == "autre" and (contrat := se_dit_acte(texte)):
        return contrat                          # « Contrat Lot 4.doc »
    annonce = _annonce(pages[0][:_TETE_DE_GARDE], est_un_word(nom))
    if annonce in ("autre", "avis", "dc4_template", "information", TYPE_ADDITIF):
        return annonce if type_ == "autre" else type_
    vues = _clauses(pages)
    sures = [piece for piece, rang in vues.items() if rang == 2]
    if type_ in D_INFORMATION:
        return reunion(sures) if sures else type_
    if annonce:
        return reunion(sures) if set(sures) - {TYPE_AE} else annonce
    if vues:
        return reunion(list(vues))
    if est_un_word(nom):
        return "cadre_reponse" if _cadre_a_rediger(texte) else type_
    return "plan" if _carnet_de_dessins(pages) else type_
