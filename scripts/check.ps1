<#
  Every check that must pass before a commit. CI runs the same script.
  Usage:  .\scripts\check.ps1              all checks
          .\scripts\check.ps1 -SkipAudit   without the dependency audit, which needs the internet
  Uses the active Python environment, or .venv if there is one.
#>
param([switch]$SkipAudit)

$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)
$python = "python"
foreach ($candidate in @(".venv/Scripts/python.exe", ".venv/bin/python")) {
    if (Test-Path $candidate) { $python = (Resolve-Path $candidate).Path }
}

function Invoke-Step([string]$Name, [string[]]$Arguments) {
    Write-Host "==> $Name" -ForegroundColor Cyan
    & $python @Arguments
    if ($LASTEXITCODE -ne 0) {
        Write-Host "FAILED: $Name" -ForegroundColor Red
        exit 1
    }
}

Invoke-Step "Formatting" @("-m", "ruff", "format", "--check", ".")
Invoke-Step "Lint" @("-m", "ruff", "check", ".")
Invoke-Step "Types" @("-m", "mypy")
Invoke-Step "Security lint" @("-m", "bandit", "-q", "-c", "pyproject.toml", "-r", "apps", "config")
Invoke-Step "Migrations match the models" @("manage.py", "makemigrations", "--check", "--dry-run", "--settings", "config.settings.test")

# Django's deployment checks, against the production settings with throwaway values.
$saved = @{}
$production = @{
    DJANGO_SECRET_KEY    = (& $python -c "import secrets; print(secrets.token_urlsafe(64))")
    DJANGO_ALLOWED_HOSTS = "check.example"
    DATABASE_URL         = "sqlite:///:memory:"
    REDIS_URL            = "redis://localhost:6379/0"
}
foreach ($name in $production.Keys) {
    $saved[$name] = [Environment]::GetEnvironmentVariable($name)
    [Environment]::SetEnvironmentVariable($name, $production[$name])
}
try {
    Invoke-Step "Production settings" @("manage.py", "check", "--deploy", "--fail-level", "WARNING", "--settings", "config.settings.prod")
}
finally {
    foreach ($name in $production.Keys) {
        if ($null -eq $saved[$name]) { Remove-Item "Env:$name" -ErrorAction SilentlyContinue }
        else { [Environment]::SetEnvironmentVariable($name, $saved[$name]) }
    }
}

Invoke-Step "Tests" @("-m", "pytest", "-q", "--cov", "--cov-report=term-missing:skip-covered")
if (-not $SkipAudit) {
    Invoke-Step "Known vulnerabilities" @("-m", "pip_audit", "-r", "requirements/base.lock", "--require-hashes", "--disable-pip", "--progress-spinner", "off")
}
Write-Host "All checks passed." -ForegroundColor Green
