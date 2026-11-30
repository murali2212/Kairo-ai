"""Tool schemas for LLMs, built from the canonical ``TOOL_CATALOG``.

Provider function names must match ``^[A-Za-z0-9_-]{1,64}$`` (OpenAI and
Anthropic), so canonical dotted names are mapped on the wire:

* "simple" names (ASCII letters/digits/underscores in dot-separated segments,
  no segment starting/ending with ``_`` and no ``__`` inside) map readably:
  ``"windows.place"`` <-> ``"windows__place"``;
* anything else is escaped: ``"x-"`` + ASCII alphanumerics/underscores kept,
  every other character written as ``-`` + 6 hex digits. Simple encodings never
  contain ``-`` and escaped ones always do, so the mapping is injective.

:class:`ToolNameMap` adds a table for names whose encoding would exceed 64
characters (hashed aliases), so every registered name round-trips.

``tools_from_catalog`` returns OpenAI-style function definitions with the
**canonical** names; the dialect adapters encode them for the wire and decode
the model's tool calls back, so callers only ever see canonical names.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any, Iterable, Mapping, Sequence

from kairo.assistant.contracts import TOOL_CATALOG, UNDO_ARG, ActionSpec

WIRE_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_SIMPLE_SEGMENT = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9]|_(?!_))*$")
_SAFE_CHAR = re.compile(r"[A-Za-z0-9_]")
_MAX_WIRE = 64


def _is_simple(name: str) -> bool:
    if not name:
        return False
    return all(
        _SIMPLE_SEGMENT.match(seg) and not seg.endswith("_") for seg in name.split(".")
    )


def encode_name(name: str) -> str:
    """Canonical tool name -> wire-safe function name (pure, injective)."""
    if _is_simple(name):
        return name.replace(".", "__")
    out = ["x-"]
    for ch in name:
        out.append(ch if _SAFE_CHAR.match(ch) else f"-{ord(ch):06x}")
    return "".join(out)


def decode_name(wire: str) -> str:
    """Inverse of :func:`encode_name`. Unknown wire names decode best-effort."""
    if wire.startswith("x-"):
        body = wire[2:]
        out: list[str] = []
        i = 0
        while i < len(body):
            if body[i] == "-" and i + 7 <= len(body):
                try:
                    out.append(chr(int(body[i + 1 : i + 7], 16)))
                    i += 7
                    continue
                except ValueError:
                    pass
            out.append(body[i])
            i += 1
        return "".join(out)
    return wire.replace("__", ".")


class ToolNameMap:
    """Bidirectional canonical <-> wire mapping for one request's tool set."""

    def __init__(self, names: Iterable[str] = ()) -> None:
        self._to_wire: dict[str, str] = {}
        self._to_canon: dict[str, str] = {}
        for n in names:
            self.add(n)

    def add(self, name: str) -> str:
        if name in self._to_wire:
            return self._to_wire[name]
        wire = encode_name(name)
        if len(wire) > _MAX_WIRE or wire in self._to_canon:
            digest = hashlib.sha1(name.encode("utf-8")).hexdigest()
            wire = f"t_{digest[:20]}"
            n = 0
            while wire in self._to_canon:  # pragma: no cover - sha1 collision
                n += 1
                wire = f"t_{digest[:20]}{n}"
        self._to_wire[name] = wire
        self._to_canon[wire] = name
        return wire

    def wire(self, name: str) -> str:
        return self._to_wire.get(name) or self.add(name)

    def canonical(self, wire: str) -> str:
        return self._to_canon.get(wire) or decode_name(wire)


# ---------------------------------------------------------------------------
# ActionSpec -> JSON schema
# ---------------------------------------------------------------------------

# Specs whose parameters are alternatives (set one of them), so none is required.
_ALTERNATIVE_PARAMS = {"system.volume", "system.brightness", "input.click"}


def _param_schema(desc: str) -> dict[str, Any]:
    low = desc.lower().strip()
    schema: dict[str, Any]
    if low.startswith("list of"):
        item: dict[str, Any] = (
            {"type": "object"}
            if ("{" in low or "drawcommand" in low)
            else {"type": "string"}
        )
        schema = {"type": "array", "items": item}
    elif low in ("int", "integer") or re.fullmatch(r"\d+-\d+", low) or "+/-" in low:
        schema = {"type": "integer"}
    elif low in ("number", "px", "float"):
        schema = {"type": "number"}
    elif low in ("bool", "boolean"):
        schema = {"type": "boolean"}
    else:
        schema = {"type": "string"}
    schema["description"] = desc
    return schema


def spec_to_function(spec: ActionSpec) -> dict[str, Any]:
    """One ``ActionSpec`` -> an OpenAI-style function tool (canonical name)."""
    props: dict[str, Any] = {}
    required: list[str] = []
    for pname, desc in spec.params.items():
        if pname == UNDO_ARG:
            continue
        props[pname] = _param_schema(desc)
        if spec.name not in _ALTERNATIVE_PARAMS and "optional" not in desc.lower():
            required.append(pname)
    params: dict[str, Any] = {"type": "object", "properties": props}
    if required:
        params["required"] = required
    return {
        "type": "function",
        "function": {
            "name": spec.name,
            "description": spec.description,
            "parameters": params,
        },
    }


def tools_from_catalog(names: Sequence[str] | None = None) -> list[dict[str, Any]]:
    """Function definitions for the named tools (all tools when ``None``).

    Unknown names raise ``KeyError`` so typos surface at wiring time.
    """
    selected = list(TOOL_CATALOG) if names is None else list(names)
    return [spec_to_function(TOOL_CATALOG[n]) for n in selected]


def normalize_tool(tool: Mapping[str, Any]) -> dict[str, Any]:
    """Accept OpenAI-style ``{"type":"function","function":{...}}`` or a bare
    ``{"name","description","parameters"|"input_schema"}`` and return
    ``{"name", "description", "parameters"}``."""
    fn = tool.get("function") if isinstance(tool.get("function"), Mapping) else tool
    name = str(fn.get("name", ""))
    if not name:
        raise ValueError("tool definition has no name")
    params = (
        fn.get("parameters")
        or fn.get("input_schema")
        or {
            "type": "object",
            "properties": {},
        }
    )
    return {
        "name": name,
        "description": str(fn.get("description", "")),
        "parameters": dict(params),
    }


__all__ = [
    "WIRE_NAME_RE",
    "ToolNameMap",
    "decode_name",
    "encode_name",
    "normalize_tool",
    "spec_to_function",
    "tools_from_catalog",
]
