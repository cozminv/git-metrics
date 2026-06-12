"""HTML dashboard generation for git-metrics."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _load_template() -> str:
    return (Path(__file__).parent / "dashboard_template.html").read_text(encoding="utf-8")


def render_dashboard(metrics: dict[str, Any]) -> str:
    template = _load_template()
    payload = json.dumps(metrics, ensure_ascii=False)
    scopes_meta = json.dumps(metrics.get("scopes_meta", []), ensure_ascii=False)
    return (
        template.replace("/*__METRICS_JSON__*/", payload)
        .replace("/*__SCOPES_JSON__*/", scopes_meta)
    )


def write_dashboard(metrics: dict[str, Any], output_path: str) -> None:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_dashboard(metrics), encoding="utf-8")
