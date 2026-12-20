# Built-in screen brightness through the documented WMI classes WmiMonitorBrightness /
# WmiMonitorBrightnessMethods (no admin). External monitors don't expose these classes,
# so only the laptop screen is ever read or changed.
#   Brightness.ps1          prints the current brightness (0-100)
#   Brightness.ps1 -Set 40  sets it to 40%, then prints the current brightness

[CmdletBinding()]
param([ValidateRange(0, 100)][int]$Set)

$ErrorActionPreference = 'Stop'

if ($PSBoundParameters.ContainsKey('Set')) {
    if ($env:NITRO_READ_ONLY -eq '1') { throw 'Read-only mode (NITRO_READ_ONLY=1): refused to change the brightness.' }
    $methods = @(Get-CimInstance -Namespace root\wmi -ClassName WmiMonitorBrightnessMethods | Where-Object Active)
    if (-not $methods) { throw 'No built-in screen with brightness control found.' }
    # Timeout 0 = no time limit for this level.
    $methods | Invoke-CimMethod -MethodName WmiSetBrightness `
        -Arguments @{ Timeout = [uint32]0; Brightness = [byte]$Set } | Out-Null
}

$now = @(Get-CimInstance -Namespace root\wmi -ClassName WmiMonitorBrightness | Where-Object Active)
if (-not $now) { throw 'No built-in screen with brightness control found.' }
$now[0].CurrentBrightness
