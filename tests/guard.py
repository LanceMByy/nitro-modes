"""Safety guard for the Python tests. Every test_*.py imports it FIRST (test_guard.py checks
that), so no test can change a real power plan, the brightness or anything else:

1. NITRO_READ_ONLY=1: the app's own write points refuse (plan switch, brightness, Energy
   saver, UAC launches), and any PowerShell script started from here inherits it, where
   NitroCommon's Invoke-Powercfg then only allows reading commands.
2. Starting powercfg, PowerShell or Disk Cleanup at all raises BlockedCommand. The tests use
   fakes, so a launch can only mean a missing fake.
"""

import os
import subprocess

os.environ["NITRO_READ_ONLY"] = "1"

BLOCKED = ("powercfg", "powershell", "pwsh", "cleanmgr")


class BlockedCommand(AssertionError):
    pass


def _describe(args, kwargs) -> str:
    parts = [args] if isinstance(args, (str, bytes, os.PathLike)) else list(args)
    parts.append(kwargs.get("executable") or "")
    return " ".join(os.fsdecode(p) if isinstance(p, (bytes, os.PathLike)) else str(p) for p in parts)


def _check(command: str) -> None:
    if any(word in command.lower() for word in BLOCKED):
        raise BlockedCommand(f"Tests may not start this command (use a fake): {command[:200]}")


_RealPopen = subprocess.Popen


class GuardedPopen(_RealPopen):
    def __init__(self, args, *a, **kw):
        _check(_describe(args, kw))
        super().__init__(args, *a, **kw)


if not getattr(subprocess.Popen, "_nitro_guard", False):
    GuardedPopen._nitro_guard = True
    subprocess.Popen = GuardedPopen          # subprocess.run/call/check_output all use Popen

    _real_system = os.system

    def _guarded_system(command):
        _check(str(command))
        return _real_system(command)

    os.system = _guarded_system
