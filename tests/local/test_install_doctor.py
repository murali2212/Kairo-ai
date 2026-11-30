"""Installer plans, execution with fakes, Ollama client and doctor against a
fake Ollama server (respx). Real installs are marked needs_gpu."""

from __future__ import annotations

import json

import httpx
import pytest
import respx

from kairo.local import __main__ as cli
from kairo.local.catalog import recommend
from kairo.local.doctor import doctor
from kairo.local.hardware import GPU, HardwareReport
from kairo.local.installer import ensure_running, execute_plan, plan_install
from kairo.local.ollama import OllamaClient, OllamaError, default_host
from kairo.models.clock import VirtualClock

HOST = "http://ollama.test:11434"


def _hw(vram_mb: int | None) -> HardwareReport:
    gpus = [] if vram_mb is None else [GPU("nvidia", "RTX", vram_mb)]
    return HardwareReport(
        "win32", "AMD64", "cpu", 8, 16, 32768, 16000, 500_000, "C:\\", gpus
    )


REC_T1 = recommend(_hw(8188))


def _which(present: set[str]):  # noqa: ANN202
    return lambda name: f"/bin/{name}" if name in present else None


def test_plan_windows_winget_and_installer_and_present() -> None:
    plan = plan_install(REC_T1, platform="win32", which=_which({"winget"}))
    first = plan.steps[0]
    assert first.command[:4] == ["winget", "install", "--id", "Ollama.Ollama"]
    assert [s.kind for s in plan.steps] == [
        "run",
        "start",
        "pull",
        "pull",
        "pull",
        "pull",
        "configure",
        "check",
    ]
    assert plan.chains["smart"] == ["ollama:qwen3:14b"]
    no_winget = plan_install(REC_T1, platform="win32", which=_which(set()))
    assert no_winget.steps[0].url.endswith("OllamaSetup.exe")
    have = plan_install(REC_T1, platform="win32", have_ollama=True)
    assert have.steps[0].id == "start-ollama"


def test_plan_linux_mac_and_llamacpp() -> None:
    linux = plan_install(REC_T1, platform="linux", which=_which(set()))
    assert (
        "ollama.com/install.sh" in linux.steps[0].command[-1] and linux.steps[0].admin
    )
    mac = plan_install(REC_T1, platform="darwin", which=_which(set()))
    assert mac.steps[0].url.endswith(".dmg")
    lc = plan_install(REC_T1, platform="win32", runtime="llamacpp", which=_which(set()))
    assert lc.steps[0].command[3] == "ggml.llamacpp"
    serve = lc.steps[-1].command
    assert serve[:3] == ["llama-server", "-hf", "Qwen/Qwen3-8B-GGUF:Q4_K_M"]
    assert lc.chains == {"fast": ["llamacpp:Qwen/Qwen3-8B-GGUF"]}
    assert (
        plan_install(REC_T1, platform="darwin", runtime="llamacpp", which=_which(set()))
        .steps[0]
        .command[0]
        == "brew"
    )
    t2 = recommend(_hw(16376))  # fast model has no GGUF mapping
    lc2 = plan_install(t2, platform="linux", runtime="llamacpp", which=_which(set()))
    assert lc2.steps[0].kind == "download" and "GGUF" in lc2.notes[-1]
    low_disk = recommend(HardwareReport("linux", "x", "c", 1, 1, 8000, 1, 100, "/", []))
    assert "free some disk" in plan_install(low_disk, have_ollama=True).notes[-1]


class FakeRunner:
    def __init__(self, rc: int = 0) -> None:
        self.ran: list[list[str]] = []
        self.spawned: list[list[str]] = []
        self.rc = rc

    async def run(self, cmd: list[str]) -> tuple[int, str]:
        self.ran.append(cmd)
        return self.rc, "done\n"

    def spawn(self, cmd: list[str]) -> None:
        self.spawned.append(cmd)


def _pull_body(model: str, fail: bool = False) -> str:
    lines = [
        {"status": "pulling manifest"},
        {
            "status": f"pulling {model}",
            "digest": "sha256:ab",
            "total": 100,
            "completed": 40,
        },
        {
            "status": f"pulling {model}",
            "digest": "sha256:ab",
            "total": 100,
            "completed": 100,
        },
    ]
    lines.append({"error": "disk full"} if fail else {"status": "success"})
    return "\n".join(json.dumps(x) for x in lines) + "\n"


@pytest.mark.asyncio
@respx.mock
async def test_execute_plan_pulls_with_progress() -> None:
    respx.get(f"{HOST}/api/version").mock(
        return_value=httpx.Response(200, json={"version": "0.12.0"})
    )
    respx.post(f"{HOST}/api/pull").mock(
        side_effect=lambda req: httpx.Response(
            200, text=_pull_body(json.loads(req.content)["model"])
        )
    )
    client = OllamaClient(HOST)
    runner = FakeRunner()
    progress: list[tuple[str, float | None]] = []
    plan = plan_install(REC_T1, platform="win32", which=_which({"winget"}))
    results = await execute_plan(
        plan,
        runner=runner,
        client=client,
        on_progress=lambda m, p: progress.append((m, p.percent)),
    )
    assert all(r.ok for r in results) and len(results) == len(plan.steps)
    assert runner.ran[0][0] == "winget"
    assert ("qwen3:8b", 40.0) in progress and ("qwen3:8b", None) in progress
    await client.aclose()


@pytest.mark.asyncio
@respx.mock
async def test_execute_plan_stops_on_failures() -> None:
    respx.get(f"{HOST}/api/version").mock(return_value=httpx.Response(200, json={}))
    respx.post(f"{HOST}/api/pull").mock(
        return_value=httpx.Response(200, text=_pull_body("qwen3:8b", fail=True))
    )
    client = OllamaClient(HOST)
    plan = plan_install(REC_T1, platform="win32", have_ollama=True)
    res = await execute_plan(plan, runner=FakeRunner(), client=client)
    assert (
        res[-1].id == "pull-qwen3:8b"
        and not res[-1].ok
        and "disk full" in res[-1].detail
    )
    bad = await execute_plan(
        plan_install(REC_T1, platform="linux", which=_which(set())),
        runner=FakeRunner(rc=1),
        client=client,
    )
    assert len(bad) == 1 and not bad[0].ok
    dl = await execute_plan(
        plan_install(REC_T1, platform="win32", which=_which(set())),
        runner=FakeRunner(),
        client=client,
    )
    assert not dl[0].ok and "OllamaSetup.exe" in dl[0].detail
    await client.aclose()


@pytest.mark.asyncio
@respx.mock
async def test_ensure_running_spawns_and_polls_on_virtual_clock() -> None:
    calls = {"n": 0}

    def version(req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] < 4:
            raise httpx.ConnectError("refused")
        return httpx.Response(200, json={"version": "0.12"})

    respx.get(f"{HOST}/api/version").mock(side_effect=version)
    client = OllamaClient(HOST)
    runner, clock = FakeRunner(), VirtualClock()
    assert await ensure_running(client, runner=runner, clock=clock)
    assert runner.spawned == [["ollama", "serve"]] and clock.now() == pytest.approx(1.5)
    calls["n"] = -100
    assert not await ensure_running(client, runner=None)
    assert not await ensure_running(client, runner=runner, clock=clock, timeout=2)
    await client.aclose()


def _fake_ollama(*, tags, ps_vram=1.0, eval_ns=1_000_000_000, prompt_ns=200_000_000):  # noqa: ANN001, ANN202
    respx.get(f"{HOST}/api/version").mock(
        return_value=httpx.Response(200, json={"version": "0.12.3"})
    )
    respx.get(f"{HOST}/api/tags").mock(
        return_value=httpx.Response(
            200, json={"models": [{"name": t, "size": 1} for t in tags]}
        )
    )
    respx.post(f"{HOST}/api/generate").mock(
        return_value=httpx.Response(
            200,
            json={
                "response": "Hello!",
                "eval_count": 40,
                "eval_duration": eval_ns,
                "prompt_eval_duration": prompt_ns,
                "load_duration": 3_000_000_000,
            },
        )
    )
    respx.get(f"{HOST}/api/ps").mock(
        return_value=httpx.Response(
            200,
            json={
                "models": [
                    {
                        "name": "qwen3:8b",
                        "size": 6_000_000_000,
                        "size_vram": int(6_000_000_000 * ps_vram),
                    }
                ]
            },
        )
    )


@pytest.mark.asyncio
@respx.mock
async def test_doctor_all_green() -> None:
    _fake_ollama(tags=REC_T1.tags())
    client = OllamaClient(HOST)
    report = await doctor(client, recommendation=REC_T1)
    by = {c.id: c for c in report.checks}
    assert report.ok, report.to_dict()
    assert by["benchmark"].detail["tokens_per_sec"] == 40.0
    assert by["benchmark"].detail["ttft_ms"] == 200.0
    assert by["gpu"].detail["on_gpu"] == 1.0 and by["voice"].status == "skip"
    await client.aclose()


@pytest.mark.asyncio
@respx.mock
async def test_doctor_problems_have_fixes() -> None:
    _fake_ollama(
        tags=["qwen3:8b"], ps_vram=0.0, eval_ns=8_000_000_000, prompt_ns=900_000_000
    )
    client = OllamaClient(HOST)
    report = await doctor(client, recommendation=REC_T1)
    by = {c.id: c for c in report.checks}
    assert not report.ok
    assert by["models"].status == "warn" and "ollama pull qwen3:14b" in by["models"].fix
    assert by["benchmark"].status == "fail" and by["benchmark"].fix
    assert by["gpu"].status == "fail" and "driver" in by["gpu"].fix
    await client.aclose()


@pytest.mark.asyncio
@respx.mock
async def test_doctor_partial_offload_cpu_tier_and_no_models() -> None:
    _fake_ollama(tags=["qwen3:8b"], ps_vram=0.5)
    client = OllamaClient(HOST)
    by = {c.id: c for c in (await doctor(client, recommendation=REC_T1)).checks}
    assert by["gpu"].status == "warn" and "50%" in by["gpu"].summary
    cpu = await doctor(
        client, recommendation=recommend(_hw(None)), bench_model="qwen3:8b"
    )
    assert {c.id: c.status for c in cpu.checks}["gpu"] == "ok"
    respx.get(f"{HOST}/api/tags").mock(
        return_value=httpx.Response(200, json={"models": []})
    )
    empty = {c.id: c for c in (await doctor(client, recommendation=REC_T1)).checks}
    assert empty["models"].status == "fail" and empty["benchmark"].status == "skip"
    await client.aclose()


@pytest.mark.asyncio
@respx.mock
async def test_doctor_server_down_and_benchmark_error() -> None:
    respx.get(f"{HOST}/api/version").mock(side_effect=httpx.ConnectError("refused"))
    client = OllamaClient(HOST)
    report = await doctor(client)
    assert [c.status for c in report.checks] == ["fail", "skip", "skip", "skip"]
    assert "ollama serve" in report.checks[0].fix
    respx.get(f"{HOST}/api/version").mock(return_value=httpx.Response(200, json={}))
    respx.get(f"{HOST}/api/tags").mock(
        return_value=httpx.Response(200, json={"models": [{"name": "llama3.1:8b"}]})
    )
    respx.post(f"{HOST}/api/generate").mock(
        return_value=httpx.Response(500, text="oom")
    )
    by = {c.id: c for c in (await doctor(client)).checks}
    assert by["benchmark"].status == "fail" and "HTTP 500" in by["benchmark"].summary
    await client.aclose()


@pytest.mark.asyncio
@respx.mock
async def test_ollama_client_errors(monkeypatch) -> None:  # noqa: ANN001
    respx.post(f"{HOST}/api/pull").mock(return_value=httpx.Response(404, text="nf"))
    client = OllamaClient(HOST)
    with pytest.raises(OllamaError, match="HTTP 404"):
        async for _ in client.pull("nope"):
            pass
    monkeypatch.setenv("OLLAMA_HOST", "0.0.0.0:1234")
    assert default_host() == "http://0.0.0.0:1234"
    monkeypatch.delenv("OLLAMA_HOST")
    assert default_host() == "http://localhost:11434"
    await client.aclose()


def test_cli_json_output(capsys, monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(cli, "scan", lambda: _hw(24564))
    assert cli.main(["recommend"]) == 0
    assert json.loads(capsys.readouterr().out)["tier"] == "T3"
    assert cli.main(["plan", "--runtime", "llamacpp", "--tier", "T1"]) == 0
    assert json.loads(capsys.readouterr().out)["runtime"] == "llamacpp"
    assert cli.main(["scan"]) == 0
    assert json.loads(capsys.readouterr().out)["best_gpu"]["vram_mb"] == 24564


@respx.mock
def test_cli_doctor_exit_code(capsys, monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(cli, "scan", lambda: _hw(8188))
    respx.get(f"{HOST}/api/version").mock(side_effect=httpx.ConnectError("x"))
    assert cli.main(["doctor", "--host", HOST]) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False


@pytest.mark.needs_gpu
@pytest.mark.live
@pytest.mark.asyncio
async def test_live_doctor_on_real_ollama() -> None:
    """Owner's GPU laptop: a real Ollama with the recommended models."""
    from kairo.local import scan

    rec = recommend(scan())
    client = OllamaClient()
    report = await doctor(client, recommendation=rec)
    await client.aclose()
    assert report.ok, report.to_dict()
