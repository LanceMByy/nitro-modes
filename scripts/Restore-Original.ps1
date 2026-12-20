# Restore: re-activate the original (backed-up) plan, then delete both Nitro plans.
# Needs admin. If the original plan was removed, it is re-imported from the backup file.

. (Join-Path $PSScriptRoot 'NitroCommon.ps1')

$original = Read-JsonFile $OriginalFile
if (-not $original) { throw 'No backup found (backup\original.json). Refusing to delete anything.' }

if (-not (Test-SchemeExists $original.Guid)) {
    $pow = Join-Path $BackupDir $original.ExportFile
    if (-not (Test-Path -LiteralPath $pow)) { throw "Original plan is gone and backup file is missing: $pow" }
    Invoke-Powercfg '/import' $pow $original.Guid | Out-Null
    Write-Host "Re-imported '$($original.Name)' from $pow"
}

Invoke-Powercfg '/setactive' $original.Guid | Out-Null
$active = Get-ActiveScheme
if ($active.Guid -ne $original.Guid) { throw "Could not activate original plan; active is $($active.Name)." }
Write-Host "Active: $($active.Name) ($($active.Guid))"

# Delete Nitro plans: those recorded in plans.json plus any leftover plan named 'Nitro *'.
$toDelete = @()
$plans = Read-JsonFile $PlansFile
if ($plans) { foreach ($p in $plans.PSObject.Properties) { $toDelete += $p.Value.Guid } }
$toDelete += (Get-SchemeList | Where-Object { $_.Name -like 'Nitro *' }).Guid
$toDelete = $toDelete | Where-Object { $_ -and $_ -ne $original.Guid } | Sort-Object -Unique

foreach ($g in $toDelete) {
    if (Test-SchemeExists $g) {
        Invoke-Powercfg '/delete' $g | Out-Null
        Write-Host "Deleted plan $g"
    }
}
if (Test-Path -LiteralPath $PlansFile) { Remove-Item -LiteralPath $PlansFile }
Write-Host 'Restore complete.'
