# Activates one plan: Performance, Battery, or Original (the backed-up plan).
# Runs powercfg /setactive, and before switching into a Nitro plan copies the current plan's
# saved display brightness into it (powercfg; if that fails it still switches).
# Prints what it did and the plan that is active afterwards.

param([Parameter(Mandatory)][ValidateSet('Performance', 'Battery', 'Original')][string]$Mode)

. (Join-Path $PSScriptRoot 'NitroCommon.ps1')

if ($Mode -eq 'Original') {
    $target = Read-JsonFile $OriginalFile
    if (-not $target) { throw 'No backup found (backup\original.json).' }
} else {
    $plans = Read-JsonFile $PlansFile
    if (-not $plans -or -not $plans.$Mode) { throw 'Nitro plans not created yet. Run New-NitroPlans.ps1.' }
    $target = $plans.$Mode
}

if (-not (Test-SchemeExists $target.Guid)) { throw "Plan '$($target.Name)' ($($target.Guid)) no longer exists." }

# Into a Nitro plan, the current plan's saved brightness is carried over first, so the switch
# keeps your brightness (see NitroCommon.ps1). The original plan is never written to.
$lines = Switch-NitroPlan $target -CarryBrightness:($Mode -ne 'Original')
$lines | ForEach-Object { Write-Host $_ }
