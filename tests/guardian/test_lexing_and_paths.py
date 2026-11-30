"""Tokenizer, path normalisation and URL/label pattern tests."""

from __future__ import annotations

import pytest

from kairo.assistant.contracts import RiskLevel
from kairo.guardian.shell_handlers import decode_encoded_command
from kairo.guardian.shell_parse import command_name, parse
from kairo.guardian.shell_risk import MAX_COMMAND_CHARS, analyze_shell
from kairo.guardian.ui_risk import label_texts, risky_hotkey, risky_label, url_risk
from kairo.guardian.winpaths import PathContext, classify, expand_vars, normalize

CTX = PathContext.build(fake=True)


def names(src: str, mode: str = "ps") -> list[str]:
    return [c.name for c in parse(src, mode).commands if c.name]


# -- lexer -------------------------------------------------------------------


def test_separators_pipes_and_operators() -> None:
    script = parse("a 1; b | c && d || e & f\ng")
    assert [c.name for c in script.commands] == ["a", "b", "c", "d", "e", "f", "g"]
    by_name = {c.name: c for c in script.commands}
    assert (
        by_name["c"].pipe_index == 1
        and by_name["c"].statement == by_name["b"].statement
    )
    assert by_name["d"].statement != by_name["c"].statement


def test_quotes_escapes_and_backticks() -> None:
    cmd = parse('Write-Output \'it\'\'s\' "say ""hi""" R`e`m`o`v`e').commands[0]
    assert cmd.args == ["it's", 'say "hi"', "Remove"]
    assert cmd.words[1].quoted and not cmd.words[3].quoted
    assert names("R`e`m`o`v`e-Item x") == ["remove-item"]


def test_nested_subexpressions_scriptblocks_and_strings() -> None:
    assert set(names('Write-Output "a $(Get-Date) b"')) == {"get-date", "write-output"}
    assert set(names("@(Get-Item a) | % { Remove-Item $_ }")) == {
        "get-item",
        "%",
        "remove-item",
    }
    assert "stop-process" in names("$h = @{ k = (Stop-Process x) }")


def test_comments_and_stop_parsing() -> None:
    assert names("Get-Date # Remove-Item x") == ["get-date"]
    assert names("Get-Date <# Remove-Item x #>; ls") == ["get-date", "ls"]
    cmds = parse("cmd /c --% del /s x | sort").commands
    assert [(c.name, c.args) for c in cmds] == [
        ("cmd", ["/c", "del", "/s", "x"]),
        ("sort", []),
    ]


def test_broken_input_is_flagged() -> None:
    for src in ("echo 'open", 'echo "open', "Get-Date <# open", "${env:x", "@'\nx"):
        assert parse(src).broken, src


def test_call_operator_and_dynamic_names() -> None:
    cmd = parse("& 'C:\\Windows\\System32\\cmd.exe' /c dir").commands[0]
    assert cmd.invoked and cmd.name == "cmd"
    assert parse("& $x").commands[0].name == "<dynamic>"
    assert parse("$x").commands[0].name == ""


def test_assignment_and_env_writes() -> None:
    cmd = parse("$x = Get-Item a").commands[0]
    assert cmd.name == "get-item" and not cmd.assigns_env
    env = parse("$env:Path='x'").commands[0]
    assert env.assigns_env


def test_redirections() -> None:
    cmd = parse("echo hi > out.txt 2>&1 >> log.txt 2> $null").commands[0]
    assert cmd.redirects == ["out.txt", "log.txt", "$null"]
    assert cmd.args == ["hi"]


def test_cmd_mode_carets_and_here_strings() -> None:
    assert names("r^d /s /q C:\\", "cmd") == ["rd"]
    assert parse("echo 'a b'", "cmd").commands[0].args == ["'a", "b'"]
    here = parse('Write-Output @"\nline $(Remove-Item x)\n"@\nGet-Date')
    assert {"remove-item", "write-output", "get-date"} <= {
        c.name for c in here.commands
    }


def test_methods_and_statics() -> None:
    cmd = parse("(Get-Item a).Delete(); [IO.File]::WriteAllText('a', 'b')").commands
    methods = [m for c in cmd for m in c.methods]
    statics = [s for c in cmd for s in c.statics]
    assert "delete" in methods
    assert ("io.file", "writealltext") in statics
    assert parse("Write-Output 'a.Delete()'").commands[0].methods == []


def test_command_name_normalisation() -> None:
    assert command_name("C:\\Windows\\System32\\CMD.EXE") == "cmd"
    assert command_name("r^d") == "rd"
    assert command_name("@echo") == "echo"
    assert command_name("tool.ps1") == "tool.ps1"


def test_depth_limit_is_flagged() -> None:
    deep = "(" * 60 + "Get-Date" + ")" * 60
    assert parse(deep).too_deep
    assert analyze_shell(deep, ctx=CTX).level == RiskLevel.L3


def test_long_and_empty_commands() -> None:
    assert analyze_shell("x" * (MAX_COMMAND_CHARS + 1), ctx=CTX).level == RiskLevel.L3
    empty = analyze_shell("   ", ctx=CTX)
    assert empty.level == RiskLevel.L2 and not empty.read_only


def test_decode_encoded_command() -> None:
    import base64

    blob = base64.b64encode("Get-Date".encode("utf-16-le")).decode()
    assert decode_encoded_command(blob) == "Get-Date"
    assert decode_encoded_command(base64.b64encode(b"dir").decode()) == "dir"
    assert decode_encoded_command("!!!") is None
    assert decode_encoded_command("") is None
    bad = analyze_shell("powershell -enc !!!notbase64", ctx=CTX)
    assert "cannot be decoded" in " ".join(bad.reasons)


def test_verdict_collects_paths_and_segments() -> None:
    v = analyze_shell("Remove-Item C:\\Users\\owner\\x -Recurse; Get-Date", ctx=CTX)
    assert [p.text for p in v.paths] == ["c:\\users\\owner\\x"]
    assert v.segments == ["Remove-Item C:\\Users\\owner\\x -Recurse", "Get-Date"]


# -- paths ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "text", "flag"),
    [
        ("C:\\Windows\\System32", "c:\\windows\\system32", "system"),
        ("c:/WINDOWS/../windows//system32/", "c:\\windows\\system32", "system"),
        ("\\\\?\\C:\\Windows", "c:\\windows", "system"),
        ("\\\\?\\UNC\\localhost\\c$\\Windows", "c:\\windows", "system"),
        ("\\\\127.0.0.1\\admin$\\System32", "c:\\windows\\system32", "system"),
        ("C:\\PROGRA~2\\x", "c:\\progra~2\\x", "system"),
        ("C:\\Windows. \\System32  ", "c:\\windows\\system32", "system"),
        ("C:\\Windows\\a.exe::$DATA", "c:\\windows\\a.exe", "system"),
        ("%SystemRoot%\\x", "c:\\windows\\x", "system"),
        ("$env:windir", "c:\\windows", "system"),
        ("${env:ProgramFiles(x86)}", "c:\\program files (x86)", "system"),
        ("$PSHOME", "c:\\windows\\system32\\windowspowershell\\v1.0", "system"),
        ("shell:startup", None, "startup"),
        ("/mnt/c/Windows", "c:\\windows", "system"),
        ("file:///C:/Windows/x", "c:\\windows\\x", "system"),
        ("\\Windows\\System32", "?:\\windows\\system32", "system"),
        ("C:\\", "c:\\", "root"),
        ("C:", "c:\\", "root"),
        ("D:\\*", "d:\\*", "root_wildcard"),
        ("C:\\Users", "c:\\users", "users_root"),
        ("~", "c:\\users\\owner", "profile_root"),
        ("C:\\Users\\bob\\*", "c:\\users\\bob\\*", "profile_root"),
        ("~\\Documents", "c:\\users\\owner\\documents", "library_root"),
        ("C:\\Users\\owner\\NTUSER.DAT", "c:\\users\\owner\\ntuser.dat", "system"),
        ("C:\\Users\\Default\\x", "c:\\users\\default\\x", "system"),
        ("%APPDATA%\\Microsoft\\Credentials\\x", None, "credential"),
        ("C:\\Users\\a\\.ssh\\id_ed25519", None, "credential"),
        ("C:\\Users\\a\\proj\\.env", None, "sensitive"),
        ("\\\\.\\PhysicalDrive0", None, "device"),
        ("\\\\?\\GLOBALROOT\\Device\\HarddiskVolumeShadowCopy1", None, "device"),
        ("\\\\evil\\share\\x", "\\\\evil\\share\\x", "remote"),
        ("..\\..\\Windows\\System32", "..\\..\\windows\\system32", "system"),
        ("build", "build", "relative"),
        ("$foo\\bar", None, "unresolved"),
    ],
)
def test_normalize_and_classify(raw: str, text: str | None, flag: str) -> None:
    path = normalize(raw, CTX)
    if text is not None:
        assert path.text == text
    assert flag in classify(path, CTX)


def test_benign_paths_have_no_danger_flags() -> None:
    for raw in ("C:\\Users\\owner\\Downloads\\a.txt", "D:\\Projects\\windows\\x"):
        flags = classify(normalize(raw, CTX), CTX)
        assert not flags & {"system", "root", "profile_root", "credential"}, raw


def test_within_and_cwd_join() -> None:
    downloads = normalize("~/Downloads", CTX)
    assert normalize("C:\\USERS\\OWNER\\downloads\\x\\y.txt", CTX).within(downloads)
    assert not normalize("C:\\Users\\owner\\Downloads2\\x", CTX).within(downloads)
    assert not normalize("C:\\Users\\owner\\Downloads\\..\\x", CTX).within(downloads)
    assert not normalize("relative", CTX).within(downloads)
    cwd = normalize("C:\\Users\\owner\\proj", CTX)
    assert normalize("..\\x", CTX, cwd).text == "c:\\users\\owner\\x"


def test_expand_vars_unknown_and_home() -> None:
    assert expand_vars("%NOPE%\\x", CTX) == ("%NOPE%\\x", True)
    assert expand_vars("~/a", CTX)[0] == "C:\\Users\\owner/a"
    assert expand_vars("$HOME\\a", CTX)[0] == "C:\\Users\\owner\\a"


def test_context_build_custom_home() -> None:
    ctx = PathContext.build(home="D:\\Users\\me", fake=True)
    assert ctx.env["appdata"] == "D:\\Users\\me\\AppData\\Roaming"
    assert ctx.env["homedrive"] == "D:"
    assert "profile_root" in classify(normalize("~", ctx), ctx)


# -- UI and URLs -----------------------------------------------------------------


def test_label_texts_collects_nested_labels_only() -> None:
    args = {
        "element": {"name": "Send", "rect": [1, 2]},
        "x": 5,
        "items": [{"label": "Pay"}],
    }
    assert label_texts(args) == ["Send", "Pay"]
    assert risky_label(["Bold", "Italic"]) == ""
    assert risky_label(["post_comment"]) == "post_comment"


def test_hotkeys() -> None:
    assert risky_hotkey("Shift + Delete")
    assert risky_hotkey("control+enter")
    assert risky_hotkey("ctrl+s") == ""


@pytest.mark.parametrize(
    ("url", "level"),
    [
        ("microsoft-edge:https://example.com", RiskLevel.L1),
        ("microsoft-edge:javascript:alert(1)", RiskLevel.L3),
        ("mailto:a@example.com", RiskLevel.L1),
        ("ms-appinstaller:?source=https://x/a.msix", RiskLevel.L3),
        ("http://[broken", RiskLevel.L2),
        ("C:\\x\\a.txt", RiskLevel.L2),
        ("file:///C:/Users/owner/run.bat", RiskLevel.L3),
        ("unknownscheme:foo", RiskLevel.L2),
        ("https://example.com/download.MSI?x=1", RiskLevel.L2),
    ],
)
def test_url_risk(url: str, level: RiskLevel) -> None:
    assert url_risk(url)[0] == level
