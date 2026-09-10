param(
    [Parameter(Mandatory = $true)]
    [string]$ServerIp,
    [string]$User = "root"
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$sshTarget = "${User}@${ServerIp}"

Write-Host "Creating the application directory on the server..."
& ssh $sshTarget "mkdir -p /opt/travel-parser"
if ($LASTEXITCODE -ne 0) { throw "Unable to connect to the server." }

Push-Location $projectRoot
try {
    # Secrets and runtime artefacts are deliberately excluded: configure them on the VPS.
    & scp -r travel_parser deploy "${sshTarget}:/opt/travel-parser/"
    if ($LASTEXITCODE -ne 0) { throw "Unable to upload application directories." }

    & scp main.py pyproject.toml README.md mappings.yaml config.example.yaml .env.example "${sshTarget}:/opt/travel-parser/"
    if ($LASTEXITCODE -ne 0) { throw "Unable to upload application files." }
}
finally {
    Pop-Location
}

Write-Host "Upload complete. Continue with step 3 in DEPLOYMENT.md."
