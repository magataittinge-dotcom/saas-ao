"""B7 — contrôle d'un formulaire rempli (DC1, DC2, acte d'engagement…), en PDF ou dans un format de traitement de texte.

Le texte lu au moment du dépôt doit contenir la raison sociale OU le SIRET de l'entreprise (profil « Mon entreprise ») ;
sinon la ligne passe « À relire ». Un scan sans texte passe « À relire » aussi. Simple recoupement de chaînes, aucune
règle juridique, aucune IA ; jamais bloquant (le fichier part dans le dossier). Le texte lu n'est pas conservé : une
pièce remplie par l'entreprise n'est jamais une source.

Fonction pure, testée sans base : ``controle_formulaire_rempli``.
"""
from __future__ import annotations

import re
from typing import Optional

from services.accords import enumerer
from services.case_avance import AUCUNE, TOUTES
from services.sans_accents import sans_accents

# Moins de caractères utiles que ça : rien à lire (scan, image, page blanche).
_TEXTE_MINIMAL = 20

# Formes juridiques retirées de la raison sociale avant la comparaison : « SARL Maçonnerie du Bocage » se lit
# « Maçonnerie du Bocage » sur un formulaire où la forme est écrite dans une autre case.
_FORMES = frozenset({
    "sarl", "sarlu", "sas", "sasu", "sa", "eurl", "snc", "scop", "sci", "scs", "sca", "sel", "selarl",
    "ei", "eirl", "gie", "sem", "scic",
})

_A_VERIFIER = "relisez-le avant le dépôt pour vérifier qu’il est bien rempli au nom de votre entreprise."
MOTIF_SANS_TEXTE = f"Le texte de ce fichier ne se lit pas (scan, image ou fichier protégé) : {_A_VERIFIER}"
MOTIF_NON_LU = f"Synorix n’a pas pu ouvrir ce fichier : {_A_VERIFIER}"
MOTIF_PROFIL = ("Renseignez votre raison sociale ou votre SIRET dans « Mon entreprise » : Synorix pourra alors "
                "vérifier que ce formulaire est rempli à votre nom. En attendant, relisez-le avant le dépôt.")
MOTIF_AUTRE_NOM = ("Synorix n’a trouvé ni votre raison sociale ni votre SIRET dans le texte de ce formulaire : "
                   "relisez-le avant le dépôt.")


MOTIF_VIERGE = "Ce fichier est encore le modèle de l’acheteur, rien n’y est écrit : remplissez-le, puis déposez-le de nouveau."

# Ce qui montre, dans le modèle vierge, une place où l'entreprise se nomme. Un questionnaire n'en a parfois aucune.
_OU_SE_NOMMER = re.compile(
    r"\b(?:raison sociale|denomination|siret|siren|nom commercial|noms? (?:et prenoms? )?(?:du|de l|de la|des) \w+|soussignee?s?|cachet|signature|signataire"
    r"|represente\w*)\b|\b(?:candidat|entreprise|societe|soumissionnaire|titulaire|nom)s?\s*[:.…_]")

_AVANCE = {AUCUNE: "Aucune case n’est cochée pour l’avance", TOUTES: "Toutes les cases sont cochées pour l’avance"}


def motif_encore_a_remplir(places: list[str], avance: Optional[str] = None) -> Optional[str]:
    """« SIRET, courriel » : les cases d'identité du formulaire où rien n'est écrit ; et celle de l'avance, que l'acheteur lit comme une
    renonciation (`formulaires_preremplis.ce_qui_reste`)."""
    dites = [f"Encore à écrire dans ce formulaire : {enumerer(places)}."] if places else []
    dites += [f"{_AVANCE[avance]}, la somme versée au démarrage : l’acheteur écrit qu’il y verra une renonciation."] if avance else []
    return " ".join([*dites, "Complétez-le, puis déposez-le de nouveau." if places else "Corrigez-le, puis déposez-le de nouveau."]) if dites else None


def _forme(texte: str) -> str:
    """Minuscules, sans accents, lettres et chiffres séparés par une espace (« Maçonnerie-du  Bocage » →
    « maconnerie du bocage »)."""
    return " ".join(re.findall(r"[a-z0-9]+", sans_accents(texte).lower()))


def _nom_sans_forme(raison_sociale: str) -> str:
    mots = _forme(raison_sociale).split()
    while mots and mots[0] in _FORMES:
        mots.pop(0)
    while mots and mots[-1] in _FORMES:
        mots.pop()
    return " ".join(mots)


def _chiffres_colles(texte: str) -> str:
    """Les chiffres séparés par des espaces, points, tirets (« 123 456 789 00012 ») recollés."""
    return re.sub(r"(?<=\d)[\s.\-  ]+(?=\d)", "", texte or "")


def contient_raison_sociale(texte: str, raison_sociale: str) -> bool:
    nom = _nom_sans_forme(raison_sociale)
    if len(nom.replace(" ", "")) < 3:
        return False
    return f" {nom} " in f" {_forme(texte)} "


def contient_siret(texte: str, siret: Optional[str]) -> bool:
    chiffres = re.sub(r"\D", "", siret or "")
    if len(chiffres) != 14:
        return False
    return re.search(rf"(?<!\d){chiffres}(?!\d)", _chiffres_colles(texte)) is not None


def controle_formulaire_rempli(texte: Optional[str], *, raison_sociale: str, siret: Optional[str], trame: str = "",
                               connu: bool = True) -> Optional[str]:
    """``None`` si le formulaire porte la raison sociale ou le SIRET de l'entreprise ; sinon le motif « À relire »
    à afficher (une phrase, sans « manquant », « incomplet » ni « absent »). ``texte`` à None : sa lecture a échoué.
    ``trame`` : le texte du modèle vierge. Le même, rien n'y est écrit ; et s'il n'a pas de place pour le nom, ce nom n'y est pas
    attendu, sauf dans un formulaire ``connu`` (DC1, DC2, acte d'engagement), dont les cases sont parfois des images."""
    if texte is None:
        return MOTIF_NON_LU
    if len(re.sub(r"\s", "", texte or "")) < _TEXTE_MINIMAL:
        return MOTIF_SANS_TEXTE
    nom_connu = len(_nom_sans_forme(raison_sociale).replace(" ", "")) >= 3
    siret_connu = len(re.sub(r"\D", "", siret or "")) == 14
    if not nom_connu and not siret_connu:
        return MOTIF_PROFIL
    if contient_raison_sociale(texte, raison_sociale) or contient_siret(texte, siret):
        return None
    if len(re.sub(r"\s", "", trame)) >= _TEXTE_MINIMAL:
        if _forme(texte) == _forme(trame):
            return MOTIF_VIERGE
        if not connu and not _OU_SE_NOMMER.search(sans_accents(trame).lower()):
            return None
    return MOTIF_AUTRE_NOM
