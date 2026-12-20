# Brightness carry-over and Energy saver brightness. No plan is changed by this test:
# read-only mode, fake GUIDs, and for the switch tests fake powercfg functions that only
# record what would be run.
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
function Pair($v) { if ($null -eq $v) { 'none' } else { "$($v.AC)/$($v.DC)" } }

$perf = '11111111-0000-0000-0000-000000000000'
$batt = '22222222-0000-0000-0000-000000000000'
$acer = '33333333-0000-0000-0000-000000000000'

# ---------------------------------------------------------------- what is carried over (pure)
Check 'carries exactly the current plan''s AC and DC' ((Pair (Get-BrightnessCarry @{ AC = 61; DC = 55 } @{ AC = 40; DC = 40 })) -eq '61/55')
Check 'any level is copied as it is (0 and 100 too)' (
    (Pair (Get-BrightnessCarry @{ AC = 0; DC = 100 } @{ AC = 50; DC = 50 })) -eq '0/100')
Check 'nothing when both plans already match' ($null -eq (Get-BrightnessCarry @{ AC = 40; DC = 40 } @{ AC = 40; DC = 40 }))
Check 'nothing when the current level is unknown' ($null -eq (Get-BrightnessCarry $null @{ AC = 40; DC = 40 }))
Check 'carries when the target level is unknown' ((Pair (Get-BrightnessCarry @{ AC = 30; DC = 20 } $null)) -eq '30/20')

# ---------------------------------------------------------------- real read-only guard
$fakePlans = [pscustomobject]@{ Performance = @{ Guid = $perf }; Battery = @{ Guid = $batt } }
Check 'refused: Sync-NitroBrightness in read-only mode' (
    (ErrorOf { Sync-NitroBrightness $fakePlans }) -match 'Read-only mode')
function Get-PlanValue([string]$Guid, [string]$Sub, [string]$Key) {      # fake read, real guard
    if ($Guid -eq $batt) { [pscustomobject]@{ AC = 61; DC = 61 } } else { [pscustomobject]@{ AC = 40; DC = 40 } }
}
Check 'refused: carry-over write in read-only mode' ((ErrorOf { Copy-PlanBrightness $batt $perf }) -match 'Read-only mode')

$prev = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
try { $q = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $scripts 'Sync-PlanBrightness.ps1') -Query 2>&1 | ForEach-Object { "$_" } }
finally { $ErrorActionPreference = $prev }
if (Test-Path -LiteralPath $PlansFile) {
    Check 'read: Sync-PlanBrightness -Query' ($LASTEXITCODE -eq 0 -and ($q -join "`n") -match 'Nitro Battery\s+Energy saver brightness AC\s+\d+%') ($q -join "`n")
} else {           # fresh clone: says what to run first, changes nothing
    Check 'read: Sync-PlanBrightness -Query without plans says to create them' (
        $LASTEXITCODE -ne 0 -and ($q -join "`n") -match 'Run New-NitroPlans\.ps1') ($q -join "`n")
}

# ---------------------------------------------------------------- the switch, with fake powercfg
# From here on every powercfg function is a fake that records; nothing reaches powercfg.exe.
$script:calls = @(); $script:active = $null; $script:levels = @{}; $script:failOn = ''
function Assert-WritesAllowed([string]$What) { }
function Invoke-Powercfg {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Arguments)
    $script:calls += ($Arguments -join ' ')
    if ($script:failOn -and ($Arguments -join ' ') -match $script:failOn) { throw "powercfg failed (test)" }
    switch ($Arguments[0]) {
        '/setactive'       { $script:active = $Arguments[1] }
        '/setacvalueindex' { $script:levels[$Arguments[1]].AC = [int]$Arguments[4] }
        '/setdcvalueindex' { $script:levels[$Arguments[1]].DC = [int]$Arguments[4] }
    }
}
function Get-ActiveScheme { [pscustomobject]@{ Guid = $script:active; Name = "plan $($script:active.Substring(0,4))" } }
function Get-PlanValue([string]$Guid, [string]$Sub, [string]$Key) {
    if ($script:failOn -eq 'read') { throw "could not read (test)" }
    $l = $script:levels[$Guid]; [pscustomobject]@{ AC = $l.AC; DC = $l.DC }
}
function Reset([string]$Active, $Levels, [string]$FailOn = '') {
    $script:calls = @(); $script:active = $Active; $script:failOn = $FailOn
    $script:levels = @{}; foreach ($k in $Levels.Keys) { $script:levels[$k] = @{ AC = $Levels[$k][0]; DC = $Levels[$k][1] } }
}
function Writes { @($script:calls | Where-Object { $_ -like '/set*valueindex*' }) }

# Battery -> Performance: your Battery level (61/55) goes into Performance first.
Reset $batt @{ $perf = 40, 40; $batt = 61, 55 }
$out = Switch-NitroPlan @{ Guid = $perf; Name = 'Nitro Performance' } -CarryBrightness
Check 'switch: level copied into the target, then switched' (
    ($script:calls -join ' | ') -eq "/setacvalueindex $perf SUB_VIDEO VIDEONORMALLEVEL 61 | /setdcvalueindex $perf SUB_VIDEO VIDEONORMALLEVEL 55 | /setactive $perf") ($script:calls -join ' | ')
Check 'switch: target now carries your level, yours untouched' (
    (Pair $script:levels[$perf]) -eq '61/55' -and (Pair $script:levels[$batt]) -eq '61/55') "$(Pair $script:levels[$perf]) $(Pair $script:levels[$batt])"
Check 'switch: the log says what was carried over' (($out -join ' ') -match 'carried over: AC 61% / DC 55% \(was AC 40% / DC 40%\).*Active:') ($out -join ' ')

# And back: nothing to write any more.
$out = Switch-NitroPlan @{ Guid = $batt; Name = 'Nitro Battery' } -CarryBrightness
Check 'switch back with equal levels: no write, just the switch' (
    ($script:calls[-1] -eq "/setactive $batt") -and (Writes).Count -eq 2) ($script:calls -join ' | ')

# You moved the slider in Performance (stored there by Windows): Battery gets it.
Reset $perf @{ $perf = 25, 25; $batt = 61, 55 }
Switch-NitroPlan @{ Guid = $batt } -CarryBrightness | Out-Null
Check 'your new slider level follows you into the other plan' ((Pair $script:levels[$batt]) -eq '25/25')
Check 'the current (source) plan is never written' (-not ((Writes) -match $perf))

# Copy fails at the write: logged, still switches.
Reset $batt @{ $perf = 40, 40; $batt = 61, 61 } -FailOn 'setacvalueindex'
$out = Switch-NitroPlan @{ Guid = $perf } -CarryBrightness
Check 'copy write fails: still switches' ($script:active -eq $perf -and $script:calls[-1] -eq "/setactive $perf") ($script:calls -join ' | ')
Check 'copy write fails: says so in the log' (($out -join ' ') -match 'Brightness carry-over failed, switching anyway: powercfg failed') ($out -join ' ')

# Copy fails at the read (e.g. setting not available): still switches.
Reset $batt @{ $perf = 40, 40; $batt = 61, 61 } -FailOn 'read'
function Get-ActiveScheme { [pscustomobject]@{ Guid = $script:active; Name = 'x' } }
$out = Switch-NitroPlan @{ Guid = $perf } -CarryBrightness
Check 'copy read fails: no write, still switches' ($script:active -eq $perf -and (Writes).Count -eq 0) ($script:calls -join ' | ')
Check 'copy read fails: says so in the log' (($out -join ' ') -match 'carry-over failed, switching anyway: could not read') ($out -join ' ')

# Copy and switch both fail: the switch error still names the carry-over failure.
Reset $batt @{ $perf = 40, 40; $batt = 61, 61 } -FailOn 'setacvalueindex|setactive'
$err = ErrorOf { Switch-NitroPlan @{ Guid = $perf } -CarryBrightness }
Check 'switch fails too: error keeps the carry-over note' ($err -match 'powercfg failed \(test\) \[Brightness carry-over failed') $err

# Restore's switch to the original plan: no carry-over, the original plan is never written.
Reset $batt @{ $acer = 44, 44; $batt = 61, 61 }
Switch-NitroPlan @{ Guid = $acer } | Out-Null
Check 'into the original plan: no brightness write' ((Writes).Count -eq 0 -and $script:active -eq $acer) ($script:calls -join ' | ')

# Already active: nothing at all.
Reset $perf @{ $perf = 40, 40; $batt = 61, 61 }
$out = Switch-NitroPlan @{ Guid = $perf } -CarryBrightness
Check 'already active: nothing run' ($script:calls.Count -eq 0 -and ($out -join ' ') -match 'Already active') ($script:calls -join ' | ')

# Set-NitroPlan.ps1 carries over into Nitro plans only.
$snp = Get-Content -LiteralPath (Join-Path $scripts 'Set-NitroPlan.ps1') -Raw
Check 'Set-NitroPlan: carry-over on, except into the original plan' ($snp -match "Switch-NitroPlan \`$target -CarryBrightness:\(\`$Mode -ne 'Original'\)")

# ---------------------------------------------------------------- New-NitroPlans matches
$np = Get-Content -LiteralPath (Join-Path $scripts 'New-NitroPlans.ps1') -Raw
Check 'New-NitroPlans: Energy saver brightness 100 in both plans' (
    ([regex]::Matches($np, "Key = 'ESBRIGHTNESS';\s+AC = 100; DC = 100")).Count -eq 2)
Check 'New-NitroPlans: carries the saved level into the new plans' ($np -match 'Sync-NitroBrightness')

Write-Host ''
Write-Host "$passes passed, $fails failed"
if ($fails) { exit 1 }
