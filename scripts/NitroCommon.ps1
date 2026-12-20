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

function Read-JsonFile([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return $null }
    Get-Content -LiteralPath $Path -Raw | ConvertFrom-Json
}

function Write-JsonFile([string]$Path, $Object) {
    $dir = Split-Path -Parent $Path
    if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir | Out-Null }
    $Object | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $Path -Encoding UTF8
}
