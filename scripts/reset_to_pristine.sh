#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="${1:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
cd "$ROOT_DIR"

if [[ "${IRANFIXIT_RAW_RESET:-}" != "YES" ]]; then
  echo "متوقف شد: برای پاک‌سازی صریحاً IRANFIXIT_RAW_RESET=YES تنظیم کنید." >&2
  exit 2
fi

mkdir -p backups
stamp="$(date +%Y%m%d-%H%M%S)"
if docker compose ps --status running db >/dev/null 2>&1; then
  echo "تهیه نسخه پشتیبان قبل از پاک‌سازی..."
  docker compose exec -T db pg_dump -U "${POSTGRES_USER:-iranfixit}" "${POSTGRES_DB:-iranfixit}" | gzip > "backups/pre-raw-reset-${stamp}.sql.gz"
fi

reset_args=(
  --confirm IRANFIXIT-RAW-RESET
  --delete-media
)
if [[ "${IRANFIXIT_DELETE_SUPERUSERS:-}" == "YES" ]]; then
  reset_args+=(--delete-superusers)
fi

docker compose exec -T web python manage.py reset_pristine_instance "${reset_args[@]}"

echo "پاک‌سازی خام کامل شد. فایل پشتیبان: backups/pre-raw-reset-${stamp}.sql.gz"
if [[ "${IRANFIXIT_DELETE_SUPERUSERS:-}" == "YES" ]]; then
  echo "تمام کاربران از جمله سوپرادمین حذف شدند. اکنون اجرا کنید:"
  echo "docker compose exec web python manage.py createsuperuser"
else
  echo "سوپرادمین‌ها برای جلوگیری از قفل‌شدن پنل حفظ شدند."
fi
