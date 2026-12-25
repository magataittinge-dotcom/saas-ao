"""Les modèles d'IA de Synorix : le SEUL fichier où figurent des noms de versions, avec leurs tarifs.

DONNÉES SEULES : aucune fonction, aucun import. La logique (lecture des variables, paramètres à envoyer, tarif) est
dans `services/ai/modeles.py`, seul module à lire ce fichier.

Une variable d'environnement désigne un RÔLE, jamais une version : le nom du rôle EST le nom de la variable
(`MODELE_REDACTION=claude-sonnet-4-6` pour forcer la rédaction sur Sonnet 4.6). Vide ou absente : le défaut ci-dessous.
Une variable qui désigne un modèle Anthropic absent de `MODELES` fait refuser le démarrage de l'API.

Changer de modèle par défaut : ajouter sa fiche dans `MODELES` (tarifs lus sur la page officielle, avec la date), puis
changer le `defaut` du rôle. Aucun autre fichier n'a à connaître le nom d'une version. La marche complète (veille, tarif,
banc d'essai, bascule par variable, retour arrière) : docs/changer-de-modele.md.
"""

# ── Les rôles ─────────────────────────────────────────────────────────────────────────────────────────────────────────
# `defaut` : le modèle d'aujourd'hui. `etapes` : ce qui l'utilise. `tarif_compte` : False pour un autre fournisseur
# (Voyage) dont le coût n'est pas inscrit dans `couts_ia` : le contrôle des tarifs ne l'exige pas.

ROLES = {
    "MODELE_ANALYSE_FIN": {
        "defaut": "claude-sonnet-4-6",
        "etapes": "Analyse du DCE, passe 1 (pièces administratives : RC, CCAP, AE).",
        "tarif_compte": True,
    },
    "MODELE_ANALYSE_RAPIDE": {
        "defaut": "claude-sonnet-4-6",
        "etapes": "Analyse du DCE, passe 2 : pièces techniques communes et pièces propres à chaque lot.",
        "tarif_compte": True,
    },
    "MODELE_LECTURE_COURTE": {
        "defaut": "claude-sonnet-4-6",
        "etapes": "Filet des lots (lots que la lecture déterministe n'a pas trouvés), import d'un ancien mémoire.",
        "tarif_compte": True,
    },
    "MODELE_REDACTION": {
        "defaut": "claude-sonnet-5-5",
        "etapes": "Génération du mémoire, « Refaire cette partie », réécriture d'un passage, fonctions C1 et C2. "
                  "Ancien nom de la variable : MEMOIRE_MODELE (lu tant que MODELE_REDACTION est vide).",
        "tarif_compte": True,
    },
    "MODELE_PETIT": {
        "defaut": "claude-haiku-4-5-20251001",
        "etapes": "Reformulation du profil, lecture des dépôts de Mon entreprise, « Préparer les questions », "
                  "pré-vol de la clé, fonctions C3 et C4, contexte des articles du corpus juridique.",
        "tarif_compte": True,
    },
    "MODELE_PLONGEMENT": {
        "defaut": "voyage-context-3",
        "etapes": "Corpus juridique (éteint en V1) : plongements des articles et des questions. Fournisseur Voyage, "
                  "non compté dans couts_ia.",
        "tarif_compte": False,
    },
    "MODELE_RECLASSEMENT": {
        "defaut": "rerank-2.5",
        "etapes": "Corpus juridique (éteint en V1) : reclassement des articles retrouvés. Fournisseur Voyage, "
                  "non compté dans couts_ia.",
        "tarif_compte": False,
    },
}

# ── Les modèles Anthropic et leurs tarifs ─────────────────────────────────────────────────────────────────────────────
# Prix en dollars par million de jetons. `facteur_lecture_cache` et `facteur_ecriture_cache` (cache de 5 minutes)
# multiplient le prix d'entrée, comme dans `services/couts_ia.py`.
# `palier` (facultatif) : prix au-delà d'une longueur de requête (tous les jetons d'entrée, lectures et écritures de
# cache comprises). `temperature_acceptee` : False = ne jamais l'envoyer. `reflexion` : la valeur de `thinking` à
# envoyer pour couper la réflexion par défaut (None = rien à envoyer).
#
# Tarifs : https://platform.claude.com/docs/en/about-claude/pricing , tableau « Model pricing », lu le 13/12/2026.
# Réflexion : https://platform.claude.com/docs/en/build-with-claude/thinking , lu le 13/12/2026.

MODELES = {
    "claude-haiku-4-5-20251001": {
        # Page des tarifs, lue le 13/12/2026 : entrée 1 $, sortie 5 $, écriture 5 min 1,25 $, lecture 0,10 $.
        "entree": 1.00,
        "sortie": 5.00,
        "facteur_lecture_cache": 0.10,
        "facteur_ecriture_cache": 1.25,
        "palier": None,
        # La documentation lue ne le dit pas ; aucun appelant ne l'envoie aujourd'hui : marquée acceptée.
        "temperature_acceptee": True,
        # Réflexion éteinte par défaut : rien à envoyer.
        "reflexion": None,
    },
    "claude-sonnet-4-6": {
        # Page des tarifs, lue le 13/12/2026 : entrée 3 $, sortie 15 $, écriture 5 min 3,75 $, lecture 0,30 $.
        "entree": 3.00,
        "sortie": 15.00,
        "facteur_lecture_cache": 0.10,
        "facteur_ecriture_cache": 1.25,
        "palier": None,
        # La documentation lue ne le dit pas ; prouvé par la production : l'analyse envoie `temperature=0`.
        "temperature_acceptee": True,
        # « On Claude Opus 4.8, Claude Opus 4.7, Claude Opus 4.6, and Claude Sonnet 4.6, thinking is off until you
        # set » (page thinking, 13/12/2026) : rien à envoyer.
        "reflexion": None,
    },
    "claude-sonnet-5-5": {
        # Page des tarifs, lue le 13/12/2026 : entrée 2 $, sortie 10 $, écriture 5 min 2,50 $, lecture 0,10 $.
        "entree": 2.00,
        "sortie": 10.00,
        # Lecture du cache à 0,05 × l'entrée, soit 0,10 $ (et non 0,10 × comme les autres modèles) : page des tarifs,
        # tableau « Claude Sonnet 5.5 | 0.05x | $0.10 USD », relue le 18/12/2026.
        "facteur_lecture_cache": 0.05,
        "facteur_ecriture_cache": 1.25,
        "palier": None,
        # « Sampling parameters return an error. Remove `temperature`, `top_p`, and `top_k`. »
        # https://platform.claude.com/docs/en/models/sonnet-5-5/migration-guide , lu le 13/12/2026.
        "temperature_acceptee": False,
        # Réflexion allumée par défaut. « To turn off up-front thinking on Claude Sonnet 5.5, send
        # `thinking: {"type": "between_tools"}`. » (`disabled` renvoie 400.) Page thinking, 13/12/2026.
        "reflexion": {"type": "between_tools"},
    },
    "claude-haiku-5-5": {
        # Essayé plus tard par un banc d'essai, jamais par défaut.
        # Page des tarifs, lue le 13/12/2026, ligne « Claude Haiku 5.5 (for prompts up to 100,000 tokens) » :
        # entrée 0,10 $, sortie 0,50 $, écriture 5 min 0,125 $, lecture 0,01 $.
        "entree": 0.10,
        "sortie": 0.50,
        "facteur_lecture_cache": 0.10,
        "facteur_ecriture_cache": 1.25,
        # Ligne « Claude Haiku 5.5 (for prompts over 100,000 tokens) » : entrée 0,50 $, sortie 2,50 $, écriture
        # 5 min 0,625 $, lecture 0,05 $. « a request whose prompt is over 100,000 tokens pays higher prices » ; la
        # longueur compte tous les jetons d'entrée, lectures et écritures de cache comprises.
        "palier": {
            "au_dela_de_jetons": 100_000,
            "entree": 0.50,
            "sortie": 2.50,
            "facteur_lecture_cache": 0.10,
            "facteur_ecriture_cache": 1.25,
        },
        # « On Claude Haiku 5.5, omit `temperature`, `top_p`, and `top_k` »
        # https://platform.claude.com/docs/en/models/haiku-5-5/migration-guide , lu le 13/12/2026.
        "temperature_acceptee": False,
        # Réflexion allumée par défaut. « Claude Haiku 5.5 also has thinking on by default and accepts
        # thinking: {type: "disabled"} at effort high or below » (`between_tools` renvoie 400). Page thinking.
        "reflexion": {"type": "disabled"},
    },
}

# ── Les familles, de la version la plus récente à la plus ancienne ─────────────────────────────────────────────────────
# Sert au modèle de secours d'un appel : un modèle qui décline, n'existe plus ou reste surchargé laisse la place au
# précédent de sa famille (au plus récent, quand c'est le plus ancien qui servait).

FAMILLES = {
    "haiku": ("claude-haiku-5-5", "claude-haiku-4-5-20251001"),
    "sonnet": ("claude-sonnet-5-5", "claude-sonnet-4-6"),
}

# L'ancien nom de la variable de MODELE_REDACTION, lu par `config.get_settings().MEMOIRE_MODELE` tant que le nouveau
# nom est vide (le démarrage avertit alors de renommer la variable).
ANCIEN_NOM_REDACTION = "MEMOIRE_MODELE"
