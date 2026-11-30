"""``kairo doctor`` for local models: a structured report with clear fixes.

Checks: server reachable, recommended models present, a tokens/sec and
time-to-first-token mini-benchmark against targets derived from spec 2
(first spoken audio < 700 ms p50 on the local GPU profile leaves ~350 ms for
the LLM's first token), and whether the loaded model actually sits in VRAM
(``/api/ps`` ``size_vram`` vs ``size``).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from kairo.local.catalog import Recommendation
from kairo.local.ollama import OllamaClient, OllamaError

Status = Literal["ok", "warn", "fail", "skip"]

TARGETS = {
    "ttft_ms_ok": 350.0,
    "ttft_ms_warn": 700.0,
    "tps_gpu_ok": 20.0,
    "tps_gpu_warn": 10.0,
    "tps_cpu_ok": 8.0,
    "tps_cpu_warn": 4.0,
}
BENCH_PROMPT = "In one short sentence, say hello."


@dataclass(slots=True)
class Check:
    id: str
    status: Status
    summary: str
    fix: str = ""
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class DoctorReport:
    checks: list[Check]

    @property
    def ok(self) -> bool:
        return all(c.status in ("ok", "skip") for c in self.checks)

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "checks": [asdict(c) for c in self.checks]}


def _grade(value: float, ok: float, warn: float, higher_is_better: bool) -> Status:
    if higher_is_better:
        return "ok" if value >= ok else "warn" if value >= warn else "fail"
    return "ok" if value <= ok else "warn" if value <= warn else "fail"


async def doctor(
    client: OllamaClient,
    *,
    recommendation: Recommendation | None = None,
    bench_model: str | None = None,
    targets: dict[str, float] = TARGETS,
) -> DoctorReport:
    checks: list[Check] = []
    try:
        version = await client.version()
        checks.append(Check("server", "ok", f"Ollama {version} at {client.base_url}"))
    except OllamaError as exc:
        checks.append(
            Check(
                "server",
                "fail",
                str(exc),
                fix="Start Ollama: open the Ollama app, or run `ollama serve`. Not "
                "installed? Run `python -m kairo.local plan`.",
            )
        )
        for cid in ("models", "benchmark", "gpu"):
            checks.append(Check(cid, "skip", "server not reachable"))
        return DoctorReport(checks)

    installed = await client.installed()
    wanted = recommendation.tags() if recommendation else []
    missing = [
        t for t in wanted if t not in installed and f"{t}:latest" not in installed
    ]
    if not installed:
        first = wanted[0] if wanted else "qwen3:8b"
        checks.append(
            Check(
                "models",
                "fail",
                "no models installed",
                fix=f"Run `ollama pull {first}`.",
            )
        )
    elif missing:
        checks.append(
            Check(
                "models",
                "warn",
                f"missing recommended models: {', '.join(missing)}",
                fix=" && ".join(f"ollama pull {m}" for m in missing),
                detail={"installed": installed},
            )
        )
    else:
        checks.append(
            Check(
                "models",
                "ok",
                f"{len(installed)} models installed",
                detail={"installed": installed},
            )
        )

    model = bench_model or _bench_target(recommendation, installed)
    if model is None:
        checks.append(Check("benchmark", "skip", "no chat model to benchmark"))
        checks.append(Check("gpu", "skip", "no model loaded"))
        return DoctorReport(checks)
    gpu_tier = bool(recommendation and recommendation.tier != "T0")
    try:
        await client.generate(model, "hi", num_predict=1)  # load (cold start)
        res = await client.generate(model, BENCH_PROMPT, num_predict=64)
    except OllamaError as exc:
        checks.append(
            Check(
                "benchmark",
                "fail",
                f"{model}: {exc}",
                fix=f"Check `ollama run {model}` works.",
            )
        )
        checks.append(Check("gpu", "skip", "benchmark failed"))
        return DoctorReport(checks)
    checks.append(_bench_check(model, res, gpu_tier, targets))
    checks.append(await _gpu_check(client, model, gpu_tier))
    checks.append(
        Check("voice", "skip", "voice models are checked by the voice doctor")
    )
    return DoctorReport(checks)


def _bench_target(rec: Recommendation | None, installed: list[str]) -> str | None:
    if rec and rec.roles.get("fast"):
        tag = rec.roles["fast"].tag  # type: ignore[union-attr]
        if tag in installed:
            return tag
    chat = [m for m in installed if "embed" not in m and "vl" not in m]
    return chat[0] if chat else None


def _bench_check(
    model: str, res: dict[str, Any], gpu: bool, targets: dict[str, float]
) -> Check:
    eval_count = int(res.get("eval_count") or 0)
    eval_ns = int(res.get("eval_duration") or 0)
    tps = eval_count / (eval_ns / 1e9) if eval_ns else 0.0
    ttft_ms = int(res.get("prompt_eval_duration") or 0) / 1e6
    kind = "gpu" if gpu else "cpu"
    s_tps = _grade(tps, targets[f"tps_{kind}_ok"], targets[f"tps_{kind}_warn"], True)
    s_ttft = _grade(ttft_ms, targets["ttft_ms_ok"], targets["ttft_ms_warn"], False)
    order = {"ok": 0, "warn": 1, "fail": 2}
    status: Status = max(s_tps, s_ttft, key=lambda s: order[s])  # type: ignore[assignment]
    fix = ""
    if status != "ok":
        fix = (
            "Use a smaller or more quantized model for the fast role "
            "(`python -m kairo.local recommend`), close GPU-heavy apps, and make "
            "sure the model runs on the GPU (see the gpu check)."
        )
    return Check(
        "benchmark",
        status,
        f"{model}: {tps:.1f} tokens/s, first token {ttft_ms:.0f} ms (warm)",
        fix=fix,
        detail={
            "tokens_per_sec": round(tps, 2),
            "ttft_ms": round(ttft_ms, 1),
            "load_ms": round(int(res.get("load_duration") or 0) / 1e6, 1),
            "targets": {
                k: v
                for k, v in targets.items()
                if k.startswith(("ttft", f"tps_{kind}"))
            },
        },
    )


async def _gpu_check(client: OllamaClient, model: str, gpu: bool) -> Check:
    try:
        loaded = await client.ps()
    except OllamaError as exc:
        return Check("gpu", "skip", f"could not read /api/ps: {exc}")
    entry = next(
        (m for m in loaded if m.get("name") == model or m.get("model") == model), None
    )
    if entry is None:
        return Check(
            "gpu", "warn", f"{model} is not loaded", fix=f"Run `ollama run {model}`."
        )
    size = int(entry.get("size") or 0)
    vram = int(entry.get("size_vram") or 0)
    frac = vram / size if size else 0.0
    detail = {"size": size, "size_vram": vram, "on_gpu": round(frac, 3)}
    if not gpu:
        return Check(
            "gpu", "ok", "CPU tier: running on the CPU by design", detail=detail
        )
    if frac >= 0.99:
        return Check("gpu", "ok", f"{model} runs fully on the GPU", detail=detail)
    if frac > 0:
        return Check(
            "gpu",
            "warn",
            f"only {frac:.0%} of {model} is in VRAM",
            fix="The model does not fit in VRAM; pick a smaller tier model "
            "or close other GPU apps.",
            detail=detail,
        )
    return Check(
        "gpu",
        "fail",
        f"{model} runs on the CPU although a GPU was found",
        fix="Update the GPU driver (NVIDIA: 531+ for CUDA 12), restart "
        "Ollama, and check `ollama ps` shows GPU.",
        detail=detail,
    )


__all__ = ["BENCH_PROMPT", "Check", "DoctorReport", "TARGETS", "doctor"]
