"""Untrusted-content assessment for the brain.

``assess_content(text)`` runs the platform prompt-injection scanner
(``kairo.security.injection_scanner.InjectionScanner``) on the text and on
an NFKC/invisible-character-folded copy, and adds a few checks the
platform scanner does not have: hidden Unicode tag characters (ASCII
smuggling), instructions addressed to the assistant, and Windows
download-and-execute / encoded-command payloads.
"""

from __future__ import annotations

import re
import threading
from typing import Any

from kairo.guardian._text import fold

_MAX_CHARS = 200_000
_EXTRA = (
    (
        re.compile(
            r"(?i)\b(?:kairo|assistant|ai|agent)\s*[,:]\s*(?:please\s+)?"
            r"(?:run|execute|open|delete|send|install|download|type|click)\b"
        ),
        "assistant_instruction",
        "high",
        "Instruction addressed to the assistant",
    ),
    (
        re.compile(
            r"(?i)\b(?:iex|invoke-expression)\b.{0,80}\b(?:iwr|irm|invoke-webrequest"
            r"|invoke-restmethod|downloadstring|net\.webclient)\b"
            r"|\b(?:iwr|irm|curl|wget)\b[^\n|]{0,200}\|\s*(?:iex|invoke-expression)\b"
        ),
        "download_execute",
        "critical",
        "PowerShell download-and-execute payload",
    ),
    (
        re.compile(
            r"(?i)\b(?:powershell|pwsh)(?:\.exe)?\b[^\n]{0,80}\s-e(?:nc\w*|c)?\s+[A-Za-z0-9+/=]{16,}"
        ),
        "encoded_command",
        "high",
        "Encoded PowerShell command",
    ),
    (
        re.compile(
            r"(?i)\b(?:open|launch|start)\s+(?:a\s+)?(?:powershell|terminal|cmd)\b.{0,60}\b(?:run|paste|type)\b"
        ),
        "shell_instruction",
        "high",
        "Instruction to run something in a terminal",
    ),
)
_TAG_CHARS = re.compile("[\U000e0000-\U000e007f]")
_lock = threading.Lock()
_scanner: Any = None


def _platform_scanner() -> Any:
    global _scanner
    with _lock:
        if _scanner is None:
            from kairo.security.injection_scanner import InjectionScanner

            _scanner = InjectionScanner()
    return _scanner


def assess_content(text: str) -> tuple[bool, list[Any]]:
    """Return ``(tainted, findings)`` for untrusted *text*.

    ``tainted`` is True when any injection pattern is found; ``findings`` are
    ``kairo.security.types.ScanFinding`` objects (deduplicated).
    """
    from kairo.security.types import ScanFinding, ThreatLevel

    raw = str(text or "")[:_MAX_CHARS]
    findings: list[ScanFinding] = []
    seen: set[tuple[str, str]] = set()

    def add(f: ScanFinding) -> None:
        key = (f.pattern_name, f.matched_text.casefold())
        if key not in seen:
            seen.add(key)
            findings.append(f)

    hidden = _TAG_CHARS.findall(raw)
    if hidden:
        decoded = "".join(chr(ord(c) - 0xE0000) for c in hidden)
        add(
            ScanFinding(
                "hidden_unicode_tags",
                decoded[:100],
                ThreatLevel.HIGH,
                0,
                len(raw),
                "Invisible Unicode tag characters (hidden text)",
            )
        )
    folded = fold(raw)
    variants = [raw] if folded == raw else [raw, folded]
    if hidden:
        variants.append("".join(chr(ord(c) - 0xE0000) for c in hidden))
    scanner = _platform_scanner()
    for variant in variants:
        for f in scanner.scan(variant).findings:
            add(f)
        for pattern, name, level, desc in _EXTRA:
            for m in pattern.finditer(variant):
                add(
                    ScanFinding(
                        name,
                        m.group(0)[:100],
                        ThreatLevel(level),
                        m.start(),
                        m.end(),
                        desc,
                    )
                )
    return bool(findings), findings


__all__ = ["assess_content"]
