#!/usr/bin/env bash
set -Eeuo pipefail

SOURCE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
TARGET_DIR="${1:-/opt/iranfixit/iranfixit-20.1.0}"
DOMAIN="${2:-sonytel.ir}"
ADMIN_DOMAIN="${3:-admin.$DOMAIN}"
COMPAT_EMAIL="${4:-}"
STAMP="$(date +%Y%m%d-%H%M%S)"
SERVICES_STOPPED=0

if [[ "$(id -u)" -ne 0 ]]; then echo "ERROR: run this upgrade as root." >&2; exit 1; fi
if [[ ! -f "$TARGET_DIR/docker-compose.yml" || ! -f "$TARGET_DIR/.env" ]]; then echo "ERROR: existing production project or .env was not found at $TARGET_DIR" >&2; exit 1; fi
if [[ "$SOURCE_DIR" == "$TARGET_DIR" ]]; then exec "$SOURCE_DIR/scripts/deploy.sh"; fi

restart_application_on_failure(){
  local status=${1:-$?}
  if [[ "$SERVICES_STOPPED" == "1" ]]; then
    echo >&2
    echo "Upgrade interrupted or failed; restarting the existing web and sms-worker services..." >&2
    (cd "$TARGET_DIR" && docker compose up -d web sms-worker analytics-worker) || true
  fi
  exit "$status"
}
trap 'restart_application_on_failure $?' ERR
trap 'restart_application_on_failure 130' INT
trap 'restart_application_on_failure 143' TERM
trap 'restart_application_on_failure 129' HUP

printf '\n[0/6] Validating the unpacked IranFixit release...\n'
python3 -m compileall -q "$SOURCE_DIR/config" "$SOURCE_DIR/repairs" "$SOURCE_DIR/saas" "$SOURCE_DIR/billing"

BACKUP_ROOT="/opt/iranfixit/backups"
mkdir -p "$BACKUP_ROOT"; chmod 700 "$BACKUP_ROOT"
CODE_BACKUP="$BACKUP_ROOT/iranfixit-code-$STAMP.tar.gz"
DB_BACKUP="$BACKUP_ROOT/iranfixit-db-$STAMP.sql.gz"
ENV_BACKUP="$BACKUP_ROOT/iranfixit-env-$STAMP"

printf '\n[1/6] Backing up current code and environment...\n'
tar --exclude='./backups' --exclude='./staticfiles' --exclude='./media' --exclude='./db.sqlite3' -czf "$CODE_BACKUP" -C "$TARGET_DIR" .
chmod 600 "$CODE_BACKUP"
install -m 600 "$TARGET_DIR/.env" "$ENV_BACKUP"

printf '\n[2/6] Quiescing application and backing up PostgreSQL...\n'
SERVICES_STOPPED=1
(
  cd "$TARGET_DIR"
  # Prevent workers and Daphne from reopening connections while pg_dump runs.
  docker compose stop web sms-worker analytics-worker >/dev/null 2>&1 || true
  docker compose up -d db redis
)

for _ in $(seq 1 60); do
  if (cd "$TARGET_DIR" && docker compose exec -T db sh -lc 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"' >/dev/null 2>&1); then
    break
  fi
  sleep 2
done
(cd "$TARGET_DIR" && docker compose exec -T db sh -lc 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"' >/dev/null)

backup_ok=0
for attempt in 1 2 3 4 5; do
  rm -f "${DB_BACKUP}.tmp"
  if (cd "$TARGET_DIR" && docker compose exec -T -e PGOPTIONS='-c max_parallel_workers_per_gather=0' db sh -lc 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"') | gzip -c > "${DB_BACKUP}.tmp"; then
    if [[ -s "${DB_BACKUP}.tmp" ]] && gzip -t "${DB_BACKUP}.tmp"; then
      mv "${DB_BACKUP}.tmp" "$DB_BACKUP"
      chmod 600 "$DB_BACKUP"
      backup_ok=1
      break
    fi
  fi
  rm -f "${DB_BACKUP}.tmp"
  echo "PostgreSQL backup attempt $attempt failed; terminating stale client connections before retry..." >&2
  (cd "$TARGET_DIR" && docker compose exec -T db sh -lc \
    'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid() AND backend_type = '\''client backend'\'';"') || true
  sleep $((attempt * 2))
done
if [[ "$backup_ok" != "1" ]]; then
  echo "ERROR: PostgreSQL backup failed after five attempts. No release files were synchronized." >&2
  exit 1
fi

printf '\n[3/6] Synchronizing the current release and removing stale code only...\n'
python3 "$SOURCE_DIR/tools/sync_release_tree.py" "$SOURCE_DIR" "$TARGET_DIR"
install -m 600 "$ENV_BACKUP" "$TARGET_DIR/.env"
rm -rf "$TARGET_DIR/staticfiles" "$TARGET_DIR/db.sqlite3"
find "$TARGET_DIR" -type d -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true

printf '\n[4/6] Deploying without SSL issuance...\n'
SKIP_DATABASE_BACKUP=1 "$TARGET_DIR/scripts/deploy.sh"
SERVICES_STOPPED=0
trap - ERR INT TERM HUP

printf '\n[5/6] Verifying local static/media setup...\n'
(cd "$TARGET_DIR" && docker compose exec -T web python manage.py collectstatic --noinput >/dev/null)

printf '\n[6/6] Upgrade completed.\n'
echo "Code backup: $CODE_BACKUP"
echo "Database backup: $DB_BACKUP"
echo "Environment backup: $ENV_BACKUP"
echo "SSL certificates were not requested, renewed, or replaced."
