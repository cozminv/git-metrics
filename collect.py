"""Git data collection for contributor statistics."""

from __future__ import annotations

import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from config import CollectorConfig, WEEKDAY_LABELS


@dataclass
class AuthorHistorical:
    commits: int = 0
    merge_commits: int = 0
    lines_added: int = 0
    lines_deleted: int = 0
    file_touches: int = 0
    monthly: Counter[str] = field(default_factory=Counter)
    weekday: Counter[str] = field(default_factory=Counter)
    names: set[str] = field(default_factory=set)
    first_commit: str | None = None
    last_commit: str | None = None
    by_directory: dict[str, dict[str, int]] = field(
        default_factory=lambda: defaultdict(lambda: {"added": 0, "deleted": 0})
    )


@dataclass
class ScopeMetrics:
    blame_lines: Counter[str] = field(default_factory=Counter)
    blame_files: Counter[str] = field(default_factory=Counter)
    historical_added: Counter[str] = field(default_factory=Counter)
    historical_deleted: Counter[str] = field(default_factory=Counter)
    historical_touches: Counter[str] = field(default_factory=Counter)
    top_directories_blame: dict[str, Counter[str]] = field(
        default_factory=lambda: defaultdict(Counter)
    )


@dataclass
class RepoSnapshot:
    ref: str
    branch: str
    commit_hash: str
    commit_date: str
    total_commits: int
    total_commits_no_merges: int
    tracked_text_files: int
    physical_lines: int


@dataclass
class CollectedData:
    snapshot: RepoSnapshot
    authors: dict[str, AuthorHistorical]
    scopes: dict[str, ScopeMetrics]
    generated_at: str
    config: CollectorConfig


def _empty_scopes(cfg: CollectorConfig) -> dict[str, ScopeMetrics]:
    return {name: ScopeMetrics() for name in cfg.scope_names}


def _run_git(args: list[str], cfg: CollectorConfig) -> bytes:
    result = subprocess.run(
        ["git", *args],
        cwd=cfg.repo_root,
        capture_output=True,
    )
    if result.returncode != 0:
        stderr = result.stderr.decode("utf-8", errors="replace")
        raise RuntimeError(f"git {' '.join(args)} failed: {stderr.strip()}")
    return result.stdout


def _decode_git_output(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")


def _parse_commit_meta(line: str) -> tuple[str, str, str, str]:
    payload = line[len("AUTHOR:") :]
    parts = payload.split("|", 2)
    email = parts[0].lower() if parts else ""
    name = parts[1] if len(parts) > 1 else ""
    author_date = parts[2] if len(parts) > 2 else ""
    month = author_date[:7] if len(author_date) >= 7 else ""
    weekday = ""
    if author_date:
        try:
            parsed = datetime.fromisoformat(author_date.replace("Z", "+00:00"))
            weekday = WEEKDAY_LABELS[parsed.weekday()]
        except ValueError:
            weekday = ""
    return email, name, month, weekday


def collect_snapshot(cfg: CollectorConfig) -> RepoSnapshot:
    branch = _decode_git_output(_run_git(["rev-parse", "--abbrev-ref", "HEAD"], cfg)).strip()
    commit_hash = _decode_git_output(_run_git(["rev-parse", cfg.ref], cfg)).strip()
    commit_date = _decode_git_output(
        _run_git(["log", "-1", "--format=%ci", cfg.ref], cfg)
    ).strip()
    total = int(_decode_git_output(_run_git(["rev-list", "--all", "--count"], cfg)).strip())
    total_no_merges = int(
        _decode_git_output(_run_git(["rev-list", "--all", "--no-merges", "--count"], cfg)).strip()
    )
    return RepoSnapshot(
        ref=cfg.ref,
        branch=branch,
        commit_hash=commit_hash,
        commit_date=commit_date,
        total_commits=total,
        total_commits_no_merges=total_no_merges,
        tracked_text_files=0,
        physical_lines=0,
    )


def list_scoped_files(cfg: CollectorConfig) -> dict[str, list[str]]:
    raw = _run_git(["ls-files", "-z"], cfg)
    all_files = [f.decode("utf-8", errors="replace") for f in raw.split(b"\0") if f]
    scoped = {name: [] for name in cfg.scope_names}
    for path in all_files:
        if cfg.is_binary_extension(path):
            continue
        for scope in cfg.scope_for_path(path):
            scoped[scope].append(path)
    return scoped


def count_physical_lines(files: list[str], cfg: CollectorConfig) -> int:
    repo = Path(cfg.repo_root)
    total = 0
    for path in files:
        try:
            with (repo / path).open("rb") as handle:
                total += sum(1 for _ in handle)
        except OSError:
            continue
    return total


def _ingest_author_line(
    cfg: CollectorConfig,
    authors: dict[str, AuthorHistorical],
    email: str,
    name: str,
    month: str,
    weekday: str,
) -> None:
    key = cfg.contributor_key(email, name)
    author = authors.setdefault(key, AuthorHistorical())
    if name:
        author.names.add(name)
    if month:
        author.monthly[month] += 1
    if weekday:
        author.weekday[weekday] += 1


def collect_commit_counts(cfg: CollectorConfig, authors: dict[str, AuthorHistorical]) -> None:
    output = _decode_git_output(
        _run_git(["log", "--all", "--format=AUTHOR:%aE|%aN|%aI"], cfg)
    )
    for line in output.splitlines():
        if not line.startswith("AUTHOR:"):
            continue
        email, name, _month, _weekday = _parse_commit_meta(line)
        key = cfg.contributor_key(email, name)
        author = authors.setdefault(key, AuthorHistorical())
        author.commits += 1
        if name:
            author.names.add(name)


def collect_historical(
    cfg: CollectorConfig,
) -> tuple[dict[str, AuthorHistorical], dict[str, ScopeMetrics]]:
    authors: dict[str, AuthorHistorical] = {}
    scopes = _empty_scopes(cfg)

    collect_commit_counts(cfg, authors)

    output = _decode_git_output(
        _run_git(
            [
                "log",
                "--all",
                "--no-merges",
                "--numstat",
                "--pretty=format:AUTHOR:%aE|%aN|%aI",
            ],
            cfg,
        )
    )
    current_email = ""
    current_name = ""

    for line in output.splitlines():
        if line.startswith("AUTHOR:"):
            email, name, month, weekday = _parse_commit_meta(line)
            current_email, current_name = email, name
            _ingest_author_line(cfg, authors, email, name, month, weekday)
            continue

        if "\t" not in line:
            continue

        parts = line.split("\t", 2)
        if len(parts) < 2 or parts[0] == "-" or parts[1] == "-":
            continue

        try:
            added = int(parts[0])
            deleted = int(parts[1])
        except ValueError:
            continue

        file_path = parts[2] if len(parts) > 2 else ""
        if cfg.is_binary_extension(file_path):
            continue

        key = cfg.contributor_key(current_email, current_name)
        author = authors.setdefault(key, AuthorHistorical())
        author.lines_added += added
        author.lines_deleted += deleted
        author.file_touches += 1

        top_dir = cfg.normalize_path(file_path).split("/")[0] or "(root)"
        author.by_directory[top_dir]["added"] += added
        author.by_directory[top_dir]["deleted"] += deleted

        for scope in cfg.scope_for_path(file_path):
            sm = scopes[scope]
            sm.historical_added[key] += added
            sm.historical_deleted[key] += deleted
            sm.historical_touches[key] += 1

    for email in authors:
        out = _decode_git_output(
            _run_git(
                ["log", "--all", "--no-merges", f"--author={email}", "--format=%ai"],
                cfg,
            )
        )
        dates = [d for d in out.strip().split("\n") if d]
        if dates:
            dates.sort()
            authors[email].first_commit = dates[0][:10]
            authors[email].last_commit = dates[-1][:10]

    return authors, scopes


def collect_merge_flags(cfg: CollectorConfig, authors: dict[str, AuthorHistorical]) -> None:
    output = _decode_git_output(
        _run_git(["log", "--all", "--merges", "--format=AUTHOR:%aE|%aN|%aI"], cfg)
    )
    for line in output.splitlines():
        if not line.startswith("AUTHOR:"):
            continue
        email, name, _, _ = _parse_commit_meta(line)
        key = cfg.contributor_key(email, name)
        author = authors.setdefault(key, AuthorHistorical())
        author.merge_commits += 1
        if name:
            author.names.add(name)


def collect_blame(
    cfg: CollectorConfig,
    scoped_files: dict[str, list[str]],
    scopes: dict[str, ScopeMetrics],
    *,
    progress: bool = True,
) -> None:
    blame_args = ["blame", "--line-porcelain"]
    if cfg.blame_ignore_whitespace:
        blame_args.append("-w")
    blame_args.extend([cfg.ref, "--"])

    files = scoped_files["all"]
    total = len(files)

    for index, file_path in enumerate(files, start=1):
        if progress and (index == 1 or index % 250 == 0 or index == total):
            print(f"[BLAME] {index}/{total} files", file=sys.stderr, flush=True)

        result = subprocess.run(
            ["git", *blame_args, file_path],
            cwd=cfg.repo_root,
            capture_output=True,
        )
        if result.returncode != 0:
            continue

        file_scopes = cfg.scope_for_path(file_path)
        top_dir = cfg.normalize_path(file_path).split("/")[0] or "(root)"
        email = ""
        line_authors: list[str] = []

        for line in result.stdout.decode("utf-8", errors="replace").splitlines():
            if line.startswith("author-mail "):
                email = line[len("author-mail ") :].strip("<>")
            elif line.startswith("\t"):
                line_authors.append(cfg.contributor_key(email))

        if not line_authors:
            continue

        authors_in_file = set(line_authors)
        for scope_name in file_scopes:
            scope_metrics = scopes[scope_name]
            for contributor in line_authors:
                scope_metrics.blame_lines[contributor] += 1
                scope_metrics.top_directories_blame[contributor][top_dir] += 1
            for contributor in authors_in_file:
                scope_metrics.blame_files[contributor] += 1


def collect_all(
    cfg: CollectorConfig,
    *,
    skip_blame: bool = False,
    progress: bool = True,
) -> CollectedData:
    if progress:
        print("[STATS] Collecting repository snapshot...", file=sys.stderr, flush=True)

    snapshot = collect_snapshot(cfg)
    scoped_files = list_scoped_files(cfg)
    snapshot.tracked_text_files = len(scoped_files["all"])
    snapshot.physical_lines = count_physical_lines(scoped_files["all"], cfg)

    if progress:
        print("[STATS] Parsing commit history...", file=sys.stderr, flush=True)

    authors, scopes = collect_historical(cfg)
    collect_merge_flags(cfg, authors)

    if not skip_blame:
        if progress:
            print("[STATS] Running git blame (this may take several minutes)...", file=sys.stderr, flush=True)
        collect_blame(cfg, scoped_files, scopes, progress=progress)
    elif progress:
        print("[STATS] Skipping git blame (--skip-blame).", file=sys.stderr, flush=True)

    return CollectedData(
        snapshot=snapshot,
        authors=authors,
        scopes=scopes,
        generated_at=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        config=cfg,
    )


def to_json_dict(data: CollectedData) -> dict[str, Any]:
    def counter_dict(counter: Counter[str]) -> dict[str, int]:
        return dict(sorted(counter.items(), key=lambda item: (-item[1], item[0])))

    authors_out: dict[str, Any] = {}
    for email, author in sorted(data.authors.items(), key=lambda x: (-x[1].commits, x[0])):
        authors_out[email] = {
            "commits": author.commits,
            "merge_commits": author.merge_commits,
            "lines_added": author.lines_added,
            "lines_deleted": author.lines_deleted,
            "net_lines": author.lines_added - author.lines_deleted,
            "file_touches": author.file_touches,
            "avg_added_per_commit": round(author.lines_added / max(author.commits, 1)),
            "avg_deleted_per_commit": round(author.lines_deleted / max(author.commits, 1)),
            "monthly": dict(sorted(author.monthly.items())),
            "weekday": {day: author.weekday.get(day, 0) for day in WEEKDAY_LABELS},
            "names": sorted(author.names),
            "first_commit": author.first_commit,
            "last_commit": author.last_commit,
            "top_directories": {
                directory: stats
                for directory, stats in sorted(
                    author.by_directory.items(),
                    key=lambda item: (-item[1]["added"], item[0]),
                )[:10]
            },
        }

    scopes_out: dict[str, Any] = {}
    for scope_name, sm in data.scopes.items():
        scopes_out[scope_name] = {
            "blame_lines": counter_dict(sm.blame_lines),
            "blame_files": counter_dict(sm.blame_files),
            "historical_added": counter_dict(sm.historical_added),
            "historical_deleted": counter_dict(sm.historical_deleted),
            "historical_touches": counter_dict(sm.historical_touches),
            "top_directories_blame": {
                author: counter_dict(dirs)
                for author, dirs in sm.top_directories_blame.items()
            },
        }

    cfg = data.config
    return {
        "generated_at": data.generated_at,
        "snapshot": {
            "ref": data.snapshot.ref,
            "branch": data.snapshot.branch,
            "commit_hash": data.snapshot.commit_hash,
            "commit_date": data.snapshot.commit_date,
            "total_commits": data.snapshot.total_commits,
            "total_commits_no_merges": data.snapshot.total_commits_no_merges,
            "tracked_text_files": data.snapshot.tracked_text_files,
            "physical_lines": data.snapshot.physical_lines,
        },
        "authors": authors_out,
        "scopes": scopes_out,
        "scopes_meta": [
            {"name": s.name, "label": s.label, "description": s.description}
            for s in cfg.scopes
        ],
        "weekday_labels": list(WEEKDAY_LABELS),
        "excluded_prefixes": list(cfg.excluded_prefixes),
    }


def export_json(data: CollectedData, path: str) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(to_json_dict(data), handle, indent=2)
