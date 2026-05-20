from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .models import ComparisonReport, PipelineConfig
from .utils import ensure_dir, json_default, redact_stream_url


def _redact_config_payload(payload: dict[str, Any]) -> dict[str, Any]:
    source = payload.get("source")
    if isinstance(source, dict) and source.get("stream_url"):
        source = dict(source)
        source["stream_url"] = redact_stream_url(source["stream_url"])
        payload = dict(payload)
        payload["source"] = source
    return payload


def load_pipeline_config(path: str | Path) -> PipelineConfig:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return PipelineConfig.model_validate(payload)


def save_pipeline_config(
    path: str | Path,
    config: PipelineConfig,
    *,
    redact_secrets: bool = True,
) -> Path:
    payload = config.model_dump(mode="json")
    if redact_secrets:
        payload = _redact_config_payload(payload)
    output_path = Path(path)
    ensure_dir(output_path.parent)
    output_path.write_text(json.dumps(payload, indent=2, default=json_default), encoding="utf-8")
    return output_path


def save_comparison_report(path: str | Path, report: ComparisonReport) -> Path:
    output_path = Path(path)
    ensure_dir(output_path.parent)
    output_path.write_text(
        json.dumps(report.model_dump(mode="json"), indent=2, default=json_default),
        encoding="utf-8",
    )
    return output_path


def save_json(path: str | Path, payload: dict[str, Any]) -> Path:
    output_path = Path(path)
    ensure_dir(output_path.parent)
    output_path.write_text(json.dumps(payload, indent=2, default=json_default), encoding="utf-8")
    return output_path
