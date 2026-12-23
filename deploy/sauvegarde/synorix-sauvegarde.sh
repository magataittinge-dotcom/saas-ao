#!/usr/bin/env bash
# Synorix — sauvegarde quotidienne : la base (pg_dump), les pièces déposées (uploads/) et les journaux du serveur,
# chiffrés par restic, avec une copie HORS du VPS (dépôt restic distant, par exemple Backblaze B2 en région UE).
# Installé en /usr/local/sbin/synorix-sauvegarde, lancé par synorix-sauvegarde.timer (03:00, en root).
# Réglages (fichier root 0600, tapé par Mohamed sur le serveur, jamais dans le dépôt) :
#   /etc/synorix/sauvegarde.env : RESTIC_REPOSITORY, RESTIC_PASSWORD_FILE, AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY
# La clé ne doit pas pouvoir effacer une version (BACKUP_RECOVERY.md § 7) : qui prend le serveur prend aussi la clé.
# Rétention : 7 jours, 4 semaines, 5 mois, puis un mois chez l'hébergeur : moins que les durées annoncées aux clients.
# Le compte-rendu ne contient que des tailles et des comptes.
set -euo pipefail
umask 077
ENV=${SYNORIX_SAUVEGARDE_ENV:-/etc/synorix/sauvegarde.env}
if [ -r "$ENV" ]; then set -a; . "$ENV"; set +a; fi
: "${RESTIC_REPOSITORY:?RESTIC_REPOSITORY manquant (voir $ENV)}"
: "${RESTIC_PASSWORD_FILE:?RESTIC_PASSWORD_FILE manquant (voir $ENV)}"
BASE=${SYNORIX_BASE:-synorix}
UPLOADS=${SYNORIX_UPLOADS:-/srv/synorix/backend/uploads}
JOURNAUX=${SYNORIX_JOURNAUX:-/var/log/journal /var/log/nginx /var/log/postgresql}
TRAVAIL=${SYNORIX_SAUVEGARDE_DIR:-/var/backups/synorix}
TEMOINS=${SYNORIX_TEMOINS:-/var/lib/synorix-sauvegarde}
PG_DUMP=${SYNORIX_PG_DUMP:-runuser -u postgres -- pg_dump}
PG_RESTORE=${SYNORIX_PG_RESTORE:-pg_restore}
journal() { logger -t synorix-sauvegarde -- "$*" 2>/dev/null || true; echo "$*"; }

mkdir -p "$TRAVAIL"; install -d -m 755 "$TEMOINS"
dump="$TRAVAIL/synorix.dump"
# 1. la base, au format custom ; vérifiée lisible AVANT de remplacer la précédente
$PG_DUMP -Fc "$BASE" > "$dump.part"
"$PG_RESTORE" --list "$dump.part" > /dev/null
mv -f "$dump.part" "$dump"
# 2. copies chiffrées hors du VPS (restic déduplique : ce qui est déjà envoyé ne repart pas)
#    a. les journaux : qui entre sur le serveur peut effacer les siens, pas ceux des nuits passées. À part et d'abord :
#       un fichier qui tourne pendant la copie (code 3 : instantané incomplet) ne doit pas arrêter la suite.
etat_journaux="aucun dossier"; journaux=()
for dossier in $JOURNAUX; do [ -d "$dossier" ] && journaux+=("$dossier"); done
if [ ${#journaux[@]} -gt 0 ]; then
  journalctl --sync 2>/dev/null || true
  code=0; restic backup --quiet --tag synorix-journaux --host synorix "${journaux[@]}" || code=$?
  etat_journaux="restic : code $code"
fi
#    b. la base et les pièces
cibles=("$dump"); [ -d "$UPLOADS" ] && cibles+=("$UPLOADS")
restic backup --quiet --tag synorix --host synorix "${cibles[@]}"
# 3. rétention, puis contrôle de l'intégrité du dépôt (métadonnées ; un échantillon des données le dimanche).
#    --group-by : par défaut restic compte à part chaque liste de dossiers, et un instantané pris avant le premier
#    dépôt (sans uploads/) ne serait plus jamais effacé.
#    --max-unused 0 : par défaut restic laisse jusqu'à 5 % de données que plus aucun instantané ne cite. Ici, ce qu'un
#    client a effacé doit partir pour de bon.
restic forget --quiet --tag synorix --tag synorix-journaux --host synorix --group-by host,tags \
  --keep-daily 7 --keep-weekly 4 --keep-monthly 5 --prune --max-unused 0
if [ "$(date +%u)" = 7 ]; then restic check --quiet --read-data-subset=1/20; else restic check --quiet; fi
# 4. un témoin par copie : son nombre d'instantanés, à l'heure de la dernière réussite. Synorix les relit chaque matin
#    (backend/services/sauvegardes.py) : vieux ou introuvable, un e-mail part.
#    La rétention retire au plus trois instantanés par nuit et celui de la nuit s'ajoute. S'il en part davantage, c'est
#    que quelqu'un en a effacé : le témoin reste comme il est, l'e-mail part.
temoin() {
  local liste avant
  liste=$(restic snapshots --quiet --tag "$1" --json)
  nombre=$(grep -o '"short_id"' <<< "$liste" | wc -l) || true
  avant=$(cat "$TEMOINS/$1" 2> /dev/null || echo 0)
  if [ "$nombre" -lt $((avant - 2)) ]; then
    journal "sauvegarde faite, mais d'anciennes ont été effacées : $nombre instantanés « $1 » au lieu de $avant." \
      "Voir BACKUP_RECOVERY.md § 7 ; si c'était voulu : rm $TEMOINS/$1, puis relancer"
    exit 1
  fi
  [ "$nombre" -eq 0 ] || echo "$nombre" > "$TEMOINS/$1"
}
temoin synorix; bilan="$nombre instantanés"
case "$etat_journaux" in
  *" 0"|*" 3") ;;
  *) journal "sauvegarde de la base et des pièces OK, journaux NON copiés ($etat_journaux)"; exit 1;;
esac
temoin synorix-journaux; bilan+=", $nombre des journaux"
journal "sauvegarde OK : base $(stat -c %s "$dump") octets, $bilan"
