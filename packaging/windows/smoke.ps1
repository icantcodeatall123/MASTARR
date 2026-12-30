# Installs a freshly built Mastarr silently, checks that it starts and closes, installs it again over itself the way an
# update does, and uninstalls it. For GitHub's machines: it uses this account's real install folder.
param([Parameter(Mandatory)][string]$Setup, [Parameter(Mandatory)][string]$Version)
$ErrorActionPreference = "Stop"
$app = "$env:LOCALAPPDATA\Programs\Mastarr"
if (Test-Path $app) { throw "Mastarr is installed here already: this is only for a clean machine" }

function Start-AndWait([string]$file, [string[]]$arguments, [int]$seconds) {
    $process = Start-Process $file $arguments -PassThru
    if (-not $process.WaitForExit($seconds * 1000)) { throw "$file is still running after $seconds seconds" }
    if ($process.ExitCode -ne 0) { throw "$file ended with $($process.ExitCode)" }
}

function Wait-Server([int]$seconds) {
    $end = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $end) {
        try { return Invoke-RestMethod "http://localhost:5656/api/v1/auth/status" -TimeoutSec 5 } catch { Start-Sleep -Milliseconds 500 }
    }
    Get-ChildItem "$env:LOCALAPPDATA\Mastarr\data" -Recurse -Include *.log, *.txt -ErrorAction SilentlyContinue | ForEach-Object { Write-Host "--- $_"; Get-Content $_ -Tail 40 }
    throw "Mastarr didn't answer within $seconds seconds"
}

function Wait-Closed([int]$seconds) {
    $end = (Get-Date).AddSeconds($seconds)
    while (Get-Process Mastarr, mastarr-server -ErrorAction SilentlyContinue) {
        if ((Get-Date) -gt $end) { throw "Mastarr is still running after $seconds seconds" }
        Start-Sleep -Milliseconds 300
    }
}

$silent = "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/LOG=$env:TEMP\mastarr-setup.log"
Write-Host "== Install"
Start-AndWait $Setup $silent 300
if ((Get-Item "$app\Mastarr.exe").VersionInfo.ProductVersion -ne $Version) { throw "The app says it's $((Get-Item "$app\Mastarr.exe").VersionInfo.ProductVersion)" }

Write-Host "== Start"
Start-Process "$app\Mastarr.exe" "--tray"
$status = Wait-Server 90
if (-not $status.setup_required) { throw "A new install should ask for setup" }
$page = Invoke-WebRequest "http://localhost:5656/" -UseBasicParsing
if ($page.Content -notmatch 'id="root"') { throw "The UI isn't served" }

Write-Host "== Update over the running app"
Start-AndWait $Setup ($silent + "/UPDATE=1", "/TRAY=1") 300
Wait-Server 90 | Out-Null

Write-Host "== Quit"
Start-AndWait "$app\Mastarr.exe" "--quit" 40
Wait-Closed 20

Write-Host "== Uninstall"
Start-AndWait "$app\unins000.exe" @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART") 120
Start-Sleep 3
if (Test-Path "$app\Mastarr.exe") { throw "The uninstaller left Mastarr.exe" }
if (-not (Test-Path "$env:LOCALAPPDATA\Mastarr\data\mastarr.db")) { throw "Uninstalling silently deleted the library" }
Write-Host "All good"
