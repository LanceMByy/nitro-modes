# Read-only guard, PowerShell side. Sets NITRO_READ_ONLY=1 and checks that every power-plan
# change is refused while reading still works. Each refused call is chosen so that even a
# broken guard would change nothing (fake plan GUID, current values).
# A before/after snapshot of both Nitro plans proves nothing changed. Run without admin:
#   powershell -NoProfile -ExecutionPolicy Bypass -File tests\Test-ReadOnlyGuard.ps1

$ErrorActionPreference = 'Stop'
$env:NITRO_READ_ONLY = '1'
$scripts = Join-Path (Split-Path -Parent $PSScriptRoot) 'scripts'
. (Join-Path $scripts 'NitroCommon.ps1')

$script:fails = 0; $script:passes = 0
function Check([string]$Name, [bool]$Ok, [string]$Detail = '') {
    if ($Ok) { $script:passes++; Write-Host "PASS  $Name" }
    else     { $script:fails++;  Write-Host "FAIL  $Name $Detail" }
}
function ErrorOf([scriptblock]$Block) { try { & $Block | Out-Null; '' } catch { $_.Exception.Message } }
function Invoke-Child([string]$Script, [string[]]$ArgList) {
    $prev = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { $out = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $scripts $Script) @ArgList 2>&1 | ForEach-Object { "$_" } }
    finally { $ErrorActionPreference = $prev }
    [pscustomobject]@{ Code = $LASTEXITCODE; Out = ($out -join "`n") }
}

$plans = Read-JsonFile $PlansFile
$havePlans = [bool]($plans -and $plans.Performance -and $plans.Battery -and
                    (Test-SchemeExists $plans.Performance.Guid) -and (Test-SchemeExists $plans.Battery.Guid))
if (-not $havePlans) {
    Write-Host 'Note: the Nitro plans are not created on this PC (fresh clone?): checking the active plan only.'
}
function Get-Snapshot {
    $s = [ordered]@{ Active = (Get-ActiveScheme).Guid }
    if (-not $havePlans) { return "Active=$($s.Active)" }
    foreach ($mode in 'Performance', 'Battery') {
        $v = Get-PlanValue $plans.$mode.Guid 'SUB_ENERGYSAVER' 'ESBATTTHRESHOLD'
        $s["$mode.AC"] = $v.AC; $s["$mode.DC"] = $v.DC
    }
    foreach ($mode in 'Performance', 'Battery') {             # brightness settings too
        $b = Get-PlanValue $plans.$mode.Guid 'SUB_VIDEO' 'VIDEONORMALLEVEL'
        $e = Get-PlanValue $plans.$mode.Guid 'SUB_ENERGYSAVER' 'ESBRIGHTNESS'
        $s["$mode.Brightness"] = "$($b.AC)/$($b.DC)"; $s["$mode.SaverBrightness"] = "$($e.AC)/$($e.DC)"
    }
    ($s.GetEnumerator() | ForEach-Object { "$($_.Key)=$($_.Value)" }) -join ' '
}

# ---------------------------------------------------------------- reading still works
$before = Get-Snapshot
Write-Host "Before: $before"
Check 'read: /getactivescheme'  ((Get-ActiveScheme).Guid -match $GuidPattern)
if ($havePlans) {
    Check 'read: /qh plan value'    ($before -match 'Battery.DC=\d+')
    $q = Invoke-Child 'Set-EnergySaver.ps1' @('-Query')
    Check 'read: Set-EnergySaver -Query' ($q.Code -eq 0 -and $q.Out -match '"Battery":\d+') $q.Out
} else {
    $v = Get-PlanValue (Get-ActiveScheme).Guid 'SUB_PROCESSOR' 'PROCTHROTTLEMAX'
    Check 'read: /qh plan value (active plan)' ($v.AC -is [int])
    Write-Host 'SKIP  Set-EnergySaver -Query: needs the Nitro plans'
}

# ---------------------------------------------------------------- every change is refused
$fake = '00000000-0000-0000-0000-000000000000'
$writes = @(
    @('/setactive', $fake),
    @('/setacvalueindex', $fake, 'SUB_ENERGYSAVER', 'ESBATTTHRESHOLD', '0'),
    @('/setdcvalueindex', $fake, 'SUB_ENERGYSAVER', 'ESBATTTHRESHOLD', '0'),
    @('/delete', $fake),
    @('/duplicatescheme', $fake),
    @('/changename', $fake, 'x'),
    @('/import', 'C:\nitro-guard-test-does-not-exist.pow'),
    @('/export', 'C:\nitro-guard-test-does-not-exist.pow', $fake),
    @('/SETACTIVE', $fake)
)
foreach ($w in $writes) {
    Check "refused: powercfg $($w -join ' ')" ((ErrorOf { Invoke-Powercfg @w }) -match 'Read-only mode')
}
Check 'refused: Assert-WritesAllowed' ((ErrorOf { Assert-WritesAllowed 'test' }) -match 'Read-only mode')

# The exact script that slipped. Set mode writes Battery 100 / Performance 0, so only run it
# when those are already the values (then even a broken guard changes nothing).
if ($before -match 'Performance.AC=0 Performance.DC=0 Battery.AC=100 Battery.DC=100') {
    $r = Invoke-Child 'Set-EnergySaver.ps1' @()
    Check 'refused: Set-EnergySaver.ps1 (set mode)' ($r.Code -ne 0 -and $r.Out -match 'Read-only mode') $r.Out
    $log = Join-Path $env:TEMP "nitro-guard-test-$PID.log"
    $r = Invoke-Child 'Invoke-Logged.ps1' @('-Script', 'Set-EnergySaver.ps1', '-LogFile', $log)
    Check 'refused: via Invoke-Logged wrapper' ($r.Code -eq 1 -and $r.Out -match 'Read-only mode') $r.Out
    Remove-Item -LiteralPath $log -ErrorAction SilentlyContinue
} else {
    Write-Host 'SKIP  Set-EnergySaver set mode: plan values differ from what it would write'
}

# ---------------------------------------------------------------- nothing changed
$after = Get-Snapshot
Write-Host "After:  $after"
Check 'no power-plan value or active plan changed' ($before -eq $after)

Write-Host ''
Write-Host "$passes passed, $fails failed"
if ($fails) { exit 1 }
