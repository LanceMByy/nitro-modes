"""Revert check for the refresh-rate switch. You run it; the app's tests never do.

    .venv\\Scripts\\python.exe refresh_check.py        switch to the other listed rate
    .venv\\Scripts\\python.exe refresh_check.py 60     switch to 60 Hz

It switches the BUILT-IN screen once (the same safe switch the app uses: listed rates
only, Windows test first, read back afterwards), then asks "Keep 60 Hz?" for 15 seconds.
Anything except clicking Keep puts the old rate back: "Go back now", closing the window,
the time running out, an error, or Ctrl+C in the console. The change is dynamic, so a
restart also brings back your own Windows setting.
"""

from __future__ import annotations

import logging
import sys
from typing import Callable, Optional

from display import DisplayError, Win32Display, switch_rate

TIMEOUT_SECONDS = 15

log = logging.getLogger("nitro")


def pick_target(old: int, rates: list[int], wanted: Optional[int]) -> int:
    if wanted is not None:
        if wanted not in rates:
            raise DisplayError(f"{wanted} Hz is not listed for the built-in screen "
                               f"(listed: {', '.join(map(str, rates))} Hz)")
        if wanted == old:
            raise DisplayError(f"the built-in screen is already at {old} Hz")
        return wanted
    others = [r for r in rates if r != old]
    if not others:
        raise DisplayError(f"only {old} Hz is listed; nothing to switch to")
    return min(others) if old == max(rates) else max(rates)


def run_check(display, ask: Callable[[int, int, int], bool], wanted: Optional[int] = None,
              timeout: int = TIMEOUT_SECONDS, sleep=None) -> str:
    """Switch once, ask, and put the old rate back unless ask() returns True."""
    device = display.find_internal()
    current, rates = display.modes(device)
    old = current.hz
    target = pick_target(old, rates, wanted)
    kw = {} if sleep is None else {"sleep": sleep}
    kept = False
    try:
        switch_rate(display, device, target, **kw)
        kept = ask(target, old, timeout) is True
    finally:
        if not kept:
            if display.modes(device)[0].hz != old:
                switch_rate(display, device, old, **kw)
            log.info("Revert check: back at %s Hz", display.modes(device)[0].hz)
    return (f"Kept {target} Hz on {device}. Nitro Modes changes it again on the next mode "
            f"switch; a restart brings back your own setting.") if kept else \
        f"Back at {old} Hz on {device}."


def ask_dialog(target: int, old: int, timeout: int) -> bool:
    """Small always-on-top window with a countdown. True only if Keep is clicked."""
    import ctypes
    import tkinter as tk

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
    result = {"keep": False}
    root = tk.Tk()
    root.title("Nitro Modes: refresh rate check")
    root.attributes("-topmost", True)
    root.resizable(False, False)
    text = tk.StringVar()
    tk.Label(root, textvariable=text, padx=24, pady=16, font=("Segoe UI", 11), justify="left").pack()
    buttons = tk.Frame(root, padx=16, pady=12)
    buttons.pack()

    def keep():
        result["keep"] = True
        root.destroy()

    tk.Button(buttons, text=f"Keep {target} Hz", width=16, command=keep).pack(side="left", padx=6)
    back = tk.Button(buttons, text=f"Go back now", width=16, command=root.destroy)
    back.pack(side="left", padx=6)
    back.focus_set()                                  # Enter = go back
    root.protocol("WM_DELETE_WINDOW", root.destroy)   # closing = go back
    remaining = [timeout]

    def tick():
        if remaining[0] <= 0:
            root.destroy()
            return
        text.set(f"The built-in screen now runs at {target} Hz.\n\n"
                 f"Keep {target} Hz? Going back to {old} Hz in {remaining[0]} s.")
        remaining[0] -= 1
        root.after(1000, tick)

    tick()
    root.mainloop()
    return result["keep"]


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    wanted = int(argv[1]) if len(argv) > 1 else None
    display = Win32Display()
    device = display.find_internal()
    current, rates = display.modes(device)
    print(f"Built-in screen {device}: {current.width}x{current.height} at {current.hz} Hz; "
          f"listed rates: {', '.join(map(str, rates))} Hz")
    try:
        print(run_check(display, ask_dialog, wanted))
        return 0
    except DisplayError as e:
        print(f"Not changed or put back: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
