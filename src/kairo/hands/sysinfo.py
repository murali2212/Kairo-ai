"""``SystemInfo`` over psutil (cross-platform; used by the Windows backend)."""

from __future__ import annotations

import os
import platform
import re
import subprocess
import sys
import time
from typing import Any, Callable, Optional

from kairo.hands.api import ErrorCode, HandsError

GB = 1024**3


def parse_wlan_ssid(text: str) -> Optional[str]:
    """SSID from ``netsh wlan show interfaces`` output (English locale)."""
    for line in (text or "").splitlines():
        m = re.match(r"\s*SSID\s*:\s*(.+?)\s*$", line)
        if m:
            return m.group(1)
    return None


def windows_name(release: str, build: int) -> str:
    if release == "10" and build >= 22000:
        return "Windows 11"
    return f"Windows {release}" if release else "Windows"


def _wifi_name() -> Optional[str]:
    if sys.platform != "win32":
        return None
    try:
        out = subprocess.run(
            ["netsh", "wlan", "show", "interfaces"],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=0x08000000,
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    return parse_wlan_ssid(out)


class PsutilInfo:
    """Battery, CPU, memory, disk, network, uptime and OS facts."""

    def __init__(self, wifi_name: Callable[[], Optional[str]] = _wifi_name) -> None:
        self._wifi_name = wifi_name

    def info(self, what: str) -> dict[str, Any]:
        import psutil

        if what == "battery":
            bat = (
                psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
            )
            if bat is None:
                return {"present": False}
            return {
                "present": True,
                "percent": float(bat.percent),
                "plugged": bool(bat.power_plugged),
                "secs_left": None if bat.secsleft < 0 else int(bat.secsleft),
            }
        if what == "cpu":
            return {
                "percent": float(psutil.cpu_percent(interval=0.2)),
                "cores": psutil.cpu_count() or 0,
            }
        if what == "memory":
            vm = psutil.virtual_memory()
            return {
                "percent": float(vm.percent),
                "used_gb": (vm.total - vm.available) / GB,
                "total_gb": vm.total / GB,
            }
        if what == "disk":
            root = (
                os.environ.get("SystemDrive", "C:") + "\\" if os.name == "nt" else "/"
            )
            du = psutil.disk_usage(root)
            return {
                "drive": root.rstrip("\\/") or "/",
                "free_gb": du.free / GB,
                "total_gb": du.total / GB,
                "percent": float(du.percent),
            }
        if what == "network":
            stats = psutil.net_if_stats()
            up = [
                n
                for n, s in stats.items()
                if s.isup and not n.lower().startswith(("lo", "loopback"))
            ]
            return {
                "connected": bool(up),
                "name": (self._wifi_name() or "") if up else "",
                "interfaces": sorted(up),
            }
        if what == "uptime":
            return {"seconds": int(time.time() - psutil.boot_time())}
        if what == "os":
            if sys.platform == "win32":
                build = sys.getwindowsversion().build  # type: ignore[attr-defined]
                return {
                    "name": windows_name(platform.release(), build),
                    "version": platform.version(),
                    "build": build,
                }
            return {"name": platform.system(), "version": platform.release()}
        raise HandsError(ErrorCode.BAD_ARGS, f"Unknown info {what}.")


__all__ = ["PsutilInfo", "parse_wlan_ssid", "windows_name"]
