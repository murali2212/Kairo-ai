"""Per-tool risk analysis: catalog level, escalated by looking at arguments.

:func:`Analyzer.assess` never lowers a catalog level except in two
documented cases: a read-only ``shell.run`` the user asked for directly
(L2 -> L1) and ``system.power`` with ``action="lock"`` (L2 -> L1).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from kairo.assistant.contracts import TOOL_CATALOG, Action, Origin, RiskLevel
from kairo.assistant.contracts import default_risk as catalog_risk
from kairo.guardian._text import clip, fold
from kairo.guardian.shell_risk import analyze_shell
from kairo.guardian.ui_risk import (
    label_texts,
    risky_hotkey,
    risky_label,
    typed_command,
    url_risk,
)
from kairo.guardian.winpaths import PathContext, WinPath, classify, normalize

L0, L1, L2, L3 = RiskLevel.L0, RiskLevel.L1, RiskLevel.L2, RiskLevel.L3

# Origins that carry the owner's own words (not an LLM's or a web page's).
USER_ORIGINS = frozenset({Origin.VOICE, Origin.TEXT, Origin.REMOTE, Origin.ROUTINE})
# Tools whose effects are local, reversible and carry no data out: taint
# alone does not make these need confirmation.
TAINT_EXEMPT = frozenset(
    {
        "windows.place",
        "windows.layout",
        "windows.minimize",
        "windows.maximize",
        "windows.show_desktop",
        "media.control",
        "system.volume",
        "system.brightness",
        "system.lock",
        "system.screenshot",
        "timer.set",
        "notify.toast",
        "overlay.draw",
        "overlay.clear",
        "ui.open_dashboard",
        "files.open_folder",
        "assistant.cancel",
    }
)
OUTWARD = frozenset(
    {
        "web.open",
        "input.type",
        "input.click",
        "input.hotkey",
        "uia.invoke",
        "shell.run",
        "extend.install_repo",
        "media.play",
        "models.switch",
        "keys.request",
    }
)
DESTRUCTIVE = frozenset(
    {
        "files.delete",
        "files.move",
        "files.write",
        "files.copy",
        "shell.run",
        "apps.close",
        "system.power",
        "system.toggle",
        "keys.remove",
        "extend.remove",
        "extend.install_repo",
        "clipboard.write",
    }
)
_RUNNABLE = re.compile(
    r"\.(?:exe|msi|msix|appx|bat|cmd|ps1|vbs|vbe|js|jse|wsf|wsh|hta|scr|com|pif|lnk"
    r"|reg|cpl|msc|jar|application|appref-ms|url|iso|vhd|vhdx|inf|scf|library-ms"
    # interpreters and loaders that Windows file associations run directly
    r"|py|pyw|pyz|pyzw|pl|rb|ahk|au3|ws|wsc|sct|psm1|psd1|ps1xml"
    r"|rdp|xll|jnlp|diagcab|appinstaller|appxbundle|msixbundle|msp|msu|xbap"
    r"|settingcontent-ms|gadget|dll|sys|ocx|drv"
    # macro-enabled Office files
    r"|docm|dotm|xlsm|xltm|xlam|pptm|potm|ppam|ppsm|sldm)$",
    re.IGNORECASE,
)
_POWER_PROMPTS = {
    "lock": "Lock the PC?",
    "sleep": "Put the PC to sleep?",
    "signout": "Sign out of Windows?",
    "restart": "Restart the PC?",
    "shutdown": "Shut down the PC?",
}


@dataclass(slots=True)
class Assessment:
    """Static analysis of one action, before origin, taint and rules."""

    level: RiskLevel
    reasons: list[str] = field(default_factory=list)
    prompt: str = ""
    paths: list[WinPath] = field(default_factory=list)
    segments: list[str] = field(default_factory=list)
    read_only: bool = False

    def raise_to(self, level: RiskLevel, reason: str) -> None:
        if level > self.level:
            self.level = level
            self.reasons.insert(0, reason)
        elif level == self.level and reason not in self.reasons:
            self.reasons.append(reason)


class Analyzer:
    """Assigns a risk level and a confirmation prompt to an action."""

    def __init__(self, ctx: PathContext, *, mass_threshold: int = 25) -> None:
        self.ctx = ctx
        self.mass_threshold = mass_threshold

    def assess(self, action: Action) -> Assessment:
        tool = str(action.tool)
        args = action.args if isinstance(action.args, dict) else {}
        base = catalog_risk(tool)
        spec = TOOL_CATALOG.get(tool)
        a = Assessment(base, [f"{tool} is {base.name}" if spec else "unknown tool"])
        handler = getattr(self, "_" + tool.replace(".", "_"), None)
        if handler is not None and spec is not None:
            handler(action, args, a)
        if not a.prompt:
            a.prompt = _default_prompt(tool, args)
        return a

    # -- shell -------------------------------------------------------------
    def _shell_run(self, action: Action, args: dict[str, Any], a: Assessment) -> None:
        command = _text(args.get("command"))
        cwd = _text(args.get("cwd")) or None
        untrusted = action.tainted or action.origin is Origin.REMOTE
        v = analyze_shell(command, cwd=cwd, ctx=self.ctx, untrusted=untrusted)
        a.paths.extend(v.paths)
        if cwd:
            a.paths.append(normalize(cwd, self.ctx))
        a.segments.extend(v.segments)
        a.read_only = v.read_only
        if v.level >= L3:
            a.raise_to(L3, v.reasons[0])
        elif v.read_only and action.origin in USER_ORIGINS and not action.tainted:
            a.level, a.reasons = L1, ["read-only command the user asked for"]
        elif v.read_only:
            a.reasons = ["read-only command, but not asked for directly by the user"]
        else:
            a.reasons = list(v.reasons[:3]) or a.reasons
        a.prompt = _shell_prompt(_redacted(command))

    # -- UI ----------------------------------------------------------------
    def _input_click(self, action: Action, args: dict[str, Any], a: Assessment) -> None:
        labels = label_texts(args)
        hit = risky_label(labels)
        if hit:
            a.raise_to(L2, f'the control "{clip(hit, 40)}" may send, buy or delete')
        if labels:
            verb = "Press" if action.tool == "uia.invoke" else "Click"
            a.prompt = f'{verb} "{clip(labels[0], 50)}"?'
        elif "x" in args and "y" in args:
            a.prompt = f"Click at {args.get('x')}, {args.get('y')}?"

    _uia_invoke = _input_click

    def _input_hotkey(
        self, action: Action, args: dict[str, Any], a: Assessment
    ) -> None:
        keys = _text(args.get("keys"))
        why = risky_hotkey(keys)
        if why:
            a.raise_to(L2, f"{keys} {why}")
        a.prompt = f"Press {clip(keys, 40)}?"

    def _input_type(self, action: Action, args: dict[str, Any], a: Assessment) -> None:
        text = _text(args.get("text"))
        looks_like = typed_command(text)
        if looks_like:
            a.raise_to(
                L2, f'the typed text is a command line ("{looks_like}"), not prose'
            )
        if "\n" in text or "\r" in text:
            v = analyze_shell(text, ctx=self.ctx, untrusted=action.tainted)
            if v.level >= L3:
                a.raise_to(
                    L2, f"the typed text looks like a dangerous command: {v.reasons[0]}"
                )
        a.prompt = _type_prompt(_redacted(text))

    # -- web ---------------------------------------------------------------
    def _web_open(self, action: Action, args: dict[str, Any], a: Assessment) -> None:
        url = _text(args.get("url"))
        level, reason = url_risk(url)
        a.raise_to(level, reason)
        a.prompt = f"Open {clip(url, 80)}?"

    # -- files -------------------------------------------------------------
    def _path(self, raw: Any, a: Assessment) -> tuple[WinPath, frozenset[str]]:
        path = normalize(_text(raw), self.ctx)
        a.paths.append(path)
        return path, classify(path, self.ctx)

    def _files_delete(
        self, action: Action, args: dict[str, Any], a: Assessment
    ) -> None:
        raws = _list(args.get("paths", args.get("path")))
        if not raws:
            a.raise_to(L2, "no files given")
        for raw in raws:
            _, flags = self._path(raw, a)
            if flags & {"system", "startup", "device"}:
                a.raise_to(
                    L3, f"deletes in a protected system location ({clip(raw, 50)})"
                )
            elif flags & {"root", "root_wildcard", "users_root", "profile_root"}:
                a.raise_to(L3, f"deletes a whole drive or profile ({clip(raw, 50)})")
            elif "remote" in flags:
                a.raise_to(L2, "deletes files on another computer")
        if len(raws) > self.mass_threshold:
            a.raise_to(
                L3, f"deletes {len(raws)} files at once (limit {self.mass_threshold})"
            )
        a.prompt = _files_prompt("Delete", raws)

    def _files_move(self, action: Action, args: dict[str, Any], a: Assessment) -> None:
        self._move_copy(args, a, move=True)

    def _files_copy(self, action: Action, args: dict[str, Any], a: Assessment) -> None:
        self._move_copy(args, a, move=False)

    def _move_copy(self, args: dict[str, Any], a: Assessment, *, move: bool) -> None:
        sources = _list(args.get("src", args.get("paths")))
        dest = _text(args.get("dest"))
        for raw in sources:
            _, flags = self._path(raw, a)
            if "credential" in flags:
                a.raise_to(L3, f"copies a credential store ({clip(raw, 50)})")
            elif "kairo_state" in flags:
                a.raise_to(L2, f"takes Kairo's own settings or token ({clip(raw, 50)})")
            if move and flags & {"system", "startup", "device"}:
                a.raise_to(
                    L3, f"moves files out of a protected location ({clip(raw, 50)})"
                )
            if move and flags & {"root", "root_wildcard", "users_root", "profile_root"}:
                a.raise_to(L3, f"moves a whole drive or profile ({clip(raw, 50)})")
            if "wildcard" in flags:
                a.raise_to(L2, "uses a wildcard (many files)")
        if dest:
            _, flags = self._path(dest, a)
            if flags & {"system", "startup", "device"}:
                a.raise_to(
                    L3, f"writes into a protected system location ({clip(dest, 50)})"
                )
            else:
                _write_target_risk(dest, flags, a)
                if "remote" in flags:
                    a.raise_to(L2, "sends files to another computer")
        if len(sources) > self.mass_threshold:
            a.raise_to(L2, f"{len(sources)} files at once")
        verb = "Move" if move else "Copy"
        a.prompt = _files_prompt(verb, sources, dest)

    def _files_write(self, action: Action, args: dict[str, Any], a: Assessment) -> None:
        raw = _text(args.get("path"))
        _, flags = self._path(raw, a)
        if flags & {"system", "startup", "device"}:
            a.raise_to(L3, f"writes into a protected system location ({clip(raw, 50)})")
        else:
            _write_target_risk(raw, flags, a)
        a.prompt = _files_prompt("Write", [raw])

    def _files_open(self, action: Action, args: dict[str, Any], a: Assessment) -> None:
        raw = _text(args.get("path"))
        _, flags = self._path(raw, a)
        if _RUNNABLE.search(raw.rstrip(" .")):
            a.raise_to(L2, "opening this file runs a program")
        if "remote" in flags:
            a.raise_to(L2, "opens a file on another computer")
        a.prompt = _files_prompt("Open", [raw])

    def _files_open_folder(
        self, action: Action, args: dict[str, Any], a: Assessment
    ) -> None:
        raw = _text(args.get("name"))
        if "\\" in raw or "/" in raw:
            _, flags = self._path(raw, a)
            if "remote" in flags:
                a.raise_to(L2, "opens a folder on another computer")
        a.prompt = f"Open the {clip(raw, 50)} folder?"

    # -- apps, system, keys, extensions -------------------------------------
    def _apps_open(self, action: Action, args: dict[str, Any], a: Assessment) -> None:
        name = _text(args.get("name"))
        if ("\\" in name or "/" in name) and _RUNNABLE.search(name.rstrip(" .")):
            _, flags = self._path(name, a)
            if "system" not in flags:
                a.raise_to(L2, "runs a program file outside Program Files")
        a.prompt = f"Open {clip(name, 50)}?"

    def _apps_close(self, action: Action, args: dict[str, Any], a: Assessment) -> None:
        a.prompt = f"Close {clip(_text(args.get('name')), 50)}?"

    def _system_power(
        self, action: Action, args: dict[str, Any], a: Assessment
    ) -> None:
        what = _text(args.get("action")).casefold().replace(" ", "").replace("_", "")
        what = {"signoff": "signout", "logoff": "signout", "reboot": "restart"}.get(
            what, what
        )
        if what == "lock":
            a.level, a.reasons = L1, ["locking the PC is reversible"]
        a.prompt = _POWER_PROMPTS.get(what, "Change the PC's power state?")

    def _keys_remove(self, action: Action, args: dict[str, Any], a: Assessment) -> None:
        a.prompt = f"Delete the stored {clip(_text(args.get('provider')), 30)} API key?"

    def _keys_request(
        self, action: Action, args: dict[str, Any], a: Assessment
    ) -> None:
        a.prompt = (
            f"Add or replace the {clip(_text(args.get('provider')), 30)} API key?"
        )

    def _extend_install_repo(
        self, action: Action, args: dict[str, Any], a: Assessment
    ) -> None:
        a.raise_to(L2, "installs third-party code")
        a.prompt = f"Install {clip(_text(args.get('url')), 70)} as a Kairo extension?"

    def _extend_remove(
        self, action: Action, args: dict[str, Any], a: Assessment
    ) -> None:
        a.prompt = f"Uninstall the {clip(_text(args.get('name')), 40)} extension?"


def _shell_prompt(command: str) -> str:
    """The confirmation text. A long command shows both ends and its length, so
    a harmless-looking start cannot hide what the end does."""
    flat = clip(command, 10**6)
    if len(flat) <= 80:
        return f"Run this PowerShell command: {flat}?"
    return (
        f"Run this long PowerShell command ({len(flat)} characters, "
        f"starting {flat[:45]} ... and ending {flat[-30:].lstrip()})?"
    )


def _type_prompt(text: str) -> str:
    flat = clip(text, 10**6)
    if len(flat) <= 60:
        return f'Type "{flat}"?'
    head, tail = flat[:35], flat[-25:]
    return f'Type {len(flat)} characters, starting "{head}" and ending "{tail}"?'


def _write_target_risk(raw: str, flags: frozenset[str], a: Assessment) -> None:
    """Escalate a file that is written, copied or moved *to* ``raw``."""
    if flags & {"credential", "sensitive"}:
        a.raise_to(L2, "overwrites a secret or credential file")
    elif "kairo_state" in flags:
        a.raise_to(L2, "changes Kairo's own settings, rules or token")
    elif "autorun" in flags:
        a.raise_to(L2, "changes a file that programs run on their own")
    elif _RUNNABLE.search(raw.rstrip(" .")):
        a.raise_to(L2, "creates a program or script file")
    elif "remote" in flags:
        a.raise_to(L2, "writes a file on another computer")


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return " ".join(_text(v) for v in value)
    return str(value)


def _list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_text(v) for v in value if _text(v)]
    text = _text(value)
    return [text] if text else []


def _split(raw: str) -> list[str]:
    return [p for p in re.split(r"[\\/]+", fold(raw).strip().rstrip("\\/")) if p]


def _files_prompt(verb: str, raws: list[str], dest: str = "") -> str:
    """'Delete 3 files from Downloads?' / 'Move report.pdf to Documents?'"""
    if not raws:
        return f"{verb} these files?"
    parents = {tuple(_split(r)[:-1]) for r in raws}
    parent = next(iter(parents)) if len(parents) == 1 else ()
    where = parent[-1] if parent else ""
    if verb == "Delete":
        what = clip(_split(raws[0])[-1] if _split(raws[0]) else raws[0], 40)
        what = what if len(raws) == 1 else f"{len(raws)} files"
        return f"Delete {what} from {where}?" if where else f"Delete {what}?"
    what = (
        clip((_split(raws[0]) or [raws[0]])[-1], 40)
        if len(raws) == 1
        else f"{len(raws)} files"
    )
    if dest:
        target = (_split(dest) or [dest])[-1]
        return f"{verb} {what} to {clip(target, 40)}?"
    if verb == "Write":
        return f"Write {what} in {where}?" if where else f"Write {what}?"
    return f"{verb} {what}?"


def _default_prompt(tool: str, args: dict[str, Any]) -> str:
    spec = TOOL_CATALOG.get(tool)
    if spec is None:
        return f"Run the {clip(tool, 40)} tool?"
    return f"{spec.description}?"


def _redacted(text: str) -> str:
    from kairo.guardian.redact import redact_text

    return redact_text(text, limit=None)


__all__ = [
    "Analyzer",
    "Assessment",
    "DESTRUCTIVE",
    "OUTWARD",
    "TAINT_EXEMPT",
    "USER_ORIGINS",
]
