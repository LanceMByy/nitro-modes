"""Clean-up confirm dialog: one checkbox per item, each with its measured size.

show_cleanup_dialog(measure) -> {"items": [...], "repick": bool} or None if cancelled.
`measure` is the JSON from scripts\\Clean-Nitro.ps1 -Measure.
"""

from __future__ import annotations

import ctypes
import tkinter as tk
from tkinter import ttk


def _make_dpi_aware() -> None:
    """Sharp text at Windows display scaling (otherwise Windows stretches a blurry bitmap)."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)   # per-monitor DPI not needed here
    except (AttributeError, OSError):
        pass


def fmt_size(b) -> str:
    if b is None or b < 0:
        return "unknown size"
    if b >= 1024 ** 3:
        return f"{b / 1024 ** 3:.2f} GB"
    if b >= 1024 ** 2:
        return f"{b / 1024 ** 2:.1f} MB"
    return f"{b / 1024:.0f} KB"


def describe_items(m: dict) -> list[dict]:
    """The dialog rows: key, title, detail text, default checked. Pure, so it can be tested."""
    ut, wt, rb, dc = m["UserTemp"], m["WindowsTemp"], m["RecycleBin"], m["DiskCleanup"]
    rows = [{
        "key": "UserTemp", "default": True,
        "title": f"Your Temp folder: {fmt_size(ut['OldBytes'])} older than 1 day",
        "detail": f"{ut['OldFiles']} files; whole folder {fmt_size(ut['TotalBytes'])}. {ut['Path']}",
    }]
    if wt.get("Readable"):
        wtitle = f"Windows Temp: {fmt_size(wt['OldBytes'])} older than 1 day"
        wdetail = f"{wt['OldFiles']} files. {wt['Path']}"
    else:
        wtitle = "Windows Temp: size needs admin to read"
        wdetail = f"Measured and shown after the clean-up. {wt['Path']}"
    rows.append({"key": "WindowsTemp", "default": True, "title": wtitle, "detail": wdetail})

    selected = dc.get("Selected") or []
    blocked = dc.get("Blocked") or []
    if not dc.get("Configured"):
        dtitle = "Windows Disk Cleanup: first run, you pick the categories"
        ddetail = ("Don't tick Windows Update Cleanup, Device driver packages, Recycle Bin or "
                   "Downloads; Disk Cleanup is skipped if you do. Size is known after it runs.")
    else:
        dtitle = f"Windows Disk Cleanup: {len(selected)} saved categories"
        ddetail = (", ".join(selected) or "none selected") + ". Size is known after it runs."
        if blocked:
            ddetail = "Will be SKIPPED until you untick: " + "; ".join(blocked)
    rows.append({"key": "DiskCleanup", "default": True, "title": dtitle, "detail": ddetail})

    rows.append({
        "key": "RecycleBin", "default": False,
        "title": f"Recycle Bin: {fmt_size(rb['Bytes'])}, {rb['Items']} items",
        "detail": "Permanent: empties everything in it (the 1-day rule does not apply).",
    })
    return rows


ITEM_NAMES = {"UserTemp": "Your Temp", "WindowsTemp": "Windows Temp",
              "DiskCleanup": "Disk Cleanup", "RecycleBin": "Recycle Bin"}


def format_result(res: dict) -> str:
    """Text for the 'space freed' message, from Clean-Nitro.ps1's -ResultFile JSON."""
    lines = []
    for key, item in (res.get("Items") or {}).items():
        note = f" ({item['Note']})" if item.get("Note") else ""
        lines.append(f"{ITEM_NAMES.get(key, key)}: {fmt_size(item.get('FreedBytes', 0))} freed{note}")
    lines.append("")
    lines.append(f"Total freed: {fmt_size(res.get('TotalFreedBytes', 0))}")
    lines.append(f"Free on C: {fmt_size(res.get('FreeBefore'))} -> {fmt_size(res.get('FreeAfter'))}")
    if res.get("LogFile"):
        lines.append(f"Log: {res['LogFile']}")
    return "\n".join(lines)


def show_cleanup_dialog(measure: dict, _auto=None) -> dict | None:
    """Blocking dialog. `_auto` is for tests only: a callback run once the window is up."""
    rows = describe_items(measure)
    dc = measure["DiskCleanup"]
    result: dict | None = None

    _make_dpi_aware()
    root = tk.Tk()
    root.title("Nitro Modes - Clean up disk")
    root.resizable(False, False)
    root.attributes("-topmost", True)
    frm = ttk.Frame(root, padding=14)
    frm.grid()

    ttk.Label(frm, text=f"Free on C: {fmt_size(measure.get('FreeBytes'))}. Choose what to clean:",
              font=("Segoe UI", 10, "bold")).grid(sticky="w", pady=(0, 8))

    vars_ = {}
    repick = tk.BooleanVar(value=bool(dc.get("Configured") and dc.get("Blocked")))
    for row in rows:
        v = tk.BooleanVar(value=row["default"])
        vars_[row["key"]] = v
        ttk.Checkbutton(frm, text=row["title"], variable=v).grid(sticky="w", pady=(6, 0))
        ttk.Label(frm, text=row["detail"], foreground="#555", wraplength=520).grid(sticky="w", padx=(24, 0))
        if row["key"] == "DiskCleanup" and dc.get("Configured"):
            ttk.Checkbutton(frm, text="Pick Disk Cleanup categories again first",
                            variable=repick).grid(sticky="w", padx=(24, 0))

    ttk.Label(frm, text=("Only files older than 1 day are deleted; files in use are skipped.\n"
                         "Prefetch, WinSxS and the driver store are never touched.\n"
                         "Windows will ask for admin permission (UAC)."),
              foreground="#555").grid(sticky="w", pady=(12, 8))

    btns = ttk.Frame(frm)
    btns.grid(sticky="e")

    def ok():
        nonlocal result
        result = {"items": [k for k, v in vars_.items() if v.get()], "repick": repick.get()}
        root.destroy()

    ok_btn = ttk.Button(btns, text="Clean up...", command=ok)
    ok_btn.grid(row=0, column=0, padx=4)
    ttk.Button(btns, text="Cancel", command=root.destroy).grid(row=0, column=1)

    def update_ok(*_):
        ok_btn.state(["!disabled"] if any(v.get() for v in vars_.values()) else ["disabled"])
    for v in vars_.values():
        v.trace_add("write", update_ok)

    root.protocol("WM_DELETE_WINDOW", root.destroy)
    root.update_idletasks()
    x = (root.winfo_screenwidth() - root.winfo_width()) // 2
    y = (root.winfo_screenheight() - root.winfo_height()) // 3
    root.geometry(f"+{x}+{y}")
    root.lift()
    root.focus_force()
    if _auto:
        root.after(300, lambda: _auto(root, vars_, repick, ok_btn, ok))
    root.mainloop()
    return result
