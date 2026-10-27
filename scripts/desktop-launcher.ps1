param([switch]$Install)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$launcher = Join-Path $projectRoot 'start.bat'
$dashboard = 'http://localhost:8080'

function Get-ExpectedRfqVersion {
    $releaseMarker = Join-Path $projectRoot 'runtime-release.json'
    if (Test-Path -LiteralPath $releaseMarker) {
        $expectedVersion = (Get-Content -LiteralPath $releaseMarker -Raw -Encoding UTF8 | ConvertFrom-Json).build_version
    } else {
        $appSource = Get-Content -LiteralPath (Join-Path $projectRoot 'web_app.py') -Raw -Encoding UTF8
        $versionMatch = [regex]::Match($appSource, '(?m)^DEPLOYMENT_VERSION\s*=\s*"([^"]+)"')
        $expectedVersion = if ($versionMatch.Success) { $versionMatch.Groups[1].Value } else { '' }
    }
    if ([string]::IsNullOrWhiteSpace($expectedVersion)) { throw 'Cannot determine the RFQ version for this launcher. Use a complete release.' }
    return [string]$expectedVersion
}

function Test-RfqServer {
    try {
        $version = Invoke-RestMethod "$dashboard/api/version" -TimeoutSec 3
    } catch { return $false }
    if (-not ($version.backend_version -and $version.api_contract_version -and
              $version.runtime_role -in @('operator', 'viewer') -and
              $null -ne $version.is_read_only)) { return $false }
    $expectedVersion = Get-ExpectedRfqVersion
    if ($version.backend_version -ne $expectedVersion) {
        throw "RFQ $($version.backend_version) is already running, but this launcher is for $expectedVersion. Save any drafts, stop the existing RFQ server with Ctrl+C, then open this launcher again."
    }
    return $true
}

try {
    if (-not (Test-Path -LiteralPath $launcher)) { throw "Missing launcher: $launcher" }
    if ($Install) {
        # Resolve the user's actual Desktop, including OneDrive folder redirection.
        $desktop = [Environment]::GetFolderPath('DesktopDirectory')
        if (-not $desktop -or -not (Test-Path -LiteralPath $desktop)) {
            throw 'Windows Desktop folder is unavailable.'
        }
        $shortcutPath = Join-Path $desktop 'RFQ Performance System.lnk'
        $shell = New-Object -ComObject WScript.Shell
        $shortcut = $shell.CreateShortcut($shortcutPath)
        $shortcut.TargetPath = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
        $shortcut.Arguments = '-NoProfile -ExecutionPolicy Bypass -File "' + $PSCommandPath + '"'
        $shortcut.WorkingDirectory = $projectRoot
        $shortcut.Description = 'Open RFQ dashboard or start the local RFQ server'
        $shortcut.IconLocation = "$env:SystemRoot\System32\shell32.dll,13"
        $shortcut.WindowStyle = 1
        $shortcut.Save()
        Write-Host "Desktop shortcut ready: $shortcutPath"
        return
    }

    # Protect startup, including database preparation, across repeated launches.
    $mutex = New-Object System.Threading.Mutex($false, 'Local\RFQPlatformDesktopLauncher8080')
    $ownsMutex = $false
    try {
        try { $ownsMutex = $mutex.WaitOne(0) }
        catch [System.Threading.AbandonedMutexException] { $ownsMutex = $true }
        if (Test-RfqServer) {
            Write-Host 'Opening the running RFQ dashboard. Its current operating mode is unchanged.'
            Start-Process $dashboard
            return
        }
        if (-not $ownsMutex) {
            Write-Host 'RFQ is already starting. Complete the mode selection in the existing launcher window.'
            Read-Host 'Press Enter to close this window'
            return
        }
        $listener = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners() |
            Where-Object { $_.Port -eq 8080 }
        if ($listener) {
            throw 'Port 8080 is occupied but the RFQ API is not ready or is unrecognized. No database changes were made. Check the existing server; do not start a second copy.'
        }
        Set-Location -LiteralPath $projectRoot
        Write-Host 'Keep the server window open while using RFQ. You can minimize it. Stop with Ctrl+C.'
        & $launcher --launcher-internal
    } finally {
        if ($ownsMutex) { $mutex.ReleaseMutex() }
        $mutex.Dispose()
    }
} catch {
    Write-Host "[ERROR] $($_.Exception.Message)" -ForegroundColor Red
    Read-Host 'Press Enter to close'
    exit 1
}
