"""MCP servers installed by Kairo from third-party repos never inherit secrets."""

from __future__ import annotations

from kairo.mcp import transport as tr


def test_scrubbed_environ_drops_secret_looking_names(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    for name in (
        "OPENAI_API_KEY",
        "GITHUB_TOKEN",
        "AWS_SECRET_ACCESS_KEY",
        "DB_PASSWORD",
        "MY_AUTH_HEADER",
        "session_cookie",
    ):
        monkeypatch.setenv(name, "s3cret")
    monkeypatch.setenv("PATH_EXTRA_FOR_TEST", "keep-me")
    env = tr.scrubbed_environ({"SERVER_OPTION": "on"})
    assert not {
        "OPENAI_API_KEY",
        "GITHUB_TOKEN",
        "AWS_SECRET_ACCESS_KEY",
        "DB_PASSWORD",
        "MY_AUTH_HEADER",
        "session_cookie",
    } & set(env)
    assert env["PATH_EXTRA_FOR_TEST"] == "keep-me"
    assert env["SERVER_OPTION"] == "on"  # the server's own configured env is kept
    assert "s3cret" not in env.values()


def test_loader_scrubs_env_only_for_kairo_extensions(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from kairo.mcp import loader

    seen: list[dict] = []

    class Capture:
        def __init__(self, command, **kw):  # type: ignore[no-untyped-def]
            seen.append({"command": command, **kw})
            raise RuntimeError("stop after capturing")

    monkeypatch.setattr(tr, "StdioTransport", Capture)
    monkeypatch.setenv("OPENAI_API_KEY", "s3cret")
    servers = [
        {"name": "mine", "command": "my-server"},
        {
            "name": "ext",
            "command": "ext-server",
            "kairo_extension": "hello",
            "env": {"MODE": "x"},
            "cwd": "/tmp/ext",
        },
    ]
    from types import SimpleNamespace

    loader.load_mcp_tools_from_config(SimpleNamespace(enabled=True, servers=servers))
    by_cmd = {s["command"][0]: s for s in seen}
    assert "env" not in by_cmd["my-server"]  # user-configured: unchanged behaviour
    ext = by_cmd["ext-server"]
    assert ext["cwd"] == "/tmp/ext" and ext["env"]["MODE"] == "x"
    assert "OPENAI_API_KEY" not in ext["env"]
