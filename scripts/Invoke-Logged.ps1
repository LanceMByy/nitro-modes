# Runs another script from this folder with a transcript, so the output of an
# elevated (UAC) window can be read afterwards. Exit code 0 = success, 1 = failure.

param(
    [Parameter(Mandatory)][string]$Script,
    [Parameter(Mandatory)][string]$LogFile,
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$ScriptArgs
)

function ConvertTo-NamedArgs([string[]]$Tokens) {
    # '-Name value' and bare '-Switch' tokens -> hashtable for splatting. Splatting the
    # string array itself would pass '-Switch' as a plain string, which a script without
    # [CmdletBinding()] quietly drops into $args.
    $named = [ordered]@{}
    for ($i = 0; $i -lt $Tokens.Count; $i++) {
        if ($Tokens[$i] -notmatch '^-(\w+)$') { throw "Unexpected argument '$($Tokens[$i])'; use -Name value." }
        $name = $Matches[1]
        if ($i + 1 -lt $Tokens.Count -and $Tokens[$i + 1] -notmatch '^-\w+$') { $named[$name] = $Tokens[++$i] }
        else { $named[$name] = $true }
    }
    $named
}

Start-Transcript -LiteralPath $LogFile -Force | Out-Null
$code = 0
try {
    $named = ConvertTo-NamedArgs $ScriptArgs
    & (Join-Path $PSScriptRoot $Script) @named
    Write-Host 'RESULT: OK'
} catch {
    Write-Host "RESULT: FAILED - $($_.Exception.Message)"
    $code = 1
} finally {
    Stop-Transcript | Out-Null
}
exit $code
