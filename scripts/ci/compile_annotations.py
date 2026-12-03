#!/usr/bin/env python3
"""Turn compiler error lines from a build log into GitHub Actions annotations.

Usage: python scripts/ci/compile_annotations.py <log file> <title>
"""

from __future__ import annotations

import sys


def main(path: str, title: str) -> int:
    try:
        with open(path, errors="replace") as fh:
            lines = [ln.strip() for ln in fh if "error" in ln.lower()]
    except OSError as exc:
        print(f"::error title={title}::could not read {path}: {exc}")
        return 0
    for line in lines[:9]:
        print(f"::error title={title}::{line[:600].replace('%', '%25')}")
    if not lines:
        print(f"::error title={title}::build produced no executable and no error lines")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "build"))
