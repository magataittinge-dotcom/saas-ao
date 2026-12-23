# Plan d'incident — Synorix

**Dernière mise à jour :** 2026-12-23. **À garder aussi hors du serveur et hors de GitHub**, avec ce que ce dépôt public
ne doit pas porter : noms, téléphones, numéros de contrat, registre des violations (§ 5.5).

**Incident :** quelqu'un a lu, changé ou effacé des données sans y avoir droit, ou le service est coupé assez longtemps
pour gêner les clients. Une seule personne peut suivre ce plan ; à deux, l'une agit, l'autre tient le journal de bord et
parle aux clients.

**D'où vient l'alerte :** surveillance externe (`DEPLOYMENT.md` § 12.1), e-mail du suivi des erreurs ou de la sauvegarde
(`ALERTES_EMAIL`), clé utilisée d'ailleurs que du serveur (Stripe, § 8), VPS arrêté par Hostinger, message de GitHub, ou
un client.

## 1. La première heure

1. **Noter l'heure à laquelle c'est devenu certain.** Deux délais de 72 heures en partent : la CNIL (§ 5.2) et la plainte
   que demande un assureur (§ 5.4). Ensuite, chaque constat et chaque geste, avec son heure.
2. **Contenir** (§ 2), même sans avoir compris.
3. **Garder les preuves** (§ 3), avant toute réparation.
4. **Savoir qui est touché** (§ 4).
5. **Décider et prévenir** (§ 5), sans attendre de tout savoir : une déclaration se complète ensuite.
6. **Repartir** (§ 6).

Ne pas redémarrer ni réinstaller un serveur pris avant d'avoir copié son disque. Ne pas payer de rançon. Ne pas écrire
« vos données n'ont rien » avant le § 4.

Toutes les commandes du serveur se lancent dans ce terminal :

```bash
sudo -i
cd /
V=/srv/synorix/backend/venv/bin
S() { systemd-run --wait --pipe --quiet -p User=synorix -p EnvironmentFile=/etc/synorix/synorix.env \
      -p WorkingDirectory=/srv/synorix/backend "$@"; }
```

## 2. Contenir

| Ce qui arrive | Tout de suite | Ensuite, et toujours le § 5 |
|---|---|---|
| Quelqu'un est entré sur le serveur : programme ou compte inconnu, fichier changé, sauvegardes effacées, VPS arrêté par Hostinger | § 2.1 | § 3, puis un serveur neuf (§ 6) |
| Une entreprise voit les données d'une autre | `systemctl stop synorix-api` : les écrans disent « momentanément indisponible » | § 4.1. Ne rouvrir qu'avec la correction et son test, ou la version d'avant (`DEPLOYMENT.md` § 13) |
| Le compte d'un client sert à quelqu'un d'autre | Clerk, Users, la personne : « Revoke all devices » (Devices), puis « Set password as compromised » (Password) | Lui téléphoner, sa messagerie est peut-être prise. Connexion par Google : c'est son compte Google qu'il doit reprendre. § 4.2 |
| Une clé a été publiée (dépôt, message, capture d'écran) | La remplacer (§ 7), avant de l'effacer du texte : l'historique git la garde | Lire ce qu'elle a servi à faire, chez le fournisseur. Clé de Clerk : § 2.2 |
| Des données sont perdues ou abîmées | `BACKUP_RECOVERY.md` § 3 | Dire aux clients ce qui n'est pas revenu |
| Le service est coupé | `BACKUP_RECOVERY.md` § 8 | Compter les AO dont la date limite tombait pendant la coupure |
| Un prestataire annonce un incident (Hostinger, Clerk, Stripe, Anthropic, Backblaze) | Lire quelles données sont en cause, remplacer sa clé (§ 7) | C'est à Synorix de prévenir ses clients |

### 2.1 Quelqu'un est sur le serveur

1. **Fermer l'entrée.** hPanel, VPS, Security, Firewall : allumer le pare-feu « incident » préparé au § 8 (rien n'entre,
   sauf SSH depuis sa propre adresse). Effet en deux minutes. Une connexion déjà ouverte le reste : enchaîner.
2. **Prendre ce que l'arrêt effacera** : § 3.1, une minute.
3. **Sortir le serveur de ses mains.** hPanel, VPS, Settings, « Emergency mode » : la machine redémarre sur un système de
   secours pendant 24 heures au plus. Le sien ne tourne plus, son disque est intact. VPS déjà arrêté par Hostinger : ne
   pas le rallumer, commencer ici, ou passer par leur assistance.
4. **Retirer les clés**, depuis son ordinateur : § 7, du haut en bas. Les tenir toutes pour volées.
5. **Copier le disque** : § 3.2.
6. Ne plus jamais démarrer ce système : serveur neuf, § 6.

### 2.2 La clé de Clerk a été volée

Elle permet d'entrer sous le nom de n'importe quel client, et une session ouverte survit au remplacement de la clé.
Une fois la clé remplacée (§ 7) :

```bash
S $V/python scripts/deconnecter.py                 # combien de comptes et de sessions
S $V/python scripts/deconnecter.py --appliquer     # tout fermer : chacun se reconnecte
```

Elle permet aussi de fabriquer des liens de connexion valables 30 jours, que rien ne liste : écrire à support@clerk.com
pour les faire annuler, et relancer la commande chaque semaine pendant un mois.

## 3. Garder les preuves

### 3.1 Avant d'arrêter ou de redémarrer

```bash
P=/home/deploy/preuves-$(date -u +%Y%m%dT%H%MZ); install -d -m 700 "$P"
ps auxwwf > "$P/processus.txt"
ss -tunap > "$P/connexions.txt"
{ w; last -Fiw; lastb -Fiw; } > "$P/entrees.txt" 2>&1
ls -l /proc/[0-9]*/exe > "$P/programmes.txt" 2>&1
# Un programme effacé du disque après son lancement ne se retrouve plus qu'ici
for p in /proc/[0-9]*; do readlink "$p/exe" | grep -q ' (deleted)$' && cp "$p/exe" "$P/programme-${p#/proc/}"; done
ls -laR /tmp /var/tmp /dev/shm > "$P/temporaires.txt" 2>&1; cp -a /dev/shm "$P/"
journalctl --since "-1 day" -o short-iso > "$P/journal.txt"
tar -C "${P%/*}" -czf "$P.tgz" "${P##*/}"; chmod 600 "$P.tgz"; chown deploy "$P.tgz"; sha256sum "$P.tgz"
```

Puis, depuis son ordinateur, `scp 'deploy@synorix.tech:preuves-*.tgz' .`. Recopier l'empreinte affichée dans le journal
de bord : elle prouve que rien n'a changé depuis.

### 3.2 Le disque entier

Mode d'urgence allumé, depuis son ordinateur, avec le mot de passe que donne hPanel. L'ancien disque est d'ordinaire
sous `/mnt/sda1` ; `lsblk` le dit. Les pièces des clients n'y sont pas prises, la sauvegarde les a.

```bash
# Le système de secours a sa propre empreinte SSH : un fichier à part, sinon la connexion est refusée
ssh -o UserKnownHostsFile=secours root@ADRESSE_IP \
  "tar -C /mnt/sda1 -cz --exclude=./srv/synorix/backend/{uploads,venv,cache} ." > serveur-pris.tgz
sha256sum serveur-pris.tgz                         # macOS : shasum -a 256
```

Cette copie porte les secrets et la base des clients : disque chiffré, et effacée une fois l'enquête close. Ne rien
lancer de ce qu'elle contient, `git` compris (la configuration d'un dépôt peut lancer un programme).

### 3.3 Ce qui est déjà à l'abri

Les journaux des nuits passées, dans la sauvegarde (`BACKUP_RECOVERY.md` § 2). Les appels faits avec une clé Stripe
supprimée, dans son menu « View request logs ».

## 4. Savoir qui est touché

Serveur pris : ces commandes se lancent sur le serveur neuf, base restaurée (§ 6). Son journal se lit dans la copie du
disque : `journalctl --directory <copie>/var/log/journal`, à la place de `journalctl`.

### 4.1 Une entreprise a-t-elle ouvert les données d'une autre ?

```bash
journalctl -u synorix-api --since 2026-12-20 -o short-iso | S $V/python scripts/acces_croises.py
```

Cet outil demande à la base à qui appartient chaque objet ouvert. « Entreprises touchées par un accès croisé : 0 » :
personne. Sinon, l'entreprise touchée, ce qui a été ouvert, combien de fois, quand et par quel compte. Il ne voit ni une
liste qui mélangerait deux entreprises, ni un objet désigné dans le corps d'une requête : si le défaut est là, chercher
au journal les appels à la route en cause.

### 4.2 Un compte, une adresse, un fichier

Entreprises atteintes depuis une adresse IP, adresses qui se sont servies d'un compte, fichiers ouverts :
`DEPLOYMENT.md` § 12.2. Une ligne `GET /api/files/export` : toutes les données de l'entreprise sont parties d'un coup
(« Exporter mes données », réservé à l'administrateur). Le journal désigne un fichier par son identifiant ; son nom est
en base :

```bash
sudo -u postgres psql synorix -v fichier=IDENTIFIANT <<'SQL'
SELECT p.organization_id AS entreprise, d.file_name AS fichier
  FROM project_documents d JOIN projects p ON p.id = d.project_id WHERE d.file_url LIKE '%/' || :'fichier' || '%'
UNION ALL SELECT organization_id, file_name FROM documents WHERE file_url LIKE '%/' || :'fichier' || '%';
SQL
```

### 4.3 Combien de personnes, et à qui écrire

Serveur pris : toutes les entreprises (ôter la ligne `WHERE`), et ce que des clients ont effacé depuis cinq mois, que
l'intrus a pu lire dans les sauvegardes (`BACKUP_RECOVERY.md` § 7.3).

```bash
sudo -u postgres psql synorix <<'SQL'
SELECT o.id, o.name AS entreprise,
       (SELECT count(*) FROM users WHERE organization_id = o.id) AS comptes,
       (SELECT count(*) FROM team_members WHERE organization_id = o.id) AS equipe,
       (SELECT count(*) FROM documents WHERE organization_id = o.id) AS coffre,
       (SELECT count(*) FROM projects WHERE organization_id = o.id) AS ao,
       (SELECT string_agg(email, ', ') FROM users WHERE organization_id = o.id) AS adresses
  FROM organizations o
 WHERE o.id IN ('IDENTIFIANT', 'IDENTIFIANT')
 ORDER BY o.name;
SQL
```

| Où | Ce que Synorix garde |
|---|---|
| Comptes | Nom, adresse e-mail, téléphone. Aucun mot de passe (Clerk), aucun numéro de carte (Stripe) |
| Mon entreprise | Identité, contacts ; équipe : noms, postes, expérience, CV ; références de chantiers, dont des clients particuliers et leur adresse |
| Coffre-fort | Kbis, attestations sociales et fiscales, assurances, RIB, CACES et autres habilitations nominatives |
| AO | Pièces du marché, prix remis (DPGF), mémoire technique : le secret des affaires, plus que la vie privée |
| Journaux | Adresses IP et identifiants |

## 5. Décider et prévenir

### 5.1 Deux rôles

| Données | Synorix est | Qui prévient |
|---|---|---|
| Comptes, facturation, journaux | responsable de traitement | Synorix prévient la CNIL, puis les personnes, selon le risque |
| Tout ce que les clients déposent ou écrivent | sous-traitant | Synorix prévient **chaque client touché, le plus vite possible et au plus tard 48 heures après l'avoir constatée** (accord de traitement des données, article 7), sans juger lui-même du risque. Le client prévient la CNIL et les personnes ; ses 72 heures partent, en principe, du message de Synorix |

Une même intrusion est souvent les deux à la fois.

### 5.2 La CNIL

| Constat | Registre (§ 5.5) | CNIL, 72 heures | Personnes |
|---|---|---|---|
| Rien n'a été lu (clé publiée puis changée, aucun usage au relevé) ; coupure courte | oui | non | non |
| Un tiers a pu lire des noms, des adresses, des attestations, des CV | oui | oui | si le risque pour elles est élevé |
| RIB, serveur pris, données publiées, perdues ou revendues | oui | oui | oui, dans les meilleurs délais |

Dans le doute, déclarer. En ligne : https://notifications.cnil.fr/notifications/ (questions : violations@cnil.fr). La
première déclaration peut se compléter ensuite. Passé 72 heures, déclarer quand même et dire pourquoi. Elle demande : la
nature de la violation, sa date, les catégories et le nombre approximatif de personnes et d'enregistrements (§ 4.3), les
conséquences probables, les mesures prises.

Pour un client, déclarer en son nom seulement s'il l'a demandé par écrit.

### 5.3 Le message aux clients

Un message par entreprise, ou les adresses en copie cachée. Rien d'autre dedans. Depuis une messagerie qui ne dépend pas
du serveur. Par téléphone d'abord si la messagerie du client est en cause. Clerk ou Stripe est en cause : ôter la phrase
sur les mots de passe et les cartes.

> **Objet : Synorix, un incident a touché vos données**
>
> Bonjour,
>
> Le [date] à [heure], nous avons constaté que [ce qui s’est passé, en une phrase].
>
> **Chez vous, sont concernés :** [pièces, personnes, période]. Vos mots de passe et vos numéros de carte ne le sont pas :
> Synorix ne les garde pas.
>
> **Ce qui peut arriver :** [par exemple : un faux message qui cite vos chantiers et demande un virement].
>
> **Ce que nous avons fait :** [accès coupé à … h, clés changées, CNIL prévenue le …].
>
> **Ce que nous vous conseillons :** [prévenir votre banque si votre RIB était au coffre-fort ; vérifier par téléphone
> toute demande de virement ou de changement de RIB ; prévenir les salariés nommés].
>
> Vous êtes responsable des données de vos salariés et de vos clients que vous nous confiez : selon le risque, la CNIL
> doit être prévenue sous 72 heures à compter de ce message (notifications.cnil.fr). Ce qu’elle demande : [nature, dates,
> nombre de personnes et de fichiers, mesures prises]. Nous pouvons la prévenir en votre nom si vous nous le demandez par
> écrit.
>
> Votre interlocuteur : [nom], [téléphone], [adresse e-mail].

### 5.4 La plainte et l'assurance

- **Sous 72 heures**, sinon une assurance contre les cyberattaques ne paie pas (code des assurances, article L12-10-1).
  Prévenir l'assureur le même jour.
- Au commissariat ou à la gendarmerie du siège, ou par courrier au procureur : pas de plainte en ligne pour un piratage.
  Apporter une pièce d'identité, un Kbis, le journal de bord, les copies du § 3 et leurs empreintes. Le représentant
  légal ne peut pas venir : mandat daté et signé, copie de sa pièce d'identité.
- Aide immédiate, gratuite, jour et nuit : https://17cyber.gouv.fr (un policier ou un gendarme répond par écrit).

### 5.5 Le registre des violations

Obligatoire pour toute violation, même sans déclaration ; la CNIL peut le demander. Une ligne : dates (début, constat,
fin), nature, catégories et nombre de personnes et d'enregistrements, conséquences probables, mesures prises, et, sans
déclaration, pourquoi. Tenu hors de ce dépôt public.

## 6. Repartir

1. **Savoir par où il est entré.** Sinon le serveur neuf tombe de la même façon. Lire `entrees.txt` et
   `programmes.txt` (§ 3.1), puis, dans la copie du disque : le journal, les clés SSH (`home/deploy/.ssh`), les tâches
   (`etc/cron.d`, `etc/systemd/system`), et le code comparé à un clone neuf du même commit (`diff -rq`).
2. **Serveur neuf** : `DEPLOYMENT.md` § 1 à 9, avec des secrets neufs (§ 7).
3. **Données d'une nuit d'avant l'intrusion** : `BACKUP_RECOVERY.md` § 7.2, puis `BACKUP_RECOVERY.md` § 3, effacements
   rejoués, sans reprendre le journal du serveur pris.
4. **Avant de rouvrir** : liste de mise en ligne (`DEPLOYMENT.md` § 14), § 2.2 si la clé de Clerk a pu sortir.
5. **Après** : § 4.1 chaque jour pendant une semaine. Dans la semaine : la cause écrite, sa correction et son test,
   ce plan corrigé.

## 7. Changer un secret

Dans `/etc/synorix/synorix.env` (`sudoedit`), puis `systemctl restart synorix-api synorix-celery-worker
synorix-celery-beat`. Serveur pris : supprimer d'abord les anciens, le service est déjà arrêté.

| Secret | Où | À savoir |
|---|---|---|
| `STRIPE_SECRET_KEY` | https://dashboard.stripe.com/apikeys, menu ⋯ de la clé, « Rotate key », expiration « Now » | L'ancienne meurt aussitôt. Regarder les remboursements et les virements du jour |
| `STRIPE_WEBHOOK_SECRET` | https://dashboard.stripe.com/webhooks, la destination, menu ⋯, « Roll secret » | Les événements refusés entre-temps reviennent seuls pendant trois jours |
| `ANTHROPIC_API_KEY` | https://platform.claude.com/settings/keys, menu ⋯, « Delete API key », puis « Create key » | Regarder la dépense du jour |
| `CLERK_SECRET_KEY` | https://dashboard.clerk.com/~/api-keys, « + Add new key » ; supprimer l'ancienne après le redémarrage | Les sessions restent ouvertes : § 2.2 |
| `SMTP_PASSWORD` | Le fournisseur d'e-mails | Avec elle, on écrit aux clients au nom de Synorix |
| Sauvegarde : clé Backblaze, mot de passe de restic | `BACKUP_RECOVERY.md` § 7.2 | Nouveau compartiment ; garder l'ancien le temps de l'enquête |
| Clés SSH | `/home/deploy/.ssh/authorized_keys`, clé neuve faite sur son ordinateur | Et la clé de déploiement : GitHub, Settings, Deploy keys |
| `DATABASE_URL` | `sudo -u postgres psql -c "\password synorix"` | Même mot de passe dans l'adresse |
| `REDIS_URL` | `requirepass` dans `/etc/redis/redis.conf`, puis `systemctl restart redis-server` | Même mot de passe dans l'adresse |
| `SECRET_KEY` | `openssl rand -hex 32` | Les liens de fichiers ouverts depuis moins de 15 minutes cessent de marcher : recharger la page |
| `METRICS_TOKEN` | `openssl rand -hex 32` | |
| `SENTRY_DSN`, `VOYAGE_API_KEY` | Leur tableau de bord, s'ils sont posés | |
| `ESSAI_REGISTRE_CLE` | **Ne pas la changer** | Le registre des AO offerts deviendrait muet. Seule, elle n'ouvre rien |

Son propre ordinateur est en cause : changer aussi, depuis un autre, les mots de passe de Hostinger, GitHub, Stripe,
Clerk, Anthropic, Backblaze, du nom de domaine et de la messagerie, et fermer leurs autres sessions.

## 8. Se préparer (avant l'ouverture, puis une fois par an)

- [ ] Hors du dépôt : cette page, les noms et téléphones (exploitant, remplaçant, assureur, gendarmerie), le registre.
- [ ] Double authentification sur chaque compte du § 7.
- [ ] hPanel : pare-feu « incident » créé et laissé éteint. Tout est refusé d'office ; une règle, « accept », TCP, port
  22, source : sa propre adresse IP, à revoir si elle change.
- [ ] Stripe : clé du serveur limitée à l'adresse IPv4 du serveur (https://dashboard.stripe.com/api-access-policies).
  Volée, elle ne sert à rien ailleurs, et Stripe prévient.
- [ ] Le § 3.1 lancé une fois, l'archive récupérée, son empreinte identique.
- [ ] Le § 4.1 lancé : aucune entreprise touchée. **À refaire chaque mois**, avec l'essai de restauration.
- [ ] `deconnecter.py` en simulation : le nombre de comptes est le bon.
- [ ] Avant l'ouverture seulement (le site est coupé pendant ce temps) : mode d'urgence allumé, `lsblk` lu, éteint.

Sources relues le 23/12/2026 : CNIL (notifier une violation ; le sous-traitant au centre de la crise), lignes directrices
9/2022 du CEPD § 44, code des assurances (L12-10-1), France Num, documentations de Stripe, Clerk, Anthropic et
Hostinger. **Jamais essayé en vrai :** pare-feu et mode d'urgence de Hostinger, remplacement des clés, fermeture de vraies
sessions. À relire avant de s'en servir si la date d'en-tête a plus d'un an.
