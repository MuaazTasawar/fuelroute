<#
  Creates or updates the server, then puts the current code on it. Safe to run again at any time.
  Needs: Terraform, an AWS CLI profile, and the OpenSSH client that comes with Windows.

    .\deploy\deploy.ps1 -AwsProfile myprofile                         host name made from the server's address
    .\deploy\deploy.ps1 -AwsProfile myprofile -Domain api.example.com   your own domain, already pointing there
    .\deploy\deploy.ps1 -AwsProfile myprofile -Destroy                deletes the server and all that belongs to it

  Terraform shows what it will change and asks before it does. -Yes skips the question.
#>
param(
    [Parameter(Mandatory)][string]$AwsProfile,
    [string]$Domain,
    [switch]$Destroy,
    [switch]$Yes
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$terraform = Join-Path $PSScriptRoot "terraform"
$key = Join-Path $HOME ".ssh/fuelroute"

function Assert-Success([string]$Step) {
    if ($LASTEXITCODE -ne 0) { throw "$Step failed (exit code $LASTEXITCODE)" }
}

# This key opens this one server. It stays on this computer.
if (-not (Test-Path $key)) {
    New-Item -ItemType Directory -Force (Split-Path $key) | Out-Null
    cmd /c "ssh-keygen -q -t ed25519 -C fuelroute -N `"`" -f `"$key`""
    Assert-Success "ssh-keygen"
}

$env:TF_VAR_profile = $AwsProfile
$env:TF_VAR_ssh_public_key = (Get-Content "$key.pub" -Raw).Trim()
# Only this address may use SSH. If yours changed, running this script lets the new one in.
$env:TF_VAR_ssh_from = (Invoke-RestMethod "https://checkip.amazonaws.com").Trim() + "/32"

terraform "-chdir=$terraform" init -input=false | Out-Null
Assert-Success "terraform init"
$confirm = @()
if ($Yes) { $confirm = @("-auto-approve") }
if ($Destroy) {
    terraform "-chdir=$terraform" destroy @confirm
    Assert-Success "terraform destroy"
    return
}
terraform "-chdir=$terraform" apply @confirm
Assert-Success "terraform apply"
$address = terraform "-chdir=$terraform" output -raw address
if (-not $Domain) { $Domain = terraform "-chdir=$terraform" output -raw host_name }

$knownHosts = Join-Path $terraform "known_hosts"
$options = @("-i", $key, "-o", "UserKnownHostsFile=$knownHosts", "-o", "StrictHostKeyChecking=accept-new", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15")
$server = "ubuntu@$address"

Write-Host "==> Waiting for the server" -ForegroundColor Cyan
for ($try = 1; ; $try++) {
    ssh @options $server "cloud-init status --wait > /dev/null; test -d /opt/fuelroute && docker version > /dev/null"
    if ($LASTEXITCODE -eq 0) { break }
    if ($try -ge 30) { throw "The server did not become ready" }
    Start-Sleep -Seconds 10
}

# Packs the files as git sees them now, ignored ones left out. A separate index leaves the real one alone.
$archive = Join-Path ([IO.Path]::GetTempPath()) "fuelroute-$PID.tar.gz"
$env:GIT_INDEX_FILE = Join-Path ([IO.Path]::GetTempPath()) "fuelroute-$PID.index"
try {
    git -C $root -c core.safecrlf=false add --all
    Assert-Success "git add"
    $tree = git -C $root write-tree
    Assert-Success "git write-tree"
    git -C $root archive --format=tar.gz -o $archive $tree
    Assert-Success "git archive"
    $version = $tree.Substring(0, 12)

    Write-Host "==> Version $version to $Domain" -ForegroundColor Cyan
    scp -q @options $archive "${server}:/tmp/release.tar.gz"
    Assert-Success "scp"
}
finally {
    Remove-Item $env:GIT_INDEX_FILE, $archive -ErrorAction SilentlyContinue
    Remove-Item Env:GIT_INDEX_FILE
}
ssh @options $server "mkdir -p /opt/fuelroute/releases/$version && tar -xzf /tmp/release.tar.gz -C /opt/fuelroute/releases/$version && rm /tmp/release.tar.gz && bash /opt/fuelroute/releases/$version/deploy/release.sh $version $Domain"
Assert-Success "release"

Write-Host "==> Checking https://$Domain" -ForegroundColor Cyan
for ($try = 1; ; $try++) {
    try {
        $ready = Invoke-RestMethod "https://$Domain/api/v1/health/ready/" -TimeoutSec 15
        break
    }
    catch {
        # The first certificate takes a moment.
        if ($try -ge 12) { throw }
        Start-Sleep -Seconds 5
    }
}
if ($ready.status -ne "ok") { throw "Not ready: $($ready | ConvertTo-Json -Compress)" }
Write-Host "Live: https://$Domain" -ForegroundColor Green
