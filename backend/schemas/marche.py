"""Les critères et les faits d'un marché que l'IA relève dans un dossier, ramenés à la forme que tous les écrans attendent.

La passe 1 lui demande un nombre, un texte, un objet ; elle rend parfois « 5 % », une liste (un délai par lot), un règlement qui classe ses
critères sans les pondérer. Une forme imprévue arrêtait l'analyse après ses appels payés. Ici une valeur claire est lue, une autre est
vide, et rien ne lève. Une clé que la passe 1 ne demande pas est laissée : `infos_marche` porte aussi ce que l'application y range
elle-même (le lien de l'avis d'où vient l'AO, ce que les additifs changent), qu'une pièce piégée ferait écrire à l'IA."""
import math
import re
from typing import Annotated, Any, Optional

from pydantic import BaseModel, BeforeValidator


def texte(v: Any) -> Optional[str]:
    """Un texte ; d'une liste ou d'un objet, son nom ou tous ses textes : « lot 1 : 3 mois ; lot 2 : 5 mois »."""
    if isinstance(v, dict):
        v = v["nom"] if v.get("nom") else [f"{cle} : {t}" for cle, x in v.items() if (t := texte(x))]
    if isinstance(v, list):
        v = " ; ".join(t for x in v if (t := texte(x)))
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        v = str(v)
    return v if isinstance(v, str) and v.strip() else None


# Un renvoi, pas une mesure : « article 7.3 du CCAP », « lot n° 2 ».
_RENVOI = re.compile(r"(?:\b(?:art(?:icles?)?|annexes?|chapitres?|paragraphes?|pages?|lots?|ccap|cctp|ccag|ccp|rc|ae|n[°o])|§)[\s.:°n-]{0,5}\d+(?:[.\-]\d+)*", re.I)
# Ce que l'IA écrit parfois au lieu de laisser vide un fait dont les pages qu'elle lit ne parlent pas.
_DIT = r"(?:mentionn|pr[eé]cis|indiqu|communiqu|renseign|sp[eé]cifi|d[eé]fini|d[eé]termin|fourni|stipul|disponib|applicab|connu|trouv)"
_RIEN = re.compile(
    rf"\W{{0,9}}(?:(?:informations?\s+|donn[eé]es?\s+)?non\s+(?:\w+ment\s+|encore\s+)?{_DIT}|(?:aucune?\s+|pas\s+(?:de\s+|d.\s?)?)(?:[^\s.;:,(]+\s+){{0,5}}?{_DIT}"
    rf"|aucune?\s+(?:information|mention|pr[eé]cision|indication)|[^.;:,(]{{0,60}}\bne\s+(?:\w+\s+)?{_DIT}\w*\s+(?:pas|aucune?)\b"
    r"|(?:sans objet|n[eé]ant|inconnue?s?|n\W?[acdr]|null|none)?\W{0,9}$)", re.I)


def chiffre(v: Any) -> bool:
    """Une mesure ou une date y est écrite : « 1/3000 par jour », pas « voir l'article 7.3 »."""
    return bool(re.search(r"\d", _RENVOI.sub(" ", str(v))))


def _fait(v: Any) -> Optional[str]:
    """« Non précisé dans les pages fournies (article 7.3 du CCAP non transmis) » : rien, une autre pièce le dit peut-être."""
    t = texte(v)
    return None if t and _RIEN.match(t) and not chiffre(t) else t


def _nombre(v: Any) -> int | float | None:
    """Un nombre, même écrit avec son unité (« 5 % ») ; de deux nombres, aucun n'est choisi."""
    if isinstance(v, str):
        lus = re.findall(r"\d+(?:[.,]\d+)?", v)
        v = float(lus[0].replace(",", ".")) if len(lus) == 1 else None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None
    return int(v) if v == int(v) else v


def _jours(v: Any) -> int | float | None:
    """« 4 mois » : 120 jours."""
    n, unite = _nombre(v), v.lower() if isinstance(v, str) else ""
    return n and n * (30 if "mois" in unite else 7 if "semaine" in unite else 1)


def _booleen(v: Any) -> Optional[bool]:
    return v if isinstance(v, bool) else {"oui": True, "true": True, "non": False, "false": False}.get(v.strip().lower()) if isinstance(v, str) else None


def _faits(v: Any) -> list[str]:
    return [t for x in (v if isinstance(v, list) else [v]) if (t := _fait(x))]


def _visite(v: Any) -> Optional[dict]:
    """« Visite obligatoire le 15/03/2027 », rendue sans son objet, garde son obligation."""
    if not isinstance(v, str):
        return v if isinstance(v, dict) else {"obligatoire": v} if isinstance(v, bool) else None
    return {"details": v, "obligatoire": True if re.search(r"(?<!non )(?<!non-)(?<!pas )obligatoire", v.lower()) else None}


def _nommes(v: Any) -> list[dict]:
    """Les critères qui ont un nom ; un nom seul en est un."""
    lus = [{"nom": c} if isinstance(c, str) else c for c in v] if isinstance(v, list) else []
    return [c for c in lus if isinstance(c, dict) and texte(c.get("nom"))]


Texte = Annotated[Optional[str], BeforeValidator(texte)]
Fait = Annotated[Optional[str], BeforeValidator(_fait)]
Faits = Annotated[list[str], BeforeValidator(_faits)]
Nombre = Annotated[int | float | None, BeforeValidator(_nombre)]
Jours = Annotated[int | float | None, BeforeValidator(_jours)]
Booleen = Annotated[Optional[bool], BeforeValidator(_booleen)]


class SousCritereLu(BaseModel):
    nom: Texte
    poids: Annotated[int | float | None, BeforeValidator(lambda v: _nombre(v) or None)] = None      # None ou 0 : le règlement ne le pondère pas


class CritereLu(SousCritereLu):
    sous_criteres: Annotated[list[SousCritereLu], BeforeValidator(_nommes)] = []


class PaiementLu(BaseModel):
    delai_jours: Jours = None
    avance_pct: Nombre = None
    acomptes: Fait = None


class VisiteLue(BaseModel):
    obligatoire: Booleen = None
    details: Fait = None
    date: Fait = None


class FaitsLus(BaseModel):
    """`infos_marche` de DCE_PASS1_SYSTEM (services/ai/prompts.py)."""
    objet: Fait = None
    maitre_ouvrage: Fait = None
    maitre_oeuvre: Fait = None
    lieu_execution: Any = None                  # contrôlé ensuite sur le RC et le CCAP (services/lieu_chantier.py)
    lots: Faits = []
    date_limite_reponse: Fait = None
    date_limite_questions: Fait = None
    duree_marche: Fait = None
    montant_estime: Fait = None
    type_procedure: Fait = None
    conditions_paiement: Annotated[Optional[PaiementLu], BeforeValidator(lambda v: v if isinstance(v, dict) else None)] = None
    penalites_retard: Fait = None
    retenue_garantie_pct: Nombre = None
    caution_remplacante: Booleen = None
    validite_offres_jours: Jours = None
    visite_site: Annotated[Optional[VisiteLue], BeforeValidator(_visite)] = None
    variantes_autorisees: Booleen = None
    conditions_sous_traitance: Fait = None
    assurances_specifiques: Faits = []
    points_a_eclaircir: Any = None              # bornés et ancrés ensuite (services/points_eclaircir.py)


def faits_lus(infos: Any) -> dict:
    """Les seuls faits que l'IA a rendus : un fait absent n'est pas un fait vide."""
    return FaitsLus.model_validate(infos).model_dump(exclude_unset=True) if isinstance(infos, dict) else {}


def criteres_lus(criteres: Any) -> list[dict]:
    return [CritereLu.model_validate(c).model_dump() for c in _nommes(criteres)]
