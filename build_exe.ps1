param(
    [switch]$SkipInstaller
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$py = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    Write-Error ".venv tidak ditemukan di $PSScriptRoot"
}

$env:PYTHONPATH = Join-Path $PSScriptRoot "src"
$version = (& $py -c "import sortir_foto; print(sortir_foto.__version__)").Trim()
if (-not $version) {
    Write-Error "Gagal membaca __version__ dari src/sortir_foto/__init__.py"
}
Write-Host "Membangun Kuratir v$version..."

& $py -m pip show pyinstaller *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Menginstal PyInstaller..."
    & $py -m pip install pyinstaller
    if ($LASTEXITCODE -ne 0) {
        Write-Error "Gagal menginstal PyInstaller."
    }
}

& $py -m PyInstaller `
    --noconfirm `
    --onedir `
    --windowed `
    --name "Kuratir" `
    --icon "assets/kuratir_icon.ico" `
    --paths "src" `
    --add-data "assets;assets" `
    --collect-all "customtkinter" `
    --collect-all "mediapipe" `
    --collect-all "rawpy" `
    --hidden-import "PIL._tkinter_finder" `
    "src/sortir_foto/app.py"
if ($LASTEXITCODE -ne 0) {
    Write-Error "Build PyInstaller gagal."
}

$exePath = Join-Path $PSScriptRoot "dist\Kuratir\Kuratir.exe"
if (-not (Test-Path $exePath)) {
    Write-Error "File output tidak ditemukan: $exePath"
}
Write-Host "`nBuild aplikasi selesai: $exePath"

if ($SkipInstaller) {
    exit 0
}

$isccCandidates = @(
    (Get-Command ISCC -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -ErrorAction SilentlyContinue),
    "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    "C:\Program Files\Inno Setup 6\ISCC.exe",
    (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe")
)
$iscc = $isccCandidates | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1

if (-not $iscc) {
    Write-Host "`nInno Setup 6 (ISCC.exe) belum terpasang."
    Write-Host "Pasang dengan: winget install JRSoftware.InnoSetup"
    Write-Host "Lalu jalankan ulang .\build_exe.ps1 untuk membuat dist\installer\KuratirSetup-$version.exe"
    exit 0
}

$issPath = Join-Path $PSScriptRoot "installer\Kuratir.iss"
Write-Host "`nMembuat installer dengan Inno Setup..."
& $iscc "/DAppVersion=$version" $issPath
if ($LASTEXITCODE -ne 0) {
    Write-Error "Build installer Inno Setup gagal."
}

$setupPath = Join-Path $PSScriptRoot "dist\installer\KuratirSetup-$version.exe"
Write-Host "`nInstaller selesai: $setupPath"
