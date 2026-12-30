# Builds Mastarr for Windows into dist\windows: the UI, the server, the app around it and (with Inno Setup) the
# installer. GitHub Actions runs it for every push to main (.github/workflows/release.yml); it works on a PC too:
#
#   packaging\windows\build.ps1 -Version 0.2.0.1 -Python backend\.venv\Scripts\python.exe
#
# Needs Python 3.12+ with the backend's dependencies and PyInstaller, Node 22 and Rust; 7-Zip and Inno Setup are used
# when they are installed, and -Release makes them required.
param(
    [string]$Version = "0.2.0.0",
    [string]$Repository = "",
    [string]$Python = "python",
    [switch]$SkipUi,
    [switch]$Release
)
$ErrorActionPreference = "Stop"
$root = (Resolve-Path "$PSScriptRoot\..\..").Path
$dist = "$root\dist\windows"
$work = "$dist\work"
$app = "$dist\app"

function Invoke-Step([string]$name, [scriptblock]$body) {
    Write-Host "== $name"
    $global:LASTEXITCODE = 0
    & $body
    if ($LASTEXITCODE -ne 0) { throw "$name failed ($LASTEXITCODE)" }
}

foreach ($folder in $work, $app) {
    if (Test-Path $folder) { Remove-Item -Recurse -Force $folder }
    New-Item -ItemType Directory -Force $folder | Out-Null
}
@{ version = $Version; repository = $Repository } | ConvertTo-Json | Set-Content -Encoding utf8NoBOM "$work\build.json"

$sevenZip = "$env:ProgramFiles\7-Zip"
if (Test-Path "$sevenZip\7z.exe") {
    New-Item -ItemType Directory -Force "$work\tools" | Out-Null
    Copy-Item "$sevenZip\7z.exe", "$sevenZip\7z.dll" "$work\tools"
    Copy-Item "$sevenZip\License.txt" "$work\tools\7-Zip-License.txt"
} elseif ($Release) { throw "7-Zip isn't installed" } else { Write-Warning "No 7-Zip here: this build can't unpack RAR downloads" }

if (-not $SkipUi) {
    Push-Location "$root\frontend"
    try {
        Invoke-Step "UI packages" { npm ci --no-audit --no-fund }
        Invoke-Step "UI" { npm run build }
    } finally { Pop-Location }
}

$env:MASTARR_BUILD_DIR = $work
Invoke-Step "Server" { & $Python -m PyInstaller --noconfirm --log-level WARN --distpath $app --workpath "$work\pyinstaller" "$PSScriptRoot\mastarr-server.spec" }

$env:MASTARR_VERSION = $Version
Invoke-Step "App" { cargo build --release --locked --manifest-path "$root\desktop\Cargo.toml" }
Copy-Item "$root\desktop\target\release\Mastarr.exe" $app
Copy-Item "$root\frontend\public\icon-192.png" "$app\mastarr.png"
Copy-Item "$root\LICENSE" "$app\LICENSE.txt"
Copy-Item "$root\CREDITS.md" "$app\CREDITS.md"

$iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe", "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($iscc) {
    if (-not (Test-Path "$work\MicrosoftEdgeWebview2Setup.exe")) {
        Invoke-WebRequest "https://go.microsoft.com/fwlink/p/?LinkId=2124703" -OutFile "$work\MicrosoftEdgeWebview2Setup.exe"
        $signature = Get-AuthenticodeSignature "$work\MicrosoftEdgeWebview2Setup.exe"
        if ($signature.Status -ne "Valid" -or $signature.SignerCertificate.Subject -notmatch "O=Microsoft Corporation") { throw "The WebView2 installer isn't signed by Microsoft" }
    }
    Invoke-Step "Installer" { & $iscc /Qp "/DVersion=$Version" "/DApp=$app" "/DWork=$work" "/O$dist" "$PSScriptRoot\mastarr.iss" }
    Get-ChildItem "$dist\Mastarr-Setup-$Version.exe"
} elseif ($Release) { throw "Inno Setup isn't installed" } else { Write-Warning "No Inno Setup here: $app is ready, without an installer" }
