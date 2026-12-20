# Shared helpers for the Nitro Modes power-plan scripts.
# Only calls powercfg; never touches the registry, services or Defender.

$ErrorActionPreference = 'Stop'

$script:ProjectRoot = Split-Path -Parent $PSScriptRoot
$script:BackupDir   = Join-Path $ProjectRoot 'backup'
$script:ConfigDir   = Join-Path $ProjectRoot 'config'
$script:OriginalFile = Join-Path $BackupDir 'original.json'
$script:PlansFile    = Join-Path $ConfigDir 'plans.json'

# Built-in Windows scheme GUIDs used as templates.
$script:GuidHighPerformance = '8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c'
$script:GuidBalanced        = '381b4222-f694-41f0-9685-ff5bb260df2e'

$script:GuidPattern = '[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}'

# Read-only mode: with $env:NITRO_READ_ONLY = '1' (set by every test run) nothing may
# change a power plan. powercfg is then limited to these reading commands.
$script:PowercfgReadOnly = @('/list', '/l', '/getactivescheme', '/query', '/q', '/qh')

function Assert-WritesAllowed([string]$What) {
    if ($env:NITRO_READ_ONLY -eq '1') { throw "Read-only mode (NITRO_READ_ONLY=1): refused to $What." }
}

function Invoke-Powercfg {
    # Runs powercfg with the given arguments, throws if it fails, returns its output lines.
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Arguments)
    if (-not $Arguments -or $Arguments[0].ToLower() -notin $PowercfgReadOnly) {
        Assert-WritesAllowed "run powercfg $($Arguments -join ' ')"
    }
    # In PowerShell 5.1, stderr from a native exe under ErrorActionPreference=Stop throws
    # before we can read the exit code, so relax it just for this call.
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try { $out = & powercfg.exe @Arguments 2>&1 | ForEach-Object { "$_" } }
    finally { $ErrorActionPreference = $prev }
    if ($LASTEXITCODE -ne 0) {
        throw "powercfg $($Arguments -join ' ') failed (exit $LASTEXITCODE): $($out -join ' ')"
    }
    return $out
}

function Get-ActiveScheme {
    # Returns @{ Guid; Name } for the active power scheme.
    $line = (Invoke-Powercfg '/getactivescheme') -join ' '
    if ($line -notmatch "($GuidPattern)\s+\((.+)\)") { throw "Could not parse active scheme: $line" }
    [pscustomobject]@{ Guid = $Matches[1].ToLower(); Name = $Matches[2].Trim() }
}

function Get-SchemeList {
    # Returns every listed scheme as @{ Guid; Name; Active }.
    foreach ($line in Invoke-Powercfg '/list') {
        if ($line -match "($GuidPattern)\s+\((.+?)\)(\s*\*)?") {
            [pscustomobject]@{ Guid = $Matches[1].ToLower(); Name = $Matches[2].Trim(); Active = [bool]$Matches[3] }
        }
    }
}

function Test-SchemeExists([string]$Guid) {
    [bool](Get-SchemeList | Where-Object { $_.Guid -eq $Guid.ToLower() })
}

function Get-PlanValue([string]$Guid, [string]$Sub, [string]$Key) {
    # Reads one setting of a plan (no admin needed). Returns @{ AC; DC } as numbers.
    $out = (Invoke-Powercfg '/qh' $Guid $Sub $Key) -join "`n"
    $ac = [regex]::Match($out, 'Current AC Power Setting Index:\s*0x([0-9a-fA-F]+)')
    $dc = [regex]::Match($out, 'Current DC Power Setting Index:\s*0x([0-9a-fA-F]+)')
    if (-not ($ac.Success -and $dc.Success)) { throw "Could not read $Key of plan $Guid." }
    [pscustomobject]@{ AC = [Convert]::ToInt32($ac.Groups[1].Value, 16); DC = [Convert]::ToInt32($dc.Groups[1].Value, 16) }
}

# ---------------------------------------------------------------- brightness (plan settings only)
# Nitro Modes never sets the screen brightness and never picks a level. But Windows keeps a
# saved display brightness in every power plan, stores the brightness slider into the ACTIVE
# plan only, and applies a plan's saved level when that plan becomes active. Energy saver also
# dims the screen to its "Display brightness weight" (ESBRIGHTNESS, 70% by default).
# So, with powercfg only:
#   - just before each switch, Copy-PlanBrightness carries the current plan's saved level
#     (AC and DC) over into the plan being switched to: the switch keeps your brightness;
#   - Energy saver brightness is 100% in both Nitro plans: Energy saver doesn't dim.

function Get-BrightnessCarry($Source, $Target) {
    # Pure: what the carry-over writes into the target plan. Exactly the source plan's saved
    # AC and DC levels, never a level of its own; $null if unknown or already the same.
    if ($null -eq $Source) { return $null }
    if ($Target -and [int]$Target.AC -eq [int]$Source.AC -and [int]$Target.DC -eq [int]$Source.DC) { return $null }
    [pscustomobject]@{ AC = [int]$Source.AC; DC = [int]$Source.DC }
}

# The ONLY code in Nitro Modes that names the saved display brightness setting
# (tests\test_guard.py checks this). It copies a level between plans; nothing else.
function Copy-PlanBrightness([string]$FromGuid, [string]$ToGuid) {
    $sub, $key = 'SUB_VIDEO', 'VIDEONORMALLEVEL'
    $from = Get-PlanValue $FromGuid $sub $key
    $to   = Get-PlanValue $ToGuid $sub $key
    $w = Get-BrightnessCarry $from $to
    if (-not $w) { return "Saved brightness already the same (AC $($from.AC)% / DC $($from.DC)%)" }
    Assert-WritesAllowed "copy the saved display brightness into plan $ToGuid"
    Invoke-Powercfg '/setacvalueindex' $ToGuid $sub $key $w.AC | Out-Null
    Invoke-Powercfg '/setdcvalueindex' $ToGuid $sub $key $w.DC | Out-Null
    $now = Get-PlanValue $ToGuid $sub $key
    if ([int]$now.AC -ne $w.AC -or [int]$now.DC -ne $w.DC) {
        throw "copy did not take (now AC $($now.AC)% / DC $($now.DC)%, expected AC $($w.AC)% / DC $($w.DC)%)"
    }
    "Saved brightness carried over: AC $($w.AC)% / DC $($w.DC)% (was AC $($to.AC)% / DC $($to.DC)%)"
}

function Switch-NitroPlan($Target, [switch]$CarryBrightness) {
    # Activates $Target (@{ Guid; Name }). With -CarryBrightness, first copies the current
    # plan's saved brightness into it; if that fails, says so and switches anyway.
    # Returns lines for the log.
    $active = Get-ActiveScheme
    if ($active.Guid -eq $Target.Guid) { return "Already active: $($active.Name)" }
    $note = $null
    if ($CarryBrightness) {
        try { $note = Copy-PlanBrightness $active.Guid $Target.Guid }
        catch { $note = "Brightness carry-over failed, switching anyway: $($_.Exception.Message)" }
    }
    try { Invoke-Powercfg '/setactive' $Target.Guid | Out-Null }
    catch { if ($note) { throw "$($_.Exception.Message) [$note]" } else { throw } }
    $now = Get-ActiveScheme
    if ($now.Guid -ne $Target.Guid) { throw "Switch did not take effect; active is $($now.Name). [$note]" }
    if ($note) { $note }
    "Active: $($now.Name) ($($now.Guid))"
}

function Get-SaverBrightness($Plans) {
    # Read only: Energy saver brightness of both Nitro plans.
    $r = [ordered]@{}
    foreach ($mode in 'Performance', 'Battery') {
        $r[$mode] = Get-PlanValue $Plans.$mode.Guid 'SUB_ENERGYSAVER' 'ESBRIGHTNESS'
    }
    $r
}

function Sync-NitroBrightness($Plans) {
    # Energy saver brightness 100% in both Nitro plans, and the active plan's saved level
    # carried over into the other Nitro plan(s). Re-activates the active plan if it is a Nitro
    # plan, so the Energy saver value applies now (its saved level is unchanged, so the screen
    # stays as it is). Returns lines describing what was done.
    Assert-WritesAllowed 'change the brightness settings of the Nitro plans'
    $nitro = @($Plans.Performance.Guid, $Plans.Battery.Guid)
    foreach ($g in $nitro) {
        Invoke-Powercfg '/setacvalueindex' $g 'SUB_ENERGYSAVER' 'ESBRIGHTNESS' 100 | Out-Null
        Invoke-Powercfg '/setdcvalueindex' $g 'SUB_ENERGYSAVER' 'ESBRIGHTNESS' 100 | Out-Null
    }
    $active = Get-ActiveScheme
    foreach ($g in $nitro) {
        if ($g -eq $active.Guid) { continue }
        try { "Into ${g}: " + (Copy-PlanBrightness $active.Guid $g) }
        catch { "Saved brightness not copied into ${g}: $($_.Exception.Message)" }
    }
    if ($active.Guid -in $nitro) { Invoke-Powercfg '/setactive' $active.Guid | Out-Null }
    foreach ($g in $nitro) {
        $now = Get-PlanValue $g 'SUB_ENERGYSAVER' 'ESBRIGHTNESS'
        if ($now.AC -ne 100 -or $now.DC -ne 100) {
            throw "Energy saver brightness of plan $g is AC $($now.AC)% / DC $($now.DC)%, expected 100%."
        }
    }
    "Energy saver brightness: 100% in both Nitro plans (Energy saver no longer dims the screen)"
}

function Read-JsonFile([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return $null }
    Get-Content -LiteralPath $Path -Raw | ConvertFrom-Json
}

function Write-JsonFile([string]$Path, $Object) {
    $dir = Split-Path -Parent $Path
    if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir | Out-Null }
    $Object | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $Path -Encoding UTF8
}
