#!/usr/bin/env python3
"""Run Kairo's test suite and produce a machine-readable + HTML test report.

Usage:
    python scripts/kairo_report.py [--out reports/latest] [--workers 4] [--no-run]

Produces in --out:
    junit.xml        raw pytest results
    coverage.json    coverage.py JSON for the Kairo assistant packages
    pending.txt      tests that need the owner's hardware (windows_only/needs_gpu/needs_mic)
    summary.json     aggregated numbers per subsystem (the report's single source of truth)
    index.html       human-readable report

Every number in index.html is derived from summary.json, which is derived from
junit.xml / coverage.json / pending.txt in the same folder.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import html
import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Kairo assistant subsystems (new layer) -> source package and test dir.
SUBSYSTEMS: dict[str, tuple[str, str]] = {
    "assistant": ("src/kairo/assistant", "tests/assistant"),
    "voice": ("src/kairo/voice", "tests/voice"),
    "reflex": ("src/kairo/reflex", "tests/reflex"),
    "router": ("src/kairo/router", "tests/router"),
    "hands": ("src/kairo/hands", "tests/hands"),
    "guardian": ("src/kairo/guardian", "tests/guardian"),
    "models": ("src/kairo/models", "tests/models"),
    "local": ("src/kairo/local", "tests/local"),
    "eyes": ("src/kairo/eyes", "tests/eyes"),
    "extend": ("src/kairo/extend", "tests/extend"),
    "skillpack": ("src/kairo/skillpack", "tests/skillpack"),
    "redteam": ("src/kairo/_none", "tests/redteam"),  # attack tests across parts
}
HARDWARE_MARKERS = "windows_only or needs_gpu or needs_mic"
DEFAULT_MARKERS = "not live and not cloud and not hub"


def run(cmd: list[str]) -> int:
    print("+", " ".join(cmd), flush=True)
    return subprocess.call(cmd, cwd=ROOT)


def run_suite(out: Path, workers: int) -> None:
    cov_args: list[str] = []
    for name, (src, _tests) in SUBSYSTEMS.items():
        if (ROOT / src).exists():
            cov_args.append(f"--cov={src}")
    run([sys.executable, "-m", "pytest", "tests/", "-n", str(workers), "-q", "-p", "no:cacheprovider",
         "-m", DEFAULT_MARKERS, f"--junitxml={out / 'junit.xml'}", *cov_args,
         f"--cov-report=json:{out / 'coverage.json'}", "--cov-report="])
    pending = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/", "--collect-only", "-q", "-p", "no:cacheprovider",
         "-m", HARDWARE_MARKERS],
        cwd=ROOT, capture_output=True, text=True,
    ).stdout
    ids = [ln for ln in pending.splitlines() if "::" in ln]
    (out / "pending.txt").write_text("\n".join(ids) + ("\n" if ids else ""), encoding="utf-8")


def subsystem_of(classname: str, file_attr: str) -> str:
    path = (file_attr or classname.replace(".", "/")).replace("\\", "/")
    for name, (_src, tests) in SUBSYSTEMS.items():
        if path.startswith(tests + "/") or path.startswith(tests.replace("/", ".") + "."):
            return name
    return "platform"


def summarise(out: Path) -> dict:
    tree = ET.parse(out / "junit.xml")
    per: dict[str, dict[str, int]] = defaultdict(lambda: {"passed": 0, "failed": 0, "skipped": 0, "errors": 0})
    failures: list[dict[str, str]] = []
    total_time = 0.0
    for case in tree.iter("testcase"):
        cls = case.get("classname", "")
        name = case.get("name", "")
        sub = subsystem_of(cls, case.get("file", ""))
        total_time += float(case.get("time", 0) or 0)
        if case.find("failure") is not None or case.find("error") is not None:
            kind = "failed" if case.find("failure") is not None else "errors"
            per[sub][kind] += 1
            node = case.find("failure") if case.find("failure") is not None else case.find("error")
            failures.append({"subsystem": sub, "test": f"{cls}::{name}",
                             "message": (node.get("message") or "")[:500],
                             "detail": (node.text or "")[-3000:]})
        elif case.find("skipped") is not None:
            per[sub]["skipped"] += 1
        else:
            per[sub]["passed"] += 1
    coverage: dict[str, float | None] = {}
    cov_file = out / "coverage.json"
    if cov_file.exists():
        files = json.loads(cov_file.read_text(encoding="utf-8")).get("files", {})
        for name, (src, _tests) in SUBSYSTEMS.items():
            stmts = hit = 0
            for path, data in files.items():
                if path.replace("\\", "/").startswith(src + "/"):
                    stmts += data["summary"]["num_statements"]
                    hit += data["summary"]["covered_lines"]
            coverage[name] = round(100.0 * hit / stmts, 1) if stmts else None
    pending = [ln for ln in (out / "pending.txt").read_text(encoding="utf-8").splitlines() if ln.strip()] \
        if (out / "pending.txt").exists() else []
    pend_by: dict[str, int] = defaultdict(int)
    for tid in pending:
        pend_by[subsystem_of("", tid.split("::")[0])] += 1
    totals = {k: sum(v[k] for v in per.values()) for k in ("passed", "failed", "skipped", "errors")}
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True,
                            text=True).stdout.strip()
    branch = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=ROOT, capture_output=True,
                            text=True).stdout.strip()
    return {
        "generated_at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
        "commit": commit, "branch": branch, "python": sys.version.split()[0],
        "totals": totals, "test_time_s": round(total_time, 1),
        "subsystems": {k: {**per.get(k, {"passed": 0, "failed": 0, "skipped": 0, "errors": 0}),
                           "coverage": coverage.get(k), "pending_hardware": pend_by.get(k, 0)}
                       for k in [*SUBSYSTEMS, "platform"]},
        "pending_hardware": pending, "failures": failures,
    }


def render_html(s: dict) -> str:
    esc = html.escape
    t = s["totals"]
    ok = t["failed"] == 0 and t["errors"] == 0
    rows = "".join(
        f"<tr><td>{esc(k)}</td><td>{v['passed']}</td><td>{v['failed'] + v['errors']}</td><td>{v['skipped']}</td>"
        f"<td>{v['pending_hardware']}</td><td>{'' if v['coverage'] is None else str(v['coverage']) + '%'}</td></tr>"
        for k, v in s["subsystems"].items())
    fails = "".join(f"<details><summary>{esc(f['test'])}</summary><pre>{esc(f['message'])}\n\n{esc(f['detail'])}"
                    f"</pre></details>" for f in s["failures"]) or "<p>None.</p>"
    pend = "".join(f"<li><code>{esc(p)}</code></li>" for p in s["pending_hardware"]) or "<li>None.</li>"
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Kairo test report</title>
<style>
:root{{color-scheme:light dark;--bg:light-dark(#fff,#111);--ink:light-dark(#111,#eee);--mute:light-dark(#666,#aaa);
--ok:#00a05a;--bad:#e6261f;--rule:light-dark(#ddd,#333)}}
body{{background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,sans-serif;margin:0;
padding:32px max(5vw,16px)}}
h1{{font-size:36px;line-height:1.1;margin:0 0 8px}}.verdict{{font-size:20px;font-weight:600;
color:{'var(--ok)' if ok else 'var(--bad)'}}}
.meta{{color:var(--mute);font-size:14px}}.scroll{{overflow-x:auto}}
table{{border-collapse:collapse;width:100%;max-width:900px;font-variant-numeric:tabular-nums}}
th,td{{text-align:left;padding:8px 10px;border-bottom:1px solid var(--rule)}}pre{{white-space:pre-wrap;
overflow-wrap:anywhere;font-size:13px}}code{{overflow-wrap:anywhere}}
</style></head><body>
<h1>Kairo test report</h1>
<p class="verdict">{t['passed']} passed · {t['failed'] + t['errors']} failed · {t['skipped']} skipped ·
{len(s['pending_hardware'])} waiting for the owner's laptop</p>
<p class="meta">Commit {esc(s['commit'])} on {esc(s['branch'])} · Python {esc(s['python'])} ·
{esc(s['generated_at'])} · source: junit.xml, coverage.json, pending.txt in this folder</p>
<h2>By subsystem</h2><div class="scroll"><table><thead><tr><th>Subsystem</th><th>Passed</th><th>Failed</th>
<th>Skipped</th><th>Needs laptop</th><th>Coverage</th></tr></thead><tbody>{rows}</tbody></table></div>
<h2>Failures</h2>{fails}
<h2>Waiting for the owner's hardware (Windows desktop, GPU, microphone)</h2><ul>{pend}</ul>
</body></html>"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="reports/latest")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--no-run", action="store_true", help="only re-render from existing junit/coverage")
    a = ap.parse_args()
    out = (ROOT / a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    if not a.no_run:
        run_suite(out, a.workers)
    s = summarise(out)
    (out / "summary.json").write_text(json.dumps(s, indent=2), encoding="utf-8")
    (out / "index.html").write_text(render_html(s), encoding="utf-8")
    t = s["totals"]
    print(f"passed={t['passed']} failed={t['failed']} errors={t['errors']} skipped={t['skipped']} "
          f"pending_hardware={len(s['pending_hardware'])} -> {out / 'index.html'}")
    return 0 if t["failed"] == 0 and t["errors"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
