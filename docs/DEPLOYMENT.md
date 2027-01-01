# Déploiement Synorix sur VPS Hostinger

**Cible :** Ubuntu Server 24.04 LTS sur Hostinger **KVM 2 (2 vCPU, 8 Go, 100 Go)** — décision du 30/10/2026 (le KVM 1 : 1 vCPU, 4 Go, 50 Go, était la cible du 25/10). Les réglages du dépôt (`deploy/`) sont dimensionnés pour lui : une API à un seul processus, deux enfants PDFium, Celery à 2, mémoire plafonnée par service (somme des plafonds 7100 Mo sur 8192, détail et calcul dans `deploy/systemd/synorix-api.service`, vérifié par `backend/tests/test_deploy_kvm2.py`), swap de 2 Go.
**Fichiers de configuration :** `deploy/` est la **source de vérité** (nginx, systemd, Postgres, Redis, journald, sysctl, cron). Cette page explique ; elle ne recopie plus ces fichiers. Procédure de mise en place pas à pas, avec vérification et retour arrière : `.claude/echange/sprint-ozcan/VPS.md` (partie « Procédure du bloc 6 »).
**Domaine :** `synorix.tech` (ou `.io` / `.com` selon décision Mohamed).
**Stack :** PostgreSQL 16 + Redis 7 + nginx + uvicorn (FastAPI) + Vite build statique + systemd.

> Pré-requis : DNS A pointant vers l'IP du VPS, SSH key Mohamed déjà uploadée chez Hostinger.

---

## 1. Setup initial du serveur

### 1.1 Connexion + utilisateur dédié

```bash
ssh root@VOTRE_IP

# Création d'un utilisateur sans privilèges sudo seulement (pour les services)
adduser --system --group --no-create-home synorix

# Création d'un user opérateur (déploiement, debug)
adduser deploy
usermod -aG sudo deploy
mkdir -p /home/deploy/.ssh
cp ~/.ssh/authorized_keys /home/deploy/.ssh/
chown -R deploy:deploy /home/deploy/.ssh
chmod 700 /home/deploy/.ssh
chmod 600 /home/deploy/.ssh/authorized_keys
```

### 1.2 Sécurisation SSH

Fichier : `deploy/ssh/00-synorix.conf` → `/etc/ssh/sshd_config.d/00-synorix.conf` (clé seulement, jamais
root, seul `deploy`). Le préfixe « 00 » compte : sshd garde la **première** valeur lue, et Ubuntu 24.04 livre
`50-cloud-init.conf` avec `PasswordAuthentication yes`. Vérifié avec le sshd de noble, ce fichier de
cloud-init présent : `sshd -t` OK, valeurs effectives `passwordauthentication no`, `permitrootlogin no`.
Clé de Mohamed **protégée par une phrase de passe** ; `deploy` garde un sudo **avec mot de passe** (jamais
`NOPASSWD`). Ne jamais redémarrer ssh sans `sudo sshd -t` d'abord, ni sans une 2e session ouverte ; la
Console Web d'Hostinger sert de secours.
```bash
sudo sshd -t && sudo systemctl restart ssh
```

### 1.3 Firewall

```bash
ufw default deny incoming
ufw default allow outgoing
ufw allow 22/tcp
ufw allow 80/tcp
ufw allow 443/tcp
ufw enable
ufw status
```

### 1.4 fail2ban

Fichier : `deploy/fail2ban/synorix.conf` → `/etc/fail2ban/jail.d/synorix.conf` (journal de systemd ;
5 échecs en 10 min → 1 h de bannissement, doublé à chaque récidive).
```bash
sudo apt install -y fail2ban && sudo systemctl enable --now fail2ban
sudo fail2ban-client status sshd
```

### 1.5 Mises à jour automatiques

```bash
apt install -y unattended-upgrades
dpkg-reconfigure -plow unattended-upgrades
```

---

## 2. Installation des dépendances

Noms vérifiés dans Ubuntu 24.04 (noble) le 27/10/2026. **Pas de Node sur le serveur** : le front est
construit sur le PC de Mohamed et envoyé par rsync (§10 ; noble ne fournit que Node 18).

```bash
apt install -y \
  python3.12-venv \
  postgresql-16 postgresql-16-pgvector postgresql-contrib \
  redis-server \
  nginx libnginx-mod-http-brotli-static certbot python3-certbot-nginx \
  libreoffice-core-nogui libreoffice-writer-nogui libreoffice-calc-nogui fonts-crosextra-carlito \
  fonts-liberation \
  tesseract-ocr tesseract-ocr-fra libarchive13t64 poppler-utils restic fail2ban rsync git curl jq
```
- `postgresql-16-pgvector` : **requis**, la migration 0003 crée l'extension `vector` (corpus RAG).
- LibreOffice sans interface graphique (Writer pour les Word, Calc pour les tableurs) : export PDF du
  mémoire et aperçu des Word déposés. Vérifier : `soffice --version`.
- Carlito (métriques de Calibri) : le code montre à LibreOffice la copie du dépôt
  (`backend/assets/fonts/carlito`, OFL) par un `fonts.conf` ; le paquet sert de secours.
  Vérifier : `pdffonts` d'un PDF exporté ne montre ni DejaVu ni Liberation.
- `fonts-liberation` (métriques d'Arial et de Times New Roman) : le PDF d'un mémoire dont l'acheteur impose l'une de ces polices, et
  l'aperçu de ses Word. Vérifier : `fc-list | grep -i liberation`.
- Tesseract et ses données françaises : le texte des pièces scannées. Vérifier : `tesseract --list-langs` cite `fra`. Sans
  eux, un scan reste annoncé « sans texte à lire ».
- `libarchive13t64` : ouverture des dossiers publiés en .7z ou en .rar. Sans elle, le client lit qu'il doit les décompresser.
- `poppler-utils` : `pdffonts` et `pdfinfo`, pour les vérifications (le code n'en dépend pas).
- `restic` : sauvegardes chiffrées hors du VPS (§11). `libnginx-mod-http-brotli-static` : fichiers `.br`
  du build (§8).
- Paquets Python : `backend/requirements.lock`, versions et empreintes figées, ceux tirés par d'autres compris ; aucun ne se
  compile ni n'exécute de code à l'installation (wheels seulement, pas de `build-essential`).

---

## 3. Base de données

Le mot de passe est tapé par Mohamed au clavier (`\password`), jamais écrit dans un fichier :
```bash
sudo -u postgres createuser --no-superuser --no-createdb --no-createrole synorix
sudo -u postgres psql -c "\password synorix"
sudo -u postgres createdb -O synorix synorix
# L'extension vector demande un superutilisateur : créée UNE fois ici, la migration 0003
# (CREATE EXTENSION IF NOT EXISTS) passe ensuite avec le rôle synorix, qui ne l'est pas.
sudo -u postgres psql -d synorix -c "CREATE EXTENSION IF NOT EXISTS vector"
```
Prouvé sur une base jetable (27/10/2026, Postgres 16, pgvector 0.6.0, rôle sans superutilisateur) :
sans cette ligne, `alembic upgrade head` échoue à la migration 0003 (« permission denied to create
extension vector ») ; avec elle, les 34 migrations passent (0034 head, 25 tables dont `alembic_version`,
schéma identique aux modèles hors `rag_chunks`, créée en SQL), puis l'API démarre (`/api/health` :
`db: up`). La head est aujourd'hui **`0054_index_des_cles_etrangeres`** : **0035** ajoute la colonne `suppression_prevue_le` sur
`organizations` (D23 ; sans elle, toute lecture d'une organisation rend 500), **0036** la table `styles_entreprise`
(fonction C4, éteinte ; 26 tables dont `alembic_version`), **0037** des index, **0038** la table `essais_consommes`
(registre des AO offerts déjà utilisés), **0039** la table `depenses_ia_anonymes` (dépense d'IA du jour des comptes
supprimés ; 28 tables dont `alembic_version`), **0040** trois dates sur `organizations` (dernière visite et messages qui
précèdent la suppression d'un compte sans visite ; même 500 sans elle), **0041** deux colonnes sur `notifications` (l'AO
dont elle parle, l'e-mail à envoyer ; sans elle, la cloche rend 500), **0042** l'heure de remise saisie sur `projects`
(sans elle, toute lecture d'un AO rend 500), **0043** ce que le contrôle d'un formulaire rempli relève, sur
`project_documents` (sans elle, toute lecture d'une pièce rend 500), **0044** range les tableaux de prix remplis avec les
autres formulaires et retire trois colonnes de `projects`, **0045** donne son lot à chaque mémoire (un par lot et non plus un
par appel d'offres ; sans elle, toute lecture d'un mémoire rend 500), **0046** garde sur `projects` l'avancée des lots qui ne
sont pas ouverts, et les lots de l'analyse ou de la rédaction en cours (même 500 que 0042 sans elle), **0047** note les pièces que
l'analyse a lues, pour voir celles que l'acheteur a changées (même 500 que 0043 sans elle), **0048** accepte le type de pièce
« additif » (sans elle, le dépôt d'un additif échoue), **0049** les deux types des fichiers qui réunissent plusieurs pièces (même
échec sans elle), **0050** la table `versions_ia` (versions d'IA adoptées ou écartées en service ; sans elle, celles du fichier
servent ; 29 tables dont `alembic_version`), **0051** la longueur choisie pour un mémoire, sur `plans_memoire` (sans elle, toute
lecture d'un plan de mémoire rend 500), **0052** la pièce que demande chaque exigence, sur `compliance_items` et
`checklist_items` (sans elle, l'analyse, les exigences et la liste des pièces rendent 500), **0053** trois types de pièces (avis de
publicité, déclaration de sous-traitance, pour information ; sans elle, leur dépôt échoue), **0054** sept index (sans elle, tout marche,
mais chaque analyse ralentit avec le nombre de clients). Une base déjà à `0034` joue les vingt.
La migration **0037** (index de lecture à l'échelle) crée l'extension `pg_trgm` : extension « de confiance »
(Postgres ≥ 13), le rôle synorix, propriétaire de la base, la crée sans superutilisateur. `alembic check` passe sur une
base neuve (R-02, 12/11/2026) : il peut servir de garde avant une mise en ligne.

`/etc/postgresql/16/main/postgresql.conf` : `listen_addresses = 'localhost'`.
Les réglages de mémoire et de connexions sont dans `deploy/postgres/synorix.conf`, installé en
`/etc/postgresql/16/main/conf.d/synorix.conf` (KVM 2 : `shared_buffers = 1GB`, `max_connections = 80`, `work_mem = 16MB`,
`idle_in_transaction_session_timeout = 10min`). Le même fichier règle le journal de PostgreSQL : chaque connexion y est
notée, et une erreur n'y recopie ni la requête ni la ligne refusée (essai du 23/12/2026 sur PostgreSQL 16 : 13 lignes
sur 33 citaient un client avec les réglages d'origine).

`/etc/postgresql/16/main/pg_hba.conf` : laisser uniquement local/peer + local/scram-sha-256 pour `synorix`.

```bash
systemctl restart postgresql
```

---

## 4. Redis

`/etc/redis/redis.conf` :
- `bind 127.0.0.1`
- `requirepass CHANGE_ME_RANDOM_64_CHARS`
- dernière ligne : `include /etc/redis/synorix.conf` (`deploy/redis/synorix.conf` : `maxmemory 256mb`,
  `maxmemory-policy noeviction` — un broker Celery ne doit jamais perdre une tâche en silence).

```bash
systemctl restart redis-server
```

> Redis sert le rate-limit slowapi et plus tard le cache distribué.

---

## 5. Code source + virtualenv

```bash
# /srv/synorix appartient à deploy ; le code est lu (pas écrit) par synorix
sudo install -d -o deploy -g synorix -m 750 /srv/synorix
# clé de déploiement GitHub en lecture seule, propre au serveur (§10)
sudo -u deploy git clone git@github.com:magataittinge-dotcom/saas-ao.git /srv/synorix
sudo -u deploy python3.12 -m venv /srv/synorix/backend/venv
sudo -u deploy /srv/synorix/backend/venv/bin/pip install -r /srv/synorix/backend/requirements.lock
```
Front : **aucun Node sur le serveur**. `frontend/.env.production` vit sur le PC de Mohamed (ignoré par
git) : Vite fige `import.meta.env` au build. `VITE_CLERK_PUBLISHABLE_KEY` (clé publique de Clerk) est
requise, sinon page blanche ; `VITE_API_URL` reste vide (même origine, nginx mandate `/api/`).
Envoi : §10.

---

## 6. Variables d'environnement

`/etc/synorix/synorix.env` (**root, 0600** ; décision du 27/10) : systemd le lit en root avant de lancer les
services (`EnvironmentFile`), l'utilisateur `synorix` ne peut pas le lire, et il n'y a **aucun
`backend/.env` en production** (la config ne lit `.env` que s'il existe). Les commandes ponctuelles
(alembic, simulation de purge) passent par `systemd-run` avec le même fichier, §10. Les valeurs sont
tapées par Mohamed sur le serveur, jamais dans le dépôt ni dans un journal :

```
DEBUG=false
SECRET_KEY=$(openssl rand -hex 32)
DATABASE_URL=postgresql://synorix:LE_PWD_PG@localhost:5432/synorix
REDIS_URL=redis://:LE_PWD_REDIS@localhost:6379/0
ANTHROPIC_API_KEY=sk-ant-prod-XXXXXXXX
CLERK_SECRET_KEY=sk_live_XXX
CLERK_JWKS_URL=https://clerk.synorix.tech/.well-known/jwks.json
STRIPE_SECRET_KEY=sk_live_XXX
STRIPE_WEBHOOK_SECRET=whsec_XXX
STRIPE_PRODUCT_ESSENTIEL=prod_XXX      # produit Stripe de l'offre Essentiel ; vide = paiement en ligne de l'offre fermé (503)
STRIPE_PRODUCT_PRO=prod_XXX            # produit Pro du mode réel ; obligatoire avec sk_live_ (refus de démarrer sinon)
STRIPE_PRODUCT_BUSINESS=prod_XXX       # produit Business du mode réel ; obligatoire avec sk_live_ (refus de démarrer sinon)
STRIPE_TAX_RATE=                       # taux de TVA (txr_…) ajouté à chaque nouvel abonnement ; vide = TVA non facturée
FRONTEND_URL=https://synorix.tech
METRICS_TOKEN=$(openssl rand -hex 32)  # ops : /api/metrics, détail de /api/health, essai du suivi des erreurs — sans lui, fermés (404)
SENTRY_DSN=                            # suivi des erreurs (§ 12.3) ; vide = éteint
SYNORIX_X_ACCEL_PREFIX=/_fichiers_internes
SYNORIX_CACHE_APERCUS_DIR=/srv/synorix/backend/cache/apercus
SYNORIX_PURGE_AO_ACTIVE=0              # effacements réels : 1 après la simulation et une sauvegarde (VPS.md C11, décision D15)
SYNORIX_PURGE_AO_JOURS=30
```

**Ne pas poser `AWS_*` en V1** : avec `AWS_ACCESS_KEY_ID` et `AWS_S3_BUCKET` remplis, `services/file_storage.py` range
les pièces dans S3 au lieu du disque du VPS, alors que le service des documents (X-Accel-Redirect), le quota de
stockage, la garde du disque, la purge et les sauvegardes restic supposent le disque (`backend/uploads`).

**Toutes les variables lues par le code** (relevé du 12/11/2026 : `os.environ`, `getenv`, réglages Pydantic de
`config/__init__.py`, `import.meta.env` ; exemples complets dans `backend/.env.example` et `frontend/.env.example`).
Valeur par défaut entre parenthèses ; pour les plafonds, `0` coupe la garde.

| Groupe | Variables (défaut) | Ce qu'elles font |
|---|---|---|
| Démarrage | `DEBUG` (false), `SECRET_KEY`, `DATABASE_URL`, `REDIS_URL` (redis://localhost:6379/0), `FRONTEND_URL` (http://localhost:3000) | Hors `DEBUG`, l'API refuse de démarrer si `SECRET_KEY` est courte, si `CLERK_*` ou `STRIPE_WEBHOOK_SECRET` manquent, si la clé Stripe est de production sans `STRIPE_PRODUCT_PRO` et `STRIPE_PRODUCT_BUSINESS`, si `FRONTEND_URL` vise localhost, ou si `SYNORIX_ANALYSE_DEMO` est allumé. `FRONTEND_URL` est la seule origine CORS acceptée. |
| IA | `ANTHROPIC_API_KEY`, `VOYAGE_API_KEY` (vide), `RAG_ENRICHMENT` (false), `SYNORIX_ANALYSE_DEMO` (false, interdit en production), `COUT_USD_EUR` (0.92) | Clés ; le RAG reste coupé en V1 ; taux indicatif du journal des coûts. |
| Modèles d'IA, par rôle (`config/modeles_ia.py`, `services/ai/modeles.py`) | `MODELE_ANALYSE_FIN` (Sonnet : analyse, passe 1, « Préparer les questions »), `MODELE_ANALYSE_RAPIDE` (Haiku : analyse, passe 2, pièces techniques communes et du lot), `MODELE_LECTURE_COURTE` (Sonnet : filet des lots, import d'un ancien mémoire), `MODELE_REDACTION` (Sonnet : mémoire, « Refaire », réécriture d'un passage, C1, C2), `MODELE_PETIT` (Haiku : reformulation du profil, dépôts, pré-vol, C3, C4, corpus), `MODELE_PLONGEMENT` (voyage-context-3) et `MODELE_RECLASSEMENT` (rerank-2.5) : corpus, Voyage, non comptés dans `couts_ia` ; `MEMOIRE_MODELE` = ancien nom de `MODELE_REDACTION` | Une variable désigne un rôle ; vide ou absente (le cas normal) = la version la plus récente de la famille du rôle, dans ce fichier (seul endroit du code qui nomme des versions, avec leurs tarifs) ou adoptée en service (ligne suivante) ; si elle décline, n'existe plus ou reste surchargée, la version précédente prend le relais (pour `MODELE_ANALYSE_RAPIDE`, Sonnet). L'API refuse de démarrer (**DEBUG compris**) si une variable désigne un modèle Anthropic sans tarif connu : « MODELE_X désigne « … », qui n'a pas de tarif dans config/modeles_ia.py. Ajoutez son tarif ou corrigez la variable. ». `MEMOIRE_MODELE` est encore lu quand `MODELE_REDACTION` est vide, avec un avertissement au démarrage (renommer la variable). Tous les rôles agissent : chaque site d'appel résout son modèle à l'appel, et le coût (`couts_ia`, script `scripts/couts_journal.py`) se calcule sur les mêmes tarifs, palier de longueur compris, appel par appel. Un nom de modèle ne figure nulle part ailleurs (test `tests/test_modeles_porte_fermee_1_4.py`). |
| Nouvelles versions d'IA | `MODELES_ADOPTION_AUTO` (`true`) | Le lundi, une version plus récente et pas plus chère passe un examen **payant** (de l'ordre d'un dollar pour Sonnet, de quelques cents pour Haiku, seulement quand il en sort une) et sert si elle le réussit, partout en une minute (table `versions_ia`, `services/ai/adoption.py`). `false` : la veille signale, sans rien examiner. Décider à la main, revenir en arrière : `docs/changer-de-modele.md`. |
| Connexion | `CLERK_SECRET_KEY`, `CLERK_JWKS_URL` | Instance Clerk (développement ou production, VPS.md B5). |
| Paiement | `BILLING_PROVIDER` (stripe), `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `STRIPE_PRODUCT_ESSENTIEL` (vide), `STRIPE_PRODUCT_PRO` et `STRIPE_PRODUCT_BUSINESS` (vides = produits du mode test, seulement avec une clé `sk_test_`), `STRIPE_TAX_RATE` (vide = TVA non facturée) | Carte seulement ; webhook sur `https://synorix.tech/api/stripe/webhook`, événements `checkout.session.completed`, `customer.subscription.updated` et `customer.subscription.deleted` (`customer.subscription.paused` et `resumed` sont acceptés aussi). Le portail, les impayés, les e-mails et les factures se règlent dans le tableau de bord : tableaux plus bas. Avec une clé `sk_live_`, l'API refuse de démarrer hors `DEBUG` si `STRIPE_PRODUCT_PRO` ou `STRIPE_PRODUCT_BUSINESS` est vide (ou vaut un produit du mode test). Le montant facturé est le **prix par défaut** de chaque produit dans le tableau de bord Stripe, pas une valeur du code. |
| Plafonds d'usage (S-01 à S-06, D8, D24) | `PLAFOND_JOUR_ANALYSES` (20), `PLAFOND_JOUR_MEMOIRES` (20), `PLAFOND_JOUR_QUESTIONS` (10, « Préparer les questions »), `IMPORT_MEMOIRE_MAX_PAR_JOUR` (5), `REFORMULER_MAX_PAR_JOUR` (30), `BUDGET_IA_JOUR_EUR` (60), `BUDGET_IA_FORFAIT_ANALYSE_EUR` (3), `BUDGET_IA_COUT_APPEL_ANALYSE_EUR` (0.10, réservation d'une analyse = appels pondérés × ce coût, au moins le forfait), `BUDGET_IA_FORFAIT_MEMOIRE_EUR` (1.5), `BUDGET_IA_FORFAIT_REFAIRE_EUR` (0.5), `BUDGET_IA_FORFAIT_APPEL_EUR` (0.2), `BUDGET_IA_RESERVATION_MINUTES` (120) | Par organisation et par jour, toutes offres. Au-delà : « Plafond du jour atteint. Il se remet à zéro demain. » |
| Plafonds communs (audit 1d, 2d) | `BUDGET_IA_PLATEFORME_JOUR_EUR` (150), `BUDGET_IA_ESSAIS_JOUR_EUR` (30) | Dépense d'IA sur 24 h glissantes (réel + réservations vivantes) de toutes les organisations, puis des seules organisations gratuites ; 0 coupe. Au-delà : « Service momentanément saturé. Réessayez dans quelques heures. » pour tous, ou « Les essais gratuits du jour sont complets. Revenez demain, ou choisissez une offre. » pour les comptes gratuits. Ligne `ALERTE plafond IA` au journal, de niveau ERROR : avec le suivi des erreurs allumé (§ 12.3), elle arrive à l'exploitant. Contrôle au lancement, sans verrou global : deux lancements simultanés peuvent dépasser d'un forfait. La dépense du jour d'un compte supprimé reste comptée : ses lignes des dernières 24 h sont recopiées sans identifiant dans `depenses_ia_anonymes` (migration 0039), puis effacées (48 h au plus). |
| Coût d'une analyse en unités (`services/borne_analyse.py`) | `ANALYSE_TRANCHES_PAR_UNITE` (30), `ANALYSE_COEF_RELECTURE` (0.75, borné à 0-1), `ANALYSE_APPELS_MAX_PAR_LANCEMENT` (300 ; 0 coupe le plafond), `ANALYSE_COUT_MAX_EUR` (8 ; 0 coupe la garde) | Appels pondérés par unité ; poids de la relecture des pièces communes de chaque lot ; plafond dur d'appels réels d'un lancement ; coût réel toléré par unité décomptée au lancement : au-delà, l'analyse s'arrête, ne livre aucun lot et rend toutes ses unités (ligne `calibrage` au journal à chaque lancement). |
| Fonctions d'IA livrées éteintes (C1 à C4) | `RELECTURE_PROPOSER`, `REECRIRE_TROIS`, `FICHE_PROPOSEE`, `STYLE_ENTREPRISE` (toutes 0) | `services/fonctions_ia.py`. Éteinte : route 404, aucun bouton, aucun coût. Allumer une à une (`1`, puis redémarrer l'API ; le front la voit en 5 minutes) après un passage réel vérifié ; C4 suppose la migration 0036. Plafonds sur 24 h dans le code : C1 et C2 partagent les 60 réécritures, C3 20, C4 5. |
| AO offert (D7, D25) | `ESSAI_EXIGE_SIRET` (1) | L'AO offert exige un SIRET vérifié (allumée par défaut depuis l'audit 2a) ; `0` l'éteint, pour un banc local seulement. |
| Registre des essais (audit 2c) | `ESSAI_REGISTRE_CLE` (aucun) | Clé HMAC des empreintes de SIREN du registre `essais_consommes` (migration 0038). **Obligatoire hors DEBUG** (refus de démarrer). `openssl rand -hex 32`, puis ne plus la changer : une nouvelle clé rend le registre muet. |
| Stockage (D15, D24) | `QUOTA_STOCKAGE_GO` (20), `QUOTA_STOCKAGE_GRATUIT_GO` (5), `DISQUE_LIBRE_MIN_POURCENT` (15) | Sur les huit dépôts de fichiers (`services/stockage.py`). Quota de ce que l'entreprise garde (413). Supprimer rend la place tout de suite, mais les fichiers restent sur le disque jusqu'à la purge (ligne « Effacements », à allumer) : le tout, supprimé compris, s'arrête à deux fois le quota. Refus de tout dépôt qui laisserait moins de 15 % de disque libre (507). |
| Dépôts de « Mon entreprise » | `DEPOT_APPELS_PAR_JOUR` (60), `DEPOT_BUDGET_MENSUEL_EUR` (3), `DEPOT_LECTURES_EN_ATTENTE` (10) | Lectures Haiku par entreprise ; au-delà, reportées et reprises par la tâche horaire du beat. |
| Effacements (B18, D15) | `SYNORIX_PURGE_AO_ACTIVE` (0 = simulation), `SYNORIX_PURGE_AO_JOURS` (30) | Un seul interrupteur pour trois effacements du worker : les AO supprimés depuis N jours ; les pièces du coffre-fort, références et qualifications supprimées depuis N jours (lignes et fichiers) ; les comptes gratuits que personne n'a ouverts depuis 24 mois, après deux e-mails au client. Tant que la valeur est `0`, rien n'est effacé ni envoyé, alors que l'écran annonce au client une suppression définitive : un rappel part chaque lundi à `ALERTES_EMAIL` tant que quelque chose attend. Ce que la base ou le disque refuse d'effacer y part aussi, à chaque passage. |
| Journal des effacements (audit 20) | `SYNORIX_JOURNAL_EFFACEMENTS` (vide = `uploads/_journal/effacements.jsonl`) | À laisser vide : c'est dans `uploads/` que la sauvegarde le prend. Chaque effacement demandé par un client y laisse une ligne (date et identifiants, aucun nom), gardée 215 jours. Après une restauration, `scripts/rejouer_effacements.py` refait ce qui manque (`BACKUP_RECOVERY.md` § 3.3). |
| E-mails | `SMTP_HOST`, `SMTP_PORT` (587), `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` (tous vides) | Vides : notifications dans l'appli seulement (les e-mails de connexion sont envoyés par Clerk). Envoi en STARTTLS (587) ; le certificat du serveur est vérifié avant le mot de passe et le message. Une notification part dans les deux minutes (tâche `emails-en-file-2min`, § 9.2) ; jamais envoyée en 12 heures, elle reste dans l'appli et une ligne « ALERTE e-mails » le dit au journal du worker. |
| Messages à l'exploitant | `ALERTES_EMAIL` (vide) | Adresse de la personne qui tient le serveur (plusieurs : séparées par des virgules), envoi par le SMTP ci-dessus. Reçoit la veille des modèles d'IA du lundi (`services/ai/veille_modeles.py`) : un message seulement pour une version adoptée, écartée ou qui attend une décision, un modèle jamais signalé, un modèle configuré déprécié (une fois, puis chaque semaine à moins de 30 jours du retrait), retiré ou inconnu de l'API (chaque semaine), ou une liste des modèles illisible. Reçoit un abonnement payé pour un compte qui n'existe plus (à résilier et rembourser à la main), chaque suppression de compte programmée, annulée ou faite (« effacement à garder pour une restauration » : **à garder sept mois**, seule trace hors du serveur, `BACKUP_RECOVERY.md` § 3.3), et une alerte par jour tant que la base contredit le journal des effacements ou que la sauvegarde de nuit n'est pas allée au bout (`BACKUP_RECOVERY.md` § 2). Vide, ou SMTP vide : rien ne part ; le constat complet et les décisions restent lisibles par `scripts/veille_modeles_ia.py` (`docs/changer-de-modele.md` § 2 ; code de sortie 0 rien à traiter, 1 un modèle configuré à traiter, 2 liste illisible). |
| Suivi des erreurs (audit 18) | `SENTRY_DSN` (vide = éteint) | Adresse du projet chez un service compatible Sentry (§ 12.3). Posée : toute erreur imprévue de l'API (routes, analyse et mémoire en fil détaché), du worker et du beat, toute réponse 5xx, toute ligne ERROR du journal et toute erreur d'écran de l'interface y partent, réduites à une liste fermée de champs (`services/suivi_erreurs.py`). Mal copiée : le suivi reste éteint, une ligne au journal, le produit démarre. |
| Exploitation | `METRICS_TOKEN` (vide = `/api/metrics`, le détail de `/api/health` et `/api/ops/erreur-volontaire` fermés), `SYNORIX_X_ACCEL_PREFIX` (vide), caches et isolation ci-dessous | |
| Fils de `to_thread` (R-04) | `SYNORIX_FILS_TO_THREAD` (16, borné à 64) | Fils de l'exécuteur de `asyncio.to_thread`, posé au démarrage (`services/executeur.py`). Sans lui, asyncio en prend `cpu + 4` (6 sur les 2 vCPU du KVM 2), partagés par les appels courts à l'IA (10 à 60 s), les copies vers le coffre et les aperçus PDF. Ces fils attendent le réseau ou un processus PDFium, pas le CPU : 16 suffit au lancement. |
| Stockage objet (pas en V1) | `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_S3_BUCKET` (vides), `AWS_REGION` (eu-west-3) | Laisser vides (voir plus haut). |
| Locale | `COUNTRY_CODE` (FR), `CURRENCY` (EUR), `CURRENCY_SYMBOL` (€), `TAX_RATE` (0.20), `TAX_LABEL` (TVA), `TIMEZONE` (Europe/Paris), `LOCALE` (fr_FR), `DATE_FORMAT` (%d/%m/%Y), `COMPANY_NAME` (Synorix), `COMPANY_ADDRESS`, `COMPANY_VAT_NUMBER`, `COMPANY_REGISTRATION_NUMBER`, `LEGAL_JURISDICTION` (FR) | `config/locale.py` ; rien à poser pour la France. |
| Front (au build, sur le PC) | `VITE_CLERK_PUBLISHABLE_KEY` (obligatoire), `VITE_API_URL` (vide en production), `VITE_PROXY_API` (serveur de développement seulement) | Figées dans le paquet par `npm run build` (`frontend/.env.production`). |

`APP_NAME`, `ALGORITHM`, `ACCESS_TOKEN_EXPIRE_MINUTES` (restes de l'authentification d'avant Clerk) ne sont plus des
réglages : posés dans le fichier d'environnement, ils sont ignorés. `SEED_*` ne sert qu'au script `seed_test_user.py`.

> Les clés inconnues du fichier d'environnement sont ignorées au démarrage (R1), mais la règle reste : il ne
> contient que des variables que le code lit réellement.

**Portail client de Stripe.** Le bouton « Changer d'offre » de la page Abonnement ouvre ce portail ; il se règle dans le
tableau de bord (`https://dashboard.stripe.com/settings/billing/portal`), pas par une variable. Libellés et valeurs par
défaut lus dans la documentation de Stripe le 20/12/2026 :

| Réglage | À choisir | Pourquoi |
|---|---|---|
| « Switch plan » (éteint par défaut) | Allumé, avec les trois produits, à leur prix mensuel seulement | Éteint, un client ne peut pas changer d'offre. |
| « Prorate subscription updates » (éteint par défaut) | Allumé, facturé tout de suite | Une hausse d'offre se paie le jour même. Éteint, elle ne coûte rien avant la facture suivante. |
| « Manage downgrades » (« Update immediately » par défaut) | À la fin de la période | Une baisse d'offre prend effet au renouvellement. |
| « Cancel subscription » | À la fin de la période, sans remboursement | Ce que disent la page Abonnement et les CGV (7.1 et 7.2). |
| « Pause subscriptions » (éteint par défaut) | Laisser éteint | Le produit ne prévoit pas de mise en pause. |

La fenêtre mensuelle des quotas est la période payée de l'abonnement, relue chez Stripe (`services/quota.py`,
`poser_ancre`) : changer d'offre ne rend pas un quota neuf, les unités déjà utilisées de la période restent comptées, et
une baisse d'offre au-delà du nouveau quota bloque jusqu'au renouvellement. Avec les valeurs par défaut du portail, un
client pourrait encore prendre l'offre supérieure en fin de période, utiliser son quota, puis revenir à la sienne avant
la facture suivante sans l'avoir payée. Limite connue, même avec ces réglages : une hausse d'offre se paie au prorata
du temps restant et ouvre tout le quota de l'offre supérieure (dans la limite des plafonds du jour).

**Ce que les CGV promettent et que Stripe doit faire.** Rien dans le code ne le fait à sa place. Libellés lus dans la
documentation de Stripe le 23/12/2026 :

| Réglage | À choisir | Pourquoi |
|---|---|---|
| Billing > Revenue recovery > Retries (`https://dashboard.stripe.com/revenue_recovery/retries`) | Deux semaines de relances au plus (huit essais, valeur par défaut), puis « Cancel the subscription » | CGV 6.3. Laissé en retard (`past_due`), l'abonnement garderait l'offre ouverte sans paiement. |
| Billing > Revenue recovery > Emails, « Send emails when card payments fail » | Allumé | CGV 6.3 : le client est prévenu. |
| Settings > Business > Customer emails, « Successful payments » | Allumé | CGV 5.2 : la confirmation part avec la facture. |
| Portail, « Invoice history visible » (allumé par défaut) | Laisser allumé | CGV 6.4. |
| Settings > Billing > Invoices, numérotation | « Sequentially across your account » | Une seule suite de numéros, sans trou. |
| Settings > Billing > Invoices, « Default footer » | Le texte ci-dessous | Mentions obligatoires que Stripe n'écrit pas. |

> [Prénom Nom] EI, SIRET […], [RCS de … ou RNE]. TVA non applicable, article 293 B du CGI. Payée par carte à la date de
> la facture. Pas d'escompte pour paiement anticipé. En cas de retard : pénalités de trois fois le taux d'intérêt légal et
> indemnité forfaitaire de 40 € pour frais de recouvrement.

Le code fait le reste (`services/billing/stripe_provider.py`) : l'adresse du client demandée au paiement et reprise sur ses
factures, ce qu'il accepte écrit au-dessus du bouton de paiement, page, factures et e-mails en français.

**Le jour où Synorix facture la TVA** : créer le taux (`https://dashboard.stripe.com/tax-rates` : 20 %, France,
« Exclusive »), poser son identifiant `txr_…` dans `STRIPE_TAX_RATE`, redémarrer l'API, ajouter le taux à la main aux
abonnements déjà ouverts, changer la phrase du pied de facture et la ligne « TVA » des mentions légales.

**Facture électronique** (impots.gouv.fr, lu le 23/12/2026) : toute entreprise doit pouvoir en recevoir depuis le
1er septembre 2026, par une plateforme agréée. Une petite ou une micro-entreprise doit aussi en émettre au plus tard le
1er septembre 2027, avec le SIREN du client et la nature de l'opération : les factures de Stripe seules ne suffiront plus.

> `/api/metrics` expose des agrégats **plateforme** (cross-org). Il n'est
> jamais public : en prod, sans `METRICS_TOKEN` il renvoie 404 ; avec, il exige
> `Authorization: Bearer $METRICS_TOKEN`. Scrape ops/Prometheus → passer ce header.

```bash
sudo install -d -m 700 /etc/synorix
sudo install -m 600 /dev/null /etc/synorix/synorix.env
sudoedit /etc/synorix/synorix.env
```

### Lecture des PDF déposés : des processus isolés (KVM 2)

Toute pièce déposée est lue par PDFium dans un **processus enfant** (2 sur le KVM 2, réglé par l'unité systemd ; 1 par défaut dans le code) (`services/pdfium_processus.py`),
jamais dans l'API : recyclé, plafonné en mémoire (`RLIMIT_AS`) et avec un délai par pièce. Une pièce
piégée devient « non lisible » avec un avertissement qui la nomme ; l'API reste debout. Mesuré sur le
DCE de démonstration (99 pièces) : l'API reste à 15 Mo, l'enfant monte à 603 Mo résidents sur le plus
gros plan, et retombe à 25 Mo. Réglages facultatifs du `.env` (valeurs par défaut entre parenthèses) :

```
SYNORIX_EXTRACTION_PROCESSUS=1     # 0 = extraction dans l'API (diagnostic seulement, sans protection)
SYNORIX_PDFIUM_PROCESSUS=1         # nombre d'enfants PDFium : 1 par défaut ; 2 sur le KVM 2 (posé dans synorix-api.service)
SYNORIX_PDFIUM_AS_MO=1536          # plafond de mémoire virtuelle d'un enfant (0 = aucun)
SYNORIX_PDFIUM_TACHES_MAX=40       # l'enfant est remplacé après N tâches
SYNORIX_PDFIUM_RSS_MAX_MO=350      # ... ou dès que sa mémoire résidente dépasse ce seuil
SYNORIX_PDFIUM_ATTENTE_S=5         # attente d'un processus libre, travail interactif (aperçu) : puis 503 + Retry-After
SYNORIX_PDFIUM_ATTENTE_EXTRACTION_S=600   # idem pour l'extraction au dépôt (la pièce est alors à redéposer)
SYNORIX_X_ACCEL_PREFIX=/_fichiers_internes   # document entier servi par nginx (§8) ; vide en dev
SYNORIX_CACHE_APERCUS_DIR=/srv/synorix/backend/cache/apercus   # cache des images d'aperçu (hors webroot)
SYNORIX_CACHE_APERCUS_MO=2048      # plafond du cache, éviction LRU (2 Go = 2 % du disque de 100 Go)
SYNORIX_CACHE_FICHES_DIR=/srv/synorix/backend/cache/fiches   # pages d'aperçu des fiches « Mon entreprise » (hors webroot)
SYNORIX_CACHE_FICHES_MO=256        # plafond à part, éviction LRU (une fiche = 1 à 5 pages de ~100 Ko)
```

### LibreOffice : fichiers déposés convertis sans secret ni réseau

Les Word déposés (aperçu de « Voir dans le DCE ») et l'export PDF du mémoire passent par
`services/libreoffice_isole.py` : environnement en liste blanche (aucune variable du `.env`), profil
jetable par conversion (B19), **une conversion à la fois** (verrou partagé par l'API et le worker dans
`cache/libreoffice`), délai, plafond de mémoire, profil LibreOffice qui refuse les liens distants
(`BlockUntrustedRefererLinks`, mesuré : 9 connexions sortantes sans lui, 0 avec), espace de noms réseau
vide si le noyau le permet, et filtre seccomp qui refuse `connect()` (IP et sockets Unix : Postgres,
Redis), `ptrace`, `process_vm_readv/writev`, `pidfd_getfd`, `io_uring` et l'ABI x32. Le niveau obtenu
est journalisé à chaque conversion (`netns+seccomp`, `seccomp`, `aucune`). L'API se déclare non vidable
(`PR_SET_DUMPABLE=0`) : un enfant ne peut pas lire `/proc/<api>/environ` ; l'enfant PDFium ne reçoit
que `PATH`, `LANG`, `LC_ALL`.

**Landlock** (noyau ≥ 5.13, sans root ; ABI 4 = refus TCP en plus) : LibreOffice ne lit que le système,
sa configuration, Carlito et le dossier jetable où l'entrée est copiée ; il n'écrit que là. L'enfant PDFium
(lui aussi sous seccomp) ne lit que Python, le venv, `backend/services` et `backend/uploads`, et n'écrit
nulle part. Ni l'un ni l'autre ne lit `.env`. Limite : l'enfant PDFium, partagé entre organisations, lit
encore tout `uploads/` (passer la pièce par descripteur : après Ozcan). Sans Landlock, repli journalisé ;
avec `SYNORIX_LIBREOFFICE_RESEAU=exige`, conversion refusée. `/tmp` : soffice y crée son socket `OSL_PIPE_<uid>_…` (codé en dur). Quand l'espace de noms utilisateur est
permis, le dossier jetable est monté sur `/tmp` (niveau « tmp privé », journalisé) : le `/tmp` de l'API, sous
`PrivateTmp=true`, n'est ni listé ni lu ni effacé. Sinon (AppArmor d'Ubuntu 24.04, attendu sur le VPS ; mesuré le 20/12/2026 sur la
machine Ubuntu 24.04 des tests automatiques : niveau `netns+seccomp+landlock`, accepté par `exige`) : « tmp partagé »,
`MAKE_SOCK | REMOVE_FILE` sans `READ_DIR` ; LibreOffice ne liste ni ne lit rien dans `/tmp` mais peut effacer un fichier dont il
connaît le nom exact (ceux de l'API sont aléatoires) ; l'API balaie le socket laissé. Mesuré : durée inchangée (+1 % sur un Word
de 400 p.), pages et texte identiques. Réglages facultatifs du `.env` :

```
SYNORIX_LIBREOFFICE_DIR=/srv/synorix/backend/cache/libreoffice   # verrou + profils jetables (ReadWritePaths)
SYNORIX_LIBREOFFICE_AS_MO=1536         # plafond de mémoire virtuelle (pic mesuré : 992 Mo, Word de 400 p.)
SYNORIX_LIBREOFFICE_FICHIER_MO=512     # taille maximale d'un fichier à convertir
SYNORIX_LIBREOFFICE_DELAI_S=120        # + 2 s par Mo pour un fichier déposé, 600 s au plus
SYNORIX_LIBREOFFICE_ATTENTE_S=90       # attente du verrou, export (interactif)
SYNORIX_LIBREOFFICE_ATTENTE_DEPOT_S=900   # attente du verrou, Word déposé (arrière-plan)
SYNORIX_LIBREOFFICE_RESEAU=auto        # exige | auto | netns | seccomp | aucun ; « exige » en prod une fois vérifié
SYNORIX_DUMPABLE=                      # 1 = désactive PR_SET_DUMPABLE (diagnostic py-spy seulement)
SYNORIX_LIBREOFFICE_LANDLOCK=auto      # auto | aucun
SYNORIX_LIBREOFFICE_TMP=auto           # auto (/tmp privé si l'espace de noms de montage est permis) | partage (repli)
SYNORIX_PDFIUM_LANDLOCK=auto           # auto | aucun
SYNORIX_PDFIUM_LECTURE_DIRS=           # dossiers de pièces en plus de backend/uploads, séparés par « : »
```

### Tesseract : pièces scannées et photos lues sur le serveur

Un règlement, un CCAP, un CCTP, un acte d'engagement ou un cadre de mémoire scanné est reconnu au dépôt (`services/pieces_numerisees.py`,
`services/ocr_local.py`), comme la photo ou le scan d'un Kbis, d'une attestation ou d'un certificat dans « Mon entreprise » : rien ne part vers un service extérieur. Même bac à sable que LibreOffice (`services/isolement.py`) : ni
réseau, ni secret, ni `uploads/`, une pièce à la fois sur la machine, un seul cœur, en basse priorité. Mesuré : 1,5 à 2,5 s par page,
100 Mo au pic. Un tableau de prix n'est jamais reconnu, et une pièce s'arrête à 150 pages scannées. Réglages facultatifs du `.env` :

```
SYNORIX_OCR=1                                       # 0 : aucune reconnaissance
SYNORIX_OCR_DIR=/srv/synorix/backend/cache/ocr      # verrou + dossiers jetables (ReadWritePaths)
```

### libarchive : dossiers publiés en .7z ou en .rar

L'archive est rouverte comme un ZIP (`services/archive_convertie.py`), dans le même bac à sable, à la place d'une conversion
LibreOffice (jamais les deux à la fois), puis lue comme lui : mêmes plafonds, mêmes pièces. Mesuré : 160 Mo en 10 s, 26 Mo de mémoire.
Une archive protégée par un mot de passe, en plusieurs volumes ou « solide » en RAR 4 ne s'ouvre pas : le client lit qu'il doit la
décompresser. Réglage facultatif : `SYNORIX_ARCHIVES_DIR=/srv/synorix/backend/cache/archives` (dossiers jetables).

---

## 7. systemd — service uvicorn

Fichier : `deploy/systemd/synorix-api.service` → `/etc/systemd/system/synorix-api.service`.
Les raisons de chaque réglage sont en commentaire dans le fichier. L'essentiel :

- `--workers 1` **obligatoire** : la progression vit en mémoire du processus, les travaux longs tournent
  en threads de l'API, la réconciliation au démarrage suppose un seul processus
  (`services/run_reconciliation.py`). Ne remonter qu'après le portage progression → Redis et
  travaux longs → Celery.
- `--forwarded-allow-ips 127.0.0.1`, **jamais `*`** (sinon l'IP client se falsifie par `X-Forwarded-For`
  et contourne les limites de débit par IP).
- `KillSignal=SIGTERM` (B6) : uvicorn ne gère que SIGINT et SIGTERM ; SIGQUIT le tue sans arrêt propre.
  `--timeout-graceful-shutdown 20` : sans lui, un flux SSE ouvert bloque l'arrêt jusqu'au SIGKILL.
  Les travaux coupés sont repris par la réconciliation au démarrage suivant (`extracting_text`,
  `extracting_zip`, `analyzing`, `generating` ; `detecting_lots` revient à `ready`).
- `MemoryHigh=2800M`, `MemoryMax=3240M`, `OOMPolicy=continue`, `CPUQuota=150%`, `TasksMax=512` : le groupe compte l'API,
  les deux enfants PDFium, LibreOffice et Tesseract ; au plafond, le noyau tue un enfant, l'API reste debout.
- Durcissement : `ProtectSystem=strict`, `ProtectHome=true`, `PrivateTmp=true` ;
  `ReadWritePaths` = `uploads`, `cache` (aperçus de « Voir dans le DCE »), `/var/log/synorix`.

```bash
sudo systemd-analyze verify /etc/systemd/system/synorix-api.service
sudo systemctl daemon-reload && sudo systemctl enable --now synorix-api
journalctl -u synorix-api -f   # « Application startup complete »
```

---

## 8. nginx — reverse proxy + SSL

Fichiers : `deploy/nginx/synorix.conf` → `/etc/nginx/sites-available/synorix`, et ses 3 extraits
`deploy/nginx/synorix-{proxy,entetes,entetes-statiques}.conf` → `/etc/nginx/snippets/`.
Essayé avec le nginx 1.24 d'Ubuntu noble (bloc 6). Ce qu'il règle :

- **`.mjs` en `application/javascript`** : `mime.types` ne connaît pas `.mjs` ; servi en
  `application/octet-stream`, le worker de pdf.js serait refusé et « Voir dans le DCE » ne s'ouvrirait pas.
- **Compression** : le build dépose un `.gz` et un `.br` à côté de chaque fichier ; `gzip_static on`,
  compression à la volée en repli ; Brotli si `libnginx-mod-http-brotli-static` est installé.
  L'API n'est pas compressée par nginx (BREACH).
- **Cache** : `index.html` et routes SPA en `no-cache` ; fichiers à empreinte de `assets/` immuables un an ;
  jamais de cache sur une 404.
- **En-têtes de la page** : HSTS, `X-Frame-Options DENY`, `Referrer-Policy`, `Permissions-Policy`,
  **CSP du front bloquante** (`Content-Security-Policy`, depuis le 12/11/2026 : P1-1 de la relecture de sécurité ;
  chaque refus est signalé sur `POST /api/csp-rapport`). Vérifiée sur la version construite, servie avec cette CSP :
  40 écrans clair et nuit (site, connexion, inscription, appli), « Voir dans le DCE » (pdf.js et son worker) et un
  téléchargement (`blob:`) : 0 violation. Les en-têtes de l'API restent posés par FastAPI (`main.py`).
  - **Retour en observation, en une ligne**, si une violation légitime apparaît en production (un écran qui ne
    charge plus, des `csp-rapport` dans `journalctl -u synorix-api`) :
    `sudo sed -i 's/Content-Security-Policy /Content-Security-Policy-Report-Only /' /etc/nginx/snippets/synorix-entetes.conf && sudo nginx -t && sudo systemctl reload nginx`.
    Retour au mode bloquant, une fois l'origine ajoutée : la même ligne, les deux termes inversés.
  - **Le jour où l'instance Clerk de production est choisie**, `https://*.clerk.accounts.dev` sort de `script-src`,
    `connect-src` et `frame-src` (n'importe qui peut ouvrir une instance sous ce domaine). Il reste aujourd'hui : le
    banc et la recette utilisent Clerk de développement.
- **X-Accel-Redirect** : FastAPI vérifie la signature et l'organisation, puis répond sans corps avec
  `X-Accel-Redirect: /_fichiers_internes/<chemin>` ; nginx sert le fichier avec ses plages (206).
  `location /_fichiers_internes/` est `internal` : 404 de l'extérieur. Côté `.env` :
  `SYNORIX_X_ACCEL_PREFIX=/_fichiers_internes`. nginx (`www-data`) doit pouvoir lire `uploads/`.
- **Plafonds de corps** : 2 Go pour le seul dépôt du DCE (`POST /api/projects/{id}/documents`,
  `routers/projects.py`), 60 Mo ailleurs (dépôts de l'appli à 50 Mo au plus).
- **Débit** : 20 requêtes/s par IP sur `/api/` (rafale 40), en plus des limites de l'appli.
- **API injoignable** (arrêtée, en redémarrage, délai dépassé) ou rafale refusée : au lieu des pages anglaises de nginx
  (502, 503, 504), `location @api_indisponible` rend un **503 JSON en français** (`detail` : « Synorix est momentanément
  indisponible. Réessayez dans quelques instants. »), `Retry-After: 30`, jamais en cache ; le front affiche cette phrase.
  Les réponses de l'API elle-même passent telles quelles. Vérification : `sudo systemctl stop synorix-api`, puis
  `curl -s -i https://synorix.tech/api/projects | sed -n '1p;$p'` → `HTTP/2 503` et la phrase, accents en échappements JSON
(`{"detail":"Synorix est momentan\u00e9ment indisponible. R\u00e9essayez dans quelques instants."}`) ; `sudo systemctl start synorix-api`.
- **Racine** : `/srv/synorix/www`, alimentée par `deploy/outils/publier_front.sh` (§10).

```bash
sudo nginx -t && sudo systemctl reload nginx
deploy/outils/verifier_prod.sh https://synorix.tech /srv/synorix/www   # lecture seule ; attendu : « --- 0 KO »
```

### SSL Let's Encrypt

```bash
certbot --nginx -d synorix.tech -d www.synorix.tech \
  --email "<ton adresse qui reçoit vraiment>" --agree-tos --redirect
# Renouvellement automatique installé par défaut
systemctl status snap.certbot.renew.timer
```

---

## 9. Services additionnels

### 9.1 Bot Telegram (si activé via skill telegram)

> Le module `services.telegram_bot` n'existe pas dans le code d'aujourd'hui : cette unité n'est **pas** à installer en V1.

`/etc/systemd/system/synorix-telegram.service` :

```ini
[Unit]
Description=Synorix Telegram bridge
After=network.target

[Service]
Type=simple
User=synorix
Group=synorix
WorkingDirectory=/srv/synorix/backend
EnvironmentFile=/etc/synorix/synorix.env
ExecStart=/srv/synorix/backend/venv/bin/python -m services.telegram_bot
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

### 9.2 Worker Celery + Beat

Les tâches planifiées exigent **deux** unités : le **worker** exécute les tâches, le **beat** les
planifie (`celery_app.conf.beat_schedule`, `backend/tasks/check_expiry.py`). Sans beat, aucune ne part :

| Entrée du planning | Tâche | Rythme |
|---|---|---|
| `check-expiry-daily` | `tasks.check_expiry.check_all_expirations` (expirations du coffre, remises dans trois jours ou moins, relances) | 5 h UTC |
| `emails-en-file-2min` | `tasks.emails.envoyer` (les e-mails des notifications, un par entreprise ; serveur d'e-mails injoignable : réessai pendant 12 h, `services/file_emails.py`) | 2 min |
| `purge-ao-supprimes-daily` | `tasks.purge_ao.purger_ao_supprimes` (B18 ; simulation tant que `SYNORIX_PURGE_AO_ACTIVE` ≠ 1) | 4 h UTC |
| `durees-de-conservation-daily` | `tasks.conservation.appliquer_les_durees` (les autres durées annoncées aux clients, `ARCHITECTURE_V2.md` § 7.13 : corbeille du coffre-fort et comptes sans visite, en simulation tant que `SYNORIX_PURGE_AO_ACTIVE` ≠ 1 ; journal d'audit, notifications, registre des AO offerts et images d'aperçu, toujours) | 4 h 20 UTC |
| `suppressions-comptes-echues-daily` | `tasks.suppression_comptes.executer_suppressions_echues` (D23 : filet des suppressions de compte programmées ; puis élague le journal des effacements et le compare à la base, `BACKUP_RECOVERY.md` § 3.3) | 4 h 40 UTC |
| `veille-boamp-6h` | `tasks.veille_boamp.synchroniser_veille` (avis du BOAMP) | 6 h |
| `depot-lectures-differees-1h` | `tasks.depot_lectures.reprendre_lectures_differees` (lectures de dépôts reportées) | 1 h |
| `veille-modeles-ia-lundi` | `tasks.veille_modeles_ia.verifier_modeles` (veille des modèles d'IA : lecture du catalogue, puis examen payant et adoption d'une version plus récente et pas plus chère, sauf `MODELES_ADOPTION_AUTO=false` ; e-mail à `ALERTES_EMAIL` seulement s'il y a du nouveau ; ce qui a été signalé est retenu dans Redis, ensemble `synorix:veille_modeles:signales`) | lundi, 6 h UTC |
| `sauvegarde-de-nuit-chaque-matin` | `tasks.sauvegardes.surveiller` (la sauvegarde de 3 h est-elle allée au bout ? sinon, e-mail à `ALERTES_EMAIL`, `BACKUP_RECOVERY.md`) | 6 h 30 UTC |
| `battement-sante-5min` | `tasks.battement.battre` (écrit l'heure dans Redis, clé `synorix:sante:battement` ; `/api/health` la relit : plus de battement depuis 15 minutes, la sonde répond 503, § 12.1) | 5 min |

5 h UTC : 6 h à Paris l'hiver, 7 h l'été, après la sauvegarde de nuit et les effacements. Un passage manqué, serveur
arrêté, part au redémarrage du beat.

Après un déploiement qui ajoute une tâche, **redémarrer le beat** (il lit le planning à son démarrage) et vérifier :
`sudo journalctl -u synorix-celery-beat --since "-5min" --no-pager | grep -c "beat: Starting"` → au moins `1`, puis
`S /srv/synorix/backend/venv/bin/celery -A tasks inspect registered | grep -c suppression_comptes` → `1` (`S` :
`BACKUP_RECOVERY.md` § 3.0).
Preuve que le beat, la file et le worker tournent ensemble : `curl -s https://synorix.tech/api/health` donne
`"celery":"up"` dans les 5 minutes (`"starting"` en attendant, pendant 15 minutes au plus après un redémarrage de l'API).

`celery`, `kombu` et `redis` sont épinglés **ensemble** dans `requirements.txt` : kombu 5.7.0 (3/11/2026) refuse redis-py
avant 6.1, et avec lui le worker s'arrêtait au démarrage (`VersionMismatch` au journal), le beat à son premier envoi.
Monter l'un sans les autres se vérifie avec `tests/test_worker_celery_demarre.py` (un vrai worker, avec un Redis).

`-A tasks` résout l'app exposée par `backend/tasks/__init__.py` (R13 : ce
fichier était vide, la commande ne trouvait aucune app).

Fichiers : `deploy/systemd/synorix-celery-worker.service` et `synorix-celery-beat.service`
→ `/etc/systemd/system/`.
- **Worker** : `-c 2` (2 vCPU), enfant remplacé après 50 tâches ou 300 Mo, `MemoryHigh=700M`, `MemoryMax=800M`, `CPUQuota=100%`.
  Il exécute aussi les **effacements** (B18, `tasks/purge_ao.py`, `tasks/conservation.py`) : en simulation tant que
  `SYNORIX_PURGE_AO_ACTIVE` ne vaut pas `1` (comptes seulement, aucun nom) ; délai `SYNORIX_PURGE_AO_JOURS=30`.
  Au journal, à chaque passage, avec leur mode (réel ou SIMULATION) : « Purge AO », « Purge de la corbeille » et
  « Comptes sans visite » ; puis « Durées de conservation ». Une ligne « échec sur un projet (…) » ou « sur un
  élément (…) » donne le type de l'erreur, l'endroit du code et la contrainte de la base, jamais le dossier.
- **Beat** : fichier d'état dans `/var/lib/synorix-beat` (`StateDirectory`), le code reste en lecture seule.

Activation :

```bash
sudo systemctl enable --now synorix-celery-worker synorix-celery-beat
sudo systemctl status synorix-celery-beat   # doit être active (running)
```

---

## 10. Déploiement d'une version

**Code** : le serveur clone le dépôt privé avec sa **propre clé de déploiement GitHub, en lecture
seule** (`~deploy/.ssh/github_synorix`, déclarée dans le dépôt : Settings → Deploy keys, sans
« Allow write access »). Une clé compromise ne donne accès qu'en lecture à ce seul dépôt.

**Front** : construit sur le PC de Mohamed, jamais sur le serveur :
```bash
# depuis le dépôt, sur le PC (frontend/.env.production doit exister, ignoré par git)
deploy/outils/envoyer_front.sh deploy@synorix.tech --simulation
deploy/outils/envoyer_front.sh deploy@synorix.tech
```
Il lance `npm run build` (tsc, vite, précompression `.gz`/`.br`), envoie `dist/` par rsync dans
`/srv/synorix/frontend/dist` (dossier de dépôt, non servi), puis lance `publier_front.sh` sur le serveur :
nouveaux assets d'abord, `index.html` en dernier, anciens assets gardés 7 jours.
**Garde** : il refuse d'envoyer si le commit du PC (`git rev-parse HEAD`) n'est pas celui du serveur, ou si
`frontend/` a une modification non commitée (fichier non suivi compris) ; vérifié avant le build et juste
avant l'envoi. Jamais un front d'une version avec un back d'une autre : déployer le backend d'abord.

**Backend** (`/srv/synorix/deploy.sh`, exécuté par `deploy`) :

```bash
#!/usr/bin/env bash
set -euo pipefail
cd /srv/synorix
echo "→ Code"
git fetch origin
git checkout main
git pull --ff-only origin main
echo "→ Dépendances Python"
backend/venv/bin/pip install -r backend/requirements.lock --quiet
echo "→ Migrations (alembic, source unique du schéma ; l'API refuse de démarrer hors de la head)"
sudo systemd-run --wait --pipe --quiet -p User=synorix -p EnvironmentFile=/etc/synorix/synorix.env \
  -p WorkingDirectory=/srv/synorix/backend /srv/synorix/backend/venv/bin/alembic -c alembic.ini upgrade head
echo "→ Redémarrage (worker et beat aussi : ils chargent le code à leur démarrage)"
sudo systemctl restart synorix-api synorix-celery-worker synorix-celery-beat
sudo systemctl reload nginx
sleep 3
curl -fsS https://synorix.tech/api/health
echo "✓ Déployé"
```
Le `curl -f` final s'arrête en erreur (code 22, pas de « ✓ Déployé ») si l'API répond 503 : la base, Redis ou les
tâches planifiées ne répondent pas ; `curl -s https://synorix.tech/api/health` dit lequel (§ 12.1).

Ordre d'une mise à jour : `ssh deploy@synorix.tech /srv/synorix/deploy.sh`, puis `envoyer_front.sh`.
Branche : `main`, après fusion de la branche de travail avec l'accord de Mohamed (décision du 27/10).
Ne déployer qu'un commit de `main` dont tous les contrôles de GitHub sont verts (Interface, Serveur, Parcours, Code, Secrets) :
onglet Actions du dépôt, `docs/ARCHITECTURE_V2.md` § 10.4.

**Textes légaux** (`frontend/public/legal/*.md`, publiés avec le front) :

- Avant la première vente : remplir chaque `[À COMPLÉTER]` (`verifier_prod.sh` rend un KO tant qu'il en reste), faire
  relire les textes par un juriste, ouvrir les quatre adresses citées (contact, support, billing, privacy).
- Ils décrivent le code et le serveur : une durée, un prestataire, le contenu de l'export ou la clé d'un cookie qui change
  fait rougir `tests/test_pages_legales_audit_11.py` ou `frontend/tests/pages-legales.test.tsx`. Ils supposent aussi un
  serveur créé en France, et une boîte vidée des messages de plus de trois ans.
- Un prestataire nouveau (Sentry, Voyage, un autre envoi d'e-mails), un prix ou une condition qui change : prévenir les
  clients par e-mail 30 jours avant (adresses : `INCIDENTS.md` § 4.3, sans le `WHERE`).
- Un changement des CGV, des CGU ou de l'accord de traitement : nouvelle date en tête du texte, la même dans
  `VERSION_CONDITIONS` (`routers/stripe_billing.py`), et l'ancienne version gardée (git), envoyée à qui la demande.

---

## 11. Sauvegardes

Chaque nuit (`synorix-sauvegarde.timer`, 03:00) : `deploy/sauvegarde/synorix-sauvegarde.sh` fait un
`pg_dump` de la base (vérifié lisible avant de remplacer le précédent), puis envoie les journaux du serveur, la base et
`uploads/` (journal des effacements compris) **chiffrés par restic** vers un dépôt **hors du VPS** (Backblaze B2, région UE). Rétention : 7 jours,
4 semaines, 5 mois ; `restic check` chaque jour, échantillon des données le dimanche. Pas allée au bout : un e-mail à
`ALERTES_EMAIL` à 6 h 30 UTC, chaque matin. Compartiment et clé : `BACKUP_RECOVERY.md` § 7.1 (**une clé qui ne sait pas
effacer une version**, sinon qui prend le serveur efface aussi les sauvegardes). Identifiants dans
`/etc/synorix/sauvegarde.env` et mot de passe de restic dans `/etc/synorix/restic-mdp` (root, 0600, tapés
sur le serveur ; **une copie du mot de passe de restic hors du serveur**, sinon les sauvegardes sont
illisibles). Essayé en local le 27/10/2026 : deux passages (le second n'envoie rien de plus), restauration
du dump (17 tables avec données à l'époque ; 25 tables au schéma 0034 et 0035, 26 depuis 0036) et d'une pièce (identique), base
restaurée relue. Restauration : `BACKUP_RECOVERY.md`.

**Essai de restauration (R-03, une fois par mois et après tout changement de la sauvegarde)** : relire un dump de restic,
le restaurer dans une base **jetable**, compter les lignes de chaque table et les comparer à celles du dump (blocs
COPY), puis supprimer la base. `pg_restore --list` seul ne prouve rien : il lit le sommaire, pas les données.

```bash
sudo -i
install -m 750 /srv/synorix/deploy/sauvegarde/synorix-essai-restauration.sh /usr/local/sbin/synorix-essai-restauration
set -a; . /etc/synorix/sauvegarde.env; set +a
restic snapshots --tag synorix             # à lire : la nuit dernière, les six d'avant, puis une par semaine et par mois
restic restore latest --tag synorix --target /root/essai --include /var/backups/synorix/synorix.dump
synorix-essai-restauration /root/essai/var/backups/synorix/synorix.dump    # base synorix_essai, supprimée à la fin
echo $?                                                                    # 0 = chaque table restaurée en entier
rm -rf /root/essai
```

Sortie attendue : `essai de restauration OK : <n> tables, <m> lignes, toutes restaurées`. En écart : les tables
concernées (`<` dump, `>` base restaurée) et le code 1. Joué en local le 12/11/2026 sur une copie de la base jetable
(dump de 36 Mo, 26 tables, 8 702 lignes, code 0) ; rejoué le 23/12/2026 avec le dump sous `/root`, comme ici : le script
le passe par l'entrée standard, `postgres` ne peut pas l'y lire. Le script refuse de prendre la base de production pour
base d'essai.

---

## 12. Monitoring de base

### 12.1 Sondes de santé et surveillance

| Adresse | Ce qu'elle regarde | Réponse |
|---|---|---|
| `/api/health` | la base, Redis et les tâches planifiées (un battement toutes les 5 minutes, § 9.2) | **200** `{"status":"ok","db":"up","redis":"up","celery":"up"}` ; **503** et `"status":"degraded"` dès que l'un vaut `"down"` |
| `/api/health/live` | rien : le processus de l'API répond | 200 `{"status":"ok"}` |

- `"celery":"down"` : aucun battement depuis 15 minutes. Le beat ou le worker est arrêté, la file est bloquée, ou les
  deux enfants du worker sont occupés depuis tout ce temps : `systemctl status synorix-celery-worker synorix-celery-beat`.
  `"starting"` (200) : l'API a démarré depuis moins de 15 minutes et attend le premier battement.
- 503 sur `/api/health` et 200 sur `/api/health/live` : une dépendance est en panne, pas l'API. Aucune réponse aux
  deux : l'API, nginx ou le serveur.
- Avec `Authorization: Bearer $METRICS_TOKEN`, `/api/health` ajoute la version, le disque libre et l'âge du dernier
  battement (`celery_heartbeat_age_seconds`).
- Au journal de l'API, une ligne par changement : « Santé : Redis ne répond pas », « Santé : plus de battement des
  tâches planifiées depuis … », puis une ligne au retour.

**Surveillance externe (à mettre en place, le serveur ne peut pas dire lui-même qu'il est éteint)** : un service hors
du VPS appelle `https://synorix.tech/api/health` et alerte par e-mail ou SMS quand le code n'est pas 200. Une seule
sonde suffit : elle couvre le serveur, nginx, l'API, la base, Redis et les tâches planifiées. Exemple gratuit à ce
volume : UptimeRobot (offre gratuite lue le 20/12/2026 : 50 sondes, une vérification toutes les 5 minutes, usage
commercial admis, contre-vérification avant d'alerter). Avant l'ouverture, l'essayer une fois :
`sudo systemctl stop redis-server`, attendre l'alerte, `sudo systemctl start redis-server`.

En complément sur le serveur, `/etc/cron.d/synorix-uptime` (muet si le VPS tombe ; demande une commande `mail` qui
envoie vraiment, aucune n'est installée par ce guide ; un e-mail par minute tant que la panne dure) :

```cron
* * * * * synorix /usr/bin/curl -fsS https://synorix.tech/api/health > /dev/null || echo "[$(date)] Synorix DOWN" | mail -s "ALERT Synorix down" "<ton adresse qui reçoit vraiment>"
```

### 12.2 Journaux

- `journalctl -u synorix-api -f` — requêtes, appli et erreurs
- `journalctl -u synorix-api | grep "Limiteur de débit"` — Redis injoignable (R-05) : les limites de débit
  passent sur un compteur en mémoire du processus, une ligne ERROR à la panne, une ligne au retour de Redis
- `tail -f /var/log/nginx/synorix.access.log` — trafic
- `tail -f /var/log/nginx/synorix.error.log` — erreurs proxy
- `tail -f /var/log/postgresql/postgresql-16-main.log` — base : connexions (compte, adresse, programme) et erreurs

L'API écrit une ligne par requête (`backend/log_config.json`, `services/journaux.py`) :

```
INFO:     203.0.113.9:0 org=<entreprise> user=<compte> "GET /api/projects/<ao> HTTP/1.1" 200 OK 84 ms
```

`org` et `user` sont les identifiants de la base ; « - » pour une page publique, un jeton refusé ou un webhook. La
durée court jusqu'au début de la réponse. Un fichier ouvert (`/api/files/view/…`) est désigné par son identifiant,
jamais par son nom, avec son entreprise ; la personne est sur la ligne `/api/files/sign` qui précède.

Après une intrusion ou une erreur d'accès, qui est touché (une entreprise a-t-elle ouvert les données d'une autre, à qui
écrire : `INCIDENTS.md` § 4) :

```bash
# Les entreprises atteintes depuis une adresse IP
journalctl -u synorix-api --since "2026-12-20" -o cat | grep -F ' ADRESSE:' | grep -o 'org=[^ ]*' | sort | uniq -c
# Les adresses IP qui se sont servies d'un compte
journalctl -u synorix-api --since "2026-12-20" -o cat | grep -F ' user=COMPTE ' | awk '{print $2}' | sort | uniq -c
# Les fichiers d'une entreprise qui ont été ouverts, et quand
journalctl -u synorix-api --since "2026-12-20" -o short-iso | grep -F ' org=ENTREPRISE ' | grep -F '/api/files/'
```

Le serveur garde six mois de journal (`deploy/journald/synorix.conf` : 175 à 182 jours, 4 Go au plus) et quatorze jours
d'accès nginx (réglage d'Ubuntu, `/etc/logrotate.d/nginx`) ; la sauvegarde de nuit en garde une copie hors du serveur
(§ 11). Une fois par trimestre, vérifier qu'il remonte bien aussi loin : `journalctl --list-boots | head -1`, puis
`journalctl -u synorix-api -o short-iso | head -1`.

Le journal ne nomme aucun client : les lignes de l'appli (API, worker, beat) passent par des masques (adresses e-mail,
numéros longs, jetons, signatures, noms de fichiers, valeurs d'une requête SQL). Ils ne reconnaissent pas un nom de
personne écrit en toutes lettres : une ligne nouvelle cite un identifiant, jamais un nom. nginx et PostgreSQL suivent la
même règle : l'adresse d'un fichier déposé s'y réduit à `/api/files/*` (seules ses erreurs critiques y sont notées, les
autres se lisent au journal de l'API), et une erreur de la base n'y recopie ni la requête ni la ligne refusée.

### 12.3 Suivi des erreurs (Sentry)

Le journal garde tout mais n'alerte personne. Avec `SENTRY_DSN` posé, chaque erreur imprévue part vers un service
compatible Sentry, qui prévient par e-mail à sa première apparition (règle d'alerte du projet, étape 5 ;
`services/suivi_erreurs.py`) :

| Ce qui part | D'où |
|---|---|
| Exception non rattrapée, réponse 5xx, ligne ERROR du journal (plafonds communs d'IA compris) | L'API (routes, analyse et mémoire en fil détaché), le worker, le beat ; un refus de démarrer aussi |
| Erreur d'écran : « Cet écran n'a pas pu s'afficher », erreur de script, promesse rejetée sans suite | L'interface, par `POST /api/erreurs-interface` : le navigateur n'appelle que notre serveur, la politique de sécurité de contenu ne change pas |

**Ce qui ne part jamais** (réduction à une liste fermée de champs, relue sur un banc par
`tests/test_suivi_erreurs_audit_18.py`) : variables locales, corps et en-têtes des requêtes, cookies, chaîne de requête,
adresse IP, identité de l'utilisateur (seul l'identifiant de son organisation, une suite tirée au hasard), contenu des
appels à l'IA, traces de performance, journaux. Les textes libres (message d'une exception, ligne de journal) sont
masqués : adresses e-mail, numéros longs (SIRET, téléphone), jetons, clés, noms des fichiers déposés. Limite : le nom
d'une personne écrit en toutes lettres dans un message d'erreur ne se reconnaît pas ; aucune ligne ERROR du code n'en
porte au 20/12/2026.

**Plafonds**, comptés dans Redis, donc communs aux trois services et gardés d'un redémarrage à l'autre : une même
erreur part 5 fois par heure et 10 fois par jour ; en tout, 100 erreurs du serveur et 60 de l'interface par jour,
soit 4 960 par mois au plus. Offre gratuite de sentry.io lue le 20/12/2026 : 5 000 erreurs par mois, un seul
utilisateur, alertes par e-mail ; quota atteint, le service n'accepte plus rien jusqu'au mois suivant et prévient le
propriétaire du compte par e-mail. Essai du 20/12/2026 : l'API relancée 12 fois de suite sur un schéma en retard
d'une migration a envoyé 5 événements. Redis arrêté : chaque processus applique les mêmes plafonds à lui seul, et une
API qui redémarre en boucle n'est plus retenue (12 événements pour 12 démarrages).

**Mise en place**, une fois :

1. Ajouter le service à la liste des sous-traitants de la politique de confidentialité
   (`frontend/public/legal/politique-confidentialite.md`) avant de poser l'adresse.
2. Créer le compte sur sentry.io en choisissant le stockage des données dans l'**Union européenne** : ce choix se
   fait à la création de l'organisation et ne se change plus. Créer un seul projet (plateforme Python ou FastAPI)
   pour les trois services et l'interface : la balise `role` les distingue (`api`, `worker`, `beat`, `interface`).
3. Copier l'adresse du projet (« DSN », dans les réglages du projet, « Client Keys ») dans
   `/etc/synorix/synorix.env` : `SENTRY_DSN=https://…`, puis redémarrer `synorix-api`, `synorix-celery-worker` et
   `synorix-celery-beat`. Au journal de chacun : « Suivi des erreurs : allumé (api) » (ou `worker`, `beat`).
4. Essayer la chaîne, e-mail compris, avec le jeton `METRICS_TOKEN` :

   ```bash
   curl -s -o /dev/null -w '%{http_code}\n' -X POST -H "Authorization: Bearer $METRICS_TOKEN" \
     https://synorix.tech/api/ops/erreur-volontaire                # 500 : erreur levée exprès dans l'API
   curl -s -o /dev/null -w '%{http_code}\n' -X POST -H "Authorization: Bearer $METRICS_TOKEN" \
     "https://synorix.tech/api/ops/erreur-volontaire?ou=worker"    # 202 : erreur levée exprès dans le worker
   ```

   Deux erreurs `ErreurVolontaire` doivent apparaître dans le projet en moins d'une minute, avec un e-mail. Autres
   réponses : 409, `SENTRY_DSN` est vide ou inutilisable ; 404, jeton absent ou faux ; 503, la file des tâches ne
   répond pas.
5. Dans le projet, vérifier qu'une règle d'alerte envoie un e-mail pour chaque nouvelle erreur.

Lire une erreur : la balise `org` porte l'identifiant de l'organisation (`organizations.id`), `release` le commit
déployé, `environment` vaut `production` hors `DEBUG`. Les erreurs de l'interface (`role` = `interface`) portent le
chemin de la page, le navigateur et sa version majeure, et une pile dans le code tel qu'il est servi (noms courts, une
seule ligne : il n'y a pas de cartes de source) ; le journal de l'API en garde une ligne, « Erreur d'interface (…) ».

---

## 13. Procédure de rollback

```bash
ssh deploy@synorix.tech
cd /srv/synorix && git log --oneline -5
git checkout <SHA_DU_DERNIER_BON_COMMIT>
backend/venv/bin/pip install -r backend/requirements.lock --quiet
sudo systemctl restart synorix-api synorix-celery-worker synorix-celery-beat
```
Puis, sur le PC : `git checkout <même SHA>` et `deploy/outils/envoyer_front.sh deploy@synorix.tech`.
Si la régression vient d'une migration : `alembic downgrade <révision>` **avant** le `git checkout`, services arrêtés, avec
le code encore en place (chaque migration a sa descente ; essayé pour 0024, 0025, 0034 → 0033 → 0034 et, le 12/11/2026,
0037 → 0034 → 0037). Dans l'autre ordre, l'ancien code ne connaît pas la révision de la base : « Can't locate revision
identified by '0037' ». Et l'API refuse de démarrer tant que la base n'est pas exactement à la head de son code
(« Schéma non à jour (alembic à '0034', head '0037') », `main.py`) : un retour à une empreinte d'une autre head passe
toujours par la descente, ou restauration de la sauvegarde (`BACKUP_RECOVERY.md` §3). Une descente
efface les colonnes et tables ajoutées par la migration, **avec leurs données** (0035 : les demandes de suppression de
compte programmées, que le rejeu du journal repose, `BACKUP_RECOVERY.md` § 3.3 ; 0036 : les styles d'entreprise lus ; 0037 ne retire que des index, l'extension `pg_trgm` reste ;
0038 : le registre des AO offerts déjà utilisés, un essai redeviendrait possible pour ces entreprises ; 0039 : la dépense
du jour des comptes supprimés ; 0040 : les dates de visite, les 24 mois repartent du jour où elle est rejouée ; 0041 : les
e-mails de notification encore en file ; 0042 : l'heure des dates de remise corrigées, la date reste ; 0043 : les rapports
des tableaux de prix, le motif « À relire » reprend la place du nom de la pièce ; 0044 : rien ne se perd, les tableaux de
prix restent sur leur ligne de la liste, l'ancien écran Déposer ne les montre plus ; 0045 : refusée tant qu'un appel d'offres a
deux mémoires, elle en effacerait un ; 0046 : l'avancée des lots qui ne sont pas ouverts, leurs mémoires restent ; 0047 : rien du client, l'analyse suivante relit tout ;
0048 et 0049 : les additifs, puis les cahiers uniques et les dossiers en un seul fichier, redeviennent « Autre pièce », que l'analyse
ne lit pas ; 0050 : les versions d'IA adoptées ou écartées, celles du fichier reprennent et le lundi suivant les examine de nouveau ;
0051 : les longueurs choisies, chaque mémoire suit de nouveau la limite de son dossier ; 0052 : rien du client, la liste des
pièces se refait aux mots-clés ; 0053 : ces trois sortes de pièces redeviennent « Autre pièce » ; 0054 ne retire que des index).
`alembic downgrade base` passe depuis R-01 (`eb4b2fc`, `tests/test_migrations_aller_retour_r01.py`) ; pour repartir de
zéro, `dropdb` puis A11 (VPS.md C4) reste le plus sûr.

---

## 14. Checklist pré-mise en prod

- [ ] DNS A `synorix.tech` → IP VPS validé
- [ ] DNS A `www.synorix.tech` → IP VPS validé
- [ ] SSL Let's Encrypt installé
La liste suivie le jour de la mise en ligne, case par case, avec la commande et ce qu'on doit voir :
`.claude/echange/sprint-ozcan/JOUR-J.md`. Rappel des points de cette page :

- [ ] Tous les contrôles de GitHub (Interface, Serveur, Parcours, Code, Secrets) sont verts sur le commit de `main` à déployer (§ 10)
- [ ] `/etc/synorix/synorix.env` rempli avec toutes les vraies valeurs (pas de `sk_test_...`), sans `AWS_*`
- [ ] `frontend/.env.production` avec `VITE_CLERK_PUBLISHABLE_KEY=pk_live_...` posé AVANT `npm run build` (sinon page blanche)
- [ ] Stripe webhook configuré sur `https://synorix.tech/api/stripe/webhook` (événements `checkout.session.completed`, `customer.subscription.updated`, `customer.subscription.deleted`)
- [ ] Stripe, paiements échoués : après deux semaines de relances, l'abonnement est annulé (§ 6)
- [ ] Stripe, e-mails et factures réglés (§ 6) : paiement échoué, paiement réussi, numérotation, pied de facture ; une facture d'essai relue, adresse du client comprise
- [ ] Stripe, portail client réglé (§ 6) : changement d'offre allumé avec les trois produits, hausse facturée tout de suite au prorata, baisse et résiliation à la fin de la période
- [ ] `CLERK_JWKS_URL` pointe vers la prod (pas le dev clerk.accounts.dev)
- [ ] firewall ufw active (22, 80, 443 only)
- [ ] fail2ban actif
- [ ] Services `synorix-api`, `synorix-celery-worker`, `synorix-celery-beat` démarrent au boot (`systemctl is-enabled …`)
- [ ] Sauvegarde de nuit active (`systemctl list-timers synorix-sauvegarde.timer`) et restauration essayée une fois (VPS.md C10)
- [ ] Stockage des sauvegardes (`BACKUP_RECOVERY.md` § 7.1) : `b2 key list --long` ne montre pas `deleteFiles` pour la clé du serveur, `b2 bucket get` montre la règle des 30 jours
- [ ] `ALERTES_EMAIL` et `SMTP_*` posés, et un message d'essai reçu : `S /srv/synorix/backend/venv/bin/python -c "from services import alertes_exploitant as a; print(a.envoyer('Synorix : essai', 'Message d’essai'))"` → `True` (`S` : `BACKUP_RECOVERY.md` § 3.0). Sans eux, un compte supprimé depuis la dernière sauvegarde reviendrait sans que personne le sache si le serveur était perdu
- [ ] Health check `https://synorix.tech/api/health` → 200 et `{"status":"ok","db":"up","redis":"up","celery":"up"}` (`"celery":"starting"` au plus 15 minutes après le démarrage ; ensuite `"up"`, sinon le worker ou le beat ne tourne pas)
- [ ] Surveillance externe sur `https://synorix.tech/api/health` (alerte quand le code n'est pas 200), essayée une fois en arrêtant Redis deux minutes (§ 12.1)
- [ ] `alembic current` → `0054 (head)` (les révisions s'appellent `0001` … `0054`) ; `alembic check` → aucune différence (§3)
- [ ] Modèles d'IA : l'examen des deux versions en service joué une fois sur la vraie clé (`docs/changer-de-modele.md` § 2, `--examiner` de chacune, environ 0,50 $ en tout) : tous les points retrouvés ou presque, aucune faute
- [ ] Effacements : une simulation relue au journal (« Purge AO (SIMULATION… », « Purge de la corbeille (SIMULATION… », « Comptes sans visite (SIMULATION) ») et une sauvegarde faite, puis `SYNORIX_PURGE_AO_ACTIVE=1` (sinon la suppression annoncée « définitive » au client n'efface rien)
- [ ] Fonctions C1 à C4 éteintes (`RELECTURE_PROPOSER`, `REECRIRE_TROIS`, `FICHE_PROPOSEE`, `STYLE_ENTREPRISE` à 0 ou absentes)
- [ ] `/api/metrics` : 404 sans jeton, JSON avec `Authorization: Bearer $METRICS_TOKEN`
- [ ] Suivi des erreurs (§ 12.3) : sous-traitant ajouté à la politique de confidentialité, compte créé avec les données dans l'Union européenne, `SENTRY_DSN` posé, « Suivi des erreurs : allumé » au journal des trois services, les deux essais d'erreur volontaire vus dans le projet avec leur e-mail
- [ ] Pages légales complétées et relues par un juriste (§ 10) : `verifier_prod.sh` ne rend aucun KO `legal/`
- [ ] Marque des textes rédigés par l'IA (`ARCHITECTURE_V2.md` § 5.7) : un mémoire exporté en Word puis en PDF, déposés sur `https://synorix.tech/verifier-un-document` → « Ce document porte la marque. » deux fois
- [ ] Plan d'incident prêt (`INCIDENTS.md` § 8) : pare-feu de secours, clé Stripe limitée à l'adresse du serveur (ouvrir ensuite la page Abonnement une fois), preuves et accès croisés essayés
- [ ] DPA Anthropic signé
- [ ] Plan facturation Anthropic configuré (alerte email à 100 €/jour)
- [ ] Plan facturation Hostinger payé pour 12 mois (économie ~30 %)

---

## 15. Performance — sizing recommandé

| Phase | Clients | VPS | Coût mensuel |
|---|---|---|---|
| MVP / 1ʳᵉ année | 0-50 payants | KVM 2 (2 vCPU, 8 Go, 100 Go) — cible actuelle | tarif Hostinger en vigueur |
| Croissance | 50-200 | KVM 4 (4 vCPU, 16 Go) | ~30 € |
| Montée en charge | 200-500 | KVM 8 (8 vCPU, 32 Go) | ~60 € |
| Scale-up | 500+ | 2× KVM 8 + load balancer (HAProxy ou Cloudflare) | ~150 € |
| Au-delà | 1 000+ | Migrer Hetzner Cloud / OVH Public Cloud avec auto-scale | ~variable |

Le bottleneck principal sera **Anthropic API quota / coûts**, pas les ressources serveur.
