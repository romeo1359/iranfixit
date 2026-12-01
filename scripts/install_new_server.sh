#!/usr/bin/env bash
set -Eeuo pipefail

# Fresh Ubuntu/Debian installer for IranFixit. Public repositories can run it
# from raw.githubusercontent.com. For this private repository, use the
# authenticated command documented in INSTALL_SERVER.md.
#
# It is intentionally interactive for identity fields and never places the
# superadmin password in argv, shell history, Git, or installer output.

if [[ "$(id -u)" -ne 0 ]]; then
  echo "ERROR: run this installer as root." >&2
  exit 1
fi
if [[ ! -t 0 ]]; then
  echo "ERROR: this installer needs an interactive terminal." >&2
  echo "Run the interactive private-repository command from INSTALL_SERVER.md." >&2
  exit 1
fi

DEFAULT_REPOSITORY="https://github.com/romeo1359/iranfixit.git"
DEFAULT_INSTALL_DIR="/opt/iranfixit/app"
INSTALLER_URL="https://raw.githubusercontent.com/romeo1359/iranfixit/main/scripts/install_new_server.sh"

normalize_domain() {
  local value="${1,,}"
  value="${value#http://}"
  value="${value#https://}"
  value="${value%%/*}"
  value="${value%%:*}"
  value="${value%.}"
  printf '%s' "$value"
}

prompt_required() {
  local prompt="$1" value=""
  while [[ -z "$value" ]]; do
    read -r -p "$prompt" value
    value="${value#${value%%[![:space:]]*}}"
    value="${value%${value##*[![:space:]]}}"
  done
  printf '%s' "$value"
}

read -r -p "Git repository [$DEFAULT_REPOSITORY]: " REPOSITORY
REPOSITORY="${REPOSITORY:-$DEFAULT_REPOSITORY}"
read -r -p "Git branch [main]: " GIT_BRANCH
GIT_BRANCH="${GIT_BRANCH:-main}"
read -r -p "Install directory [$DEFAULT_INSTALL_DIR]: " INSTALL_DIR
INSTALL_DIR="${INSTALL_DIR:-$DEFAULT_INSTALL_DIR}"
PRIMARY_DOMAIN="$(prompt_required 'Primary site address (example.com or https://example.com): ')"
PRIMARY_DOMAIN="$(normalize_domain "$PRIMARY_DOMAIN")"
read -r -p "Superadmin username [admin]: " ADMIN_USERNAME
ADMIN_USERNAME="${ADMIN_USERNAME:-admin}"
ADMIN_EMAIL="$(prompt_required "Superadmin email (also used for Let's Encrypt): ")"
ADMIN_PHONE="$(prompt_required 'Superadmin Iranian mobile (09xxxxxxxxx): ')"
if [[ ! "$PRIMARY_DOMAIN" =~ ^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$ ]]; then
  echo "ERROR: invalid primary domain." >&2
  exit 1
fi
if [[ "$PRIMARY_DOMAIN" != *.* || "$PRIMARY_DOMAIN" == .* || "$PRIMARY_DOMAIN" == *. ]]; then
  echo "ERROR: enter a complete public domain such as example.com." >&2
  exit 1
fi
if [[ ! "$ADMIN_EMAIL" =~ ^[^[:space:]@]+@[^[:space:]@]+\.[^[:space:]@]+$ ]]; then
  echo "ERROR: invalid superadmin email." >&2
  exit 1
fi
if [[ ! "$ADMIN_PHONE" =~ ^09[0-9]{9}$ ]]; then
  echo "ERROR: invalid Iranian mobile number." >&2
  exit 1
fi
while true; do
  read -r -s -p "Superadmin password (minimum 12 characters): " ADMIN_PASSWORD
  echo
  read -r -s -p "Repeat superadmin password: " ADMIN_PASSWORD_CONFIRM
  echo
  if [[ ${#ADMIN_PASSWORD} -lt 12 ]]; then
    echo "ERROR: the superadmin password must contain at least 12 characters." >&2
    continue
  fi
  if [[ "$ADMIN_PASSWORD" != "$ADMIN_PASSWORD_CONFIRM" ]]; then
    echo "ERROR: passwords do not match; try again." >&2
    continue
  fi
  break
done
if [[ -e "$INSTALL_DIR" ]]; then
  echo "ERROR: $INSTALL_DIR already exists. This script installs only a fresh server." >&2
  exit 1
fi

ROLE_PREFIXES=(www user admin workshop staff technician supplier courier warranty pay api panel my)
HOSTS=("$PRIMARY_DOMAIN")
for prefix in "${ROLE_PREFIXES[@]}"; do HOSTS+=("$prefix.$PRIMARY_DOMAIN"); done
ALLOWED_HOSTS="$(IFS=,; echo "${HOSTS[*]}")"
TRUSTED_ORIGINS="$(printf 'https://%s,' "${HOSTS[@]}")$(printf 'http://%s,' "${HOSTS[@]}")"
TRUSTED_ORIGINS="${TRUSTED_ORIGINS%,}"
SERVER_NAMES="${HOSTS[*]}"

PUBLIC_IPV4="$(curl -4 -fsS --max-time 10 https://api.ipify.org 2>/dev/null || true)"
if [[ ! "$PUBLIC_IPV4" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]]; then
  PUBLIC_IPV4="$(hostname -I 2>/dev/null | awk '{print $1}')"
fi
PUBLIC_IPV4="${PUBLIC_IPV4:-SERVER_PUBLIC_IP}"

echo
echo "============================================================"
echo "Cloudflare DNS setup required before Let's Encrypt SSL"
echo "============================================================"
echo "1) Add the domain '$PRIMARY_DOMAIN' to your Cloudflare account."
echo "2) Create these DNS records (start with Proxy status: DNS only):"
printf '   %-7s %-12s %s\n' "Type" "Name" "Target"
printf '   %-7s %-12s %s\n' "A" "@" "$PUBLIC_IPV4"
printf '   %-7s %-12s %s\n' "CNAME" "www" "@"
printf '   %-7s %-12s %s\n' "A" "*" "$PUBLIC_IPV4"
echo "3) Keep TCP ports 80 and 443 open to this server."
echo "4) After the origin certificate is issued, set Cloudflare SSL/TLS mode to Full (strict)."
echo
echo "Site addresses covered by Nginx and the SSL certificate:"
for host in "${HOSTS[@]}"; do printf '   - https://%s\n' "$host"; done
echo
read -r -p "Are the Cloudflare DNS records above saved and resolvable? [y/N]: " DNS_READY
DNS_READY="${DNS_READY:-N}"
if [[ "$DNS_READY" =~ ^[Yy]$ ]]; then
  read -r -p "Issue and enable Let's Encrypt SSL during this installation? [Y/n]: " ENABLE_SSL
  ENABLE_SSL="${ENABLE_SSL:-Y}"
else
  ENABLE_SSL="N"
  echo "SSL will be skipped. Re-run Certbot after DNS is ready."
fi

printf '\n[1/8] Installing operating-system dependencies...\n'
apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y \
  ca-certificates curl git nginx openssl docker.io
if apt-cache show docker-compose-v2 >/dev/null 2>&1; then
  DEBIAN_FRONTEND=noninteractive apt-get install -y docker-compose-v2
elif apt-cache show docker-compose-plugin >/dev/null 2>&1; then
  DEBIAN_FRONTEND=noninteractive apt-get install -y docker-compose-plugin
else
  echo "ERROR: Docker Compose v2 is not available from this operating-system repository." >&2
  exit 1
fi
systemctl enable --now docker nginx

# A 1 GB VPS can briefly need more memory while migrations, static collection,
# PostgreSQL and workers overlap. Keep a dedicated safety swap so the kernel
# does not kill PostgreSQL, while low swappiness keeps normal requests in RAM.
SWAP_TOTAL_BYTES="$(swapon --noheadings --bytes --show=SIZE 2>/dev/null | awk '{total += $1} END {print total + 0}')"
if (( SWAP_TOTAL_BYTES < 2147483648 )); then
  install -d -m 0700 /var/lib/iranfixit
  if [[ ! -e /var/lib/iranfixit/swapfile ]]; then
    fallocate -l 2G /var/lib/iranfixit/swapfile
    chmod 600 /var/lib/iranfixit/swapfile
    mkswap /var/lib/iranfixit/swapfile >/dev/null
  fi
  swapon /var/lib/iranfixit/swapfile 2>/dev/null || true
  grep -qF '/var/lib/iranfixit/swapfile none swap sw 0 0' /etc/fstab \
    || echo '/var/lib/iranfixit/swapfile none swap sw 0 0' >> /etc/fstab
fi
cat > /etc/sysctl.d/90-iranfixit-memory.conf <<'EOF'
vm.swappiness=10
EOF
sysctl --system >/dev/null

printf '\n[2/8] Fetching the requested release...\n'
install -d -m 0755 "$(dirname "$INSTALL_DIR")"
if [[ -n "${GITHUB_TOKEN:-}" && "$REPOSITORY" == https://github.com/* ]]; then
  CLONE_ASKPASS="$(mktemp)"
  chmod 700 "$CLONE_ASKPASS"
  cat > "$CLONE_ASKPASS" <<'EOF'
#!/usr/bin/env bash
case "$1" in
  *Username*) printf '%s\n' 'x-access-token' ;;
  *) printf '%s\n' "$IRANFIXIT_GITHUB_TOKEN" ;;
esac
EOF
  IRANFIXIT_GITHUB_TOKEN="$GITHUB_TOKEN" GIT_ASKPASS="$CLONE_ASKPASS" GIT_TERMINAL_PROMPT=0 \
    git clone --branch "$GIT_BRANCH" --single-branch "$REPOSITORY" "$INSTALL_DIR"
  rm -f "$CLONE_ASKPASS"
  unset CLONE_ASKPASS GITHUB_TOKEN
else
  git clone --branch "$GIT_BRANCH" --single-branch "$REPOSITORY" "$INSTALL_DIR"
fi
cd "$INSTALL_DIR"

printf '\n[3/8] Creating a private production environment...\n'
DJANGO_SECRET="$(openssl rand -base64 64 | tr -d '\n')"
DATABASE_PASSWORD="$(openssl rand -base64 36 | tr -dc 'A-Za-z0-9_-')"
install -d -m 0700 vapid
if [[ ! -s vapid/private_key.pem ]]; then
  openssl ecparam -name prime256v1 -genkey -noout -out vapid/private_key.pem
  chmod 600 vapid/private_key.pem
fi
VAPID_PUBLIC_KEY="$(openssl ec -in vapid/private_key.pem -pubout -outform DER 2>/dev/null | tail -c 65 | base64 -w0 | tr '+/' '-_' | tr -d '=')"
cat > .env <<EOF
DJANGO_ENV=production
DJANGO_DEBUG=False
DJANGO_SECRET_KEY=$DJANGO_SECRET
DJANGO_ALLOWED_HOSTS=$ALLOWED_HOSTS
DJANGO_CSRF_TRUSTED_ORIGINS=$TRUSTED_ORIGINS
DB_ENGINE=postgres
POSTGRES_DB=mobile_repair
POSTGRES_USER=iranfixit
POSTGRES_PASSWORD=$DATABASE_PASSWORD
POSTGRES_HOST=db
POSTGRES_PORT=5432
POSTGRES_CONN_MAX_AGE=0
POSTGRES_MAX_CONNECTIONS=24
POSTGRES_MAX_LOCKS_PER_TRANSACTION=2048
POSTGRES_SHARED_BUFFERS=96MB
POSTGRES_EFFECTIVE_CACHE_SIZE=256MB
POSTGRES_WORK_MEM=2MB
POSTGRES_MAINTENANCE_WORK_MEM=48MB
DJANGO_SECURE_SSL_REDIRECT=False
DJANGO_SESSION_COOKIE_SECURE=False
DJANGO_CSRF_COOKIE_SECURE=False
DJANGO_SECURE_HSTS_SECONDS=0
DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS=True
DJANGO_SECURE_HSTS_PRELOAD=True
DJANGO_BEHIND_PROXY=True
DJANGO_TRUSTED_PROXY_CIDRS=172.16.0.0/12,127.0.0.1/32,::1/128
SHOW_PUBLIC_IF_NO_TENANT_FOUND=False
DJANGO_FILE_LOGGING=False
ENABLE_DJANGO_TENANTS=true
TENANT_SCHEMA_MODE=strict
REDIS_URL=redis://redis:6379/1
REDIS_MAXMEMORY=96mb
CHANNEL_CAPACITY=500
CHANNEL_EXPIRY=60
ASGI_THREADS=4
BACKGROUND_WORKER_INTERVAL=30
SMS_WORKER_LIMIT=100
DOCKER_LOG_MAX_SIZE=10m
DOCKER_LOG_MAX_FILES=3
PUBLIC_DOMAIN=$PRIMARY_DOMAIN
PUBLIC_DOMAIN_ALIASES=www.$PRIMARY_DOMAIN
PUBLIC_SITE_URL=http://$PRIMARY_DOMAIN
PAYMENT_PUBLIC_SITE_URL=http://pay.$PRIMARY_DOMAIN
PANEL_DOMAIN=admin.$PRIMARY_DOMAIN
PANEL_SUBDOMAIN_ENABLED=True
USER_PANEL_DOMAIN=user.$PRIMARY_DOMAIN
ADMIN_PANEL_DOMAIN=admin.$PRIMARY_DOMAIN
WORKSHOP_PANEL_DOMAIN=workshop.$PRIMARY_DOMAIN
STAFF_PANEL_DOMAIN=staff.$PRIMARY_DOMAIN
TECHNICIAN_PANEL_DOMAIN=technician.$PRIMARY_DOMAIN
SUPPLIER_PANEL_DOMAIN=supplier.$PRIMARY_DOMAIN
COURIER_PANEL_DOMAIN=courier.$PRIMARY_DOMAIN
WARRANTY_PANEL_DOMAIN=warranty.$PRIMARY_DOMAIN
DJANGO_SESSION_COOKIE_DOMAIN=
DJANGO_CSRF_COOKIE_DOMAIN=
DJANGO_DATA_UPLOAD_MAX_MEMORY_SIZE=5242880
DJANGO_FILE_UPLOAD_MAX_MEMORY_SIZE=2097152
DJANGO_DATA_UPLOAD_MAX_NUMBER_FIELDS=1000
WEB_PUSH_ENABLED=True
WEB_PUSH_ALLOWED_HOST_SUFFIXES=fcm.googleapis.com,push.services.mozilla.com,updates.push.services.mozilla.com,web.push.apple.com,notify.windows.com
VAPID_PUBLIC_KEY=$VAPID_PUBLIC_KEY
VAPID_PRIVATE_KEY=/app/vapid/private_key.pem
VAPID_CLAIMS_SUBJECT=mailto:$ADMIN_EMAIL
DEFAULT_FROM_EMAIL=noreply@$PRIMARY_DOMAIN
EOF
chmod 600 .env

printf '\n[4/8] Building services and applying shared/tenant migrations...\n'
docker compose build
docker compose up -d db redis
docker compose --profile tools run --rm migrate sh -c \
  "python manage.py migrate_tenant_schemas --shared \
  && python manage.py bootstrap_tenant_schemas --create-schemas \
  && python manage.py migrate_tenant_schemas \
  && python manage.py verify_tenant_schema_health \
  && python manage.py import_bundled_device_catalog --replace-source \
  && python manage.py sync_workshop_owner_technicians \
  && python manage.py collectstatic --noinput"
docker compose up -d web sms-worker analytics-worker

printf '\n[5/8] Creating the platform superadmin...\n'
printf '%s\n%s\n%s\n%s\n' \
  "$ADMIN_USERNAME" "$ADMIN_EMAIL" "$ADMIN_PHONE" "$ADMIN_PASSWORD" \
  | docker compose exec -T web python manage.py bootstrap_superadmin --from-stdin
unset ADMIN_PASSWORD ADMIN_PASSWORD_CONFIRM

printf '\n[6/8] Configuring Nginx...\n'
NGINX_SITE="/etc/nginx/sites-available/iranfixit"
cat > "$NGINX_SITE" <<EOF
server {
    listen 80;
    listen [::]:80;
    server_name $SERVER_NAMES;
    client_max_body_size 300m;
    location ^~ /.well-known/acme-challenge/ { root /var/www/letsencrypt; }
    location / {
        proxy_pass http://127.0.0.1:8008;
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_read_timeout 300s;
        proxy_send_timeout 300s;
    }
}
EOF
ln -sfn "$NGINX_SITE" /etc/nginx/sites-enabled/iranfixit
rm -f /etc/nginx/sites-enabled/default
mkdir -p /var/www/letsencrypt
nginx -t
systemctl reload nginx

printf '\n[7/8] Optional TLS configuration...\n'
if [[ "$ENABLE_SSL" =~ ^[Yy]$ ]]; then
  echo "Checking every requested hostname before contacting Let's Encrypt..."
  DNS_FAILURES=0
  for host in "${HOSTS[@]}"; do
    if ! getent ahosts "$host" >/dev/null 2>&1; then
      echo "  NOT RESOLVED: $host" >&2
      DNS_FAILURES=$((DNS_FAILURES + 1))
    else
      echo "  OK: $host"
    fi
  done
  if [[ "$DNS_FAILURES" -gt 0 ]]; then
    echo "ERROR: $DNS_FAILURES hostname(s) are not resolvable. SSL was not requested." >&2
    echo "Fix Cloudflare DNS, then run Certbot from $INSTALL_DIR." >&2
    exit 1
  fi
  DEBIAN_FRONTEND=noninteractive apt-get install -y certbot python3-certbot-nginx
  CERTBOT_DOMAINS=()
  for host in "${HOSTS[@]}"; do CERTBOT_DOMAINS+=("-d" "$host"); done
  certbot --nginx --non-interactive --agree-tos --redirect \
    --email "$ADMIN_EMAIL" --cert-name "$PRIMARY_DOMAIN" "${CERTBOT_DOMAINS[@]}"
  sed -i \
    -e 's/^DJANGO_SECURE_SSL_REDIRECT=False$/DJANGO_SECURE_SSL_REDIRECT=True/' \
    -e 's/^DJANGO_SESSION_COOKIE_SECURE=False$/DJANGO_SESSION_COOKIE_SECURE=True/' \
    -e 's/^DJANGO_CSRF_COOKIE_SECURE=False$/DJANGO_CSRF_COOKIE_SECURE=True/' \
    -e 's/^DJANGO_SECURE_HSTS_SECONDS=0$/DJANGO_SECURE_HSTS_SECONDS=31536000/' \
    -e "s#^PUBLIC_SITE_URL=http://#PUBLIC_SITE_URL=https://#" \
    -e "s#^PAYMENT_PUBLIC_SITE_URL=http://#PAYMENT_PUBLIC_SITE_URL=https://#" .env
  docker compose up -d --force-recreate web sms-worker analytics-worker
  systemctl enable --now certbot.timer
fi

printf '\n[8/8] Running deployment diagnostics...\n'
if [[ "$ENABLE_SSL" =~ ^[Yy]$ ]]; then
  docker compose exec -T web python manage.py check --deploy
else
  docker compose exec -T web python manage.py check
fi
docker compose exec -T web python scripts/diagnose.py
curl --fail --silent --show-error -H "Host: $PRIMARY_DOMAIN" http://127.0.0.1/health/ >/dev/null

echo
echo "IranFixit installation completed."
echo "Application directory: $INSTALL_DIR"
echo "Superadmin URL: $(if [[ "$ENABLE_SSL" =~ ^[Yy]$ ]]; then echo https; else echo http; fi)://admin.$PRIMARY_DOMAIN/saas-admin/login/"
echo "Primary site URL: $(if [[ "$ENABLE_SSL" =~ ^[Yy]$ ]]; then echo https; else echo http; fi)://$PRIMARY_DOMAIN/"
if [[ ! "$ENABLE_SSL" =~ ^[Yy]$ ]]; then
  echo "WARNING: SSL is not enabled. Point Cloudflare DNS to $PUBLIC_IPV4, then obtain a certificate before production use."
fi
echo "Installer source: $INSTALLER_URL"
echo "Store .env and database backups securely; they are not committed to Git."
