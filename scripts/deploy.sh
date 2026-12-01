#!/usr/bin/env bash
set -Eeuo pipefail

cd "$(dirname "$0")/.."

if [[ ! -f .env ]]; then
  echo "ERROR: .env not found. Copy .env.production.example to .env and set real secrets." >&2
  exit 1
fi

# The single supported production deployment path. Old version-specific scripts
# were removed so fixes cannot drift between parallel release entry points.
if [[ "${SKIP_DATABASE_BACKUP:-0}" != "1" ]] && docker compose ps --status running db 2>/dev/null | grep -q db; then
  ./scripts/backup.sh
fi

docker compose build
docker compose up -d db redis
# The tools profile is not part of the default build set. Force a rebuild so
# migration code can never lag behind the web image during a release.
docker compose --profile tools run --rm --build migrate
docker compose up -d web sms-worker analytics-worker
docker compose ps

for attempt in $(seq 1 20); do
  if docker compose exec -T web python scripts/diagnose.py; then
    exit 0
  fi
  if [[ "$attempt" -eq 20 ]]; then
    echo "ERROR: deployment diagnostics did not become healthy." >&2
    exit 1
  fi
  sleep 3
done
