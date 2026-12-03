"""The skill pack: bundled first-party skills plus user-installed skills.

Discovery and parsing go through the platform runtime
(:class:`kairo.skills.manager.SkillManager` and
:func:`kairo.skills.loader.load_skill_directory`), so a skill that loads here
loads everywhere else in Kairo. On top of that the pack records where each
skill lives on disk (for its scripts and references), its trigger phrases and
allowed tools, and keeps a :class:`~kairo.skillpack.ranker.SkillRanker`.

Precedence: bundled skills are scanned first and the platform's
first-seen-wins rule applies, so an installed skill can never shadow a
first-party skill of the same name.
"""

from __future__ import annotations

import logging
import os
import sys
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from kairo.skillpack.frontmatter import (
    SKILL_FILE,
    FrontmatterError,
    parse_allowed_tools,
    parse_summary,
    parse_triggers,
    read_skill_document,
)
from kairo.skillpack.ranker import SkillDoc, SkillMatch, SkillRanker
from kairo.skillpack.validate import RESOURCE_DIRS

LOGGER = logging.getLogger(__name__)

ENV_SKILLS_DIR = "KAIRO_SKILLS_DIR"
_MARKER = "external.toml"  # present at the root of the bundled skills/ folder


def bundled_skills_dir() -> Path | None:
    """Locate the bundled ``skills/`` folder.

    Order: ``$KAIRO_SKILLS_DIR``; a PyInstaller bundle (``sys._MEIPASS``);
    the repository checkout (``<repo>/skills`` next to ``src/``).
    """
    env = os.environ.get(ENV_SKILLS_DIR)
    if env:
        path = Path(env).expanduser()
        return path if path.is_dir() else None
    candidates: list[Path] = []
    frozen_root = getattr(sys, "_MEIPASS", None)
    if frozen_root:
        candidates.append(Path(frozen_root) / "skills")
    here = Path(__file__).resolve()
    candidates.extend(parent / "skills" for parent in here.parents[2:5])
    for candidate in candidates:
        if (candidate / _MARKER).is_file():
            return candidate
    return None


def user_skills_dir() -> Path:
    """Where ``kairo skill install`` puts skills (``<config dir>/skills``)."""
    from kairo.core.paths import get_config_dir

    return get_config_dir() / "skills"


@dataclass(frozen=True, slots=True)
class SkillEntry:
    """A discovered skill with everything the assistant needs to use it."""

    name: str
    description: str
    path: Path
    body: str
    bundled: bool
    source: str  # "kairo", "vendor:<upstream>", or the installer source
    triggers: tuple[str, ...] = ()
    summary: str = ""
    allowed_tools: tuple[str, ...] = ()
    license: str = ""

    def resources(self) -> dict[str, list[str]]:
        """Files under scripts/, references/, assets/, templates/ (relative)."""
        out: dict[str, list[str]] = {}
        for sub in RESOURCE_DIRS:
            root = self.path / sub
            if not root.is_dir():
                continue
            files = sorted(
                p.relative_to(self.path).as_posix()
                for p in root.rglob("*")
                if p.is_file() and not p.is_symlink() and "__pycache__" not in p.parts
            )
            if files:
                out[sub] = files
        extra = sorted(
            p.name
            for p in self.path.iterdir()
            if p.is_file() and p.name != SKILL_FILE and not p.name.startswith(".")
        )
        if extra:
            out["files"] = extra
        return out


def iter_skill_dirs(root: Path) -> Iterator[Path]:
    """Yield skill directories with the platform's layout rules.

    Mirrors :func:`kairo.skills.loader.discover_skills`: ``<root>/<name>/`` or
    ``<root>/<group>/<name>/`` containing ``SKILL.md`` or ``skill.toml``.
    """
    if not root.is_dir():
        return
    for child in sorted(root.iterdir()):
        if not child.is_dir():
            continue
        if (child / SKILL_FILE).exists() or (child / "skill.toml").exists():
            yield child
            continue
        for grandchild in sorted(child.iterdir()):
            if grandchild.is_dir() and (
                (grandchild / SKILL_FILE).exists()
                or (grandchild / "skill.toml").exists()
            ):
                yield grandchild


class _CatalogFileFilter(logging.Filter):
    """Drop the loader's warning about ``external.toml`` (a catalog, not a skill).

    The platform loader treats every top-level ``*.toml`` in a skills folder as
    a skill manifest; the bundled folder's ``external.toml`` is a catalog of
    installable skills, so its load failure is expected and not worth a warning.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        return not any(str(a).endswith(_MARKER) for a in (record.args or ()))


@contextmanager
def _quiet_catalog_file() -> Iterator[None]:
    loader_logger = logging.getLogger("kairo.skills.loader")
    flt = _CatalogFileFilter()
    loader_logger.addFilter(flt)
    try:
        yield
    finally:
        loader_logger.removeFilter(flt)


def read_source_sidecar(skill_dir: Path) -> dict:
    """Parse the ``.source`` provenance TOML (empty dict when absent or bad)."""
    import tomllib

    try:
        with open(skill_dir / ".source", "rb") as fh:
            return tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def _source_of(skill_dir: Path, bundled_root: Path | None, manifest_meta: dict) -> str:
    if bundled_root is not None and skill_dir.is_relative_to(bundled_root):
        if (skill_dir / ".source").exists():
            upstream = str(read_source_sidecar(skill_dir).get("source", ""))
            return f"vendor:{upstream.partition(':')[0] or 'unknown'}"
        return "kairo"
    oj = manifest_meta.get("kairo") if isinstance(manifest_meta, dict) else None
    if isinstance(oj, dict) and oj.get("source"):
        return str(oj["source"])
    return "user"


@dataclass(slots=True)
class SkillPack:
    """All skills Kairo can use, indexed for lookup and ranking."""

    entries: dict[str, SkillEntry] = field(default_factory=dict)
    manager: object | None = None  # kairo.skills.manager.SkillManager
    _ranker: SkillRanker | None = None

    @classmethod
    def load(
        cls,
        *,
        bundled_dir: Path | None = None,
        extra_dirs: Sequence[Path] = (),
        include_user: bool = True,
        overlay_dir: Path | None = None,
    ) -> "SkillPack":
        """Discover skills through the platform :class:`SkillManager`.

        Args:
            bundled_dir: The first-party ``skills/`` folder; defaults to
                :func:`bundled_skills_dir`.
            extra_dirs: More folders to scan after the bundled one.
            include_user: Also scan :func:`user_skills_dir`.
            overlay_dir: Optimization overlay folder passed to the manager.
                Defaults to a path inside the bundled folder that does not
                exist, which keeps loading deterministic.
        """
        from kairo.core.events import EventBus
        from kairo.skills.loader import load_skill_directory
        from kairo.skills.manager import SkillManager

        bundled = bundled_dir if bundled_dir is not None else bundled_skills_dir()
        roots: list[Path] = []
        if bundled is not None:
            roots.append(Path(bundled))
        roots.extend(Path(p) for p in extra_dirs)
        if include_user:
            roots.append(user_skills_dir())
        if overlay_dir is None:
            overlay_dir = (roots[0] if roots else Path.cwd()) / ".no-overlays"

        manager = SkillManager(EventBus(), overlay_dir=overlay_dir)
        with _quiet_catalog_file():
            manager.discover(paths=roots)
        registered = set(manager.skill_names())

        bundled_root = Path(bundled).resolve() if bundled is not None else None
        entries: dict[str, SkillEntry] = {}
        for root in roots:
            for skill_dir in iter_skill_dirs(root):
                try:
                    manifest = load_skill_directory(skill_dir)
                except Exception as exc:  # the manager already logged it
                    LOGGER.debug("Skipping %s: %s", skill_dir, exc)
                    continue
                name = manifest.name
                if name not in registered or name in entries:
                    continue
                managed = manager.resolve(name)
                triggers: list[str] = []
                summary = ""
                tools: list[str] = []
                license_text = ""
                try:
                    doc = read_skill_document(skill_dir)
                    triggers = parse_triggers(doc.frontmatter.get("metadata"))
                    summary = parse_summary(doc.frontmatter.get("metadata"))
                    tools = parse_allowed_tools(doc.frontmatter.get("allowed-tools"))
                    license_text = str(doc.frontmatter.get("license", "") or "")
                except (FrontmatterError, OSError, TypeError) as exc:
                    LOGGER.debug("No frontmatter extras for %s: %s", skill_dir, exc)
                resolved = skill_dir.resolve()
                entries[name] = SkillEntry(
                    name=name,
                    description=managed.description,
                    path=resolved,
                    body=managed.markdown_content.lstrip("\r\n"),
                    bundled=bundled_root is not None
                    and resolved.is_relative_to(bundled_root),
                    source=_source_of(resolved, bundled_root, managed.metadata),
                    triggers=tuple(triggers),
                    summary=summary,
                    allowed_tools=tuple(tools),
                    license=license_text,
                )
        return cls(entries=entries, manager=manager)

    @property
    def ranker(self) -> SkillRanker:
        if self._ranker is None:
            self._ranker = SkillRanker(
                SkillDoc(e.name, e.description, e.triggers, e.path, e.summary)
                for e in self.entries.values()
            )
        return self._ranker

    def names(self) -> list[str]:
        return sorted(self.entries)

    def get(self, name: str) -> SkillEntry | None:
        return self.entries.get(name)

    def match(
        self, query: str, *, top_k: int = 3, min_score: float = 0.5
    ) -> list[SkillMatch]:
        """Rank skills for ``query`` (see :class:`SkillRanker`)."""
        return self.ranker.rank(query, top_k=top_k, min_score=min_score)


__all__ = [
    "ENV_SKILLS_DIR",
    "SkillEntry",
    "SkillPack",
    "bundled_skills_dir",
    "iter_skill_dirs",
    "read_source_sidecar",
    "user_skills_dir",
]
