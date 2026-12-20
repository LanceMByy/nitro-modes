# Tests for the clean-up logic against a scratch folder. Never touches the real Temp,
# Windows Temp, Recycle Bin or Disk Cleanup. Run without admin:
#   powershell -NoProfile -ExecutionPolicy Bypass -File tests\Test-Cleanup.ps1 -Scratch <empty folder>

param([Parameter(Mandatory)][string]$Scratch)

$ErrorActionPreference = 'Stop'
$env:NITRO_READ_ONLY = '1'     # safety net: any power-plan change in a child script is refused
$root    = Split-Path -Parent $PSScriptRoot
$scripts = Join-Path $root 'scripts'
. (Join-Path $scripts 'CleanupLib.ps1')

$script:fails = 0; $script:passes = 0
function Check([string]$Name, [bool]$Ok, [string]$Detail = '') {
    if ($Ok) { $script:passes++; Write-Host "PASS  $Name" }
    else     { $script:fails++;  Write-Host "FAIL  $Name $Detail" }
}
function Throws([scriptblock]$Block) { try { & $Block | Out-Null; $false } catch { $true } }

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if ($isAdmin) { throw 'Run these tests WITHOUT admin, so the admin-only refusals can be checked safely.' }

# ---------------------------------------------------------------- build the scratch tree
if ((Test-Path -LiteralPath $Scratch) -and (Get-ChildItem -LiteralPath $Scratch -Force)) {
    throw "Scratch folder must be new or empty: $Scratch"   # never recursive-delete anything here
}
$userTemp = Join-Path $Scratch 'fakeuser\AppData\Local\Temp'
$winTemp  = Join-Path $Scratch 'fakewin\Temp'
$outside  = Join-Path $Scratch 'outside'
$old = (Get-Date).AddDays(-2)

function New-TestFile([string]$Path, [bool]$IsOld, [int]$Size = 1000) {
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $Path) | Out-Null
    [IO.File]::WriteAllBytes($Path, (New-Object byte[] $Size))
    if ($IsOld) { (Get-Item -LiteralPath $Path).LastWriteTime = $old }
}
function New-TestDir([string]$Path, [bool]$IsOld) {
    New-Item -ItemType Directory -Force -Path $Path | Out-Null
    if ($IsOld) { (Get-Item -LiteralPath $Path).CreationTime = $old }
}

New-TestFile "$userTemp\old1.tmp" $true
New-TestFile "$userTemp\new1.tmp" $false
New-TestFile "$userTemp\sub\old2.tmp" $true
New-TestFile "$userTemp\sub\new2.tmp" $false
New-TestFile "$userTemp\sub2\deeper\old3.tmp" $true
New-TestFile "$userTemp\locked.tmp" $true
New-TestFile "$userTemp\readonly.tmp" $true
(Get-Item -LiteralPath "$userTemp\readonly.tmp").IsReadOnly = $true
New-TestFile "$userTemp\Prefetch\old.pf" $true
New-TestFile "$userTemp\x\WinSxS\old.dll" $true
New-TestFile "$userTemp\DriverStore\old.inf" $true
New-TestFile "$outside\old5.tmp" $true
New-Item -ItemType Junction -Path "$userTemp\link" -Target $outside | Out-Null
New-TestDir "$userTemp\oldempty" $true
New-TestDir "$userTemp\newempty" $false
foreach ($d in 'sub', 'sub2', 'sub2\deeper') { (Get-Item -LiteralPath "$userTemp\$d").CreationTime = $old }
New-TestFile "$winTemp\old6.tmp" $true
New-TestFile "$winTemp\new6.tmp" $false

# ---------------------------------------------------------------- path safety
Check 'accepts fake user Temp' (-not (Throws { Assert-TempRoot $userTemp '\AppData\Local\Temp' }))
Check 'rejects C:\Windows'            (Throws { Assert-TempRoot 'C:\Windows' '\AppData\Local\Temp' })
Check 'rejects C:\'                   (Throws { Assert-TempRoot 'C:\' '\Temp' })
Check 'rejects relative path'         (Throws { Assert-TempRoot 'AppData\Local\Temp' '\AppData\Local\Temp' })
Check 'rejects WinSxS in path'        (Throws { Assert-TempRoot 'C:\Windows\WinSxS\Temp' '\Temp' })
Check 'rejects Prefetch in path'      (Throws { Assert-TempRoot 'C:\Windows\Prefetch\Temp' '\Temp' })
Check 'rejects missing folder'        (Throws { Assert-TempRoot (Join-Path $Scratch 'nope\AppData\Local\Temp') '\AppData\Local\Temp' })
$jRoot = Join-Path $Scratch 'jroot\AppData\Local'
New-Item -ItemType Directory -Force -Path $jRoot | Out-Null
New-Item -ItemType Junction -Path "$jRoot\Temp" -Target $outside | Out-Null
Check 'rejects junction as root'      (Throws { Assert-TempRoot "$jRoot\Temp" '\AppData\Local\Temp' })
Check 'protected-path detection'      ((Test-ProtectedPath 'C:\Windows\WinSxS') -and (Test-ProtectedPath 'C:\a\DriverStore\b') -and
                                       -not (Test-ProtectedPath 'C:\a\WinSxSbackup\b'))

# ---------------------------------------------------------------- disk cleanup block list
$b = Get-BlockedCategories @('Temporary Files', 'Update Cleanup', 'Thumbnail Cache', 'Device Driver Packages', 'Recycle Bin', 'DownloadsFolder')
Check 'blocks the 4 unsafe Disk Cleanup categories' ($b.Count -eq 4) ($b -join '; ')
Check 'allows safe categories' ((Get-BlockedCategories @('Temporary Files', 'Thumbnail Cache')).Count -eq 0)

# ---------------------------------------------------------------- measure (read-only)
$clean = Join-Path $scripts 'Clean-Nitro.ps1'
$json = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $clean -Measure -UserTemp $userTemp -WindowsTemp $winTemp
$m = ($json | Select-Object -Last 1) | ConvertFrom-Json
Check 'measure: 5 old files in user Temp (links + protected excluded)' ($m.UserTemp.OldFiles -eq 5) "got $($m.UserTemp.OldFiles)"
Check 'measure: 5000 old bytes'        ($m.UserTemp.OldBytes -eq 5000) "got $($m.UserTemp.OldBytes)"
Check 'measure: windows temp readable' ($m.WindowsTemp.Readable -and $m.WindowsTemp.OldFiles -eq 1)
Check 'measure: recycle bin read'      ($m.RecycleBin.Bytes -ge 0)
Check 'measure: deleted nothing'       ((Get-ChildItem -LiteralPath $userTemp -Recurse -Force -File).Count -ge 10)
$mReal = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $clean -Measure -UserTemp $userTemp
$mr = ($mReal | Select-Object -Last 1) | ConvertFrom-Json
Check 'measure: real C:\Windows\Temp reported unreadable without admin' (-not $mr.WindowsTemp.Readable)

# ---------------------------------------------------------------- refusals (nothing runs)
function Invoke-Clean([string[]]$ArgList) {
    $ErrorActionPreference = 'Continue'   # child stderr must not abort the test run
    $out = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $clean @ArgList 2>&1 | ForEach-Object { "$_" }
    [pscustomobject]@{ Code = $LASTEXITCODE; Out = ($out -join ' ') }
}
$r = Invoke-Clean @('-UserTemp', $userTemp, '-Items', 'Bogus', '-WindowsTemp', $winTemp)
Check 'refuses unknown item'                     ($r.Code -ne 0 -and $r.Out -match 'Unknown item')
$r = Invoke-Clean @('-UserTemp', $userTemp, '-Items', 'DiskCleanup', '-WindowsTemp', $winTemp)
Check 'refuses Disk Cleanup without admin'      ($r.Code -ne 0 -and $r.Out -match 'need admin')
$r = Invoke-Clean @('-UserTemp', $userTemp, '-Items', 'WindowsTemp')
Check 'refuses real Windows Temp without admin' ($r.Code -ne 0 -and $r.Out -match 'need admin')
$r = Invoke-Clean @('-UserTemp', 'C:\Windows', '-Items', 'UserTemp', '-WindowsTemp', $winTemp)
Check 'refuses a non-Temp user folder'          ($r.Code -ne 0 -and $r.Out -match 'must end with')

# ---------------------------------------------------------------- real run on the scratch tree
$resultFile = Join-Path $Scratch 'result.json'
$lock = [IO.File]::Open("$userTemp\locked.tmp", 'Open', 'Read', 'None')
try {
    $r = Invoke-Clean @('-UserTemp', $userTemp, '-WindowsTemp', $winTemp, '-Items', 'UserTemp,WindowsTemp',
                        '-ResultFile', $resultFile, '-LogDir', (Join-Path $Scratch 'logs'))
} finally { $lock.Close() }
Check 'clean run exit code 0' ($r.Code -eq 0) $r.Out

$gone = 'old1.tmp', 'sub\old2.tmp', 'sub2\deeper\old3.tmp', 'oldempty', 'sub2'
$kept = 'new1.tmp', 'sub\new2.tmp', 'locked.tmp', 'readonly.tmp', 'Prefetch\old.pf', 'x\WinSxS\old.dll',
        'DriverStore\old.inf', 'link', 'newempty', 'sub'
foreach ($g in $gone) { Check "deleted  $g" (-not (Test-Path -LiteralPath "$userTemp\$g")) }
foreach ($k in $kept) { Check "kept     $k" (Test-Path -LiteralPath "$userTemp\$k") }
Check 'kept     junction target outside\old5.tmp' (Test-Path -LiteralPath "$outside\old5.tmp")
Check 'deleted  fakewin\Temp\old6.tmp'            (-not (Test-Path -LiteralPath "$winTemp\old6.tmp"))
Check 'kept     fakewin\Temp\new6.tmp'            (Test-Path -LiteralPath "$winTemp\new6.tmp")

$res = Get-Content -LiteralPath $resultFile -Raw | ConvertFrom-Json
Check 'result: user Temp freed 3000 bytes'    ($res.Items.UserTemp.FreedBytes -eq 3000) "got $($res.Items.UserTemp.FreedBytes)"
Check 'result: user Temp skipped 2 (locked + read-only)' ($res.Items.UserTemp.Note -match '2 in use/skipped') $res.Items.UserTemp.Note
Check 'result: windows Temp freed 1000 bytes' ($res.Items.WindowsTemp.FreedBytes -eq 1000)
Check 'result: total 4000 bytes'              ($res.TotalFreedBytes -eq 4000)
Check 'result: log written'                   (Test-Path -LiteralPath $res.LogFile)
Check 'result: Recycle Bin and Disk Cleanup not run' (-not $res.Items.RecycleBin -and -not $res.Items.DiskCleanup)

# ---------------------------------------------------------------- byte counts over 2 GB (Int64)
$big  = [long]3090201405        # the Recycle Bin size that broke [math]::Max(0, ...)
$five = [long]5GB
Check 'regression: old [math]::Max(0, x) pattern throws over 2 GB' (Throws { [math]::Max(0, $big - [long]0) })
Check 'diff: 3,090,201,405 - 0'        ((Get-PositiveDifference $big 0) -eq $big -and (Get-PositiveDifference $big 0) -is [long])
Check 'diff: never negative'           ((Get-PositiveDifference 0 $big) -eq 0)
Check 'diff: (5 GB + 3.09 GB) - 5 GB'  ((Get-PositiveDifference ($five + $big) $five) -eq $big)

$script:rbSizes = @([pscustomobject]@{ Bytes = $big; Items = [long]259 }, [pscustomobject]@{ Bytes = [long]0; Items = [long]0 })
$script:rbCall = 0
$rb = Invoke-RecycleBinItem -GetSize { $script:rbSizes[$script:rbCall++] } -Clear { }
Check 'recycle bin: 3,090,201,405 bytes freed' ($rb.FreedBytes -eq $big) "got $($rb.FreedBytes)"
Check 'recycle bin: 259 items removed'         ($rb.Note -eq '259 items removed') $rb.Note
$script:rbSizes = @([pscustomobject]@{ Bytes = ($five + $big); Items = [long]1000 }, [pscustomobject]@{ Bytes = $big; Items = [long]10 })
$script:rbCall = 0
$rb = Invoke-RecycleBinItem -GetSize { $script:rbSizes[$script:rbCall++] } -Clear { }
Check 'recycle bin: partial empty frees 5 GB'  ($rb.FreedBytes -eq $five) "got $($rb.FreedBytes)"

# Parentheses matter: in @(a, b + c) the comma binds first, giving (a, b) + c.
$script:free = @([long]80GB, ([long]80GB + $five)); $script:freeCall = 0
$gain = Measure-FreeSpaceGain -Action { } -GetFree { $script:free[$script:freeCall++] }
Check 'disk cleanup: 5 GB free-space gain'     ($gain -eq $five) "got $gain"
$script:free = @([long]80GB, ([long]80GB - $big)); $script:freeCall = 0
Check 'disk cleanup: free space dropped -> 0'  ((Measure-FreeSpaceGain -Action { } -GetFree { $script:free[$script:freeCall++] }) -eq 0)

$items = [ordered]@{
    DiskCleanup = [ordered]@{ FreedBytes = $big;  Note = 'x' }
    UserTemp    = [ordered]@{ FreedBytes = $five; Note = 'y' }
    RecycleBin  = [ordered]@{ FreedBytes = $big;  Note = '259 items removed' }
}
$sum = New-CleanupSummary -Results $items -FreeBefore ([long]80GB) -FreeAfter ([long]80GB + $five + 2 * $big) -LogFile 'C:\x.log'
$expectedTotal = $five + 2 * $big     # 11,549,111,930
Check 'summary: total 11,549,111,930 bytes' ($sum.TotalFreedBytes -eq $expectedTotal -and $sum.TotalFreedBytes -is [long])
$jsonFile = Join-Path $Scratch 'big-result.json'
$sum | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $jsonFile -Encoding UTF8     # as Clean-Nitro does
$back = Get-Content -LiteralPath $jsonFile -Raw | ConvertFrom-Json
Check 'json: RecycleBin 3,090,201,405 survives round trip' ($back.Items.RecycleBin.FreedBytes -eq $big)
Check 'json: UserTemp 5 GB survives round trip'            ($back.Items.UserTemp.FreedBytes -eq $five)
Check 'json: total survives round trip'                    ($back.TotalFreedBytes -eq $expectedTotal)
Check 'json: free-after survives round trip'               ($back.FreeAfter -eq ([long]80GB + $expectedTotal))

# End to end through Clean-Nitro.ps1 with one sparse 3,090,201,405-byte file (uses ~no disk space).
$bigTemp = Join-Path $Scratch 'bigtree\fakeuser\AppData\Local\Temp'
New-Item -ItemType Directory -Force -Path $bigTemp | Out-Null
$bigFile = Join-Path $bigTemp 'huge.tmp'
[IO.File]::WriteAllBytes($bigFile, [byte[]]@())
$ErrorActionPreference = 'Continue'
& fsutil.exe sparse setflag $bigFile 1 2>&1 | Out-Null
$sparseOk = ($LASTEXITCODE -eq 0)
$ErrorActionPreference = 'Stop'
if ($sparseOk) {
    $fs = [IO.File]::Open($bigFile, 'Open', 'ReadWrite', 'None'); $fs.SetLength($big); $fs.Close()
    (Get-Item -LiteralPath $bigFile).LastWriteTime = $old
    $bigResult = Join-Path $Scratch 'big-e2e.json'
    $r = Invoke-Clean @('-UserTemp', $bigTemp, '-WindowsTemp', $winTemp, '-Items', 'UserTemp',
                        '-ResultFile', $bigResult, '-LogDir', (Join-Path $Scratch 'logs'))
    $e2e = Get-Content -LiteralPath $bigResult -Raw | ConvertFrom-Json
    Check 'e2e: 3,090,201,405-byte file reported freed' ($r.Code -eq 0 -and $e2e.Items.UserTemp.FreedBytes -eq $big) "got $($e2e.Items.UserTemp.FreedBytes) / $($r.Out)"
    Check 'e2e: total matches'                          ($e2e.TotalFreedBytes -eq $big)
    Check 'e2e: file deleted'                           (-not (Test-Path -LiteralPath $bigFile))
} else {
    Write-Host 'SKIP  e2e 3 GB file: fsutil could not mark it sparse without admin (not writing 3 GB)'
    Remove-Item -LiteralPath $bigFile
}

# clean up the scratch tree (read-only flag first)
(Get-Item -LiteralPath "$userTemp\readonly.tmp").IsReadOnly = $false

Write-Host ''
Write-Host "$passes passed, $fails failed"
if ($fails) { exit 1 }
