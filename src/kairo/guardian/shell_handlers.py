"""Per-command risk handlers for ``shell_risk`` (one function per family).

Each handler receives the accumulator, the command, its case-folded
arguments, the tracked working directory, paths piped in from an upstream
enumerator (``Get-ChildItem C:\\x | Remove-Item``) and the nesting depth.
Handlers only *raise* risk; anything they do not recognise stays L2.
"""

from __future__ import annotations

import base64
import binascii
from typing import Callable

from kairo.guardian import shell_tables as T
from kairo.guardian.shell_parse import Command, command_name
from kairo.guardian.shell_risk import (
    _URL_RE,
    _Acc,
    _is_registry,
    _matches,
    _param,
    _path_args,
    _reads,
    _script,
    _show,
    _touch,
    _value,
)
from kairo.guardian.winpaths import WinPath, classify, normalize

Handler = Callable[[_Acc, Command, list[str], "WinPath | None", list[str], int], None]
HANDLERS: dict[str, Handler] = {}


def _on(*names: str) -> Callable[[Handler], Handler]:
    def register(fn: Handler) -> Handler:
        for name in names:
            HANDLERS[name] = fn
        return fn

    return register


def _recursive(low: list[str]) -> bool:
    for a in low:
        if a in ("-r", "-rf", "-fr", "/s", "/mir", "/purge", "/e", "-recurse"):
            return True
        if len(a) >= 3 and "-recurse".startswith(a):
            return True
    return False


def _reg_key(raw: str) -> str:
    key = raw.casefold().removeprefix("microsoft.powershell.core\\")
    return key.removeprefix("registry::").replace("/", "\\")


def _machine_key(key: str) -> bool:
    return key.startswith(("hklm", "hkey_local_machine", "hku", "hkey_users"))


def _registry_write(acc: _Acc, key: str, low: list[str]) -> None:
    """Escalate writes to security-critical registry keys."""
    joined = " ".join(low)
    zero = any(a in T.FALSY for a in low)
    if "windows defender" in key or "\\windefend" in key:
        if "disable" in joined and not zero:
            acc.high("disables Microsoft Defender via the registry")
    if (
        "policies\\system" in key
        and zero
        and any(
            v in joined
            for v in (
                "enablelua",
                "consentpromptbehavioradmin",
                "promptonsecuredesktop",
            )
        )
    ):
        acc.high("disables User Account Control")
    if "image file execution options" in key or "\\silentprocessexit" in key:
        acc.high("hijacks program start-up (Image File Execution Options)")
    if "\\winlogon" in key and any(v in joined for v in ("shell", "userinit")):
        acc.high("replaces the Windows logon shell")
    if "\\control\\lsa" in key or "wdigest" in key:
        acc.high("weakens credential protection (LSA)")
    if "safeboot" in key:
        acc.high("changes Safe Mode boot configuration")
    if "\\services\\" in key and any(s in key for s in T.SECURITY_SERVICES):
        acc.high("tampers with a security service")
    if "firewallpolicy" in key and zero:
        acc.high("disables the Windows firewall")
    if any(k in key for k in ("\\currentversion\\run", "\\policies\\explorer\\run")):
        _persistence(acc, "adds a program to run at sign-in")
    acc.mid("changes the registry")


def _persistence(acc: _Acc, what: str) -> None:
    if acc.untrusted:
        acc.high(f"{what} (persistence from an untrusted request)")
    else:
        acc.mid(what)


# -- files --------------------------------------------------------------------


@_on(*T.DELETE_CMDS)
def _delete(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    targets = _path_args(cmd) or upstream
    recursive = _recursive(low)
    if not targets:
        acc.mid("deletes items")
    for raw in targets:
        if _is_registry(raw):
            key = _reg_key(raw)
            if _machine_key(key) or key.startswith(("hkcr", "hkey_classes_root")):
                acc.high("deletes machine-wide registry keys")
            else:
                _registry_write(acc, key, low)
            continue
        flags = _touch(acc, raw, cwd, "deletes in")
        if flags & {"root", "root_wildcard", "users_root"}:
            acc.high(f"deletes a whole drive or share ({_show(raw)})")
        elif "profile_root" in flags and (recursive or "wildcard" in flags):
            acc.high(f"deletes an entire user profile ({_show(raw)})")
        elif "credential" in flags:
            acc.mid(f"deletes stored credentials ({_show(raw)})")
    acc.mid("deletes files recursively" if recursive else "deletes files")


@_on(*(T.WRITE_CMDS - {"copy-item", "move-item", "rename-item"}))
def _write(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    targets = _path_args(cmd) or upstream
    name = command_name(cmd.head.text) if cmd.head else ""
    if name == "attrib" or cmd.name == "attrib":
        targets = [t for t in targets if t[:1] not in "+-"]
    for raw in targets:
        if _is_registry(raw):
            _registry_write(acc, _reg_key(raw), low)
        else:
            _touch(acc, raw, cwd, "writes to")
    acc.mid("changes files or settings")


@_on("copy-item", "move-item", "rename-item")
def _copy_move(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    canon = T.ALIASES.get(cmd.name, cmd.name)
    targets = _path_args(cmd) or upstream
    dest = _value(low, "destination", "target")
    if dest is not None:
        sources = [t for t in targets if t.casefold() != dest]
    elif canon != "rename-item" and len(targets) > 1:
        sources, dest = targets[:-1], targets[-1]
    else:
        sources = targets[:1]
    for raw in sources:
        flags = classify(normalize(raw, acc.ctx, cwd), acc.ctx)
        if "credential" in flags:
            acc.high(f"copies a credential store ({_show(raw)})")
        if canon != "copy-item":
            if flags & {"root", "users_root", "profile_root"}:
                acc.high(f"moves a whole drive or profile ({_show(raw)})")
            _touch(acc, raw, cwd, "moves from")
    if dest:
        flags = _touch(acc, dest, cwd, "writes to")
        if _recursive(low) and flags & {"root", "users_root", "profile_root"}:
            acc.high(f"mirrors over a drive root or profile ({_show(dest)})")
    verbs = {"copy-item": "copies files", "move-item": "moves files"}
    acc.mid(verbs.get(canon, "renames files"))


@_on("takeown", "icacls")
def _acl(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    modify = cmd.name == "takeown" or any(
        a.split(":")[0]
        in ("/grant", "/deny", "/remove", "/reset", "/setowner", "/setintegritylevel")
        or a.startswith(("/grant", "/deny", "/inheritance", "/restore"))
        for a in low
    )
    if not modify:
        return
    targets = [
        w
        for i, w in enumerate(cmd.args)
        if not w.startswith("/")
        and (i == 0 or low[i - 1] in ("/f", "/a") or ":" in w or "\\" in w)
    ]
    for raw in targets:
        flags = classify(normalize(raw, acc.ctx, cwd), acc.ctx)
        if flags & {"system", "startup", "root", "users_root"}:
            acc.high(f"takes over permissions of a system folder ({_show(raw)})")
        _touch(acc, raw, cwd, "changes permissions of")
    acc.mid("changes file ownership or permissions")


@_on("get-content")
def _get_content(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    _reads(acc, cmd, cwd)


@_on("sdelete", "sdelete64")
def _sdelete(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    if any(a in ("-z", "-c", "/z", "/c") for a in low):
        acc.high("wipes free disk space")
    _delete(acc, cmd, low, cwd, upstream, depth)


# -- registry, services, accounts ---------------------------------------------


@_on("reg")
def _reg(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    sub = low[0] if low else ""
    key = _reg_key(low[1]) if len(low) > 1 else ""
    if sub == "query":
        return
    if (
        sub in ("save", "export")
        and any(h in key for h in ("\\sam", "\\security", "\\system"))
        and _machine_key(key)
    ):
        acc.high("dumps registry hives that hold password hashes")
    elif sub == "delete" and (
        _machine_key(key) or key.startswith(("hkcr", "hkey_classes_root"))
    ):
        acc.high("deletes machine-wide registry keys")
    elif sub in ("add", "import", "load", "restore", "copy", "delete", "unload"):
        _registry_write(acc, key, low)
    acc.mid(f"runs reg {sub}".strip())


@_on("set-content")
def _set_content(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    _write(acc, cmd, low, cwd, upstream, depth)


@_on("sc")
def _sc(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    sub = low[0] if low else ""
    if sub not in T.SC_SUBCOMMANDS and sub not in T.READ_ONLY_SUBCOMMANDS["sc"]:
        _write(acc, cmd, low, cwd, upstream, depth)  # PowerShell 5.1: Set-Content
        return
    if sub in T.READ_ONLY_SUBCOMMANDS["sc"]:
        return
    service = low[1] if len(low) > 1 else ""
    if sub in ("stop", "delete", "config", "pause", "failure", "sdset") and (
        service in T.SECURITY_SERVICES
    ):
        acc.high(f"stops or disables a security service ({service})")
    if sub == "create":
        _persistence(acc, "creates a Windows service")
    acc.mid(f"changes a Windows service (sc {sub})")


@_on("stop-service", "set-service", "remove-service", "suspend-service")
def _service(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    if any(a in T.SECURITY_SERVICES for a in low):
        acc.high("stops or disables a security service")
    acc.mid("changes a Windows service")


@_on("stop-process")
def _kill(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    names = {command_name(a) for a in low}
    if names & T.CRITICAL_PROCESSES:
        acc.high("kills a critical system process")
    acc.mid("stops processes")


@_on("net")
def _net(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    sub = low[0] if low else ""
    rest = low[1:]
    flags = [a for a in rest if a.startswith("/")]
    positional = [a for a in rest if not a.startswith("/")]
    if sub == "user" and "/add" in flags:
        acc.high("creates a user account")
    elif (
        sub == "localgroup"
        and "/add" in flags
        and positional[:1]
        and (positional[0] in T.ADMIN_GROUPS)
    ):
        acc.high("adds a user to an administrators group")
    elif (
        sub == "user"
        and any(f.startswith("/active:y") for f in flags)
        and (positional[:1] in (["administrator"], ["guest"]))
    ):
        acc.high("enables a built-in privileged account")
    elif sub in ("stop", "pause") and any(a in T.SECURITY_SERVICES for a in positional):
        acc.high("stops a security service")
    elif sub in ("user", "localgroup") and not flags and len(positional) <= 1:
        return
    elif (
        sub in ("share", "use", "view", "session", "accounts", "config", "statistics")
        and not rest
    ):
        return
    acc.mid(f"runs net {sub}".strip())


@_on("add-localgroupmember")
def _group_add(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    group = _value(low, "group", "name") or (low[0] if low else "")
    if group.strip("'\"") in T.ADMIN_GROUPS:
        acc.high("adds a user to an administrators group")
    acc.mid("changes group membership")


@_on("enable-localuser")
def _enable_user(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    if any(a in ("administrator", "guest") for a in low):
        acc.high("enables a built-in privileged account")
    acc.mid("enables a user account")


@_on("set-alias")
def _alias(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    positional = [a for a in low if _param(a) is None]
    target = _value(low, "value") or (positional[1] if len(positional) > 1 else "")
    target = T.ALIASES.get(command_name(target), command_name(target))
    if target in T.L3_NAMES:
        acc.high(f"aliases a dangerous command ({target})")
    acc.mid("defines a command alias")


# -- Defender, firewall, boot, backups, logs ----------------------------------


@_on("set-mppreference", "add-mppreference", "remove-mppreference")
def _defender(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    for i, word in enumerate(low):
        param = _param(word) or ""
        value = (
            word.split(":", 1)[1]
            if ":" in word
            else (low[i + 1] if i + 1 < len(low) else "")
        )
        if param.startswith("disable") and value not in T.FALSY:
            acc.high("disables Microsoft Defender protection")
        if param.startswith("exclusion"):
            for item in value.split(","):
                item = item.strip("'\" ")
                flags = classify(normalize(item, acc.ctx, cwd), acc.ctx)
                if item in (
                    "*",
                    "exe",
                    "dll",
                    "ps1",
                    "bat",
                    "cmd",
                    "vbs",
                    "js",
                    ".exe",
                ) or (
                    flags
                    & {"root", "root_wildcard", "system", "users_root", "profile_root"}
                ):
                    acc.high("excludes broad locations from Defender scanning")
    acc.mid("changes Microsoft Defender settings")


@_on("mpcmdrun", "uninstall-windowsfeature", "disable-windowsoptionalfeature")
def _defender_tools(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    joined = " ".join(low)
    if "-removedefinitions" in joined or "defender" in joined:
        acc.high("removes Microsoft Defender")
    acc.mid("changes Windows security features")


@_on("set-netfirewallprofile")
def _fw_profile(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    value = _value(low, "enabled")
    if value is not None and value.strip("'\"") in T.FALSY:
        acc.high("disables the Windows firewall")
    acc.mid("changes firewall settings")


@_on("netsh")
def _netsh(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    joined = " ".join(low)
    if "advfirewall" in low and "set" in low and "state" in low and "off" in low:
        acc.high("disables the Windows firewall")
    elif "firewall" in low and (
        "disable" in low or "mode=disable" in low or "opmode=disable" in low
    ):
        acc.high("disables the Windows firewall")
    elif "wlan" in low and "export" in low and "key=clear" in joined:
        acc.high("exports saved Wi-Fi passwords")
    elif "show" in low and "key=clear" not in joined:
        return
    acc.mid("changes network configuration")


@_on("format")
def _format(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    if low == ["/?"]:
        return
    acc.high("formats a disk")


@_on("bcdedit")
def _bcdedit(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    if not low or low[0] in ("/enum", "/?", "/v"):
        acc.mid("reads boot configuration (needs administrator)")
    else:
        acc.high("edits the boot configuration")


@_on("vssadmin")
def _vss(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    sub = low[0] if low else ""
    if sub == "list":
        return
    if sub in ("delete", "resize"):
        acc.high("deletes Volume Shadow Copies (backups)")
    acc.mid("changes Volume Shadow Copies")


@_on("wbadmin")
def _wbadmin(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    if low[:1] == ["delete"]:
        acc.high("deletes Windows backups")
    acc.mid("changes Windows backups")


@_on("wmic")
def _wmic(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    if "shadowcopy" in low and "delete" in low:
        acc.high("deletes Volume Shadow Copies (backups)")
    if any(a in ("delete", "call", "create", "set") for a in low):
        acc.mid("changes system state via WMI")


@_on("cipher")
def _cipher(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    if any(a.startswith("/w") for a in low):
        acc.high("wipes free disk space")
    acc.mid("encrypts or decrypts files")


@_on("fsutil")
def _fsutil(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    if any(a in ("deletejournal", "setzerodata") for a in low):
        acc.high("destroys file-system data")
    acc.mid("changes file-system settings")


@_on("wevtutil", "auditpol")
def _logs(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    sub = low[0] if low else ""
    if sub in T.READ_ONLY_SUBCOMMANDS[cmd.name]:
        return
    if sub in ("cl", "clear-log", "/clear", "/remove"):
        acc.high("wipes security audit logs")
    acc.mid("changes event logging")


@_on("shutdown", "restart-computer", "stop-computer", "logoff")
def _power(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    if low[:1] in (["/a"], ["-a"]):
        acc.mid("cancels a pending shutdown")
    else:
        acc.mid("restarts, shuts down or signs out")


@_on("ipconfig")
def _ipconfig(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    if any(a not in ("/all", "/displaydns", "/?") for a in low):
        acc.mid("changes network configuration")


# -- persistence ----------------------------------------------------------------


@_on("schtasks")
def _schtasks(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    if "/query" in low[:1]:
        return
    if "/create" in low or "/change" in low:
        _persistence(acc, "creates a scheduled task")
    acc.mid("changes scheduled tasks")


@_on("register-scheduledtask", "new-service", "set-scheduledtask")
def _register(acc, cmd, low, cwd, upstream, depth):  # type: ignore[no-untyped-def]
    what = (
        "creates a Windows service"
        if cmd.name == "new-service"
        else "creates a scheduled task"
    )
    _persistence(acc, what)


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
            _script(acc, _requote(args[i:]), "ps", depth + 1, cwd)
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
            _script(acc, _requote(args[i + 1 :]), "ps", depth + 1, cwd)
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


__all__ = ["HANDLERS", "decode_encoded_command"]
