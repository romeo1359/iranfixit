#!/usr/bin/env bash
set -Eeuo pipefail

PROJECT_DIR="${1:-$(cd "$(dirname "$0")/.." && pwd)}"
DOMAIN="${2:-}"
cd "$PROJECT_DIR"

ASSETS=(
  repairs/css/fonts.css
  repairs/css/responsive-20-3.css
  repairs/css/public-home-20-7.css
  repairs/images/dashboard-preview-20-7.svg
  repairs/css/repair-create-mobile.css
  repairs/js/font-loader.js
  repairs/js/jalali-datepicker.js
  repairs/js/realtime-notifications.js
)

echo "[1/6] Rebuilding application images..."
docker compose build web sms-worker

echo "[2/6] Recreating the web container..."
docker compose up -d --force-recreate --wait --wait-timeout 180 web

echo "[3/6] Collecting static assets into the persistent volume..."
docker compose exec -T web python manage.py collectstatic --noinput --clear

echo "[4/6] Checking Django asset discovery and media volume..."
for asset in "${ASSETS[@]}"; do
  docker compose exec -T web python manage.py findstatic "$asset" --verbosity 0 >/dev/null
  echo "OK: $asset"
done
docker compose exec -T web sh -lc 'test -d /app/media && test -w /app/media && echo "OK: MEDIA_ROOT writable"'

echo "[5/6] Restarting dependent services..."
docker compose restart web
docker compose up -d --wait --wait-timeout 120 web
docker compose up -d sms-worker

if [[ -n "$DOMAIN" ]]; then
  echo "[6/6] Testing public endpoints..."
  curl --retry 8 --retry-delay 2 -fsS "https://${DOMAIN}/health/" && echo
  curl --retry 6 --retry-delay 2 -fsSI "https://${DOMAIN}/static/repairs/css/public-home-20-7.css" | head -n 8
  curl --retry 6 --retry-delay 2 -fsSI "https://${DOMAIN}/static/repairs/js/font-loader.js" | head -n 8
  curl --retry 6 --retry-delay 2 -fsSI "https://${DOMAIN}/favicon.ico" | head -n 8
else
  echo "[6/6] DOMAIN not provided; skipped public HTTP checks."
fi

docker compose ps
