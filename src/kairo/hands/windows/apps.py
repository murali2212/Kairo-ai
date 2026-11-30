"""Start-menu app enumeration, launching, processes and the shell launcher.

Enumeration runs one PowerShell script (about a second, so the app index
caches it): ``Get-StartApps`` for names and AppUserModelIDs, falling back to
the ``shell:AppsFolder`` COM namespace where that cmdlet is missing (Windows
Server), plus Start-menu ``.lnk`` targets so desktop apps also carry their
executable path. Launching uses ``explorer.exe shell:AppsFolder\\<AUMID>``
(works for Store and desktop apps alike), else the shortcut or executable.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from typing import Any

from kairo.hands.api import AppEntry, ErrorCode, HandsError, ProcessInfo
from kairo.hands.windows.shell import CREATE_NO_WINDOW, run_powershell

ENUM_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
$sh = New-Object -ComObject WScript.Shell
$lnk = @{}
foreach ($d in @("$env:ProgramData\Microsoft\Windows\Start Menu\Programs",
                 "$env:APPDATA\Microsoft\Windows\Start Menu\Programs")) {
  Get-ChildItem -LiteralPath $d -Recurse -Filter *.lnk | ForEach-Object {
    $t = ''
    try { $t = $sh.CreateShortcut($_.FullName).TargetPath } catch {}
    if ($t -like '*.exe' -and -not $lnk.ContainsKey($_.BaseName)) {
      $lnk[$_.BaseName] = @{ lnk = $_.FullName; exe = $t } } } }
$apps = @()
if (Get-Command Get-StartApps -ErrorAction SilentlyContinue) {
  $apps = @(Get-StartApps | ForEach-Object { @{ Name = $_.Name; AppID = $_.AppID } }) }
if ($apps.Count -eq 0) {
  $ns = (New-Object -ComObject Shell.Application).NameSpace('shell:AppsFolder')
  $apps = @($ns.Items() | ForEach-Object { @{ Name = $_.Name; AppID = $_.Path } }) }
$out = foreach ($a in $apps) {
  $l = $lnk[$a.Name]
  [pscustomobject]@{
    name = $a.Name; id = $a.AppID
    lnk = $(if ($l) { $l.lnk } else { '' })
    exe = $(if ($l) { $l.exe } elseif ($a.AppID -like '*.exe') { $a.AppID } else { '' })
  } }
ConvertTo-Json -InputObject @($out) -Compress
"""

_JUNK = re.compile(
    r"\b(uninstall|uninstaller|readme|read me|help|documentation|website|"
    r"release notes|license)\b",
    re.I,
)
_AUMID = re.compile(r"[\w.\-{}\\!:~ ()]+")


def parse_start_apps(payload: str) -> list[AppEntry]:
    """Parse the enumeration script's JSON (an object or an array)."""
    text = (payload or "").strip()
    if not text:
        return []
    data: Any = json.loads(text)
    if isinstance(data, dict):
        data = [data]
    out = []
    for item in data if isinstance(data, list) else []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name or _JUNK.search(name):
            continue
        out.append(
            AppEntry(
                name=name,
                aumid=str(item.get("id") or ""),
                exe=str(item.get("exe") or ""),
                lnk=str(item.get("lnk") or ""),
            )
        )
    return out


def enumerate_start_apps() -> list[AppEntry]:
    """Installed Start-menu apps (blocking, ~1 s). Raises on failure so the
    index keeps its previous snapshot."""
    result = run_powershell(ENUM_SCRIPT, timeout=60)
    if result.exit_code != 0 or result.timed_out:
        raise RuntimeError(f"app enumeration failed: {result.stderr[:200]}")
    return parse_start_apps(result.stdout)


def apps_folder_argv(aumid: str) -> list[str]:
    """``explorer.exe shell:AppsFolder\\<AUMID>``; rejects odd AUMIDs."""
    if not aumid or aumid.startswith("-") or not _AUMID.fullmatch(aumid):
        raise HandsError(ErrorCode.BAD_ARGS, "That app has an invalid ID.")
    return ["explorer.exe", "shell:AppsFolder\\" + aumid]


class WindowsApps:
    """``AppManager``: launch via AppsFolder/shortcut/exe, list processes."""

    def installed_apps(self) -> list[AppEntry]:
        return enumerate_start_apps()

    def launch(self, app: AppEntry) -> None:
        if app.aumid:
            subprocess.Popen(
                apps_folder_argv(app.aumid), creationflags=CREATE_NO_WINDOW
            )
            return
        target = app.lnk if app.lnk and os.path.exists(app.lnk) else app.exe
        if not target or not os.path.exists(target):
            raise HandsError(ErrorCode.APP_NOT_INSTALLED, f"{app.name} can't be found.")
        os.startfile(target)  # type: ignore[attr-defined]

    def processes(self) -> list[ProcessInfo]:
        import psutil

        out = []
        for p in psutil.process_iter(["pid", "name", "exe"]):
            info = p.info
            out.append(
                ProcessInfo(info["pid"], info.get("name") or "", info.get("exe") or "")
            )
        return out


class ShellLauncher:
    """``Launcher`` over ShellExecute (``os.startfile``) and Explorer."""

    def open_uri(self, uri: str) -> None:
        os.startfile(uri)  # type: ignore[attr-defined]

    def open_path(self, path: str) -> None:
        if not os.path.exists(path):
            raise FileNotFoundError(path)
        os.startfile(path)  # type: ignore[attr-defined]

    def open_folder(self, path: str) -> None:
        if not os.path.isdir(path):
            raise FileNotFoundError(path)
        subprocess.Popen(["explorer.exe", os.path.normpath(path)])


__all__ = [
    "ENUM_SCRIPT",
    "ShellLauncher",
    "WindowsApps",
    "apps_folder_argv",
    "enumerate_start_apps",
    "parse_start_apps",
]
