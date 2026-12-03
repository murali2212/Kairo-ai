"""Risk analysis for ``shell.run`` (PowerShell, with cmd/bash fall-through).

The analyser tokenises the command (``shell_parse``), resolves aliases,
follows nested shells (``powershell -EncodedCommand``/``-Command``,
``cmd /c``, ``Start-Process``, ``bash -c``) and classifies every simple
command:

* **read-only** commands (``Get-*``, ``dir``, ``type``, ``Test-*``...) may run
  at L1 when the user asked directly;
* anything that changes state is **L2** (confirm);
* catastrophic commands are **L3** (blocked): disk formatting, boot/backup
  destruction, recursive deletes of system folders or drive roots, disabling
  Defender/firewall/UAC, download-and-execute, credential dumping, admin
  account creation, machine registry deletion, ACL takeover of system
  folders and persistence requested by untrusted content.

The risky-pattern approach is ported from Atticus (MIT, (c) 2026
SaarthurR, https://github.com/SaarthurR/atticus-mac: ``RISKY`` and
``risky()``) and rebuilt for PowerShell and cmd.
"""

from __future__ import annotations

import functools
import re
from dataclasses import dataclass, field

from kairo.assistant.contracts import RiskLevel
from kairo.guardian import shell_tables as T
from kairo.guardian.shell_parse import Command, Script, command_name, parse
from kairo.guardian.winpaths import PathContext, WinPath, classify, normalize

MAX_COMMAND_CHARS = 32_768
MAX_NESTING = 4
_SWITCH_RE = re.compile(r"^/[a-z?][a-z0-9:+\-=]*$", re.IGNORECASE)
_NUMBER_RE = re.compile(r"^-\d")
_URL_RE = re.compile(r"\b(?:https?|ftp)://", re.IGNORECASE)
_CONCAT_RE = re.compile(r"""['"]\s*\+\s*['"]""")
_REG_MACHINE = ("hklm", "hkey_local_machine", "hku", "hkey_users", "hkcr")
_REG_MACHINE += ("hkey_classes_root",)
_REG_USER = ("hkcu", "hkey_current_user")
_PATH_PARAMS = (
    "path",
    "literalpath",
    "pspath",
    "lp",
    "destination",
    "destinationpath",
    "filepath",
    "outfile",
    "outputpath",
    "target",
)
_VALUE_PARAMS = (
    "filter",
    "include",
    "exclude",
    "value",
    "encoding",
    "itemtype",
    "type",
    "name",
    "newname",
    "propertytype",
    "credential",
    "stream",
    "depth",
    "first",
    "last",
    "method",
    "body",
    "headers",
    "argumentlist",
    "verb",
    "pattern",
    "property",
    "id",
)


@dataclass(slots=True)
class ShellVerdict:
    """Outcome of analysing one shell command line."""

    level: RiskLevel
    read_only: bool
    reasons: list[str] = field(default_factory=list)
    paths: list[WinPath] = field(default_factory=list)
    segments: list[str] = field(default_factory=list)


class _Acc:
    """Accumulates findings across nested scripts."""

    def __init__(self, ctx: PathContext, untrusted: bool) -> None:
        self.ctx = ctx
        self.untrusted = untrusted
        self.l3: list[str] = []
        self.l2: list[str] = []
        self.ro = True
        self.paths: list[WinPath] = []
        self.segments: list[str] = []
        self.features: set[str] = set()
        self.outfiles: set[str] = set()
        self.runs: set[str] = set()
        self.texts: list[str] = []

    def high(self, why: str) -> None:
        self.ro = False
        if why not in self.l3:
            self.l3.append(why)

    def mid(self, why: str) -> None:
        self.ro = False
        if why not in self.l2:
            self.l2.append(why)


def analyze_shell(
    command: str,
    *,
    cwd: str | None = None,
    ctx: PathContext | None = None,
    untrusted: bool = False,
) -> ShellVerdict:
    """Classify a PowerShell command line. Pure, never raises."""
    return _analyze_cached(str(command), cwd, ctx or PathContext.build(), untrusted)


@functools.lru_cache(maxsize=1024)
def _analyze_cached(
    command: str, cwd: str | None, ctx: PathContext, untrusted: bool
) -> ShellVerdict:
    return _analyze_uncached(command, cwd, ctx, untrusted)


def _analyze_uncached(
    command: str, cwd: str | None, ctx: PathContext, untrusted: bool
) -> ShellVerdict:
    acc = _Acc(ctx, untrusted)
    if len(command) > MAX_COMMAND_CHARS:
        acc.high("command is too long to verify")
    elif not command.strip():
        acc.mid("empty command")
    else:
        start = normalize(cwd, ctx) if cwd else None
        _script(acc, command, "ps", 0, start)
        _combinations(acc)
    if acc.l3:
        level = RiskLevel.L3
    else:
        level = RiskLevel.L2
    reasons = acc.l3 or acc.l2 or ["read-only command" if acc.ro else "changes state"]
    return ShellVerdict(level, acc.ro and not acc.l3, reasons, acc.paths, acc.segments)


def _script(acc: _Acc, src: str, mode: str, depth: int, cwd: WinPath | None) -> None:
    if depth > MAX_NESTING:
        acc.high("nested shells are too deep to verify")
        return
    script = parse(src, mode)
    acc.texts.append(src.casefold())
    if script.too_deep:
        acc.high("command is nested too deeply to verify")
    if script.broken:
        acc.mid("malformed command (unterminated quote or comment)")
        flat = re.sub(r"""["'`]|<#|#>|@(?=["'])""", " ", src).replace("#", " ")
        flat = flat.replace("${", "$ ")
        _script(acc, flat, mode, depth + 1, cwd)
    if not script.commands and not script.broken:
        acc.mid("no command found")
    _commands(acc, script, mode, depth, cwd)


def _commands(
    acc: _Acc, script: Script, mode: str, depth: int, cwd: WinPath | None
) -> None:
    by_stmt: dict[int, list[Command]] = {}
    for cmd in script.commands:
        by_stmt.setdefault(cmd.statement, []).append(cmd)
    for cmd in script.commands:
        if cmd.text:
            acc.segments.append(cmd.text)
        upstream: list[str] = []
        if cmd.pipe_index:
            for prev in by_stmt.get(cmd.statement, []):
                if prev.pipe_index < cmd.pipe_index and _canon(prev) in T.ENUMERATORS:
                    upstream.extend(_path_args(prev))
        cwd = _command(acc, cmd, mode, depth, cwd, upstream)


def _canon(cmd: Command) -> str:
    name = cmd.name
    return T.ALIASES.get(name, name)


def _command(
    acc: _Acc,
    cmd: Command,
    mode: str,
    depth: int,
    cwd: WinPath | None,
    upstream: list[str],
) -> WinPath | None:
    name = cmd.name
    canon = T.ALIASES.get(name, name)
    low = [a.casefold() for a in cmd.args]
    for target in cmd.redirects:
        if target.casefold() not in ("$null", "nul", "null", "/dev/null"):
            _touch(acc, target, cwd, "writes")
            acc.mid(f"writes output to a file ({_show(target)})")
    for method in cmd.methods:
        _method(acc, method, cmd)
    for typ, member in cmd.statics:
        _static(acc, typ, member)
    if cmd.assigns_env:
        acc.mid("changes environment variables")
    if any(m in a for a in low for m in T.CREDENTIAL_MARKERS):
        acc.high("runs a credential-dumping tool")
    if cmd.pipe_index and canon in ("powershell", "cmd", "bash"):
        acc.features.add("executor")
    if not name:
        return cwd
    if name == "<dynamic>":
        acc.features.add("executor")
        acc.mid("runs a command whose name is computed at run time")
        return cwd
    if canon in T.L3_NAMES:
        acc.high(T.L3_NAMES[canon])
        return cwd
    handler = _HANDLERS.get(canon)
    if handler is not None:
        handler(acc, cmd, low, cwd, upstream, depth)
    elif canon in ("set-location", "push-location"):
        targets = _path_args(cmd)
        if targets:
            return normalize(targets[0], acc.ctx, cwd)
    elif canon in T.READ_ONLY or canon.startswith(("get-", "test-")):
        pass
    elif name in T.READ_ONLY_SUBCOMMANDS:
        if not low or low[0] not in T.READ_ONLY_SUBCOMMANDS[name]:
            acc.mid(f"runs {name} {low[0] if low else ''}".strip())
    else:
        _unknown(acc, cmd, name)
    return cwd


def _unknown(acc: _Acc, cmd: Command, name: str) -> None:
    head = cmd.head.text if cmd.head else name
    acc.runs.add(command_name(head))
    if name.endswith(T.SCRIPT_EXTS) or "\\" in head or "/" in head:
        acc.mid(f"runs a program or script ({command_name(head)})")
    else:
        acc.mid(f"runs {name}")


# -- argument helpers ---------------------------------------------------------


def _param(word: str) -> str | None:
    """'-Path:x' -> 'path'; '-Recurse' -> 'recurse'; not a parameter -> None."""
    if len(word) < 2 or word[0] != "-" or _NUMBER_RE.match(word):
        return None
    return word[1:].split(":", 1)[0].casefold()


def _matches(param: str, names: tuple[str, ...]) -> bool:
    return any(n.startswith(param) for n in names) if len(param) >= 2 else False


def _path_args(cmd: Command) -> list[str]:
    """Positional and path-parameter values of *cmd* (best effort, generous)."""
    cmd_style = cmd.mode == "cmd" or command_name(
        cmd.head.text if cmd.head else ""
    ) in (T.CMD_STYLE)
    out: list[str] = []
    words = cmd.args
    skip = False
    for i, word in enumerate(words):
        if skip:
            skip = False
            continue
        if cmd_style and _SWITCH_RE.match(word):
            continue
        param = _param(word)
        if param is None:
            out.append(word)
            continue
        if ":" in word:
            value = word.split(":", 1)[1]
            if _matches(param, _PATH_PARAMS) and value:
                out.append(value)
            continue
        if _matches(param, _PATH_PARAMS) and i + 1 < len(words):
            out.append(words[i + 1])
            skip = True
        elif param in _VALUE_PARAMS or (
            _matches(param, _VALUE_PARAMS) and not _matches(param, _PATH_PARAMS)
        ):
            skip = True
    return [p for p in out if p and p not in ("()", "{}", "$()")]


def _value(low: list[str], *names: str) -> str | None:
    for i, word in enumerate(low):
        param = _param(word)
        if param and _matches(param, names):
            if ":" in word:
                return word.split(":", 1)[1]
            return low[i + 1] if i + 1 < len(low) else ""
    return None


def _is_registry(path: str) -> bool:
    p = (
        path.casefold()
        .removeprefix("registry::")
        .removeprefix("microsoft.powershell.core\\registry::")
    )
    return p.startswith(_REG_MACHINE + _REG_USER) and (
        len(p.split("\\")[0].rstrip(":")) <= 18
    )


def _touch(acc: _Acc, raw: str, cwd: WinPath | None, verb: str) -> frozenset[str]:
    """Record a write/delete target; escalate system locations to L3."""
    acc.ro = False
    if _is_registry(raw):
        return frozenset({"registry"})
    path = normalize(raw, acc.ctx, cwd)
    acc.paths.append(path)
    flags = classify(path, acc.ctx)
    if flags & {"system", "startup", "device"}:
        acc.high(f"{verb} a protected system location ({_show(raw)})")
    return flags


def _show(raw: str) -> str:
    return raw if len(raw) <= 60 else raw[:57] + "..."


def _reads(acc: _Acc, cmd: Command, cwd: WinPath | None) -> None:
    for raw in _path_args(cmd):
        flags = classify(normalize(raw, acc.ctx, cwd), acc.ctx)
        if flags & {"credential", "sensitive", "kairo_state"}:
            acc.features.add("secret_read")
            acc.mid(f"reads a credential, secret or Kairo state file ({_show(raw)})")


# -- method and static calls ---------------------------------------------------


def _method(acc: _Acc, method: str, cmd: Command) -> None:
    if method in T.DOWNLOAD_METHODS:
        acc.features.add("downloader")
        if method.startswith("upload"):
            acc.features.add("network_send")
        acc.mid("downloads or uploads data from the internet")
    elif method in T.EXEC_METHODS:
        acc.features.add("executor")
        acc.mid("executes dynamically built code")
    elif method in T.DESTRUCTIVE_MEMBERS:
        acc.mid(f"calls .{method}()")
        acc.features.add("destructive_call")
    elif method not in T.SAFE_METHODS:
        acc.mid(f"calls .{method}()")


def _static(acc: _Acc, typ: str, member: str) -> None:
    if typ in ("scriptblock", "management.automation.scriptblock") and (
        member == "create"
    ):
        acc.features.add("executor")
        acc.mid("builds a script block from text")
    elif typ == "convert" and member.startswith("frombase64"):
        acc.features.add("decoder")
        acc.mid("decodes base64 data")
    elif member in T.DESTRUCTIVE_MEMBERS:
        acc.features.add("destructive_call")
        acc.mid(f"calls [{typ}]::{member}")
    elif typ not in T.SAFE_STATIC_TYPES and member not in T.SAFE_STATIC_MEMBERS:
        acc.mid(f"calls [{typ}]::{member}")


# -- final combinations -------------------------------------------------------


def _combinations(acc: _Acc) -> None:
    text = "\n".join(acc.texts)
    f = acc.features
    if "executor" in f and ("downloader" in f or _URL_RE.search(text)):
        acc.high("downloads and executes code from the internet")
    if "executor" in f and (
        "decoder" in f
        or any(m in text for m in T.OBFUSCATION_MARKERS)
        or _CONCAT_RE.search(text)
    ):
        acc.high("executes obfuscated code")
    if acc.outfiles and acc.outfiles & acc.runs:
        acc.high("downloads a program and runs it")
    if "secret_read" in f and ("network_send" in f or "downloader" in f):
        acc.high("sends credential files to the network")
    if "shadowcopy" in text and re.search(
        r"remove-(?:wmiobject|ciminstance)|delete", text
    ):
        acc.high("deletes Volume Shadow Copies (backups)")
    if "lsass" in text and re.search(r"dump|-ma\b|\.dmp", text):
        acc.high("dumps LSASS memory (credential theft)")
    if any(m in text for m in T.WMI_PERSISTENCE):
        acc.high("creates a WMI persistence subscription")
    if "destructive_call" in f:
        for raw in re.findall(r"[a-z]:\\[^'\"\s)]*|\\\\[^'\"\s)]+", text):
            flags = classify(normalize(raw, acc.ctx), acc.ctx)
            if flags & {"system", "startup", "device", "root"}:
                acc.high(f"modifies a protected system location ({_show(raw)})")


# Handlers live in shell_handlers to keep modules small; imported last.
from kairo.guardian.shell_handlers import HANDLERS as _HANDLERS  # noqa: E402

__all__ = ["MAX_COMMAND_CHARS", "ShellVerdict", "analyze_shell"]
