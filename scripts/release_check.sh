#!/usr/bin/env bash
set -Eeuo pipefail

cd "$(dirname "$0")/.."

export DJANGO_ENV=test
export DJANGO_DEBUG=True
export DB_ENGINE=sqlite
export ENABLE_DJANGO_TENANTS=false
export DJANGO_SECRET_KEY=test-only-secret-key-not-for-production
export DJANGO_ALLOWED_HOSTS=testserver,localhost,127.0.0.1
export DJANGO_CSRF_TRUSTED_ORIGINS=http://testserver,http://localhost
export REDIS_URL=""
unset POSTGRES_PASSWORD POSTGRES_HOST POSTGRES_DB POSTGRES_USER POSTGRES_PORT

python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test --verbosity=1

DJANGO_ENV=production \
DJANGO_DEBUG=False \
DB_ENGINE=postgres \
ENABLE_DJANGO_TENANTS=true \
DJANGO_SECRET_KEY="${PRODUCTION_CHECK_SECRET:-$(python -c 'import secrets; print(secrets.token_urlsafe(64))')}" \
DJANGO_ALLOWED_HOSTS="${PRODUCTION_CHECK_HOSTS:-release-check.local}" \
DJANGO_CSRF_TRUSTED_ORIGINS="${PRODUCTION_CHECK_CSRF_ORIGINS:-https://release-check.local}" \
POSTGRES_PASSWORD="${PRODUCTION_CHECK_DB_PASSWORD:-$(python -c 'import secrets; print(secrets.token_urlsafe(32))')}" \
POSTGRES_HOST="${POSTGRES_HOST:-127.0.0.1}" \
REDIS_URL="${REDIS_URL:-redis://127.0.0.1:6379/1}" \
DJANGO_SECURE_SSL_REDIRECT=True \
DJANGO_SESSION_COOKIE_SECURE=True \
DJANGO_CSRF_COOKIE_SECURE=True \
DJANGO_SECURE_HSTS_SECONDS=31536000 \
DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS=True \
DJANGO_SECURE_HSTS_PRELOAD=True \
python manage.py check --deploy --fail-level WARNING

python scripts/diagnose.py
