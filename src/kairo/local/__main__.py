"""``python -m kairo.local scan|recommend|plan|doctor`` (prints JSON)."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any, Sequence

from kairo.local.catalog import recommend
from kairo.local.doctor import doctor
from kairo.local.hardware import scan
from kairo.local.installer import plan_install
from kairo.local.ollama import OllamaClient


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m kairo.local")
    p.add_argument("command", choices=["scan", "recommend", "plan", "doctor"])
    p.add_argument("--tier", choices=["T0", "T1", "T2", "T3"], default=None)
    p.add_argument("--runtime", choices=["ollama", "llamacpp"], default="ollama")
    p.add_argument("--host", default=None, help="Ollama URL (default OLLAMA_HOST)")
    p.add_argument("--model", default=None, help="model to benchmark in doctor")
    return p


async def _doctor(args: argparse.Namespace) -> dict[str, Any]:
    rec = recommend(scan(), args.tier)
    client = OllamaClient(args.host)
    try:
        report = await doctor(client, recommendation=rec, bench_model=args.model)
    finally:
        await client.aclose()
    return report.to_dict()


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    out: dict[str, Any]
    if args.command == "scan":
        out = scan().to_dict()
    elif args.command == "recommend":
        out = recommend(scan(), args.tier).to_dict()
    elif args.command == "plan":
        out = plan_install(recommend(scan(), args.tier), runtime=args.runtime).to_dict()
    else:
        out = asyncio.run(_doctor(args))
    json.dump(out, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
    return 0 if out.get("ok", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
