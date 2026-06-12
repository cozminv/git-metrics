"""Configuration for git-metrics collection."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Monday-first display order (Python datetime.weekday(): Mon=0 .. Sun=6).
WEEKDAY_LABELS: tuple[str, ...] = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

DEFAULT_CONFIG_FILENAME = "git-metrics.config.json"

# Generic exclusions for the "code" scope (no project-specific paths).
DEFAULT_EXCLUDED_PATH_PREFIXES: tuple[str, ...] = (
    "docs/",
    "doc/",
    "node_modules/",
    "dist/",
    "build/",
    "out/",
    "target/",
    "htmlcov/",
    "coverage/",
    ".venv/",
    "venv/",
    "__pycache__/",
    ".pytest_cache/",
    ".mypy_cache/",
    ".ruff_cache/",
    ".next/",
    ".nuxt/",
    ".vite/",
    "vendor/",
)

DEFAULT_EXCLUDED_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".pdf",
        ".woff",
        ".woff2",
        ".ttf",
        ".eot",
        ".mp4",
        ".zip",
        ".gz",
        ".dll",
        ".pdb",
        ".lib",
        ".tlb",
        ".exe",
        ".sqlite",
        ".db",
        ".wasm",
        ".map",
        ".min.js",
        ".min.css",
    }
)


@dataclass(frozen=True)
class Scope:
    name: str
    label: str
    description: str


@dataclass(frozen=True)
class PathScope:
    """Optional path-prefix scope defined in git-metrics.config.json."""

    name: str
    label: str
    prefix: str
    description: str


BUILTIN_SCOPES: tuple[Scope, ...] = (
    Scope("all", "All tracked files", "Every text file in git (excl. binaries)"),
    Scope(
        "code",
        "Application code",
        "Tracked text files excluding configured generated/vendor paths",
    ),
)


def _normalize_prefix(prefix: str) -> str:
    normalized = prefix.replace("\\", "/").strip()
    if normalized and not normalized.endswith("/"):
        normalized += "/"
    return normalized


def load_metrics_config(tool_root: Path, config_path: Path | None = None) -> dict[str, Any]:
    """Load optional JSON config from the git-metrics tool directory."""
    path = (config_path or (tool_root / DEFAULT_CONFIG_FILENAME)).resolve()
    if not path.is_file():
        return {}
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def build_scopes(user_config: dict[str, Any]) -> tuple[Scope, ...]:
    path_scopes: list[Scope] = []
    for entry in user_config.get("path_scopes", []):
        name = str(entry.get("name", "")).strip()
        prefix = _normalize_prefix(str(entry.get("prefix", "")))
        if not name or not prefix:
            continue
        path_scopes.append(
            Scope(
                name=name,
                label=str(entry.get("label", name)),
                description=str(entry.get("description", f"Paths under {prefix}")),
            )
        )
    return BUILTIN_SCOPES + tuple(path_scopes)


def build_path_scopes(user_config: dict[str, Any]) -> tuple[PathScope, ...]:
    result: list[PathScope] = []
    for entry in user_config.get("path_scopes", []):
        name = str(entry.get("name", "")).strip()
        prefix = _normalize_prefix(str(entry.get("prefix", "")))
        if not name or not prefix:
            continue
        result.append(
            PathScope(
                name=name,
                label=str(entry.get("label", name)),
                prefix=prefix,
                description=str(entry.get("description", f"Paths under {prefix}")),
            )
        )
    return tuple(result)


def build_excluded_prefixes(user_config: dict[str, Any]) -> tuple[str, ...]:
    extra = user_config.get("excluded_path_prefixes")
    if not extra:
        return DEFAULT_EXCLUDED_PATH_PREFIXES
    merged = list(DEFAULT_EXCLUDED_PATH_PREFIXES)
    for prefix in extra:
        normalized = _normalize_prefix(str(prefix))
        if normalized and normalized not in merged:
            merged.append(normalized)
    return tuple(merged)


@dataclass
class CollectorConfig:
    repo_root: str
    ref: str = "HEAD"
    include_merges: bool = True
    blame_ignore_whitespace: bool = True
    scopes: tuple[Scope, ...] = BUILTIN_SCOPES
    path_scopes: tuple[PathScope, ...] = ()
    excluded_prefixes: tuple[str, ...] = DEFAULT_EXCLUDED_PATH_PREFIXES
    excluded_extensions: frozenset[str] = DEFAULT_EXCLUDED_EXTENSIONS
    scope_names: frozenset[str] = field(default_factory=lambda: frozenset(s.name for s in BUILTIN_SCOPES))

    @classmethod
    def for_repo(
        cls,
        repo_root: str | Path,
        *,
        tool_root: str | Path,
        ref: str = "HEAD",
        config_path: Path | None = None,
    ) -> CollectorConfig:
        root = Path(repo_root).resolve()
        user_config = load_metrics_config(Path(tool_root).resolve(), config_path)
        scopes = build_scopes(user_config)
        path_scopes = build_path_scopes(user_config)
        excluded = build_excluded_prefixes(user_config)
        return cls(
            repo_root=str(root),
            ref=ref,
            scopes=scopes,
            path_scopes=path_scopes,
            excluded_prefixes=excluded,
            scope_names=frozenset(scope.name for scope in scopes),
        )

    def contributor_key(self, email: str, name: str = "") -> str:
        """Contributor identity from git metadata (email preferred)."""
        normalized = (email or "").lower().strip("<>")
        if normalized:
            return normalized
        return (name or "unknown").strip()

    def normalize_path(self, path: str) -> str:
        return path.replace("\\", "/")

    def is_excluded_path(self, path: str) -> bool:
        normalized = self.normalize_path(path)
        return any(normalized.startswith(prefix) for prefix in self.excluded_prefixes)

    def is_binary_extension(self, path: str) -> bool:
        lower = path.lower()
        return any(lower.endswith(ext) for ext in self.excluded_extensions)

    def scope_for_path(self, path: str) -> set[str]:
        normalized = self.normalize_path(path)
        scopes: set[str] = {"all"}
        for path_scope in self.path_scopes:
            if normalized.startswith(path_scope.prefix):
                scopes.add(path_scope.name)
        if not self.is_excluded_path(normalized):
            scopes.add("code")
        return scopes
