# Runs another script from this folder with a transcript, so the output of an
# elevated (UAC) window can be read afterwards. Exit code 0 = success, 1 = failure.

param(
    [Parameter(Mandatory)][string]$Script,
    [Parameter(Mandatory)][string]$LogFile,
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$ScriptArgs
)

Start-Transcript -LiteralPath $LogFile -Force | Out-Null
$code = 0
try {
    & (Join-Path $PSScriptRoot $Script) @ScriptArgs
    Write-Host 'RESULT: OK'
} catch {
    Write-Host "RESULT: FAILED - $($_.Exception.Message)"
    $code = 1
} finally {
    Stop-Transcript | Out-Null
}
exit $code
