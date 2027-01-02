"""
Typologie déterministe des pièces d'un dossier de candidature BTP (0 € API).

Chaque exigence documentaire (catégorie candidature/offre) dit elle-même la pièce
qu'elle demande, quand et à quelle condition : l'analyse l'a lu dans le dossier
(``services/pieces_demandees.py``). Une exigence qui n'en dit rien (analyse
d'avant la migration 0052, oubli de l'IA) est classée par règles de mots-clés —
mapping issu de la skill *conformite-candidature*. Dans les deux cas, la pièce
est de l'un de 4 groupes métier :

  • ``fournir``   — pièce à uploader / lier au coffre-fort (attestations,
    assurances, KBIS, qualifications, références…) → matching coffre, ✓/⚠️/✗ ;
  • ``completer`` — formulaire à compléter (DC1, DC2, AE, DC4,
    déclaration sur l'honneur, attestation de visite) → flux « compléter » ;
  • ``synorix``   — produit PAR Synorix (mémoire technique) → jalon informatif,
    jamais demandé en upload ;
  • ``workflow``  — géré par un workflow dédié (DPGF/BPU/DQE) → téléchargement,
    remplissage, ré-upload (C12).

Les *non-pièces* — instructions de dépôt, format/nommage, modalités de
signature, chiffrage, contenu du mémoire (moyens/environnement/méthodo),
renvois réglementaires — sont EXCLUES et loggées : elles vivent à l'analyse et
nourrissent la génération, mais n'encombrent pas la checklist d'upload.

Priorité d'évaluation des règles : la première règle qui matche gagne. L'ordre encode le
métier — les non-pièces « fortes » d'abord, puis les formulaires, le workflow,
le mémoire, les pièces du coffre, enfin les exclusions « faibles » de contenu
(atteintes seulement si aucune pièce concrète n'a matché), et par défaut le
groupe ``fournir`` avec libellé brut (jamais perdu).
"""
from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass, field, replace
from typing import Optional

from services import mots_cles, notes_remises
from services import pieces_demandees as demandees
from services.cahiers_acheteur import CAHIER, a_signer, types_demandes
from services.equipe_dossier import HABILITATIONS, PERSONNELLES, PROFESSIONNELLE, habilitations_citees, intitule_du_certificat
from services.notes_remises import EXTRAIT
from services.signature_demandee import a_rendre_signee, extrait_exige_signature
from services.texte_libre import abreger

logger = logging.getLogger(__name__)

# Le type des pièces que le client ajoute lui-même (`services/pieces_ajoutees.py`), selon le côté de l'archive où elles partent.
AJOUTEES = {"candidature": "ajout_candidature", "offre": "ajout_offre"}

DOCUMENT_GROUPS = ("fournir", "completer", "synorix", "workflow")


@dataclass
class Classification:
    group: Optional[str]          # 'fournir'|'completer'|'synorix'|'workflow' ou None si exclu
    canonical_type: str           # type de pièce physique (clé de consolidation)
    label: str                    # libellé métier lisible
    excluded: bool = False
    exclude_reason: str = ""
    quand: Optional[str] = None   # ce que l'analyse a lu : 'depot'|'attribution', None si elle n'en dit rien
    si: Optional[str] = None      # sa condition (pieces_demandees.CONDITIONS)


_REFERENCES = "attestation_travaux"           # la période que le règlement demande s'ajoute à son nom
_MEMOIRE = "memoire_technique"
_BILANS = "bilans"
_PLANNING = "planning"
_NOM_DU_PLANNING = re.compile(r"(?:planning|calendrier)(?! propose)[ a-z'’]{0,40}$")

# Une règle = (action, canonical_type, label_ou_raison, [mots-clés]).
#   action ∈ {"exclude", "fournir", "completer", "synorix", "workflow"}
# ÉVALUÉES DANS L'ORDRE — la première qui matche gagne.
_RULES: list[tuple[str, str, str, list[str]]] = [

    # ── 1. NON-PIÈCES « fortes » (aucune pièce nommée) ──────────────────────
    ("exclude", "depot", "Modalité de dépôt / transmission (procédural)", [
        "avant la date et heure limites", "transmettre la candidature et l'offre avant",
        "voie dematerialisee", "voie dématérialisée", "deposer l'offre", "déposer l'offre",
        "plateforme", "profil acheteur", "achatpublic", "copie de sauvegarde", "cle usb",
        "clé usb", "demande de renseignements", "adresser toute demande",
    ]),
    ("exclude", "format", "Format / nommage / sécurité du fichier (procédural)", [
        "formats acceptes", "formats acceptés", "formats de fichiers", "format non conforme",
        "nommer les dossiers", "convention de nommage", "anti-virus", "antivirus",
        "chiffrement de l'offre", "assurer le chiffrement",
    ]),
    ("exclude", "signature", "Modalité de signature (procédural)", [
        "signer les candidatures et offres", "certificat de signature",
        "signature electronique avancee", "signature électronique avancée",
        "signature manuscrite scannee", "signature manuscrite scannée",
    ]),
    ("exclude", "chiffrage", "Chiffrage / prix (hors périmètre Synorix)", [
        "chiffrer", "prestations supplementaires eventuelles", "prestations supplémentaires éventuelles",
        "(pse)", "sous-detail", "sous-détail", "sous detail des prix",
    ]),
    ("exclude", "reglementaire", "Renvoi réglementaire générique", [
        "articles r.2143-6", "r.2143-6 et suivants", "pieces prevues aux articles",
        "pièces prévues aux articles",
    ]),
    ("exclude", "variante", "Variante (conditionnel, hors checklist)", [
        "en cas de variante", "presenter la variante", "présenter la variante",
    ]),
    ("exclude", "memoire_content", "Contenu à intégrer au mémoire (nourrit la génération)", [
        "integrer dans le memoire", "intégrer dans le mémoire", "dans le memoire technique un tableau",
        "dans le mémoire technique un tableau", "dans le memoire technique les cv",
        "dans le mémoire technique les cv",
    ]),

    # ── 2. FORMULAIRES à compléter ─────────────────────────────────────────
    ("completer", "attestation_visite", "Attestation de visite du site",
        ["visite des lieux", "visite du site", "attestation de visite", "visite obligatoire"]),
    ("completer", "dc1", "Lettre de candidature (DC1)",
        ["dc1", "lettre de candidature"]),
    ("completer", "dc2", "Déclaration du candidat (DC2)",
        ["dc2", "declaration du candidat", "déclaration du candidat"]),
    ("completer", "dc4", "Déclaration de sous-traitance (DC4)",
        ["dc4", "declaration de sous-traitance", "déclaration de sous-traitance",
         "declarations de sous-traitance", "déclarations de sous-traitance"]),
    ("completer", "declaration_honneur", "Déclaration sur l'honneur",
        ["declaration sur l'honneur", "déclaration sur l'honneur"]),
    ("completer", "acte_engagement", "Acte d'engagement (AE)",
        ["acte d'engagement", "acte d engagement", "ae/attri", "attri1",
         "cadre d'acte d'engagement", "ae valant"]),

    # ── 3. WORKFLOW dédié (DPGF/BPU/DQE) ────────────────────────────────────
    ("workflow", "dpgf", "Décomposition du prix global et forfaitaire (DPGF)",
        ["dpgf", "decomposition du prix global", "décomposition du prix global"]),
    ("workflow", "bpu", "Bordereau des prix unitaires (BPU)",
        ["bpu", "bordereau des prix"]),
    ("workflow", "dqe", "Détail quantitatif estimatif (DQE)",
        ["dqe", "detail quantitatif", "détail quantitatif"]),

    # ── 4. PRODUIT PAR SYNORIX (jalon) ──────────────────────────────────────
    ("synorix", "memoire_technique", "Mémoire technique",
        ["memoire technique", "mémoire technique", "memoire methodologique",
         "mémoire méthodologique", "memoire justificatif", "mémoire justificatif",
         "note methodologique", "note méthodologique", "remettre un memoire",
         "remettre un mémoire", "fournir un memoire", "fournir un mémoire",
         "produire un memoire", "produire un mémoire"]),
    ("synorix", "planning", "Planning prévisionnel",
        ["planning previsionnel", "planning prévisionnel", "planning d'execution",
         "planning d'exécution", "calendrier previsionnel", "calendrier prévisionnel"]),

    # ── 5. PIÈCES À FOURNIR (coffre-fort) — AVANT les exclusions faibles ─────
    ("fournir", "urssaf", "Attestation de vigilance URSSAF",
        ["urssaf", "attestation de vigilance"]),
    ("fournir", "fiscal", "Attestation de régularité fiscale",
        ["fiscale", "regularite fiscale", "régularité fiscale", "attestation fiscale",
         "certificats fiscaux", "dgfip", "impots", "impôts"]),
    ("fournir", "decennale", "Attestation d'assurance décennale",
        ["decennale", "décennale"]),
    ("fournir", "rc_civile", "Attestation d'assurance RC professionnelle",
        ["responsabilite civile", "responsabilité civile", "rc professionnelle", "rc pro",
         "assurance rc", "risques professionnels", "declaration appropriee de banques",
         "déclaration appropriée de banques", "preuve d'une assurance"]),
    ("fournir", "pro_btp", "Attestation Pro BTP", ["pro btp", "pro-btp"]),
    ("fournir", "cibtp", "Attestation CIBTP", ["cibtp", "ci-btp", "conges payes btp", "congés payés btp"]),
    ("fournir", "qualibat_rge", "Certificats de qualification professionnelle",
        ["qualibat", "rge", "reconnu garant", "certificats de qualification",
         "certificat de qualification", "qualifications professionnelles",
         "certificats de qualifications"]),
    ("fournir", "caces", "CACES", ["caces"]),
    ("fournir", "amiante_ss4", "Attestation de formation à l'amiante (sous-section 4)",
        ["amiante ss4", "ss4 amiante", "amiante sous-section"]),
    ("fournir", "chiffre_affaires", "Chiffre d'affaires (3 derniers exercices)",
        ["chiffre d'affaires", "ca des", "ca global", "capacite financiere", "capacité financière"]),
    ("fournir", "effectifs", "Déclaration des effectifs",
        ["effectifs", "declaration d'effectif", "déclaration d'effectif",
         "declaration des effectifs", "déclaration des effectifs", "personnel d'encadrement"]),
    ("fournir", _REFERENCES, "Références de travaux",
        ["references chantiers", "références chantiers", "references travaux", "références travaux",
         "liste des travaux", "attestations de bonne execution", "attestations de bonne exécution",
         "attestation de bonne execution", "attestation de bonne exécution", "travaux executes",
         "travaux exécutés"]),
    ("fournir", _BILANS, "Bilans ou extraits de bilans", ["bilans", "extrait de bilan"]),
    # lue par l'analyse ; sans elle, une exigence de moyens nourrit le mémoire (règles 6)
    ("fournir", "moyens_materiels", "Déclaration de l’outillage, du matériel et de l’équipement technique", []),
    ("fournir", "kbis", "Extrait Kbis", ["kbis", "registre du commerce"]),
    ("fournir", "organigramme_doc", "Organigramme de l'entreprise", ["organigramme"]),
    ("fournir", "dume", "DUME", ["dume"]),
    ("fournir", "pouvoir", "Pouvoir / habilitation à signer",
        ["le pouvoir", "un pouvoir", "du pouvoir", "les pouvoirs", "des pouvoirs", "pouvoir de", "pouvoirs de", "pouvoir du",
         "delegation de pouvoir", "délégation de pouvoir", "habilitation a signer", "habilitation à signer", "habilite a signer",
         "habilité à signer", "acte d'habilitation", "habilitation du mandataire"]),
    ("fournir", "rib", "RIB", ["rib", "releve d'identite bancaire", "relevé d'identité bancaire"]),

    # ── 6. EXCLUSIONS « faibles » (contenu) — seulement si rien n'a matché ───
    ("exclude", "memoire_content", "Contenu du mémoire (moyens / environnement / méthodo)", [
        "gestion environnementale", "mesures de gestion environnementale",
        "outillage", "materiel et l'equipement", "matériel et l'équipement",
        "equipement technique", "équipement technique", "moyens materiels", "moyens matériels",
        "mode operatoire", "mode opératoire", "methodologie d'execution", "méthodologie d'exécution",
    ]),
    # V2 — obligations qui naissent pendant l'exécution du marché ou à l'agrément d'un sous-traitant : pas des
    # pièces de l'offre. Après les pièces du coffre : « tous les six mois, l'attestation URSSAF » reste une pièce.
    ("exclude", "obligation_execution", "Obligation d'exécution du marché (pas une pièce à joindre à l'offre)", [
        "tous les 6 mois", "tous les six mois", "jusqu'a la fin du marche", "jusqu'a la fin de l'execution",
        "sous-traitant de second rang", "sous-traitants de second rang", "sous-traitant de rang 2",
        "sous-traitants de rang 2", "detachant des salaries", "declaration de detachement",
    ]),
    ("exclude", "execution_doc", "Document d'exécution (PAQ / PPSPS / SOGED)", [
        "plan d'assurance qualite", "plan d'assurance qualité", "paq",
        "ppsps", "soged", "plan de retrait",
    ]),
]


def _norm(text: str) -> str:
    """Minuscule, sans accents — pour un matching de mots-clés robuste."""
    s = unicodedata.normalize("NFKD", (text or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    # espaces normalisés (les retours à la ligne du DCE cassent les mots-clés)
    return re.sub(r"\s+", " ", s)


_DES_BILANS = re.compile(r"^(?!.*\bchiffres? d.affaires\b).*\bbilans?\b")
# Les mêmes, rangés parmi les pièces sans code ; « bilans thermiques », « bilan des émissions de gaz à effet de serre » en sont d'autres.
_BILANS_COMPTABLES = re.compile(r"^(?:l[ea]s? |des )?(?:(?:extraits? (?:de |des ))?bilans\b|bilans? (?:comptables?|financiers?|(?:ou|et) (?:l[ea]s? |leurs? )?extraits?)\b)"
                                r"(?!.*\b(?:gaz|carbone|emissions?|therm|energ|puissance|electri|hydr|environnement|soci(?:al|aux)))")
_COPIE = re.compile(r"^(?:une |la |les )?(?:photo)?copies? (?:de la |des |du |de l['’]|de |d['’])(?:votre |vos |leurs? )?", re.I)
_CERTIFICATS_MAX = 480                 # signes, sous les 490 que garde la ligne de la liste
_QUALIFICATION = "qualibat_rge"        # plusieurs certificats tiennent sur cette ligne : elle porte leurs noms

# Type de pièce → (groupe, libellé) : la même ligne pour une pièce que le règlement cite et pour une trame qu'il ne cite pas.
PIECES = {ctype: (action, label) for action, ctype, label, _mots in _RULES if action != "exclude"}

# Les mots-clés des règles sont eux-mêmes normalisés une fois au chargement.
_NORM_RULES = [
    (action, ctype, label, mots_cles.motif(map(_norm, keywords)))
    for (action, ctype, label, keywords) in _RULES if keywords
]


_RAISON_ENGAGEMENT = "Engagement du candidat (pas une pièce à joindre)"
# Verbes par lesquels un dossier demande de remettre quelque chose (forme normalisée, sans accents).
_VERBE_REMISE = re.compile(
    r"\b(?:joindre|joignez|fournir|fournissez|produire|produisez|remettre|remettez"
    r"|adresser|adressez|transmettre|transmettez)\b"
)


def classify_requirement(text: str) -> Classification:
    """Classe une exigence documentaire. Jamais d'exception, jamais None inattendu."""
    norm = _norm(text)
    for action, ctype, label, mots in _NORM_RULES:
        if mots.search(norm):
            if action == "exclude":
                return Classification(group=None, canonical_type=ctype, label=label,
                                      excluded=True, exclude_reason=label)
            return Classification(group=action, canonical_type=ctype, label=label)
    # Aucune règle ne reconnaît la pièce. Le dossier ne la demande comme pièce que s'il dit de la
    # remettre (R17) : sinon c'est un engagement du candidat (validité de l'offre, solidarité,
    # exactitude des renseignements, langue…), exclu de la liste des pièces mais jamais perdu
    # (il reste dans les exigences de l'analyse).
    if not _VERBE_REMISE.search(norm):
        return Classification(group=None, canonical_type="engagement", label=_RAISON_ENGAGEMENT,
                              excluded=True, exclude_reason=_RAISON_ENGAGEMENT)
    # Pièce demandée, mais inconnue de la typologie : à fournir, libellé brut — jamais perdu.
    return Classification(group="fournir", canonical_type="autre", label=abreger(text, 120))


# Les pièces d'une autre entreprise tiennent en une ligne : elles ne sont pas au coffre-fort, et ne comptent que si le cas se présente.
_POUR_UN_TIERS = {
    demandees.SOUS_TRAITANCE: Classification("completer", "dc4", "Déclaration de sous-traitance (DC4) et pièces du sous-traitant"),
    demandees.GROUPEMENT: Classification("fournir", "autre", "Groupement : pouvoirs et pièces de chaque membre"),
    demandees.CAPACITES_TIERS: Classification("fournir", "autre", "Engagement et pièces de l’entreprise dont vous utilisez les moyens"),
}
_RAISON_CONSIGNE = "Consigne ou engagement (pas une pièce à remettre)"
# Un règlement peut ne nommer une pièce que par son sigle : la ligne dit aussi ce qu'il abrège.
_EN_TOUTES_LETTRES = {"SOSED": "Schéma d’organisation et de suivi de l’élimination des déchets (SOSED)",
                      "SOGED": "Schéma d’organisation et de gestion des déchets (SOGED)",
                      "SOPAQ": "Schéma organisationnel du plan d’assurance qualité (SOPAQ)",
                      "SOPRE": "Schéma organisationnel du plan de respect de l’environnement (SOPRE)"}

_NOMBRES = {"deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "dix": 10}
_PERIODE = re.compile(rf"\b(\d{{1,2}}|{'|'.join(_NOMBRES)}) ?(?:\( ?\d{{1,2}} ?\) )?derni\w+ (?:annees|ans|exercices)\b"
                      rf"|\bmoins de (\d{{1,2}}|{'|'.join(_NOMBRES)}) (?:\( ?\d{{1,2}} ?\) )?ans\b")


def _periode(*textes: Optional[str]) -> str:
    """« au cours des trois dernières années » → « (3 dernières années) » ; rien quand le règlement ne le dit pas."""
    trouve = _PERIODE.search(_norm(" ".join(t for t in textes if t)))
    dit = (trouve.group(1) or trouve.group(2)) if trouve else ""
    combien = _NOMBRES.get(dit) or int(dit or 0)
    return f" ({combien} dernières années)" if combien > 1 else ""


# « Attestation d'assurance garantie décennale », sans plus : celle de l'entreprise. Celle « du fabricant » est une autre pièce.
_RC, _DECENNALE = r"(?:responsabilite civile|rc)(?: (?:professionnelle|pro|exploitation|generale))?", r"(?:(?:garantie|responsabilite|rc) (?:civile )?)?decennale"
_ASSURANCES_NOMMEES = tuple((code, re.compile(rf"(?:une |l['’])?(?:attestations?|polices?|certificats?)(?: (?:d['’]|de l['’]|de ))?\s?(?:assurances? )?(?:de |en |pour )?(?:la )?{motif}"))
                            for code, motif in (("rc_civile", _RC), ("decennale", _DECENNALE)))

_DECOMPOSITION = re.compile(r"(?:la )?decomposition (?:detaillee )?(?:du |des )?prix (?:global(?: et)? )?forfaitaires?(?: \(?d\.?p\.?g\.?f\.?\)?| ou (?:un )?devis(?: detaille)?| par ouvrages?| detaillee)*")

# « Devis détaillé distinguant les deux bâtiments » : le détail de son prix, sous ce nom. Ni le « devis descriptif », qui est un cahier, ni un « devis de maintenance ».
_DEVIS = re.compile(r"(?:un |le |son |votre )?devis(?! descriptifs?\b(?! (?:et )?(?:quanti|esti)))(?: (?:detaillee?s?|quantitatif|estimatif|descriptif|chiffre|complet|global|forfaitaire|et|de la societe|de l['’]entreprise)|-estimatif)*"
                    r"(?: ?[(,:].*| (?:distinguant|separ\w+|par|pour les? lots?|du lot|sur le cadre|repondant) ?.*)?")


_UN_CERTIFICAT = re.compile(r"(?:habilitations?|attestations?|certifi\w+|cartes?|autorisations?|titres?|formations?|qualifications?|permis)\b")


def _habilitation(nom: Optional[str]) -> Optional[str]:
    """« Habilitation AIPR ou équivalent » → « aipr » : l'habilitation d'une personne que cette pièce prouve. None pour un certificat de
    l'entreprise, ou pour plusieurs habilitations à la fois."""
    citees = set() if PROFESSIONNELLE.search(nom or "") else habilitations_citees(nom or "").keys()
    dit = _norm(_COPIE.sub("", nom or ""))
    if len(citees) != 1 or not citees <= PERSONNELLES or not _UN_CERTIFICAT.match(dit):
        return None
    return None if "amiante_ss3" in citees and dit.startswith("certifi") else next(iter(citees))     # le retrait d'amiante certifie l'entreprise


def classer(exigence) -> Classification:
    """La pièce que demande une exigence : celle que l'analyse y a lue, à défaut celle que trouvent les mots-clés."""
    texte, piece = getattr(exigence, "exigence_text", None) or "", getattr(exigence, "piece", None)
    if not isinstance(piece, dict) or not piece.get("type"):
        return classify_requirement(texte)
    if piece["type"] == demandees.AUCUNE:
        return Classification(None, demandees.AUCUNE, _RAISON_CONSIGNE, excluded=True, exclude_reason=_RAISON_CONSIGNE)
    type_, moment = demandees.CODES.get(piece["type"], "autre"), {"quand": piece.get("quand") or demandees.DEPOT, "si": piece.get("si")}
    tiers = _POUR_UN_TIERS.get(moment["si"])
    if tiers and type_ != "dc4":
        return replace(tiers, **moment)
    if type_ == "autre" and _BILANS_COMPTABLES.search(_norm(piece.get("nom"))):
        type_ = "chiffre_affaires"                      # le code que l'IA donne d'ordinaire aux bilans
    if type_ == "autre" and _DECOMPOSITION.fullmatch(_norm(piece.get("nom"))):
        type_ = "dpgf"                                  # « La décomposition détaillée du prix global et forfaitaire ou devis »
    if type_ == "autre":
        type_ = next((code for code, motif in _ASSURANCES_NOMMEES if motif.fullmatch(_norm(piece.get("nom")))), type_)
    if type_ == _MEMOIRE and _NOM_DU_PLANNING.match(_norm(piece.get("nom"))) and a_rendre_signee(_PLANNING, getattr(exigence, "source_excerpt", None)):
        type_ = _PLANNING                               # « Transmission du planning d'exécution signé » : pour le signer, il lui faut son fichier
    if type_ == _QUALIFICATION and (personne := _habilitation(piece.get("nom"))):
        type_ = personne if personne in PIECES else "autre"     # un certificat par personne, à joindre à part de ceux de l'entreprise
    certificat = type_ == _QUALIFICATION
    if certificat and intitule_du_certificat(piece.get("nom")):
        type_ = "autre"                                 # « Aménagements paysagers - confirmé » : sa ligne, la Qualibat du coffre-fort n'y répond pas
    groupe, libelle = PIECES.get(type_, ("fournir", ""))
    if not libelle or certificat:
        nom = piece.get("nom") or libelle or abreger(texte, demandees.NOM_MAX)
        if certificat:
            nom = _COPIE.sub("", nom) or nom            # « Copie de la carte professionnelle », et « Carte professionnelle » ailleurs
        nom = _EN_TOUTES_LETTRES.get(re.sub(r"^(?i:le|un) |\.", "", nom), nom)
        libelle = nom[:1].upper() + nom[1:]
        if certificat and moment["si"] == demandees.AU_CHOIX and getattr(exigence, "priority", None) == "obligatoire":
            moment["si"] = None                         # « Qualibat 2181 ou équivalent, par tout moyen » : le certificat est au choix, pas la preuve
            libelle += "" if "equivalen" in _norm(libelle) else ", ou équivalent"
        if type_ == "autre" and not certificat and types_demandes(nom) is not None:
            groupe, type_ = "completer", CAHIER         # son fichier est dans le dossier (services/pieces_par_lot.py)
        elif type_ == "autre" and not certificat and moment["quand"] != demandees.ATTRIBUTION and moment["si"] in (None, demandees.AU_CHOIX) \
                and getattr(exigence, "category", None) != "candidature" and notes_remises.cles_de(nom):
            groupe, type_ = "synorix", EXTRAIT          # le mémoire le dit : il en donne le fichier
    elif type_ == "chiffre_affaires" and _DES_BILANS.search(_norm(piece.get("nom"))):
        type_, libelle = _BILANS, PIECES[_BILANS][1] + _periode(texte, getattr(exigence, "source_excerpt", None))
        if moment["si"] == demandees.AUTRE_CONDITION:       # « … dont l'établissement est obligatoire en vertu de la loi » : presque toute société
            libelle, moment["si"] = f"{libelle}, si la loi vous oblige à en établir", None
    elif type_ == _PLANNING and _NOM_DU_PLANNING.match(_norm(piece.get("nom"))):
        libelle = piece["nom"][:1].upper() + piece["nom"][1:]       # le fichier remis porte ce nom : celui que l'acheteur cherche
    elif type_ == _REFERENCES:
        libelle += _periode(texte, getattr(exigence, "source_excerpt", None))
    return Classification(groupe, type_, libelle, **moment)


# ─────────────────────────────────────────────────────────────────────────────
#  Plan de consolidation
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class ChecklistLine:
    scope: Optional[str]          # None (commun) | 'lotN' | 'all' (lu dans le dossier entier)
    group: str
    canonical_type: str
    label: str
    text: str                     # exigence représentative (la plus riche)
    source_excerpt: Optional[str]
    merged_count: int = 1
    # D'où l'extrait a été lu (bloc 9) : exigence d'origine, document cité, page.
    source_exigence_id: Optional[str] = None
    source_document: Optional[str] = None
    source_page: Optional[int] = None
    trame_id: Optional[str] = None      # le formulaire remis par l'acheteur (services/pieces_par_lot.py)
    quand: Optional[str] = None         # comme dans `Classification`
    si: Optional[str] = None
    demandee_par: frozenset[str] = frozenset()      # toutes les pièces qui la demandent
    du_sous_traitant: tuple[str, ...] = ()          # ce que le dossier demande de lui, en plus du DC4
    devis_accepte: bool = False                     # « … ou devis » : sans tableau de l'acheteur, l'entreprise remet le sien
    devis: Optional[str] = None                     # « Devis détaillé par bâtiment » : il n'est demandé que sous ce nom
    comprise: Optional["ChecklistLine"] = None      # la déclaration sur l'honneur que ce formulaire comprend, et que son passage ne cite pas

    @property
    def rang(self) -> tuple[bool, bool, bool]:
        """La demande la plus forte en premier : au dépôt, sans condition ; un cahier de l'acheteur, rendu signé."""
        return self.quand == demandees.ATTRIBUTION, self.si is not None, self.canonical_type == CAHIER and not a_signer(self.label, self.source_excerpt)


@dataclass
class ExcludedItem:
    text: str
    reason: str


@dataclass
class ChecklistPlan:
    lines: list[ChecklistLine] = field(default_factory=list)
    excluded: list[ExcludedItem] = field(default_factory=list)

    def summary(self) -> str:
        by_group = {g: 0 for g in DOCUMENT_GROUPS}
        for l in self.lines:
            by_group[l.group] = by_group.get(l.group, 0) + 1
        by_reason: dict[str, int] = {}
        for e in self.excluded:
            by_reason[e.reason] = by_reason.get(e.reason, 0) + 1
        mapped = sum(l.merged_count for l in self.lines)
        parts = " ".join(f"{g}={by_group[g]}" for g in DOCUMENT_GROUPS)
        excl = " ".join(f"{r}={n}" for r, n in sorted(by_reason.items()))
        return (f"{len(self.lines)} lignes ({parts}) ; "
                f"{len(self.excluded)} exclues [{excl}] ; "
                f"réconciliation mappé({mapped})+exclu({len(self.excluded)})")


# « L'acte d'engagement (document distinct de l'offre de base) » pour chaque prestation supplémentaire, chaque variante : un second fichier, que
# la ligne de l'acte d'engagement cachait.
_ACTE_A_PART = re.compile(r"actes? d.engagement(?: (?:distincts?|separes?|specifiques?|propres?|pour|de|d|des|du|a|au|aux|chaque|la|les|l|l.offre|offre|une?))*[ '’]+"
                          r"(?:(pse|prestations? supplementaires?(?: eventuelles?)?)|variantes?)(?: \(?pse\)?)?(?: n ?.? ?\d{1,2})?")
ACTE_DES_PSE, ACTE_DE_LA_VARIANTE = (f"Acte d'engagement distinct pour {quoi}" for quoi in ("les prestations supplémentaires (PSE)", "la variante"))


def _acte_a_part(exigence) -> Optional[str]:
    """Le nom de l'acte d'engagement que le règlement veut à côté de celui de l'offre de base ; None pour ce dernier."""
    piece = getattr(exigence, "piece", None)
    if not isinstance(piece, dict) or demandees.CODES.get(piece.get("type")) != "acte_engagement":
        return None
    nomme = _ACTE_A_PART.fullmatch(_norm(piece.get("nom")))
    return nomme and (ACTE_DES_PSE if nomme[1] else ACTE_DE_LA_VARIANTE)


def plan_checklist(rows, *, declaration_a_remplir: bool = False, candidature_a_remplir: bool = False) -> ChecklistPlan:
    """Classe puis consolide une liste d'exigences (ComplianceItem) en lignes de
    checklist. Consolidation par (scope, type de pièce) ; non-pièces exclues.
    Une pièce demandée plusieurs fois garde sa demande la plus forte.

    Deux passes pour respecter le tronc commun mutualisé : les pièces communes
    ('_commun' / legacy NULL) sont établies d'abord ; une pièce spécifique d'un
    lot **identique à une commune** est absorbée dans la ligne commune (jamais
    dupliquée par lot), conformément à la règle multi-lots.

    ``rows`` : itérable d'objets portant ``exigence_text``, ``lot``,
    ``source_excerpt``, ``piece``. Fonction PURE (aucune DB) — testable directement.
    ``declaration_a_remplir`` : l'acheteur joint son modèle de déclaration sur l'honneur ; ``candidature_a_remplir`` : son propre
    formulaire de candidature, qu'il demande donc à la place du DC1.
    """
    def _scope(r):
        return None if getattr(r, "lot", None) in (None, "_commun") else r.lot

    rows = list(rows)
    commun = [r for r in rows if _scope(r) is None]
    per_lot = [r for r in rows if _scope(r) is not None]
    promises = {_passage(r) for r in rows if _SELON_LE_REGLEMENT.search(_norm(getattr(r, "source_excerpt", None)))}

    actes = [r for r in rows if isinstance(p := getattr(r, "piece", None), dict) and demandees.CODES.get(p.get("type")) == "acte_engagement"]
    de_base = any(not _acte_a_part(r) for r in actes)

    plan = ChecklistPlan()
    lignes: dict[tuple, ChecklistLine] = {}

    def _ingest(r, scope):
        lue = classer(r)
        if lue.excluded:
            plan.excluded.append(ExcludedItem(text=getattr(r, "exigence_text", "") or "", reason=lue.exclude_reason))
            return
        if de_base and (a_part := _acte_a_part(r)):
            lue = replace(lue, group="fournir", canonical_type="autre", label=a_part)
        if candidature_a_remplir and lue.canonical_type in ("dc1", "dc2") and DE_L_ACHETEUR.match(_norm(nom := r.piece.get("nom") if isinstance(getattr(r, "piece", None), dict) else None)):
            lue = replace(lue, group="fournir", canonical_type="autre", label=nom)
        if lue.quand == demandees.DEPOT and getattr(r, "category", None) == "candidature" and _passage(r) in promises:
            lue = replace(lue, quand=demandees.ATTRIBUTION)       # le règlement, s'il la demande au dépôt, garde le dernier mot (`_absorber`)
        excerpt = getattr(r, "source_excerpt", None)
        ligne = ChecklistLine(
            scope=scope, group=lue.group, canonical_type=lue.canonical_type, label=lue.label,
            text=getattr(r, "exigence_text", "") or "", source_excerpt=excerpt, quand=lue.quand, si=lue.si,
            source_exigence_id=getattr(r, "id", None) if excerpt else None,
            source_document=getattr(r, "source_document", None) if excerpt else None,
            source_page=getattr(r, "source_page", None) if excerpt else None,
            demandee_par=frozenset({getattr(r, "source_document", None) or ""}), du_sous_traitant=_du_sous_traitant(r),
            devis_accepte=lue.canonical_type == "dpgf" and demandees.devis_accepte((getattr(r, "piece", None) or {}).get("nom"), excerpt),
            devis=_nom_du_devis((getattr(r, "piece", None) or {}).get("nom")) if lue.canonical_type == "dpgf" else None,
        )
        cle = _cle(lue)
        # Une pièce par lot identique à une commune est absorbée (pas de doublon).
        deja = lignes.get((None, cle)) or lignes.get((scope, cle)) if cle else None
        if deja and lue.canonical_type == "autre" and len(_annexes(deja.label) | _annexes(lue.label)) > 1:
            cle, deja = None, None                      # « Annexe 1 : attestation » et « Annexe 2 : attestation » : deux pièces
        if deja is None:
            plan.lines.append(ligne)
            if cle:
                lignes[(scope, cle)] = ligne
        else:
            _absorber(deja, ligne)

    for r in commun:
        _ingest(r, None)
    for r in per_lot:
        _ingest(r, _scope(r))
    _reunir_les_sigles(plan)
    _reunir_les_precisions(plan)
    _reunir_les_articles(plan)
    _reunir_les_assurances(plan)
    _reunir_les_habilitations(plan)
    _reunir_les_devis(plan)
    _laisser_au_memoire(plan, rows)
    _tenir_compte_des_formulaires(plan, declaration_a_remplir)
    for ligne in plan.lines:
        if ligne.canonical_type == _QUALIFICATION:
            ligne.label = _ranger_les_certificats(ligne.label)
        if ligne.du_sous_traitant:
            ligne.label = f"{PIECES['dc4'][1]}, avec les pièces du sous-traitant : {', '.join(ligne.du_sous_traitant)}"
    return plan


# « Je m'engage à produire, dans les conditions fixées au règlement de la consultation, les certificats, attestations et déclarations… » : l'acte
# d'engagement promet des pièces, il ne les demande pas avec l'offre.
_SELON_LE_REGLEMENT = re.compile(r"\bengage(?:ons)?\b.*\ba (?:produire|fournir|remettre) ?,? ?dans les conditions (?:fixees|prevues|definies) (?:au|par le|dans le) (?:reglement|rc)\b")


def _passage(exigence) -> tuple:
    return getattr(exigence, "source_document", None), getattr(exigence, "source_page", None)


_LE_SOUS_TRAITANT = re.compile(r"\s+(?:(?:du|des|de chaque|de la|engageant le|sur l['’])\s*(?:personne\s+engageant\s+le\s+)?sous-traitant.*)$", re.IGNORECASE)
_DITE_DANS_LE_DC4 = re.compile(r"(?:declarations?|attestations? sur l.honneur)\b")       # le formulaire porte déjà ses déclarations sur l'honneur


def _du_sous_traitant(exigence) -> tuple[str, ...]:
    """« RIB du sous-traitant », « Attestation URSSAF du sous-traitant » : la ligne du DC4 les nomme, sinon l'entreprise les découvre au dépôt."""
    piece = getattr(exigence, "piece", None)
    if not isinstance(piece, dict) or piece.get("si") != demandees.SOUS_TRAITANCE or piece.get("quand") == demandees.ATTRIBUTION:
        return ()
    type_, sien = demandees.CODES.get(piece.get("type"), "autre"), piece.get("nom") or ""
    if type_ in ("dc4", "declaration_honneur") or _DITE_DANS_LE_DC4.match(_norm(sien)):
        return ()
    groupe, nom = PIECES.get(type_, ("", ""))
    if not nom or groupe == "synorix":              # « CV des sous-traitants proposés », lu comme un morceau du mémoire
        nom = _LE_SOUS_TRAITANT.sub("", sien).strip()
    return (nom if re.match(r"[A-Z]{2}", nom) else nom[:1].lower() + nom[1:],) if nom else ()


def _cle(lue: Classification) -> Optional[str]:
    """Deux demandes de même clé sont la même pièce. Une pièce que seuls les mots-clés ont trouvée, sans la reconnaître, garde sa ligne."""
    if lue.canonical_type == CAHIER:
        return f"{CAHIER}:{'+'.join(types_demandes(lue.label)) or _norm(lue.label)}"
    if lue.canonical_type not in ("autre", EXTRAIT):
        return lue.canonical_type
    nom = _nom_seul(lue.label)
    commun = "ses modifications" if demandees.ses_modifications(lue.label) else next((dit for motif, dit in _LES_MEMES if motif.fullmatch(nom)), nom)
    return f"autre:{_sans_accord(commun)}" if lue.quand else None


_ANNEXE = re.compile(r"\(?\s*\bannexes?\s+(?:n\s?[°o]\s?)?(\d{1,2}|[a-z])\b(?:\s+(?:du|de la|de l'|au|a la|a l')\s*(?:rc|ccap|cctp|ccp|ae|dce|reglement|acte d'engagement)\b)?\s*\)?")
# « des produits et prestations proposés », puis « des produits et matériaux » : les mêmes fiches ; celles « des revêtements de sols » se nomment à
# part. « Une documentation technique, avec photographies, détaillant les caractéristiques des matériels présentés » au CCTP : les mêmes encore.
_FICHES_TECHNIQUES = re.compile(r"(?:fiches?|documentations?) techniques?(?: (?:produits?|materiaux|materiels?|equipements?|fournitures?|prestations?"
                                r"|principa(?:l|ux|les)|proposee?s?|presentee?s?|utilisee?s?|prevue?s?|mise?s? (?:oe)?uvre"
                                r"|avec|photographies?|detaillant|toutes|caracteristiques))*")
# Celle des offres, à un article, et celle des justificatifs, à un autre.
_TRADUCTION = re.compile(r"traductions? .{0,20}francais\b(?! langue).*")
# Ceux « du conducteur de travaux » et « du chef de chantier » se nomment à part.
_CV = re.compile(r"(?:c ?v|curriculums?(?: vitaes?)?)(?: (?:intervenants?|equipes?|personnels?|personnes?|membres?|encadrement|salaries|moyens|humains?"
                 r"|chaque|ensemble|principa(?:l|ux)|affectee?s?|proposee?s?|dediee?s?|prevue?s?|chantier|travaux|marche))*")
# « … des salariés étrangers » au règlement, « … soumis à autorisation de travail » au CCAP : la liste de l'article D. 8254-2 du code du travail.
_SALARIES_ETRANGERS = re.compile(r"listes? (?:nominatives? )?(?:salaries|travailleurs|personnels?|employes) etrangers?(?: (?:qu il emploie|employes|soumis|autorisation|a|travail|prevue?s?|article|code|\d+|r))*")
_LES_MEMES = ((_FICHES_TECHNIQUES, "fiches techniques"), (_TRADUCTION, "traduction"), (_CV, "cv"), (_SALARIES_ETRANGERS, "salaries etrangers"))
_PETITS_MOTS = re.compile(r"\b(?:l|d|le|la|les|de|du|des|un|une|et|ou|en|au|aux|sur|ses|son|sa|leurs?)\b|[^a-z0-9]+")


def _annexes(nom: str) -> set[str]:
    return set(_ANNEXE.findall(_norm(nom)))


# « Annexe à l'acte d'engagement « Action d'insertion » » au règlement, « Annexe « Action d'insertion » » au CCAP : ce que disent les guillemets.
_ANNEXE_NOMMEE = re.compile(r"(?:l['’]|une |les? )?annexes?\b[^«»\"“”]{0,50}[«\"“]\s*([^«»\"“”]{6,}?)\s*[»\"”]\s*")


# « Page REMARQUES SUR LE DOSSIER » au début du cahier, « Fiche REMARQUES SUR LE DOSSIER » à la fin : la même feuille.
_FEUILLE = re.compile(r"^(?:page|feuille|feuillet|fiche) (?!techniques?\b)(?=\S+ \S)")


def _nom_seul(nom: str) -> str:
    """« Désignation d'un interlocuteur (annexe 1 du CCAP) » et « Annexe 1 : désignation d'un interlocuteur » : le même nom, d'une pièce à l'autre."""
    entier = _norm(nom)
    entier = nommee[1] if (nommee := _ANNEXE_NOMMEE.fullmatch(entier)) else entier
    seul = _FEUILLE.sub("", " ".join(_PETITS_MOTS.sub(" ", _ANNEXE.sub(" ", entier)).split()))
    return seul if " " in seul else entier


_ACCORD = re.compile(r"(?<=\w{3})(?:es|e|s)$")


def _sans_accord(nom: str) -> str:
    """« plan d'actions environnementales », « plan d'action environnementale » : le même, d'une page à l'autre."""
    return " ".join(_ACCORD.sub("", mot) for mot in nom.split())


_ENTRE_PARENTHESES = re.compile(r"\s*\(\s*([A-Z]{3,8})\s*\)\s*")


def _nom_et_sigle(nom: str) -> tuple[str, Optional[str]]:
    """« Plan d'action environnemental (PAE) » → le nom et son sigle ; « PAE » → le sigle seul. Celui de « Certificat de fluides (RGE) » n'est
    pas le sien : ses lettres ne sont pas les initiales du nom."""
    if re.fullmatch(r"[A-Z]{3,8}", nom.strip()):
        return "", nom.strip()
    if not (ecrit := _ENTRE_PARENTHESES.search(nom)):
        return _sans_accord(_nom_seul(nom)), None
    seul = _nom_seul(nom[:ecrit.start()])
    lettres = iter(ecrit[1].lower())
    if not seul or not all(mot[0] in lettres for mot in seul.split()):
        return _sans_accord(_nom_seul(nom)), None
    return _sans_accord(seul), ecrit[1]


def _reunir_les_sigles(plan: ChecklistPlan) -> None:
    """Le règlement demande le « Plan d'action environnemental (PAE) », le CCAP « le PAE » : une seule pièce."""
    vues: dict[tuple, ChecklistLine] = {}
    propres = [(ligne, *_nom_et_sigle(ligne.label)) for ligne in plan.lines if ligne.canonical_type == "autre" and ligne.quand]
    noms = {sigle: nom for _, nom, sigle in propres if nom and sigle}
    for ligne, nom, sigle in sorted(propres, key=lambda p: (p[0].scope is not None, not (p[1] and p[2]))):    # la ligne commune, puis le nom entier : ils restent
        nom_commun = nom or noms.get(sigle, sigle)
        deja = vues.get((None, nom_commun)) or vues.setdefault((ligne.scope, nom_commun), ligne)
        if deja is not ligne and (sigle or nom in noms.values()):
            _absorber(deja, ligne)
            plan.lines.remove(ligne)


_PRECISION = re.compile(r"\s*\(([^()]*(?:,|\b(?:ou|et)\b)[^()]*)\)\s*$")


def _reunir_les_precisions(plan: ChecklistPlan) -> None:
    """« Fiches FDES des produits (individuelles, collectives ou DED) » au cahier commun, « Fiches FDES des produits » à celui du lot : les mêmes.
    Une parenthèse d'un seul mot, « Note de calcul (structure) », peut en désigner une autre : elle garde sa ligne."""
    propres = [ligne for ligne in plan.lines if ligne.canonical_type == "autre" and ligne.quand]
    precises = {_sans_accord(_nom_seul(l.label[:dite.start()])): l for l in reversed(propres) if (dite := _PRECISION.search(l.label))}
    for ligne in propres:
        precise = precises.get(_sans_accord(_nom_seul(ligne.label)))
        if precise and precise is not ligne and precise.scope in (None, ligne.scope) and precise.quand == ligne.quand and precise.si == ligne.si:
            _absorber(precise, ligne)
            plan.lines.remove(ligne)


_PAR_ARTICLE = re.compile(r"(?:l'|les |une |des )?attestations? (?:visee?s?|mentionnee?s?|prevue?s?) (?:a l'|aux )articles? ([\d., et-]*\d) (du (?:ccap|ccp|ccag))")


def _reunir_les_articles(plan: ChecklistPlan) -> None:
    """« Attestation visée à l'article 2.12.1 du CCAP », une ligne par article : une seule, qui les cite tous. Aucune ne dit ce qu'elle est."""
    vues: dict[tuple, tuple[ChecklistLine, list[str]]] = {}
    for ligne in list(plan.lines):
        if ligne.canonical_type != "autre" or not ligne.quand or not (dite := _PAR_ARTICLE.fullmatch(_norm(ligne.label))):
            continue
        premiere, articles = vues.setdefault((ligne.scope, ligne.quand, ligne.si, dite[2]), (ligne, []))
        articles += [a for a in re.findall(r"\d[\d.-]*", dite[1]) if a not in articles]
        if premiere is not ligne:
            _absorber(premiere, ligne)
            plan.lines.remove(ligne)
            premiere.label = f"Attestations visées aux articles {', '.join(articles[:-1])} et {articles[-1]} {dite[2][:3]}{dite[2][3:].upper()}"


_ASSURANCES = re.compile(r"(?:les |l['’]|une |des )?(?:attestations?|polices?|certificats?|justificatifs?)(?: d['’]| de l['’]| des )assurances?(?: en cours de validite| a jour| professionnelles?| necessaires? a l['’]execution (?:du marche|des travaux|du contrat))*"
                         r"(?: avec (?:la |les )?(?:mentions? (?:de |des |de la )?)?mises? a jour (?:de |des |de leurs )?cotisations?)?")


# « Attestations d'assurances (RC et décennale) » : les deux, nommées d'un coup.
_LES_DEUX_ASSURANCES = re.compile(r"(?P<generale>.*?\bassurances?(?: professionnelles?)?)\W+(?:{0}|{1})\W*".format(
    *(rf"(?:de |en )?{un}(?:\W+|\W*(?:et|ou)\W+)(?:de |en |d['’]assurance )?{autre}" for un, autre in ((_RC, _DECENNALE), (_DECENNALE, _RC)))))


def _reunir_les_assurances(plan: ChecklistPlan) -> None:
    """« Les attestations d'assurance » au règlement, la responsabilité civile et la décennale au CCAP : ce sont elles, et elles gardent la
    demande la plus forte. Sans les deux, la demande générale garde sa ligne, sauf si elle les nomme : elle en fait deux."""
    for generale in [ligne for ligne in plan.lines if ligne.canonical_type == "autre" and ligne.quand]:
        nom = _norm(generale.label)
        nommees = _LES_DEUX_ASSURANCES.fullmatch(nom)
        if not _ASSURANCES.fullmatch(nommees["generale"] if nommees else nom):
            continue
        dites = {ligne.canonical_type: ligne for ligne in plan.lines
                 if ligne.canonical_type in ("rc_civile", "decennale") and ligne.scope in (None, generale.scope)}
        for code in ("rc_civile", "decennale") if nommees else ():
            if code not in dites:
                groupe, libelle = PIECES[code]
                dites[code] = replace(generale, group=groupe, canonical_type=code, label=libelle, merged_count=0)
                plan.lines.insert(plan.lines.index(generale), dites[code])
        if len(dites) == 2:
            plan.lines.remove(generale)
            for rang, ligne in enumerate(dites.values()):
                _absorber(ligne, replace(generale, merged_count=0 if rang else generale.merged_count))


def _reunir_les_habilitations(plan: ChecklistPlan) -> None:
    """« Le personnel aura les habilitations : AIPR, CATEC », puis « certificats de qualification (AIPR, CATEC) » : une ligne par habilitation,
    et rien de plus."""
    siennes: dict[tuple, ChecklistLine] = {}
    for ligne in list(plan.lines):
        personne = ligne.canonical_type if ligne.canonical_type in HABILITATIONS else _habilitation(ligne.label) if ligne.canonical_type == "autre" else None
        if personne is None:
            continue
        premiere = siennes.get((None, personne)) or siennes.setdefault((ligne.scope, personne), ligne)
        if premiere is not ligne:
            _absorber(premiere, ligne)
            plan.lines.remove(ligne)
    for generale in [l for l in plan.lines if l.canonical_type == _QUALIFICATION and not habilitations_citees(l.label)]:
        citees = habilitations_citees(generale.text).keys()
        if citees and all((None, c) in siennes or (generale.scope, c) in siennes for c in citees):
            plan.lines.remove(generale)


def _nom_du_devis(nom: Optional[str]) -> Optional[str]:
    """« Devis détaillé (lots 14 et 15) » : « Devis détaillé » ; None si ce n'en est pas un."""
    nom = re.sub(r"\s*\([^()]*\blots?\b[^()]*\)\s*$", "", nom or "")
    return nom[:1].upper() + nom[1:] if _DEVIS.fullmatch(_norm(nom)) else None


def _reunir_les_devis(plan: ChecklistPlan) -> None:
    """« Pour les lots 14 et 15, aucune DPGF n'est fournie : un devis détaillé, obligatoire » au règlement, « devis détaillé » à l'acte d'engagement
    et au CCTP : le tableau de prix du lot, une fois. Demandé à côté d'une DPGF ou d'un bordereau, c'est une pièce de plus : il garde sa ligne."""
    def _tableaux(scope: Optional[str]) -> list[ChecklistLine]:
        return [l for l in plan.lines if PIECES.get(l.canonical_type, ("",))[0] == "workflow" and (scope is None or l.scope in (None, scope))]

    for ligne in [l for l in plan.lines if l.canonical_type == "autre" and l.quand == demandees.DEPOT and l.si is None and _nom_du_devis(l.label)]:
        if all(l.devis for l in _tableaux(ligne.scope)):
            nom, (ligne.group, ligne.label) = _nom_du_devis(ligne.label), PIECES["dpgf"]
            ligne.canonical_type, ligne.devis = "dpgf", nom
    for ligne in [l for l in plan.lines if l.devis]:
        premiere = next(l for l in _tableaux(ligne.scope) if l.devis)
        if premiere is not ligne and premiere.scope in (None, ligne.scope):
            _absorber(premiere, ligne)
            plan.lines.remove(ligne)


# « La liste des fabricants et matériaux retenus » au règlement, « les marques, types et caractéristiques des matériaux proposés » au cahier
_MARQUES = re.compile(r"(?:(?:la |une )?liste (?:des? )?)?(?:marques?|fabricants?|fournisseurs?)\b.{0,60}\b(?:materi(?:el|au)|produit|equipement|fourniture)")


def _laisser_au_memoire(plan: ChecklistPlan, exigences) -> None:
    """« Le mémoire technique comprenant : … la note environnementale », puis « critère jugé sur la note environnementale » : elle est dans le
    mémoire, et n'est pas une pièce de plus. La liste des marques des matériaux non plus, quel que soit le nom que lui donne chaque pièce."""
    dedans = {_nom_seul(piece["nom"]) for e in exigences if isinstance(piece := getattr(e, "piece", None), dict) and piece.get("nom")
              and demandees.CODES.get(piece.get("type")) == _MEMOIRE}
    memoires = {l.scope: l for l in plan.lines if l.canonical_type == _MEMOIRE}
    marques = any(_MARQUES.match(_norm(nom)) for nom in dedans)
    for ligne in list(plan.lines) if dedans else ():
        memoire = memoires.get(None) or memoires.get(ligne.scope)
        if memoire and ligne.canonical_type in ("autre", EXTRAIT) and ligne.quand == demandees.DEPOT and (
                _nom_seul(ligne.label) in dedans or marques and _MARQUES.match(_norm(ligne.label))):
            plan.lines.remove(ligne)
            memoire.merged_count += ligne.merged_count


def _absorber(ligne: ChecklistLine, autre: ChecklistLine) -> None:
    """La même pièce, demandée encore : la ligne garde la demande la plus forte et le passage qui la porte."""
    ligne.merged_count += autre.merged_count
    ligne.demandee_par |= autre.demandee_par
    ligne.devis_accepte |= autre.devis_accepte
    ligne.devis = max(ligne.devis, autre.devis, key=len) if ligne.devis and autre.devis else None       # demandé aussi comme DPGF : c'en est une
    ligne.du_sous_traitant = tuple(dict.fromkeys(ligne.du_sous_traitant + autre.du_sous_traitant))
    if ligne.canonical_type == _QUALIFICATION:
        ligne.label = _noms_des_certificats(ligne.label, autre.label)
    elif ligne.canonical_type == _REFERENCES and ligne.label == PIECES[_REFERENCES][1]:
        ligne.label = autre.label
    if autre.rang < ligne.rang:
        ligne.quand, ligne.si, ligne.text = autre.quand, autre.si, autre.text
        ligne.label = autre.label if ligne.canonical_type == CAHIER else ligne.label
    elif ligne.source_excerpt and (ligne.rang < autre.rang or not _a_signer(autre) or _a_signer(ligne)):
        return
    if autre.source_excerpt:
        ligne.source_excerpt, ligne.source_exigence_id = autre.source_excerpt, autre.source_exigence_id
        ligne.source_document, ligne.source_page = autre.source_document, autre.source_page


def _a_signer(ligne: ChecklistLine) -> bool:
    """« Le planning d'exécution signé par l'entreprise » à une page, « le planning » à une autre : c'est la première qui le dit tout entier."""
    return any(a_rendre_signee(type_, ligne.source_excerpt) for type_ in (ligne.canonical_type, f"{ligne.canonical_type}_template"))


def _noms_des_certificats(deja: str, autre: str) -> str:
    """« Qualibat 2112 », puis « Qualifelec » : les deux ; un nom précis prend la place du nom général."""
    general = PIECES[_QUALIFICATION][1]
    if _norm(autre) in _norm(deja) or autre == general:
        return deja
    return autre if deja == general or _norm(deja) in _norm(autre) else abreger(f"{deja}, {autre}", _CERTIFICATS_MAX)


_CERTIFICAT = re.compile(r"(?i:(?:certificats? |qualifications? )?(fntp|qualibat|qualifelec)) (?=.*\d|[A-Z]{2})(.+)")
_LES_CERTIFICATS = re.compile(r"(?i:(?:certificats?|qualifications?)(?: et (?:certificats?|qualifications?))? (?:demand|exig|requis|vis)\w* (?:a|à|au|par|par le|dans)\b.*)")


def _ranger_les_certificats(nom: str) -> str:
    """Dix-huit certificats demandés un à un : « Certificats FNTP 261, 346, 3421 ; Qualibat 5121 ; Qualifelec EP ME4, EP TN4 », tous lisibles
    d'un coup d'œil. Une liste qui dit autre chose (« ou équivalent ») reste telle quelle."""
    lus = [_CERTIFICAT.fullmatch(partie) for partie in map(str.strip, nom.split(",")) if not _LES_CERTIFICATS.fullmatch(partie)]
    if len(lus) < 3 or not all(lus):
        return nom
    par_organisme: dict[str, set[str]] = {}
    for lu in lus:
        par_organisme.setdefault("FNTP" if lu[1].upper() == "FNTP" else lu[1].capitalize(), set()).add(lu[2])
    return "Certificats " + " ; ".join(f"{organisme} {', '.join(sorted(par_organisme[organisme]))}" for organisme in sorted(par_organisme))


# « Le numéro unique d'identification (SIREN) », « nom et coordonnées du représentant » : une ligne à remplir, aucun fichier ne la porte.
_RENSEIGNEMENT = re.compile(r"(?:l[ea]s? |l')?(?:nom\b|prenom\b|coordonnees\b(?! banc)|adresses?\b|numero (?:unique )?(?:d'identification|(?:de )?sire[nt])\b|sire[nt]\b)")
_FORMULAIRES = ("dc1", "dume", "dc2", "acte_engagement")
# Celui que des acheteurs écrivent eux-mêmes : l'identité, les capacités et la déclaration sur l'honneur, dans un seul Word.
DE_L_ACHETEUR = re.compile(r"\b(?:l[ea] )?(?:document unique|formulaire(?: unique)?|imprime(?: unique)?|cadre)(?: de reponse)? (?:de |a la )(?:la )?candidature\b")
_A_SA_PLACE = "à la place du document de candidature de l’acheteur"


def _ranger_les_renseignements(plan: ChecklistPlan, formulaire: Optional[ChecklistLine]) -> None:
    """Un renseignement demandé s'écrit dans un formulaire de la liste ; sans formulaire, il garde sa ligne."""
    for ligne in list(plan.lines) if formulaire else ():
        if ligne.canonical_type == "autre" and ligne.quand and _RENSEIGNEMENT.match(_norm(ligne.label)):
            plan.lines.remove(ligne)
            formulaire.merged_count += ligne.merged_count


def _tenir_compte_des_formulaires(plan: ChecklistPlan, declaration_a_remplir: bool) -> None:
    """Le DC1 et le DUME sont eux-mêmes des déclarations sur l'honneur : celle que le règlement demande à côté est la même, et le modèle
    qu'il laisse au choix devient la pièce à remettre ; sauf quand l'acheteur donne le sien à remplir. Le DUME remplace le DC1 et le DC2, et l'acheteur ne peut pas le refuser :
    demandé avec eux, il est au choix, et eux sont à remettre (« un DUME, ou à défaut les formulaires DC1 et DC2 »). Quand le règlement
    laisse le choix entre son propre document de candidature et eux, c'est le sien qui est à remettre."""
    au_depot = {l.canonical_type: l for l in plan.lines
                if l.scope is None and l.quand != demandees.ATTRIBUTION and l.si in (None, demandees.AU_CHOIX)}
    nationaux = [au_depot[t] for t in ("dc1", "dc2") if t in au_depot]
    dume, honneur = au_depot.get("dume"), au_depot.get("declaration_honneur")
    remplacants = [*nationaux, *filter(None, [dume])]
    propre = next((l for l in plan.lines if l.canonical_type == "autre" and l.scope is None and l.quand != demandees.ATTRIBUTION
                   and DE_L_ACHETEUR.match(_norm(l.label))), None) if all(l.si == demandees.AU_CHOIX for l in remplacants) else None
    _ranger_les_renseignements(plan, propre or next((au_depot[t] for t in _FORMULAIRES if t in au_depot), None))
    if not remplacants:
        propre = None
    if propre:
        propre.quand, propre.si = demandees.DEPOT, None
        for formulaire in remplacants:
            formulaire.label, formulaire.quand = f"{PIECES[formulaire.canonical_type][1]}, {_A_SA_PLACE}", demandees.DEPOT
    elif dume and nationaux:
        if dume.si is None or all(l.si == demandees.AU_CHOIX for l in nationaux):       # l'un ou l'autre, mais il en faut un
            for formulaire in nationaux:
                formulaire.quand, formulaire.si = demandees.DEPOT, None
        dume.label, dume.quand, dume.si = "DUME, à la place des formulaires DC1 et DC2", demandees.DEPOT, demandees.AU_CHOIX
    porteuse = propre or au_depot.get("dc1") or dume
    if honneur and honneur.quand and porteuse and not declaration_a_remplir:
        plan.lines.remove(honneur)
        porteuse.label = f"{porteuse.label if propre else PIECES[porteuse.canonical_type][1]}, déclaration sur l’honneur comprise"
        porteuse.merged_count += honneur.merged_count
        demande_plus = honneur.rang < porteuse.rang
        if demande_plus:
            porteuse.quand, porteuse.si = honneur.quand, honneur.si
        if demande_plus or extrait_exige_signature(honneur.source_excerpt) and not extrait_exige_signature(porteuse.source_excerpt):
            # Le passage cité est celui qui la demande : c'est lui qui dit si elle se rend signée.
            for champ in ("source_excerpt", "source_document", "source_page", "source_exigence_id"):
                setattr(porteuse, champ, getattr(honneur, champ))
        else:
            porteuse.comprise = honneur
