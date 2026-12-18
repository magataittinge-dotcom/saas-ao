# Où part le coût d'IA d'une analyse — mesure du 13/12/2026

Mesure en lecture seule : aucun fichier de l'application modifié, aucun appel à un modèle, aucune migration.
Référence : l'analyse réelle du lot 05 du dossier Gueux (recette du 2/11/2026), 2,497 $ soit 2,30 € au taux de 0,92.

**Ce qui est mesuré** vient du journal de la recette, une ligne par appel
(`/home/omarov/sprint-ozcan-wt/tmp-recette/api-locale-phaseA.log`, 26 lignes `jetons etape=…`, hors dépôt).
**Ce qui est estimé** est marqué « estimé ». Aucun essai multi-lots réel n'existe : tout chiffre « 10 lots » est estimé.

## En bref

- La **sortie** pèse 57 % du coût, l'écriture de cache 26 %, l'entrée 12 %, la lecture de cache 5 %.
- La **passe commune** de passe 2 pèse 47 %, la passe 1 31 %, les pièces propres au lot 22 %.
- Le levier le plus fort est le **modèle** : au tarif officiel, la passe 2 sur Haiku 5.5 ferait passer un lot de 2,30 € à environ 0,67 € (estimé), sous réserve d'un essai de qualité sur Gueux.
- Si cet essai réussit, le chantier « lecture unique des pièces communes » ne rapporte presque plus rien en euros. Il faut donc faire l'essai de modèle **avant** de décider ce chantier.
- Correction d'un chiffre repris jusqu'ici : la passe 1 de Gueux compte **7 appels, pas 4**, et un lot fait **26 appels, pas 23**. Les 23 sont les appels qui relisent le cache. Les unités décomptées (1, 2, 5 et 6 unités pour 1, 3, 9 et 10 lots) ne changent pas.

## 1. Inventaire des appels

Appels pour un lot de Gueux : 26 appels d'analyse et 1 appel de pré-vol. Tous les autres sites : 0.

| Étape | Fichier:ligne | Modèle | max_tokens | Cache | Flux | Appels (1 lot Gueux) |
|---|---|---|---|---|---|---|
| Analyse : passe 1 (exigences administratives, faits du marché) | `services/ai/dce_analyzer.py:623` | `claude-sonnet-4-6`, en dur (`:624`) | 16 384 | prompt système et référentiels | oui | 7 |
| Analyse : passe 2, pièces communes | même site | idem | 16 384 | prompt système et référentiels, plus le texte de chaque tranche (`:269`) | oui | 15 |
| Analyse : passe 2, pièces propres au lot | même site | idem | 16 384 | prompt système et référentiels | oui | 4 |
| Pré-vol de la clé | `services/ai/api_preflight.py:40` | Haiku 4.5, en dur | 1 | non | non | 1 (gardé 120 s, absent de `couts_ia`) |
| Filet des lots | `services/ai/lot_fallback.py:118` | Sonnet 4.6, en dur | 2 000 | non | non | 0 (seulement si la détection échoue) |
| Mémoire, « Refaire » | `services/ai/memoire_generator.py:939` | Sonnet 5.5, ou `MEMOIRE_MODELE` | 32 000 | système, organisation, dossier | oui | hors analyse (0,87 € mesuré le 2/11) |
| Réécriture d'un passage | `services/ai/passage_rewriter.py:76` | comme le mémoire | 1 024 à 8 000 | non | non | hors analyse |
| Import d'un ancien mémoire | `services/ai/memoire_importer.py:75` | Sonnet 4.6, en dur | 4 000 | non | oui | hors analyse |
| Reformulation du profil | `services/ai/profile_structurer.py:62` | Haiku 4.5, en dur | 1 500 | non | non | hors analyse |
| Lecture des dépôts | `services/ai/depot_extracteur.py:78` | Haiku 4.5, en dur | 3 000 | non | non | hors analyse |
| « Préparer les questions » | `services/points_eclaircir.py:250` | Haiku 4.5, en dur | 2 500 | non | non | hors analyse |
| Fonctions C1 à C4 (éteintes) | `services/ai/fonctions_c.py:42` | Sonnet 5.5 (C1, C2), Haiku 4.5 (C3, C4) | 700 à 12 000 | non | non | 0 |
| Corpus juridique (éteint) | `services/rag/contextualizer.py:38`, `embedder.py:108`, `retriever.py:99` | Haiku 4.5, `voyage-context-3`, `rerank-2.5` | 4 000 | non | non | 0 |

Sans modèle, vérifié par lecture : tri des pièces, détection des lots (`lot_detector.py`), dédoublonnage, ancrage des citations, critères, scores. Il n'existe pas d'étape de contrôle croisé.

Relances : 3 tentatives dans `_sync_call` (`dce_analyzer.py:612`), plus 2 relances internes du SDK (client créé sans `max_retries`, `:328`). Une tentative échouée n'écrit pas de ligne de jetons : son coût n'est ni journalisé ni vu par la garde de coût. Sur Gueux, aucune relance (chaque tranche apparaît une fois). Une sortie tronquée n'est pas relancée.

## 2. Modèles écrits en dur

| Identifiant | Où (exécution) | Variable d'environnement |
|---|---|---|
| `claude-sonnet-4-6` | `dce_analyzer.py:624`, `lot_fallback.py:24`, `memoire_importer.py:57` | aucune |
| `claude-sonnet-5-5` | `memoire_generator.py:106-107` | `MEMOIRE_MODELE` (seule variable de modèle du dépôt ; couvre mémoire, « Refaire », réécriture, C1, C2) |
| `claude-opus-4-7` | `memoire_generator.py:450` (repli jamais atteint) | aucune |
| `claude-haiku-4-5-20251001` | `couts_ia.py:20`, `profile_structurer.py:25`, `points_eclaircir.py:24`, `api_preflight.py:18`, `fonctions_c.py:18`, `rag/contextualizer.py:18`, littéral dans `routers/memoire_config.py:66` | aucune |
| `voyage-context-3`, `rerank-2.5` | `rag/embedder.py:19`, `rag/retriever.py:22` | aucune |

- Hors exécution : 85 lignes dans 21 fichiers de tests, dont 13 fichiers qui affirment la chaîne exacte et casseraient au changement ; `CLAUDE.md`, `docs/ARCHITECTURE_V2.md` et une cinquantaine de fichiers de `docs/`. Le front n'en contient aucun.
- Les **tarifs** sont en dur en quatre endroits : `services/couts_ia.py:25-29` (la référence), `scripts/couts_journal.py:26-30`, `profile_structurer.py:29-30`, `rag/contextualizer.py:19-20`.
- Un modèle sans tarif est compté au tarif le plus cher (`couts_ia.py:31`). Passer à un modèle absent de la table gonflerait donc le budget décompté.
- Écart avec le tarif officiel (corrigé le 18/12, tranche 1-5) : la table comptait la lecture de cache de Sonnet 5.5 à 0,10 fois l'entrée, la page officielle dit 0,05 ; `config/modeles_ia.py` porte désormais 0,05. Les coûts du mémoire mesurés avant cette date sont légèrement surestimés.

## 3. Répartition des 2,30 € de Gueux (mesurée)

Somme des 26 lignes du journal, tarif de `couts_ia.py` pour Sonnet 4.6. Le total retombe sur 2,497 $ sans écart.

| Étape | Appels | Entrée | Lecture cache | Écriture cache | Sortie | $ | € | Part |
|---|---|---|---|---|---|---|---|---|
| Passe 1 | 7 | 64 492 | 130 956 | 21 826 | 30 258 | 0,769 | 0,71 | 31 % |
| Passe 2, pièces communes | 15 | 945 | 260 456 | 134 642 | 39 868 | 1,184 | 1,09 | 47 % |
| Passe 2, pièces du lot | 4 | 33 471 | 44 661 | 14 887 | 24 989 | 0,545 | 0,50 | 22 % |
| **Total** | **26** | **98 908** | **436 073** | **171 355** | **95 115** | **2,497** | **2,30** | |

| Nature | Jetons | Prix par million | $ | Part |
|---|---|---|---|---|
| Sortie | 95 115 | 15,00 | 1,427 | 57 % |
| Écriture de cache | 171 355 | 3,75 | 0,643 | 26 % |
| Entrée non cachée | 98 908 | 3,00 | 0,297 | 12 % |
| Lecture de cache | 436 073 | 0,30 | 0,131 | 5 % |

Ce qui est relu en cache n'est pas le dossier : c'est le prompt système et les référentiels du métier, environ 15 000 à 22 000 jetons, relus par 23 appels sur 26 (déduit des lignes : 21 826, 18 604 et 14 887 jetons selon la passe).

Limites de la mesure : un seul lot, un seul dossier, aucune durée par étape. La table `couts_ia` ne garde pas l'étape (une ligne par modèle et par travail) et la base locale ne contient aucune ligne d'analyse. Le journal de l'API est écrasé à chaque redémarrage : seule la copie de la recette a gardé ces lignes.

## 4. Gaspillage

Classé par poids sur un lot de Gueux. Les pourcentages sont estimés, sauf mention.

1. **Pièces communes relues pour chaque lot.** `routers/analysis.py:762-763`. Chaque lot de plus repaie les 15 appels, sortie comprise : 0,78 $ si le cache tient, 1,18 $ s'il a expiré. La passe commune dure plus longtemps que les 5 minutes du cache (estimé à 7 minutes), donc le deuxième lot arrive probablement après l'expiration.
2. **Sortie verbeuse, 57 % du coût.** Environ 110 jetons par exigence, dont 30 pour une citation de 100 caractères que le code retrouve ensuite lui-même dans le texte (`excerpt_anchor.py`), et un champ `source_document` que le code connaît déjà. Gain possible : 20 à 30 % de la sortie.
3. **Écriture de cache sur des tranches jamais relues** (mesuré). `dce_analyzer.py:267-270` marque chaque tranche commune pour le cache même quand un seul lot est lancé : 116 038 jetons payés 1,25 fois pour rien, soit 0,087 $.
4. **Trois préfixes différents pour les mêmes référentiels.** Le prompt de la passe précède les référentiels, donc ils sont écrits en cache trois fois au lieu d'une : environ 0,10 $.
5. **Référentiels sans rapport avec la passe.** Les normes techniques partent en passe 1, qui interdit le technique ; la réglementation et les pièges partent en passe 2, qui interdit l'administratif : 2 à 3 %.
6. **Faits du marché redemandés à chaque tranche de passe 1**, alors que seule la première valeur non vide est gardée (`dce_analyzer.py:297-315`) : 2 à 3 %.
7. **Quotas d'exigences écrits pour la passe entière** mais lus par chaque tranche (`prompts.py:670-672`, `749-751`) : une tranche pauvre est poussée à remplir. Non chiffrable sans essai.
8. **Un appel par document, sans fusion des petits** (`dce_analyzer.py:273-283`) : coût faible (0,005 $ de relecture par appel), surtout du temps perdu.
9. **Modèle figé** sur Sonnet 4.6, plus cher que Sonnet 5.5 au tarif officiel.

Ce qui n'est pas du gaspillage : aucun texte n'est lu à la fois en passe 1 et en passe 2 ; le recouvrement entre tranches pèse 1 % ; aucun horodatage ne casse le cache ; le pré-vol coûte moins de 0,001 $.

API Batch : la seule étape lourde qui tolérerait un délai est la passe 2 des lots au-delà du premier. Elle perdrait la barre de progression en direct, la garde de coût avant chaque appel et le remboursement par lot. Les autres étapes sont attendues par l'utilisateur à l'écran.

## 5. Tarifs officiels (lus le 13/12/2026)

Source : <https://platform.claude.com/docs/en/about-claude/pricing>, tableau « Model pricing », en dollars par million de jetons.

| Modèle | Entrée | Écriture 5 min | Écriture 1 h | Lecture cache | Sortie | Batch entrée / sortie |
|---|---|---|---|---|---|---|
| Sonnet 4.6 | 3 | 3,75 | 6 | 0,30 | 15 | 1,50 / 7,50 |
| Sonnet 5.5 | 2 | 2,50 | 4 | 0,10 | 10 | 1 / 5 |
| Haiku 4.5 | 1 | 1,25 | 2 | 0,10 | 5 | 0,50 / 2,50 |
| Haiku 5.5, requête jusqu'à 100 000 jetons | 0,10 | 0,125 | 0,20 | 0,01 | 0,50 | 0,05 / 0,25 |
| Haiku 5.5, requête au-delà | 0,50 | 0,625 | 1 | 0,05 | 2,50 | 0,25 / 1,25 |
| Opus 4.7 | 5 | 6,25 | 10 | 0,50 | 25 | 2,50 / 12,50 |

- **Jetons plus nombreux sur les modèles récents** (même page) : « Claude 4.7 and later models […] use a newer tokenizer […] This tokenizer produces approximately 30% more tokens for the same text. » Sonnet 4.6 et Haiku 4.5 gardent l'ancien. Tous les calculs ci-dessous appliquent ce facteur 1,3 à Sonnet 5.5 et Haiku 5.5.
- **Cache** (<https://platform.claude.com/docs/en/build-with-claude/prompt-caching>) : écriture 1,25 fois l'entrée pour 5 minutes, 2 fois pour 1 heure ; lecture 0,1 fois, 0,05 pour Sonnet 5.5. Minimum cachable : 1 024 jetons pour Sonnet 4.6, 512 pour Sonnet 5.5 et Haiku 5.5, 4 096 pour Haiku 4.5. Quatre points de cache par requête. La durée repart à chaque lecture. « a cache entry only becomes available after the first response starts ». Une heure : `"cache_control": {"type": "ephemeral", "ttl": "1h"}`.
- **Batch** (<https://platform.claude.com/docs/en/build-with-claude/batch-processing>) : « All usage is charged at 50 percent of the standard API prices », « most batches finishing in less than 1 hour », expiration à 24 heures, pas de flux en direct, cumulable avec le cache.
- Non lu mot pour mot : la fin des pages cache et Batch (taux de réussite du cache en Batch). Aucune page n'affiche de date de mise à jour.

## 6. Plan chiffré

Base : 2,30 € pour 1 lot (mesuré). Pour 10 lots aujourd'hui : **13,30 à 16,60 €** (estimé ; la fourchette dépend de la tenue du cache entre lots).
Les gains ne s'additionnent pas : ils sont donnés chacun seul, puis combinés dans l'ordre recommandé.

| Rang | Levier | Gain sur 1 lot | Gain sur 10 lots | Effort | Risque qualité |
|---|---|---|---|---|---|
| 1 | Passe 2 sur Haiku 5.5, passe 1 sur Sonnet 5.5 | 1,63 € (lot à 0,67 €) | 12 à 15 € (lancement à 1,30 €) | S après la couche du § 7 | élevé tant que non mesuré |
| 2 | Toute l'analyse sur Sonnet 5.5 | 0,36 € | 2,10 à 2,60 € | S après la couche du § 7 | faible |
| 3 | Pas d'écriture de cache des tranches communes pour un seul lot | 0,08 € | 0 | S | nul |
| 4 | Sortie compacte (citation courte, champ redondant retiré) | 0,26 à 0,39 € | 1,50 à 2,80 € | M | moyen (ancrage des citations) |
| 5 | Référentiels en tête, un seul cache, un jeu par passe | 0,09 à 0,14 € | 0,10 à 0,30 € | S à M | faible à moyen |
| 6 | Lecture unique des pièces communes | 0,08 € | 6,50 à 9,80 € | L | moyen (une lecture doit servir tous les lots) |
| 7 | Cache d'une heure pour 2 lots et plus | perte de 0,24 € si appliqué à 1 lot | 3,10 € au plus | S | nul |
| 8 | Batch pour les lots au-delà du premier | 0 | 5,50 à 7,20 € | L | nul sur la qualité, fort sur le parcours |

Détail par levier :

- **Rang 1, modèle par étape.** La passe 2 extrait des exigences techniques avec citation : tâche longue et répétitive, candidate à Haiku. La passe 1 porte les faits du contrat et une règle de décision à dix cas : à garder sur Sonnet. Le filet des lots peut passer sur Haiku 5.5 sans enjeu (petit JSON, gain négligeable). Mémoire, réécriture et import : à ne pas descendre. Variante prudente, toute l'analyse sur Haiku 4.5 (ancien découpage en jetons) : 0,77 € par lot.
- **Rang 2.** Le prix baisse d'un tiers mais les jetons augmentent de 30 % : le gain réel est de 16 %, pas de 33 %. À vérifier avant : l'analyse passe `temperature=0` (`dce_analyzer.py:626`), que le code du mémoire s'interdit sur Sonnet 5.5.
- **Rang 6 après le rang 1.** Si la passe 2 tourne sur Haiku 5.5, la passe commune ne coûte plus que 0,05 € par lot : la lecture unique ne rapporte plus que 0,40 € sur 10 lots. Elle garderait son intérêt pour la durée, pas pour le coût.
- **Rang 7.** Sans objet après le rang 6, et presque sans objet après le rang 1.
- **Rang 8.** Non recommandé : il casse le suivi en direct pour un gain que le rang 1 rend négligeable.

**Vérifier sur Gueux avant de basculer.** Chaque essai est un appel réel, donc soumis à accord : environ 0,10 € pour Haiku 5.5 sur la passe 2, environ 1,90 € pour Sonnet 5.5 sur le lot entier. Relancer le lot 05 avec le modèle candidat et comparer à l'analyse de référence du 2/11 :

1. nombre d'exigences par pièce et par catégorie ;
2. exigences de la référence absentes du candidat, relues une à une ;
3. taux de citations retrouvées dans le texte (référence : 92 à 95 %) ;
4. JSON valide, aucune tranche tronquée ;
5. faits du marché et critères identiques (passe 1) ;
6. coût réel par étape depuis les lignes de jetons, et durée.

Le seuil d'acceptation est à fixer avant l'essai. Pour la sortie compacte et l'ordre des référentiels, même protocole, modèle inchangé.

Ordre recommandé : couche de choix du modèle (§ 7), puis rang 3, puis essais des rangs 2 et 1, puis rang 4. Décider le rang 6 seulement après le résultat du rang 1.

## 7. Couche unique de choix du modèle (décrite, non codée)

- **Un module**, `services/ai/modeles.py`, seul endroit qui connaît les modèles. Une fonction `modele_pour(etape)` ; plus aucun identifiant ailleurs dans le code.
- **Une variable par étape**, lue dans l'environnement :
  `MODELE_ANALYSE_PASSE1`, `MODELE_ANALYSE_COMMUN`, `MODELE_ANALYSE_LOT`, `MODELE_FILET_LOTS`, `MODELE_MEMOIRE` (reprend `MEMOIRE_MODELE`, gardée comme alias), `MODELE_REECRITURE`, `MODELE_IMPORT_MEMOIRE`, `MODELE_PROFIL`, `MODELE_DEPOTS`, `MODELE_QUESTIONS`, `MODELE_PREVOL`, `MODELE_FICHES`, `MODELE_STYLE`, `MODELE_CORPUS`.
- **Aucune valeur par défaut dans le code.** Les valeurs vivent dans `backend/.env.example` et `docs/DEPLOYMENT.md`. Au démarrage, une variable manquante arrête l'API avec son nom, comme pour `SECRET_KEY`.
- **Tarifs hors du code** : un fichier `backend/config/tarifs_ia.json` (prix par modèle, palier de Haiku 5.5, facteur de lecture du cache), lu par `couts_ia`. Les trois copies disparaissent. Au démarrage, un modèle choisi sans tarif est signalé ; il reste compté au plus cher.
- **Particularités par modèle** (température refusée, réglage de réflexion, minimum cachable) : dans le même fichier, pas dans des `if` dispersés.
- **Tests** : ils posent leurs propres noms fictifs et vérifient que chaque étape appelle `modele_pour` avec la bonne clé. Un test ferme la porte : aucune chaîne `claude-` hors du fichier de tarifs et des exemples.
- **Journal** : la ligne de jetons porte déjà le modèle ; y ajouter la clé d'étape donnerait dans `couts_ia` la répartition du § 3 sans dépouiller un journal.
- Effort : M (14 sites, 13 fichiers de tests à adapter). Gain direct nul ; c'est ce qui rend les rangs 1 et 2 réversibles par une variable.

## Tableau final

| Levier | Gain par lot | Gain sur 10 lots | Effort | Risque |
|---|---|---|---|---|
| Passe 2 sur Haiku 5.5, passe 1 sur Sonnet 5.5 | 1,63 € | 12 à 15 € | S (après § 7) | élevé tant que non mesuré |
| Toute l'analyse sur Sonnet 5.5 | 0,36 € | 2,10 à 2,60 € | S (après § 7) | faible |
| Pas de cache des tranches communes pour un seul lot | 0,08 € | 0 | S | nul |
| Sortie compacte | 0,26 à 0,39 € | 1,50 à 2,80 € | M | moyen |
| Référentiels en tête, un jeu par passe | 0,09 à 0,14 € | 0,10 à 0,30 € | S à M | faible à moyen |
| Lecture unique des pièces communes | 0,08 € | 6,50 à 9,80 € (0,40 € après Haiku) | L | moyen |
| Cache d'une heure, 2 lots et plus | 0 | 3,10 € au plus | S | nul |
| Batch, lots au-delà du premier | 0 | 5,50 à 7,20 € | L | fort sur le parcours |
| Couche de choix du modèle | 0 | 0 | M | nul |

Tous les gains sont estimés à partir de la mesure d'un seul lot et des tarifs officiels du 13/12/2026.
