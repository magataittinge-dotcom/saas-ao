"""Les modèles d'IA de Synorix : le SEUL fichier où figurent des noms de versions, avec leurs tarifs.

DONNÉES SEULES : aucune fonction, aucun import. La logique (lecture des variables, paramètres à envoyer, tarif) est
dans `services/ai/modeles.py`, seul module à lire ce fichier.

Chaque étape a un RÔLE ; chaque rôle, une FAMILLE et un EFFORT choisis d'après la difficulté de la tâche. C'est la version
la plus récente de la famille qui sert ; si elle décline, n'existe plus ou reste surchargée, la précédente prend le relais,
ou la plus récente d'une famille plus forte (`secours`).

Une version qui sort ensuite s'adopte sans toucher à ce fichier : la veille du lundi lit son prix, lui fait passer un examen,
puis range sa fiche dans la table `versions_ia` (`services/ai/adoption.py`). Une fiche écrite ici l'emporte sur la sienne.
La marche complète (à la main, essai, retour arrière) : docs/changer-de-modele.md.

Une variable d'environnement au nom du rôle force une version (`MODELE_REDACTION=claude-sonnet-5-5`), le temps d'un essai ou
d'un retour arrière. Si elle désigne un modèle Anthropic absent de `MODELES`, l'API refuse de démarrer.
"""

# ── Les rôles ─────────────────────────────────────────────────────────────────────────────────────────────────────────
# `effort` : la réflexion demandée au modèle quand elle se dose (un appel plus simple que son rôle peut en demander moins).
# `secours` (facultatif) : la famille qui prend le relais, quand la version précédente de la sienne n'a pas fait ses preuves là.
# `etapes` : ce qui l'utilise. `tarif_compte` : False pour un autre fournisseur (Voyage), qui a un `defaut` au lieu d'une
# famille et dont le coût n'est pas inscrit dans `couts_ia` : le contrôle des tarifs ne l'exige pas.

ROLES = {
    "MODELE_ANALYSE_FIN": {
        # Haiku y lit les mêmes faits, mais range mal ce que demande un CCAP : une assurance à prouver après la notification
        # devient une pièce de la candidature (essai du 25/12/2026).
        "famille": "sonnet",
        "effort": "medium",
        "etapes": "Analyse du DCE, passe 1 (pièces administratives : RC, CCAP, AE) ; « Préparer les questions ».",
        "tarif_compte": True,
    },
    "MODELE_ANALYSE_RAPIDE": {
        # Essai du 25/12/2026 sur quatre CCTP réels et un inventé : Haiku 5.5 garde autant de valeurs et cite plus d'obligations
        # que Sonnet 5.6, sans rien inventer, pour vingt fois moins cher. « Use `high` for […] strict instruction following »
        # (https://platform.claude.com/docs/en/build-with-claude/effort , lu le 25/12/2026).
        "famille": "haiku",
        "effort": "high",
        "secours": "sonnet",
        "etapes": "Analyse du DCE, passe 2 : pièces techniques communes et pièces propres à chaque lot.",
        "tarif_compte": True,
    },
    "MODELE_LECTURE_COURTE": {
        "famille": "sonnet",
        "effort": "low",
        "etapes": "Filet des lots (lots que la lecture déterministe n'a pas trouvés), import d'un ancien mémoire.",
        "tarif_compte": True,
    },
    "MODELE_REDACTION": {
        "famille": "sonnet",
        "effort": "medium",
        "etapes": "Génération du mémoire, « Refaire cette partie » ; réécriture d'un passage, fonctions C1 et C2. "
                  "Ancien nom de la variable : MEMOIRE_MODELE (lu tant que MODELE_REDACTION est vide).",
        "tarif_compte": True,
    },
    "MODELE_PETIT": {
        "famille": "haiku",
        "effort": "medium",
        "etapes": "Reformulation du profil, lecture des dépôts de Mon entreprise, pré-vol de la clé, fonctions C3 et C4, "
                  "contexte des articles du corpus juridique.",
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
# `famille` et `sorti_le` : ce qui dit laquelle sert. Prix en dollars par million de jetons. `facteur_lecture_cache` et
# `facteur_ecriture_cache` (cache de 5 minutes) multiplient le prix d'entrée, comme dans `services/couts_ia.py`.
# `palier` (facultatif) : prix au-delà d'une longueur de requête (tous les jetons d'entrée, lectures et écritures de
# cache comprises). `temperature_acceptee` : False = ne jamais l'envoyer. `reflexion` : comment la régler. « effort » : elle
# se dose (`output_config.effort`, celui du rôle) ; un dictionnaire : la valeur de `thinking` qui la coupe ; None : le modèle
# n'en a pas d'office, rien à envoyer.
#
# Tarifs : https://platform.claude.com/docs/en/about-claude/pricing , tableau « Model pricing », lu le 25/12/2026.
# Réflexion : https://platform.claude.com/docs/en/build-with-claude/thinking , lu le 13/12/2026.

MODELES = {
    "claude-sonnet-5-6": {
        "famille": "sonnet",
        "sorti_le": "2026-12-21",
        # Page des tarifs, lue le 25/12/2026 : entrée 2 $, sortie 10 $, écriture 5 min 2,50 $, lecture 0,10 $.
        "entree": 2.00,
        "sortie": 10.00,
        "facteur_lecture_cache": 0.05,
        "facteur_ecriture_cache": 1.25,
        "palier": None,
        # https://platform.claude.com/docs/en/models/sonnet-5-6/migration-guide , lu le 25/12/2026 : `temperature` refusée,
        # la réflexion ne se coupe pas, `output_config.effort` est son seul réglage.
        "temperature_acceptee": False,
        "reflexion": "effort",
    },
    "claude-haiku-4-5-20251001": {
        "famille": "haiku",
        "sorti_le": "2025-10-15",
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
        "famille": "sonnet",
        "sorti_le": "2026-02-17",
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
        "famille": "sonnet",
        "sorti_le": "2026-09-28",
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
        "famille": "haiku",
        "sorti_le": "2026-10-07",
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
        # Réflexion allumée par défaut. Le guide de migration conseille de la doser par l'effort plutôt que de la couper.
        "reflexion": "effort",
    },
}

# ── La place de la réflexion ───────────────────────────────────────────────────────────────────────────────────────────
# Les jetons ajoutés à ceux du texte dans `max_tokens`, par effort : la réflexion y compte, et une place trop courte
# couperait la réponse. Seuls les jetons écrits se paient. Le guide de migration de Sonnet 5.6 en conseille 16 000 de plus
# pour un document, à l'effort « low ». Texte et réflexion : 128 000 au plus par réponse.

PLACE_DE_LA_REFLEXION = {"low": 16_000, "medium": 24_000, "high": 64_000}

# L'ancien nom de la variable de MODELE_REDACTION, lu par `config.get_settings().MEMOIRE_MODELE` tant que le nouveau
# nom est vide (le démarrage avertit alors de renommer la variable).
ANCIEN_NOM_REDACTION = "MEMOIRE_MODELE"
