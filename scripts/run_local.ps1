[CmdletBinding()]
param(
    [ValidateRange(1024, 65535)]
    [int]$Port = 8000,
    [switch]$Setup,
    [switch]$NoWorker
)

$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$venvPath = Join-Path $projectRoot ".venv"
$pythonPath = Join-Path $venvPath "Scripts\python.exe"
$createdVenv = $false

Push-Location $projectRoot
try {
    if (-not (Test-Path -LiteralPath $pythonPath)) {
        Write-Host "Creating the local Python environment..."
        & py -3.12 -m venv $venvPath
        if ($LASTEXITCODE -ne 0) { throw "Python 3.12 could not create .venv." }
        $createdVenv = $true
    }

    if ($createdVenv -or $Setup) {
        Write-Host "Installing project requirements..."
        & $pythonPath -m pip install --disable-pip-version-check -r requirements.txt
        if ($LASTEXITCODE -ne 0) { throw "Installing requirements failed." }
    }

    # Explicit process variables override production/Docker values in .env.
    $env:DJANGO_ENV = "development"
    $env:DJANGO_DEBUG = "true"
    $env:IRANFIXIT_LOCAL_STANDALONE = "true"
    $env:DB_ENGINE = "sqlite"
    $env:ENABLE_DJANGO_TENANTS = "false"
    $env:DJANGO_SECURE_SSL_REDIRECT = "false"
    $env:DJANGO_SESSION_COOKIE_SECURE = "false"
    $env:DJANGO_CSRF_COOKIE_SECURE = "false"
    $env:DJANGO_ALLOWED_HOSTS = "127.0.0.1,localhost,testserver"
    $env:DJANGO_CSRF_TRUSTED_ORIGINS = "http://127.0.0.1:$Port,http://localhost:$Port"
    if (-not $env:DJANGO_SECRET_KEY) {
        $env:DJANGO_SECRET_KEY = "iranfixit-local-development-secret-key-only-2026-never-production"
    }

    $dbPath = Join-Path $projectRoot "db.sqlite3"
    if ($Setup -or -not (Test-Path -LiteralPath $dbPath)) {
        Write-Host "Preparing the local SQLite database (one-time/setup mode)..."
        & $pythonPath manage.py migrate --noinput
        if ($LASTEXITCODE -ne 0) { throw "Local database migration failed." }
    }
    else {
        Write-Host "Skipping migrations for fast startup. Use -Setup after an upgrade that adds migrations."
    }

    $worker = $null
    if (-not $NoWorker) {
        $logDirectory = Join-Path $projectRoot ".local-logs"
        New-Item -ItemType Directory -Path $logDirectory -Force | Out-Null
        $worker = Start-Process `
            -FilePath $pythonPath `
            -ArgumentList @("manage.py", "run_local_worker", "--interval", "30") `
            -WorkingDirectory $projectRoot `
            -WindowStyle Hidden `
            -RedirectStandardOutput (Join-Path $logDirectory "worker.out.log") `
            -RedirectStandardError (Join-Path $logDirectory "worker.error.log") `
            -PassThru
        Write-Host "Safe local worker started (PID $($worker.Id), SMS dry-run)."
    }

    Write-Host "IranFixit is available at http://127.0.0.1:$Port/"
    Write-Host "Press Ctrl+C to stop the web server and its local worker."
    try {
        & $pythonPath manage.py runserver "127.0.0.1:$Port"
    }
    finally {
        if ($worker -and -not $worker.HasExited) {
            Stop-Process -Id $worker.Id -Force
            Write-Host "Local worker stopped."
        }
    }
}
finally {
    Pop-Location
}
