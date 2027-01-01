"""La pièce qu'une exigence demande, telle que l'analyse la lit dans le dossier : laquelle, à quel moment, à quelle condition.

L'IA rend un code d'une liste fermée (`CODES`) ou rien : « remettre l'offre avant midi » est une consigne, pas une pièce. Une forme
imprévue ne se devine pas : un code inconnu devient « autre », un moment inconnu « au dépôt », une condition inconnue disparaît (mieux
vaut une pièce de trop à joindre qu'une pièce oubliée)."""
from __future__ import annotations

import re
from typing import Any, Optional

from schemas.marche import texte
from services.listes_texte import fond
from services.texte_libre import abreger

# Ce que l'IA écrit → la pièce de la liste (`services/checklist_typology.PIECES`).
CODES = {
    **{code: code for code in (
        "dc1", "dc2", "dume", "dc4", "declaration_honneur", "pouvoir", "kbis", "rib", "urssaf", "fiscal", "pro_btp", "cibtp", "decennale",
        "rc_civile", "caces", "amiante_ss4", "chiffre_affaires", "effectifs", "moyens_materiels", "acte_engagement", "dpgf", "bpu", "dqe",
        "memoire_technique", "planning", "attestation_visite", "autre")},
    "references": "attestation_travaux", "organigramme": "organigramme_doc", "qualification": "qualibat_rge",
}
AUCUNE = "aucune"
DEPOT, ATTRIBUTION = "depot", "attribution"
SOUS_TRAITANCE, GROUPEMENT, CAPACITES_TIERS, AU_CHOIX, AUTRE_CONDITION = "sous_traitance", "groupement", "capacites_tiers", "au_choix", "autre"
CONDITIONS = (SOUS_TRAITANCE, GROUPEMENT, CAPACITES_TIERS, AU_CHOIX, AUTRE_CONDITION)
NOM_MAX = 120


def piece_lue(valeur: Any) -> dict:
    """La réponse de l'IA, à la forme de `ComplianceItem.piece` : `{"type": "aucune"}`, ou le code, le nom, le moment et la condition."""
    if isinstance(valeur, str):
        valeur = {"type": valeur}
    code = _mot(valeur.get("type")) if isinstance(valeur, dict) else ""
    nom = abreger(texte(valeur.get("nom")) or "", NOM_MAX) if isinstance(valeur, dict) else ""
    if code in ("", "null", "none", AUCUNE) and not nom or _APRES_LE_DEPOT.search(fond(nom)):
        return {"type": AUCUNE}
    condition = _mot(valeur.get("si"))
    if code == "memoire_technique" and (dessin(nom) or _A_PART.match(fond(nom)) or _AVEC_SES_DESSINS.match(fond(nom))):
        code = "autre"                              # joint au mémoire, à fournir par l'entreprise : Synorix écrit, il ne dessine pas ses plans
    if code == "qualification" and _DEMARCHE_QUALITE.search(fond(nom)) and not _QUALIFICATION.search(fond(nom)):
        code = "autre"                              # une ISO 9001 n'est pas une Qualibat : chacune a sa ligne
    return {"type": code if code in CODES else "autre", "nom": nom or None,
            "quand": ATTRIBUTION if _mot(valeur.get("quand")) == ATTRIBUTION else DEPOT,
            "si": condition if condition in CONDITIONS else AUTRE_CONDITION if ses_modifications(nom) else None}


# « Note explicative des modifications ou compléments au dossier », « Modifications proposées, avec leurs justifications » : à joindre par la seule
# entreprise qui en propose.
_LIENS = r"(?:\W|\b(?:ou|et|au|aux|du|de|d|des|la|le|les|ses|leurs?|avec|eventuel(?:le)?s?|justifi\w+|explica\w+|propose\w*|juge\w*|utiles?|necessaires?|apporte\w*|souhaite\w*|dossier|dce|cctp|projet|marche)\b)*"
_MODIFICATIONS = r"(?:modifications?|complements?|adaptations?|derogations?)"
_SES_MODIFICATIONS = re.compile(rf"\W*(?:(?:une?|la|les?) )?(?:(?:notes?|notices?|listes?|descriptifs?|justificatifs?)\b(?: (?:explicatives?|justificatives?|detaillees?))*)?{_LIENS}"
                                rf"{_MODIFICATIONS}(?:{_LIENS}{_MODIFICATIONS})*{_LIENS}")


def ses_modifications(nom: str) -> bool:
    return bool(re.search(r"modification|adaptation|derogation", dit := fond(nom)) and _SES_MODIFICATIONS.fullmatch(dit))


# « Note de phasage de la reprise en sous-œuvre, avec ses croquis » : le texte du mémoire n'a pas ces croquis.
_AVEC_SES_DESSINS = re.compile(r"\W*(?:(?:une?|la|les?) )?(?:notes?|notices?)\b.{0,90}?\b(?:avec|accompagnee?s? d\w+|et) (?:(?:ses|des|les|leurs) )?"
                               r"(?:plans|schemas|croquis|dessins|coupes)\b")
_DESSIN = re.compile(r"\W*(?:(?:des|les)\s+)?(?:plans|schemas|croquis|dessins|coupes|photos|photographies)\b(?!\s+(?:d.)?organisa)")


# « Fiches techniques des matériaux » : le fabricant les donne. « CV de chaque intervenant » : ses propres fichiers (« Organigramme et CV », le
# mémoire). « Mémoire environnemental » : un second mémoire, dans son propre fichier.
_A_PART = re.compile(r"\W*(?:(?:des|les|un|le)\s+)?(?:fiches?\s+(?:techniques?|produits?|fabricants?)|documentations?\s+(?:techniques?|fabricants?|commerciales?)"
                     r"|notices\s+(?:techniques|(?:du|des)\s+fabricants?)|avis\s+techniques?|echantillons?|cv|c\.v\.?|curriculums?|"
                     r"memoires?\s+(?:(?:de|d.|sur|relatif\s+a(?:ux?)?)\s*(?:l.|la|le|les)?\s*)?(?:environnement\w*|developpement\s+durable|rse|securite|hygiene|"
                     r"social\w*|insertion|dechets?))\b")


# « Compte-rendu de négociation », « Nouvelle DPGF après négociation » : rien à remettre avec l'offre.
_APRES_LE_DEPOT = re.compile(r"\b(?:apres|suite a|a l.issue de|en cas de) (?:la |une |les )?negociations?\b|^\W*(?:comptes?.rendus?|proces.verba\w+)\b.*\bnegociations?\b")
_DEMARCHE_QUALITE = re.compile(r"\bassurance (?:de la )?qualite\b|\biso ?\d{4,5}\b|\b(?:systeme|demarche) (?:de |d.)?(?:management|qualite)\b")
_QUALIFICATION = re.compile(r"\bqualifi\w*|\bqualibat\b|\bqualifelec\b|\brge\b|\bfntp\b")


def dessin(nom: str) -> bool:
    """« Des plans d'ensemble et de détail » : des dessins que l'entreprise joint. « Plan d'installation de chantier », « plan de circulation » se
    traitent dans le texte du mémoire."""
    return bool(_DESSIN.match(fond(nom[:NOM_MAX])))


_ACHETEUR = (r"(?:region|departement|commune|ville|mairie|metropole|agglomeration|communaute|collectivite|syndicat|conseil|office|etablissement|"
             r"maitre d'ouvrage|maitrise d'ouvrage|acheteur|pouvoir adjudicateur|entite adjudicatrice)")
_CONSULTATION = r"(?:present\w? )?(?:dce|rc|reglement|dossier de (?:la )?consultation)"
_SON_MODELE = re.compile(
    rf"\b(?:modele|imprime|formulaire|cadre|trame)s? (?:type )?(?:(?:de la |du |de l'){_ACHETEUR}|(?:ci-)?(?:joint|annexe)|fourni|remis\b|mis a disposition|transmis|en annexe"
    rf"|figurant )|\b(?:jointe?|annexee?|fournie?)s? (?:au|dans le|avec le|en annexe d[ue]) {_CONSULTATION}\b")
_FORMULAIRE_NATIONAL = re.compile(r"\bdc ?\d|\bdume\b|ministere|economie\.gouv|commission europeenne")


# « La décomposition détaillée du prix global et forfaitaire ou devis » : sans tableau de l'acheteur pour ce lot, l'entreprise remet le sien.
_OU_DEVIS = re.compile(r"(?<=\w)[\s)]+ou\s+(?:(?:un|le|son|votre)\s+)?devis\b", re.IGNORECASE)
OU_DEVIS = " ou devis"


def devis_accepte(*dits: Optional[str]) -> bool:
    return any(_OU_DEVIS.search(dit or "") for dit in dits)


def est_un_devis(libelle: Optional[str]) -> bool:
    """« Devis détaillé distinguant les deux bâtiments » : le tableau de prix que l'acheteur ne donne pas, et qu'il demande sous ce nom."""
    return bool(re.match(r"(?:une? )?devis\b", libelle or "", re.IGNORECASE))


def modele_de_l_acheteur(extrait: Optional[str]) -> bool:
    """« Déclaration sur l'honneur, modèle de la Région » : le règlement impose son propre modèle, pas le formulaire national."""
    plie = " ".join(fond(extrait or "").split())
    return bool(_SON_MODELE.search(plie)) and not _FORMULAIRE_NATIONAL.search(plie)


def demandee(exigence: dict) -> Optional[str]:
    """Le code de la pièce que demande une exigence relevée ; None si elle n'en demande pas, ou n'en dit rien."""
    piece = exigence.get("piece")
    return piece.get("type") if isinstance(piece, dict) and piece.get("type") != AUCUNE else None


def _mot(valeur: Any) -> str:
    return valeur.strip().lower() if isinstance(valeur, str) else ""
