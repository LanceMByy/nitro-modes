# Starts one of this folder's scripts as administrator (Windows shows a UAC prompt),
# waits for it, then prints its log. Used only for the one-time setup scripts and
# Restore, which need admin rights for powercfg /export, /duplicatescheme and /delete.

param(
    [Parameter(Mandatory)][ValidateSet('Backup-PowerPlan.ps1', 'New-NitroPlans.ps1', 'Restore-Original.ps1')]
    [string]$Script,
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$ScriptArgs
)

$logDir = Join-Path (Split-Path -Parent $PSScriptRoot) 'logs'
if (-not (Test-Path -LiteralPath $logDir)) { New-Item -ItemType Directory -Path $logDir | Out-Null }
$logFile = Join-Path $logDir ("{0}-{1}.log" -f [IO.Path]::GetFileNameWithoutExtension($Script), (Get-Date -Format 'yyyyMMdd-HHmmss'))

$argList = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File',
             "`"$(Join-Path $PSScriptRoot 'Invoke-Logged.ps1')`"",
             '-Script', $Script, '-LogFile', "`"$logFile`"") + $ScriptArgs

try {
    $p = Start-Process -FilePath 'powershell.exe' -Verb RunAs -ArgumentList $argList -WindowStyle Hidden -Wait -PassThru
} catch {
    Write-Host "UAC prompt was declined or could not be shown. Nothing was run. ($($_.Exception.Message))"
    exit 2
}

if (Test-Path -LiteralPath $logFile) { Get-Content -LiteralPath $logFile } else { Write-Host "No log written: $logFile" }
Write-Host "Exit code: $($p.ExitCode)"
exit $p.ExitCode
