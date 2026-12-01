#!/usr/bin/env bash
set -Eeuo pipefail

cd "$(dirname "$0")/.."
: "${BACKUP_DIR:=./server-backups}"
mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"

timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
db_file="$BACKUP_DIR/postgres-$timestamp.sql.gz"
media_file="$BACKUP_DIR/media-$timestamp.tar.gz"

# Stream the PostgreSQL dump to the host; credentials remain inside Compose env.
docker compose exec -T db sh -c \
  'pg_dump --clean --if-exists --no-owner --no-privileges -U "$POSTGRES_USER" "$POSTGRES_DB"' \
  | gzip -9 > "$db_file"

# Stream media to the host just like the database dump. The web image runs as
# an unprivileged user and must not need write permission on the root-owned
# backup directory.
docker compose run --rm --no-deps web tar -czf - -C /app/media . > "$media_file"

chmod 600 "$db_file" "$media_file"
printf 'Created:\n%s\n%s\n' "$db_file" "$media_file"
