"""
Reformulation du texte libre du profil (C7), rôle `MODELE_PETIT`.

L'utilisateur décrit ses moyens/équipe/activité en langage libre ; le modèle
structure vers les champs du profil. Le résultat est une PROPOSITION
(preview) que l'utilisateur valide/édite — jamais d'écriture directe.

Anti-invention à deux étages :
  1. Prompt strict (n'extraire QUE ce qui est écrit).
  2. Garde DÉTERMINISTE post-modèle : toute valeur dont les termes
     significatifs (mots > 3 lettres, nombres) ne sont pas retrouvés dans
     le texte saisi est écartée et loggée.

Coût loggé à chaque appel (une fraction de centime par structuration).
"""
import asyncio
import json
import logging
import re
import unicodedata
from typing import Tuple

from services.journaux import mot_cle

logger = logging.getLogger(__name__)

_ROLE = "MODELE_PETIT"   # modèle résolu à l'appel (services/ai/modeles.py)
SORTIE_MAX = 1_500
MAX_TEXT_CHARS = 8000

# Champs de profil que la structuration peut proposer (whitelist).
STRUCTURABLE_FIELDS = {
    "activites", "zone_intervention", "historique",
    "organigramme_description", "moyens_informatiques",
    "vehicules", "materiel", "demarche_qualite",
}

_SYSTEM = """Tu structures la description libre d'une entreprise BTP vers des champs de profil.

Champs possibles (n'utilise QUE ceux-ci, omets ceux sans information) :
activites, zone_intervention, historique, organigramme_description,
moyens_informatiques, vehicules, materiel, demarche_qualite.

RÈGLES ABSOLUES :
- Tu n'extrais QUE des informations PRÉSENTES dans le texte. Tu n'ajoutes,
  ne complètes, ne devines RIEN (aucune certification, chiffre, matériel ou
  zone qui n'est pas écrit).
- Un champ sans information dans le texte → tu l'OMETS (pas de null, pas de
  valeur générique).
- Tu reformules proprement (orthographe, ponctuation) sans changer les faits.
Réponds UNIQUEMENT avec un objet JSON."""


def _call_haiku(text: str) -> Tuple[dict, dict]:
    """L'appel au modèle, isolé pour les tests. Retourne (champs, usage)."""
    from json_repair import repair_json
    from services.ai import appels

    reponse = appels.repondre(_ROLE, _SYSTEM, f"Description :\n{text}", SORTIE_MAX, "structure_texte")
    m = re.search(r"\{.*\}", reponse.texte, re.DOTALL)
    fields = json.loads(repair_json(m.group(0))) if m else {}
    return (fields if isinstance(fields, dict) else {}), reponse.usage


def _norm(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(c for c in nfkd if not unicodedata.combining(c))


# « un chariot » → « 1 chariot » est une reformulation, pas une invention.
_FR_NUMBER_WORDS = {
    "0": "zero", "1": "un", "2": "deux", "3": "trois", "4": "quatre",
    "5": "cinq", "6": "six", "7": "sept", "8": "huit", "9": "neuf",
    "10": "dix", "11": "onze", "12": "douze",
}


def _value_grounded_in_text(value: str, source_norm: str) -> bool:
    """Garde anti-invention : les termes significatifs de la valeur (mots
    > 3 lettres et nombres) doivent tous exister dans le texte saisi —
    un chiffre compte présent si son équivalent en lettres l'est."""
    tokens = re.findall(r"[a-z0-9]+", _norm(value))
    significant = [t for t in tokens if len(t) > 3 or t.isdigit()]
    if not significant:
        return True
    for t in significant:
        if t in source_norm:
            continue
        word = _FR_NUMBER_WORDS.get(t)
        if word and re.search(rf"\b(?:{word}|une)\b" if t == "1" else rf"\b{word}\b", source_norm):
            continue
        return False
    return True


async def structure_profile_text(text: str) -> Tuple[dict, dict]:
    """Texte libre → (champs proposés filtrés, usage+coût). Async-safe."""
    fields, usage = await asyncio.to_thread(_call_haiku, text)

    source_norm = _norm(text)
    proposed: dict = {}
    for key, value in fields.items():
        if key not in STRUCTURABLE_FIELDS:
            logger.warning("structure-text : champ hors whitelist écarté : %s", mot_cle(key))
            continue
        if not isinstance(value, str) or not value.strip():
            continue
        if not _value_grounded_in_text(value, source_norm):
            logger.warning("structure-text : valeur inventée écartée (%s)", key)
            continue
        proposed[key] = value.strip()

    from services import couts_ia
    from services.ai import appels
    cost_usd = couts_ia.calculer(appels.modele_de(usage, _ROLE), usage)[0]
    usage_out = {**usage, "cost_usd": round(cost_usd, 6)}
    logger.info(
        "structure-text : %d champs proposés, in=%d out=%d tokens, coût=%.6f USD",
        len(proposed), usage["input_tokens"], usage["output_tokens"], cost_usd,
    )
    return proposed, usage_out
