"""Risk patterns for UI clicks, hotkeys and URLs.

``RISKY_LABEL`` is ported and extended from Atticus (MIT, (c) 2026
SaarthurR, https://github.com/SaarthurR/atticus-mac: ``RISKY_LABEL`` and
``RISKY_CLICK``), including its ``apply ...`` exceptions, so a "Send" or
"Place order" button needs confirmation while "Apply filters" does not.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

from kairo.assistant.contracts import RiskLevel
from kairo.guardian._text import fold

RISKY_LABEL = re.compile(
    r"\b(?:buy|purchase|pay|payment|checkout|check\s*out|place\s+(?:an?\s+|the\s+|your\s+)?order"
    r"|(?<!sort\s)order(?!\s+(?:by|history|details|status|summary|number))|send|reply\s+all|forward"
    r"|delete|remove(?!\s+(?:filters?|from\s+(?:cart|basket|list|queue)))|trash|erase|wipe"
    r"|discard|submit|publish|post(?!\s+(?:code|office))|tweet|share|sign\s*-?\s*out"
    r"|log\s*-?\s*out|sign\s+off|unsubscribe|subscribe|transfer|withdraw|donate|bid"
    r"|authori[sz]e|grant\s+access|allow\s+access|allow|book|reserve|merge|deploy"
    r"|format\s+(?:disk|drive|volume|partition|now)"
    r"|factory\s+reset|reset(?!\s+(?:filters?|zoom|view|search|form\s+fields))|restart|shut\s*down|uninstall|install|run\s+anyway|keep\s+anyway"
    r"|open\s+anyway|run\s+as\s+administrator|accept(?!\s+(?:all\s+)?cookies)|agree|confirm|approve|finish|complete"
    r"|apply(?!\s+(?:filters?|changes|settings|coupon|code|promo|discount|theme|style"
    r"|formatting)))\b",
    re.IGNORECASE,
)
# Whole-label answers to a dialog that commit whatever it asked (Atticus).
RISKY_WHOLE = re.compile(
    r"\s*(?:ok|okay|yes|continue|allow|accept|agree|complete|finish|grant|go|format)\s*[.!]?\s*",
    re.IGNORECASE,
)
_LABEL_KEYS = (
    "element",
    "label",
    "name",
    "text",
    "title",
    "value",
    "description",
    "query",
    "role_name",
    "automation_id",
    "target",
    "button",
)
# Shortcuts that send, permanently delete or close without saving.
RISKY_HOTKEYS = {
    frozenset({"shift", "delete"}): "permanently deletes the selection",
    frozenset({"shift", "del"}): "permanently deletes the selection",
    frozenset({"ctrl", "enter"}): "may send the current message",
    frozenset({"ctrl", "return"}): "may send the current message",
    frozenset({"alt", "s"}): "may send the current email",
    frozenset({"ctrl", "shift", "enter"}): "may send or submit",
    frozenset({"ctrl", "alt", "delete"}): "opens the security screen",
}
# Launchers that run any command the next keystrokes spell out. Matched when
# the pressed keys *contain* the combination ("win+x,a", "win+shift+r").
LAUNCHER_HOTKEYS = {
    frozenset({"win", "r"}): "opens the Run box, which runs any command",
    frozenset({"win", "x"}): "opens the admin tools menu (terminals)",
    frozenset({"ctrl", "shift", "esc"}): "opens Task Manager (Run new task)",
}


def label_texts(args: Any) -> list[str]:
    """Collect human label strings from click/invoke arguments."""
    out: list[str] = []

    def visit(value: Any, key: str, depth: int) -> None:
        if depth > 4 or len(out) > 32:
            return
        if isinstance(value, str):
            if key in _LABEL_KEYS and value.strip():
                out.append(fold(value)[:200])
        elif isinstance(value, dict):
            for k, v in value.items():
                visit(v, str(k).casefold(), depth + 1)
        elif isinstance(value, (list, tuple)):
            for v in value:
                visit(v, key, depth + 1)

    visit(args, "", 0)
    return out


def risky_label(labels: Iterable[str]) -> str:
    """Return the first risky label, or '' when every label is harmless."""
    for label in labels:
        flat = " ".join(re.sub(r"[_\-]+", " ", label).split())
        if RISKY_LABEL.search(flat) or RISKY_WHOLE.fullmatch(flat):
            return label
    return ""


_KEY_ALIASES = {
    "control": "ctrl",
    "ctl": "ctrl",
    "windows": "win",
    "super": "win",
    "meta": "win",
    "cmd": "win",
    "escape": "esc",
}


def risky_hotkey(keys: str) -> str:
    """Reason a hotkey is risky ('ctrl+enter'), or ''."""
    parts = frozenset(
        p.strip().casefold() for p in re.split(r"[+,\s]+", fold(keys)) if p.strip()
    )
    parts = frozenset(_KEY_ALIASES.get(p, p) for p in parts)
    for combo, why in LAUNCHER_HOTKEYS.items():
        if combo <= parts:
            return why
    return RISKY_HOTKEYS.get(parts, "")


# Typed text that is a command line for a shell, as opposed to prose: typing it
# into a terminal or Run box and pressing Enter would run it without the shell
# analysis ``shell.run`` gets. Deliberately narrow (needs the argument shape).
TYPED_COMMAND = re.compile(
    r"(?:^|[\s;&|(])(?:"
    r"(?:powershell|pwsh)(?:\.exe)?\s+-\w"
    r"|cmd(?:\.exe)?\s+/[ck]\b"
    r"|iex\b|invoke-expression\b|start-process\b|invoke-item\b"
    r"|(?:iwr|irm|curl|wget|invoke-webrequest|invoke-restmethod)\s+\S*https?:"
    r"|certutil(?:\.exe)?\s+-\w|bitsadmin(?:\.exe)?\s+/\w"
    r"|(?:mshta|rundll32|regsvr32|wmic|schtasks|msiexec)(?:\.exe)?\s+\S"
    r"|reg(?:\.exe)?\s+(?:add|delete|import)\b|net\s+(?:user|localgroup)\s"
    r"|(?:remove-item|ri|del|erase|rmdir|rd)\s+(?:-r\w*|/[sq]\b)"
    r"|rm\s+-\w*[rf]|format\s+[a-z]:|shutdown(?:\.exe)?\s+/[a-z]"
    r"|(?:stop-process|taskkill(?:\.exe)?)\s+\S|(?:set|add)-mppreference\b"
    r"|-(?:enc|ec|encodedcommand)\s+[A-Za-z0-9+/=]{8,}"
    r")",
    re.IGNORECASE,
)


def typed_command(text: str) -> str:
    """Short reason if *text* reads like a shell command line, else ''."""
    m = TYPED_COMMAND.search(fold(text))
    return m.group(0).strip(" ;&|(")[:30] if m else ""


# -- URLs -------------------------------------------------------------------

SAFE_APP_SCHEMES = frozenset(
    {
        "spotify",
        "ms-settings",
        "mailto",
        "tel",
        "callto",
        "zoommtg",
        "zoomus",
        "msteams",
        "slack",
        "discord",
        "ms-windows-store",
        "ms-photos",
        "ms-clock",
        "ms-calculator",
        "calculator",
        "ms-screenclip",
        "ms-screensketch",
        "outlookcal",
        "outlookmail",
        "whatsapp",
        "skype",
        "ms-people",
        "bingmaps",
        "ms-weather",
        "about",
        "edge",
        "chrome",
        "microsoft-edge",
    }
)
_BLOCK_SCHEMES = {
    "javascript": "runs script code",
    "vbscript": "runs script code",
    "ms-msdt": "launches the diagnostics tool (Follina exploit vector)",
    "ms-officecmd": "launches Office with command-line arguments",
    "ms-appinstaller": "installs an app package from the web",
    "hcp": "opens the legacy Help Center (exploit vector)",
    "ms-its": "opens a compiled help file",
    "mk": "opens a compiled help file",
    "its": "opens a compiled help file",
    "mhtml": "opens an MHTML document (exploit vector)",
    "ms-cxh": "launches account setup",
    "ms-cxh-full": "launches account setup",
}
_CONFIRM_SCHEMES = {
    "file": "opens a local file",
    "data": "opens an inline data document",
    "search-ms": "shows a search that can point at remote files",
    "search": "shows a search that can point at remote files",
    "shell": "opens a shell folder",
    "ms-word": "opens a document in Word",
    "ms-excel": "opens a document in Excel",
    "ms-powerpoint": "opens a document in PowerPoint",
    "vscode": "sends a command to VS Code",
    "steam": "sends a command to Steam",
    "ldap": "opens a directory query",
    "res": "opens an embedded resource",
    "ftp": "opens an FTP site",
    "smb": "opens a network share",
}
_EXEC_EXT = re.compile(
    r"\.(?:exe|msi|msix|appx|appxbundle|bat|cmd|ps1|vbs|js|jse|wsf|hta|scr|com|pif|lnk"
    r"|reg|cpl|jar|iso|img|vhd|vhdx|application|appref-ms)(?:$|[?#])",
    re.IGNORECASE,
)
_SCHEME_RE = re.compile(r"^([a-z][a-z0-9+.\-]*):", re.IGNORECASE)


def url_risk(url: str) -> tuple[RiskLevel, str]:
    """Classify a ``web.open`` target. Returns (level, reason)."""
    text = fold(str(url))
    # Browsers drop ASCII whitespace and control characters inside schemes.
    compact = "".join(ch for ch in text if ord(ch) > 32 and ch != "\x7f")
    if compact.startswith("\\\\"):
        return RiskLevel.L3, "opens a network share (leaks Windows credentials)"
    m = _SCHEME_RE.match(compact)
    if not m or re.match(r"^[a-z]:[\\/]", compact, re.IGNORECASE):
        if re.match(r"^[a-z]:[\\/]", compact, re.IGNORECASE):
            return RiskLevel.L2, "opens a local file"
        return RiskLevel.L1, "opens a website"
    scheme = m.group(1).casefold()
    rest = compact[m.end() :]
    if scheme in ("http", "https"):
        from urllib.parse import unquote, urlsplit

        try:
            path = unquote(urlsplit(compact).path)
        except ValueError:
            return RiskLevel.L2, "opens a malformed web address"
        if _EXEC_EXT.search(path):
            return RiskLevel.L2, "downloads a program"
        return RiskLevel.L1, "opens a website"
    if scheme in _BLOCK_SCHEMES:
        return RiskLevel.L3, _BLOCK_SCHEMES[scheme]
    if scheme == "file":
        host = rest.lstrip("/").split("/", 1)[0] if rest.startswith("//") else ""
        if (
            host
            and host.casefold() not in ("", "localhost")
            and not re.match(r"^[a-z]:$", host, re.IGNORECASE)
        ):
            return RiskLevel.L3, "opens a file on another computer (leaks credentials)"
        if _EXEC_EXT.search(rest):
            return RiskLevel.L3, "runs a local program from a link"
    if scheme == "microsoft-edge" and rest:
        inner_level, inner_reason = url_risk(rest)
        if inner_level > RiskLevel.L1:
            return inner_level, inner_reason
    if scheme in _CONFIRM_SCHEMES:
        return RiskLevel.L2, _CONFIRM_SCHEMES[scheme]
    if scheme in SAFE_APP_SCHEMES:
        return RiskLevel.L1, f"opens the {scheme} app"
    return RiskLevel.L2, f"opens an unknown app link ({scheme}:)"


__all__ = [
    "RISKY_HOTKEYS",
    "RISKY_LABEL",
    "RISKY_WHOLE",
    "SAFE_APP_SCHEMES",
    "label_texts",
    "risky_hotkey",
    "risky_label",
    "url_risk",
]
