"""Import de mémoire existant — parsing structuré pour réutilisation.

Analyse un mémoire technique fourni par l'utilisateur (modèle du rôle de lecture courte) et le découpe en
sections taggées (méthodologie, sécurité, etc.) réutilisables comme base/bibliothèque
pour de futures générations ("Utiliser comme référence").
"""
import asyncio
import anthropic
from config import get_settings
from services.ai import appels

settings = get_settings()
SORTIE_MAX = 4_000

IMPORT_SYSTEM = (
    "Tu es un expert en appels d'offres BTP. "
    "Tu analyses des mémoires techniques et en extrais les informations structurées. "
    "Tu réponds UNIQUEMENT avec un objet JSON valide, sans texte avant ni après."
)

_IMPORT_PROMPT_TEMPLATE = (
    "Analyse ce mémoire technique BTP et extrais les informations suivantes au format JSON :\n"
    '{\n'
    '  "date_creation": "date de création de l\'entreprise (ex: 2005, Octobre 2020...)",\n'
    '  "gerant_nom": "nom complet du gérant",\n'
    '  "gerant_titre": "titre ou fonction du gérant (ex: Gérant, PDG...)",\n'
    '  "zone_intervention": "zone géographique d\'intervention",\n'
    '  "historique": "historique et parcours de l\'entreprise (texte complet)",\n'
    '  "activites": "activités principales (texte complet)",\n'
    '  "chiffre_affaires": [{"annee": "2023", "montant": "1 200 000 €"}],\n'
    '  "organigramme_description": "description de l\'organigramme et des équipes",\n'
    '  "postes_cles": [{"poste": "Gérant", "nom": "Jean Dupont", "role": "description du rôle"}],\n'
    '  "moyens_informatiques": "liste des moyens informatiques",\n'
    '  "vehicules": "liste des véhicules",\n'
    '  "materiel": "liste du matériel",\n'
    '  "demarche_qualite": "démarche qualité de l\'entreprise",\n'
    '  "procedure_demarrage": "procédure de démarrage de chantier",\n'
    '  "gestion_securite": "dispositions relatives à la sécurité",\n'
    '  "traitement_dechets": "traitement des déchets",\n'
    '  "mesures_environnementales": "mesures environnementales",\n'
    '  "fournisseurs_principaux": "liste des fournisseurs principaux"\n'
    '}\n\n'
    "Règles :\n"
    "- Extrais uniquement ce qui est présent dans le document\n"
    "- Pour les champs absents, utilise null\n"
    "- Pour chiffre_affaires, extrais tous les chiffres trouvés\n"
    "- Pour postes_cles, extrais tous les postes mentionnés avec leur description\n"
    "- Conserve le texte original, ne paraphrase pas\n"
    "- Retourne le JSON et rien d'autre\n\n"
    "DOCUMENT :\n"
)


class MemoireImporter:
    ROLE = "MODELE_LECTURE_COURTE"   # modèle résolu à l'appel (services/ai/modeles.py)

    def __init__(self):
        # Synchronous client — more reliable for long-running calls
        self.client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY)

    async def extract(self, text: str) -> dict:
        prompt = _IMPORT_PROMPT_TEMPLATE + text[:60_000]
        return await asyncio.to_thread(self._sync_call, prompt)

    def _sync_call(self, prompt: str) -> dict:
        """L'appel au modèle, joué dans un fil. Ses jetons vont à la collecte de la route (`couts_ia`), même s'il échoue."""
        reponse = appels.en_flux(self.client, self.ROLE, systeme=IMPORT_SYSTEM, message=prompt, sortie=SORTIE_MAX,
                                 etape="import_memoire", temperature=0, lisible=lambda texte: bool(appels.objet_json(texte)))
        return appels.objet_json(reponse.texte)
