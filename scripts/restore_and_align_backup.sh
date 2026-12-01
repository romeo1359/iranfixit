#!/usr/bin/env bash
set -Eeuo pipefail

# Restore the bundled production backup into PostgreSQL 16 and migrate every
# public/tenant schema to the IranFixit 27.0.93 migration leaves.
#
# Destructive by design: the target POSTGRES_DB is dropped and recreated.
# The original .dump is never modified. A fresh aligned dump is written after
# successful migration + verification.

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_ROOT"

BACKUP_PATH="backups/iranfixit-production-20260830-135824.original.dump"
ASSUME_YES=0

usage() {
  cat <<'USAGE'
Usage: scripts/restore_and_align_backup.sh [--backup PATH] [--yes]

  --backup PATH  PostgreSQL custom-format dump to restore.
                 Default: bundled production backup.
  --yes          Skip destructive confirmation prompt.

Requirements:
  - Docker + Docker Compose v2
  - project .env with POSTGRES_PASSWORD and production settings
USAGE
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --backup)
      BACKUP_PATH="${2:-}"
      shift 2
      ;;
    --yes|-y)
      ASSUME_YES=1
      shift
      ;;
    --help|-h)
      usage
      exit 0
      ;;
    *)
      echo "ERROR: unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [[ ! -f "$BACKUP_PATH" ]]; then
  echo "ERROR: backup not found: $BACKUP_PATH" >&2
  exit 1
fi
if [[ ! -f .env ]]; then
  echo "ERROR: .env is required. Create the production .env first." >&2
  exit 1
fi
if ! command -v docker >/dev/null 2>&1; then
  echo "ERROR: docker is not installed." >&2
  exit 1
fi
if ! docker compose version >/dev/null 2>&1; then
  echo "ERROR: Docker Compose v2 is not available." >&2
  exit 1
fi

read_env_value() {
  local key="$1" default_value="$2" value
  value="$(awk -F= -v k="$key" '$1==k {sub(/^[^=]*=/, ""); print; exit}' .env 2>/dev/null || true)"
  value="${value%$'\r'}"
  value="${value#\"}"; value="${value%\"}"
  value="${value#\'}"; value="${value%\'}"
  printf '%s' "${value:-$default_value}"
}

POSTGRES_DB_NAME="$(read_env_value POSTGRES_DB mobile_repair)"
POSTGRES_USER_NAME="$(read_env_value POSTGRES_USER iranfixit)"

if [[ "$ASSUME_YES" -ne 1 ]]; then
  echo "WARNING: this will DROP and recreate PostgreSQL database: $POSTGRES_DB_NAME"
  echo "Backup: $BACKUP_PATH"
  read -r -p "Type ALIGN to continue: " answer
  if [[ "$answer" != "ALIGN" ]]; then
    echo "Cancelled."
    exit 0
  fi
fi

echo "[1/7] Starting PostgreSQL and Redis..."
docker compose up -d db redis

echo "[2/7] Waiting for PostgreSQL health..."
for _ in $(seq 1 60); do
  if docker compose exec -T db pg_isready -U "$POSTGRES_USER_NAME" -d postgres >/dev/null 2>&1; then
    break
  fi
  sleep 2
done
if ! docker compose exec -T db pg_isready -U "$POSTGRES_USER_NAME" -d postgres >/dev/null 2>&1; then
  echo "ERROR: PostgreSQL did not become ready." >&2
  exit 1
fi

echo "[3/7] Stopping application processes that may hold DB connections..."
docker compose stop web sms-worker analytics-worker >/dev/null 2>&1 || true

echo "[4/7] Recreating database and restoring the original backup..."
docker compose exec -T db psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER_NAME" -d postgres \
  -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '$POSTGRES_DB_NAME' AND pid <> pg_backend_pid();" >/dev/null
docker compose exec -T db dropdb --if-exists -U "$POSTGRES_USER_NAME" "$POSTGRES_DB_NAME"
docker compose exec -T db createdb -U "$POSTGRES_USER_NAME" "$POSTGRES_DB_NAME"
docker compose exec -T db pg_restore \
  --exit-on-error \
  --no-owner \
  --no-privileges \
  -U "$POSTGRES_USER_NAME" \
  -d "$POSTGRES_DB_NAME" < "$BACKUP_PATH"

echo "[5/7] Migrating public + all tenant schemas to 27.0.93 and verifying health..."
docker compose --profile tools run --rm migrate

echo "[6/7] Starting application services..."
docker compose up -d web sms-worker analytics-worker

echo "[7/7] Writing a new aligned PostgreSQL custom-format dump..."
mkdir -p backups/aligned
STAMP="$(date -u +%Y%m%d-%H%M%S)"
ALIGNED_DUMP="backups/aligned/iranfixit-27.0.93-aligned-${STAMP}.dump"
docker compose exec -T db pg_dump \
  -Fc \
  --no-owner \
  --no-privileges \
  -U "$POSTGRES_USER_NAME" \
  -d "$POSTGRES_DB_NAME" > "$ALIGNED_DUMP"

if command -v sha256sum >/dev/null 2>&1; then
  sha256sum "$ALIGNED_DUMP" | tee "${ALIGNED_DUMP}.sha256"
fi

echo
echo "SUCCESS: backup restored, all 27.0.93 migrations applied, schema health verified."
echo "Aligned dump: $ALIGNED_DUMP"
