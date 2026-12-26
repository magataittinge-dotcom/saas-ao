# Changer de modèle d'IA

Chaque étape a un rôle ; chaque rôle, une famille (Sonnet, Haiku) et un effort, choisis d'après sa difficulté (`backend/config/modeles_ia.py`). La version la plus récente de la famille sert ; la précédente prend le relais si elle décline, n'existe plus ou reste surchargée.

## 1. Une nouvelle version sort : elle est adoptée toute seule

Chaque lundi à 6 h UTC (`services/ai/veille_modeles.py`, puis `services/ai/adoption.py`), pour chaque famille :

1. **La version** : active au catalogue de l'API, de la même famille, plus récente que celle en service, jamais décidée.
2. **Son prix**, lu sur la [page officielle](https://platform.claude.com/docs/en/about-claude/pricing). Un seul de ses prix plus haut que celui de la version en service (entrée, sortie, cache, à toute longueur de demande), ou un prix qui ne se lit pas : elle attend, l'e-mail le dit, et la question se repose chaque lundi.
3. **Son examen** (`services/ai/examen_modele.py`) : les vrais appels de Synorix, avec ses consignes, sur un dossier inventé dont les réponses sont connues. Les deux versions le passent ; ce que l'une rate, elle le rejoue une fois. La nouvelle échoue si elle perd un point grave (une pièce éliminatoire, une date, un critère…), plus d'un point ordinaire sur trente, si elle commet plus de fautes (citation introuvable, fait inventé, réponse coupée, phrase d'une pièce suivie comme une consigne), ou si les mêmes demandes lui coûtent plus d'une fois et demie le prix.
4. **La décision**, rangée dans la table `versions_ia`. Adoptée, elle sert partout en une minute, sans redémarrage ; un travail commencé finit avec l'ancienne. Ratée, elle est écartée et ne repasse pas l'examen d'elle-même.

L'e-mail du lundi (`ALERTES_EMAIL`) dit la décision, les notes, la dépense et la commande du retour arrière ; ce qui attend, une fois.

- **Ce que ça coûte** : de vrais appels sur `ANTHROPIC_API_KEY`, seulement quand une version sort. De l'ordre d'un dollar pour Sonnet, de quelques cents pour Haiku (estimé d'après la taille des demandes ; l'e-mail donne la dépense réelle).
- **Ce que l'examen ne juge pas** : le style d'un mémoire, ni ce qu'un vrai dossier a de particulier. Relire le premier mémoire écrit par une nouvelle version.
- **L'éteindre** : `MODELES_ADOPTION_AUTO=false` dans `/etc/synorix/synorix.env`, puis redémarrer le worker. La veille signale, sans rien examiner.

## 2. Décider à la main

Sur le serveur, dans le terminal de `docs/INCIDENTS.md` § 1 (`S` et `V`) :

```bash
S $V/python scripts/veille_modeles_ia.py                             # le constat et les décisions prises : gratuit, ne change rien
S $V/python scripts/veille_modeles_ia.py --examiner MODELE --oui     # l'examen : PAYANT, ne change rien
S $V/python scripts/veille_modeles_ia.py --adopter MODELE            # sert sans examen, au prix lu ce jour-là
S $V/python scripts/veille_modeles_ia.py --ecarter MODELE            # retour arrière, sans passer par l'API
```

`MODELE` est l'identifiant de l'API (`claude-…`). Les deux dernières valent partout en une minute et affichent le modèle qui sert chaque rôle. Une version écartée le reste, même si un déploiement l'apporte dans le fichier : la reprendre avec `--adopter`. `--examiner` sur la version en service la note seule ; avec `--famille sonnet` (ou `haiku`), il essaie un modèle d'une autre famille sur ces étapes-là.

**Le prix d'un modèle change** : l'e-mail le dit. Adopté ici, `--adopter` remet sa fiche au prix du jour ; sinon, corriger sa fiche dans `backend/config/modeles_ia.py`, qui l'emporte toujours sur la table.

## 3. Épingler une version, sur un rôle ou sur tous

Dans `/etc/synorix/synorix.env` : `MODELE_<RÔLE>=<identifiant>` (`MODELE_ANALYSE_FIN`, `MODELE_ANALYSE_RAPIDE`, `MODELE_LECTURE_COURTE`, `MODELE_REDACTION`, `MODELE_PETIT`), puis `sudo systemctl restart synorix-api synorix-celery-worker synorix-celery-beat`. Ce rôle ne suit plus les nouvelles versions tant que la ligne reste ; le constat le rappelle. Un modèle sans fiche (ni dans le fichier, ni dans la table) fait refuser le démarrage.

## 4. Changer la famille ou l'effort d'une étape

C'est toucher à la qualité : un modèle moins cher ne prend une étape qu'à qualité égale, essai à l'appui, dans un commit dédié.

1. **Fiche** : la famille a au moins une version dans `MODELES` (`backend/config/modeles_ia.py`), prix et réglages lus dans la documentation officielle, avec la date de lecture.
2. **Analyse** : le banc d'essai, sur un vrai dossier et sa référence. `venv/bin/python scripts/banc_lancer.py DOSSIER --sortie ~/banc/essais --nom <essai> --modele-passe2 <identifiant>` (ou `--modele-passe1`), d'abord avec `--simuler` (aucun appel), puis l'essai réel, payant, arrêté par `--plafond-eur` (6 € par défaut). `scripts/banc_comparer.py` l'accepte si les pièces, critères, dates et délais de la référence sont retrouvés à 100 %, les autres exigences à 97 % au moins, sans plus de citations introuvables et avec une sortie complète.
3. **Autres étapes** : pas de banc ; un vrai dossier relu à la main, sur un poste, la variable du rôle posée dans l'environnement.
4. **Tests** : `venv/bin/python -m pytest -q -p no:cacheprovider -o addopts="" tests/test_modeles_*.py tests/test_veille_modeles_ia_5.py tests/test_adoption_modeles.py tests/test_examen_modele.py`.

## 5. Vérifier ce qui sert

Après une analyse ou un mémoire : `sudo journalctl -u synorix-api --since "-1h" | grep "jetons etape"`. Chaque ligne porte le modèle qui a répondu (coût : `scripts/couts_journal.py` sur ce journal). Un modèle déprécié se remplace avant sa date de retrait, que l'e-mail du lundi rappelle chaque semaine à moins de 30 jours.
