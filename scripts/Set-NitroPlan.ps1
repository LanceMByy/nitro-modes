# Activates one plan: Performance, Battery, or Original (the backed-up plan).
# Only runs powercfg /setactive. Prints the plan that is active afterwards.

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

$active = Get-ActiveScheme
if ($active.Guid -eq $target.Guid) {
    Write-Host "Already active: $($active.Name)"
} else {
    Invoke-Powercfg '/setactive' $target.Guid | Out-Null
    $active = Get-ActiveScheme
    if ($active.Guid -ne $target.Guid) { throw "Switch did not take effect; active is $($active.Name)." }
    Write-Host "Active: $($active.Name) ($($active.Guid))"
}
