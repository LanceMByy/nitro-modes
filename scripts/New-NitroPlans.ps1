# Step 2: create (or re-apply settings to) the two Nitro power plans.
# Needs admin. Does NOT activate either plan. Safe to re-run: existing Nitro plans
# recorded in config\plans.json are reused and their settings re-applied.

. (Join-Path $PSScriptRoot 'NitroCommon.ps1')

if (-not (Test-Path -LiteralPath $OriginalFile)) {
    throw 'No backup found. Run Backup-PowerPlan.ps1 first.'
}

# Values: percent for CPU states; seconds for timers (0 = never).
# PERFBOOSTMODE: 0 = Disabled, 2 = Aggressive.
$plans = [ordered]@{
    Performance = @{
        Name        = 'Nitro Performance'
        Description = 'Nitro Modes: full performance (min CPU 5%, max 100%, boost aggressive)'
        Template    = $GuidHighPerformance
        Settings    = @(
            @{ Sub = 'SUB_PROCESSOR'; Key = 'PROCTHROTTLEMIN'; AC = 5;   DC = 5   }
            @{ Sub = 'SUB_PROCESSOR'; Key = 'PROCTHROTTLEMAX'; AC = 100; DC = 100 }
            @{ Sub = 'SUB_PROCESSOR'; Key = 'PERFBOOSTMODE';   AC = 2;   DC = 2   }
            @{ Sub = 'SUB_SLEEP';     Key = 'STANDBYIDLE';     AC = 0;   DC = 900 }
            @{ Sub = 'SUB_VIDEO';     Key = 'VIDEOIDLE';       AC = 900; DC = 300 }
            # 12th-gen hybrid CPU: the same limits for the P-core class, where Windows exposes it.
            @{ Sub = 'SUB_PROCESSOR'; Key = 'PROCTHROTTLEMIN1'; AC = 5;   DC = 5;   Optional = $true }
            @{ Sub = 'SUB_PROCESSOR'; Key = 'PROCTHROTTLEMAX1'; AC = 100; DC = 100; Optional = $true }
            # Energy saver: never turned on by this plan (see Set-EnergySaver.ps1).
            @{ Sub = 'SUB_ENERGYSAVER'; Key = 'ESBATTTHRESHOLD'; AC = 0; DC = 0; Optional = $true }
            # Energy saver never dims the screen (100% = full brightness), in both plans.
            @{ Sub = 'SUB_ENERGYSAVER'; Key = 'ESBRIGHTNESS';    AC = 100; DC = 100; Optional = $true }
        )
    }
    Battery = @{
        Name        = 'Nitro Battery'
        Description = 'Nitro Modes: battery saver (max CPU 99% = no Turbo Boost, boost disabled)'
        Template    = $GuidBalanced
        Settings    = @(
            @{ Sub = 'SUB_PROCESSOR'; Key = 'PROCTHROTTLEMIN'; AC = 5;    DC = 5   }
            @{ Sub = 'SUB_PROCESSOR'; Key = 'PROCTHROTTLEMAX'; AC = 99;   DC = 99  }
            @{ Sub = 'SUB_PROCESSOR'; Key = 'PERFBOOSTMODE';   AC = 0;    DC = 0   }
            @{ Sub = 'SUB_SLEEP';     Key = 'STANDBYIDLE';     AC = 1800; DC = 600 }
            @{ Sub = 'SUB_VIDEO';     Key = 'VIDEOIDLE';       AC = 600;  DC = 180 }
            @{ Sub = 'SUB_PROCESSOR'; Key = 'PROCTHROTTLEMIN1'; AC = 5;  DC = 5;  Optional = $true }
            @{ Sub = 'SUB_PROCESSOR'; Key = 'PROCTHROTTLEMAX1'; AC = 99; DC = 99; Optional = $true }
            # Energy saver on at 100% = always on while this plan runs on battery.
            @{ Sub = 'SUB_ENERGYSAVER'; Key = 'ESBATTTHRESHOLD'; AC = 100; DC = 100; Optional = $true }
            # ...but it never dims the screen (100% = full brightness): brightness is yours.
            @{ Sub = 'SUB_ENERGYSAVER'; Key = 'ESBRIGHTNESS';    AC = 100; DC = 100; Optional = $true }
        )
    }
}

$saved  = Read-JsonFile $PlansFile
$result = [ordered]@{}

foreach ($mode in $plans.Keys) {
    $def  = $plans[$mode]
    $guid = $null
    if ($saved -and $saved.$mode -and (Test-SchemeExists $saved.$mode.Guid)) {
        $guid = $saved.$mode.Guid
        Write-Host "$($def.Name): reusing existing plan $guid"
    } else {
        try {
            $out = (Invoke-Powercfg '/duplicatescheme' $def.Template) -join ' '
        } catch {
            if ($def.Template -eq $GuidBalanced) { throw }
            Write-Host "Could not duplicate High performance ($($_.Exception.Message)); using Balanced as the template instead."
            $out = (Invoke-Powercfg '/duplicatescheme' $GuidBalanced) -join ' '
        }
        if ($out -notmatch "($GuidPattern)") { throw "Could not read new GUID from: $out" }
        $guid = $Matches[1].ToLower()
        Invoke-Powercfg '/changename' $guid $def.Name $def.Description | Out-Null
        Write-Host "$($def.Name): created $guid"
    }

    foreach ($s in $def.Settings) {
        try {
            Invoke-Powercfg '/setacvalueindex' $guid $s.Sub $s.Key $s.AC | Out-Null
            Invoke-Powercfg '/setdcvalueindex' $guid $s.Sub $s.Key $s.DC | Out-Null
            Write-Host ("  {0,-17} AC={1,-5} DC={2}" -f $s.Key, $s.AC, $s.DC)
        } catch {
            if ($s.Optional) { Write-Host "  $($s.Key): not available on this system, skipped" } else { throw }
        }
    }
    $result[$mode] = [ordered]@{ Guid = $guid; Name = $def.Name }
}

Write-JsonFile $PlansFile $result
Write-Host "Saved plan GUIDs to $PlansFile"

# Same saved display brightness in both plans (copied from the active plan), so switching
# between them never changes the brightness. Does not change which plan is active.
try {
    Sync-NitroBrightness ([pscustomobject]$result) | ForEach-Object { Write-Host $_ }
} catch {
    Write-Host "Brightness settings not synced: $($_.Exception.Message)"
}
