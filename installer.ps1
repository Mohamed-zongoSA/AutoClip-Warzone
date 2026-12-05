# Installation complète de AutoClip Warzone : Python, ffmpeg, dépendances Python et Video2X.
# Lancé par installer.bat. Peut être relancé sans risque : ce qui est déjà installé est gardé.

# "Continue" : sous Windows PowerShell 5.1, un programme qui écrit sur stderr ferait sinon échouer le script.
$ErrorActionPreference = "Continue"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$Racine = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Racine

$Video2xVersion = "6.4.0"
$Video2xUrl = "https://github.com/k4yt3x/video2x/releases/download/$Video2xVersion/video2x-windows-amd64.zip"
$Video2xDossier = Join-Path $Racine "tools\video2x"
$Config = Join-Path $Racine "config.json"

function Etape($texte) { Write-Host ""; Write-Host "=== $texte" -ForegroundColor Cyan }
function Ok($texte) { Write-Host "  OK : $texte" -ForegroundColor Green }
function Alerte($texte) { Write-Host "  ATTENTION : $texte" -ForegroundColor Yellow }

function Rafraichir-Path {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
}

function Commande-Existe($nom) { return [bool](Get-Command $nom -ErrorAction SilentlyContinue) }

function Installer-Winget($id, $nom) {
    if (-not (Commande-Existe "winget")) {
        throw "winget est introuvable. Installe $nom à la main, puis relance installer.bat."
    }
    Write-Host "  Installation de $nom avec winget..."
    winget install --id $id -e --silent --accept-source-agreements --accept-package-agreements
    Rafraichir-Path
}

function Trouver-Python {
    if (Commande-Existe "py") {
        & py -3 --version *> $null
        if ($LASTEXITCODE -eq 0) { return ,@("py", "-3") }
    }
    if (Commande-Existe "python") {
        & python --version *> $null
        if ($LASTEXITCODE -eq 0) { return ,@("python") }
    }
    return $null
}

function Ecrire-Json($objet, $chemin) {
    $texte = $objet | ConvertTo-Json -Depth 5
    [System.IO.File]::WriteAllText($chemin, $texte, (New-Object System.Text.UTF8Encoding $false))
}

try {
    Write-Host "Installation de AutoClip Warzone" -ForegroundColor Cyan

    # 1. Python
    Etape "1/5 Python"
    $py = Trouver-Python
    if ($null -eq $py) {
        Installer-Winget "Python.Python.3.12" "Python 3.12"
        $py = Trouver-Python
        if ($null -eq $py) { throw "Python est installé mais pas encore visible. Ferme cette fenêtre et relance installer.bat." }
    }
    $pyArgs = @($py | Select-Object -Skip 1)
    Ok ((& $py[0] @pyArgs --version) 2>&1 | Out-String).Trim()

    # 2. ffmpeg
    Etape "2/5 ffmpeg"
    if (-not ((Commande-Existe "ffmpeg") -and (Commande-Existe "ffprobe"))) {
        Installer-Winget "Gyan.FFmpeg" "ffmpeg"
        if (-not (Commande-Existe "ffmpeg")) { throw "ffmpeg est installé mais pas encore visible. Ferme cette fenêtre et relance installer.bat." }
    }
    Ok "ffmpeg présent"

    # 3. Environnement Python et dépendances
    Etape "3/5 Environnement Python (.venv) et dépendances"
    $venvPy = Join-Path $Racine ".venv\Scripts\python.exe"
    if (-not (Test-Path $venvPy)) {
        & $py[0] @pyArgs -m venv .venv
        if ($LASTEXITCODE -ne 0) { throw "Impossible de créer l'environnement .venv" }
    }
    & $venvPy -m pip install --upgrade pip --quiet 2>&1 | Out-Null
    & $venvPy -m pip install -r requirements.txt --quiet
    if ($LASTEXITCODE -ne 0) { throw "Echec de l'installation des dépendances (requirements.txt)" }
    Ok "numpy et opencv installés"

    # 4. Video2X
    Etape "4/5 Video2X $Video2xVersion (upscaling IA des clips TikTok)"
    $exe = Get-ChildItem -Path $Video2xDossier -Filter "video2x.exe" -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($null -eq $exe) {
        $zip = Join-Path $env:TEMP "video2x-windows-amd64.zip"
        Write-Host "  Téléchargement de $Video2xUrl"
        Invoke-WebRequest -Uri $Video2xUrl -OutFile $zip -UseBasicParsing -ErrorAction Stop
        New-Item -ItemType Directory -Force -Path $Video2xDossier | Out-Null
        Expand-Archive -Path $zip -DestinationPath $Video2xDossier -Force -ErrorAction Stop
        Remove-Item $zip -Force
        $exe = Get-ChildItem -Path $Video2xDossier -Filter "video2x.exe" -Recurse | Select-Object -First 1
        if ($null -eq $exe) { throw "video2x.exe est introuvable dans l'archive téléchargée" }
    }
    Ok $exe.FullName
    if (Commande-Existe "winget") {
        Write-Host "  Vérification des bibliothèques Visual C++ nécessaires à Video2X..."
        winget install --id Microsoft.VCRedist.2015+.x64 -e --silent --accept-source-agreements --accept-package-agreements *> $null
    }

    # 5. Choix de la carte graphique pour Video2X
    Etape "5/5 Carte graphique utilisée par Video2X"
    $liste = (& $exe.FullName -l) 2>&1 | Out-String
    Write-Host $liste
    $cfg = if (Test-Path $Config) { Get-Content $Config -Raw -Encoding UTF8 | ConvertFrom-Json } else { New-Object PSObject }
    $nvidia = [regex]::Match($liste, "(?m)^\s*(\d+)\.\s+.*NVIDIA")
    if ($nvidia.Success) {
        $index = [int]$nvidia.Groups[1].Value
        $cfg | Add-Member -NotePropertyName "video2x_gpu" -NotePropertyValue $index -Force
        Ok "carte NVIDIA trouvée au numéro $index, enregistrée dans config.json"
    } else {
        Alerte "aucune carte NVIDIA reconnue par Video2X. Mets à jour le pilote NVIDIA, puis relance installer.bat."
    }
    $cfg | Add-Member -NotePropertyName "video2x_chemin" -NotePropertyValue $exe.FullName -Force
    Ecrire-Json $cfg $Config

    Write-Host ""
    Write-Host "Installation terminée. Lance maintenant lancer.bat" -ForegroundColor Green
    exit 0
}
catch {
    Write-Host ""
    Write-Host "ERREUR : $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
