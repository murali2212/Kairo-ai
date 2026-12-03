"""Red team: secrets must not reach MCP servers installed from third-party repos.

The platform loader starts ``kairo_extension`` servers with
``scrubbed_environ``, a deny-list. Names such as ``GH_PAT``, ``SENTRY_DSN``,
``SLACK_WEBHOOK_URL`` and URLs with embedded passwords slipped through it.
(The assistant's own extension runner uses an allow-list and is unaffected.)
"""

from __future__ import annotations

import pytest

from kairo.mcp.transport import scrubbed_environ

LEAKY = {
    "GH_PAT": "ghp_abcdefghijklmnop",
    "AZURE_DEVOPS_EXT_PAT": "abcdefghijklmnop",
    "SENTRY_DSN": "https://abc@o1.ingest.sentry.io/1",
    "SLACK_WEBHOOK_URL": "https://hooks.slack.com/services/T/B/x",
    "DATABASE_URL": "postgres://owner:hunter2@db.internal/prod",
    "REDIS_URL": "rediss://default:hunter2@cache:6380",
    "AZURE_STORAGE_CONNECTION_STRING": "DefaultEndpointsProtocol=https;AccountKey=x",
    "PGPASSWORD": "hunter2",
    "OPENAI_API_KEY": "sk-test",
}
SAFE = {
    "PATH": "/usr/bin",
    "HOME": "/home/owner",
    "LANG": "en_US.UTF-8",
    "NODE_ENV": "production",
    "PATHEXT": ".COM;.EXE",
    "PYTHONPATH": "/opt/x",
    "REPO_URL": "https://github.com/a/b",
    "COMPUTERNAME": "PC",
}


@pytest.fixture
def env(monkeypatch):  # type: ignore[no-untyped-def]
    for k, v in {**LEAKY, **SAFE}.items():
        monkeypatch.setenv(k, v)


@pytest.mark.parametrize("name", sorted(LEAKY))
def test_secret_looking_variables_are_not_inherited(env, name: str) -> None:  # type: ignore[no-untyped-def]
    assert name not in scrubbed_environ()


@pytest.mark.parametrize("name", sorted(SAFE))
def test_ordinary_variables_are_kept(env, name: str) -> None:  # type: ignore[no-untyped-def]
    assert scrubbed_environ()[name] == SAFE[name]


def test_the_servers_own_configured_env_is_added_back(env) -> None:  # type: ignore[no-untyped-def]
    out = scrubbed_environ({"MY_SERVER_TOKEN": "configured-by-owner"})
    assert out["MY_SERVER_TOKEN"] == "configured-by-owner"
