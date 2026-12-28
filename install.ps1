# GPU Share Manager - Windows one-line installer
# Usage:
#   irm https://raw.githubusercontent.com/paperlark/gpu-share-manager/main/install.ps1 | iex
# Optional custom install directory:
#   $env:GPU_SHARE_DIR = "E:\GPUShareManager"; irm https://raw.githubusercontent.com/paperlark/gpu-share-manager/main/install.ps1 | iex

& {
    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'

    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    } catch { }

    $repo = if ($env:GPU_SHARE_REPO) { $env:GPU_SHARE_REPO.Trim() } else { 'paperlark/gpu-share-manager' }
    $appExeName = "GPU $([char]0x5171)$([char]0x4EAB)$([char]0x7BA1)$([char]0x7406)$([char]0x5668).exe"

    function Get-TargetDir {
        if ($env:GPU_SHARE_DIR -and $env:GPU_SHARE_DIR.Trim()) {
            return [System.IO.Path]::GetFullPath($env:GPU_SHARE_DIR.Trim().Trim('"'))
        }
        $regPath = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\GPUShareManager'
        try {
            if (Test-Path -LiteralPath $regPath) {
                $existing = (Get-ItemProperty -LiteralPath $regPath -Name 'InstallLocation' -ErrorAction SilentlyContinue).InstallLocation
                if ($existing -and $existing.Trim()) {
                    return [System.IO.Path]::GetFullPath($existing.Trim().Trim('"'))
                }
            }
        } catch { }
        try {
            foreach ($drive in [System.IO.DriveInfo]::GetDrives()) {
                if (-not $drive.IsReady -or $drive.DriveType -ne [System.IO.DriveType]::Fixed) { continue }
                if ($drive.RootDirectory.FullName.StartsWith('C:', [System.StringComparison]::OrdinalIgnoreCase)) { continue }
                if ($drive.AvailableFreeSpace -ge 150MB) {
                    return (Join-Path $drive.RootDirectory.FullName 'GPUShareManager')
                }
            }
        } catch { }
        return (Join-Path $env:USERPROFILE 'GPUShareManager')
    }

    function Test-IsDangerousDir([string]$dirPath) {
        $full = [System.IO.Path]::GetFullPath($dirPath).TrimEnd('\')
        $root = [System.IO.Path]::GetPathRoot($full).TrimEnd('\')
        if ($full.Equals($root, [System.StringComparison]::OrdinalIgnoreCase)) { return $true }
        $winDir = [Environment]::GetFolderPath('Windows').TrimEnd('\')
        if ($full.StartsWith($winDir, [System.StringComparison]::OrdinalIgnoreCase)) { return $true }
        return $false
    }

    function Test-AppRunning([string]$dirPath) {
        $exePath = Join-Path $dirPath $appExeName
        if (-not (Test-Path -LiteralPath $exePath)) { return $false }
        try {
            $fs = [System.IO.File]::Open($exePath, [System.IO.FileMode]::Open, [System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::Read -bor [System.IO.FileShare]::Delete)
            $fs.Close()
            return $false
        } catch {
            return $true
        }
    }

    $targetDir = Get-TargetDir
    if (Test-IsDangerousDir $targetDir) {
        throw "Refusing to install directly to drive root or Windows directory: $targetDir. Set `$env:GPU_SHARE_DIR to a subfolder (e.g. D:\GPUShareManager)."
    }
    if (Test-AppRunning $targetDir) {
        throw "GPU Share Manager is currently running in '$targetDir'. Please verify no active GPU leases are running, close the app, and re-run."
    }

    $installerUrl = ''
    $expectedSha = ''
    $version = ''
    if ($env:GPU_SHARE_VERSION -and $env:GPU_SHARE_VERSION.Trim()) {
        $version = $env:GPU_SHARE_VERSION.Trim().TrimStart('v', 'V')
        $installerUrl = "https://github.com/$repo/releases/download/v$version/GPUShareManager-Setup-v$version.exe"
    } else {
        $manifest = $null
        $manifestUrls = @(
            "https://raw.githubusercontent.com/$repo/main/manifest.json",
            "https://github.com/$repo/releases/latest/download/manifest.json"
        )
        foreach ($mUrl in $manifestUrls) {
            try {
                $resp = Invoke-WebRequest -UseBasicParsing -Uri $mUrl -TimeoutSec 15
                $text = if ($resp.Content -is [byte[]]) {
                    [System.Text.Encoding]::UTF8.GetString($resp.Content)
                } else {
                    [string]$resp.Content
                }
                $manifest = $text.TrimStart([char]0xFEFF) | ConvertFrom-Json
                if ($manifest) { break }
            } catch { }
        }
        if (-not $manifest) {
            throw "Failed to fetch release manifest from GitHub. Manual download: https://github.com/$repo/releases/latest"
        }
        $version = [string]$manifest.latest
        if ($manifest.platforms -and $manifest.platforms.windows) {
            $installerUrl = [string]$manifest.platforms.windows.url
            $expectedSha = [string]$manifest.platforms.windows.sha256
        }
        if (-not $installerUrl) { $installerUrl = [string]$manifest.installer_url }
        if (-not $expectedSha) { $expectedSha = [string]$manifest.installer_sha256 }
    }

    if (-not $installerUrl -or -not $installerUrl.StartsWith('https://') -or -not $installerUrl.ToLower().EndsWith('.exe')) {
        throw "Invalid installer URL in manifest. Manual download: https://github.com/$repo/releases/latest"
    }

    $dirExisted = Test-Path -LiteralPath $targetDir
    if (-not $dirExisted) {
        New-Item -ItemType Directory -Force -Path $targetDir | Out-Null
    }

    $tmpExe = Join-Path $targetDir ".gpu-share-setup-$PID.exe"
    try {
        Write-Host "Downloading GPU Share Manager v$version ..." -ForegroundColor Cyan
        Invoke-WebRequest -UseBasicParsing -Uri $installerUrl -OutFile $tmpExe -TimeoutSec 120

        if ($expectedSha -and $expectedSha.Trim()) {
            $actualSha = (Get-FileHash -LiteralPath $tmpExe -Algorithm SHA256).Hash.ToLowerInvariant()
            $wantSha = $expectedSha.Trim().ToLowerInvariant()
            if ($actualSha -ne $wantSha) {
                throw "SHA256 mismatch (expected $wantSha, got $actualSha). Aborting."
            }
        }

        Write-Host "Installing to $targetDir ..." -ForegroundColor Cyan
        $cleanDir = $targetDir.TrimEnd('\')
        $argStr = "--silent --dir `"$cleanDir`""
        $proc = Start-Process -FilePath $tmpExe -ArgumentList $argStr -Wait -PassThru
        if ($proc.ExitCode -ne 0) {
            throw "Installer failed with exit code $($proc.ExitCode). Make sure GPU Share Manager is closed and retry."
        }
    } catch {
        if (-not $dirExisted -and (Test-Path -LiteralPath $targetDir)) {
            $left = @(Get-ChildItem -LiteralPath $targetDir -Force -ErrorAction SilentlyContinue | Where-Object { $_.FullName -ne $tmpExe })
            if ($left.Count -eq 0) {
                Remove-Item -LiteralPath $tmpExe -Force -ErrorAction SilentlyContinue
                Remove-Item -LiteralPath $targetDir -Force -ErrorAction SilentlyContinue
            }
        }
        throw
    } finally {
        if (Test-Path -LiteralPath $tmpExe) {
            for ($i = 0; $i -lt 5; $i++) {
                try {
                    Remove-Item -LiteralPath $tmpExe -Force -ErrorAction Stop
                    break
                } catch {
                    Start-Sleep -Milliseconds 250
                }
            }
        }
    }

    $normTarget = $targetDir.TrimEnd('\', '/')
    $pathEntries = ($env:Path -split ';') | Where-Object { $_ } | ForEach-Object { $_.Trim().TrimEnd('\', '/') }
    if ($pathEntries -notcontains $normTarget) {
        $env:Path = "$env:Path;$normTarget"
    }

    Write-Host ""
    Write-Host "GPU Share Manager v$version installed successfully!" -ForegroundColor Green
    Write-Host "  Directory : $targetDir (data preserved in data\)"
    Write-Host "  Shortcuts : Desktop & Start Menu created"
    Write-Host "  CLI ready : run 'gpu-share status' or 'gpu-share --help'"
}
