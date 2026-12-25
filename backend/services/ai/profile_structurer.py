"""
Reformulation du texte libre du profil (C7), rôle `MODELE_PETIT`.

L'utilisateur décrit ses moyens/équipe/activité en langage libre ; le modèle
structure vers les champs du profil. Le résultat est une PROPOSITION
(preview) que l'utilisateur valide/édite — jamais d'écriture directe.

Anti-invention à deux étages :
  1. Prompt strict (n'extraire QUE ce qui est écrit).
  2. Garde DÉTERMINISTE post-modèle (`_fidele`) : une valeur qui porte un
     nombre ou un mot que le texte saisi ne contient pas est écartée et
     loggée ; l'orthographe corrigée et les mots de liaison (« Entreprise
     de… ») ne comptent pas comme une invention.

Coût loggé à chaque appel (une fraction de centime par structuration).
"""
import asyncio
import json
import logging
import re
import unicodedata
from difflib import SequenceMatcher
from typing import Tuple

from services.journaux import mot_cle
from services.sans_accents import sans_accents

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
    """Garde d'une valeur COPIÉE d'un document (dépôts de Mon entreprise) :
    les termes significatifs de la valeur (mots > 3 lettres et nombres)
    doivent tous exister dans le texte — un chiffre compte présent si son
    équivalent en lettres l'est."""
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


# Une phrase remise au propre dit « Entreprise de 24 personnes, basée à… » : ces mots n'apprennent rien, le texte saisi n'a
# pas à les contenir. « plus », « moins », « toute » ou « salariés » n'y sont pas : ils changent ce qui est dit.
_MOTS_NEUTRES = frozenset(
    "entreprise societe nous notre sommes avons elle sont cette dont avec dans pour ainsi aussi entre jusqu type btp "
    "principalement notamment essentiellement egalement environ autour alentours rayon perimetre secteur zone depuis "
    "annee annees creee creation fondee basee situee implantee installee specialisee specialise "
    "dispose disposons disposant possede compte comptant compose composee constituee comprend comprenant "
    "intervient intervenons intervention interventions intervenant travaille realise realisation realisons effectue "
    "activite activites travaux chantier chantiers equipe equipes effectif personne personnes collaborateurs "
    "parc materiel materiels vehicule vehicules moyens informatique informatiques logiciel logiciels "
    "tonne tonnes kilometre kilometres metre metres carre carres heures".split())

_EN_LETTRES = {mot: n for n, mots in {
    1: "un une", 2: "deux", 3: "trois", 4: "quatre", 5: "cinq", 6: "six", 7: "sept", 8: "huit", 9: "neuf", 10: "dix",
    11: "onze", 12: "douze", 13: "treize", 14: "quatorze", 15: "quinze", 16: "seize", 20: "vingt vingts", 30: "trente",
    40: "quarante", 50: "cinquante", 60: "soixante", 100: "cent cents", 1000: "mille"}.items() for mot in mots.split()}


def _en_mots(texte: str) -> list[str]:
    """Les mots et les nombres du texte, sans accent ni majuscule ; « 1 200 m² » donne « 1200 », « m2 »."""
    plat = re.sub(r"(?<!\d)\d{1,3}(?:[ .]\d{3})+(?!\d)", lambda m: re.sub(r"\D", "", m.group()), sans_accents(texte).lower())
    return re.findall(r"\d+|[a-z][a-z0-9]*", plat)


def _nombres(mots: list[str]) -> tuple[set[str], set[str]]:
    """Les nombres écrits, en chiffres ou en lettres (« vingt-quatre » vaut « 24 »), et les mots qui les portent."""
    nombres, porteurs, suite = set(), set(), []

    def fermer():
        total = courant = 0
        for n in suite:
            if n == 1000:
                total, courant = total + max(courant, 1) * 1000, 0
            elif n == 100:
                courant = max(courant, 1) * 100
            elif n == 20 and courant % 100 == 4:              # quatre-vingt
                courant += 76
            else:
                courant += n
        if suite and suite != [1]:                            # « une grue » : un article, pas un compte
            nombres.add(str(total + courant))
        suite.clear()
    for i, mot in enumerate(mots):
        if mot in _EN_LETTRES:
            suite.append(_EN_LETTRES[mot])
            porteurs.add(mot)
        elif not (mot == "et" and suite and mots[i + 1:i + 2] in (["un"], ["une"], ["onze"])):      # vingt et un
            fermer()
            if mot.isdigit():
                nombres.add(mot.lstrip("0") or "0")
    fermer()
    return nombres, porteurs


def _meme_mot(mot: str, du_texte: set[str]) -> bool:
    """Le mot est dans le texte, à l'accord, à la faute de frappe ou à la famille près (« maconerie », « couvreur »)."""
    if any(mot in m for m in du_texte):
        return True
    for m in du_texte - _MOTS_NEUTRES:                        # « entretien » ressemble à « entreprise »
        commun = next((i for i, (a, b) in enumerate(zip(mot, m)) if a != b), min(len(mot), len(m)))
        if commun >= 5 and commun >= 0.6 * min(len(mot), len(m)):
            return True
        if commun >= 4 and SequenceMatcher(None, mot, m, autojunk=False).ratio() >= 0.7:
            return True
    return False


def _fidele(valeur: str, texte: str) -> bool:
    """La phrase remise au propre ne dit-elle que ce que dit le texte saisi ? Chaque nombre doit y être, entier, et chaque
    sigle ; chaque mot de plus de trois lettres aussi (`_meme_mot`), sauf ceux qui n'apprennent rien."""
    mots, source = _en_mots(valeur), _en_mots(texte)
    nombres, porteurs = _nombres(mots)
    connus, lettres = _nombres(source)
    connus |= {str(_EN_LETTRES[m]) for m in lettres} | set(re.findall(r"\d+", texte))      # « deux trois camions », « 12 180 »
    du_texte = set(source)
    sigles = {s.lower() for s in re.findall(r"\b[A-Z]{2,3}\b", sans_accents(valeur))}
    if not (nombres <= connus and sigles - _MOTS_NEUTRES <= du_texte):
        return False
    return all(_meme_mot(m, du_texte) for m in set(mots) - porteurs - _MOTS_NEUTRES if len(m) > 3 and not m.isdigit())


async def structure_profile_text(text: str) -> Tuple[dict, dict]:
    """Texte libre → (champs proposés filtrés, usage+coût). Hors de la boucle : l'appel comme la relecture des mots."""
    return await asyncio.to_thread(_structurer, text)


def _structurer(text: str) -> Tuple[dict, dict]:
    fields, usage = _call_haiku(text)
    proposed: dict = {}
    for key, value in fields.items():
        if key not in STRUCTURABLE_FIELDS:
            logger.warning("structure-text : champ hors whitelist écarté : %s", mot_cle(key))
            continue
        if not isinstance(value, str) or not value.strip():
            continue
        if not _fidele(value, text):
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
