# Test de bout en bout (parcours d'un client, IA simulée)

## Sans compte ni clé : `npm run e2e:simule` (`e2e/simule.mjs`, environ 2 minutes)
Joue les deux tests décrits plus bas, sur n'importe quel poste et sur GitHub à chaque envoi (contrôle « Parcours »). Tout est vrai sauf l'IA et la connexion : le paquet minifié du produit, l'API, les migrations, les fichiers Word, PDF et ZIP.

1. Il faut PostgreSQL 16 avec pgvector, Redis, LibreOffice, Google Chrome, et les paquets de `backend/requirements-dev.lock`.
2. Sur un poste installé selon `docs/SETUP.md`, `createdb synorix_fin_e2e` une fois, puis depuis `frontend/` :
   ```bash
   DATABASE_URL='postgresql:///synorix_fin_e2e?host=/var/run/postgresql' REDIS_URL=redis://127.0.0.1:6379/3 \
     E2E_PYTHON=$PWD/../backend/venv/bin/python npm run e2e:simule
   ```
   Refus si le nom de la base ne commence pas par `synorix_fin_`. Ports 3127, 8127 et 8129 libres.
3. La connexion : `e2e/clerk-simule.tsx` remplace `@clerk/clerk-react` dans ce seul paquet (`vite.simule.config.ts`), `e2e/session-simulee.mjs` signe les jetons avec une clé tirée à chaque passage, et l'API les vérifie comme ceux de Clerk. **Non couvert** : la vraie page de connexion, la création de compte et le webhook de Clerk.
4. Réglages : `E2E_CHROMIUM` (un autre navigateur que le Chrome installé), `E2E_TRAVAIL` (dossier de travail ; captures dans `parcours/captures` et `parcours-2/captures`), `TMPDIR` hors de `/tmp` avec LibreOffice.

## Premier test : `npm run e2e` (`e2e/parcours.mjs`)
1. Lancer le front d'une copie sur un banc (`banc.sh lancer <nom>`), puis arrêter **seulement son API** : le port de l'API doit être libre.
2. `cd frontend && npm run e2e` : le test fabrique un dossier de consultation inventé (`backend/tests/e2e/dce_invente.py`), lance sa propre API à **IA simulée** (`backend/tests/e2e/api_simulee.py`, refus si une clé d'IA est posée ou si la base n'est pas `synorix_fin_*`), puis joue le parcours.
3. Parcours, à 1 440 × 900 puis à 390 × 844 : Dépôt → Lots (Lot 01) → Décider (remise reportée de douze jours, tapée au pavé numérique : tout l'écran la suit ; puis la date du règlement reprise) → Pièces (un DC2 déposé) → Plan (validé) → Rédiger (le mémoire s'écrit, une partie s'ouvre, une modification s'enregistre seule, rechargement) → Export (la notification du mémoire y mène, double clic sur « Télécharger le dossier », ZIP ouvert, mémoire en Word ouvert, « Je l'ai déposé ») → l'AO quitte Mes AO et l'Accueil. Banc simulé seulement : le lien d'un AO ouvert sans être connecté y ramène après la connexion.
4. À chaque écran : titre, étape active du fil, un seul bouton principal, 0 erreur de console, aucune 5xx, rien qui déborde à 390 px, action principale ≥ 44 px au téléphone. Une étape qui ne mène plus à la suivante fait échouer le test (code 1).
5. Les mots attendus sont dans `e2e/contrat.mjs`, une seule fois chacun : un libellé changé à l'écran fait échouer le test, c'est voulu.
6. Bugs connus, déjà portés au rapport : tolérés et listés en fin de passage (« constats ») ; `E2E_STRICT=1 npm run e2e` les fait échouer. Retirez la ligne de `parcours.mjs` quand le bug est corrigé.
7. Réglages : `E2E_BASE` (front, défaut `http://localhost:3127`), `E2E_API_PORT` (8127), `E2E_PYTHON` (Python du dépôt, défaut `python3`), `E2E_EMAIL` (obligatoire : le compte Clerk de développement), `E2E_TRAVAIL` (dossier de travail), `E2E_CAPTURES` (captures de chaque étape).
8. Rejouable : chaque passage supprime d'abord les AO « E2E Ecole des Grebes » d'un passage précédent. Chaque passage décompte 1 analyse et 1 mémoire du quota du mois de l'entreprise de test.
9. En fin de test : les appels simulés par AO (lecture du dossier, rédaction…), mesure du nombre d'appels d'IA d'un parcours.
10. Navigateur : `playwright-core` (Apache-2.0, qui n'en télécharge aucun) et le Google Chrome du poste, ou celui de `E2E_CHROMIUM`.

## Second test : `npm run e2e:2` (`e2e/parcours-2.mjs`, même banc, même API simulée, environ 2 minutes)
1. A (1 440) : une attestation rangée au coffre-fort est **choisie** à l'étape Pièces et se retrouve dans le ZIP (octet pour octet) ; « Préparer les questions » (Décider) affiche la question simulée et sa source ; l'IA tombe pendant la rédaction (message du produit, unité intacte, relance) ; une remise passée que « L'acheteur a reportée » remet l'AO parmi ceux à suivre ; « Je l'ai déposé » → « Gagné » → « Corriger : Perdu » depuis Mes AO, et la ligne « Taux de réussite » de l'Accueil suit.
2. B (1 440) : un dossier à deux lots, un acte d'engagement et une DPGF par lot (`dce_invente --parcours-2`), les deux lots lus d'un coup (1 unité). À Pièces, chaque lot a **ses** deux lignes, et chaque trame se télécharge telle que l'acheteur l'a remise. La DPGF remplie, glissée sur la ligne du lot 1, est vérifiée, seule dans le dossier de ce lot, retirée, puis redéposée. Le second lot, déjà lu, se rouvre par « Ouvrir ce lot » (écran Lots), sans unité ni appel d'IA, et rien du premier n'est dans son dossier. Une attestation que le coffre-fort n'a pas encore s'y range depuis « Choisir ».
3. C (1 440 puis 390) : quota du mois épuisé → « Analyser 1 lot » ouvre le mur d'abonnement ; rien décompté, aucun appel d'IA. D (1 440) : « Supprimer mon compte » sans abonnement : dialogue et phrase vérifiés, **jamais confirmé** (la suppression appelle Clerk).
4. E (1 440) : treize pièces déposées d'un coup, sans archive, le règlement en dernier ; au 7e envoi le serveur fait patienter (429 et `Retry-After`, réponse posée par le test) : l'envoi reprend seul, les treize arrivent, et l'écran de dépôt ne dit « 2 lots repérés » qu'une fois tout lu ; puis trois pièces redéposées, dont une modifiée par l'acheteur : les deux autres n'entrent pas deux fois, et la modifiée remplace l'ancienne au clic.
5. C et D tournent sur « E2E2 Organisation de test » (offre Essentiel, 5 analyses sur 5), posée dans la **base jetable** par `backend/tests/e2e/base_jetable.py` (refus hors `synorix_fin_*`) : le compte du test y est rattaché le temps de C et D, puis rendu à son organisation (aussi au départ du passage suivant si un passage a été interrompu).
6. Marque `E2E2 Grebes` : son ménage ne touche pas aux AO du premier test. Les captures d'un passage précédent (`<largeur>-<A|B|C|D|E>-…`) sont remplacées.
7. Constats tolérés et listés en fin de passage, `E2E_STRICT=1` les rend bloquants (aucun depuis PARCOURS-2 : les trois bugs et les trois défauts vus en route sont corrigés et vérifiés) ; `E2E2_SEUL=A,C` ne joue que ces parcours. Le lanceur relève aussi le plafond « Préparer les questions » (`PLAFOND_JOUR_QUESTIONS`, 10 par 24 h) à 500, jamais coupé.
8. Au départ de chaque passage, `base_jetable.py remise-a-zero` efface les unités décomptées depuis 31 jours de l'organisation du compte de test (base jetable seulement) : les passages successifs n'épuisent plus son quota du mois.
