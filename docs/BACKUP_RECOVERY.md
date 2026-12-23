# Backup & recovery — Synorix

**Dernière mise à jour :** 2026-12-23 (§ 7 : une sauvegarde qu'un intrus ne peut pas effacer ; § 2 : durées, alerte du matin)
**Données lues, volées ou perdues :** `INCIDENTS.md` d'abord (preuves, CNIL sous 72 h, clients), cette page ensuite.
**Cible RPO (Recovery Point Objective) :** ≤ 24 h (perte max d'1 jour de données)
**Cible RTO (Recovery Time Objective) :** ≤ 1 h (temps max pour rétablir le service)

---

## 1. Données à sauvegarder

| Source | Volume | Sensibilité | Périodicité | Cible |
|---|---|---|---|---|
| PostgreSQL `synorix` | 100 Mo - 5 Go | RGPD haute | Quotidien (03:00) | Local + restic chiffré hors du VPS |
| `/srv/synorix/backend/uploads/` | 5 Go - 200 Go | RGPD haute | Quotidien (03:00, même passage) | restic chiffré hors du VPS (dédupliqué) |
| `…/uploads/_journal/effacements.jsonl` (journal des effacements, § 3.3) | <1 Mo | Identifiants et dates seulement | Avec `uploads/` | Avec `uploads/` ; les gestes sur un compte partent aussi à `ALERTES_EMAIL` |
| Journaux du serveur (`/var/log/journal`, six mois), de nginx (`/var/log/nginx`, 14 jours) et de PostgreSQL (`/var/log/postgresql`, 10 semaines) | 0,1 - 4 Go | Adresses IP, identifiants | Quotidien (03:00, même passage) | restic chiffré hors du VPS, instantané à part |
| `/etc/synorix/synorix.env`, mot de passe de restic | <1 Ko | Critique secrets | Manuel | gestionnaire de mots de passe de Mohamed (jamais le dépôt) |
| Configuration nginx + systemd | <1 Mo | Faible | Hebdo | Git privé |

---

## 2. Sauvegarde quotidienne

Script : `deploy/sauvegarde/synorix-sauvegarde.sh` → `/usr/local/sbin/synorix-sauvegarde` ; lancé par
`deploy/systemd/synorix-sauvegarde.timer` (03:00, rattrapé au démarrage). Il fait :
1. `pg_dump -Fc` de la base, relu par `pg_restore --list` avant de remplacer le précédent
   (`/var/backups/synorix/synorix.dump`, root, 0700) ;
2. `restic backup` des journaux (étiquette `synorix-journaux`), puis du dump et de `uploads/` (étiquette `synorix`),
   vers le dépôt distant (chiffrés avant l'envoi, dédupliqués) ;
3. `restic forget --keep-daily 7 --keep-weekly 4 --keep-monthly 5 --prune --max-unused 0`, par étiquette, puis
   `restic check` (échantillon de 1/20 des données le dimanche) ;
4. un témoin par copie dans `/var/lib/synorix-sauvegarde`, et une ligne dans le journal :
   `journalctl -t synorix-sauvegarde`.

**Si elle n'est pas allée au bout, un e-mail part à `ALERTES_EMAIL`** à 6 h 30 UTC, chaque matin tant que ça dure
(`services/sauvegardes.py`, qui relit les témoins) : échec, minuteur arrêté, journaux non copiés, ou d'anciennes
sauvegardes effacées par quelqu'un (§ 7.2).

**Durées.** Le serveur efface une sauvegarde au bout de 124 jours au plus, l'hébergeur garde encore 31 jours ce qui a été
effacé (§ 7.1). Ce qu'un client efface a donc quitté les sauvegardes 155 jours au plus après la dernière qui le portait
(6 mois annoncés), et une ligne de journal, qui a déjà vécu six mois sur le serveur, disparaît au bout de 337 jours au
plus (12 mois annoncés).

Les journaux ne peuvent pas faire échouer la sauvegarde des données : un problème sur leur copie est dit à la fin, code
1, une fois le reste fait. Les relire, sur n'importe quelle machine :

```bash
set -a; . /etc/synorix/sauvegarde.env; set +a
restic snapshots --tag synorix-journaux                        # choisir la nuit : une ligne effacée ici y est encore
restic restore latest --tag synorix-journaux --target /root/journaux
journalctl --directory /root/journaux/var/log/journal -u synorix-api -o short-iso | tail    # puis DEPLOYMENT.md § 12.2
```

Copié pendant qu'il s'écrit, le dernier fichier du journal se relit en entier ; seul `journalctl --verify` le dit
abîmé (essayé le 23/12/2026 avec le vrai service, 272 600 lignes relues, aucune ne manque).

Réglages : `/etc/synorix/sauvegarde.env` (root 0600) — `RESTIC_REPOSITORY`, `RESTIC_PASSWORD_FILE`,
`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` (clé d'application B2 qui ne sait pas effacer une version : § 7.1).
Essayé en local le 27/10/2026 (restic 0.16.4, Postgres 16) : deux passages, restauration du dump et d'une
pièce, base restaurée relue.

---

## 3. Procédure de restauration complète

**Quand :** serveur perdu (nouveau VPS préparé en suivant `DEPLOYMENT.md` § 1 à 9, avec le **même** `synorix.env`
qu'avant et les deux fichiers de restic, § 1), ou serveur debout dont la base est à refaire (table détruite, base
abîmée).

**L'ordre compte : arrêter, restaurer, rejouer les effacements, et seulement ensuite rouvrir.** Une sauvegarde fait
revenir ce que des clients ont fait effacer depuis. Rouvert trop tôt, le service rendrait son ancien compte à une
personne qui l'avait supprimé, et ses tâches quotidiennes lui écriraient. Pendant l'arrêt, les écrans affichent
« Synorix est momentanément indisponible » (nginx répond 503 à la place de l'API).

### 3.0 Arrêter

```bash
sudo -i                                   # toute la suite se fait en root, dans ce terminal
cd /                                      # l'utilisateur postgres ne lit pas /root
# Le minuteur aussi : la sauvegarde de 3 h prendrait une base à moitié refaite, et deviendrait « latest »
systemctl stop synorix-sauvegarde.timer synorix-celery-beat synorix-celery-worker synorix-api
# Une commande lancée comme le fait le service : son utilisateur, ses variables, son dossier
V=/srv/synorix/backend/venv/bin
S() { systemd-run --wait --pipe --quiet -p User=synorix -p EnvironmentFile=/etc/synorix/synorix.env \
      -p WorkingDirectory=/srv/synorix/backend "$@"; }
# Serveur debout : son journal des effacements (§ 3.3) est plus récent que celui de la sauvegarde, le mettre de côté
install -d -g synorix -m 750 /var/tmp/effacements
install -g synorix -m 640 /srv/synorix/backend/uploads/_journal/effacements.jsonl /var/tmp/effacements/avant.jsonl
```

Serveur **compromis** : ne pas reprendre son journal (une ligne ajoutée ferait supprimer le compte d'un client), et
choisir un instantané d'avant l'intrusion. Les messages reçus depuis peuvent être faux eux aussi : avant `--appliquer`
(§ 3.3), vérifier avec son client chaque compte à supprimer.

### 3.1 Restaurer la DB

```bash
set -a; . /etc/synorix/sauvegarde.env; set +a      # restic y lit son dépôt et ses clés
restic snapshots --tag synorix            # choisir l'instantané (latest par défaut)
restic restore latest --tag synorix --target /root/restauration --include /var/backups/synorix/synorix.dump
pg_restore --list /root/restauration/var/backups/synorix/synorix.dump | grep -c "TABLE DATA"
# Base vierge (le rôle synorix existe déjà, DEPLOYMENT.md §3), extension vector d'abord
sudo -u postgres dropdb --if-exists synorix
sudo -u postgres createdb -O synorix synorix
sudo -u postgres psql -d synorix -c "CREATE EXTENSION IF NOT EXISTS vector"
# --no-comments : le dump porte le commentaire de l'extension vector, qui appartient à postgres ; sans cette option,
# pg_restore finit sur « must be owner of extension vector » et un code d'erreur, alors que tout est restauré.
# « < » : root ouvre le dump, que postgres ne pourrait pas lire dans /root (« Permission denied »).
sudo -u postgres pg_restore -d synorix --no-owner --role=synorix --no-comments < /root/restauration/var/backups/synorix/synorix.dump
sudo -u postgres psql synorix -c 'SELECT count(*) FROM organizations;'
# Dump pris avant la dernière mise à jour du code : ses tables ont du retard, l'API refuserait de démarrer
S $V/alembic -c alembic.ini upgrade head  # ne fait rien si la base est déjà à jour
```

### 3.2 Restaurer les uploads

À sauter si `uploads/` est intact (seule la base était à refaire).

```bash
restic restore latest --tag synorix --target /root/restauration --include /srv/synorix/backend/uploads
rsync -a /root/restauration/srv/synorix/backend/uploads/ /srv/synorix/backend/uploads/
chown -R synorix:synorix /srv/synorix/backend/uploads
```

### 3.3 Rejouer les effacements, avant de rouvrir

Chaque effacement demandé par un client laisse une ligne dans `uploads/_journal/effacements.jsonl` : compte supprimé,
suppression programmée ou annulée ; AO, document, référence ou qualification mis à la corbeille ou ressorti ; personne
retirée de l'équipe. `scripts/rejouer_effacements.py` compare ce journal à la base restaurée et refait ce qui manque.
Les gestes sur un **compte** partent aussi à `ALERTES_EMAIL` (« Synorix : effacement à garder pour une restauration ») :
serveur perdu, ces messages sont la seule trace de ce qui a été fait depuis la sauvegarde.

```bash
# 1. Les messages reçus depuis la date de l'instantané : les coller tels quels, tous, dans ce fichier
nano /var/tmp/effacements/recus.txt
# 2. Compléter le journal, et lire ce qui serait refait : la base ne change pas (un fichier n'existe pas : ôter son option)
S $V/python scripts/rejouer_effacements.py --ajouter /var/tmp/effacements/avant.jsonl --ajouter /var/tmp/effacements/recus.txt
# 3. Le refaire
S $V/python scripts/rejouer_effacements.py --appliquer
# 4. Vérifier : « 0 à refaire », rien à regarder, code 0
S $V/python scripts/rejouer_effacements.py; echo "code $?"
```

La sortie ne porte que des identifiants. La commande se relance sans risque : ce qui est fait n'est pas refait. Elle
refuse de tourner en root, qui laisserait un journal que l'API ne pourrait plus écrire.

**Ce que la commande laisse** (code 2) :
- « utilisé depuis sa suppression » : le service avait déjà rouvert, et la personne, réinscrite avec la même adresse, a
  retrouvé son ancien compte. Lui écrire (`SELECT email FROM users WHERE organization_id = '…'`). Elle le garde :
  relancer avec `--garder <identifiant du compte>`. Elle n'en veut pas : elle le supprime depuis Paramètres.
- « créé après sa suppression », « sans échéance lisible », « pas dans l'organisation du journal » : ligne fausse, à
  corriger ou à retirer du journal (`nano`, en root, garde le propriétaire du fichier).
- lignes illisibles, ou coupées par la messagerie : les recopier entières depuis le message d'origine.
- « ERREURS » : le reste est fait. Relancer ; si l'erreur revient, son type est au journal du serveur.

**Ce qui n'est pas rejoué :**
- serveur perdu : la corbeille et l'équipe reviennent à leur état de la sauvegarde (24 h au plus) ; seuls les gestes sur
  les comptes sont connus, par e-mail ;
- une pièce retirée d'un AO, un logo, un style d'écriture effacé : le client les retire de nouveau.

Rejeu oublié : chaque jour, la tâche des suppressions compare la base au journal, et écrit à `ALERTES_EMAIL` tant qu'ils
se contredisent.

### 3.4 Rouvrir, et vérifier

```bash
systemctl start synorix-api synorix-celery-worker synorix-celery-beat synorix-sauvegarde.timer
curl -fsS https://synorix.tech/api/health | jq .
METRICS_TOKEN=$(grep '^METRICS_TOKEN=' /etc/synorix/synorix.env | cut -d= -f2-)
curl -fsS https://synorix.tech/api/metrics -H "Authorization: Bearer $METRICS_TOKEN" | jq '.orgs_total, .projects_total'
rm -rf /root/restauration /var/tmp/effacements      # la base entière y est en clair
```

**Les abonnements.** Stripe n'a rien perdu, mais la base a oublié les paiements, changements d'offre et résiliations
reçus depuis la sauvegarde. Stripe renvoie seul, pendant trois jours, les événements que l'API n'a pas pu recevoir
pendant la panne. Ceux qu'elle avait reçus avant sont à renvoyer à la main, dans le tableau de bord Stripe : le point
d'arrivée du webhook, puis « Resend » sur chaque `checkout.session.completed` d'abord, chaque
`customer.subscription.updated` et `customer.subscription.deleted` ensuite. Possible jusqu'à 15 jours après
l'événement, 30 jours par `stripe events resend` (documentation de Stripe lue le 23/12/2026). Renvoyer un événement déjà
traité ne change rien : l'API relit l'abonnement chez Stripe.

**Les clients inscrits depuis la sauvegarde** ne sont plus dans la base : à leur prochaine connexion, ils trouvent un
compte vide. À un client qui avait payé, rendre son offre : relier ce compte neuf à sa fiche Stripe par la commande
ci-dessous, puis renvoyer le dernier `customer.subscription.updated` de cette fiche (Stripe en envoie un au début de
chaque abonnement).

```bash
sudo -u postgres psql synorix -c "UPDATE organizations SET stripe_customer_id = 'cus_…' WHERE id = (SELECT organization_id FROM users WHERE email = '…');"
```

---

## 4. Restauration partielle (1 client demande l'export complet de ses données)

Cas RGPD typique. Donnée demandée : projets + documents + mémoires d'un seul `organization_id`.

```bash
# 1. SQL — extraire les enregistrements
ORG_ID=org-XXXX
sudo -u postgres psql synorix <<EOF
\copy (SELECT * FROM organizations WHERE id='$ORG_ID') TO '/tmp/$ORG_ID-org.csv' CSV HEADER;
\copy (SELECT * FROM users WHERE organization_id='$ORG_ID') TO '/tmp/$ORG_ID-users.csv' CSV HEADER;
\copy (SELECT * FROM projects WHERE organization_id='$ORG_ID') TO '/tmp/$ORG_ID-projects.csv' CSV HEADER;
\copy (SELECT * FROM documents WHERE organization_id='$ORG_ID') TO '/tmp/$ORG_ID-documents.csv' CSV HEADER;
\copy (SELECT * FROM "references" WHERE organization_id='$ORG_ID') TO '/tmp/$ORG_ID-refs.csv' CSV HEADER;
\copy (SELECT * FROM memoire_techniques WHERE project_id IN (SELECT id FROM projects WHERE organization_id='$ORG_ID')) TO '/tmp/$ORG_ID-memoires.csv' CSV HEADER;
EOF

# 2. Files
mkdir -p /tmp/export-$ORG_ID/files
cp -a /srv/synorix/backend/uploads/organizations/$ORG_ID /tmp/export-$ORG_ID/files/vault
for pid in $(sudo -u postgres psql synorix -At -c "SELECT id FROM projects WHERE organization_id='$ORG_ID'"); do
    cp -a /srv/synorix/backend/uploads/projects/$pid /tmp/export-$ORG_ID/files/project-$pid 2>/dev/null || true
done

# 3. Bundle
tar -czf /tmp/export-$ORG_ID.tar.gz -C /tmp export-$ORG_ID
mv /tmp/$ORG_ID-*.csv /tmp/export-$ORG_ID/   # … or include first then tar
sha256sum /tmp/export-$ORG_ID.tar.gz
# Send via signed S3 link, valid 24h.
aws s3 cp /tmp/export-$ORG_ID.tar.gz s3://synorix-private-exports/$ORG_ID/ \
    --acl bucket-owner-full-control
aws s3 presign s3://synorix-private-exports/$ORG_ID/export-$ORG_ID.tar.gz --expires-in 86400
```

---

## 5. Restauration ciblée (un seul projet supprimé par erreur)

Avec le soft-delete ajouté en Phase 2.2, c'est instantané :

```bash
# Via API (si l'utilisateur peut encore se loguer)
curl -X POST https://synorix.tech/api/projects/PROJECT_ID/restore \
    -H "Authorization: Bearer $TOKEN"

# Via SQL (sur le serveur, en root ; `S` et `V` : § 3.0). La requête rend la ligne à ajouter au journal des
# effacements : sans elle, le journal dirait encore « à la corbeille », et l'alerte quotidienne partirait (§ 3.3).
install -d -g synorix -m 750 /var/tmp/effacements
sudo -u postgres psql synorix -qAt > /var/tmp/effacements/ligne.txt <<'SQL'
UPDATE projects SET deleted_at = NULL WHERE id = 'PROJECT_ID'
RETURNING json_build_object('v', 1, 'quand', to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'),
                            'evenement', 'objet.restaure', 'organisation', organization_id, 'type', 'projet', 'objet', id);
SQL
S $V/python scripts/rejouer_effacements.py --ajouter /var/tmp/effacements/ligne.txt     # 1 ligne ajoutée, 0 à refaire
rm -rf /var/tmp/effacements
```

Pour un projet purgé du soft-delete (delta > 30 j, P1) : restaurer depuis le dump quotidien correspondant.

---

## 6. Tester la restauration — exercice trimestriel

> "Un backup non testé est un backup en panne." Programmer un exercice tous les 3 mois.

### Procédure de test

```bash
# 1. Provisionner un VPS staging Hostinger (KVM 2 suffit)
ssh root@staging.synorix.tech

# 2. Suivre DEPLOYMENT.md §1-7 (jusqu'à env vars), avec des clés de TEST (Clerk, Stripe) et sans SMTP : avec les
#    vraies, les tâches quotidiennes de ce serveur écriraient aux clients et supprimeraient de vrais utilisateurs Clerk
# 3. Lancer la restauration §3 ci-dessus, rejeu des effacements compris (§3.3)
# 4. Vérifier :
#    - login d'un user test
#    - récupération d'un mémoire historique
#    - téléchargement d'un fichier vault
#    - export ZIP d'un projet ancien

# 5. Documenter le délai effectif :
echo "Restauration complète exercice $(date) : Xh Y min"
echo "Décisions à acter : ..."
```

---

## 7. Une sauvegarde qu'un intrus ne peut pas effacer

Qui prend le serveur prend aussi la clé du stockage et le mot de passe de restic. Avec une clé qui a tous les droits, il
efface les sauvegardes avec le reste. Avec celle-ci, il ne peut que cacher un fichier ou écrire par-dessus : Backblaze
garde la version d'avant pendant 30 jours. Les deux cas ont été joués le 23/12/2026 avec le vrai script, sur un stockage
S3 local avec versions : plus rien dans le premier ; dans le second, tout retrouvé, base et pièces identiques.

### 7.1 Mettre en place (une fois)

Depuis son propre ordinateur, **jamais depuis le serveur** : la clé principale du compte sait tout effacer. Compte
Backblaze créé en région **EU Central** (Amsterdam ; elle ne se change plus après l'inscription), double authentification
allumée. Le nom du compartiment est unique chez Backblaze : en prendre un autre s'il est pris.

```bash
pipx install b2
b2 account authorize                            # demande la clé principale
b2 bucket create --lifecycle-rule '{"fileNamePrefix": "", "daysFromUploadingToHiding": null, "daysFromHidingToDeleting": 30}' synorix-sauvegardes allPrivate
b2 key create --bucket synorix-sauvegardes serveur-synorix listBuckets,listAllBucketNames,readBuckets,listFiles,readFiles,writeFiles
b2 key list --long                              # serveur-synorix : pas de deleteFiles
b2 bucket get synorix-sauvegardes               # lifecycleRules : 30 jours ; endpoint S3 : voir la page du compartiment
b2 account clear
```

La clé se crée par la commande : la page web ne propose que « Read and Write », « Read Only » et « Write Only ». Sans la
règle des 30 jours, Backblaze garde pour toujours ce qui a été effacé, contre les 6 mois annoncés aux clients.

Sur le serveur, dans `/etc/synorix/sauvegarde.env` : `RESTIC_REPOSITORY=s3:https://s3.<région>.backblazeb2.com/synorix-sauvegardes`,
et les deux valeurs rendues par `b2 key create` dans `AWS_ACCESS_KEY_ID` et `AWS_SECRET_ACCESS_KEY`. Puis `restic init`,
une première sauvegarde (`systemctl start synorix-sauvegarde`), et `restic list locks` : rien ne s'affiche, la clé sait
donc effacer par le nom, ce dont restic a besoin.

### 7.2 Retrouver les sauvegardes après une attaque

Signes : l'e-mail du matin, « d'anciennes ont été effacées » au journal, ou un serveur qu'on sait touché. D'abord,
`INCIDENTS.md` § 2.1. **Compter 30 jours à partir de l'effacement**, pas de la découverte. Ne rien relancer sur le
serveur : tout se fait depuis une autre machine (le nouveau VPS), avec une clé neuve qui ne sait que lire.

```bash
# Sur son ordinateur : retirer sa clé à l'intrus, en créer une pour lire (une semaine)
b2 key list
b2 key delete <identifiant de serveur-synorix>
b2 key create --bucket synorix-sauvegardes --duration 604800 relecture listBuckets,listAllBucketNames,readBuckets,listFiles,readFiles
```

```bash
# Sur l'autre machine, en root : le dépôt tel qu'il était à une heure d'AVANT l'intrusion, loin de 3 h (UTC)
apt install rclone restic
export RCLONE_S3_PROVIDER=Other RCLONE_S3_ENDPOINT=https://s3.<région>.backblazeb2.com
export RCLONE_S3_ACCESS_KEY_ID=<identifiant de relecture> RCLONE_S3_SECRET_ACCESS_KEY=<sa clé>
rclone copy --s3-version-at 2026-12-20T12:00:00Z :s3:synorix-sauvegardes /root/depot
export RESTIC_REPOSITORY=/root/depot RESTIC_PASSWORD_FILE=/etc/synorix/restic-mdp
restic snapshots                                # les nuits d'avant l'attaque
restic check --read-data                        # « no errors were found »
```

Ensuite § 3, avec ce dépôt. Pour repartir : nouveau compartiment, nouvelle clé, **nouveau mot de passe de restic**
(l'intrus connaît l'ancien), et garder l'ancien compartiment le temps de l'enquête.

### 7.3 Ce que ça ne protège pas

- **La lecture.** Avec la clé et le mot de passe, l'intrus peut lire toutes les sauvegardes, donc aussi ce que des
  clients ont effacé depuis cinq mois : le compter dans ce qui a fui.
- **Le temps.** Passé 30 jours, ce qu'il a caché est perdu.
- **Un intrus patient.** L'e-mail du matin part du serveur : il peut l'arrêter. D'où la relecture de la liste des
  sauvegardes une fois par mois, avec l'essai de restauration (`DEPLOYMENT.md` § 11).

---

## 8. Plan de continuité

| Scénario | Détection | Action | Time to recover |
|---|---|---|---|
| `synorix-api` crashed | surveillance externe de `/api/health` (à brancher : `DEPLOYMENT.md` § 12.1) | Auto-restart par systemd | < 10 s |
| Postgres tué faute de mémoire | même surveillance (`"db":"down"`), puis `journalctl -k -g "out of memory"` | Il relance seul ses processus ; sinon `systemctl restart postgresql@16-main`. Si ça revient, VPS supérieur | < 1 h |
| Disque saturé (uploads) | alerte disque du serveur (cron `deploy/cron/synorix-disque`) (ou `/api/health` avec le jeton ops : `disk_free_gb` < 5) ; les dépôts sont refusés sous 15 % de libre | VPS au disque plus grand (`DEPLOYMENT.md` § 15) | < 4 h |
| VPS Hostinger down | surveillance externe de `/api/health` (à brancher : `DEPLOYMENT.md` § 12.1) | Restaurer sur OVH/Hetzner via §3 | < 4 h |
| Serveur pris par un intrus | E-mail de la sauvegarde ou du suivi des erreurs, journaux (`DEPLOYMENT.md` § 12.2) | `INCIDENTS.md` § 2.1, puis nouveau VPS, sauvegardes d'avant l'intrusion (§7.2), §3, tous les secrets changés | < 8 h |
| Erreur humaine massive (DROP TABLE) | E-mail du suivi des erreurs (500 sur toute une page), ou un client | Restaurer la DB depuis le dump du jour (§3, sans §3.2), rejouer les effacements | < 1 h |

Une coupure ou une perte qui dure est aussi une violation de données : `INCIDENTS.md` § 5.

---

## 9. Contacts

| Rôle | Personne | Contact |
|---|---|---|
| Tech lead | Mohamed | contact@synorix.tech (boîte à créer : aucun MX au 27/10/2026) |
| Hébergeur | Hostinger | https://www.hostinger.fr/contact |
| Anthropic API | support | support@anthropic.com |
| Stripe | support | https://support.stripe.com |
| RGPD / DPO | À nommer | TBD ; CNIL et plainte : `INCIDENTS.md` § 5 |
