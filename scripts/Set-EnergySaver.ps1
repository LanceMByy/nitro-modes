# Energy saver per Nitro plan, through each plan's own "Charge level" setting
# (SUB_ENERGYSAVER / ESBATTTHRESHOLD = turn Energy saver on at or below this battery %):
#   Nitro Battery     100% -> Windows turns Energy saver on whenever this plan runs on battery
#   Nitro Performance   0% -> Windows never turns it on by itself
# Windows has no supported way to switch Energy saver on directly, so this is the fallback.
#
#   Set-EnergySaver.ps1          (admin) Nitro Battery 100%, Nitro Performance 0%
#   Set-EnergySaver.ps1 -Off     (admin) both 0%: Battery mode no longer turns Energy saver on
#   Set-EnergySaver.ps1 -Query   (no admin) prints the current values as JSON
# Restore-Original.ps1 deletes both plans, which removes these values too.

[CmdletBinding()]   # unknown arguments are an error, not silently ignored
param([switch]$Off, [switch]$Query)

. (Join-Path $PSScriptRoot 'NitroCommon.ps1')

$plans = Read-JsonFile $PlansFile
if (-not $plans -or -not $plans.Performance -or -not $plans.Battery) {
    throw 'Nitro plans not created yet. Run New-NitroPlans.ps1.'
}

function Get-Thresholds {
    $r = [ordered]@{}
    foreach ($mode in 'Battery', 'Performance') {
        $r[$mode] = (Get-PlanValue $plans.$mode.Guid 'SUB_ENERGYSAVER' 'ESBATTTHRESHOLD').DC
    }
    $r
}

if ($Query) {
    [pscustomobject](Get-Thresholds) | ConvertTo-Json -Compress
    return
}

Assert-WritesAllowed 'change the Energy saver level of the Nitro plans'

$want = [ordered]@{ Battery = $(if ($Off) { 0 } else { 100 }); Performance = 0 }
foreach ($mode in $want.Keys) {
    $guid = $plans.$mode.Guid
    Invoke-Powercfg '/setacvalueindex' $guid 'SUB_ENERGYSAVER' 'ESBATTTHRESHOLD' $want[$mode] | Out-Null
    Invoke-Powercfg '/setdcvalueindex' $guid 'SUB_ENERGYSAVER' 'ESBATTTHRESHOLD' $want[$mode] | Out-Null
}

# A changed value of the active plan takes effect when the plan is activated again.
$active = Get-ActiveScheme
if ($active.Guid -in @($plans.Battery.Guid, $plans.Performance.Guid)) {
    Invoke-Powercfg '/setactive' $active.Guid | Out-Null
}

$now = Get-Thresholds
foreach ($mode in $want.Keys) {
    if ($now[$mode] -ne $want[$mode]) { throw "$($plans.$mode.Name): Energy saver level is $($now[$mode])%, expected $($want[$mode])%." }
    Write-Host ("{0}: Energy saver turns on at {1}% battery" -f $plans.$mode.Name, $now[$mode])
}
