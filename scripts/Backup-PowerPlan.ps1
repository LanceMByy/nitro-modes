# Step 1: back up the currently active power plan (run once, before any change).
# Exports it to backup\ and records its GUID and name in backup\original.json.
# Refuses to overwrite an existing backup, so a later run can never replace the
# original with a Nitro plan. Use -Force only if you really mean to re-take it.

param([switch]$Force)

. (Join-Path $PSScriptRoot 'NitroCommon.ps1')

if ((Test-Path -LiteralPath $OriginalFile) -and -not $Force) {
    $existing = Read-JsonFile $OriginalFile
    Write-Host "Backup already exists: $($existing.Name) ($($existing.Guid)) -> $($existing.ExportFile). Nothing done."
    return
}

$active = Get-ActiveScheme
if ($active.Name -like 'Nitro *') {
    throw "Active plan is '$($active.Name)', a Nitro plan. Switch to your original plan before backing up."
}

if (-not (Test-Path -LiteralPath $BackupDir)) { New-Item -ItemType Directory -Path $BackupDir | Out-Null }
$safeName   = ($active.Name -replace '[^\w\-]', '_')
$exportFile = Join-Path $BackupDir "$safeName-$($active.Guid).pow"

try {
    Invoke-Powercfg '/export' $exportFile $active.Guid | Out-Null
    if (-not (Test-Path -LiteralPath $exportFile) -or (Get-Item -LiteralPath $exportFile).Length -eq 0) {
        throw "Export file is missing or empty: $exportFile"
    }
} catch {
    # Do not leave a half-written backup behind.
    Remove-Item -LiteralPath $exportFile -ErrorAction SilentlyContinue
    throw
}

Write-JsonFile $OriginalFile ([ordered]@{
    Guid       = $active.Guid
    Name       = $active.Name
    ExportFile = (Split-Path -Leaf $exportFile)
    BackedUpAt = (Get-Date).ToString('s')
})

Write-Host "Backed up '$($active.Name)' ($($active.Guid)) to $exportFile"
