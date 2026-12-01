import os
import sys
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
VERSION_FILE = BASE_DIR / "VERSION"
APP_VERSION = VERSION_FILE.read_text(encoding="utf-8").strip() if VERSION_FILE.is_file() else "dev"
load_dotenv(BASE_DIR / ".env")


def env_bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).lower() in {"1", "true", "yes", "on"}


def required_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ImproperlyConfigured(f"{name} environment variable is required.")
    return value


DEBUG = env_bool("DJANGO_DEBUG", False)
RUNNING_TESTS = "test" in sys.argv or bool(os.getenv("PYTEST_CURRENT_TEST"))
ENVIRONMENT = os.getenv(
    "DJANGO_ENV",
    "test" if RUNNING_TESTS else ("development" if DEBUG else "production"),
).strip().lower()
IS_PRODUCTION = ENVIRONMENT == "production"

# Keep the test suite deterministic and fast without weakening production hashes.
if RUNNING_TESTS:
    PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

DB_ENGINE = os.getenv("DB_ENGINE", "postgres").lower()
ENABLE_DJANGO_TENANTS = env_bool("ENABLE_DJANGO_TENANTS", DB_ENGINE != "sqlite")
TENANT_MODEL = "saas.Organization"
TENANT_DOMAIN_MODEL = "saas.Domain"

if IS_PRODUCTION and DEBUG:
    raise ImproperlyConfigured("DJANGO_DEBUG must be False in production.")
if IS_PRODUCTION and DB_ENGINE != "postgres":
    raise ImproperlyConfigured("DB_ENGINE=postgres is required in production.")
if IS_PRODUCTION and not ENABLE_DJANGO_TENANTS:
    raise ImproperlyConfigured("ENABLE_DJANGO_TENANTS=true is required in production.")

SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "").strip()
if not SECRET_KEY:
    if RUNNING_TESTS:
        SECRET_KEY = "test-only-django-secret-key-never-use-in-production"
    else:
        raise ImproperlyConfigured("DJANGO_SECRET_KEY is required in every non-test environment.")
if IS_PRODUCTION:
    weak_secret_markers = ("replace-with", "test-only", "change-me", "changeme")
    if len(SECRET_KEY) < 50 or any(marker in SECRET_KEY.lower() for marker in weak_secret_markers):
        raise ImproperlyConfigured("DJANGO_SECRET_KEY must be a unique production secret of at least 50 characters.")

ALLOWED_HOSTS = [h.strip() for h in os.getenv("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",") if h.strip()]
CSRF_TRUSTED_ORIGINS = [u.strip() for u in os.getenv("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",") if u.strip()]
PANEL_SUBDOMAIN_PREFIX = os.getenv("PANEL_SUBDOMAIN_PREFIX", "panel").strip() or "panel"
PUBLIC_DOMAIN = os.getenv("PUBLIC_DOMAIN", "").strip().lower()
PUBLIC_DOMAIN_ALIASES = tuple(
    value.strip().lower()
    for value in os.getenv("PUBLIC_DOMAIN_ALIASES", "").split(",")
    if value.strip()
)
PUBLIC_SITE_URL = os.getenv("PUBLIC_SITE_URL", (f"https://{PUBLIC_DOMAIN}" if PUBLIC_DOMAIN else "")).strip().rstrip("/")

EMAIL_HOST = os.getenv("EMAIL_HOST", "").strip()
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "").strip()
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True)
EMAIL_USE_SSL = env_bool("EMAIL_USE_SSL", False)
EMAIL_TIMEOUT = int(os.getenv("EMAIL_TIMEOUT", "20"))
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", EMAIL_HOST_USER or "noreply@localhost").strip()
EMAIL_BACKEND = os.getenv("EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend").strip()
FINANCIAL_BACKUP_EMAIL_ENABLED = env_bool("FINANCIAL_BACKUP_EMAIL_ENABLED", bool(EMAIL_HOST))
PAYMENT_PUBLIC_SITE_URL = os.getenv(
    "PAYMENT_PUBLIC_SITE_URL",
    (f"https://pay.{PUBLIC_DOMAIN}" if PUBLIC_DOMAIN else PUBLIC_SITE_URL),
).strip().rstrip("/")
ZARINPAL_CHECKOUT_BASE_URL = os.getenv(
    "ZARINPAL_CHECKOUT_BASE_URL",
    "https://payment.zarinpal.com/pg/StartPay",
).strip().rstrip("/")


def _role_panel_domain(env_name: str, prefix: str) -> str:
    configured = os.getenv(env_name, "").strip().lower()
    if configured:
        return configured
    return f"{prefix}.{PUBLIC_DOMAIN}" if PUBLIC_DOMAIN else ""


ROLE_PANEL_DOMAINS = {
    "user": _role_panel_domain("USER_PANEL_DOMAIN", "user"),
    "admin": _role_panel_domain("ADMIN_PANEL_DOMAIN", "admin"),
    "workshop": _role_panel_domain("WORKSHOP_PANEL_DOMAIN", "workshop"),
    "staff": _role_panel_domain("STAFF_PANEL_DOMAIN", "staff"),
    "technician": _role_panel_domain("TECHNICIAN_PANEL_DOMAIN", "technician"),
    "supplier": _role_panel_domain("SUPPLIER_PANEL_DOMAIN", "supplier"),
    "courier": _role_panel_domain("COURIER_PANEL_DOMAIN", "courier"),
    "warranty": _role_panel_domain("WARRANTY_PANEL_DOMAIN", "warranty"),
}
ROLE_PANEL_DOMAIN_MAP = {domain: role for role, domain in ROLE_PANEL_DOMAINS.items() if domain}
# The API hostname is a shared application entry point. Authentication and
# organization membership establish the tenant boundary; the hostname itself
# must never be interpreted as a customer-owned tenant domain.
API_DOMAIN = os.getenv("API_DOMAIN", (f"api.{PUBLIC_DOMAIN}" if PUBLIC_DOMAIN else "")).strip().lower()
if API_DOMAIN:
    ROLE_PANEL_DOMAIN_MAP.setdefault(API_DOMAIN, "api")
for alias_domain in PUBLIC_DOMAIN_ALIASES:
    if alias_domain.startswith("www."):
        continue
    for role, prefix in {
        "user": "user", "admin": "admin", "workshop": "workshop", "staff": "staff",
        "technician": "technician", "supplier": "supplier", "courier": "courier", "warranty": "warranty",
    }.items():
        ROLE_PANEL_DOMAIN_MAP.setdefault(f"{prefix}.{alias_domain}", role)
# Friendly panel aliases are intentionally role routes, not tenant domains.
# Register them for the primary hostname and every auxiliary public domain.
for base_domain in (PUBLIC_DOMAIN, *PUBLIC_DOMAIN_ALIASES):
    if not base_domain or base_domain.startswith("www."):
        continue
    ROLE_PANEL_DOMAIN_MAP.setdefault(f"panel.{base_domain}", "admin")
    ROLE_PANEL_DOMAIN_MAP.setdefault(f"my.{base_domain}", "user")
    ROLE_PANEL_DOMAIN_MAP.setdefault(f"api.{base_domain}", "api")
# PANEL_DOMAIN remains as a compatibility alias for older deployment files.
PANEL_DOMAIN = (os.getenv("PANEL_DOMAIN", "").strip().lower() or ROLE_PANEL_DOMAINS["admin"])
PANEL_SUBDOMAIN_ENABLED = env_bool("PANEL_SUBDOMAIN_ENABLED", False)
if IS_PRODUCTION and (not ALLOWED_HOSTS or "*" in ALLOWED_HOSTS):
    raise ImproperlyConfigured("DJANGO_ALLOWED_HOSTS must contain explicit production hostnames.")
if IS_PRODUCTION and any(host in {"your-domain.example", "example.com", "www.example.com"} for host in ALLOWED_HOSTS):
    raise ImproperlyConfigured("Replace placeholder values in DJANGO_ALLOWED_HOSTS before production startup.")
if IS_PRODUCTION and not CSRF_TRUSTED_ORIGINS:
    raise ImproperlyConfigured("DJANGO_CSRF_TRUSTED_ORIGINS is required in production.")
if IS_PRODUCTION and any("your-domain.example" in origin or "example.com" in origin for origin in CSRF_TRUSTED_ORIGINS):
    raise ImproperlyConfigured("Replace placeholder values in DJANGO_CSRF_TRUSTED_ORIGINS before production startup.")
PAYMENT_ALLOWED_ENDPOINT_HOSTS = [
    host.strip()
    for host in os.getenv("PAYMENT_ALLOWED_ENDPOINT_HOSTS", "").split(",")
    if host.strip()
]

BASE_DJANGO_APPS = [
    "daphne",
    "channels",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]
PROJECT_APPS = [
    "saas.apps.SaasConfig",
    "blog.apps.BlogConfig",
    "customers",
    "devices",
    "technicians",
    "repairs",
    "billing",
]

# django-tenants integration.
# IranFixit v20.0 is a clean zero-data SaaS baseline. PostgreSQL uses
# schema-based tenancy by default; SQLite remains non-tenant for quick local
# syntax/tests only. django-tenants requires TENANT_APPS to be non-empty.
USE_DJANGO_TENANTS = ENABLE_DJANGO_TENANTS
TENANT_SCHEMA_MODE = os.getenv("TENANT_SCHEMA_MODE", "strict").strip().lower()

TENANT_SPECIFIC_APPS = [
    "customers",
    "devices",
    "technicians",
    "repairs",
    "billing",
]

if ENABLE_DJANGO_TENANTS:
    SHARED_APPS = [
        "django_tenants",  # mandatory; must be before tenant-aware apps
        *BASE_DJANGO_APPS,
        "saas.apps.SaasConfig",
        "blog.apps.BlogConfig",
    ]
    TENANT_APPS = TENANT_SPECIFIC_APPS
    INSTALLED_APPS = list(SHARED_APPS) + [app for app in TENANT_APPS if app not in SHARED_APPS]
    PUBLIC_SCHEMA_NAME = "public"
    PUBLIC_SCHEMA_URLCONF = "config.urls"
    SHOW_PUBLIC_IF_NO_TENANT_FOUND = env_bool("SHOW_PUBLIC_IF_NO_TENANT_FOUND", not IS_PRODUCTION)
    DATABASE_ROUTERS = ["django_tenants.routers.TenantSyncRouter"]
    TENANT_MIGRATION_ORDER = ["schema_name"]
else:
    SHARED_APPS = BASE_DJANGO_APPS + PROJECT_APPS
    TENANT_APPS = []
    INSTALLED_APPS = SHARED_APPS
    USE_DJANGO_TENANTS = False

MIDDLEWARE = (["saas.tenant_routing.RoleAwareTenantMainMiddleware"] if ENABLE_DJANGO_TENANTS else []) + [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "saas.middleware.RateLimitMiddleware",
    "config.domain_cookies.DomainFamilyCookieMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "config.mobile_api_auth.MobileApiAuthenticationMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "saas.middleware.InactivityLogoutMiddleware",
    "saas.middleware.SiteAvailabilityMiddleware",
    "config.input_guard.PlainTextInputGuardMiddleware",
    "saas.middleware.PanelSubdomainMiddleware",
    "saas.middleware.TenantMiddleware",
    "saas.middleware.TenantRequestContextMiddleware",
    "saas.middleware.AccountStatusMiddleware",
    "saas.middleware.SubscriptionRenewalPromptMiddleware",
    "saas.middleware.MigratedWorkshopProfileMiddleware",
    "config.friendly_errors.FriendlyErrorPageMiddleware",
    "repairs.security.PanelSecurityMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "config.security_headers.SecurityHeadersMiddleware",
    "config.cache_headers.IranFixitCacheHeaderMiddleware",
]

ROOT_URLCONF = "config.urls"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {
        "context_processors": [
            "django.template.context_processors.request",
            "django.contrib.auth.context_processors.auth",
            "django.contrib.messages.context_processors.messages",
            "repairs.context_processors.topbar_alerts",
            "repairs.context_processors.contextual_help",
            "repairs.context_processors.inventory_price_privacy",
            "repairs.context_processors.platform_announcements",
            "repairs.security.panel_security_context",
            "saas.context_processors.saas_context",
        ],
        "builtins": [
            "billing.templatetags.billing_extras",
            "repairs.templatetags.jalali",
        ],
    },
}]
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

LANGUAGE_CODE = "fa-ir"
TIME_ZONE = "Asia/Tehran"
USE_I18N = True
USE_TZ = True

if DB_ENGINE == "sqlite":
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3"}}
else:
    postgres_password = required_env("POSTGRES_PASSWORD")
    if IS_PRODUCTION and (
        len(postgres_password) < 16
        or any(marker in postgres_password.lower() for marker in ("replace-with", "change-me", "changeme"))
    ):
        raise ImproperlyConfigured("POSTGRES_PASSWORD must be a unique production password of at least 16 characters.")
    DATABASES = {
        "default": {
            "ENGINE": "django_tenants.postgresql_backend" if ENABLE_DJANGO_TENANTS else "django.db.backends.postgresql",
            "NAME": os.getenv("POSTGRES_DB", "mobile_repair"),
            "USER": os.getenv("POSTGRES_USER", "postgres"),
            "PASSWORD": postgres_password,
            "HOST": os.getenv("POSTGRES_HOST", "127.0.0.1"),
            "PORT": os.getenv("POSTGRES_PORT", "5432"),
            # ASGI may create one sync thread per concurrent request. Keeping
            # those connections alive can exhaust PostgreSQL long after the
            # request finished, especially on the 1 GB production host.
            "CONN_MAX_AGE": int(os.getenv("POSTGRES_CONN_MAX_AGE", "0")),
            "CONN_HEALTH_CHECKS": True,
        }
    }

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": (
            "django.contrib.staticfiles.storage.StaticFilesStorage"
            if DEBUG or RUNNING_TESTS
            else "whitenoise.storage.CompressedManifestStaticFilesStorage"
        )
    },
}
WHITENOISE_MAX_AGE = 31536000 if not DEBUG else 0

# SQLite is the standalone/local profile. It must not inherit a Docker-only
# Redis hostname from the shared .env file.
REDIS_URL = "" if DB_ENGINE == "sqlite" else os.getenv("REDIS_URL", "").strip()
if IS_PRODUCTION and not REDIS_URL:
    raise ImproperlyConfigured("REDIS_URL is required in production.")
if REDIS_URL:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": REDIS_URL,
        }
    }
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "iranfixit-local",
        }
    }

if REDIS_URL:
    CHANNEL_LAYERS = {
        "default": {
            "BACKEND": "channels_redis.core.RedisChannelLayer",
            "CONFIG": {
                "hosts": [REDIS_URL],
                "capacity": int(os.getenv("CHANNEL_CAPACITY", "1500")),
                "expiry": int(os.getenv("CHANNEL_EXPIRY", "60")),
            },
        }
    }
else:
    # Suitable for a single-process local/test environment only. Production
    # deployments must provide REDIS_URL so all workers share one channel layer.
    CHANNEL_LAYERS = {
        "default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}
    }

SECURITY_RATE_LIMITS = {
    "/login/": {"limit": int(os.getenv("RATE_LIMIT_LOGIN", "8")), "window": 600, "scope": "ip_identifier"},
    # The maintenance entrance is intentionally stricter and limited per IP,
    # not per supplied username, so rotating identifiers cannot bypass it.
    "/saas-admin/login/": {"limit": int(os.getenv("RATE_LIMIT_SUPERADMIN_LOGIN", "6")), "window": 600, "scope": "ip"},
    "/auth/otp/send/": {"limit": int(os.getenv("RATE_LIMIT_OTP_SEND", "10")), "window": 600, "scope": "ip_phone"},
    "/auth/otp/verify/": {"limit": int(os.getenv("RATE_LIMIT_OTP_VERIFY", "20")), "window": 600, "scope": "ip_phone"},
    "/api/v1/auth/otp/send/": {"limit": int(os.getenv("RATE_LIMIT_OTP_SEND", "10")), "window": 600, "scope": "ip_phone", "name": "api_otp_send", "fail_closed": True},
    "/api/v1/auth/otp/verify/": {"limit": int(os.getenv("RATE_LIMIT_OTP_VERIFY", "20")), "window": 600, "scope": "ip_phone", "name": "api_otp_verify", "fail_closed": True},
    "/api/v1/auth/token/": {"limit": 8, "window": 600, "scope": "ip_identifier", "name": "api_mobile_login", "fail_closed": True},
    "/api/v1/auth/token/refresh/": {"limit": 30, "window": 600, "scope": "ip", "name": "api_mobile_refresh", "fail_closed": True},
    "/api/v1/people/debtors/": {"limit": 30, "window": 300, "scope": "ip", "name": "api_debtors"},
    "/api/v1/finance/report/": {"limit": 60, "window": 300, "scope": "ip", "name": "api_financial_report"},
    "/api/v1/auth/captcha/": {"limit": int(os.getenv("RATE_LIMIT_PUBLIC_CAPTCHA", "30")), "window": 300, "scope": "ip", "methods": ["GET"], "name": "api_captcha"},
    "/api/v1/theft/reports/": {"limit": int(os.getenv("RATE_LIMIT_THEFT_API", "8")), "window": 600, "scope": "ip_phone", "name": "api_theft_register"},
    "/api/v1/auctions/": {"limit": int(os.getenv("RATE_LIMIT_AUCTION_API", "30")), "window": 300, "scope": "ip", "path_prefix": True, "methods": ["POST"], "name": "api_auction_write"},
    "/auth/captcha/": {"limit": int(os.getenv("RATE_LIMIT_PUBLIC_CAPTCHA", "30")), "window": 300, "scope": "ip", "methods": ["GET"], "name": "public_captcha"},
    "/repairs/map/reverse-geocode/": {"limit": int(os.getenv("RATE_LIMIT_MAP_REVERSE", "60")), "window": 300, "scope": "ip", "methods": ["GET"], "name": "map_reverse_geocode"},
    "/repairs/map/search/": {"limit": int(os.getenv("RATE_LIMIT_MAP_SEARCH", "40")), "window": 300, "scope": "ip", "methods": ["GET"], "name": "map_search"},
    "/api/imei/analyze/": {"limit": int(os.getenv("RATE_LIMIT_IMEI_ANALYZE", "30")), "window": 300, "scope": "ip", "methods": ["GET"], "name": "imei_analyze"},
    "/forgot-password/": {"limit": int(os.getenv("RATE_LIMIT_PASSWORD_RESET", "12")), "window": 600, "scope": "ip"},
    "/payment/start/": {"limit": int(os.getenv("RATE_LIMIT_PAYMENT_START", "20")), "window": 600, "scope": "ip", "path_prefix": True, "name": "payment_start"},
    "/pay/": {"limit": int(os.getenv("RATE_LIMIT_PERSONAL_PAYMENT", "12")), "window": 600, "scope": "ip", "path_prefix": True, "methods": ["GET", "POST"], "name": "personal_payment"},
    "/payment/callback/": {"limit": int(os.getenv("RATE_LIMIT_PAYMENT_CALLBACK", "90")), "window": 600, "scope": "ip", "path_prefix": True, "methods": ["GET", "POST"], "name": "payment_callback"},
    "/payment/personal/callback/": {"limit": int(os.getenv("RATE_LIMIT_PERSONAL_PAYMENT_CALLBACK", "90")), "window": 600, "scope": "ip", "path_prefix": True, "methods": ["GET", "POST"], "name": "personal_payment_callback"},
    "/theft-report/payment/": {"limit": int(os.getenv("RATE_LIMIT_THEFT_PAYMENT_CALLBACK", "60")), "window": 600, "scope": "ip", "path_prefix": True, "methods": ["GET", "POST"], "name": "theft_payment_callback"},
    "/catalog/invoices/": {"limit": int(os.getenv("RATE_LIMIT_PAYMENT_CALLBACK", "90")), "window": 600, "scope": "ip", "path_prefix": True, "methods": ["GET", "POST"], "name": "saas_payment_callback"},
    "/repairs/parts-market/chat/": {"limit": int(os.getenv("RATE_LIMIT_PART_CHAT", "90")), "window": 300, "scope": "ip_identifier", "path_prefix": True, "methods": ["POST"], "name": "part_chat"},
    "/tickets/": {"limit": int(os.getenv("RATE_LIMIT_SUPPORT_TICKETS", "45")), "window": 300, "scope": "ip_identifier", "path_prefix": True, "methods": ["POST"], "name": "support_tickets"},
    "/account/push/subscribe/": {"limit": 20, "window": 300, "scope": "ip_identifier", "methods": ["POST"], "name": "push_subscribe"},
    "/account/push/test/": {"limit": 6, "window": 300, "scope": "ip_identifier", "methods": ["POST"], "name": "push_test"},
}

# Pre-route-table gateway callbacks used to scan all tenant schemas when the
# shared callback route was missing. That compatibility path is expensive and
# externally triggerable, so production is fail-closed by default. Enable it
# only temporarily while migrating old pending transactions.
PAYMENT_CALLBACK_LEGACY_SCAN_ENABLED = env_bool(
    "PAYMENT_CALLBACK_LEGACY_SCAN_ENABLED",
    False,
)

IRANFIXIT_IDLE_LOGOUT_SECONDS = max(300, int(os.getenv("IRANFIXIT_IDLE_LOGOUT_SECONDS", "3600")))
MOBILE_API_ACCESS_TOKEN_SECONDS = int(os.getenv("MOBILE_API_ACCESS_TOKEN_SECONDS", "900"))
MOBILE_API_REFRESH_TOKEN_SECONDS = int(os.getenv("MOBILE_API_REFRESH_TOKEN_SECONDS", "2592000"))
LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/panel/"
CSRF_FAILURE_VIEW = "config.csrf.csrf_failure"
LOGOUT_REDIRECT_URL = "/"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

SECURE_SSL_REDIRECT = env_bool("DJANGO_SECURE_SSL_REDIRECT", IS_PRODUCTION)
SESSION_COOKIE_SECURE = env_bool("DJANGO_SESSION_COOKIE_SECURE", IS_PRODUCTION)
CSRF_COOKIE_SECURE = env_bool("DJANGO_CSRF_COOKIE_SECURE", IS_PRODUCTION)
SESSION_COOKIE_DOMAIN = os.getenv("DJANGO_SESSION_COOKIE_DOMAIN", "").strip() or None
CSRF_COOKIE_DOMAIN = os.getenv("DJANGO_CSRF_COOKIE_DOMAIN", "").strip() or SESSION_COOKIE_DOMAIN
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = False
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
SECURE_HSTS_SECONDS = int(os.getenv("DJANGO_SECURE_HSTS_SECONDS", "31536000" if IS_PRODUCTION else "0"))
SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool("DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS", IS_PRODUCTION)
SECURE_HSTS_PRELOAD = env_bool("DJANGO_SECURE_HSTS_PRELOAD", IS_PRODUCTION)
X_FRAME_OPTIONS = "DENY"
DATA_UPLOAD_MAX_MEMORY_SIZE = int(os.getenv("DJANGO_DATA_UPLOAD_MAX_MEMORY_SIZE", str(300 * 1024 * 1024)))
FILE_UPLOAD_MAX_MEMORY_SIZE = int(os.getenv("DJANGO_FILE_UPLOAD_MAX_MEMORY_SIZE", str(2 * 1024 * 1024)))
DATA_UPLOAD_MAX_NUMBER_FIELDS = int(os.getenv("DJANGO_DATA_UPLOAD_MAX_NUMBER_FIELDS", "1000"))
SSL_RENEWAL_WARNING_DAYS = int(os.getenv("SSL_RENEWAL_WARNING_DAYS", "30"))
DJANGO_BEHIND_PROXY = env_bool("DJANGO_BEHIND_PROXY", False)
TRUSTED_PROXY_CIDRS = [
    value.strip()
    for value in os.getenv("DJANGO_TRUSTED_PROXY_CIDRS", "").split(",")
    if value.strip()
]
if IS_PRODUCTION and DJANGO_BEHIND_PROXY and not TRUSTED_PROXY_CIDRS:
    raise ImproperlyConfigured(
        "DJANGO_TRUSTED_PROXY_CIDRS is required when DJANGO_BEHIND_PROXY=true in production."
    )
if DJANGO_BEHIND_PROXY:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_REDIRECT_EXEMPT = [r"^health/$"]

# Standards-based Web Push (works while the installed PWA/browser is in the background).
VAPID_PUBLIC_KEY = os.getenv("VAPID_PUBLIC_KEY", "").strip()
VAPID_PRIVATE_KEY = os.getenv("VAPID_PRIVATE_KEY", "").strip()
VAPID_CLAIMS_SUBJECT = os.getenv(
    "VAPID_CLAIMS_SUBJECT",
    f"mailto:support@{PUBLIC_DOMAIN}" if PUBLIC_DOMAIN else "mailto:support@localhost",
).strip()
WEB_PUSH_ENABLED = env_bool("WEB_PUSH_ENABLED", bool(VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY))
WEB_PUSH_ALLOWED_HOST_SUFFIXES = tuple(
    item.strip().lower() for item in os.getenv(
        "WEB_PUSH_ALLOWED_HOST_SUFFIXES",
        "fcm.googleapis.com,push.services.mozilla.com,updates.push.services.mozilla.com,web.push.apple.com,notify.windows.com",
    ).split(",") if item.strip()
)

IMEI_TAC_LOOKUP_TOKEN = os.getenv("IMEI_TAC_LOOKUP_TOKEN", "")
IMEI_TAC_SQLITE_FILE = os.getenv(
    "IMEI_TAC_SQLITE_FILE",
    str(BASE_DIR / "repairs" / "data" / "tac_catalog.db"),
)
IMEI_TAC_LOOKUP_TIMEOUT = int(os.getenv("IMEI_TAC_LOOKUP_TIMEOUT", "4"))
IMEI_TAC_LOOKUP_ATTEMPTS = max(1, min(5, int(os.getenv("IMEI_TAC_LOOKUP_ATTEMPTS", "3"))))
IMEI_TAC_BACKOFF_BASE_SECONDS = max(0.1, min(3.0, float(os.getenv("IMEI_TAC_BACKOFF_BASE_SECONDS", "0.35"))))
IMEI_TAC_TOTAL_TIMEOUT_SECONDS = max(3.0, min(20.0, float(os.getenv("IMEI_TAC_TOTAL_TIMEOUT_SECONDS", "10"))))
IMEI_L1_CACHE_SECONDS = max(30, int(os.getenv("IMEI_L1_CACHE_SECONDS", "300")))
IMEI_L2_CACHE_SECONDS = max(300, int(os.getenv("IMEI_L2_CACHE_SECONDS", "604800")))
IMEI_VALIDATE_LUHN = env_bool("IMEI_VALIDATE_LUHN", True)
IMEI_TAC_LOOKUP_URL = os.getenv("IMEI_TAC_LOOKUP_URL", "").strip()
# The public alpha.imeicheck.com endpoint is protected by an interactive
# Cloudflare challenge and is therefore unsuitable for unattended server calls.
# Keep it disabled unless the operator explicitly opts in; the recommended
# configuration is IMEI_TAC_LOOKUP_TOKEN or a private provider URL.
IMEI_TAC_ALLOW_PUBLIC_CAPTCHA_ENDPOINT = env_bool(
    "IMEI_TAC_ALLOW_PUBLIC_CAPTCHA_ENDPOINT", False
)
# Optional provider chain separated by ``||``. The first valid brand/model wins.
# This keeps the legacy single URL compatible while allowing a paid/backup API
# to be configured without code changes.
IMEI_TAC_LOOKUP_URLS = tuple(
    item.strip()
    for item in os.getenv("IMEI_TAC_LOOKUP_URLS", IMEI_TAC_LOOKUP_URL).split("||")
    if item.strip()
)
IMEI_TAC_LOOKUP_AUTH_HEADER = os.getenv("IMEI_TAC_LOOKUP_AUTH_HEADER", "Authorization").strip()
IMEI_TAC_LOOKUP_AUTH_SCHEME = os.getenv("IMEI_TAC_LOOKUP_AUTH_SCHEME", "Bearer").strip()

# Environment values override database SMS credentials.
SMS_API_USERNAME = os.getenv("SMS_API_USERNAME", "")
SMS_API_SECRET = os.getenv("SMS_API_SECRET", "")
SMS_API_KEY = os.getenv("SMS_API_KEY", "")

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

FILE_LOGGING_ENABLED = env_bool("DJANGO_FILE_LOGGING", False)
LOG_HANDLERS = {
    "console": {"class": "logging.StreamHandler", "formatter": "verbose", "filters": ["tenant_context"]},
}
APP_HANDLER_NAMES = ["console"]
if FILE_LOGGING_ENABLED:
    LOG_HANDLERS.update({
        "file": {"class": "logging.handlers.RotatingFileHandler", "filename": BASE_DIR / "iranfixit.log", "maxBytes": 5_000_000, "backupCount": 3, "formatter": "verbose", "filters": ["tenant_context"]},
        "tenant_file": {"class": "logging.handlers.RotatingFileHandler", "filename": BASE_DIR / "tenant_activity.log", "maxBytes": 5_000_000, "backupCount": 5, "formatter": "tenant", "filters": ["tenant_context"]},
    })
    APP_HANDLER_NAMES.extend(["file", "tenant_file"])

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"tenant_context": {"()": "saas.logging_utils.TenantContextFilter"}},
    "formatters": {
        "verbose": {"format": "{levelname} {asctime} {name} schema={schema_name} org={organization_id} user={user_id} request={request_id} path={request_path} {message}", "style": "{"},
        "tenant": {"format": "{asctime} level={levelname} logger={name} schema={schema_name} org={organization_id} user={user_id} request={request_id} path={request_path} msg={message}", "style": "{"},
    },
    "handlers": LOG_HANDLERS,
    "loggers": {
        "django": {"handlers": APP_HANDLER_NAMES, "level": os.getenv("DJANGO_LOG_LEVEL", "INFO"), "propagate": False},
        "repairs": {"handlers": APP_HANDLER_NAMES, "level": os.getenv("APP_LOG_LEVEL", "INFO"), "propagate": False},
        "saas": {"handlers": APP_HANDLER_NAMES, "level": os.getenv("APP_LOG_LEVEL", "INFO"), "propagate": False},
    },
}
