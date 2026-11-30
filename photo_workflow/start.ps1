param([switch]$Gpu)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
if (-not (Test-Path -LiteralPath '.env')) { Copy-Item -LiteralPath '.env.example' -Destination '.env' }
foreach ($folder in @('input', 'output')) {
    if (-not (Test-Path -LiteralPath $folder)) { New-Item -ItemType Directory -Path $folder | Out-Null }
}
docker info --format '{{.ServerVersion}}'
if ($LASTEXITCODE -ne 0) { throw 'Start Docker Desktop first, then run this script again.' }
$composeArguments = @('compose', '-f', 'compose.yaml')
if ($Gpu) { $composeArguments += @('-f', 'compose.gpu.yaml') }
& docker @composeArguments up --build -d
if ($LASTEXITCODE -ne 0) { throw 'Docker did not start successfully. Review the error above.' }
Write-Host 'Photo Desk: http://127.0.0.1:8787 (or WORKFLOW_PORT from .env)'
Write-Host 'The workspace starts empty. Importing, scanning and matching are manual actions.'
