#!/usr/bin/env bash
set -Eeuo pipefail

SOURCE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
TARGET_DIR="${1:-/opt/iranfixit/iranfixit-20.1.0}"
DOMAIN="${2:-sonytel.ir}"
ADMIN_DOMAIN="${3:-admin.$DOMAIN}"
EMAIL="${4:-}"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "ERROR: run this upgrade as root." >&2
  exit 1
fi
if [[ -z "$EMAIL" ]]; then
  echo "ERROR: a valid email address is required for Let's Encrypt." >&2
  exit 1
fi

DOMAINS=(
  "$DOMAIN"
  "www.$DOMAIN"
  "user.$DOMAIN"
  "$ADMIN_DOMAIN"
  "workshop.$DOMAIN"
  "staff.$DOMAIN"
  "technician.$DOMAIN"
  "supplier.$DOMAIN"
  "courier.$DOMAIN"
  "warranty.$DOMAIN"
)

printf '\n[SSL 1/5] Checking DNS records...\n'
for host in "${DOMAINS[@]}"; do
  if ! getent ahostsv4 "$host" >/dev/null 2>&1 && ! getent ahostsv6 "$host" >/dev/null 2>&1; then
    echo "ERROR: DNS is not available for $host" >&2
    echo "Create the record in Cloudflare before running this script." >&2
    exit 1
  fi
done

printf '\n[SSL 2/5] Upgrading IranFixit application...\n'
bash "$SOURCE_DIR/scripts/upgrade_existing.sh" "$TARGET_DIR" "$DOMAIN" "$ADMIN_DOMAIN" "$EMAIL"

printf '\n[SSL 3/5] Installing Certbot when required...\n'
if ! command -v certbot >/dev/null 2>&1; then
  apt-get update
  DEBIAN_FRONTEND=noninteractive apt-get install -y certbot python3-certbot-nginx
fi

nginx -t
systemctl reload nginx

CERTBOT_ARGS=(
  --nginx
  --non-interactive
  --agree-tos
  --email "$EMAIL"
  --redirect
  --cert-name "$DOMAIN"
)
if certbot certificates 2>/dev/null | grep -Fq "Certificate Name: $DOMAIN"; then
  CERTBOT_ARGS+=(--expand)
fi
for host in "${DOMAINS[@]}"; do
  CERTBOT_ARGS+=(-d "$host")
done

printf '\n[SSL 4/5] Requesting or expanding the certificate...\n'
certbot "${CERTBOT_ARGS[@]}"

printf '\n[SSL 5/5] Verifying Nginx and renewal...\n'
nginx -t
systemctl reload nginx
systemctl enable --now certbot.timer 2>/dev/null || true
certbot renew --dry-run

CERT_PATH="/etc/letsencrypt/live/$DOMAIN/fullchain.pem"
if [[ -s "$CERT_PATH" ]]; then
  openssl x509 -in "$CERT_PATH" -noout -dates -ext subjectAltName
fi

echo
echo "IranFixit 27.0.0 and SSL for all role subdomains were installed successfully."
