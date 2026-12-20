# Nitro Modes clean-up.
#
#   -Measure   : no admin needed, deletes nothing. Prints sizes as JSON for the tray dialog.
#   (default)  : cleans the chosen -Items (comma list: UserTemp,WindowsTemp,DiskCleanup,RecycleBin).
#                Needs admin for WindowsTemp and DiskCleanup. Writes logs\Clean-Nitro-*.log and,
#                if -ResultFile is given, a JSON summary there for the tray app.
#
# Rules: only files older than 1 day; locked files skipped; junctions/symlinks never followed;
# Prefetch, WinSxS and DriverStore never touched; Disk Cleanup refuses to run while categories
# that clean WinSxS / the driver store / the Recycle Bin / Downloads are selected.

param(
    [Parameter(Mandatory)][string]$UserTemp,       # the logged-in user's %LOCALAPPDATA%\Temp
    [string]$Items = '',
    [switch]$Measure,
    [switch]$RepickDiskCleanup,                    # run cleanmgr /sageset:77 again first
    [string]$ResultFile,
    [string]$WindowsTemp = (Join-Path $env:windir 'Temp'),   # overridable only for testing
    [string]$LogDir                                 # default: <project>\logs
)

. (Join-Path $PSScriptRoot 'CleanupLib.ps1')
# $PSScriptRoot is empty inside param defaults on Windows PowerShell 5.1, so default here.
if (-not $LogDir) { $LogDir = Join-Path (Split-Path -Parent $PSScriptRoot) 'logs' }

$ValidItems = 'DiskCleanup', 'UserTemp', 'WindowsTemp', 'RecycleBin'   # run order
$RealWindowsTemp = (Join-Path $env:windir 'Temp').TrimEnd('\')
$IsAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)

function Format-Size([long]$b) {
    if ($b -ge 1GB) { '{0:N2} GB' -f ($b / 1GB) } elseif ($b -ge 1MB) { '{0:N1} MB' -f ($b / 1MB) } else { '{0:N0} KB' -f ($b / 1KB) }
}

$UserTemp    = Assert-TempRoot $UserTemp '\AppData\Local\Temp'
$WindowsTemp = Assert-TempRoot $WindowsTemp '\Temp'

# --------------------------------------------------------------------------- measure (read-only)
if ($Measure) {
    $win = $null
    try {
        [void][IO.Directory]::EnumerateFileSystemEntries($WindowsTemp).GetEnumerator().MoveNext()
        $win = Measure-OldFiles -Root $WindowsTemp
    } catch {
        $win = [pscustomobject]@{ Path = $WindowsTemp; Readable = $false }
    }
    $rb = try { Get-RecycleBinSize } catch { [pscustomobject]@{ Bytes = -1; Items = -1 } }
    [pscustomobject]@{
        UserTemp    = Measure-OldFiles -Root $UserTemp
        WindowsTemp = $win
        RecycleBin  = $rb
        DiskCleanup = Get-DiskCleanupSelection
        FreeBytes   = Get-FreeBytes
        IsAdmin     = $IsAdmin
    } | ConvertTo-Json -Depth 4 -Compress
    return
}

# --------------------------------------------------------------------------- clean
$chosen = @($Items.Split(',') | ForEach-Object { $_.Trim() } | Where-Object { $_ })
$bad = @($chosen | Where-Object { $ValidItems -notcontains $_ })
if ($bad) { throw "Unknown item(s): $($bad -join ', '). Valid: $($ValidItems -join ', ')" }
if (-not $chosen) { throw 'No items chosen. Nothing to do.' }
$needsAdmin = ($chosen -contains 'DiskCleanup') -or
              (($chosen -contains 'WindowsTemp') -and $WindowsTemp -ieq $RealWindowsTemp)
if ($needsAdmin -and -not $IsAdmin) { throw 'Windows Temp and Disk Cleanup need admin. Run elevated.' }

if (-not (Test-Path -LiteralPath $LogDir)) { New-Item -ItemType Directory -Path $LogDir | Out-Null }
$logFile = Join-Path $LogDir ('Clean-Nitro-{0}.log' -f (Get-Date -Format 'yyyyMMdd-HHmmss'))
Start-Transcript -LiteralPath $logFile -Force | Out-Null

$results = [ordered]@{}
$freeBefore = Get-FreeBytes
try {
    Write-Host "Clean-up started $(Get-Date -Format s). Items: $($chosen -join ', '). Free on C: $(Format-Size $freeBefore)"
    foreach ($item in $ValidItems | Where-Object { $chosen -contains $_ }) {
        $r = [ordered]@{ FreedBytes = 0; Note = '' }
        try {
            switch ($item) {
                'UserTemp' {
                    $x = Remove-OldFiles -Root $UserTemp
                    $r.FreedBytes = $x.FreedBytes
                    $r.Note = "$($x.Deleted) files deleted, $($x.Skipped) in use/skipped, $($x.FoldersRemoved) empty folders removed"
                }
                'WindowsTemp' {
                    $x = Remove-OldFiles -Root $WindowsTemp
                    $r.FreedBytes = $x.FreedBytes
                    $r.Note = "$($x.Deleted) files deleted, $($x.Skipped) in use/skipped, $($x.FoldersRemoved) empty folders removed"
                }
                'RecycleBin' {
                    $before = Get-RecycleBinSize
                    Clear-RecycleBin -Force -ErrorAction SilentlyContinue
                    $after = Get-RecycleBinSize
                    $r.FreedBytes = [math]::Max(0, $before.Bytes - $after.Bytes)
                    $r.Note = "$($before.Items - $after.Items) items removed"
                }
                'DiskCleanup' {
                    $sel = Get-DiskCleanupSelection
                    if ($RepickDiskCleanup -or -not $sel.Configured) {
                        Write-Host 'Opening Disk Cleanup settings (cleanmgr /sageset:77): tick the categories, then OK.'
                        Start-Process -FilePath cleanmgr.exe -ArgumentList '/sageset:77' -Wait
                        $sel = Get-DiskCleanupSelection
                    }
                    if ($sel.Blocked.Count -gt 0) {
                        $r.Note = "Skipped: untick $($sel.Blocked -join '; ') via 'Pick Disk Cleanup categories again'"
                    } elseif ($sel.Selected.Count -eq 0) {
                        $r.Note = 'Skipped: no Disk Cleanup categories selected'
                    } else {
                        $b = Get-FreeBytes
                        Write-Host "Running cleanmgr /sagerun:77 ($($sel.Selected -join ', '))"
                        Start-Process -FilePath cleanmgr.exe -ArgumentList '/sagerun:77' -Wait
                        $r.FreedBytes = [math]::Max(0, (Get-FreeBytes) - $b)
                        $r.Note = "approx., from free-space change; categories: $($sel.Selected -join ', ')"
                    }
                }
            }
        } catch {
            $r.Note = "Error: $($_.Exception.Message)"
        }
        $results[$item] = $r
        Write-Host ("{0,-12} freed {1,10}  {2}" -f $item, (Format-Size $r.FreedBytes), $r.Note)
    }
} finally {
    $freeAfter = Get-FreeBytes
    [long]$total = 0
    foreach ($v in $results.Values) { $total += $v.FreedBytes }
    Write-Host ("Total freed {0}. Free on C: {1} -> {2}" -f (Format-Size $total), (Format-Size $freeBefore), (Format-Size $freeAfter))
    if ($ResultFile) {
        [ordered]@{ Items = $results; TotalFreedBytes = $total; FreeBefore = $freeBefore; FreeAfter = $freeAfter
                    LogFile = $logFile } | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $ResultFile -Encoding UTF8
    }
    Stop-Transcript | Out-Null
}
