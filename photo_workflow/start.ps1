param([switch]$Gpu)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
if (-not (Test-Path -LiteralPath '.env')) { Copy-Item -LiteralPath '.env.example' -Destination '.env' }
foreach ($folder in @('input', 'output')) {
    if (-not (Test-Path -LiteralPath $folder)) { New-Item -ItemType Directory -Path $folder | Out-Null }
}
docker info --format '{{.ServerVersion}}'
if ($LASTEXITCODE -ne 0) { throw 'Start Docker Desktop first, then run this script again.' }
$composeArguments = @('compose', '--env-file', '.env', '-f', 'compose.yaml')
if (Test-Path -LiteralPath '.host/mounts.json') { $composeArguments += @('-f', '.host/mounts.json') }
if ($Gpu) { Write-Host 'YuNet + SFace uses the local CPU; the GPU flag is no longer required.' }
& docker @composeArguments up --build -d
if ($LASTEXITCODE -ne 0) { throw 'Docker did not start successfully. Review the error above.' }
Write-Host 'Photo Desk: http://127.0.0.1:8787 (or WORKFLOW_PORT from .env)'
$pythonHost = Join-Path (Split-Path -Parent $PSScriptRoot) 'venv/Scripts/pythonw.exe'
if (-not (Test-Path -LiteralPath $pythonHost)) { $pythonHost = (Get-Command pythonw.exe -ErrorAction Stop).Source }
$pickerAvailable = $false
$folderHealth = $null
try { $folderHealth = Invoke-RestMethod 'http://127.0.0.1:8786/health' -TimeoutSec 2 } catch { }
$pickerAvailable = $folderHealth.available -and $folderHealth.version -ge 2
if ($folderHealth.available -and -not $pickerAvailable) {
    $listener = Get-NetTCPConnection -LocalPort 8786 -State Listen -ErrorAction Stop | Select-Object -First 1
    $helper = Get-CimInstance Win32_Process -Filter "ProcessId=$($listener.OwningProcess)"
    $launcher = Get-CimInstance Win32_Process -Filter "ProcessId=$($helper.ParentProcessId)"
    $modulePattern = '-m\s+photo_workflow\.host_bridge(?:\s|$)'
    $workspacePattern = [regex]::Escape((Split-Path -Parent $PSScriptRoot))
    $ownedHelper = $helper.CommandLine -match $modulePattern -and (
        $helper.CommandLine -match $workspacePattern -or
        ($launcher.CommandLine -match $modulePattern -and $launcher.CommandLine -match $workspacePattern))
    if (-not $ownedHelper) { throw 'Another folder helper is using port 8786. Close that Photo Desk instance, then retry.' }
    Get-CimInstance Win32_Process -Filter "ParentProcessId=$($helper.ProcessId)" | Where-Object {
        $_.Name -eq 'powershell.exe' -and $_.CommandLine -match '-EncodedCommand'
    } | ForEach-Object { Stop-Process -Id $_.ProcessId -ErrorAction SilentlyContinue }
    Stop-Process -Id $helper.ProcessId -ErrorAction SilentlyContinue
}
if (-not $pickerAvailable) {
    Start-Process -FilePath $pythonHost -ArgumentList @('-m', 'photo_workflow.host_bridge', '--root', ('"' + $PSScriptRoot + '"')) -WorkingDirectory (Split-Path -Parent $PSScriptRoot) -WindowStyle Hidden
}
Write-Host 'Choose website ZIPs, then choose a photo folder for each detected school. Nothing is imported on startup.'
