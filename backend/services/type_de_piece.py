"""Le type d'une pièce de l'acheteur, lu dans le nom de son fichier.

Le type décide de ce que l'analyse lit : une pièce restée « Autre » ne l'est jamais, un CCTP pris pour un diagnostic non plus. Les noms
varient d'un acheteur à l'autre (« C.C.T.P. Lot 3.pdf », « AE valant CCP.docx », « RC-CCAP-CCTP.pdf ») : le nom est ramené à ses mots,
puis chaque règle passe à son tour, ce qui se remplit et les clauses avant les autres pièces."""
import re
import unicodedata
from collections.abc import Sequence
from typing import Optional

from models.project import TYPE_ADDITIF, TYPE_AE, TYPE_CCP, TYPE_DPGF, TYPE_REUNIES
from services import additifs
from services.dpgf_ouvrages import est_tableur
from services.lots_cites import lots_cites
from services.sans_accents import sans_accents

# ─── Les mots du nom ──────────────────────────────────────────────────────────

_EXTENSION = re.compile(r"\.(?:pdf|docx?|odt|rtf|txt|xls[xm]?|ods|csv|dw[gf]|dxf|png|jpe?g|zip|7z|rar)$", re.IGNORECASE)
_WORD = re.compile(r"\.(?:docx?|odt)$", re.IGNORECASE)
_DESSIN = re.compile(r"\.(?:dw[gf]|dxf)$", re.IGNORECASE)
_SIGNES = re.compile(r"[^\w.]|[°º]")
# « ReglementDeConsultation », « CCTPLot03 », « 02RC »
_COLLES = re.compile(r"(?<=[a-zà-ÿ])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-zà-ÿ]{2})|(?<=^\d\d)(?=[A-Z])|(?<=^\d)(?=[A-Z])")
# « C.C.T.P. », « D P G F ». De deux lettres, seulement avec un point ou un tiret bas : « bâtiments A et E », « plan R C ».
_EPELES = re.compile(
    r"(?<![a-z0-9])(?:" + "|".join(r"[ ._]+".join(sigle) for sigle in (
        "ccaptp", "cctap", "ccatp", "cctp", "ccap", "cctc", "cct", "ccp", "cdpgf", "dpgf", "bpu", "dqe", "rpao", "pgc", "dce", "cdc", "rict"))
    + r"|r[._]+c|a[._]+e)(?![a-z0-9])")


def est_un_word(nom: str) -> bool:
    return bool(_WORD.search(nom))


def en_mots(nom: str) -> str:
    """« 02_C.C.T.P. Lot n°3 – Façades.pdf » → « 02 cctp lot n 3 facades », entre deux espaces."""
    tige = _SIGNES.sub(" ", _EXTENSION.sub("", unicodedata.normalize("NFC", nom).strip()))
    tige = _EPELES.sub(lambda m: f" {re.sub('[^a-z]', '', m[0])} ", sans_accents(_COLLES.sub(" ", tige)).lower())
    return " " + " ".join(re.sub(r"[^a-z0-9]+", " ", tige).split()) + " "


# ─── Les clauses : règlement, cahiers, acte d'engagement ──────────────────────

# D'autres règlements que celui de la consultation
_AUTRE_REGLEMENT = (r"(?:de |du |de la |d |des |general |local |sanitaire )*(?:interieur|voirie|lotissement|copropriete|sanitaire|departemental"
                    r"|plui?|urbanisme|assainissement|services?|securite|financier|collecte|nommage|zone|zac)")
CAHIER_DES_CHARGES = (r"cahier (?:des? )?charges?(?! (?:techniques?|administrati\w+|(?:\w+ )?"
                      r"(?:bim|ssi|doe|cession|lotissement|graphique|numerique|informatique|fonctionnel)) )")
_CLAUSES = tuple((type_, re.compile(motif)) for type_, motif in (
    ("rc", r" (?:rc(?:v\d|20\d\d)?|rce|rpao) | reglement ?(?:particulier )?(?:de |d )?(?:la |l )?(?:consultation|appel d offres?)| regl ?consul"
           rf"| lettres? (?:de )?consultation | reglement (?!{_AUTRE_REGLEMENT} )"),
    (TYPE_CCP, r"ccaptp|cctap|ccatp| ccp(?:v?\d+)? | clauses particulieres | clauses administratives? et (?:des )?(?:clauses )?techniques? "
               r"| clauses techniques? et (?:des )?(?:clauses )?administratives? | prescriptions speciales "
               rf"| {CAHIER_DES_CHARGES} "),
    ("ccap", r"ccap(?!tp)| (?:clauses|cahier)(?: des?)?(?: charges| clauses)? administrati(?:f|ves?) (?!generales |et (?:des )?(?:clauses )?techniques? )"),
    ("cctp", r"cctp| cctc? | (?:clauses|cahier)(?: des?)?(?: charges| clauses| prescriptions| specifications)? techniques? (?!generales |et (?:des )?(?:clauses )?administrati)"
             r"| cahier (?:des? )?prescriptions (?!speciales )| (?:prescriptions?|specifications?) techniques? | (?:prescriptions|clauses|notes?) communes? | generalites "),
))
# « AE » seul ne suffit pas (« phase AE », « bâtiment AE ») : au début ou à la fin du nom, devant un lot, ou avec un mot qui le confirme.
_ACTE = re.compile(
    r" acte.{0,6}engagement| attri ?\d| dc ?3 |^ (?:\d+ )*ae(?:v?\d\d?)? | ae $| ae (?:lots? |signe|rempli|vierge|template|complet|final|type |version |v\d|vf |valant |et |a "
    r"(?:completer|remplir|signer) )")
_ACTE_CITE = re.compile(r"(?<! phase)(?<! batiment)(?<! bat)(?<! zone)(?<! axe) ae ")
_PAS_L_ACTE = re.compile(r" annexes? (?:n )?(?:\d+ )?(?:a|au|de) (?:l )?(?:acte|ae) | sous ?traitan")
_AVEC_SES_ANNEXES = re.compile(r" (?:et|avec|plus)(?: les| ses| son)? annexes?(?: (?:de )?(?:la )?sous ?traitance)? ")
_ANNEXE = re.compile(r" annexes? ")
# « RC Pro 2026.pdf », « RC SMABTP.pdf » : l'assurance de l'entreprise.
_PAS_LE_REGLEMENT = re.compile(r"annexe|nommage|liste|modele| (?:attestations?|assurances?|decennale|responsabilite|police) "
                               r"| rc (?:pro|professionnelle|civile) | rc exploitation $| (?:smabtp|axa|maaf|mma|allianz|generali|groupama) ")
# « Plan RC » : le rez-de-chaussée ; « RC - plans » : le règlement.
_REZ_DE_CHAUSSEE = re.compile(r" (?:plans?|coupes?|facades?|niveaux?|arch ?\d+)(?: \w+){0,3} rc ")
# La liste des pièces, les notes de qui les a lues, un DTU (« NF DTU 20.1 CCT.pdf ») parlent de clauses sans en être.
_SUR_LES_CLAUSES = re.compile(r"^ (?:\d+ )*(?:liste|sommaire|bordereau des pieces|notes?(?! communes? )|analyse|synthese|resume|points|check ?list|compte rendu"
                              r"|commentaires?) | dtu ")


def _pieces_citees(mots: str, word: bool) -> list[str]:
    """Les clauses que le nom cite, dans l'ordre où il les cite."""
    places = {type_: trouve.start() for type_, motif in _CLAUSES if (trouve := motif.search(mots))}
    if _PAS_LE_REGLEMENT.search(mots) or _REZ_DE_CHAUSSEE.search(mots):
        places.pop("rc", None)
    # Dans un Word, ou parmi d'autres pièces, « AE » seul est bien l'acte
    if not _PAS_L_ACTE.search(mots) and (acte := _ACTE.search(mots) or (_ACTE_CITE.search(mots) if places or word else None)):
        places[TYPE_AE] = acte.start()
    return sorted(places, key=places.__getitem__)


def un_releve(nom: str) -> bool:
    """« Métrés par tronçons.xlsx » : son nom ne promet ni détail, ni devis, ni prix."""
    mots = en_mots(nom)
    return bool(re.search(f" (?:{_RELEVE}) ", mots)) and not _premier(mots, _PRIX, _QUANTITES, _PRIX_D_UN_TABLEUR[1:]) and " estimatif " not in mots


def clauses_citees(mots: str, word: bool = False) -> list[str]:
    """Les clauses que cite ce nom, dans l'ordre : ["ccap", "cctp"]. La liste des pièces du dossier n'en cite aucune."""
    return [] if _SUR_LES_CLAUSES.search(mots) else _pieces_citees(_AVEC_SES_ANNEXES.sub(" ", mots), word)      # « RC et ses annexes » : le règlement


def cite_une_annexe(mots: str) -> bool:
    return bool(_ANNEXE.search(_AVEC_SES_ANNEXES.sub(" ", mots)))


def reunion(pieces: list[str]) -> str:
    """Le type du fichier qui porte ces pièces, dans l'ordre où elles y viennent."""
    if "rc" in pieces:
        return TYPE_REUNIES if set(pieces) - {"rc", TYPE_AE} else "rc"
    return TYPE_CCP if "cctp" in pieces and len(pieces) > 1 else pieces[0]


# ─── Le reste du dossier ──────────────────────────────────────────────────────

# Rangées pour information : l'analyse ne les lit pas.
D_INFORMATION = frozenset({"plan", "notice", "diagnostic", "planning", "dt", "pgc_sps", "avis", "information"})

def _regles(*regles: tuple[str, str]) -> tuple[tuple[str, re.Pattern], ...]:
    return tuple((type_, re.compile(motif)) for type_, motif in regles)


# « Note explicative DC1.pdf » accompagne le formulaire : ce n'est pas celui que l'entreprise remplit.
_EXPLIQUE = re.compile(r" (?:notes?|notices?|guides?|modes?) (?:explicati\w+|d emploi|d aide|d utilisation|de remplissage) ")
_CANDIDATURE = _regles(
    ("dc1_template", r" d ?c ?1 | lettre.{0,8}candidature"),
    ("dc2_template", r" d ?c ?2 | declaration.{0,8}candidat"))
_AVIS = _regles(("avis", r" aapc | (?:avis|annonces?) (?:\w+ ){0,2}?(?:appel|marches?|publicite|publication|consultation|concurrence|(?:pre ?)?information"
                          r"|attribution|boamp|joue|mapa|aapc?) |^ (?:\d+ )*(?:avis|boamp) $"))
_DC4 = re.compile(r" d ?c ?4 ")
_SOUS_TRAITANCE = _regles(("dc4_template", r" d ?c ?4 | acte special | (?:annexes?|declaration|demande|formulaire|acceptation|agrement|imprime|modele)"
                                           r" (?:\w+ ){0,6}sous ?traitan(?:ce|t) "))
_LISTES = _regles(("information", r" nomenclature (?:des |du |de )?(?:pieces|documents|dce|dossier) | (?:liste|sommaire|bordereau) (?:des |du |de |d )?"
                                  r"(?:pieces|documents|plans|lots|annexes|fichiers|dce) (?!(?:a|pour|justificati\w+|exigee?s|demandee?s|requis\w*) )"
                                  r"| (?:tableaux?|liste|bordereau) (?:de |des )?diffusion "
                                  r"| (?:chartes?|conventions?|protocoles?|cahiers? (?:des? )?charges?) (?:graphiques?|numeriques?|bim|doe|dao|cao|dwg) "))
_PRIX = _regles(
    (TYPE_DPGF, r"(?<! postes de la )(?<! postes du )dpgf|decomposition.{0,12}prix|prix.{0,6}global|prix.{0,6}forfaitaire"),
    ("bpu_template", r"bpu|bordereau.{0,6}prix|prix.{0,6}unitaire| series? de prix "),
    ("dqe_template", r"dqe"))
_DESCRIPTIF = _regles(("cctp", r"(?<! etat) descriptifs? (?!(?:de (?:l |la )?)?(?:entreprise|societe|activites?|produits?) )"))
_QUANTITES = _regles(("dqe_template", r" (?:detail|devis|cadre) (?:quantitatif|estimatif) | quantitatifs? "))
_RELEVE = r"metres?|quantites"                 # un tableau à chiffrer, ou ce qu'un géomètre a mesuré : `titre_de_piece.apres_lecture` tranche
_PRIX_D_UN_TABLEUR = _regles(
    ("dqe_template", rf" (?:estimatif|{_RELEVE}) "),
    ("bpu_template", r" (?:bordereau(?! (?:des? |d )?(?:pieces|remise|envoi|transmission))|bp[fx]?) "),
    (TYPE_DPGF, r" (?:prix|devis|decomposition|chiffrage|tarifs?|(?:annexe|offre|proposition) financiere) "))
_CADRE = _regles(("cadre_reponse",
                  r"cadre.{0,8}(?:reponse|memoire)| c[rm]t | (?:trame|modele|canevas) (?:\w+ ){0,2}memoire "
                  r"| memoire (?:technique|justificatif) (?:type|vierge|modele|trame|cadre|a (?:completer|remplir|renseigner)) "))
# « CRT » abrège aussi le « cahier des réalisations techniques » que range une charte graphique (`titre_de_piece.apres_lecture`).
_SIGLE_DU_CADRE = re.compile(r" c[rm]t ")
_MEMOIRE = _regles(("cadre_reponse", r" memoire (?:technique|justificatif) "))
# La « fiche visiteur » d'un site gardé demande l'accès : elle se renvoie avant la visite, l'attestation après.
_VISITE = _regles(("attestation_visite_template",
                   r"attestation.{0,8}visites? |visite.{0,8}(?:obligatoire|site)| (?:certificat|bon|fiche|formulaire|pv|proces verbal|justificatif) (?:de |d )?visites? "))

# Un mot qui nomme aussi un lot (« Lot 1 Amiante », « Ravalement façades ») n'y dit pas une pièce.
_DES_TRAVAUX = re.compile(r"^ (?:\d+ )*lots? ?(?:n )?\d| (?:ravalement|renovation|refection|rehabilitation|restauration|isolation|nettoyage|traitement"
                          r"|retrait|depose|remplacement|travaux) ")
# Ce que l'additif d'une pièce ne change pas : « Notice de sécurité additif.pdf » est une notice.
_INFORMATIONS = _regles(
    # Avant le planning et le plan : « Plan général de coordination »
    ("pgc_sps", r" pgc | pgc ?sps |plan.{0,8}general.{0,8}coordination|coordination.{0,8}sps"),
    ("diagnostic", r"diagnos|geotechni|apave|socotec|qualiconsult|veritas|bureau.{0,4}controle|controle.{0,4}technique|etude.{0,4}structure"
                   r"| (?:diag|dat|crep|raat|rict|rit|rct|dta|sondages?) | g2 ?(?:pro|avp|aps|g[12])?(?![a-z0-9])| (?:etudes?|rapports?) (?:de |des |du |d )?sols? "
                   r"| etudes? (?:hydro ?)?geo\w* | itv | inspections? (?:tele(?:visuelles?|visees?)|video) "
                   r"| (?:reperages?|rapports?|dossiers?|constats?) (?:\w+ ){0,3}(?:amiante|plomb) | (?:reperages?|amiante|plomb) avant "),
    ("cctp", r" notices? (?:descriptives?|techniques?) (?:des? |du )?(?:travaux|ouvrages?|lots?) "),
    ("notice", r" notices? | etudes? (?:thermiques?|energetiques?|acoustiques?|hydrauliques?|d eclairement|(?:de )?(?:stabilite|desenfumage)) "
               r"| rt (?:thermiques?|existante?|20\d\d) | re ?20\d\d | reglementation (?:thermique|environnementale) "
               # « Tableau des surfaces, linéaires et volumes.xls » : les quantités auxquelles le CCTP renvoie, sans prix ; la rédaction les lit
               r"| tableaux? (?:des |de )?(?:surfaces?|quantites?|lineaires?|volumes?) "),
    # « 2649082380.264901RDT02-20261207.pdf », « RE_DT.58112903.1.envoi.pdf », « RDT.pdf », « GRDF.pdf » : les récépissés des concessionnaires
    ("dt", r"^ (?:\d+ )*dt (?:[a-z]{3}|$)|^ (?:\d+ )*rdt |^ (?:grdf|enedis|erdf) $| \d+r(?:dt|dict)\d\d |^ re (?:dt|dict) \d"),
    ("planning", r" plannings? "),
    # Les calculs du bureau d'études de l'acheteur : le CCTP en reprend ce qui oblige
    ("information", r" (?:notes? (?:de )?calculs?|ndc) (?!.* (?:a|pour) (?:completer|remplir|renseigner|fournir|joindre) )| bilans? (?:de |des )?puissances? "))
_CALENDRIER = _regles(
    ("dt", r" dict | investigations? complementaires? | (?:detection|recherche|geolocalisation) (?:de |des |d )?reseaux "),
    ("planning", r" (?:calendriers?|phasages?|gantt|chronogrammes?) "))
_AMIANTE = _regles(("diagnostic", r" amiante |^(?!.* fluides? ).* plomb "))        # « Plans_Fluides_DCE_PLOMB.pdf » : la plomberie
# Ce que l'acheteur a déposé en mairie avant le marché : ses formulaires, ses récépissés, sa réponse. Le CCTP en reprend ce qui oblige.
_IMPACT = r" etudes? (?:d )?impacts? "
_VOIRIE = r" dpv | (?:demandes? (?:de )?)?permissions? (?:de )?voirie "           # « DPV » : le sigle du téléservice qui les envoie aux mairies
_URBANISME = r" permis (?:de )?(?:construire|demolir|amenager) | declarations? prealables? (?!de sous ?traitance )| autorisations? (?:d )?urbanisme "
# « arrêté_DP_0350932600205.pdf », « prescriptions_ABF.pdf » : la réponse de la mairie, les réserves de l'architecte des bâtiments de France.
_ARRETES = r" arretes? (?:de |du |d )?(?:dp|pc|pa|pd|non opposition)(?![a-z])| (?:dp|pc|pa|pd) ?0?\d{2} ?\d{3} ?\d{2} ?\w?\d{4} | abf | batiments de france | udap "
_AUTORISATIONS = _regles(("information", rf" cerfa |{_URBANISME}|{_ARRETES}| recepisses? (?:de |du )?depot | non opposition |{_IMPACT}|{_VOIRIE}"))
# Ce qu'un fabricant ou un concessionnaire explique de ses produits : « Guide GRDF 3CEp.pdf ».
_GUIDES = _regles(("information", r" guides? (?!.*(?:candidat|reponse|memoire|offre|depot|remplissage))"))

# Le CCTP d'un lot, « lot 01 Demolition_DCE.pdf » ou « DCE-GO01.pdf », et les carnets de détails ou de menuiseries.
_CCTP_D_UN_LOT = _regles(("cctp", r" lots? ?(?:n )?\d.* dce $|carnet.{0,4}(?:de.{0,4})?(?:detail|menuiserie|plan)"
                                  r"|^ dce (?:lot|go|st|pic|plb|cvc|men|elec?|pei|rev|vrd|ite|fac|cha|cou|eta|pla|car|ser|ter|dem|met|asc|esp) ?\d{0,3} $"))
_PLANS = _regles(("plan", r" plans? | (?:pieces?|documents?|dossiers?|carnets?) (?:graphiques?|dessinees?) "
                          r"| arch ?\d| el\d| r \d |zoom| rez.{0,4}de.{0,4}chaussee | profils? "
                          r"| (?:propositions?|projets?|principes?|exemples?|pre) (?:de |du )?pic "))
_DESSINS = _regles(
    ("plan", r" (?:coupes?(?! feu )|facades?|niveaux?|etages?|elevations?|implantations?|localisations?) "
             r"| synoptiques? | schemas? (?!directeurs? |(?:d )?organisation )"
             r"| details? (?!(?:financier|(?:de l |des |du |de |d )?(?:prix|couts?|quantites?|calculs?|offres?|notes?|notation)))"),
    ("rc", r" rdc "))                                                     # « RDC.pdf » ; un rez-de-chaussée porte un mot de plan
# « Répartition CCTP - Niv 1.pdf » : un plan d'étage qui dit quel cahier traite chaque pièce, pas un cahier.
_CLAUSES_DESSINEES = re.compile(r" (?:repartitions?|reperages?|localisations?|zonages?|limites?) (?:\w+ ){1,5}(?:niv|niveaux?|etages?|rdc|r) ?\d* $")
# Rien d'autre que le dossier : « 2024-12 DCE complet.pdf ». Suivi d'autres mots, le nom ne dit pas ce que le fichier contient.
_DOSSIER = re.compile(
    r"^ (?:\d+ )*(?:dce(?: (?:complet|entier|global|unique|final|definitif|signe|mapa|vdef|vf|v\d+|\d+))*|(?:dce )?dossier (?:de )?consultation(?: \w+)*) $")
# Les prescriptions d'un ouvrage du lot, que son titulaire doit suivre comme son CCTP : « Cahier des charges fonctionnel SSI - Lot 7.pdf ». Sans
# lot, rien ne dit à qui il s'adresse.
_CAHIER_D_UN_LOT = re.compile(r" cahiers? (?:des? )?charges? (?!(?:\w+ ){0,2}(?:cession|lotissement|bim|doe|dao|cao|dwg) )")
# Celle d'un chantier propre, vert ou à faibles nuisances fixe des obligations à chaque entreprise (tri des déchets, horaires, pénalités) : elle se
# lit avec les clauses techniques de tous les lots. À signer ou à compléter, c'est une pièce à rendre : le client le dit.
_CHARTE_DE_CHANTIER = re.compile(r" chartes? (?:\w+ ){0,3}chantiers? (?!(?:.* )?(?:a|pour) (?:completer|remplir|renseigner|signer) )")
_CDC = re.compile(r"^ (?:\d+ )*cdc(?: (?:lots? ?)?\d+| v\d+)* $")


# Le numéro de consultation du téléservice « Construire sans détruire » (« 2026050312345A07 », « …TPF ») est dans le nom de ce qu'il délivre et
# du dossier qui le range : demandes, réponses des concessionnaires, plans de réseaux joints, tableau récapitulatif.
_TELESERVICE_RESEAUX = re.compile(r"(?<![A-Za-z0-9])20\d\d(?:0[1-9]|1[0-2])(?:[0-2]\d|3[01])\d{5}[A-Z][A-Z0-9]{2}(?![A-Za-z0-9])")


# Le texte public que le marché cite, joint tel quel (« CCAG travaux 2021.pdf », 266 000 signes) : ce que l'acheteur y change est dans son CCAP.
_GENERALES = r"cahiers? des clauses (?:administratives|techniques) generales"
_TEXTE_PUBLIC = re.compile(rf" (?:c ?c ?[at] ?g|{_GENERALES}) ")
_DEROGE = re.compile(r" (?:derog\w*|annexes?|particulier\w*|complement\w*|modif\w*) ")
_TEXTE_PUBLIC_EN_TITRE = re.compile(rf"(?m)^(?:arrete du [^\n]{{6,60}} portant (?:approbation|modification) (?:du|des) {_GENERALES}|{_GENERALES}\s+(?:applicables? )?(?:aux|des) marches)")
_TETE_D_UN_TEXTE_PUBLIC = 1_500


def texte_public(nom: str, texte: str = "") -> bool:
    """Le CCAG ou le CCTG, d'après son nom, ou son titre quand le nom ne cite aucune clause."""
    mots = en_mots(nom)
    if clauses_citees(mots) or _DEROGE.search(mots):
        return False
    return bool(_TEXTE_PUBLIC.search(mots) or _TEXTE_PUBLIC_EN_TITRE.search(sans_accents(texte[:_TETE_D_UN_TEXTE_PUBLIC]).lower()))


def _premier(mots: str, *familles) -> Optional[str]:
    return next((type_ for regles in familles for type_, motif in regles if motif.search(mots)), None)


def d_apres_le_nom(nom: str, dossiers: Sequence[str] = ()) -> str:
    """Le type que dit ce nom de fichier, à défaut les dossiers qui le rangent (du plus large au plus proche) ; « autre » s'ils n'en disent
    aucun. « Façades.pdf », « RDC.pdf » sont des dessins, sauf dans « CCTP/ »."""
    if de_l_existant(nom):
        return "information"
    trouve, mots = _d_apres_ses_mots(nom), en_mots(nom)
    if dossiers and (trouve == "autre" or trouve == "cadre_reponse" and _SIGLE_DU_CADRE.search(mots) and "information" in map(d_apres_un_dossier, dossiers)):
        trouve = _d_apres_ses_dossiers(nom, dossiers)
    if trouve == "autre" and not est_tableur(nom) and (_CHARTE_DE_CHANTIER.search(mots) or (
            _CAHIER_D_UN_LOT.search(mots) and any(map(lots_cites, (nom, *dossiers))))):
        trouve = "cctp"
    if trouve == "autre" and not est_tableur(nom) and not _DES_TRAVAUX.search(mots):
        trouve = _premier(mots, _DESSINS) or "autre"
    return trouve


def _d_apres_ses_mots(nom: str) -> str:
    mots = en_mots(nom)
    if _TELESERVICE_RESEAUX.search(nom):
        return "dt"
    if _DESSIN.search(nom):
        return "plan"
    if trouve := _premier(mots, _CANDIDATURE):
        return "information" if _EXPLIQUE.search(mots) else trouve
    if est_tableur(nom):
        return _d_un_tableur(nom, mots)

    if texte_public(nom):
        return "information"
    word, additif = est_un_word(nom), additifs.en_est_un(nom)
    pieces, une_annexe = clauses_citees(mots, word), cite_une_annexe(mots)
    if TYPE_AE in pieces and (additif or une_annexe):
        return "dc4_template" if _DC4.search(mots) else TYPE_AE
    if trouve := _premier(mots, _CADRE):
        return trouve
    if additif:
        return (None if additifs.repond(nom) else _premier(mots, _INFORMATIONS, _AMIANTE)) or TYPE_ADDITIF
    if pieces and not une_annexe:
        return "plan" if _CLAUSES_DESSINEES.search(mots) else reunion(pieces)
    des_travaux = _DES_TRAVAUX.search(mots)
    if trouve := _premier(mots, _SOUS_TRAITANCE, _LISTES, _AVIS, _PRIX, _DESCRIPTIF, _QUANTITES, _MEMOIRE if word else (), _VISITE, _INFORMATIONS, _CALENDRIER,
                          () if des_travaux else _AMIANTE, _AUTORISATIONS):
        return trouve
    if cahiers := [piece for piece in pieces if piece != "rc"]:                      # l'annexe d'un cahier se lit avec lui
        return reunion(cahiers)
    if _DOSSIER.search(mots):
        return TYPE_REUNIES
    if _CDC.search(mots):
        return TYPE_CCP
    return _premier(mots, _CCTP_D_UN_LOT, _PLANS, _GUIDES) or "autre"


# ─── Les ouvrages existants ───────────────────────────────────────────────────

# Le dossier des ouvrages exécutés (DOE) que joint l'acheteur : quatre-vingts fiches, plans et cahiers techniques d'un chantier fini, avec
# ses propres lots. Leur nom le garde (`services/rangement_archive.py`) : ni l'analyse ni la recherche des lots ne les lisent.
EXISTANT = "DOE"
_NOM_DE_L_EXISTANT = re.compile(rf" - {EXISTANT}(?: \(\d+\))*\.\w+$")
_DOSSIER_DE_L_EXISTANT = re.compile(r" doe | dossiers? (?:des )?ouvrages executes ")


def de_l_existant(nom: str) -> bool:
    """« 762 - DOE.pdf »"""
    return bool(_NOM_DE_L_EXISTANT.search(nom))


def explique(nom: str) -> bool:
    """« Note explicative DC2.pdf », « Guide d'utilisation de la plateforme.pdf » : ses exemples (« Lot 3 : peinture ») ne parlent pas du marché."""
    return bool(_EXPLIQUE.search(en_mots(nom)))


def range_l_existant(dossier: str) -> bool:
    """« DOE Bat 16.zip », « Dossier des ouvrages exécutés »"""
    return bool(_DOSSIER_DE_L_EXISTANT.search(en_mots(dossier)))


# ─── Les dossiers d'une archive ───────────────────────────────────────────────

# Des mots que ne portent ni un lot ni un chantier : « Façades », « Amiante », « Plan d'eau » ne disent rien des pièces rangées dessous.
_DOSSIER_DE_CLAUSES = _regles(
    ("cctp", r"cctp|(?:clauses|prescriptions) techniques? (?!generales )"),
    (TYPE_AE, r" actes? (?:d )?engagement | attri ?1 |^ (?:\d+ )*ae $")) + _CANDIDATURE + _PRIX + _CADRE + _VISITE
_DOSSIER_D_INFORMATIONS = _regles(
    ("pgc_sps", r" pgc | plan general (?:simplifie )?de coordination | c?sps "),
    ("diagnostic", r" (?:diag(?:nostics?|nostiques?)?|geotechniques?|reperages?|dta|raat|rict|crep) | (?:etudes?|rapports?|analyses?) (?:de |des |du |d )?sols? "
                   r"| (?:etudes?|dossiers?) prealables? | pollutions? | itv | inspections? (?:tele(?:visuelles?|visees?)|video|(?:des )?reseaux) "),
    ("dt", r" dict "),
    ("planning", r" (?:plannings?|calendriers?) "),
    ("notice", r" notices? (?!descriptives? |techniques? )"),
    ("information", rf" chartes? (?!(?:de |du )?chantier )|{_URBANISME}|{_IMPACT}|{_VOIRIE}|^ (?:\d+ )*(?:ft|fiches? techniques?) "),          # « FT Résinéo/Brochure.pdf » : des produits
    ("plan", r" plans (?!d eau )|^ (?:\d+ )*(?:(?:carnets?|dossiers?) (?:de |des )?)?plan (?!d eau |de (?:relance|prevention|retrait|sauvegarde) |general |local |velo )"
             r"| (?:pieces?|documents?|dossiers?) (?:graphiques?|dessinees?) | dw[gf] "))
_OBLIGE = re.compile(r" chantier | (?:a|pour) (?:completer|remplir|renseigner|signer) ")
_DE_PLUSIEURS_SORTES = re.compile(r" pieces? ecrites? | (?:rc|reglement|ccap|ccp|administrati\w+) ")


def _d_apres_ses_dossiers(nom: str, dossiers: Sequence[str]) -> str:
    """Le type que dit le plus proche qui en dit un. Des clauses et des prix, seulement juste dessous, ou dans le dossier d'un lot :
    « CCTP/Fiches techniques/Pompe.pdf » n'est pas un CCTP."""
    mots = en_mots(nom)
    # Une charte graphique, BIM ou DOE range ses gabarits et ses nomenclatures dans « Annexes » ; un suivi de chantier ou une fiche à remplir
    # obligent l'entreprise.
    if "information" in map(d_apres_un_dossier, dossiers):
        return "autre" if _OBLIGE.search(mots) else "information"
    dessous = not cite_une_annexe(mots)
    for dossier in reversed(dossiers):
        if type_ := d_apres_un_dossier(dossier):
            garde = type_ in D_INFORMATION or type_ == TYPE_ADDITIF or (dessous and not (type_ == "cctp" and est_tableur(nom)))
            return type_ if garde else "autre"
        dessous = dessous and bool(lots_cites(dossier))
    return "autre"


def d_apres_un_dossier(nom: str) -> str:
    """Le type des pièces rangées dans ce dossier, quand leur nom n'en dit aucun ; « autre » s'il en porte de plusieurs sortes, ou des
    annexes ; "" quand il n'en dit rien."""
    mots = en_mots(nom)
    if additifs.en_est_un(nom):
        return TYPE_ADDITIF
    if _TELESERVICE_RESEAUX.search(nom):
        return "dt"
    types = {type_ for type_, motif in (*_DOSSIER_DE_CLAUSES, *_DOSSIER_D_INFORMATIONS) if motif.search(mots)}
    if cite_une_annexe(mots) or _DE_PLUSIEURS_SORTES.search(mots) or len(types) > 1:
        return "autre"
    return next(iter(types), "")


def _d_un_tableur(nom: str, mots: str) -> str:
    """D'un tableur, l'analyse ne lit que les ouvrages d'un tableau de prix, et des questions avec leurs réponses."""
    if additifs.repond(nom):
        return TYPE_ADDITIF
    if prix := _premier(mots, _PRIX, _QUANTITES, _PRIX_D_UN_TABLEUR):
        return prix
    return TYPE_AE if _ACTE.search(mots) else _premier(
        mots, _SOUS_TRAITANCE, _LISTES, _CADRE, _MEMOIRE, _VISITE, _INFORMATIONS, _CALENDRIER, _PLANS) or "autre"
