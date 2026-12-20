"""Tray menu layout and confirm texts. No Windows calls here, so it can be unit-tested.

build_menu() takes any object with these members:
    status() -> Status          choose(mode)          startup_enabled() -> bool
    toggle_startup()            open_logs()           cleanup()
    restore()                   quit()                battery_line() -> str | None
    energy_saver_enabled() -> bool | None             toggle_energy_saver()
    settings (nitro_settings.Settings)                toggle_refresh()
"""

from __future__ import annotations

import pystray

from nitro_core import AUTO, BATTERY, PERFORMANCE, Status

PLAN_NAMES = {PERFORMANCE: "Performance", BATTERY: "Battery"}


def refresh_label(settings) -> str:
    """e.g. 'Refresh rate per mode (Performance highest, Battery 60 Hz)'."""
    def rate(v):
        return "highest" if v == "max" else f"{v} Hz"
    parts = [f"{PLAN_NAMES[p]} {rate(settings.refresh_for(p))}"
             for p in (PERFORMANCE, BATTERY) if settings.refresh_for(p) is not None]
    return f"Refresh rate per mode ({', '.join(parts) or 'none set'})"


def status_line(status: Status) -> str:
    """Top menu line, e.g. 'Now: Performance (Auto, on charger)'."""
    return status.tooltip().split("\n")[0].replace("Nitro Modes: ", "Now: ")


def quit_question(status: Status) -> str | None:
    """Question to ask before quitting, or None to quit without asking (Auto)."""
    if not status.locked:
        return None
    return f"You're locked to {PLAN_NAMES[status.mode]}. Quit anyway?"


UNDO_LABEL = "Undo all changes and quit..."


def restore_confirm_text(original_name: str) -> str:
    """Confirm text for UNDO_LABEL (the dialog defaults to No)."""
    return (
        "Undo all changes and quit?\n\n"
        "Nitro Modes will:\n"
        f"  1. switch back to the {original_name} power plan,\n"
        "  2. delete both Nitro plans (Nitro Performance and Nitro Battery),\n"
        "  3. put the screen's refresh rate back,\n"
        "  4. close.\n\n"
        "Windows will ask for admin permission.\n\n"
        "To use Nitro Modes again later, run scripts\\New-NitroPlans.ps1 "
        "in an admin PowerShell."
    )


def build_menu(app) -> pystray.Menu:
    def mode_item(label: str, mode: str) -> pystray.MenuItem:
        return pystray.MenuItem(label, lambda icon, item: app.choose(mode),
                                checked=lambda item: app.status().mode == mode, radio=True)

    settings = pystray.Menu(
        pystray.MenuItem("Start at login", lambda icon, item: app.toggle_startup(),
                         checked=lambda item: app.startup_enabled()),
        pystray.MenuItem(lambda item: refresh_label(app.settings),
                         lambda icon, item: app.toggle_refresh(),
                         checked=lambda item: app.settings.refresh_enabled),
        pystray.MenuItem("Energy saver in Battery mode", lambda icon, item: app.toggle_energy_saver(),
                         checked=lambda item: app.energy_saver_enabled() is True),
        pystray.MenuItem("Open log folder", lambda icon, item: app.open_logs()),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem(UNDO_LABEL, lambda icon, item: app.restore()),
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
