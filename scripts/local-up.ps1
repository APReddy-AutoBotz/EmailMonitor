<#
.SYNOPSIS
  Start the EmailMonitor Compose stack on this Windows PC (Docker Desktop + WSL2).
.DESCRIPTION
  Creates deploy/compose/.env with random local passwords on first run (never
  committed), checks that the egress allowlist matches the approved sources, then
  starts the `local` profile. Nothing is published on a host port; the only
  container that can reach the internet is egress-proxy, and only on HTTPS to the
  hosts in deploy/compose/egress-proxy/allowlist.txt.
.PARAMETER Down
  Stop the stack (data volumes are kept).
.PARAMETER Verify
  After starting, run the egress acceptance check (scripts/deploy/egress_acceptance.py)
  in a separate test project. It makes one request to Europe PMC through the proxy.
#>
param([switch]$Down, [switch]$Verify)
# Native commands (docker) write progress to stderr; rely on $LASTEXITCODE checks instead.
$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
$compose = Join-Path $root 'deploy\compose'
$envFile = Join-Path $compose '.env'

docker version --format '{{.Server.Version}}' | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Docker Desktop is not running.' }

if ($Down) {
  docker compose --project-directory $compose --env-file $envFile --env-file (Join-Path $compose 'local.env') --profile local down
  exit $LASTEXITCODE
}

if (-not (Test-Path $envFile)) {
  function New-Secret { -join ((1..32) | ForEach-Object { '{0:x}' -f (Get-Random -Maximum 16) }) }
  @(
    "EM_POSTGRES_PASSWORD=local-$(New-Secret)",
    "EM_RABBITMQ_PASSWORD=local-$(New-Secret)"
  ) | Set-Content -Path $envFile -Encoding ascii
  Write-Host "Created $envFile with random local passwords (not committed)."
}

$python = Join-Path $root 'services\backend\.venv\Scripts\python.exe'
if (-not (Test-Path $python)) { $python = 'python' }
& $python (Join-Path $root 'scripts\deploy\generate_egress_allowlist.py') --check
if ($LASTEXITCODE -ne 0) { throw 'Egress allowlist is out of date; run scripts/deploy/generate_egress_allowlist.py and review the change.' }

docker compose --project-directory $compose --env-file $envFile --env-file (Join-Path $compose 'local.env') --profile local up -d --build
if ($LASTEXITCODE -ne 0) { throw 'docker compose up failed.' }
docker compose --project-directory $compose --env-file $envFile --profile local ps

if ($Verify) {
  & $python (Join-Path $root 'scripts\deploy\egress_acceptance.py')
  exit $LASTEXITCODE
}
