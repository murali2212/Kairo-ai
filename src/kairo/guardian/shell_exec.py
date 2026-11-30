"""Risk handlers for execution, network and nested shells (``shell_risk``).

Covers ``Invoke-Expression``, downloaders, living-off-the-land binaries,
memory dumpers, remoting, and the nested interpreters whose payload is
re-analysed: ``powershell -EncodedCommand``/``-Command``, ``cmd /c``,
``Start-Process`` and ``bash -c``/``wsl``.
"""

from __future__ import annotations

import base64
import binascii

from kairo.guardian import shell_tables as T
from kairo.guardian.shell_handlers import _on
from kairo.guardian.shell_parse import command_name
from kairo.guardian.shell_risk import (
    _URL_RE,
    _Acc,
    _matches,
    _param,
    _path_args,
    _script,
    _show,
    _touch,
    _value,
)
from kairo.guardian.winpaths import WinPath

# -- execution and network ------------------------------------------------------


@_on("invoke-expression")
def _iex(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    acc.features.add("executor")
    acc.mid("executes text as code (Invoke-Expression)")


@_on("invoke-webrequest", "invoke-restmethod", "start-bitstransfer", "bitsadmin")
def _download(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    acc.features.add("downloader")
    method = _value(low, "method") or ""
    send_flags = (
        "-d",
        "--data",
        "-f",
        "--form",
        "-t",
        "--upload-file",
        "--json",
        "-body",
        "-infile",
    )
    if (
        method.strip("'\"") in ("post", "put", "patch")
        or any(
            a in send_flags or a.startswith(("--data", "-body", "-infile")) for a in low
        )
        or "/upload" in low
    ):
        acc.features.add("network_send")
    out = _value(low, "outfile", "destination") or _flag_value(low, ("-o", "--output"))
    if out is None and cmd.name == "bitsadmin" and low:
        out = low[-1]
    if out:
        acc.outfiles.add(command_name(out))
        _touch(acc, out, cwd, "downloads into")
    acc.mid("downloads or sends data over the network")


def _flag_value(low: list[str], flags: tuple[str, ...]) -> str | None:
    for i, a in enumerate(low[:-1]):
        if a in flags:
            return low[i + 1]
    return None


@_on("certutil")
def _certutil(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    if any(a in ("-urlcache", "-verifyctl", "/urlcache") for a in low) or any(
        _URL_RE.search(a) for a in low
    ):
        acc.features.add("downloader")
        positional = [a for a in low if not a.startswith(("-", "/"))]
        if len(positional) >= 2:
            acc.outfiles.add(command_name(positional[-1]))
        acc.mid("downloads a file with certutil")
    elif any(a in ("-decode", "-decodehex") for a in low):
        acc.features.add("decoder")
        acc.mid("decodes a file with certutil")
    elif not any(a in ("-hashfile", "-dump", "-?") for a in low):
        acc.mid("runs certutil")


@_on("mshta", "regsvr32", "rundll32", "msxsl", "odbcconf", "cmstp")
def _lolbin(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    joined = " ".join(low)
    if _URL_RE.search(joined) or any(
        s in joined for s in ("javascript:", "vbscript:", "scrobj")
    ):
        acc.high(f"runs remote script code through {cmd.name}")
    if cmd.name == "rundll32" and "comsvcs" in joined and "minidump" in joined:
        acc.high("dumps process memory (credential theft)")
    acc.runs.add(cmd.name)
    acc.mid(f"runs code through {cmd.name}")


@_on("procdump", "procdump64", "createdump", "sqldumper")
def _dump(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    if any("lsass" in a for a in low):
        acc.high("dumps LSASS memory (credential theft)")
    acc.mid("dumps process memory")


@_on("invoke-command", "enter-pssession", "new-pssession", "psexec", "psexec64")
def _remote(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    if cmd.name == "invoke-command" and _value(low, "computername", "session") is None:
        acc.mid("runs a script block")
    else:
        acc.mid("runs commands on another computer")


@_on(
    "invoke-item", "add-type", "import-module", "invoke-history", "set-executionpolicy"
)
def _misc_exec(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    for raw in _path_args(cmd):
        acc.runs.add(command_name(raw))
    acc.mid(f"runs {cmd.name}")


# -- nested shells --------------------------------------------------------------


def _requote(words: list[str]) -> str:
    return " ".join(f'"{w}"' if (" " in w or not w) else w for w in words)


@_on("powershell")
def _powershell(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    args = cmd.args
    i = 0
    ran = False
    while i < len(args):
        lw = low[i]
        name = lw.lstrip("-/").split(":", 1)[0] if lw[:1] in "-/" else ""
        if not name:
            _script(acc, " ".join(args[i:]), "ps", depth + 1, cwd)
            ran = True
            break
        value = args[i + 1] if i + 1 < len(args) else ""
        if name == "ec" or "encodedcommand".startswith(name):
            _encoded(acc, value, depth, cwd)
            ran = True
            i += 2
        elif "command".startswith(name):
            if value == "-":
                acc.features.add("executor")
            _script(acc, " ".join(args[i + 1 :]), "ps", depth + 1, cwd)
            ran = True
            break
        elif "file".startswith(name):
            acc.runs.add(command_name(value))
            acc.mid(f"runs a PowerShell script file ({_show(value)})")
            ran = True
            break
        elif (
            name in ("ep", "ex") or "executionpolicy".startswith(name) and len(name) > 2
        ):
            acc.mid("bypasses the PowerShell execution policy")
            i += 2
        elif "windowstyle".startswith(name):
            if value.casefold() in ("hidden", "1"):
                acc.mid("runs in a hidden window")
            i += 2
        else:
            i += 1
    if not ran:
        acc.mid("starts a PowerShell session")
    acc.mid("starts another PowerShell")


def _encoded(acc: _Acc, blob: str, depth: int, cwd: WinPath | None) -> None:
    text = decode_encoded_command(blob)
    if text is None:
        acc.mid("runs an encoded command that cannot be decoded")
        return
    acc.mid("runs a base64-encoded command")
    _script(acc, text, "ps", depth + 1, cwd)


def decode_encoded_command(blob: str) -> str | None:
    """Decode a ``-EncodedCommand`` value (base64 of UTF-16LE, or UTF-8)."""
    clean = "".join(blob.split()).strip("'\"")
    if not clean:
        return None
    clean += "=" * (-len(clean) % 4)
    try:
        raw = base64.b64decode(clean, validate=True)
    except (binascii.Error, ValueError):
        return None
    for encoding in ("utf-16-le", "utf-8"):
        try:
            text = raw.decode(encoding)
        except UnicodeDecodeError:
            continue
        if text and all(ch.isprintable() or ch in "\r\n\t" for ch in text):
            return text
    return None


@_on("cmd")
def _cmd(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    for i, a in enumerate(low):
        if a in ("/c", "/k", "/r"):
            rest = cmd.args[i + 1 :]
            inner = rest[0] if len(rest) == 1 else _requote(rest)
            _script(acc, inner, "cmd", depth + 1, cwd)
            break
        if a[:2] in ("/c", "/k") and len(a) > 2 and not a.startswith("/d"):
            _script(
                acc,
                cmd.args[i][2:] + " " + _requote(cmd.args[i + 1 :]),
                "cmd",
                depth + 1,
                cwd,
            )
            break
    acc.mid("starts a Command Prompt")


@_on("start-process")
def _start(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    args = cmd.args
    file = _value(low, "filepath") or ""
    arglist: list[str] = []
    positional: list[str] = []
    skip = False
    for i, word in enumerate(args):
        if skip:
            skip = False
            continue
        param = _param(word)
        if param is None:
            positional.append(word)
        elif _matches(param, ("argumentlist", "args")):
            if i + 1 < len(args):
                arglist.extend(a for a in args[i + 1].split(",") if a)
            skip = True
        elif _matches(param, ("filepath", "verb", "workingdirectory", "windowstyle")):
            if (
                _matches(param, ("verb",))
                and i + 1 < len(args)
                and low[i + 1] == "runas"
            ):
                acc.mid("asks for administrator rights")
            skip = True
    if not file and positional:
        file, positional = positional[0], positional[1:]
    if file:
        acc.runs.add(command_name(file))
        if _URL_RE.search(file):
            acc.mid("opens a web address")
        else:
            inner = _requote([file.strip("'\""), *positional, *arglist])
            shell = T.ALIASES.get(command_name(file), command_name(file))
            if arglist or shell in ("powershell", "cmd", "bash"):
                _script(acc, inner, "ps", depth + 1, cwd)
    acc.mid("starts a program")


@_on("bash")
def _bash(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    args = cmd.args
    for i, a in enumerate(low):
        if a in ("-c", "-e", "--exec", "--"):
            rest = args[i + 1 :]
            _script(
                acc, rest[0] if len(rest) == 1 else _requote(rest), "ps", depth + 1, cwd
            )
            break
    else:
        if args and not low[0].startswith("-"):
            _script(acc, _requote(args), "ps", depth + 1, cwd)
    acc.mid("runs a Linux shell command")


__all__ = ["decode_encoded_command"]
