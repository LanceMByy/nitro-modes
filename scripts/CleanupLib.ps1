# Clean-up helpers used by Clean-Nitro.ps1 and tests\Test-Cleanup.ps1.
# Safety rules:
#   - only files older than $MinAgeDays (last write time) are deleted
#   - files in use / access-denied files are skipped, never forced
#   - reparse points (junctions, symlinks) are never followed or deleted
#   - any path containing Prefetch, WinSxS or DriverStore is never touched
#   - nothing here edits the registry, services or Defender

$ErrorActionPreference = 'Stop'

$script:ProtectedNames = @('Prefetch', 'WinSxS', 'DriverStore')

# Disk Cleanup categories that must not be selected for /sagerun:77, with the reason.
$script:BlockedDiskCleanup = [ordered]@{
    'Update Cleanup'         = 'cleans WinSxS'
    'Device Driver Packages' = 'cleans the driver store'
    'Recycle Bin'            = 'empties the Recycle Bin (use the separate Recycle Bin checkbox)'
    'DownloadsFolder'        = 'deletes your Downloads folder regardless of age'
}
$script:VolumeCachesKey = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches'

function Test-ProtectedPath([string]$Path) {
    # True if any path segment is Prefetch, WinSxS or DriverStore.
    $segments = $Path.TrimEnd('\').Split('\')
    foreach ($n in $ProtectedNames) { if ($segments -contains $n) { return $true } }
    return $false
}

function Test-IsReparsePoint([System.IO.FileSystemInfo]$Item) {
    ($Item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0
}

function Assert-TempRoot([string]$Path, [string]$ExpectedTail) {
    # The root must be a full, existing, non-reparse folder whose path ends with $ExpectedTail
    # (e.g. '\AppData\Local\Temp'), and not be protected. Returns the normalised path.
    if ([string]::IsNullOrWhiteSpace($Path)) { throw 'Empty folder path.' }
    if (-not [IO.Path]::IsPathRooted($Path)) { throw "Not a full path: $Path" }
    $full = [IO.Path]::GetFullPath($Path).TrimEnd('\')
    if (-not $full.EndsWith($ExpectedTail, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing '$full': it must end with '$ExpectedTail'."
    }
    if (Test-ProtectedPath $full) { throw "Refusing protected path: $full" }
    $dir = New-Object IO.DirectoryInfo $full
    if (-not $dir.Exists) { throw "Folder does not exist: $full" }
    if (Test-IsReparsePoint $dir) { throw "Refusing '$full': it is a junction or symlink." }
    return $full
}

function Get-OldFiles {
    # Walks $Root without following reparse points. Returns @{ Files; Dirs; Unreadable; TotalBytes }
    # where Files are files older than the cutoff and Dirs are all real sub-folders (deepest first).
    param([Parameter(Mandatory)][string]$Root, [datetime]$Cutoff = (Get-Date).AddDays(-1))
    $files = New-Object System.Collections.Generic.List[System.IO.FileInfo]
    $dirs  = New-Object System.Collections.Generic.List[System.IO.DirectoryInfo]
    $unreadable = 0
    [long]$total = 0
    $stack = New-Object System.Collections.Generic.Stack[System.IO.DirectoryInfo]
    $stack.Push((New-Object IO.DirectoryInfo $Root))
    while ($stack.Count -gt 0) {
        $d = $stack.Pop()
        try { $children = $d.GetFileSystemInfos() } catch { $unreadable++; continue }
        foreach ($c in $children) {
            if (Test-IsReparsePoint $c) { continue }               # never follow or delete links
            if (Test-ProtectedPath $c.FullName) { continue }
            if ($c -is [IO.DirectoryInfo]) { $dirs.Add($c); $stack.Push($c); continue }
            $total += [long]$c.Length
            if ($c.LastWriteTime -lt $Cutoff) { $files.Add($c) }
        }
    }
    # Longest path first, so a child folder is always handled before its parent.
    $sortedDirs = @($dirs | Sort-Object { $_.FullName.Length } -Descending)
    [pscustomobject]@{ Files = $files; Dirs = $sortedDirs; Unreadable = $unreadable; TotalBytes = $total }
}

function Measure-OldFiles {
    param([Parameter(Mandatory)][string]$Root, [datetime]$Cutoff = (Get-Date).AddDays(-1))
    $scan = Get-OldFiles -Root $Root -Cutoff $Cutoff
    [long]$old = 0
    foreach ($f in $scan.Files) { $old += [long]$f.Length }
    [pscustomobject]@{ Path = $Root; Readable = $true; OldBytes = $old; OldFiles = $scan.Files.Count
                       TotalBytes = $scan.TotalBytes; UnreadableFolders = $scan.Unreadable }
}

function Remove-OldFiles {
    # Deletes files older than the cutoff under $Root, then empty sub-folders created before the
    # cutoff. Locked or access-denied files are skipped. Returns counts and bytes freed.
    param([Parameter(Mandatory)][string]$Root, [datetime]$Cutoff = (Get-Date).AddDays(-1))
    $scan = Get-OldFiles -Root $Root -Cutoff $Cutoff
    [long]$freed = 0
    $deleted = 0; $skipped = 0; $dirsRemoved = 0
    foreach ($f in $scan.Files) {
        if (Test-ProtectedPath $f.FullName) { continue }          # second guard
        try {
            [long]$len = $f.Length
            [IO.File]::Delete($f.FullName)                         # fails on locked / read-only files
            $freed += $len; $deleted++
        } catch { $skipped++ }
    }
    foreach ($d in $scan.Dirs) {                                    # deepest first; never the root
        try {
            $d.Refresh()
            if ($d.Exists -and $d.CreationTime -lt $Cutoff -and -not (Test-IsReparsePoint $d) -and
                -not $d.EnumerateFileSystemInfos().GetEnumerator().MoveNext()) {
                $d.Delete($false)                                   # non-recursive: only if empty
                $dirsRemoved++
            }
        } catch { }
    }
    [pscustomobject]@{ Path = $Root; FreedBytes = $freed; Deleted = $deleted; Skipped = $skipped
                       FoldersRemoved = $dirsRemoved; UnreadableFolders = $scan.Unreadable }
}

function Get-RecycleBinSize {
    # Size and item count of the current user's Recycle Bin on all drives (read-only).
    if (-not ('NitroRB' -as [type])) {
        Add-Type -TypeDefinition @'
using System; using System.Runtime.InteropServices;
public static class NitroRB {
    [StructLayout(LayoutKind.Sequential, Pack = 8)]
    public struct SHQUERYRBINFO { public int cbSize; public long i64Size; public long i64NumItems; }
    [DllImport("shell32.dll", CharSet = CharSet.Unicode)]
    public static extern int SHQueryRecycleBin(string pszRootPath, ref SHQUERYRBINFO info);
    public static long[] Query() {
        var i = new SHQUERYRBINFO(); i.cbSize = Marshal.SizeOf(typeof(SHQUERYRBINFO));
        int hr = SHQueryRecycleBin(null, ref i);
        if (hr != 0) throw new System.ComponentModel.Win32Exception(hr);
        return new long[] { i.i64Size, i.i64NumItems };
    }
}
'@
    }
    $r = [NitroRB]::Query()
    [pscustomobject]@{ Bytes = [long]$r[0]; Items = [long]$r[1] }
}

function Get-DiskCleanupSelection {
    # Reads (only reads) which Disk Cleanup categories /sageset:77 selected.
    # Returns @{ Configured; Selected; Blocked } where Blocked lists 'name (reason)'.
    $selected = @()
    $configured = $false
    foreach ($k in Get-ChildItem $VolumeCachesKey -ErrorAction SilentlyContinue) {
        $v = (Get-ItemProperty -LiteralPath $k.PSPath -ErrorAction SilentlyContinue).StateFlags0077
        if ($null -ne $v) { $configured = $true }
        if ($v -eq 2) { $selected += $k.PSChildName }
    }
    [pscustomobject]@{ Configured = $configured; Selected = $selected; Blocked = @(Get-BlockedCategories $selected) }
}

function Get-BlockedCategories([string[]]$Selected) {
    # Which of the selected Disk Cleanup categories are not allowed, as 'name (reason)'.
    @($Selected | Where-Object { $_ -and $BlockedDiskCleanup.Contains($_) } |
      ForEach-Object { "$_ ($($BlockedDiskCleanup[$_]))" })
}

function Get-FreeBytes([string]$Drive = 'C') { [long](New-Object IO.DriveInfo $Drive).AvailableFreeSpace }

# ------------------------------------------------------------------ byte arithmetic (always Int64)
# Never use [math]::Max(0, ...) for byte counts: the Int32 literal 0 makes PowerShell pick
# Max(Int32, Int32), which throws for anything over 2 GB.

function Get-PositiveDifference([long]$A, [long]$B) {
    # max(0, A - B) as Int64.
    [long]$d = $A - $B
    if ($d -gt 0) { return $d }
    return [long]0
}

function Invoke-RecycleBinItem {
    # Empties the Recycle Bin and returns @{ FreedBytes; Note }. Size/clear are injectable for tests.
    param(
        [scriptblock]$GetSize = { Get-RecycleBinSize },
        [scriptblock]$Clear   = { Clear-RecycleBin -Force -ErrorAction SilentlyContinue }
    )
    $before = & $GetSize
    & $Clear
    $after = & $GetSize
    [ordered]@{
        FreedBytes = Get-PositiveDifference $before.Bytes $after.Bytes
        Note       = "$(Get-PositiveDifference $before.Items $after.Items) items removed"
    }
}

function Measure-FreeSpaceGain {
    # Runs $Action and returns how much free space it gained on C: (Int64, never negative).
    param([Parameter(Mandatory)][scriptblock]$Action, [scriptblock]$GetFree = { Get-FreeBytes })
    [long]$before = & $GetFree
    & $Action
    [long]$after = & $GetFree
    Get-PositiveDifference $after $before
}

function New-CleanupSummary {
    # The -ResultFile object: per-item results plus Int64 totals.
    param([Parameter(Mandatory)]$Results, [long]$FreeBefore, [long]$FreeAfter, [string]$LogFile)
    [long]$total = 0
    foreach ($v in $Results.Values) { $total += [long]$v.FreedBytes }
    [ordered]@{ Items = $Results; TotalFreedBytes = $total; FreeBefore = $FreeBefore
                FreeAfter = $FreeAfter; LogFile = $LogFile }
}
