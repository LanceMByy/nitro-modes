# Stop mode switches from changing the screen brightness, using plan settings only
# (powercfg; Nitro Modes itself never sets the brightness). See NitroCommon.ps1:
#   1. Energy saver brightness (ESBRIGHTNESS) = 100% in both Nitro plans: Energy saver
#      no longer dims the screen in Battery mode.
#   2. Saved display brightness (SUB_VIDEO, AC and DC): the active plan's saved level is
#      copied into the other Nitro plan, so both plans carry the same level.
# The screen brightness itself is not changed by this script.
#
#   Sync-PlanBrightness.ps1          apply (the Nitro plans are yours: no admin needed;
#                                     if powercfg says access denied, run it as admin)
#   Sync-PlanBrightness.ps1 -Query   print the values of both Nitro plans (read only)
# Restore-Original.ps1 deletes both plans, which removes these values too.

[CmdletBinding()]   # unknown arguments are an error, not silently ignored
param([switch]$Query)

. (Join-Path $PSScriptRoot 'NitroCommon.ps1')

$plans = Read-JsonFile $PlansFile
if (-not $plans -or -not $plans.Performance -or -not $plans.Battery) {
    throw 'Nitro plans not created yet. Run New-NitroPlans.ps1.'
}

function Show-Values {
    $v = Get-NitroBrightness $plans
    foreach ($mode in $v.Keys) {
        Write-Host ("{0,-18} display brightness AC {1,3}% DC {2,3}%   Energy saver brightness AC {3,3}% DC {4,3}%" -f
            $plans.$mode.Name, $v[$mode].Brightness.AC, $v[$mode].Brightness.DC,
            $v[$mode].SaverBrightness.AC, $v[$mode].SaverBrightness.DC)
    }
}

if ($Query) {
    Show-Values
    return
}

Write-Host 'Before:'
Show-Values
Sync-NitroBrightness $plans | ForEach-Object { Write-Host $_ }
Write-Host 'After:'
Show-Values
