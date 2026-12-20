param([switch]$Install)

$ErrorActionPreference = 'Stop'
$Project = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $Project
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'

function Write-Banner([string]$Subtitle) {
    $Line = '=' * 48
    Write-Host ''
    Write-Host $Line -ForegroundColor Cyan
    Write-Host ('  MuseSheet  |  ' + $Subtitle) -ForegroundColor Cyan
    Write-Host $Line -ForegroundColor Cyan
    Write-Host ''
}
function Write-Step([string]$Text) { Write-Host ('  - ' + $Text) -ForegroundColor Gray }
function Write-Ok([string]$Text) { Write-Host ('  ' + $Text) -ForegroundColor Green }
function Write-Err([string]$Text) { Write-Host ('  ' + $Text) -ForegroundColor Red }

$RuntimeDir = Join-Path $Project 'runtime'
$StampFile = Join-Path $RuntimeDir '.installed'
$LogFile = Join-Path $RuntimeDir 'install.log'
$Requirements = Join-Path $Project 'requirements.txt'
$VenvPython = Join-Path $RuntimeDir '.venv\Scripts\python.exe'
$Assets = Join-Path $RuntimeDir 'assets'
$LocalArchives = Join-Path $Assets '_release'
$BundledPythonArchive = Join-Path $LocalArchives 'python.tar.gz'
$BundledPython = Join-Path $Assets 'editor-python\python.exe'
$Wheels = Join-Path $LocalArchives 'wheels'
$AssetInstaller = Join-Path $PSScriptRoot 'build\install.ps1'

$DepModules = 'numpy', 'scipy', 'soundfile', 'yaml', 'fitz', 'fontTools', 'pypinyin', 'websockets'

function New-ProjectVenv {
    $check = 'import sys; sys.exit(sys.version_info[:2] != (3, 13))'
    if (-not (Test-Path -LiteralPath $BundledPython -PathType Leaf) -and
        (Test-Path -LiteralPath $BundledPythonArchive -PathType Leaf)) {
        & $AssetInstaller -Only python
    }
    $envPath = Split-Path -Parent (Split-Path -Parent $VenvPython)
    if (Test-Path -LiteralPath $BundledPython -PathType Leaf) {
        & $BundledPython -m venv $envPath
        return
    }
    $python = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($python) {
        & $python.Source -c $check
        if ($LASTEXITCODE -eq 0) {
            & $python.Source -m venv $envPath
            return
        }
    }
    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($launcher) {
        & $launcher.Source -3.13 -c $check
        if ($LASTEXITCODE -eq 0) {
            & $launcher.Source -3.13 -m venv $envPath
            return
        }
    }
    throw 'Python 3.13 was not found. Install it from python.org and run install.bat again.'
}

function Test-Dependencies([string]$Python) {
    $check = "from importlib.util import find_spec; import sys; sys.exit(sys.version_info[:2] != (3, 13) or not all(find_spec(x) for x in ('" + ($DepModules -join "','") + "')))"
    & $Python -c $check 2>$null
    return ($LASTEXITCODE -eq 0)
}

function Get-Stamp {
    if (-not (Test-Path -LiteralPath $StampFile -PathType Leaf)) { return $null }
    $lines = Get-Content -LiteralPath $StampFile -ErrorAction Stop
    if ($lines.Count -ge 2) { return @{ Hash = $lines[0].Trim(); PyVersion = $lines[1].Trim() } }
    return $null
}

function Write-Stamp([string]$Python) {
    $reqHash = (Get-FileHash -LiteralPath $Requirements -Algorithm SHA256).Hash
    $pyVersion = & $Python -c 'import sys; print(sys.version)'
    ($reqHash + "`n" + $pyVersion.Trim()) | Set-Content -LiteralPath $StampFile -Encoding UTF8
}

function Add-Log([string]$Message) {
    $stampDir = Split-Path -Parent $LogFile
    if (-not (Test-Path -LiteralPath $stampDir)) { New-Item -ItemType Directory -Force $stampDir | Out-Null }
    $line = (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + '  ' + $Message
    Add-Content -LiteralPath $LogFile -Value $line -Encoding UTF8
}

Write-Banner 'Setup'

try {
    if (-not (Test-Path -LiteralPath $VenvPython -PathType Leaf)) {
        Write-Step 'Creating Python environment...'
        New-ProjectVenv
        if ($LASTEXITCODE -ne 0) { throw 'Failed to create the virtual environment.' }
    }
    $stamp = Get-Stamp
    $reqHash = (Get-FileHash -LiteralPath $Requirements -Algorithm SHA256).Hash
    $pyVersion = & $VenvPython -c 'import sys; print(sys.version)'
    if ($LASTEXITCODE -ne 0) { throw 'Could not run the project Python environment.' }
    if ($pyVersion -notmatch '^3\.13\.') { throw 'The project environment must run Python 3.13.' }

    if ($null -ne $stamp -and $stamp.Hash -eq $reqHash -and $stamp.PyVersion -eq $pyVersion.Trim() -and (Test-Dependencies $VenvPython)) {
        Write-Step 'Dependencies already installed.'
    } else {
        Write-Step 'Installing Python dependencies...'
        $pipArgs = @('-m', 'pip', 'install', '--disable-pip-version-check', '-r', $Requirements)
        if (Test-Path -LiteralPath $Wheels -PathType Container) {
            $pipArgs += @('--no-index', '--find-links', $Wheels)
        }
        & $VenvPython @pipArgs
        if ($LASTEXITCODE -ne 0 -or -not (Test-Dependencies $VenvPython)) {
            throw 'Python dependency installation failed.'
        }
        Write-Stamp $VenvPython
    }

    $configDir = Join-Path $Project 'config'
    $config = Join-Path $configDir 'config.yaml'
    if (-not (Test-Path -LiteralPath $config -PathType Leaf)) {
        Copy-Item -LiteralPath (Join-Path $configDir 'config.example.yaml') -Destination $config
    }

    $localManifest = Join-Path $Assets 'sources.json'
    $release = $env:MUSESHEET_ASSET_RELEASE
    if (-not $release -and (Test-Path -LiteralPath $localManifest -PathType Leaf)) {
        $release = (Get-Content -LiteralPath $localManifest -Raw -Encoding UTF8 | ConvertFrom-Json).release_base
    }
    $offlineBundle = (Test-Path -LiteralPath $BundledPythonArchive -PathType Leaf) -and
                     (Test-Path -LiteralPath $Wheels -PathType Container)
    if ($release -or $offlineBundle) {
        Write-Step 'Installing configured runtime assets...'
        & $AssetInstaller -RequireAll
    }

    Add-Log ('Installed: requirements ' + $reqHash.Substring(0, 12) + ', Python ' + $pyVersion.Trim())
    Write-Ok 'Dependencies ready.'
    exit 0
} catch {
    Write-Err $_.Exception.Message
    Add-Log ('Failed: ' + $_.Exception.Message)
    exit 1
}
