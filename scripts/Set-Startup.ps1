# Start at login: creates or removes "Nitro Modes.lnk" in the user's Startup folder.
# The shortcut runs the tray app with the project's venv pythonw.exe (no console window).
# No admin needed; nothing outside the Startup folder is changed.

param(
    [Parameter(Mandatory, ParameterSetName = 'On')][switch]$Enable,
    [Parameter(Mandatory, ParameterSetName = 'Off')][switch]$Disable,
    [string]$Folder = [Environment]::GetFolderPath('Startup')   # overridable for testing
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$lnk  = Join-Path $Folder 'Nitro Modes.lnk'

if ($Disable) {
    if (Test-Path -LiteralPath $lnk) { Remove-Item -LiteralPath $lnk; Write-Host "Removed $lnk" }
    else { Write-Host "Not present: $lnk" }
    return
}

$pythonw = Join-Path $root '.venv\Scripts\pythonw.exe'
$app     = Join-Path $root 'nitro_modes.py'
foreach ($f in $pythonw, $app) { if (-not (Test-Path -LiteralPath $f)) { throw "Missing: $f" } }

$shell = New-Object -ComObject WScript.Shell
$s = $shell.CreateShortcut($lnk)
$s.TargetPath       = $pythonw
$s.Arguments        = "`"$app`""
$s.WorkingDirectory = $root
$s.Description      = 'Nitro Modes power-mode tray app'
$s.Save()
Write-Host "Created $lnk"
