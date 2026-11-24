$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$py = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    Write-Error ".venv tidak ditemukan di $PSScriptRoot"
}

& $py -m pip show pyinstaller *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Menginstal PyInstaller..."
    & $py -m pip install pyinstaller
}

& $py -m PyInstaller `
    --noconfirm `
    --onedir `
    --windowed `
    --name "SortirFoto" `
    --paths "src" `
    --add-data "assets;assets" `
    --collect-all "customtkinter" `
    --collect-all "mediapipe" `
    "src/sortir_foto/app.py"

Write-Host "`nBuild selesai: $PSScriptRoot\dist\SortirFoto\SortirFoto.exe"
