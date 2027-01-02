"""Un formulaire de l'acheteur, l'identité de l'entreprise écrite d'avance : acte d'engagement, DC1, DC2, DC4, fiche contacts, attestation.

Règles pures, sans IA ni base : les octets du Word d'un côté, ce que « Mon entreprise » sait de l'autre. Chaque ligne du formulaire dit
d'abord de qui elle parle (l'acheteur, le candidat, un cotraitant, un sous-traitant, le comptable), puis ce qu'elle attend ; seule une
place vide, dans la partie du candidat, reçoit une valeur, et chaque renseignement ne s'écrit qu'une fois. Une ligne qui demande autre
chose, même d'un mot (« Nom de l'établissement bancaire », « Adresse internet »), reste à l'entreprise.

Jamais écrits : un prix, un compte bancaire, une case à cocher (sauf celle du lot), une date, une signature. Dans une attestation de visite,
« Je soussigné » est l'agent de l'acheteur : seule la société y est nommée.
"""
from __future__ import annotations

import re
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass, field, replace
from itertools import chain, islice, takewhile
from types import MappingProxyType
from typing import Iterable, Iterator, Mapping, NamedTuple, Optional

from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from services import cadre_rempli as cr
from services import cases_word
from services.word_conforme import enregistrer

_P, _T, _R, _TAB, _TR, _RPR = (qn(f"w:{nom}") for nom in ("p", "t", "r", "tab", "tr", "rPr"))
_SAUTS = (qn("w:br"), qn("w:cr"))
_ESPACE = "{http://www.w3.org/XML/1998/namespace}space"
_LIGNES_MAX = 4000

# Ce qu'une entreprise écrit, et le nom que l'écran lui donne. L'ordre est celui de l'écran.
LIBELLES = {
    "acheteur": "acheteur", "objet": "objet de la consultation", "lot": "numéro du lot", "nom_du_lot": "intitulé du lot", "nom": "raison sociale",
    "forme": "forme juridique", "capital": "capital", "adresse": "adresse", "telephone": "téléphone", "courriel": "courriel",
    "siret": "SIRET", "rcs": "registre du commerce", "ape": "code APE", "tva": "numéro de TVA",
    "signataire": "nom du signataire", "qualite": "qualité du signataire", "ca": "chiffre d’affaires", "effectifs": "effectifs",
}
_PAR_LE_SIGNATAIRE = frozenset({"signataire", "signataire_en_garde", "prenom", "nom_de_famille", "qualite"})
# Un renseignement de « Mon entreprise », sous le nom de son champ, et ce qu'il permet d'écrire. Le code APE vient du répertoire avec le
# SIRET, le numéro de TVA se calcule : aucun champ à remplir pour eux.
_CHAMPS = (
    ("nom", "nom de l’entreprise", {"nom", "nom_dans_la_phrase", "nom_si_societe"}), ("siret", "SIRET", {"siret", "siren", "rcs", "ape", "tva"}),
    ("forme", "forme juridique", {"forme", "nom_si_societe"}), ("adresse", "adresse du siège", {"adresse", "cp", "ville", "cp_ville"}),
    ("signataire", "nom du dirigeant", {"signataire", "signataire_en_garde", "prenom", "nom_de_famille"}), ("qualite", "fonction du dirigeant", {"qualite"}),
    ("courriel", "e-mail", {"courriel"}), ("telephone", "téléphone", {"telephone"}), ("greffe", "ville du greffe", {"rcs", "greffe"}),
    ("capital", "capital social", {"capital"}), ("ca", "chiffre d’affaires", {"ca"}),
    ("effectifs", "effectif moyen", {"effectifs"}),
)


class Prerempli(NamedTuple):
    octets: bytes
    remplis: list[str]              # ce que Synorix a écrit, dans l'ordre de `LIBELLES`
    a_renseigner: list[str]         # les champs de « Mon entreprise » à remplir pour en écrire davantage
    lot_a_ecrire: Optional[str] = None      # « Lot 03 – Peinture », quand un acte d'engagement n'a aucune place pour le dire
    avance_a_cocher: bool = False           # sans case cochée, l'acheteur écrit qu'il y lira une renonciation (`case_avance`)


def preremplir(octets: bytes, identite: Mapping[str, str], *, attestation: bool = False, marche: Mapping[str, str] = MappingProxyType({}),
               acte: bool = False) -> Prerempli:
    """Le formulaire prérempli. `identite` : les clés de `identite_de` ; `marche` : `acheteur`, `objet`, `lot` (son numéro) et `nom_du_lot`.
    Lève `cadre_rempli.CadreIllisible` si le Word ne s'ouvre pas."""
    document = cr._ouvrir(octets)
    lignes = _au_dessous(list(islice(_lignes(document.element.body), _LIGNES_MAX)))
    ecrits, demandes = _remplir(lignes, identite, attestation)
    annuels, demande = _par_exercice(document.element.body, identite)
    ecrits, demandes = ecrits | annuels | _le_marche(document.element.body, marche), demandes | demande
    a_renseigner = [champ for cle, champ, sert in _CHAMPS if not identite.get(cle) and demandes & sert
                    and not (cle == "capital" and identite.get("personne_physique"))]                          # un entrepreneur individuel n'en a pas
    sans_lot = acte and bool(marche.get("lot")) and not _dit_un_lot(document, marche.get("nom_du_lot", ""))
    return Prerempli(enregistrer(document) if ecrits else octets, _dire(ecrits), a_renseigner, _nom_entier(marche) if sans_lot else None)


def encore_vides(rempli: bytes, vierge: bytes, *, attestation: bool = False) -> list[str]:
    """Ce que le formulaire de l'acheteur attend de toute entreprise, et dont la place est encore vide dans celui qu'elle dépose. La place
    se reconnaît au mot près, comme la ligne qui la suit. Au moindre doute, rien : une ligne réécrite ou retirée, une réponse à la
    ligne, le même renseignement donné ailleurs (un groupement remplit la partie du mandataire, pas celle du candidat seul)."""
    corps = [cr._ouvrir(octets).element.body for octets in (vierge, rempli)]
    modele, depose = (_au_dessous(list(islice(_lignes(c), _LIGNES_MAX))) for c in corps)
    avant, apres = _places(modele), _places(depose)
    demandes, restants = (Counter(cle for ligne in lignes for champ in ligne.champs for cle in champ.cles) for lignes in (modele, depose))
    vides: set[str] = set.intersection(*(_par_exercice(c, {})[1] for c in corps))        # une ligne dont aucun exercice n'est donné
    for i, champ, valeurs in _a_ecrire(modele, _UNE_ENTREPRISE, attestation)[0]:
        if champ.signature or champ.phrase or _D_UN_AUTRE.match(modele[i].cle):       # qui agit pour son propre compte n'y écrit rien
            continue
        place = (modele[i].cle, champ.cles, champ.precis)
        if any(suite == s or (s and suite.startswith(s)) for suite in apres.get(place, ()) for s in avant[place]):
            vides |= {cle for cle, _valeur_ecrite in valeurs if cle in _DE_TOUTE_ENTREPRISE and restants[cle] >= demandes[cle]}
    return _dire(vides)


def _places(lignes: list[_Ligne]) -> dict[tuple, list[str]]:
    """(la ligne, ce qu'elle demande, une vraie place ou une fin de ligne) → ce qui suit chacune."""
    places: dict[tuple, list[str]] = {}
    for ligne, suivante in zip(lignes, [*lignes[1:], _Ligne("")]):
        for champ in ligne.champs:
            places.setdefault((ligne.cle, champ.cles, champ.precis), []).append(suivante.cle)
    return places


def _dire(cles: Iterable[str]) -> list[str]:
    ranges = {"cp": "adresse", "ville": "adresse", "cp_ville": "adresse", "siren": "siret", "greffe": "rcs", "prenom": "signataire",
              "nom_de_famille": "signataire", "signataire_en_garde": "signataire", "nom_dans_la_phrase": "nom", "nom_si_societe": "nom"}
    dites = {ranges.get(cle, cle) for cle in cles}
    return [libelle for cle, libelle in LIBELLES.items() if cle in dites]


# ── De qui parle une ligne ────────────────────────────────────────────────────

_AUTRE = re.compile(r"\b(?:acheteur|pouvoir adjudicateur|entite adjudicatrice|maitre d (?:ouvrage|oeuvre)|maitrise d (?:ouvrage|oeuvre)|comptable|"
                    r"co ?traitante?s?|co ?contractante?s?|sous ?traitante?s?|sous ?traitance|mandataires?|groupements?(?! d interet economique| de producteurs)|membres?|"
                    r"contractant n? ?0?[2-9]|a contacter|interlocuteurs?|personne publique|personne morale de droit public|organisme|"
                    r"banque|bancaire|(?<!pour mon )(?<!pour le )comptes?(?! de la societe| propre)|crediter)\b")
_CANDIDAT = re.compile(r"\b(?:candidats?|titulaires?|soumissionnaires?|(?<!co )contractants?|entreprise|societe|soussignee?s?|signataire)\b")
# « Nom du candidat individuel ou membre du groupement » : c'est lui, seul ou non.
_LUI_SEUL_OU_NON = re.compile(r"(?:candidat|titulaire) individuel ou (?:du |le |un )?membre du groupement")
# « Identification du titulaire ou du groupement titulaire », « candidat individuel ou membre du groupement », « 2 - Identification du co-contractant »
_IDENTITE = re.compile(r"\b(?:identification (?:et engagement )?(?:du|de la|de l|des) (?:co ?contractant|contractant|candidat|titulaire|soumissionnaire|"
                       r"societe|entreprise|operateur)|(?:candidat|titulaire|soumissionnaire|prestataire) individuel|presentation du candidat|"
                       r"(?:titulaire|candidat|soumissionnaire) ou (?:du |le |un )?(?:groupement|membre))")
# « Je soussigné …, représentant légal de la société …, attributaire du marché dont le pouvoir adjudicateur est … » : le candidat parle
_JE_LE_REPRESENTE = re.compile(r"^je soussignee?(?: e)?\b(?:(?!\b(?:certifi|attest|declar)).){0,60}\b(?:represent\w+|habilitee?|agissant)\b.{0,60}\b(?:societe|entreprise)\b")
# « A) Partie réservée à l'administration », dont « Signataire du marché : » est la personne publique ; « B) Partie réservée au prestataire »
_PARTIE = r"\bpartie (?:reservee|a (?:remplir|completer|renseigner)) (?:a|au|aux|par) (?:l |la |le |les )?"
_A_L_ACHETEUR = re.compile(rf"{_PARTIE}(?:administration|acheteur|pouvoir adjudicateur|maitre d ouvrage|maitrise d ouvrage|personne publique|collectivite|commune)\b")
_AU_CANDIDAT = re.compile(rf"{_PARTIE}(?:prestataire|candidat|titulaire|entreprise|soumissionnaire|operateur|fournisseur)s?\b|^je soussignee?\b")
# « ARTICLE 7 – SIGNATURE DU CANDIDAT », après les comptes des cotraitants
_SIGNATURE_DU_CANDIDAT = re.compile(r"^(?:article )?(?:\w{1,3} )?signature (?:du candidat|du titulaire|du soumissionnaire|de l entreprise)$")
# « Agissant pour mon propre compte ou pour le compte de … / Mandataire du groupement solidaire / Dont le siège est : » : il parle encore de lui
_A_QUEL_TITRE = re.compile(r"^(?:agissant )?(?:(?:en )?(?:tant que|qualite de) )?mandataire (?:du|d un|solidaire)\b")
_L_UN_OU_L_AUTRE = re.compile(r"\bpropre compte ou (?:au nom et )?pour (?:le )?compte de(?: la societe| l entreprise)?$")
# « Agissant ☐ pour mon compte », puis « ☐ pour le compte de : …… » : la même question, sur deux lignes
_D_UN_AUTRE = re.compile(r"^(?:agissant )?pour le compte de(?: la societe)?$")
# « Vous êtes une entreprise individuelle », « Vous êtes une société (ou un groupement d'intérêt économique) », « Vous êtes un groupement
# d'opérateurs économiques » : trois rubriques, l'entreprise ne remplit que la sienne
_VOUS_ETES = re.compile(r"^(?:\w{1,2} )?(?:si )?vous (?:etes|repondez|candidatez|soumissionnez)(?: en tant que?)? (?:une? |qu une? )?(?:"
                        r"(?P<personne>(?:entreprise|entrepreneur) individuel(?:le)?|personne physique|artisan\b)|"
                        r"(?P<societe>societe|personne morale)|(?P<groupement>groupement)(?! d interet economique)|(?P<autre>sous ?traitant))")
_TITRE = re.compile(r"^(?:article|chapitre|annexe|section) (?:n )?(?:\d|[a-z]\b)")
_ANNEXE = re.compile(r"^annexe\b")
# Sous « ANNEXE N° 1 » : « à renseigner par les entrepreneurs candidatant en groupement », « en cas de groupement conjoint »
_EN_GROUPEMENT = re.compile(r"\b(?:en (?:cas de )?groupement|membres du groupement|par cotraitants?|des cotraitants)\b")
_PERSONNE = re.compile(r"\b(?:propre compte|nom personnel|(?:operateur|entrepreneur) individuel)\b")
_SOCIETE = re.compile(r"\b(?:engage la societe|(?:pour le )?compte de la societe|au nom de la societe)\b")


# ── Ce qu'elle attend ─────────────────────────────────────────────────────────

# Les mots d'un libellé, du plus précis au plus vague. Tout ce qui reste après eux doit être un mot de liaison : sinon la ligne demande autre chose.
_DEMANDES = tuple((cle, re.compile(rf"\b(?:{motif})\b")) for cle, motif in (
    ("nom+adresse", r"nom et adresse (?:de l entreprise|de la societe|du candidat|du titulaire|du soumissionnaire)"),
    ("nom+siret", r"nom et (?:n |no |numero )?(?:de )?siret (?:de l entreprise|de la societe|du candidat|du titulaire|du soumissionnaire)"),
    ("courriel", r"adresses? (?:electroniques?|(?:e )?mails?|courriels?)|courriers? electroniques?|courriels?|e ?mails?|mels?|mails?"),
    ("telephone", r"telephones?(?: (?:et|ou) (?:de )?(?:telecopies?|fax|portables?|mobiles?))?|tel(?: (?:et |ou )?(?:fixe|portable|mobile|fax))?"),
    ("cp_ville", r"code postal (?:et |ou )?(?:ville|commune|localite)|cp (?:et )?ville"),
    ("cp", r"code postal|cp"),
    ("siret", r"identite d etablissement siret|siret"),
    ("siren", r"siren"),
    ("tva", r"tva(?: intra ?communautaire)?|identification intra ?communautaire"),
    ("ape", r"(?:naf|ape)(?: (?:ou )?(?:ape|naf))?|activites? economiques? principales?"),
    ("capital", r"capital(?: social)?"),
    ("rcs", r"registre du commerce(?: et des societes)?|rcs|registre professionnel"),
    ("forme", r"(?:forme|statut|nature) juridique"),
    ("adresse", r"domiciliee?(?: e)? a|^adresses? professionnelles?|adresses?(?: postales?)?(?: et (?:du )?siege social)?|siege social|siege"),
    ("signataire", r"madame (?:ou )?monsieur|monsieur (?:ou )?madame|soussignee?s?(?: e)?|noms? (?:et )?prenoms?|prenoms? (?:et )?noms?|represente(?: e|e)? par|signataire|m (?:ou )?mme|"
                   r"(?:personne )?habilitee? a signer"),
    ("qualite", r"qualites?|fonctions?"),
    ("nom", r"raisons?(?: sociales?)? (?:ou|et) denominations? sociales?|raisons? sociales?|denominations?(?: sociales?)?|noms? commerci(?:al|aux)|nom (?:de l entreprise|de la societe|du candidat|"
            r"du titulaire|du soumissionnaire)"),
    ("ville", r"ville|commune|localite|bureau distributeur"),
    ("prenom", r"prenoms?"),
    ("nom_de_famille", r"noms?"),
))
_LIAISON = frozenset("""de du des d la le les l et ou a au aux en n no numero numeros complet complete exact sociale social postale agissant ayant son sa ses
    pour compte unite etablissement qui executera prestation prestations candidat individuel membre groupement titulaire contractant soumissionnaire
    entreprise societe operateur activite economique code principal e s je nous immatricule immatriculee immatriculation inscrit inscrite inscription sur un
    renseignements civilite engage personne marche legal representant est concernant identite sous dont""".split())
_A_VOUS = re.compile(r"\bvotre (?:(entreprise|societe)\b)?")
_EPELE = re.compile(r"\b(?:s i r e [tn]|r c s|a p e|n a f|t v a)\b")
_NOMMEE = re.compile(r"^(?:(?:l |la |je |j )?(?:atteste|certifie) que )?(?:representant(?:e)? (?:legale? )?(?:de )?)?(?:de )?(?:l |la |m )?(?:entreprise|societe)$")
# « Désignation du signataire du marché : …… » sur la page de garde : l'engagement, plus loin, attend le sien
_EN_GARDE = re.compile(r"^(?:designation|identite) du signataire(?: du marche| du contrat)?$")
_LA_SOCIETE = re.compile(r"(?:^|(?<=,))[^,]*\b(?:soci[ée]t[ée]|entreprise)\s*$", re.IGNORECASE)
_DES_MOTS = re.compile(r"[^\W\d_]{2}")
_SON_POUVOIR = re.compile(r"\bhabilitee?s?(?: e)? a engager (?:le candidat|la societe|l entreprise|le groupement)\b|(?<=signataire) de l acte d engagement\b")
_BLOC = re.compile(r"^indiquer le nom commercial et la denomination sociale du (?:candidat|soumissionnaire|titulaire|contractant)\b")
_SI_DIFFERENTE = re.compile(r"\bsi (?:elle est |il est )?differente?\b")


def _demandees(libelle: str) -> tuple[str, ...]:
    """Ce qu'un libellé attend : « Nom commercial et dénomination sociale » dit la raison sociale. Vide : autre chose que l'identité."""
    libelle = re.split(r",? à défaut\b", libelle)[0]
    dehors = cr.cle_de(re.sub(r"\([^)]*\)?|\[[^\]]*\]?", " ", libelle))
    dedans = cr.cle_de(" ".join(re.findall(r"\(([^)]*)", libelle)))
    en_plus = re.match(r"[^(]*\((?:\+|et |avec )([^)]*)", libelle)
    dehors = _EPELE.sub(lambda m: m[0].replace(" ", ""), dehors)                         # « N° S.I.R.E.T. »
    dehors = _A_VOUS.sub(lambda m: {"entreprise": "l entreprise", "societe": "la societe", None: ""}[m[1]], dehors)     # « Nom de votre entreprise »
    if _L_UN_OU_L_AUTRE.search(dehors) or _D_UN_AUTRE.match(dehors):
        return ("nom_si_societe",)
    if not dehors or len(dehors) > 260 or _PERSONNE.search(dehors) or _SI_DIFFERENTE.search(dedans) and "siege" in dehors and "postale" not in dehors:
        return ()
    if _AUTRE.search(_LUI_SEUL_OU_NON.sub(" ", dehors)):
        return ()
    dehors = re.sub(r"^(?:\d+|[a-z]\d?) (?=\w{2})(?!mme|ou )", "", dehors)               # « C1 - », « 2. »
    if re.search(r"\bengage la societe$|\b(?:au nom et pour|pour le nom et) le compte de(?: la societe| l entreprise)?$", dehors):
        return ("nom_dans_la_phrase",)
    if _EN_GARDE.match(dehors):
        return ("signataire_en_garde",)
    if _NOMMEE.match(dehors):
        return ("nom",)
    if re.search(r"\b(?:rcs|commerce|societes) (?:de|a)$", dehors):
        return ("greffe",)
    if re.search(r"^(?:et )?(?:immatriculee? )?sous le (?:n|no|numero)$", dehors):
        return ("siren",)
    cles, reste = _lire(_SON_POUVOIR.sub(" ", dehors))
    if not cles and dedans:
        cles, reste = _lire(dedans)[0], reste
    if not cles or any(mot not in _LIAISON and not mot.isdigit() for mot in reste.split()):
        return ()
    if "nom" in cles or "signataire" in cles:
        cles = [c for c in cles if c not in ("nom_de_famille", "prenom")]
    if "nom" in cles and "signataire" not in cles:
        cles = [c for c in cles if c != "qualite"]
    if en_plus:                                                                          # « Nom de l'entreprise (+ SIRET) »
        cles += [c for c in _lire(cr.cle_de(en_plus[1]))[0] if c in ("siret", "siren", "adresse") and c not in cles]
    return tuple(cles)


def _lire(libelle: str) -> tuple[list[str], str]:
    trouvees = []
    for cle, motif in _DEMANDES:
        if (m := motif.search(libelle)):
            trouvees.extend((m.start(), c) for c in cle.split("+"))
            libelle = motif.sub(lambda m: " " * len(m.group(0)), libelle)
    return [cle for _ou, cle in sorted(trouvees, key=lambda t: t[0])], libelle


# ── Les places d'un formulaire ────────────────────────────────────────────────

# Une place à remplir : des points, des tirets, « […] », les blancs d'un champ de formulaire, une tabulation.
_PLACE = re.compile(r"(?:[ \xa0]*(?:\[[\s.…]*\]|[.…_‥·⋅]{3,}|…|_{2,}|[\u2002\u2003]{2,}|[ \xa0]{6,}|\t))+")
_POINTS = re.compile(r"\[[\s.…]*\]|[.…_‥·⋅]{3,}+(?:\s*+[.…_‥·⋅]{3,}+)*+|…+|_{2,}|[\u2002\u2003]{2,}|[ \xa0]{6,}")
_RENVOI, _NOTE = re.compile(r"\w\s*(\*{1,4})\s*:?\s*$"), re.compile(r"\s*(\*{1,4})\s*[^\W\d_]")
_INVITE = re.compile(r"^\s*(?:cliquez|appuyez)\b[^\n]{0,60}\btexte\.?\s*$", re.I)
_ENTRE_CROCHETS = re.compile(r"\[([^\[\]\n]{3,60})\]")
_SOUSSIGNE = re.compile(r"(?i)\bsoussignée?s?(?:\(e\))?[\s,]*$")
_TABLE = re.compile(r"(?i)^(?:toc|tm)\s?\d$")
_OCCUPEE = tuple(qn(f"w:{nom}") for nom in ("drawing", "pict", "object", "sym", "checkBox"))
_SUR_LA_BASE = re.compile(r"(?i)\bengage la soci[ée]t[ée](?: *:)?(\s*)(?=sur la base)")


@dataclass
class _Champ:
    cles: tuple[str, ...]
    paragraphe: object
    debut: int = 0
    fin: int = 0                    # les signes que la valeur remplace
    bloc: bool = False              # la valeur va sous le paragraphe, sur ses propres lignes
    precis: bool = True             # une vraie place (des points, une case), pas une simple fin de ligne
    suite: str = ""                 # ce que l'acheteur écrit juste après
    signature: bool = False         # la case du signataire, dans le tableau des signatures
    phrase: bool = False            # « la société … atteste » : son nom, redit au fil du texte


@dataclass
class _Ligne:
    cle: str
    champs: list[_Champ] = field(default_factory=list)
    points: Optional[tuple] = None          # (paragraphe, début, fin) d'une ligne qui n'est qu'une place
    renvoi: str = ""                        # « Représenté par** : » renvoie à « ** Prénom, nom et fonction. », qui porte les mêmes étoiles


def _lignes(corps) -> Iterator[_Ligne]:
    for el in cr._corps(corps):
        if el.tag == _P:
            yield from _du_paragraphe(el)
        else:
            for tr in el.iter(_TR):
                if tr.getparent() is el:
                    yield from _de_la_rangee(tr)


def _au_dessous(lignes: list[_Ligne]) -> list[_Ligne]:
    """« Nom et adresse de l'entreprise : », et les points à la ligne suivante : la valeur va sur les points."""
    for ligne, suivante in zip(lignes, lignes[1:]):
        if ligne.champs and not ligne.champs[-1].precis and suivante.points is not None and not suivante.champs:
            p, debut, fin = suivante.points
            ligne.champs[-1] = replace(ligne.champs[-1], paragraphe=p, debut=debut, fin=fin, precis=True, suite="")
    return lignes


def _de_la_rangee(tr) -> Iterator[_Ligne]:
    """« Adresse | …… » : la case vide attend ce que dit la précédente. Une rangée où deux intitulés se suivent est un en-tête,
    sauf si une case a ses propres places : « Adresse professionnelle | Adresse : …… Ville : …… »."""
    cellules = cr._cellules(tr)
    vides = [_vide(tc) for tc in cellules]
    en_tete = any(not a and not b for a, b in zip(vides, vides[1:]))
    if en_tete:
        dedans = [lignes for lignes in map(list, map(_lignes, cellules)) if any(c.precis for l in lignes for c in l.champs)]
        yield from chain.from_iterable(dedans) if dedans else _signature(tr, cellules)
        return
    for rang, (tc, vide) in enumerate(zip(cellules, vides)):
        if vide:
            continue
        cases = [_demandees(_ecrit(tc))] if rang + 1 < len(cellules) and vides[rang + 1] else [()]
        if cases[0]:
            place = next(cellules[rang + 1].iter(_P))
            yield _Ligne(cr.cle_de(_ecrit(tc)), [_Champ(cases[0], place, 0, len(_vue(place)[0]))], renvoi=m[1] if (m := _RENVOI.search(_ecrit(tc))) else "")
        else:
            yield from _lignes(tc)


def _signature(tr, cellules) -> Iterator[_Ligne]:
    """« Nom, prénom et qualité du signataire | Lieu et date de signature | Signature » : la case du dessous. « (vide) | Signataire | Interlocuteur
    du maître d'ouvrage », au-dessus de « Nom | … | … » : la première colonne à remplir, la seule que Synorix écrit, est celle du signataire."""
    yield _Ligne(cr.cle_de(" ".join(_ecrit(tc) for tc in (cellules[1:2] if _vide(cellules[0]) else cellules))))
    suivante = tr.getnext()
    dessous = cr._cellules(suivante) if suivante is not None and suivante.tag == _TR else []
    if len(dessous) != len(cellules) or not _vide(dessous[0]) or "signature" not in cr.cle_de(_ecrit(cellules[-1])):
        return
    if (cles := _demandees(_ecrit(cellules[0]))) and set(cles) <= _PAR_LE_SIGNATAIRE:
        place = next(dessous[0].iter(_P))
        yield _Ligne("", [_Champ(cles, place, 0, len(_vue(place)[0]), signature=True)])


def _ecrit(tc) -> str:
    return " ".join(_vue(p)[0] for p in tc.iter(_P))


def _vide(tc) -> bool:
    texte = _ecrit(tc)
    return next(tc.iter(*_OCCUPEE), None) is None and (cr._rien(_PLACE.sub("", texte).replace("\n", "")) or bool(_INVITE.match(texte)))


def _de_la_table(p) -> bool:
    """« A.2 - Signataire du marché : ........ 3 » : une ligne de la table des matières ne se remplit pas."""
    style = p.find(f"{qn('w:pPr')}/{qn('w:pStyle')}")
    return (style is not None and bool(_TABLE.match(style.get(qn("w:val"), "")))
            or any(lien.get(qn("w:anchor"), "").startswith("_Toc") for lien in p.iter(qn("w:hyperlink"))))


def _du_paragraphe(p) -> Iterator[_Ligne]:
    texte, _signes = _vue(p)
    if not texte.strip() or _de_la_table(p):
        return
    debut = 0
    for bout in texte.split("\n"):
        if bout.strip():
            seuls = _POINTS.fullmatch(bout.strip())
            depart = debut + len(bout) - len(bout.lstrip())
            yield _Ligne(cr.cle_de(bout), list(_du_bout(p, bout, debut)), (p, depart, depart + len(bout.strip())) if seuls else None, m[1] if (m := _NOTE.match(bout)) else "")
        debut += len(bout) + 1


def _du_bout(p, texte: str, decalage: int) -> Iterator[_Champ]:
    """Les places d'une ligne, chacune avec le libellé qui la précède : « Code postal : ……… Ville : ……… »."""
    if _BLOC.match(cr.cle_de(texte)):
        yield _Champ(("nom", "adresse", "courriel", "telephone", "siret"), p, bloc=True)
        return
    if m := _SUR_LA_BASE.search(texte):
        blancs = len(m[1]) > 2                                               # un blanc de chaque côté de la valeur
        yield _Champ(("nom_dans_la_phrase",), p, decalage + (m.start(1) + 1 if blancs else m.end()), decalage + m.end() - blancs,
                     precis=blancs, suite="" if blancs else " ")
        return
    for m in _ENTRE_CROCHETS.finditer(texte):                               # « Nous, [Nom du candidat], souhaitons… »
        if (cles := _demandees(m[1])) and _DES_MOTS.search(texte[m.end():]):
            yield _Champ(cles, p, decalage + m.start(), decalage + m.end(), suite=texte[m.end():], phrase=cles == ("nom",))
    avant = 0
    for m in _PLACE.finditer(texte):
        if "\t" in m.group(0) and re.match(r"[ \xa0]*:\s*$", texte[m.end():]):
            continue                                                         # « au SIRET sous le n° →→ : » : la valeur suit les deux-points
        if m[0] in ("…", "...") and texte[m.end():m.end() + 1] == ")" and texte[m.start() - 1:m.start()].isalnum():
            continue                                                         # « (SA, EI, EURL…) » : des exemples
        libelle, points = texte[avant:m.start()], _POINTS.search(m.group(0))
        phrase = bool(points and (dit := _LA_SOCIETE.search(libelle[-80:])) and _DES_MOTS.search(texte, m.end(), m.end() + 80) and _NOMMEE.match(cr.cle_de(dit[0])))
        libelle = dit[0] if phrase else libelle
        avant = m.end()
        au_bout = not texte[m.end():].strip()
        if not (points or au_bout or libelle.rstrip().endswith(":") or _SOUSSIGNE.search(libelle)) or not (cles := _demandees(libelle)):
            continue
        if points:
            yield _Champ(cles, p, decalage + m.start() + points.start(), decalage + m.start() + points.end(), suite=texte[m.end():], phrase=phrase)
        else:
            yield _Champ(cles, p, decalage + m.start(), decalage + m.end(), suite=texte[m.end():], precis=False)
    libelle = texte[avant:].rstrip()
    if libelle.endswith(":") and (cles := _demandees(libelle)):
        yield _Champ(cles, p, decalage + avant + len(libelle), decalage + len(texte), precis=False)


def _suivie_de_cases(p) -> bool:
    return any(cases_word.cases(suivant) for suivant in islice(p.itersiblings(_P), 3))


# ── Remplir ───────────────────────────────────────────────────────────────────

def _remplir(lignes: list[_Ligne], identite: Mapping[str, str], attestation: bool) -> tuple[set[str], set[str]]:
    """(les clés écrites, celles que le formulaire demande)."""
    ecritures, ecrits, demandes = _a_ecrire(lignes, identite, attestation)
    for _rang, champ, valeurs in reversed(ecritures):                        # de la fin au début : une valeur ne décale pas les places qui la précèdent
        _ecrire(champ, valeurs)
    return ecrits, demandes


def _selon_les_notes(lignes: list[_Ligne]) -> None:
    """Ce que la note de bas de formulaire demande en plus : la fonction du signataire."""
    notes = {l.renvoi: l.cle for l in lignes if l.renvoi and not l.champs}
    for ligne in lignes:
        for rang, champ in enumerate(ligne.champs if ligne.renvoi else ()):
            if champ.cles == ("signataire",) and re.search(r"\b(?:fonctions?|qualites?)\b", notes.get(ligne.renvoi, "")):
                ligne.champs[rang] = replace(champ, cles=("signataire", "qualite"))


_Ecritures = list[tuple[int, _Champ, list[tuple[str, str]]]]                 # le rang de la ligne, sa place, et (clé, valeur) à y écrire


def _a_ecrire(lignes: list[_Ligne], identite: Mapping[str, str], attestation: bool) -> tuple[_Ecritures, set[str], set[str]]:
    _selon_les_notes(lignes)
    rubriques = _hors_de_sa_rubrique(lignes, identite.get("personne_physique"))
    fermees = _a_l_autre_statut(lignes, identite.get("personne_physique")) if rubriques is None else set()
    a_d_autres = _annexes_du_groupement(lignes) | (rubriques or set())
    ecrits: set[str] = set()
    demandes: set[str] = {"forme"} if rubriques and identite.get("personne_physique") is None else set()
    ecritures: _Ecritures = []
    candidat = clos = signe = a_l_acheteur = False
    lui = -9                                                                 # la dernière ligne où l'entreprise se nomme
    for i, ligne in enumerate(lignes):
        if _AU_CANDIDAT.search(ligne.cle):
            candidat = candidat or a_l_acheteur
            a_l_acheteur = False
        elif _A_L_ACHETEUR.search(ligne.cle):
            a_l_acheteur = True
        elif _SIGNATURE_DU_CANDIDAT.search(ligne.cle):
            candidat, clos = True, False
        if a_l_acheteur or i in a_d_autres or i - lui <= 3 and _A_QUEL_TITRE.match(ligne.cle):
            continue
        champs = [c for c in ligne.champs if not (attestation and set(c.cles) & _PAR_LE_SIGNATAIRE)]
        if not champs:
            if _IDENTITE.search(ligne.cle):
                candidat = True
            elif _AUTRE.search(ligne.cle):
                clos, candidat = clos or candidat and len(ecrits - _PAR_LE_SIGNATAIRE) > 2, False
            elif _CANDIDAT.search(ligne.cle):
                candidat = True
            continue
        if i in fermees:
            demandes |= {"forme"} if identite.get("personne_physique") is None else set()     # sans elle, on ne sait pas quelles lignes sont les siennes
            continue
        for champ in champs:
            cles = _precisees(champ, lignes, i)
            if set(cles) & {"nom", "nom_dans_la_phrase"} or "signataire" in cles and _CANDIDAT.search(ligne.cle):
                candidat = candidat or not clos and bool(not _AUTRE.search(_LUI_SEUL_OU_NON.sub(" ", ligne.cle)) or _JE_LE_REPRESENTE.match(ligne.cle))
            ouvert = not clos or "registre professionnel" in ligne.cle      # la rubrique E1 du DC2, après ses cas particuliers
            redit = any(c.phrase for c in champs) and not _AUTRE.search(ligne.cle)        # « La société …, représentée par … »
            if not candidat or not cles or (signe if champ.signature else not ouvert or set(cles) <= ecrits and not redit):
                continue
            signe = signe or champ.signature
            if set(cles) <= {"qualite"} and "signataire" not in ecrits and identite.get("signataire"):
                continue
            if cles == ("forme",) and not champ.precis and _suivie_de_cases(champ.paragraphe):     # elle se coche, dessous
                continue
            if ligne.cle.startswith("adresse professionnelle") and "nom" not in ecrits:            # celle du signataire ; la société se nomme plus bas
                continue
            if champ.bloc and any(not c.bloc and set(c.cles) & {"nom", "adresse"} for l in lignes[i + 1:i + 4] for c in l.champs):
                continue
            demandes |= set(cles)
            lui = i if set(cles) & {"signataire", "nom_si_societe"} else lui
            valeurs = [(cle, valeur) for cle in cles if (valeur := _valeur(cle, champ, lignes, i, identite))]
            if valeurs:
                ecritures.append((i, champ, valeurs))
                ecrits |= {cle for cle, _valeur_ecrite in valeurs}
                if "prenom" in ecrits or "nom_de_famille" in ecrits:
                    ecrits.add("signataire")
    return ecritures, ecrits, demandes


# « A - Identification de l'acheteur », « B - Objet de la consultation » : les deux premières rubriques des DC1 et DC2 du ministère. Leur
# contenu se recopie de l'avis ; l'acheteur qui les a remplies n'y revoit que son texte.
_RUBRIQUE = re.compile(r"^\s*[A-Z]\d?\s*[-–—.]\s*\S")
_RUBRIQUES = (("acheteur", re.compile(r"^a identification (?:de l acheteur|du pouvoir adjudicateur)\b")), ("objet", re.compile(r"^b objet (?:de la consultation|du marche)\b")))
# Du DC1, puis de l'acte d'engagement (« au(x) lot(s) n° : », « concerne le lot n°…… », « uniquement au lot(s) suivant(s) : »). Où l'acheteur dit quelle offre il accepte, rien.
_LE_LOT = re.compile(r"(?i)\bpour le lot n[°o]\s*(?=[.…_]++\s*ou les lots\b)|\b(?:concerne le|au|aux|au\(x\)) lots?(?:\(s\))? (?:n[°o]s?\s*:?|suivants?(?:\(s\))?\s*:)\s*(?=[.…_]{2}|$)")
# « applicable au lot n° …… – ……… » : la seconde place est celle de l'intitulé.
_TIRET = re.compile(r"\s*[-–—:]\s*")
# « Lot concerné : ……… », « LOT : », « Intitulé et n° du lot : ……… », seul sur sa ligne : le numéro et l'intitulé, ou celui des deux qu'elle nomme.
_LIGNE_DU_LOT = re.compile(r"(?i)^\s*(?:(?P<dit>(?:intitulé|désignation|nom|objet|numéro|n[°o])(?: (?:et|ou) (?:l['’]|le )?(?:intitulé|désignation|nom|objet|numéro|n[°o]))?) du )?"
                           r"lot(?: concern[ée])?\s*:\s*")
# « Lot n° ………… », seul sur sa ligne : la page de garde. L'engagement, plus loin, attend le sien.
_LOT_EN_GARDE, _GARDE = re.compile(r"(?i)^\s*lot n[°o]\s*:?\s*(?=[.…_]{4})"), "lot de la page de garde"
_NUMERO_DU_LOT, _NOM_DU_LOT = re.compile(r"(?i)\b(?:numéro|n[°o](?!m))"), re.compile(r"(?i)\b(?:intitulé|désignation|nom|objet)\b")
_INTITULE_DU_LOT = re.compile(r"^indiquer l intitule du (?:ou des )?lots?\b")
_TOUS_LES_LOTS = re.compile(r"^(?:(?:a|pour) )?tous les lots(?: (?:du|de la) (?:marche|procedure|consultation).*)?$")
_UN_LOT, _DES_LOTS_EN_GENERAL = re.compile(r"\blots?\b"), re.compile(r"\b(?:alloti\w*|lots (?:distincts|separes)|chaque lot)\b")
_REPONSE_DE_L_ACHETEUR = re.compile(r"(?i)\b(?:accept|attribu|retenu|notifi)")


def _le_marche(corps, marche: Mapping[str, str]) -> set[str]:
    ecrits = set()
    paragraphes = [(p, _vue(p)[0]) for p in islice(corps.iter(_P), _LIGNES_MAX)]
    for i, (p, texte) in enumerate(paragraphes):
        cle = cr.cle_de(texte)
        for quoi, titre in _RUBRIQUES:
            if marche.get(quoi) and quoi not in ecrits and titre.match(cle):
                dessous = list(takewhile(lambda vu: not _RUBRIQUE.match(vu[1]), paragraphes[i + 1:i + 12]))
                consignes = [p for p, t in dessous if re.fullmatch(r"\s*[(\[].*[)\]]\.?\s*", t, re.S)]
                if consignes and all(cr._rien(t) or p in consignes for p, t in dessous):
                    du_lot = quoi == "objet" and any("lot concerne" in cr.cle_de(t) for _, t in dessous)       # « (préciser l'objet du marché et du lot concerné…) »
                    _dessous(consignes[-1], [marche[quoi], *([_nom_entier(marche)] if du_lot and marche.get("lot") else [])])
                    ecrits.add(quoi)
        if marche.get("lot") and not _REPONSE_DE_L_ACHETEUR.search(texte):
            ecrits |= _le_lot(p, texte, marche, ecrits, paragraphes[max(0, i - 8):i], paragraphes[i + 1:i + 9])
    if marche.get("lot") and not ecrits & {"lot", _GARDE} and cases_word.cocher_le_lot(paragraphes, marche["lot"], _a_l_acheteur):
        ecrits.add("lot")
    return ecrits - {_GARDE} | {"lot"} if _GARDE in ecrits else ecrits


def _dit_un_lot(document, nom: str) -> bool:
    """L'acte nomme-t-il un lot, ou en laisse-t-il la place ? « Le marché est alloti en 10 lots distincts » n'en nomme aucun. Dans le doute, oui."""
    corps = [document.element.body, *(bout._element for s in document.sections for bout in (s.header, s.footer, s.first_page_header))]
    cles = (cr.cle_de(_vue(p)[0]) for partie in corps for p in islice(partie.iter(_P), _LIGNES_MAX))
    intitule = cr.cle_de(nom)
    return any((_UN_LOT.search(cle) and not _DES_LOTS_EN_GENERAL.search(cle)) or len(intitule) > 5 and intitule in cle for cle in cles)


def _nom_entier(marche: Mapping[str, str]) -> str:
    return f"Lot {marche['lot']}" + (f" – {marche['nom_du_lot']}" if marche.get("nom_du_lot") else "")


def _le_lot(p, texte: str, marche: Mapping[str, str], ecrits: set[str], dessus: list, dessous: list) -> set[str]:
    """Le numéro du lot, une fois ; l'intitulé partout où une place l'attend (à côté du numéro, ou sous « Indiquer l'intitulé du ou des lots… »)."""
    numero, nom = marche["lot"], marche.get("nom_du_lot", "")
    if m := _LE_LOT.search(texte):
        points = _POINTS.match(texte, m.end())
        tiret = points and nom and _TIRET.match(texte, points.end())
        place = tiret and _POINTS.match(texte, tiret.end())
        if not place and ("lot" in ecrits or not points and m.end() != len(texte)):
            return set()
        if "lot" not in ecrits and re.search(rf"(?i)\blot\s*n\s?[°o]\s*0*{re.escape(numero)}(?!\w)", texte[:m.start()]):      # « au lot n°07 ou aux lots n°…… »
            _cocher_le_lot(p, [q for q, t in dessus + dessous if _TOUS_LES_LOTS.match(cr.cle_de(t))])
            return {"lot"}
        if place:
            _poser(_Champ(("nom_du_lot",), p, *place.span()), nom)
        _poser(_Champ(("lot",), p, m.end(), points.end() if points else m.end()), numero)
        if "lot" not in ecrits:
            _cocher_le_lot(p, [q for q, t in dessus + dessous if _TOUS_LES_LOTS.match(cr.cle_de(t))])
        return {"lot", "nom_du_lot"} if place else {"lot"}
    if not ecrits & {"lot", _GARDE} and (m := _LOT_EN_GARDE.match(texte)):
        points = _POINTS.match(texte, m.end())
        if points and not texte[points.end():].strip(" ."):
            _poser(_Champ(("lot",), p, m.end(), points.end()), numero)
            return {_GARDE}
    vide_dessous = not dessous or cr._rien(dessous[0][1])
    if nom and "lot" in ecrits and vide_dessous and _INTITULE_DU_LOT.match(cr.cle_de(texte)):
        _dessous(p, [_nom_entier(marche)])
        return {"nom_du_lot"}
    if "lot" not in ecrits and (m := _LIGNE_DU_LOT.match(texte)) and next(p.iterancestors(qn("w:tc")), None) is None:
        points = _POINTS.match(texte, m.end())
        if points and not texte[points.end():].strip(" .") or m.end() == len(texte) and vide_dessous:
            dit = m["dit"] or ""
            voulus = {cle: valeur for cle, valeur, mot in (("lot", numero, _NUMERO_DU_LOT), ("nom_du_lot", nom, _NOM_DU_LOT)) if valeur and (not dit or mot.search(dit))}
            if voulus:
                _poser(_Champ(tuple(voulus), p, m.end(), len(texte)), " – ".join(voulus.values()))
            return set(voulus)
    return set()


def _a_l_acheteur(texte: str) -> bool:
    return bool(_REPONSE_DE_L_ACHETEUR.search(texte) or _A_L_ACHETEUR.search(cr.cle_de(texte)))


def _cocher_le_lot(du_lot, de_tous: list) -> None:
    """La case de la ligne où le numéro du lot vient d'être écrit : « ☐ au lot n°12 ». « ☒ à tous les lots », coché d'avance dans la trame,
    engagerait l'entreprise sur les lots auxquels elle ne répond pas : cette coche-là s'en va."""
    if len(cases_word.cases(du_lot)) != 1:
        return
    for case in [c for p in de_tous for c in cases_word.cases(p) if c.tag != _T and cases_word.cochee(c)]:
        cases_word.cocher(case, False)
    cases_word.cocher(cases_word.cases(du_lot)[0])


_ANNUELS = (("ca", re.compile(r"chiffres? d affaires? global")), ("effectifs", re.compile(r"effectifs? moyens?(?: annuels?)?(?: de (?:l entreprise|la societe))?$")))
_QUE_L_UNITE = re.compile(r"[\s.…_]*(?:€|euros?)(?: *H\.?T\.?)?\s*$", re.I)       # « ……… € » : le montant a son unité, qui s'en va avec les points


def _par_exercice(corps, identite: Mapping[str, str]) -> tuple[set[str], set[str]]:
    """« Chiffre d'affaires global | … | … | … » (DC2, F1), « Effectifs moyens | … | … | … », une case par exercice : la valeur et son année, du
    plus ancien au plus récent."""
    ecrits: set[str] = set()
    demandes: set[str] = set()
    for tr in islice(corps.iter(_TR), _LIGNES_MAX):
        libelle, *cases = cr._cellules(tr) or [None]
        cle = next((cle for cle, motif in _ANNUELS if cases and cle not in demandes and motif.match(cr.cle_de(_ecrit(libelle)))), None)
        if not cle or not all(_vide(tc) or _QUE_L_UNITE.match(_ecrit(tc)) for tc in cases):
            continue
        demandes.add(cle)
        for tc, valeur in zip(cases, filter(None, identite.get(cle, "").split("\n"))):
            place = next(tc.iter(_P))
            _poser(_Champ((cle,), place, 0, len(_vue(place)[0])), valeur)
            ecrits.add(cle)
    return ecrits, demandes


def _hors_de_sa_rubrique(lignes: list[_Ligne], personne: Optional[str]) -> Optional[set[int]]:
    """« Vous êtes une entreprise individuelle », « Vous êtes une société », « Vous êtes un groupement d'opérateurs économiques » : les lignes
    des rubriques qui ne sont pas la sienne. Sans sa forme juridique, toutes. None : le formulaire n'a pas ces rubriques."""
    titres = [(i, m.lastgroup) for i, l in enumerate(lignes) if not l.champs and (m := _VOUS_ETES.match(l.cle))]
    if len({nom for _i, nom in titres}) < 2:
        return None
    sienne = "" if personne is None else "personne" if personne else "societe"
    fermees: set[int] = set()
    for (debut, nom), (suivant, _nom) in zip(titres, [*titres[1:], (len(lignes), "")]):
        fin = next((i for i in range(debut + 1, suivant) if _TITRE.match(lignes[i].cle)), suivant)
        fermees |= set(range(debut, fin)) if nom != sienne else set()
    return fermees


def _annexes_du_groupement(lignes: list[_Ligne]) -> set[int]:
    """« ANNEXE N° 1 – Opérateurs économiques membres du groupement » : qui répond seul n'y écrit rien, pas même son SIRET."""
    titres = [i for i, l in enumerate(lignes) if not l.champs and _ANNEXE.match(l.cle)]
    dedans: set[int] = set()
    for debut, suivant in zip(titres, [*titres[1:], len(lignes)]):
        if any(_EN_GROUPEMENT.search(l.cle) for l in lignes[debut:min(debut + 3, suivant)]):
            dedans |= set(range(debut, suivant))
    return dedans


def _a_l_autre_statut(lignes: list[_Ligne], personne: Optional[str]) -> set[int]:
    """« ☐ m'engage pour mon propre compte : … ☐ engage la société : … », chacun ses lignes : celles de l'autre statut restent vides."""
    propre = next((i for i, l in enumerate(lignes) if _PERSONNE.search(l.cle) and not _L_UN_OU_L_AUTRE.search(l.cle)), None)
    societe = next((i for i, l in enumerate(lignes) if _SOCIETE.search(l.cle)), None)
    if propre is None or societe is None:
        return set()
    phrase = {i for i, l in enumerate(lignes) if personne and any(c.cles == ("nom_dans_la_phrase",) for c in l.champs)}
    signataires = [next((i - k for k in (1, 2) if i >= k and any("signataire" in c.cles for c in lignes[i - k].champs)), i) for i in (propre, societe)]
    if signataires[0] != propre and signataires[1] != societe and signataires[0] != signataires[1]:
        propre, societe = signataires                                        # chaque statut a son « Je soussigné »
    premier, second = sorted((propre, societe))
    entre = range(premier if lignes[premier].champs else premier + 1, second)
    if not any(lignes[i].champs for i in entre):
        return phrase                                                        # les deux cases, puis les mêmes lignes pour tous
    if personne is None:
        return set(range(premier, len(lignes)))
    return phrase if (premier == propre) == bool(personne) else phrase | set(range(premier, second))


def _precisees(champ: _Champ, lignes: list[_Ligne], i: int) -> tuple[str, ...]:
    """« Nom : » seul est celui de la personne quand son prénom ou sa qualité suit, celui de la société quand c'est une adresse. « Nom du
    signataire : », puis « Prénom : » : son nom de famille. « Atteste que l'entreprise : », puis « Nom de l'entreprise : » : la seconde ligne."""
    if "nom" in champ.cles and not champ.bloc and not champ.phrase and any("nom" in c.cles for l in lignes[i + 1:i + 4] for c in l.champs):
        return ()
    suivantes = [c.cles for l in lignes[i + 1:i + 3] for c in l.champs]
    if champ.cles != ("nom_de_famille",):
        return ("nom_de_famille",) if champ.cles == ("signataire",) and ("prenom",) in suivantes[:1] else champ.cles
    if any("prenom" in c.cles for l in lignes[max(i - 1, 0):i + 3] for c in l.champs):
        return champ.cles
    suite = suivantes[0] if suivantes else ()
    return ("signataire",) if "qualite" in suite else ("nom",) if set(suite) & {"adresse", "siret", "forme"} else ()


def _valeur(cle: str, champ: _Champ, lignes: list[_Ligne], i: int, identite: Mapping[str, str]) -> str:
    if cle == "nom_dans_la_phrase":
        return identite.get("nom", "")
    if cle == "nom_si_societe":                                              # sans la forme juridique, on ne sait pas pour le compte de qui
        return identite.get("nom", "") if identite.get("personne_physique") == "" else ""
    if cle == "signataire_en_garde":
        return identite.get("signataire", "")
    voisins = {c for l in lignes[max(i - 1, 0):i + 6] for autre in l.champs for c in autre.cles}
    if cle == "adresse":
        separee = voisins & {"cp", "cp_ville"} and identite.get("voie")
        return identite["voie"] if separee else identite.get("adresse", "")
    if cle == "cp_ville" or cle == "cp" and "ville" not in voisins:          # « Code postal » seul : la ville n'a pas d'autre place
        return " ".join(x for x in (identite.get("cp"), identite.get("ville")) if x)
    if cle == "capital" and re.match(r"\s*(?:€|euros?\b)", champ.suite):
        return identite.get("capital", "").removesuffix(" €")
    return identite.get(cle, "")


def _ecrire(champ: _Champ, valeurs: list[tuple[str, str]]) -> None:
    if champ.bloc:
        _dessous(champ.paragraphe, [f"{_EN_TETE[cle]} : {valeur}" if cle in _EN_TETE else valeur for cle, valeur in valeurs])
    else:
        _poser(champ, ", ".join(valeur for _cle, valeur in valeurs))


_CORPS_MIN = 20                 # dix points, en demi-points
_EN_TETE = {"courriel": "Adresse électronique", "telephone": "Téléphone", "siret": "SIRET"}


def _vue(p) -> tuple[str, list]:
    """(le texte du paragraphe, pour chaque signe l'élément qui le porte et son rang dedans), sans ce qu'une zone de texte y ajoute."""
    texte, signes = [], []
    for el in p.iter(_T, _TAB, *_SAUTS):
        run = el.getparent()
        if run.tag != _R or next(run.iterancestors(_P)) is not p:
            continue
        ecrit = (el.text or "") if el.tag == _T else "\t" if el.tag == _TAB else "\n"
        texte.append(ecrit)
        signes.extend((el, k) for k in range(len(ecrit)))
    return "".join(texte), signes


def _poser(champ: _Champ, valeur: str) -> None:
    """La valeur à la place des points ; ou à la suite du libellé, au premier taquet s'il n'est pas une ligne de points."""
    p = champ.paragraphe
    texte, signes = _vue(p)
    place = signes[champ.debut:champ.fin]
    tabulations = [el for el, _k in place if el.tag == _TAB]
    lettres = [(el, k) for el, k in place if el.tag == _T]
    if champ.precis and lettres:
        for tab in tabulations:
            tab.getparent().remove(tab)
        premier, rang = lettres[0]
        for el in dict.fromkeys(el for el, _k in lettres):
            pris = {k for e, k in lettres if e is el}
            garde = "".join(c for k, c in enumerate(el.text) if k not in pris)
            if el is premier and champ.debut and texte[champ.debut - 1].isalnum():              # « La société… atteste »
                valeur = f" {valeur}"
            if el is premier and texte[champ.fin:champ.fin + 1].isalnum():                      # « la société ……sur la base de son offre »
                valeur = f"{valeur} "
            el.text = garde[:rang] + valeur + garde[rang:] if el is premier else garde
            el.set(_ESPACE, "preserve")
        _sans_marque(premier.getparent())
        _sans_invite(p)
        return
    avant = signes[champ.debut - 1][0] if champ.debut else None
    colle = bool(champ.debut) and texte[champ.debut - 1] not in " \xa0\t\n"
    suivie = bool(champ.suite.strip())                                       # « Téléphone : →→ Fax : » : le dernier taquet reste devant ce qui suit
    if tabulations and not _ligne_de_points(p) and not (suivie and len(tabulations) == 1):
        avant, colle = tabulations[0], False
        for tab in tabulations[1:-1] if suivie else tabulations[1:]:
            tab.getparent().remove(tab)
    _inserer(p, avant, (" " if colle else "") + valeur + (" " if champ.suite == " " else ""), champ.debut - 1)


def _inserer(p, avant, valeur: str, rang: int) -> None:
    """Un run neuf, dans la police de ce qui précède, sans son gras. Au milieu d'un texte, la valeur s'y glisse."""
    if avant is not None and avant.tag == _T:
        k = next(k for j, (el, k) in enumerate(_vue(p)[1]) if j == rang)
        if avant.text[k + 1:].strip():
            avant.text = avant.text[:k + 1] + valeur + avant.text[k + 1:].lstrip()
            avant.set(_ESPACE, "preserve")
            return
        avant.text = avant.text[:k + 1]
    run = _run(valeur, avant.getparent().find(_RPR) if avant is not None else p.find(f"{qn('w:pPr')}/{_RPR}"))
    if avant is None:
        p.append(run)
        return
    porteur = avant.getparent()
    porteur.addnext(run)
    suite = list(avant.itersiblings())
    if any(el.tag in (_T, _TAB, *_SAUTS) for el in suite):                   # ce qui suivait dans le même run passe après la valeur
        reste = OxmlElement("w:r")
        if (proprietes := porteur.find(_RPR)) is not None:
            reste.append(deepcopy(proprietes))
        reste.extend(suite)
        run.addnext(reste)


def _run(texte: str, proprietes) -> object:
    run = OxmlElement("w:r")
    if proprietes is not None:
        run.append(deepcopy(proprietes))
        _sans_marque(run, gras=True)
    t = OxmlElement("w:t")
    t.set(_ESPACE, "preserve")
    t.text = texte
    run.append(t)
    return run


_MARQUES = tuple(qn(f"w:{nom}") for nom in ("rStyle", "i", "iCs", "color", "highlight", "shd", "vanish", "u", "caps", "smallCaps"))


def _sans_marque(run, gras: bool = False) -> None:
    """Le gris, l'italique ou le surligné qui marquent une place à remplir s'en vont avec elle."""
    proprietes = run.find(_RPR)
    if proprietes is None:
        return
    for el in list(proprietes):
        if el.tag in _MARQUES or gras and el.tag in (qn("w:b"), qn("w:bCs")):
            proprietes.remove(el)


def _sans_invite(p) -> None:
    """« Cliquez ici pour entrer du texte » : Word effacerait la valeur au premier clic s'il la prenait encore pour son invite."""
    for proprietes in (s for sdt in p.iterancestors(qn("w:sdt")) for s in sdt.iterfind(qn("w:sdtPr"))):
        for el in proprietes.findall(qn("w:showingPlcHdr")):
            proprietes.remove(el)
    for sdt in p.iter(qn("w:sdt")):
        for el in sdt.findall(f"{qn('w:sdtPr')}/{qn('w:showingPlcHdr')}"):
            el.getparent().remove(el)


def _ligne_de_points(p) -> bool:
    """Ses taquets dessinent eux-mêmes les points : la valeur s'écrit avant."""
    return any(tab.get(qn("w:leader")) not in (None, "none") for tab in p.iterfind(f"{qn('w:pPr')}/{qn('w:tabs')}/{_TAB}"))


def _dessous(p, lignes: list[str]) -> None:
    """Sous la consigne « [Indiquer le nom commercial…] », les renseignements à raison d'un par ligne, à la place du blanc qui la suit."""
    neuf = OxmlElement("w:p")
    if (proprietes := p.find(qn("w:pPr"))) is not None:
        neuf.append(deepcopy(proprietes))
        for el in [el for el in neuf[0] if el.tag in (qn("w:numPr"), qn("w:sectPr"), qn("w:pStyle"))]:
            neuf[0].remove(el)
    else:
        neuf.append(OxmlElement("w:pPr"))
    for el in neuf[0].findall(qn("w:jc")):
        neuf[0].remove(el)
    for retrait in neuf[0].findall(qn("w:ind")):                             # le retrait négatif de la consigne sortirait de la marge
        for cote in ("hanging", "firstLine"):
            retrait.attrib.pop(qn(f"w:{cote}"), None)
    gauche = OxmlElement("w:jc")                                             # justifiée, chaque ligne s'étirerait sur toute la largeur
    gauche.set(qn("w:val"), "left")
    neuf[0].append(gauche)
    modele = next((r.find(_RPR) for r in p.iter(_R) if r.find(_RPR) is not None), None)
    for rang, ligne in enumerate(lignes):
        run = _run(ligne, modele)
        for taille in run.iter(qn("w:sz"), qn("w:szCs")):                    # une consigne est souvent en tout petit
            taille.set(qn("w:val"), str(max(int(float(taille.get(qn("w:val"), "0"))), _CORPS_MIN)))
        if rang:
            run.insert(len(run) - 1, OxmlElement("w:br"))
        neuf.append(run)
    p.addnext(neuf)
    blanc = neuf.getnext()
    if blanc is not None and blanc.tag == _P and not _vue(blanc)[0] and all(el.tag == _RPR for r in blanc.iter(_R) for el in r) \
            and next(blanc.iter(qn("w:sectPr"), qn("w:bookmarkStart"), qn("w:bookmarkEnd")), None) is None:
        blanc.getparent().remove(blanc)


# ── L'identité de l'entreprise ────────────────────────────────────────────────

_ADRESSE = re.compile(r"(?s)^(?P<voie>.+?)[\s,;–-]+(?P<cp>\d{5})\s+(?P<ville>[^\d,\n][^,\n]*?)(?:[\s,]+france)?\s*$", re.I)
_ENTREPRENEUR = re.compile(r"\b(?:entrepreneur individuel|entreprise individuelle|ei|eirl|micro entreprise|auto entrepreneur|artisan commercant|artisan|"
                           r"personne physique)\b")


def identite_de(*, nom: str, siret: str = "", adresse: str = "", forme: str = "", capital: Optional[int] = None, greffe: str = "", ape: str = "",
                courriel: str = "", telephone: str = "", dirigeant: str = "", fonction: str = "",
                chiffre_affaires: Iterable[tuple[str, str]] = (), effectifs: Iterable[tuple[str, int]] = ()) -> dict[str, str]:
    """Ce que l'entreprise écrit dans un formulaire, à partir de « Mon entreprise ». Une clé vide est un renseignement à donner."""
    chiffres = re.sub(r"\D", "", siret)
    siren = f"{chiffres[:3]} {chiffres[3:6]} {chiffres[6:9]}" if len(chiffres) == 14 else ""
    adresse = " ".join(adresse.split())[:400]
    decoupee = _ADRESSE.match(adresse)
    prenom, famille = _separer(dirigeant)
    statut = cr.cle_de(forme)
    personne = bool(_ENTREPRENEUR.search(statut))
    # le numéro de TVA d'une société française se calcule sur son SIREN ; un entrepreneur individuel peut ne pas en avoir
    tva = f"FR{(12 + 3 * (int(chiffres[:9]) % 97)) % 97:02d} {siren}" if siren and statut and not personne else ""
    return {
        "nom": nom.strip(), "forme": forme.strip(), "adresse": adresse, "courriel": courriel.strip(), "telephone": telephone.strip(),
        "siret": f"{siren} {chiffres[9:]}" if siren else "", "siren": siren, "ape": ape.strip(), "tva": tva,
        "rcs": f"RCS {greffe.strip()} {siren}".strip() if greffe.strip() and siren else "", "greffe": greffe.strip(),
        "capital": f"{capital:,} €".replace(",", " ") if capital else "",
        **({"voie": decoupee["voie"].strip(" ,"), "cp": decoupee["cp"], "ville": decoupee["ville"].strip()} if decoupee else {}),
        "signataire": " ".join(dirigeant.split()), "qualite": fonction.strip(), "prenom": prenom, "nom_de_famille": famille,
        "ca": "\n".join(f"{montant} ({annee})" for annee, montant in sorted(chiffre_affaires)[-3:]),
        "effectifs": "\n".join(f"{n} ({annee})" for annee, n in sorted(effectifs)[-3:]),
        **({"personne_physique": "oui" if personne else ""} if statut else {}),
    }


def _separer(nom_complet: str) -> tuple[str, str]:
    """(prénom, nom) : « Jean DUPONT », « DUPONT Jean », « Jean Dupont ». Deux chaînes vides dès qu'on hésite."""
    mots = nom_complet.split()
    grands = [m for m in mots if len(m) > 1 and m.isupper()]
    if grands and len(grands) < len(mots) and (mots[:len(grands)] == grands or mots[-len(grands):] == grands):
        return " ".join(m for m in mots if m not in grands), " ".join(grands)
    return (mots[0], mots[1]) if len(mots) == 2 and not grands else ("", "")


# Assez pour que chaque place du modèle se désigne ; rien n'en est jamais écrit.
_UNE_ENTREPRISE = identite_de(nom="Entreprise", siret="73282932000074", adresse="1 rue du Port 29200 Brest", forme="SARL", courriel="a@exemple.fr",
                              telephone="02 00 00 00 00", dirigeant="Anne DUPONT", fonction="Gérante")
# Ni capital, ni registre du commerce, ni TVA : un artisan ou une micro-entreprise n'en a pas.
_DE_TOUTE_ENTREPRISE = frozenset({"nom", "nom_dans_la_phrase", "nom_si_societe", "siret", "siren", "forme", "adresse", "cp", "ville", "cp_ville",
                                  "signataire", "prenom", "nom_de_famille", "qualite", "courriel", "telephone"})
