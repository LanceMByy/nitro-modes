# Plan-level brightness fix (no plan is changed by this test: read-only mode, fake GUIDs).
#   powershell -NoProfile -ExecutionPolicy Bypass -File tests\Test-PlanBrightness.ps1

$ErrorActionPreference = 'Stop'
$env:NITRO_READ_ONLY = '1'
$root    = Split-Path -Parent $PSScriptRoot
$scripts = Join-Path $root 'scripts'
. (Join-Path $scripts 'NitroCommon.ps1')

$script:fails = 0; $script:passes = 0
function Check([string]$Name, [bool]$Ok, [string]$Detail = '') {
    if ($Ok) { $script:passes++; Write-Host "PASS  $Name" }
    else     { $script:fails++;  Write-Host "FAIL  $Name $Detail" }
}
function ErrorOf([scriptblock]$Block) { try { & $Block | Out-Null; '' } catch { $_.Exception.Message } }
function Show($w) { ($w | ForEach-Object { "$($_.Guid.Substring(0,4)):$($_.Key)=$($_.AC)/$($_.DC)" }) -join ' ' }

$perf = '11111111-0000-0000-0000-000000000000'
$batt = '22222222-0000-0000-0000-000000000000'
$acer = '33333333-0000-0000-0000-000000000000'

# ---------------------------------------------------------------- what gets written (pure)
$w = @(Get-BrightnessWrites -NitroGuids $perf, $batt -ActiveGuid $batt -Source @{ AC = 61; DC = 55 })
Check 'Battery active: Energy saver brightness 100 in both plans' (
    @($w | Where-Object { $_.Key -eq 'ESBRIGHTNESS' -and $_.AC -eq 100 -and $_.DC -eq 100 }).Count -eq 2) (Show $w)
Check 'Battery active: its level is copied to Performance only' (
    (Show ($w | Where-Object Key -eq 'VIDEONORMALLEVEL')) -eq '1111:VIDEONORMALLEVEL=61/55') (Show $w)
Check 'the active plan''s own saved level is never written' (
    -not ($w | Where-Object { $_.Key -eq 'VIDEONORMALLEVEL' -and $_.Guid -eq $batt })) (Show $w)

$w = @(Get-BrightnessWrites -NitroGuids $perf, $batt -ActiveGuid $perf -Source @{ AC = 40; DC = 40 })
Check 'Performance active: its level is copied to Battery only' (
    (Show ($w | Where-Object Key -eq 'VIDEONORMALLEVEL')) -eq '2222:VIDEONORMALLEVEL=40/40') (Show $w)

$w = @(Get-BrightnessWrites -NitroGuids $perf, $batt -ActiveGuid $acer -Source @{ AC = 44; DC = 44 })
Check 'another plan active: both Nitro plans get its level' (
    (Show ($w | Where-Object Key -eq 'VIDEONORMALLEVEL')) -eq '1111:VIDEONORMALLEVEL=44/44 2222:VIDEONORMALLEVEL=44/44') (Show $w)
Check 'only these two settings are ever written' (
    -not ($w | Where-Object { $_.Key -notin 'ESBRIGHTNESS', 'VIDEONORMALLEVEL' }))

$w = @(Get-BrightnessWrites -NitroGuids $perf, $batt -ActiveGuid $batt -Source $null)
Check 'no saved level readable: no brightness level written' (
    -not ($w | Where-Object Key -eq 'VIDEONORMALLEVEL') -and $w.Count -eq 2) (Show $w)

# ---------------------------------------------------------------- read-only guard
$fakePlans = [pscustomobject]@{ Performance = @{ Guid = $perf }; Battery = @{ Guid = $batt } }
Check 'refused: Sync-NitroBrightness in read-only mode' (
    (ErrorOf { Sync-NitroBrightness $fakePlans }) -match 'Read-only mode')

$prev = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
try { $q = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $scripts 'Sync-PlanBrightness.ps1') -Query 2>&1 | ForEach-Object { "$_" } }
finally { $ErrorActionPreference = $prev }
Check 'read: Sync-PlanBrightness -Query' ($LASTEXITCODE -eq 0 -and ($q -join "`n") -match 'Nitro Battery\s+display brightness AC\s+\d+%') ($q -join "`n")

# ---------------------------------------------------------------- New-NitroPlans matches
$np = Get-Content -LiteralPath (Join-Path $scripts 'New-NitroPlans.ps1') -Raw
Check 'New-NitroPlans: Energy saver brightness 100 in both plans' (
    ([regex]::Matches($np, "Key = 'ESBRIGHTNESS';\s+AC = 100; DC = 100")).Count -eq 2)
Check 'New-NitroPlans: syncs the saved display brightness' ($np -match 'Sync-NitroBrightness')
Check 'New-NitroPlans: Battery plan never dims via Energy saver' ($np -notmatch "ESBRIGHTNESS';\s+AC = (?!100)")

Write-Host ''
Write-Host "$passes passed, $fails failed"
if ($fails) { exit 1 }
