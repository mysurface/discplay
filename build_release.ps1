# build_release.ps1 - build DiscPlay.exe (PyInstaller --onedir) and package release\discplay_v<VERSION>.zip
#
# Usage (from the repo folder):
#   .\build_release.ps1
#
# The zip contains DiscPlay.exe, _internal\ (bundled Python + libraries), ui\ (host page + theme packs),
# VERSION, README.md and LICENSE. It never contains cache\, .dev.var, .env, .venv or __pycache__.
# Users unzip it anywhere and double-click DiscPlay.exe. New theme packs can be dropped into ui\themes\.

$ErrorActionPreference = 'Stop'
Set-Location -Path $PSScriptRoot

$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) { throw "Missing $python (create the .venv first)" }

$version = (Get-Content -Path 'VERSION' -Raw).Trim()
if (-not $version) { throw 'VERSION is empty' }
$zipName = "discplay_v$version.zip"
$zipPath = Join-Path $PSScriptRoot "release\$zipName"
Write-Host "Building DiscPlay $version ..."

# 1. Clean previous build output and the previous zip for this version
foreach ($p in @('build', 'dist\DiscPlay', 'DiscPlay.spec')) {
    if (Test-Path $p) { Remove-Item -Path $p -Recurse -Force }
}
if (Test-Path $zipPath) { Remove-Item -Path $zipPath -Force }

# 2. App icon: reuse assets\discplay.ico, otherwise draw the tray-icon design once
$icon = Join-Path $PSScriptRoot 'assets\discplay.ico'
if (-not (Test-Path $icon)) {
    New-Item -ItemType Directory -Force -Path (Split-Path $icon) | Out-Null
    $iconPy = @'
import sys
from PIL import Image, ImageDraw
out = sys.argv[1]
sizes = [16, 24, 32, 48, 64, 128, 256]
frames = []
for s in sizes:
    k = 8  # supersample for smooth edges
    n = s * k
    im = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    u = n / 32.0
    d.ellipse([1*u, 1*u, 31*u, 31*u], fill=(14, 17, 24, 255))
    d.ellipse([2*u, 2*u, 30*u, 30*u], outline=(255, 179, 71, 255), width=max(1, int(2.0*u)))
    d.ellipse([6*u, 6*u, 26*u, 26*u], outline=(56, 232, 214, 255), width=max(1, int(1.5*u)))
    d.ellipse([12*u, 12*u, 20*u, 20*u], fill=(255, 179, 71, 255))
    frames.append(im.resize((s, s), Image.LANCZOS))
frames[-1].save(out, format="ICO", sizes=[(s, s) for s in sizes], append_images=frames[:-1])
'@
    $tmpPy = Join-Path $env:TEMP 'discplay_make_icon.py'
    [IO.File]::WriteAllText($tmpPy, $iconPy, (New-Object Text.UTF8Encoding $false))
    & $python $tmpPy $icon
    if ($LASTEXITCODE -ne 0) { throw 'icon generation failed' }
    Remove-Item $tmpPy -Force
}

# 3. PyInstaller: --onedir (fast start, reliable with pythonnet + WebView2 + PortAudio + pillow-heif), no console
$piArgs = @(
    '-m', 'PyInstaller', '--noconfirm', '--clean',
    '--onedir', '--noconsole', '--name', 'DiscPlay',
    '--icon', $icon,
    '--collect-all', 'webview',
    '--collect-all', 'pythonnet',
    '--collect-all', 'clr_loader',
    '--collect-all', 'sounddevice',
    '--collect-all', '_sounddevice_data',
    '--collect-all', 'shazamio',
    '--collect-all', 'shazamio_core',
    '--collect-all', 'pillow_heif',
    '--collect-binaries', '_pillow_heif',
    '--hidden-import', 'clr',
    '--hidden-import', 'PIL.Image', '--hidden-import', 'PIL.ImageOps',
    '--hidden-import', 'album_lookup', '--hidden-import', 'manual_album_dialog',
    '--hidden-import', 'theme_settings_dialog', '--hidden-import', 'local_media',
    'main.py'
)
& $python @piArgs
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed (exit $LASTEXITCODE)" }

$dist = Join-Path $PSScriptRoot 'dist\DiscPlay'
if (-not (Test-Path (Join-Path $dist 'DiscPlay.exe'))) { throw 'dist\DiscPlay\DiscPlay.exe was not created' }

# 4. External ui\ beside DiscPlay.exe (so theme packs can be added without rebuilding)
$uiDst = Join-Path $dist 'ui'
if (Test-Path $uiDst) { Remove-Item $uiDst -Recurse -Force }
Copy-Item -Path 'ui' -Destination $uiDst -Recurse -Force
Get-ChildItem -Path $uiDst -Recurse -Directory -Force | Where-Object { $_.Name -eq '__pycache__' } |
    ForEach-Object { Remove-Item $_.FullName -Recurse -Force }
Copy-Item 'VERSION' $dist -Force
Copy-Item 'README.md' $dist -Force
Copy-Item 'LICENSE' $dist -Force
if (Test-Path 'docs\screenshots') {
    # README.md shows docs\screenshots\*.jpg, so ship them beside it
    New-Item -ItemType Directory -Force -Path (Join-Path $dist 'docs\screenshots') | Out-Null
    Copy-Item 'docs\screenshots\*' (Join-Path $dist 'docs\screenshots') -Force
}

# Safety: strip anything private if it ever ended up in dist
Get-ChildItem -Path $dist -Recurse -Force | Where-Object {
    $_.Name -in @('.dev.var', '.env', 'cache') -or $_.Name -like '*.dev.var*'
} | ForEach-Object { Remove-Item $_.FullName -Recurse -Force }

# 5. Zip the contents of dist\DiscPlay (top level = DiscPlay.exe, _internal\, ui\, ...)
New-Item -ItemType Directory -Force -Path 'release' | Out-Null
# Antivirus / indexing can briefly lock a freshly written file, so retry a few times
$zipped = $false
for ($attempt = 1; $attempt -le 5 -and -not $zipped; $attempt++) {
    try {
        if (Test-Path $zipPath) { Remove-Item -Path $zipPath -Force }
        Compress-Archive -Path (Join-Path $dist '*') -DestinationPath $zipPath -CompressionLevel Optimal -ErrorAction Stop
        $zipped = $true
    } catch {
        Write-Warning "Zip attempt $attempt failed: $($_.Exception.Message)"
        Start-Sleep -Seconds 3
    }
}
if (-not $zipped) { throw 'Could not create the release zip' }

# 6. Report
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = [IO.Compression.ZipFile]::OpenRead($zipPath)
try {
    $names = $zip.Entries | ForEach-Object { $_.FullName }
} finally { $zip.Dispose() }
$bad = $names | Where-Object { $_ -match '(^|[\\/])(\.dev\.var|\.env|cache)([\\/]|$)' }
if ($bad) { throw "Private files found in zip: $($bad -join ', ')" }
$sizeMB = [Math]::Round((Get-Item $zipPath).Length / 1MB, 1)
Write-Host ''
Write-Host "Release zip: $zipPath ($sizeMB MB, $($names.Count) entries)"
Write-Host 'Top-level contents:'
$names | ForEach-Object { ($_ -split '[\\/]')[0] } | Sort-Object -Unique | ForEach-Object { Write-Host "  $_" }
Write-Host 'Theme packs:'
$names | Where-Object { $_ -match '^ui[\\/]themes[\\/][^\\/]+[\\/]theme\.json$' } |
    ForEach-Object { Write-Host "  $(($_ -split '[\\/]')[2])" }
Write-Host 'Private files (.dev.var, cache): none'
