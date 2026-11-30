#!/usr/bin/env python3
"""Print GitHub Actions annotations for failed/errored tests in a junit XML file.

Usage: python scripts/ci/junit_annotations.py reports/windows/junit.xml
GitHub shows at most 10 error annotations per step, so the first 9 failures get
their own annotation and one summary annotation carries the totals.
"""

from __future__ import annotations

import sys
import xml.etree.ElementTree as ET


def _clean(text: str) -> str:
    # Annotation messages are single-line in the API view; keep them compact.
    return text.replace("%", "%25").replace("\r", "").replace("\n", "%0A")[:900]


def main(path: str) -> int:
    try:
        tree = ET.parse(path)
    except (OSError, ET.ParseError) as exc:
        print(f"::error title=junit::could not read {path}: {exc}")
        return 0
    failed, skipped, total = [], 0, 0
    for case in tree.iter("testcase"):
        total += 1
        node = case.find("failure")
        if node is None:
            node = case.find("error")
        if node is not None:
            name = f"{case.get('classname', '')}::{case.get('name', '')}"
            detail = (node.get("message") or "") + "\n" + (node.text or "")[-600:]
            failed.append((name, detail))
        elif case.find("skipped") is not None:
            skipped += 1
    for name, detail in failed[:9]:
        print(f"::error title={_clean(name)}::{_clean(detail)}")
    print(
        f"::notice title=summary::{total} tests, {len(failed)} failed, "
        f"{skipped} skipped"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1 else "junit.xml"))
