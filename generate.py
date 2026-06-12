#!/usr/bin/env python3
"""Generate git contributor statistics HTML dashboard.

All outputs and configuration live in this tool directory.
The target repository is read-only input (--repo or auto-detected superproject).

    python generate.py --repo /path/to/target/repo --json
    npm run generate
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent
if str(TOOL_DIR) not in sys.path:
    sys.path.insert(0, str(TOOL_DIR))

from collect import collect_all, to_json_dict  # noqa: E402
from config import DEFAULT_CONFIG_FILENAME, CollectorConfig  # noqa: E402
from report import write_dashboard  # noqa: E402

DEFAULT_OUTPUT = Path("reports/git-metrics.html")
DEFAULT_JSON = Path("reports/git-metrics.json")
TARGET_REPO_ENV = "GIT_METRICS_TARGET_REPO"


def format_elapsed(seconds: float) -> str:
    if seconds < 60:
        return f"{seconds:.1f}s"
    minutes = int(seconds // 60)
    remainder = seconds % 60
    if remainder < 1:
        return f"{minutes}m"
    return f"{minutes}m {remainder:.0f}s"


def _is_git_work_tree(path: Path) -> bool:
    git_path = path / ".git"
    return git_path.is_dir() or git_path.is_file()


def resolve_tool_path(path: Path | str) -> Path:
    candidate = Path(path)
    return candidate if candidate.is_absolute() else TOOL_DIR / candidate


def find_target_repo(start: Path) -> Path:
    """Resolve the repository to analyze (never the tool's own root when nested)."""
    env_root = os.environ.get(TARGET_REPO_ENV, "").strip()
    if env_root:
        candidate = Path(env_root).resolve()
        if _is_git_work_tree(candidate):
            return candidate
        raise SystemExit(f"{TARGET_REPO_ENV} is not a git work tree: {candidate}")

    superproject = subprocess.run(
        ["git", "rev-parse", "--show-superproject-working-tree"],
        cwd=start,
        capture_output=True,
        text=True,
    )
    if superproject.returncode == 0:
        root = superproject.stdout.strip()
        if root:
            return Path(root).resolve()

    current = start.resolve()
    while current != current.parent:
        if current == TOOL_DIR:
            current = current.parent
            continue
        if _is_git_work_tree(current):
            return current
        current = current.parent

    raise SystemExit(
        "Could not locate target git repository. "
        f"Use --repo PATH or set {TARGET_REPO_ENV}."
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate git contributor statistics HTML dashboard.",
    )
    parser.add_argument(
        "--repo",
        type=Path,
        default=None,
        help="Repository to analyze (default: superproject or parent of tool dir)",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help=f"Config JSON (default: {DEFAULT_CONFIG_FILENAME} in tool directory)",
    )
    parser.add_argument(
        "--ref",
        default="HEAD",
        help="Git ref for blame snapshot (default: HEAD)",
    )
    parser.add_argument(
        "--output",
        "-o",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"HTML output path relative to tool dir (default: {DEFAULT_OUTPUT})",
    )
    parser.add_argument(
        "--json",
        nargs="?",
        const=DEFAULT_JSON,
        default=None,
        type=Path,
        help=f"Also write metrics JSON (default: {DEFAULT_JSON}, relative to tool dir)",
    )
    parser.add_argument(
        "--skip-blame",
        action="store_true",
        help="Skip git blame pass (much faster; blame charts will be empty)",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress progress messages",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    target_repo = (args.repo or find_target_repo(TOOL_DIR)).resolve()
    if not _is_git_work_tree(target_repo):
        raise SystemExit(f"Not a git work tree: {target_repo}")

    config_path = args.config
    if config_path is not None:
        config_path = resolve_tool_path(config_path)

    cfg = CollectorConfig.for_repo(
        target_repo,
        tool_root=TOOL_DIR,
        ref=args.ref,
        config_path=config_path,
    )

    started = time.perf_counter()
    data = collect_all(cfg, skip_blame=args.skip_blame, progress=not args.quiet)
    metrics = to_json_dict(data)
    metrics["target_repo"] = str(target_repo)

    elapsed_seconds = round(time.perf_counter() - started, 2)
    metrics["elapsed_seconds"] = elapsed_seconds
    metrics["elapsed_display"] = format_elapsed(elapsed_seconds)

    html_path = resolve_tool_path(args.output)
    write_dashboard(metrics, str(html_path))
    print(f"Wrote HTML dashboard: {html_path} ({metrics['elapsed_display']})")

    if args.json is not None:
        json_path = resolve_tool_path(args.json)
        json_path.parent.mkdir(parents=True, exist_ok=True)
        with json_path.open("w", encoding="utf-8") as handle:
            json.dump(metrics, handle, indent=2)
        print(f"Wrote JSON metrics: {json_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
