# Nitro Modes

A small Windows 11 tray app that switches an Acer Nitro laptop between a fast
**Performance** setup on the charger and a quiet, long-lasting **Battery** setup when
unplugged. It works through ordinary Windows power plans (`powercfg`) and documented
Windows display settings; nothing is hidden in the registry.

Made for and tested on an **Acer Nitro AN515-58** (Intel i5-12500H, RTX 3060 Laptop,
built-in 2560x1440 165 Hz screen) running **Windows 11**. Other laptops may work, but
they have not been tested.

<!-- Screenshots: add images to docs/screenshots/ and uncomment.
![Tray menu](docs/screenshots/tray-menu.png)
![Settings submenu](docs/screenshots/settings-menu.png)
![Clean-up dialog](docs/screenshots/cleanup-dialog.png)
-->

## What it does

**Three modes**, picked from the tray menu:

| Mode | What happens |
|---|---|
| **Auto** (default) | On the charger: Performance. On battery: Battery. Waits 10 seconds after you plug in or unplug before switching, so a loose cable doesn't make it flip back and forth. |
| **Performance (locked)** | Always Performance, plugged in or not. |
| **Battery (locked)** | Always Battery, plugged in or not. |

**The two power plans** it creates:

| | Nitro Performance | Nitro Battery |
|---|---|---|
| CPU maximum | 100% | 99% (Turbo Boost off) |
| Processor boost | Aggressive | Disabled |
| Screen refresh rate | Highest the screen supports (165 Hz) | 60 Hz |
| Energy saver | Never turned on by the plan | On whenever this plan runs on battery |
| Screen off (charger / battery) | 15 min / 5 min | 10 min / 3 min |
| Sleep (charger / battery) | Never / 15 min | 30 min / 10 min |

- **Refresh rate**: only the built-in screen is changed, only to rates Windows lists as
  supported, and only after Windows has accepted the mode in a test. External monitors
  and a duplicated display are never touched. Your own rate comes back on Quit, on
  **Undo all changes and quit** and when you turn the feature off. The change isn't saved
  in Windows, so a restart also brings your own setting back.
- **Energy saver** comes on in Battery mode without dimming the screen.
- **Brightness is yours**: the app never sets the brightness. Windows keeps a saved
  brightness per power plan, so before each switch the app copies the current plan's
  saved level into the next plan; the screen stays as bright as you set it.
- **Battery line** in the menu: charge, time left, and battery health (from Windows' own
  battery report).
- **Disk clean-up** (asks first, shows how much space was freed): your Temp folder,
  Windows Temp, the Recycle Bin, and Windows Disk Cleanup. Only files older than one day;
  files in use are skipped; Prefetch, WinSxS and the driver store are never touched.

The tray icon shows the mode at a glance: **P** (orange) = Performance, **B** (green) =
Battery; a circle means Auto, a rounded square means locked.

## Requirements

- Windows 11
- Python 3 (developed and tested with Python 3.14), from [python.org](https://www.python.org/)
- An administrator account for the one-time setup (Windows asks through the normal UAC
  prompt). Day-to-day mode switching needs no admin rights.
- Python packages (installed in step 2): `pystray`, `pillow`, `psutil`

## Setup

1. **Get the code**

   ```powershell
   git clone https://github.com/LanceMByy/nitro-modes.git
   cd nitro-modes
   ```

2. **Create a virtual environment and install the packages**

   ```powershell
   py -3 -m venv .venv
   .venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

3. **Back up your current power plan, then create the two Nitro plans** in an
   *administrator* PowerShell, from the project folder:

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\Backup-PowerPlan.ps1
   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\New-NitroPlans.ps1
   ```

   Run the backup first, while your usual plan is still active: it saves that plan to
   `backup\` (an export plus `original.json`), and that is what **Undo all changes and quit**
   switches back to later. It never overwrites an existing backup. `New-NitroPlans.ps1` creates the two
   plans and writes their IDs to `config\plans.json`; it refuses to run without the backup.
   Neither script switches your active plan. Both files are specific to your PC, so they
   are not part of the repository (see `.gitignore`).

4. **(Optional) Try the refresh-rate switch once.** This switches the built-in screen to
   the other rate and asks "Keep?" for 15 seconds; anything but **Keep** (including doing
   nothing) puts your rate back:

   ```powershell
   .venv\Scripts\python.exe refresh_check.py
   ```

5. **Start the app** (no console window):

   ```powershell
   .venv\Scripts\pythonw.exe nitro_modes.py
   ```

   To have it start with Windows, tick **Settings ▸ Start at login** in the tray menu.

## Using the tray menu

Right-click the tray icon (it may be under the **^** "hidden icons" arrow):

```
Now: Performance (Auto, on charger)
Battery 100% · plugged in · health 73%
───────────────
● Auto
○ Performance (locked)
○ Battery (locked)
───────────────
Clean up disk...
───────────────
Settings ▸   Start at login
             Refresh rate per mode (Performance highest, Battery 60 Hz)
             Energy saver in Battery mode
             Open log folder
             ─────────────
             Undo all changes and quit...
───────────────
Quit
```

- **Auto / Performance / Battery**: pick a mode. The choice is remembered.
- **Clean up disk...**: measures first, shows a checklist with sizes, then asks Windows
  for admin rights and shows how much was freed.
- **Settings ▸ Refresh rate per mode** and **Energy saver in Battery mode**: tick or
  untick to turn each feature on or off.
- **Settings ▸ Open log folder**: the app log is in `%APPDATA%\NitroModes\app.log`;
  clean-up and restore logs are in the project's `logs\` folder.
- **Settings ▸ Undo all changes and quit...**: asks first (No is the default), then see
  *Safety* below.
- **Quit**: closes the app and puts your refresh rate back. The active power plan stays
  as it is. When a mode is locked, it asks first.

The refresh rates can be changed in `config\settings.json`:

```json
{ "refresh_rate": { "enabled": true, "performance": "max", "battery": 60 } }
```

## Safety

- **No registry edits.** Power settings go through `powercfg`; the refresh rate through
  Windows' display settings API, with a test first and a check afterwards.
- **No services, Defender or Windows Update changes, no overclocking or undervolting,
  and no device is ever disabled.**
- **Undo all changes and quit.** *Settings ▸ Undo all changes and quit...* switches back to
  the plan you backed up in step 3 (on the author's laptop: the Acer plan), deletes both
  Nitro plans (and with them their Energy saver and brightness settings), puts the screen's
  refresh rate back and closes the app.
  To also remove the startup shortcut, untick **Start at login** first. Deleted clean-up
  files are not restored, which is why clean-up only removes temporary files and asks
  first.
- Admin rights are only requested through the normal Windows UAC prompt, for setup,
  clean-up and Undo all changes.

## Tests

The tests use fakes for Windows: they never switch a power plan, change the refresh rate,
or delete real files. A read-only guard (`NITRO_READ_ONLY=1`) refuses any real change
even if a test goes wrong. No admin needed.

```powershell
# Python tests
.venv\Scripts\python.exe -m unittest discover -s tests

# PowerShell tests
powershell -NoProfile -ExecutionPolicy Bypass -File tests\Test-ReadOnlyGuard.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File tests\Test-PlanBrightness.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File tests\Test-Cleanup.ps1 -Scratch C:\Temp\nitro-cleanup-test
```

`Test-Cleanup.ps1` builds its test files inside the `-Scratch` folder (use a new, empty
folder) and never touches your real Temp folders or Recycle Bin. Before setup step 3,
`Test-ReadOnlyGuard.ps1` and `Test-PlanBrightness.ps1` check what they can and skip the
parts that need the Nitro plans; after setup they also check those plans (read only).

## License

[MIT](LICENSE) © LanceMByy
