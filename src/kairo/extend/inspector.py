"""``extend.inspect_repo``: fetch, detect, assess and plan. Never runs repo code."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from kairo.extend.detect import detect
from kairo.extend.fetch import FetchedSource, SourceFetcher
from kairo.extend.github import FetchError
from kairo.extend.license import detect_license
from kairo.extend.planner import PlanOptions, build_plan
from kairo.extend.risk import assess
from kairo.extend.store import ExtendPaths, read_record
from kairo.extend.types import InstallPlan, RepoReport
from kairo.extend.urls import RepoRef, parse_repo_url, slugify


@dataclass(slots=True)
class Inspection:
    ref: RepoRef
    source: FetchedSource
    tree: Path  # repo root or the requested subdir
    report: RepoReport
    plan: InstallPlan


def source_tree(source: FetchedSource, subdir: str) -> Path:
    """The directory to install from; confined to the snapshot."""
    if not subdir:
        return source.tree
    tree = (source.tree / subdir).resolve()
    if not tree.is_relative_to(source.tree.resolve()) or not tree.is_dir():
        raise FetchError(f"The folder {subdir!r} does not exist in that repository")
    return tree


class Inspector:
    def __init__(
        self,
        paths: ExtendPaths,
        fetcher: SourceFetcher,
        *,
        plan_options: PlanOptions | None = None,
        allow_file_urls: bool = False,
    ) -> None:
        self.paths = paths
        self.fetcher = fetcher
        self.plan_options = plan_options or PlanOptions()
        self.allow_file_urls = allow_file_urls

    def parse(self, url: str) -> RepoRef:
        return parse_repo_url(url, allow_file=self.allow_file_urls)

    def choose_name(self, ref: RepoRef, requested: str = "") -> str:
        """Default name, owner-qualified if it collides with another source."""
        if requested:
            return slugify(requested)
        name = ref.default_name()
        rec = read_record(self.paths, name)
        if rec is not None and rec.get("source", {}).get("canonical") != ref.canonical:
            return ref.owner_qualified_name()
        return name

    def inspect(
        self,
        url: str,
        *,
        allow_scripts: bool = False,
        name: str = "",
        commit: str = "",
    ) -> Inspection:
        ref = self.parse(url)
        source = self.fetcher.cached(ref, commit) if commit else None
        if source is None:
            source = self.fetcher.fetch(ref)
        return self.inspect_source(ref, source, allow_scripts=allow_scripts, name=name)

    def inspect_source(
        self,
        ref: RepoRef,
        source: FetchedSource,
        *,
        allow_scripts: bool = False,
        name: str = "",
    ) -> Inspection:
        tree = source_tree(source, ref.subdir)
        facts = detect(tree)
        meta_license = ""
        if facts.python is None and facts.node is not None:
            meta_license = facts.node.license
        spdx, lic_file = detect_license(tree, meta_license or source.api_license)
        if not spdx and ref.subdir:
            spdx, lic_file = detect_license(source.tree, source.api_license)
        ext_name = self.choose_name(ref, name)
        summary = facts.summary or (
            (facts.python.description if facts.python else "")
            or (facts.node.description if facts.node else "")
        )
        report = RepoReport(
            url=ref.web_url if not ref.subdir else f"{ref.web_url}#{ref.subdir}",
            host=ref.host,
            slug=ref.slug,
            ref=ref.ref,
            subdir=ref.subdir,
            commit=source.commit,
            name=ext_name,
            title=facts.title or ref.repo,
            summary=summary,
            kinds=facts.kinds,
            license=spdx,
            license_file=lic_file,
            size_bytes=facts.size_bytes,
            file_count=len(facts.files),
            omitted_files=list(source.omitted),
            last_commit_at=source.last_commit_at,
            archived=source.archived,
            python=facts.python,
            node=facts.node,
            mcp=facts.mcp,
            skills=facts.skills,
            commands=facts.commands,
            scripts=facts.scripts,
            binaries=facts.binaries,
            docker_files=facts.docker_files,
        )
        report.flags = assess(facts, source, spdx)
        plan = build_plan(
            report,
            target_dir=self.paths.ext_dir(ext_name),
            skills_root=self.paths.skills_root(),
            allow_scripts=allow_scripts,
            options=self.plan_options,
        )
        return Inspection(ref=ref, source=source, tree=tree, report=report, plan=plan)


__all__ = ["Inspection", "Inspector", "source_tree"]
