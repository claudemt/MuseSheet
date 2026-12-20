param([string] $Only, [switch] $RequireAll)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$manifest = Join-Path $root 'runtime\assets\sources.json'
if (-not (Test-Path -LiteralPath $manifest -PathType Leaf)) {
    $manifest = Join-Path $root 'config\asset-sources.json'
}
$cfg = Get-Content -LiteralPath $manifest -Raw -Encoding UTF8 | ConvertFrom-Json
if ($Only -and $Only -notin $cfg.components.name) { throw "Unknown runtime component: $Only" }
$tempRoot = Join-Path $root 'runtime\editor\install'
New-Item -ItemType Directory -Path $tempRoot -Force | Out-Null
$release = $env:MUSESHEET_ASSET_RELEASE
if (-not $release) { $release = $cfg.release_base }

function Get-ArchiveDigest([string] $path) {
    $hash = [Security.Cryptography.SHA256]::Create()
    $inputFile = [IO.File]::OpenRead($path)
    try { return [BitConverter]::ToString($hash.ComputeHash($inputFile)).Replace('-', '') }
    finally { $inputFile.Dispose(); $hash.Dispose() }
}

function Get-Component($component) {
    $rel = $component.dest -replace '^assets/', ''
    $dest = Join-Path $root (Join-Path 'runtime\assets' $rel)
    $marker = Join-Path $dest $component.marker
    if (Test-Path -LiteralPath $marker -PathType Leaf) { return }
    $local = if ($component.file) { Join-Path $root "runtime\assets\_release\$($component.file)" }
    $url = $component.url
    if ($local -and (Test-Path -LiteralPath $local -PathType Leaf)) {
        $url = $null
    } elseif ($component.kind -eq 'release') {
        if ($release -and $release -notmatch '/OWNER/') {
            $url = "$($release.TrimEnd('/'))/$($component.file)"
        } elseif (-not $url) {
            throw 'Set MUSESHEET_ASSET_RELEASE to the publisher asset URL, or supply runtime\assets\_release archives.'
        }
    }

    $stage = Join-Path $tempRoot ([guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $stage | Out-Null
    try {
        $format = if ($component.format -and ($url -eq $component.url -or (-not $url -and $component.kind -ne 'release'))) { $component.format } else { 'zip' }
        $archive = Join-Path $stage "component.$format"
        if ($url) {
            if ($url -notmatch '^https://') { throw 'Runtime downloads require an HTTPS URL.' }
            Write-Host "Installing $($component.name) ..."
            $ProgressPreference = 'SilentlyContinue'
            Invoke-WebRequest -Uri $url -OutFile $archive -UseBasicParsing -TimeoutSec 900
        } else {
            $archive = $local
        }
        if ($component.sha256 -and ($url -eq $component.url -or (-not $url -and $format -eq 'tar.gz')) -and
            (Get-ArchiveDigest $archive) -ne $component.sha256) {
            throw 'Download SHA-256 does not match the manifest.'
        }
        $unpacked = Join-Path $stage 'unpacked'
        New-Item -ItemType Directory -Path $unpacked | Out-Null
        if ($format -eq 'tar.gz') {
            & tar.exe -xzf $archive -C $unpacked
            if ($LASTEXITCODE -ne 0) { throw 'Could not extract runtime archive.' }
        } elseif ($format -eq 'exe') {
            $install = Start-Process -FilePath $archive -ArgumentList "/S /D=$unpacked" -WindowStyle Hidden -Wait -PassThru
            if ($install.ExitCode -ne 0) { throw 'Portable application extraction failed.' }
        } else {
            & tar.exe -xf $archive -C $unpacked
            if ($LASTEXITCODE -ne 0) { throw 'Could not extract runtime archive.' }
        }

        $source = $unpacked
        while (-not (Test-Path -LiteralPath (Join-Path $source $component.marker))) {
            $children = @(Get-ChildItem -LiteralPath $source -Force)
            if ($children.Count -ne 1 -or -not $children[0].PSIsContainer) { break }
            $source = $children[0].FullName
        }
        if ($format -eq 'exe') {
            $found = Get-ChildItem -LiteralPath $unpacked -Filter 'MuseScore3.exe' -File -Recurse | Select-Object -First 1
            if (-not $found -or $found.Directory.Name -ne 'bin') { throw 'MuseScore portable archive is incomplete.' }
            $source = $found.Directory.Parent.FullName
            $dest = Join-Path $dest 'MuseScore3_Portable'
        }
        if ($component.source_dir -and $url) {
            $source = Join-Path $source $component.source_dir
        }
        New-Item -ItemType Directory -Path $dest -Force | Out-Null
        if ($component.pick -and $url) {
            Copy-Item -LiteralPath (Join-Path $source $component.pick) -Destination $dest -Force
        } else {
            Get-ChildItem -LiteralPath $source -Force | Copy-Item -Destination $dest -Recurse -Force
        }
        if (-not (Test-Path -LiteralPath $marker -PathType Leaf)) { throw "Missing installed file $($component.marker)." }
        Write-Host "Installed $($component.name)"
    } finally {
        $absoluteStage = (Resolve-Path -LiteralPath $stage).Path
        if ((Split-Path -Parent $absoluteStage) -eq (Resolve-Path -LiteralPath $tempRoot).Path) {
            Remove-Item -LiteralPath $absoluteStage -Recurse -Force
        }
    }
}

$failures = @()
foreach ($component in $cfg.components) {
    if (($Only -and $Only -ne $component.name) -or (-not $Only -and $component.name -eq 'python')) { continue }
    try { Get-Component $component } catch {
        $failures += $component.name
        Write-Warning "$($component.name): $($_.Exception.Message)"
    }
}
if (-not $Only -and (Test-Path -LiteralPath (Join-Path $root 'runtime\assets\runtime\dotnet.exe'))) {
    New-Item -ItemType Directory -Path (Join-Path $root 'runtime\assets\runtime\Cache') -Force | Out-Null
}
if ($failures.Count) {
    if ($Only -or $RequireAll) { throw "Installation failed: $($failures -join ', ')" }
    Write-Warning "Editor will start. Features requiring unavailable assets may fail: $($failures -join ', ')"
}
