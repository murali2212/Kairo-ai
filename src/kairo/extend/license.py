"""License detection: SPDX id from license files or package metadata (no network)."""

from __future__ import annotations

import re
from pathlib import Path

LICENSE_NAMES = ("license", "licence", "copying", "unlicense")
NOASSERTION = "NOASSERTION"

# (SPDX id, patterns that must all match the normalised text). Order matters:
# more specific licenses first (AGPL/LGPL before GPL, BSD-3 before BSD-2).
_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("AGPL-3.0", ("gnu affero general public license",)),
    ("LGPL-3.0", ("gnu lesser general public license", "version 3")),
    ("LGPL-2.1", ("gnu lesser general public license", "version 2.1")),
    ("GPL-3.0", ("gnu general public license", "version 3")),
    ("GPL-2.0", ("gnu general public license", "version 2")),
    ("Apache-2.0", ("apache license", "version 2.0")),
    ("MPL-2.0", ("mozilla public license", "2.0")),
    ("EPL-2.0", ("eclipse public license", "2.0")),
    ("BSL-1.0", ("boost software license",)),
    ("Unlicense", ("this is free and unencumbered software",)),
    ("CC0-1.0", ("cc0 1.0 universal",)),
    ("Zlib", ("this software is provided 'as-is'", "altered source versions")),
    (
        "BSD-3-Clause",
        ("redistribution and use in source and binary forms", "neither the name"),
    ),
    ("BSD-2-Clause", ("redistribution and use in source and binary forms",)),
    ("ISC", ("permission to use, copy, modify, and/or distribute this software",)),
    ("MIT", ("permission is hereby granted, free of charge",)),
)

_SPDX_ALIASES = {
    "mit": "MIT",
    "apache 2.0": "Apache-2.0",
    "apache-2.0": "Apache-2.0",
    "apache software license": "Apache-2.0",
    "apache license 2.0": "Apache-2.0",
    "bsd": "BSD-3-Clause",
    "bsd-3-clause": "BSD-3-Clause",
    "bsd-2-clause": "BSD-2-Clause",
    "isc": "ISC",
    "gpl-3.0": "GPL-3.0",
    "gpl-3.0-only": "GPL-3.0",
    "gpl-3.0-or-later": "GPL-3.0",
    "gplv3": "GPL-3.0",
    "gpl-2.0": "GPL-2.0",
    "lgpl-3.0": "LGPL-3.0",
    "agpl-3.0": "AGPL-3.0",
    "mpl-2.0": "MPL-2.0",
    "unlicense": "Unlicense",
    "cc0-1.0": "CC0-1.0",
}


def _normalise(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower().replace("’", "'"))


def spdx_from_text(text: str) -> str:
    """SPDX id for a license text, or ``NOASSERTION`` if unrecognised."""
    norm = _normalise(text[:20_000])
    for spdx, needles in _RULES:
        if all(n in norm for n in needles):
            return spdx
    return NOASSERTION


def spdx_from_metadata(value: str) -> str:
    """Normalise a package-metadata license string (``"MIT"``, ``"Apache 2.0"``)."""
    value = (value or "").strip()
    if not value:
        return ""
    alias = _SPDX_ALIASES.get(value.lower())
    if alias:
        return alias
    if re.fullmatch(r"[A-Za-z0-9.+-]+(?: (?:OR|AND|WITH) [A-Za-z0-9.+-]+)*", value):
        return value  # already an SPDX expression
    return spdx_from_text(value)


def find_license_file(root: Path) -> Path | None:
    """The top-level license file, if any (never follows symlinks)."""
    try:
        entries = sorted(root.iterdir())
    except OSError:
        return None
    for entry in entries:
        stem = entry.name.lower().split(".")[0].replace("-", "")
        if stem in LICENSE_NAMES and entry.is_file() and not entry.is_symlink():
            return entry
    return None


def detect_license(root: Path, metadata_license: str = "") -> tuple[str, str]:
    """Return ``(spdx, license_file_relpath)``. ``("", "")`` means no license."""
    found = find_license_file(root)
    if found is not None:
        try:
            spdx = spdx_from_text(found.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            spdx = NOASSERTION
        if spdx == NOASSERTION and metadata_license:
            spdx = spdx_from_metadata(metadata_license) or NOASSERTION
        return spdx, found.name
    return spdx_from_metadata(metadata_license), ""


__all__ = [
    "NOASSERTION",
    "detect_license",
    "find_license_file",
    "spdx_from_metadata",
    "spdx_from_text",
]
