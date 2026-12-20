# One-off brightness fix for the existing Nitro plans, plan settings only (powercfg;
# Nitro Modes itself never sets the brightness). See NitroCommon.ps1:
#   1. Energy saver brightness (ESBRIGHTNESS) = 100% in both Nitro plans: Energy saver
#      no longer dims the screen in Battery mode.
#   2. The active plan's saved display brightness is carried over into the other Nitro
#      plan (the same copy step the app does before every switch).
# The screen brightness itself is not changed by this script.
#
#   Sync-PlanBrightness.ps1          apply (the Nitro plans are yours: no admin needed;
#                                     if powercfg says access denied, run it as admin)
#   Sync-PlanBrightness.ps1 -Query   print Energy saver brightness of both plans (read only)
# Restore-Original.ps1 deletes both plans, which removes these values too.

[CmdletBinding()]   # unknown arguments are an error, not silently ignored
param([switch]$Query)

. (Join-Path $PSScriptRoot 'NitroCommon.ps1')

$plans = Read-JsonFile $PlansFile
if (-not $plans -or -not $plans.Performance -or -not $plans.Battery) {
    throw 'Nitro plans not created yet. Run New-NitroPlans.ps1.'
}

function Show-Values {
    $v = Get-SaverBrightness $plans
    foreach ($mode in $v.Keys) {
        Write-Host ("{0,-18} Energy saver brightness AC {1,3}% DC {2,3}%" -f $plans.$mode.Name, $v[$mode].AC, $v[$mode].DC)
    }
}

if ($Query) {
    Show-Values
    return
}

Sync-NitroBrightness $plans | ForEach-Object { Write-Host $_ }
Show-Values
