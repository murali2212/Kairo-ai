"""Windows path normalisation and classification for Guardian.

Pure string logic: nothing here touches the filesystem, so it is fast,
deterministic and safe to run on Linux. It defeats the usual tricks for
hiding a protected location: ``..`` segments, mixed or doubled slashes,
``\\\\?\\`` and ``\\\\.\\`` prefixes, admin shares (``\\\\localhost\\c$``),
8.3 short names (``PROGRA~1``), trailing dots and spaces, NTFS stream
suffixes (``file::$DATA``), environment variables (``%SystemRoot%``,
``$env:windir``, ``${env:ProgramFiles(x86)}``, ``~``) and WSL mounts
(``/mnt/c``).
"""

from __future__ import annotations

import fnmatch
import functools
import os
import re
import sys
from dataclasses import dataclass, field
from typing import Mapping

from kairo.guardian._text import fold

# Top-level directories (under any drive root) that belong to the OS.
_SYSTEM_TOP = (
    "windows",
    "program files",
    "program files (x86)",
    "programdata",
    "boot",
    "efi",
    "recovery",
    "system volume information",
    "$windows.~bt",
    "$windows.~ws",
    "$winreagent",
    "config.msi",
    "msocache",
)
# Top-level files that the machine needs to boot.
_SYSTEM_FILES = frozenset(
    {
        "bootmgr",
        "bootnxt",
        "pagefile.sys",
        "hiberfil.sys",
        "swapfile.sys",
        "ntldr",
        "boot.ini",
        "ntdetect.com",
    }
)
_LIBRARIES = frozenset(
    {
        "desktop",
        "documents",
        "downloads",
        "pictures",
        "music",
        "videos",
        "onedrive",
        "appdata",
        "favorites",
        "contacts",
    }
)
_HIVE_FILES = ("ntuser.dat", "usrclass.dat")
_SHORT_RE = re.compile(r"^([^~.]{1,6})~\d+(?:\.[^.]{0,3})?$")
_VAR_RE = re.compile(
    r"%([A-Za-z_][\w()]*)%|\$\{env:([^}]+)\}|\$env:([A-Za-z_]\w*)", re.IGNORECASE
)
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "[::1]", "."})

PATH_FLAGS = (
    "system",  # OS-owned location (Windows, Program Files, boot, hives...)
    "startup",  # a Startup folder (persistence)
    "credential",  # credential stores, browser logins, SAM/NTDS
    "sensitive",  # secret-looking file name (.env, id_rsa, *.pem...)
    "kairo_state",  # Kairo's own config, rules, token, journal, extensions
    "autorun",  # config a tool runs or trusts on its own (git hooks, rc files)
    "root",  # a drive or share root
    "root_wildcard",  # wildcard directly under a root (C:\\*)
    "users_root",  # C:\\Users itself (every profile)
    "profile_root",  # a whole user profile
    "library_root",  # a whole library folder (Documents, Downloads...)
    "device",  # raw device / volume / shadow copy path
    "remote",  # UNC path to another machine
    "relative",  # relative path with an unknown working directory
    "wildcard",  # contains * or ?
    "unresolved",  # contains an environment variable we cannot expand
)


@dataclass(frozen=True, slots=True)
class PathContext:
    """Where the user's profile is and how environment variables expand."""

    home: str = r"C:\Users\owner"
    env: Mapping[str, str] = field(default_factory=dict)

    @classmethod
    def build(cls, *, home: str | None = None, fake: bool = False) -> PathContext:
        """Canonical layout for tests and Linux; the real one on Windows."""
        real = sys.platform == "win32" and not fake
        if home is None:
            home = os.environ.get("USERPROFILE", "") if real else ""
            home = home or r"C:\Users\owner"
        env = _canonical_env(home)
        if real:
            for key, value in os.environ.items():
                if value and key.lower() in env:
                    env[key.lower()] = value
        return cls(home=home, env=env)

    def __hash__(self) -> int:  # Mapping fields are not hashable
        return hash(self.home)


def _canonical_env(home: str) -> dict[str, str]:
    drive = home[:2] if re.match(r"^[A-Za-z]:", home) else "C:"
    return {
        "systemroot": r"C:\Windows",
        "windir": r"C:\Windows",
        "systemdrive": "C:",
        "programfiles": r"C:\Program Files",
        "programw6432": r"C:\Program Files",
        "programfiles(x86)": r"C:\Program Files (x86)",
        "commonprogramfiles": r"C:\Program Files\Common Files",
        "commonprogramfiles(x86)": r"C:\Program Files (x86)\Common Files",
        "commonprogramw6432": r"C:\Program Files\Common Files",
        "programdata": r"C:\ProgramData",
        "allusersprofile": r"C:\ProgramData",
        "comspec": r"C:\Windows\System32\cmd.exe",
        "pshome": r"C:\Windows\System32\WindowsPowerShell\v1.0",
        "public": r"C:\Users\Public",
        "userprofile": home,
        "home": home,
        "homedrive": drive,
        "homepath": home[2:] if home[:2] == drive else home,
        "appdata": home + r"\AppData\Roaming",
        "localappdata": home + r"\AppData\Local",
        "temp": home + r"\AppData\Local\Temp",
        "tmp": home + r"\AppData\Local\Temp",
        "onedrive": home + r"\OneDrive",
    }


_SHELL_FOLDERS = {
    "startup": r"%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup",
    "common startup": r"C:\ProgramData\Microsoft\Windows\Start Menu\Programs\StartUp",
    "windows": r"C:\Windows",
    "system": r"C:\Windows\System32",
    "systemx86": r"C:\Windows\SysWOW64",
    "programfiles": r"C:\Program Files",
    "programfilesx86": r"C:\Program Files (x86)",
    "appdata": r"%APPDATA%",
    "local appdata": r"%LOCALAPPDATA%",
    "profile": "%USERPROFILE%",
    "downloads": r"%USERPROFILE%\Downloads",
    "desktop": r"%USERPROFILE%\Desktop",
    "personal": r"%USERPROFILE%\Documents",
}


@dataclass(frozen=True, slots=True)
class WinPath:
    """A normalised Windows path. ``parts`` are case-folded components."""

    raw: str
    drive: str = ""  # "c:", "?:" (current drive), r"\\server\share", "" = relative
    parts: tuple[str, ...] = ()
    up: int = 0  # leading ".." count left over in a relative path
    device: bool = False
    remote: bool = False
    unresolved: bool = False

    @property
    def absolute(self) -> bool:
        return bool(self.drive) or self.device

    @property
    def text(self) -> str:
        head = self.drive or "\\".join([".."] * self.up)
        body = "\\".join(self.parts)
        if not self.drive:
            return "\\".join(x for x in (head, body) if x) or "."
        return f"{head}\\{body}"

    def within(self, folder: WinPath) -> bool:
        """True if this path is *folder* or inside it (component-wise)."""
        if not (self.absolute and folder.absolute) or self.device or folder.device:
            return False
        if not _same_drive(self.drive, folder.drive):
            return False
        n = len(folder.parts)
        return len(self.parts) >= n and all(
            _name_eq(a, b) for a, b in zip(self.parts[:n], folder.parts)
        )


def _same_drive(a: str, b: str) -> bool:
    return a == b or ("?:" in (a, b) and len(a) == len(b) == 2)


def _name_eq(comp: str, name: str) -> bool:
    """Compare one component with a long name, accepting its 8.3 alias."""
    if comp == name:
        return True
    m = _SHORT_RE.match(comp)
    if not m:
        return False
    stripped = re.sub(r"[\s.+,;=\[\]]", "", name)
    return stripped.startswith(m.group(1))


def expand_vars(text: str, ctx: PathContext) -> tuple[str, bool]:
    """Expand cmd/PowerShell environment variables. Returns (text, unresolved)."""
    unresolved = False

    def repl(m: re.Match[str]) -> str:
        nonlocal unresolved
        name = (m.group(1) or m.group(2) or m.group(3) or "").lower()
        value = ctx.env.get(name)
        if value is None:
            unresolved = True
            return m.group(0)
        return value

    if "%" in text or "$" in text:
        text = _VAR_RE.sub(repl, text)
    low = text.lower()
    for var, key in (("$home", "home"), ("$pshome", "pshome"), ("$profile", "")):
        if low.startswith(var) and (len(low) == len(var) or low[len(var)] in "\\/"):
            value = ctx.env.get(key) if key else ctx.home + r"\Documents"
            text = (value or ctx.home) + text[len(var) :]
            break
    if text == "~" or text[:2] in ("~\\", "~/"):
        text = ctx.home + text[1:]
    if low.startswith("shell:"):
        folder = _SHELL_FOLDERS.get(low[6:].split("\\")[0].split("/")[0])
        if folder:
            rest = text[6 + len(low[6:].split("\\")[0].split("/")[0]) :]
            text, more = expand_vars(folder + rest, ctx)
            unresolved = unresolved or more
    if "$" in text and re.search(r"(?<!:)\$\w", text):
        unresolved = True  # some other PowerShell variable
    return text, unresolved


def normalize(raw: str, ctx: PathContext, cwd: WinPath | None = None) -> WinPath:
    """Normalise *raw* into a :class:`WinPath` (never raises)."""
    text = fold(str(raw)).strip().strip("\"'").strip()
    text, unresolved = expand_vars(text, ctx)
    low = text.lower()
    for prefix in ("microsoft.powershell.core\\filesystem::", "filesystem::"):
        if low.startswith(prefix):
            text = text[len(prefix) :]
            low = text.lower()
    if low.startswith("file:"):
        from urllib.parse import unquote

        text = unquote(re.sub(r"^file:/*", "", text, flags=re.IGNORECASE))
        if not re.match(r"^[A-Za-z]:", text):
            text = "\\\\" + text  # file://host/share
    text = text.replace("/", "\\")
    m = re.match(r"^\\mnt\\([a-zA-Z])(?=\\|$)", text)
    if m:
        text = m.group(1) + ":" + text[m.end() :]
    drive, rest, device, remote = _split_drive(text)
    parts: list[str] = []
    up = 0
    for comp in rest.split("\\"):
        comp = comp.casefold()
        if comp not in (".", ".."):
            comp = comp.split(":", 1)[0] if ":" in comp else comp  # NTFS stream
            comp = comp.rstrip(" .")
        if comp in ("", "."):
            continue
        if comp == "..":
            if parts:
                parts.pop()
            elif not drive and not device:
                up += 1
            continue
        parts.append(comp)
    path = WinPath(str(raw), drive, tuple(parts), up, device, remote, unresolved)
    if cwd is not None and not path.absolute and cwd.absolute:
        joined = list(cwd.parts)
        for _ in range(path.up):
            if joined:
                joined.pop()
        return WinPath(
            str(raw),
            cwd.drive,
            tuple(joined) + path.parts,
            0,
            cwd.device,
            cwd.remote,
            unresolved or cwd.unresolved,
        )
    return path


def _split_drive(text: str) -> tuple[str, str, bool, bool]:
    """Return (drive, rest, device, remote)."""
    low = text.lower()
    if low.startswith(("\\\\?\\", "\\\\.\\", "\\??\\")):
        body = text[4:]
        bl = body.lower()
        if bl.startswith("unc\\"):
            return _split_drive("\\\\" + body[4:])
        if re.match(r"^[a-z]:", bl):
            return bl[:2], body[2:], False, False
        return "", body, True, False  # GLOBALROOT, PhysicalDrive, Volume{...}
    if low.startswith("\\\\"):
        bits = [b for b in text[2:].split("\\")]
        host = bits[0].casefold() if bits else ""
        share = bits[1].casefold().rstrip(" .") if len(bits) > 1 else ""
        rest = "\\".join(bits[2:])
        if host in _LOCAL_HOSTS and re.fullmatch(r"[a-z]\$", share):
            return share[0] + ":", rest, False, False
        if host in _LOCAL_HOSTS and share == "admin$":
            return "c:", "windows\\" + rest, False, False
        return f"\\\\{host}\\{share}", rest, False, True
    m = re.match(r"^([A-Za-z]):", text)
    if m:
        return m.group(1).lower() + ":", text[2:], False, False
    if text.startswith("\\"):
        return "?:", text, False, False
    return "", text, False, False


def is_wildcard(comp: str) -> bool:
    return "*" in comp or "?" in comp


def classify(path: WinPath, ctx: PathContext) -> frozenset[str]:
    """Return the set of :data:`PATH_FLAGS` that apply to *path*."""
    flags: set[str] = set()
    parts = path.parts
    if path.device:
        flags.update(("device", "system"))
    if path.remote:
        flags.add("remote")
    if path.unresolved:
        flags.add("unresolved")
    if any(is_wildcard(p) for p in parts):
        flags.add("wildcard")
    if parts and _sensitive_name(parts[-1]):
        flags.add("sensitive")
    if not path.absolute:
        flags.add("relative")
        _relative_heuristics(path, flags)
        return frozenset(flags)
    if path.device:
        return frozenset(flags)
    if not parts:
        flags.add("root")
        return frozenset(flags)
    top = parts[0]
    if len(parts) == 1 and is_wildcard(top):
        flags.add("root_wildcard")
    if any(_name_eq(top, name) for name in _SYSTEM_TOP):
        flags.add("system")
    if len(parts) == 1 and top in _SYSTEM_FILES:
        flags.add("system")
    if _name_eq(top, "users") or _name_eq(top, "documents and settings"):
        _profile_flags(parts, flags)
    home = _home_path(ctx.home)
    if home.parts and path.within(home):
        rel = parts[len(home.parts) :]
        if not rel:
            flags.add("profile_root")
        elif len(rel) == 1 and is_wildcard(rel[0]):
            flags.add("profile_root")
        elif len(rel) == 1 and rel[0] in _LIBRARIES:
            flags.add("library_root")
    _location_flags(parts, flags)
    return frozenset(flags)


@functools.lru_cache(maxsize=8)
def _home_path(home: str) -> WinPath:
    return normalize(home, PathContext(home, {}))


def _profile_flags(parts: tuple[str, ...], flags: set[str]) -> None:
    if len(parts) == 1 or (len(parts) == 2 and is_wildcard(parts[1])):
        flags.add("users_root")
        return
    user = parts[1]
    if user in ("default", "default user", "all users"):
        flags.add("system")
    rel = parts[2:]
    if not rel or (len(rel) == 1 and is_wildcard(rel[0])):
        flags.add("profile_root")
    elif len(rel) == 1 and rel[0] in _LIBRARIES:
        flags.add("library_root")
    if rel and any(rel[-1].startswith(h) for h in _HIVE_FILES):
        flags.add("system")


def _seq(parts: tuple[str, ...], names: tuple[str, ...]) -> bool:
    """True if *names* appears as a contiguous run in *parts* (8.3 aware)."""
    n = len(names)
    for i in range(len(parts) - n + 1):
        if all(_name_eq(parts[i + j], names[j]) for j in range(n)):
            return True
    return False


_STARTUP = ("microsoft", "windows", "start menu", "programs", "startup")
_CREDENTIAL_SEQS = (
    ("microsoft", "credentials"),
    ("microsoft", "protect"),
    ("microsoft", "vault"),
    ("windows", "system32", "config", "sam"),
    ("windows", "system32", "config", "security"),
    ("windows", "system32", "config", "system"),
    ("windows", "ntds"),
    ("windows", "repair", "sam"),
)
_CREDENTIAL_FILES = frozenset(
    {"login data", "logins.json", "key4.db", "key3.db", "signons.sqlite", "cookies"}
)


_KAIRO_DIRS = (
    (".kairo",),
    ("appdata", "roaming", "kairo"),
    ("appdata", "local", "kairo"),
)
_AUTORUN_FILES = frozenset(
    {
        ".gitconfig",
        ".bashrc",
        ".bash_profile",
        ".bash_login",
        ".profile",
        ".zshrc",
        ".zprofile",
        ".zshenv",
        "authorized_keys",
        "authorized_keys2",
        "sitecustomize.py",
        "usercustomize.py",
        "pip.ini",
        "pip.conf",
        ".claude.json",
    }
)
_AUTORUN_SEQS = (
    (".git", "hooks"),
    (".ssh", "config"),
    (".vscode", "tasks.json"),
    (".vscode", "launch.json"),
    (".vscode", "settings.json"),
    (".claude", "settings.json"),
    (".claude", "settings.local.json"),
)


def _location_flags(parts: tuple[str, ...], flags: set[str]) -> None:
    if any(_seq(parts, s) for s in _KAIRO_DIRS):
        flags.add("kairo_state")
    if (
        parts[-1] in _AUTORUN_FILES
        or parts[-1].endswith(".pth")
        or any(_seq(parts, s) for s in _AUTORUN_SEQS)
    ):
        flags.add("autorun")
    if _seq(parts, _STARTUP):
        flags.update(("startup", "system"))
    if any(_seq(parts, s) for s in _CREDENTIAL_SEQS):
        flags.add("credential")
    if parts[-1] in _CREDENTIAL_FILES or (
        len(parts) >= 2 and parts[-2] == ".ssh" and parts[-1].startswith("id_")
    ):
        flags.add("credential")
    if "usrclass.dat" in parts[-1]:
        flags.add("system")


def _relative_heuristics(path: WinPath, flags: set[str]) -> None:
    """Unknown cwd: assume the worst about traversal into protected dirs."""
    parts = path.parts
    if any(p in ("system32", "syswow64", "winsxs") for p in parts):
        flags.add("system")
    if path.up and parts and any(_name_eq(parts[0], n) for n in _SYSTEM_TOP):
        flags.add("system")
    if parts:
        _location_flags(parts, flags)
        if _STARTUP[-1] in parts and _seq(parts, _STARTUP[-3:]):
            flags.update(("startup", "system"))


def _sensitive_name(name: str) -> bool:
    """Reuse the platform's secret-file patterns (kairo.security.file_policy)."""
    patterns = _sensitive_patterns()
    alias = name.rstrip(" .")
    return any(fnmatch.fnmatchcase(alias, p) for p in patterns)


_PATTERNS: frozenset[str] | None = None


def _sensitive_patterns() -> frozenset[str]:
    global _PATTERNS
    if _PATTERNS is None:
        # Imported lazily: kairo.security's package import is ~50 ms.
        from kairo.security.file_policy import DEFAULT_SENSITIVE_PATTERNS

        _PATTERNS = DEFAULT_SENSITIVE_PATTERNS
    return _PATTERNS


__all__ = [
    "PATH_FLAGS",
    "PathContext",
    "WinPath",
    "classify",
    "expand_vars",
    "is_wildcard",
    "normalize",
]
