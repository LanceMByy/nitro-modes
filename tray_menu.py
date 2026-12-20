"""Tray menu layout and confirm texts. No Windows calls here, so it can be unit-tested.

build_menu() takes any object with these members:
    status() -> Status          choose(mode)          startup_enabled() -> bool
    toggle_startup()            open_logs()           cleanup()
    restore()                   quit()                battery_line() -> str | None
    settings (nitro_settings.Settings)                toggle_notifications()
    toggle_brightness()         energy_saver_enabled() -> bool | None
    toggle_energy_saver()
"""

from __future__ import annotations

import pystray

from nitro_core import AUTO, BATTERY, PERFORMANCE, Status

PLAN_NAMES = {PERFORMANCE: "Performance", BATTERY: "Battery"}


def brightness_label(settings) -> str:
    """e.g. 'Brightness per mode (Battery 40%)'."""
    parts = [f"{PLAN_NAMES[p]} {settings.brightness_for(p)}%"
             for p in (PERFORMANCE, BATTERY) if settings.brightness_for(p) is not None]
    return f"Brightness per mode ({', '.join(parts) or 'none set'})"


def status_line(status: Status) -> str:
    """Top menu line, e.g. 'Now: Performance (Auto, on charger)'."""
    return status.tooltip().split("\n")[0].replace("Nitro Modes: ", "Now: ")


def quit_question(status: Status) -> str | None:
    """Question to ask before quitting, or None to quit without asking (Auto)."""
    if not status.locked:
        return None
    return f"You're locked to {PLAN_NAMES[status.mode]}. Quit anyway?"


def restore_confirm_text(original_name: str) -> str:
    return (
        "Restore original plan?\n\n"
        "This will:\n"
        f"  1. switch to the {original_name} power plan,\n"
        "  2. delete both Nitro plans (Nitro Performance and Nitro Battery),\n"
        "      including their Energy saver setting,\n"
        "  3. put the screen brightness back if Nitro Modes changed it,\n"
        "  4. close Nitro Modes.\n\n"
        "To use Nitro Modes again, re-create the plans by running "
        "scripts\\New-NitroPlans.ps1 in an admin PowerShell.\n\n"
        "Windows will ask for admin permission."
    )


def build_menu(app) -> pystray.Menu:
    def mode_item(label: str, mode: str) -> pystray.MenuItem:
        return pystray.MenuItem(label, lambda icon, item: app.choose(mode),
                                checked=lambda item: app.status().mode == mode, radio=True)

    settings = pystray.Menu(
        pystray.MenuItem("Start at login", lambda icon, item: app.toggle_startup(),
                         checked=lambda item: app.startup_enabled()),
        pystray.MenuItem("Notify when the mode switches", lambda icon, item: app.toggle_notifications(),
                         checked=lambda item: app.settings.notifications),
        pystray.MenuItem(lambda item: brightness_label(app.settings),
                         lambda icon, item: app.toggle_brightness(),
                         checked=lambda item: app.settings.brightness_enabled),
        pystray.MenuItem("Energy saver in Battery mode", lambda icon, item: app.toggle_energy_saver(),
                         checked=lambda item: app.energy_saver_enabled() is True),
        pystray.MenuItem("Open log folder", lambda icon, item: app.open_logs()),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Restore original plan...", lambda icon, item: app.restore()),
    )
    return pystray.Menu(
        pystray.MenuItem(lambda item: status_line(app.status()), None, enabled=False),
        pystray.MenuItem(lambda item: app.battery_line() or "", None, enabled=False,
                         visible=lambda item: app.battery_line() is not None),
        pystray.Menu.SEPARATOR,
        mode_item("Auto", AUTO),
        mode_item("Performance (locked)", PERFORMANCE),
        mode_item("Battery (locked)", BATTERY),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Clean up disk...", lambda icon, item: app.cleanup()),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Settings", settings),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit", lambda icon, item: app.quit()),
    )
