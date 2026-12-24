"""Le type d'une pièce de l'acheteur, lu dans le nom de son fichier.

Le type décide de ce que l'analyse lit : une pièce restée « Autre » ne l'est jamais, un CCTP pris pour un diagnostic non plus. Les noms
varient d'un acheteur à l'autre (« C.C.T.P. Lot 3.pdf », « AE valant CCP.docx », « RC-CCAP-CCTP.pdf ») : le nom est ramené à ses mots,
puis chaque règle passe à son tour, ce qui se remplit et les clauses avant les autres pièces."""
import re
import unicodedata
from typing import Optional

from models.project import TYPE_ADDITIF, TYPE_AE, TYPE_CCP, TYPE_DPGF, TYPE_REUNIES
from services import additifs
from services.dpgf_ouvrages import est_tableur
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
             r"| cahier (?:des? )?prescriptions (?!speciales )| (?:prescriptions?|specifications?) techniques? | prescriptions communes | generalites "),
))
# « AE » seul ne suffit pas (« phase AE », « bâtiment AE ») : au début ou à la fin du nom, devant un lot, ou avec un mot qui le confirme.
_ACTE = re.compile(
    r" acte.{0,6}engagement| attri ?\d| dc ?3 |^ (?:\d+ )*ae(?:v?\d\d?)? | ae $| ae (?:lots? |signe|rempli|vierge|template|complet|final|type |version |v\d|vf |valant |et |a "
    r"(?:completer|remplir|signer) )")
_ACTE_CITE = re.compile(r"(?<! phase)(?<! batiment)(?<! bat)(?<! zone)(?<! axe) ae ")
_PAS_L_ACTE = re.compile(r" annexes? (?:n )?(?:\d+ )?(?:a|au|de) (?:l )?(?:acte|ae) | sous ?traitan")
_AVEC_SES_ANNEXES = re.compile(r" (?:et|avec|plus)(?: les| ses)? annexes? ")
_ANNEXE = re.compile(r" annexes? ")
_PAS_LE_REGLEMENT = re.compile(r"annexe|nommage|liste|modele| (?:attestations?|assurances?|decennale|responsabilite|police) ")
# « Plan RC » : le rez-de-chaussée ; « RC - plans » : le règlement.
_REZ_DE_CHAUSSEE = re.compile(r" (?:plans?|coupes?|facades?|niveaux?|arch ?\d+)(?: \w+){0,3} rc ")
_SOMMAIRE = re.compile(r"^ (?:\d+ )*(?:liste|sommaire|bordereau des pieces) ")


def _pieces_citees(mots: str, word: bool) -> list[str]:
    """Les clauses que le nom cite, dans l'ordre où il les cite."""
    places = {type_: trouve.start() for type_, motif in _CLAUSES if (trouve := motif.search(mots))}
    if _PAS_LE_REGLEMENT.search(mots) or _REZ_DE_CHAUSSEE.search(mots):
        places.pop("rc", None)
    # Dans un Word, ou parmi d'autres pièces, « AE » seul est bien l'acte
    if not _PAS_L_ACTE.search(mots) and (acte := _ACTE.search(mots) or (_ACTE_CITE.search(mots) if places or word else None)):
        places[TYPE_AE] = acte.start()
    return sorted(places, key=places.__getitem__)


def clauses_citees(mots: str, word: bool = False) -> list[str]:
    """Les clauses que cite ce nom, dans l'ordre : ["ccap", "cctp"]. La liste des pièces du dossier n'en cite aucune."""
    return [] if _SOMMAIRE.search(mots) else _pieces_citees(_AVEC_SES_ANNEXES.sub(" ", mots), word)      # « RC et ses annexes » : le règlement


def cite_une_annexe(mots: str) -> bool:
    return bool(_ANNEXE.search(_AVEC_SES_ANNEXES.sub(" ", mots)))


def reunion(pieces: list[str]) -> str:
    """Le type du fichier qui porte ces pièces, dans l'ordre où elles y viennent."""
    if "rc" in pieces:
        return TYPE_REUNIES if set(pieces) - {"rc", TYPE_AE} else "rc"
    return TYPE_CCP if "cctp" in pieces and len(pieces) > 1 else pieces[0]


# ─── Le reste du dossier ──────────────────────────────────────────────────────

def _regles(*regles: tuple[str, str]) -> tuple[tuple[str, re.Pattern], ...]:
    return tuple((type_, re.compile(motif)) for type_, motif in regles)


_CANDIDATURE = _regles(
    ("dc1_template", r" d ?c ?1 | lettre.{0,8}candidature"),
    ("dc2_template", r" d ?c ?2 | declaration.{0,8}candidat"))
_PRIX = _regles(
    (TYPE_DPGF, r"dpgf|decomposition.{0,12}prix|prix.{0,6}global|prix.{0,6}forfaitaire"),
    ("bpu_template", r"bpu|bordereau.{0,6}prix|prix.{0,6}unitaire| series? de prix "),
    ("dqe_template", r"dqe"))
_DESCRIPTIF = _regles(("cctp", r"(?<! etat) descriptifs? "))
_QUANTITES = _regles(("dqe_template", r" (?:detail|devis|cadre) (?:quantitatif|estimatif) | quantitatifs? "))
_PRIX_D_UN_TABLEUR = _regles(
    ("dqe_template", r" (?:estimatif|metres?|quantites) "),
    ("bpu_template", r" (?:bordereau(?! (?:des? |d )?(?:pieces|remise|envoi|transmission))|bp[fx]?) "),
    (TYPE_DPGF, r" (?:prix|devis|decomposition|chiffrage|tarifs?|(?:annexe|offre|proposition) financiere) "))
_CADRE = _regles(("cadre_reponse",
                  r"cadre.{0,8}(?:reponse|memoire)| c[rm]t | (?:trame|modele|canevas) (?:\w+ ){0,2}memoire "
                  r"| memoire (?:technique|justificatif) (?:type|vierge|modele|trame|cadre|a (?:completer|remplir|renseigner)) "))
_MEMOIRE = _regles(("cadre_reponse", r" memoire (?:technique|justificatif) "))
_VISITE = _regles(("attestation_visite_template",
                   r"attestation.{0,8}visite|visite.{0,8}(?:obligatoire|site)| (?:certificat|bon|fiche|formulaire|pv|proces verbal|justificatif) (?:de |d )?visite"))

# Un mot qui nomme aussi un lot (« Lot 1 Amiante », « Ravalement façades ») n'y dit pas une pièce.
_DES_TRAVAUX = re.compile(r"^ (?:\d+ )*lots? ?(?:n )?\d| (?:ravalement|renovation|refection|rehabilitation|restauration|isolation|nettoyage|traitement"
                          r"|retrait|depose|remplacement|travaux) ")
# Ce que l'additif d'une pièce ne change pas : « Notice de sécurité additif.pdf » est une notice.
_INFORMATIONS = _regles(
    # Avant le planning et le plan : « Plan général de coordination »
    ("pgc_sps", r" pgc | pgc ?sps |plan.{0,8}general.{0,8}coordination|coordination.{0,8}sps"),
    ("diagnostic", r"diagnos|geotechni|apave|socotec|qualiconsult|veritas|bureau.{0,4}controle|controle.{0,4}technique|etude.{0,4}structure"
                   r"| (?:diag|dat|crep|raat|rict|dta|sondages?) | g2 ?(?:pro|avp|aps|g[12])?(?![a-z0-9])| (?:etudes?|rapports?) (?:de |des |du |d )?sols? "
                   r"| (?:reperages?|rapports?|dossiers?|constats?) (?:\w+ ){0,3}(?:amiante|plomb) | (?:reperages?|amiante|plomb) avant "),
    ("cctp", r" notices? (?:descriptives?|techniques?) (?:des? |du )?(?:travaux|ouvrages?|lots?) "),
    ("notice", r" notices? "),
    ("dt", r"^ (?:\d+ )*dt (?:[a-z]{3}|$)"),
    ("planning", r" plannings? "))
_CALENDRIER = _regles(("dt", r" dict "), ("planning", r" (?:calendriers?|phasages?|gantt|chronogrammes?) "))
_AMIANTE = _regles(("diagnostic", r" (?:amiante|plomb) "))

# Le CCTP d'un lot, « lot 01 Demolition_DCE.pdf » ou « DCE-GO01.pdf », et les carnets de détails ou de menuiseries.
_CCTP_D_UN_LOT = _regles(("cctp", r" lots? ?(?:n )?\d.* dce $|carnet.{0,4}(?:de.{0,4})?(?:detail|menuiserie|plan)"
                                  r"|^ dce (?:lot|go|st|pic|plb|cvc|men|elec?|pei|rev|vrd|ite|fac|cha|cou|eta|pla|car|ser|ter|dem|met|asc|esp) ?\d{0,3} $"))
_PLANS = _regles(("plan", r" plans? | arch ?\d| el\d| r \d |zoom| rez.{0,4}de.{0,4}chaussee | profils? "))
_DESSINS = _regles(
    ("plan", r" (?:coupes?(?! feu )|facades?|niveaux?|etages?|elevations?|implantations?) "),
    ("rc", r" rdc "))                                                     # « RDC.pdf » ; un rez-de-chaussée porte un mot de plan
# Rien d'autre que le dossier : « 2024-12 DCE complet.pdf ». Suivi d'autres mots, le nom ne dit pas ce que le fichier contient.
_DOSSIER = re.compile(
    r"^ (?:\d+ )*(?:dce(?: (?:complet|entier|global|unique|final|definitif|signe|mapa|vdef|vf|v\d+|\d+))*|(?:dce )?dossier (?:de )?consultation(?: \w+)*) $")
_CDC = re.compile(r"^ (?:\d+ )*cdc(?: (?:lots? ?)?\d+| v\d+)* $")


def _premier(mots: str, *familles) -> Optional[str]:
    return next((type_ for regles in familles for type_, motif in regles if motif.search(mots)), None)


def d_apres_le_nom(nom: str) -> str:
    """Le type que dit ce nom de fichier ; « autre » quand il n'en dit aucun."""
    mots = en_mots(nom)
    if _DESSIN.search(nom):
        return "plan"
    if trouve := _premier(mots, _CANDIDATURE):
        return trouve
    if est_tableur(nom):
        return _d_un_tableur(nom, mots)

    word, additif = est_un_word(nom), additifs.en_est_un(nom)
    pieces, une_annexe = clauses_citees(mots, word), cite_une_annexe(mots)
    if TYPE_AE in pieces and (additif or une_annexe):
        return TYPE_AE
    if trouve := _premier(mots, _CADRE):
        return trouve
    if additif:
        return (None if additifs.repond(nom) else _premier(mots, _INFORMATIONS, _AMIANTE)) or TYPE_ADDITIF
    if pieces and not une_annexe:
        return reunion(pieces)
    des_travaux = _DES_TRAVAUX.search(mots)
    if trouve := _premier(mots, _PRIX, _DESCRIPTIF, _QUANTITES, _MEMOIRE if word else (), _VISITE, _INFORMATIONS, _CALENDRIER,
                          () if des_travaux else _AMIANTE):
        return trouve
    if cahiers := [piece for piece in pieces if piece != "rc"]:                      # l'annexe d'un cahier se lit avec lui
        return reunion(cahiers)
    if _DOSSIER.search(mots):
        return TYPE_REUNIES
    if _CDC.search(mots):
        return TYPE_CCP
    return _premier(mots, _CCTP_D_UN_LOT, _PLANS, () if des_travaux else _DESSINS) or "autre"


def _d_un_tableur(nom: str, mots: str) -> str:
    """D'un tableur, l'analyse ne lit que les ouvrages d'un tableau de prix, et des questions avec leurs réponses."""
    if additifs.repond(nom):
        return TYPE_ADDITIF
    if prix := _premier(mots, _PRIX, _QUANTITES, _PRIX_D_UN_TABLEUR):
        return prix
    return TYPE_AE if _ACTE.search(mots) else _premier(
        mots, _CADRE, _MEMOIRE, _VISITE, _INFORMATIONS, _CALENDRIER, _PLANS) or "autre"
