[CmdletBinding()]
param(
    [ValidateRange(1024, 65535)]
    [int]$Port = 8083,
    [string]$DatabaseName = "iranfixit_prod_20260830_local",
    [string]$DatabasePassword = ""
)

$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$pythonPath = Join-Path $projectRoot ".venv\Scripts\python.exe"

if (-not (Test-Path -LiteralPath $pythonPath)) {
    throw "Local Python environment is missing. Run .\scripts\run_local.ps1 -Setup once."
}

if (-not $DatabasePassword) {
    $DatabasePassword = $env:IRANFIXIT_LOCAL_DB_PASSWORD
}
if (-not $DatabasePassword) {
    # Password of the developer-only PostgreSQL instance on this computer.
    $DatabasePassword = "postgres"
}

Push-Location $projectRoot
try {
    # Production data, development runtime: never use production hosts or services.
    $env:DJANGO_ENV = "development"
    $env:DJANGO_DEBUG = "true"
    $env:IRANFIXIT_LOCAL_STANDALONE = "false"
    $env:DB_ENGINE = "postgres"
    $env:ENABLE_DJANGO_TENANTS = "true"
    $env:POSTGRES_DB = $DatabaseName
    $env:POSTGRES_USER = "postgres"
    $env:POSTGRES_PASSWORD = $DatabasePassword
    $env:POSTGRES_HOST = "127.0.0.1"
    $env:POSTGRES_PORT = "5432"
    $env:POSTGRES_CONN_MAX_AGE = "0"
    $env:REDIS_URL = ""

    $env:DJANGO_SECURE_SSL_REDIRECT = "false"
    $env:DJANGO_SESSION_COOKIE_SECURE = "false"
    $env:DJANGO_CSRF_COOKIE_SECURE = "false"
    $env:DJANGO_ALLOWED_HOSTS = "127.0.0.1,localhost,.localhost,testserver"
    $env:DJANGO_CSRF_TRUSTED_ORIGINS = "http://127.0.0.1:$Port,http://localhost:$Port"
    $env:PUBLIC_DOMAIN = "127.0.0.1"
    $env:PUBLIC_DOMAIN_ALIASES = "localhost"
    $env:PUBLIC_SITE_URL = "http://127.0.0.1:$Port"
    $env:PAYMENT_PUBLIC_SITE_URL = "http://127.0.0.1:$Port"
    $env:PANEL_SUBDOMAIN_ENABLED = "false"
    $env:EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    $env:FINANCIAL_BACKUP_EMAIL_ENABLED = "false"
    $env:SMS_API_USERNAME = ""
    $env:SMS_API_SECRET = ""
    $env:SMS_API_KEY = ""

    if (-not $env:DJANGO_SECRET_KEY) {
        $env:DJANGO_SECRET_KEY = "iranfixit-restored-server-database-local-only-secret-20260830"
    }

    Write-Host "Checking the restored database without running migrations..."
    & $pythonPath manage.py check
    if ($LASTEXITCODE -ne 0) { throw "Django system check failed." }

    Write-Host "IranFixit server snapshot is available at http://127.0.0.1:$Port/"
    Write-Host "No worker is started and no migrations are run. Press Ctrl+C to stop."
    & $pythonPath manage.py runserver "127.0.0.1:$Port" --noreload
}
finally {
    Pop-Location
}
