"""Start, show and stop the owner's desktop orb (desktop/orb/OrbPopup.exe).

The orb is a separate Windows program with its own wake phrase ("hey kairo").
It sends what you say to Kairo's ``/orb/ask`` route and speaks the reply; this
module only manages its lifetime, following the orb's README:

* start once, hidden: ``OrbPopup.exe --background`` (closing any older copy first)
* show it:            ``OrbPopup.exe --show``
* close it:           ``OrbPopup.exe --exit``

Kairo passes its address and UI token to the orb through the environment
(``KAIRO_URL``, ``KAIRO_UI_TOKEN``). Everything here is a no-op off Windows.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Sequence

logger = logging.getLogger(__name__)

EXE_NAME = "OrbPopup.exe"
SHOW_MIN_INTERVAL_S = 3.0
Runner = Callable[..., Any]


def find_orb_exe(config_dir: Path | None = None) -> Path | None:
    """$KAIRO_ORB_EXE, then <config dir>/orb, then the source tree's desktop/orb."""
    candidates: list[Path] = []
    env = os.environ.get("KAIRO_ORB_EXE")
    if env:
        candidates.append(Path(env).expanduser())
    if config_dir is not None:
        candidates.append(config_dir / "orb" / EXE_NAME)
    candidates.append(
        Path(__file__).resolve().parents[3] / "desktop" / "orb" / EXE_NAME
    )
    for path in candidates:
        if path.is_file():
            return path
    return None


class OrbLauncher:
    def __init__(
        self,
        exe: Path | None,
        *,
        url: str,
        token: str,
        runner: Runner = subprocess.Popen,
        platform: str = sys.platform,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.exe = exe
        self.url = url
        self.token = token
        self._run = runner
        self._clock = clock
        self._last_show = float("-inf")
        self.enabled = platform == "win32" and exe is not None
        self.started = False

    def _spawn(self, args: Sequence[str], *, env: dict[str, str] | None = None) -> Any:
        assert self.exe is not None
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        return self._run(
            [str(self.exe), *args],
            cwd=str(self.exe.parent),
            env=env,
            creationflags=flags,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def start(self) -> bool:
        """Close any older orb, then start a hidden one that talks to this Kairo."""
        if not self.enabled:
            if sys.platform == "win32" and self.exe is None:
                logger.info("desktop orb not found (build desktop/orb with build.cmd)")
            return False
        try:
            old = self._spawn(["--exit"])
            wait = getattr(old, "wait", None)
            if callable(wait):
                wait(timeout=5)
            env = {**os.environ, "KAIRO_URL": self.url, "KAIRO_UI_TOKEN": self.token}
            self._spawn(["--background"], env=env)  # don't wait: it keeps running
        except Exception:
            logger.exception("could not start the desktop orb")
            return False
        self.started = True
        logger.info("desktop orb started (%s)", self.exe)
        return True

    def show(self) -> None:
        """Bring the orb up (throttled; the orb hides itself after a quiet spell)."""
        if not self.started:
            return
        now = self._clock()
        if now - self._last_show < SHOW_MIN_INTERVAL_S:
            return
        self._last_show = now
        try:
            self._spawn(["--show"])
        except Exception:
            logger.exception("could not show the desktop orb")

    def stop(self) -> None:
        if not self.started:
            return
        self.started = False
        try:
            self._spawn(["--exit"])
        except Exception:
            logger.exception("could not close the desktop orb")
