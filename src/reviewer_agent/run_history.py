"""Save requirement-gap runs locally and compare a new run with earlier runs."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from .requirement_gap_models import (
    BenchmarkReport,
    MetricTrend,
    RequirementGapBundle,
    RunMetrics,
    SavedRun,
)

_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def history_dir(override: str | Path | None = None) -> Path:
    if override:
        return Path(override)
    env = os.environ.get("REVIEWER_HISTORY_DIR", "").strip()
    if env:
        return Path(env)
    return Path.cwd() / ".requirement-gap-history"


def metrics_from_bundle(bundle: RequirementGapBundle) -> RunMetrics:
    findings = bundle.cross_document.findings if bundle.cross_document else []
    high = sum(1 for item in findings if item.severity.value == "High")
    medium = sum(1 for item in findings if item.severity.value == "Medium")
    low = sum(1 for item in findings if item.severity.value == "Low")
    standards_total = len(bundle.standards.results) or 1
    nfr_total = len(bundle.nfr.categories) if bundle.nfr else 0
    nfr_score = 0.0
    if bundle.nfr and nfr_total:
        nfr_score = (bundle.nfr.covered_count + 0.5 * bundle.nfr.partial_count) / nfr_total
    return RunMetrics(
        gap_count=len(findings),
        high_gaps=high,
        medium_gaps=medium,
        low_gaps=low,
        quality_average=bundle.quality.average_overall if bundle.quality else 0.0,
        standards_covered=bundle.standards.covered_count,
        standards_gaps=bundle.standards.gap_count,
        standards_readiness=round(bundle.standards.covered_count / standards_total, 3),
        nfr_covered=bundle.nfr.covered_count if bundle.nfr else 0,
        nfr_partial=bundle.nfr.partial_count if bundle.nfr else 0,
        nfr_missing=bundle.nfr.missing_count if bundle.nfr else 0,
        nfr_coverage=round(nfr_score, 3),
        traceability_coverage=round(_traceability_coverage(bundle), 3),
    )


def save_run(
    bundle: RequirementGapBundle,
    project_name: str = "default",
    run_id: str = "",
    directory: str | Path | None = None,
) -> SavedRun:
    project = _safe_project(project_name)
    saved = SavedRun(
        run_id=run_id or bundle.run_id or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"),
        project_name=project,
        saved_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        domain_id=bundle.domain_id,
        domain_label=bundle.domain_label,
        artifacts=[artifact.filename for artifact in bundle.artifacts],
        metrics=metrics_from_bundle(bundle),
    )
    root = history_dir(directory) / project
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{saved.saved_at.replace(':', '')}-{saved.run_id}.json"
    path.write_text(json.dumps(_run_dict(saved), indent=2), encoding="utf-8")
    return saved


def load_runs(project_name: str = "default", directory: str | Path | None = None) -> list[SavedRun]:
    root = history_dir(directory) / _safe_project(project_name)
    if not root.exists():
        return []
    runs: list[SavedRun] = []
    for path in sorted(root.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        runs.append(_run_from_dict(payload))
    runs.sort(key=lambda item: item.saved_at)
    return runs


def compare_with_history(
    bundle: RequirementGapBundle,
    project_name: str = "default",
    current: SavedRun | None = None,
    directory: str | Path | None = None,
) -> BenchmarkReport:
    project = _safe_project(project_name)
    current = current or SavedRun(
        run_id=bundle.run_id or "current",
        project_name=project,
        saved_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        domain_id=bundle.domain_id,
        domain_label=bundle.domain_label,
        artifacts=[artifact.filename for artifact in bundle.artifacts],
        metrics=metrics_from_bundle(bundle),
    )
    previous = [run for run in load_runs(project, directory) if run.run_id != current.run_id]
    notes = [
        "Each analysis run is saved locally and compared with earlier runs for the same project name.",
        "Trends use gap counts, quality scores, standards readiness, and NFR coverage.",
    ]
    if not previous:
        notes.append("No earlier runs were found for this project. Run the analysis again to see a comparison.")
    history = previous + [current]
    trends = [
        _trend("Gap count", [run.metrics.gap_count for run in history], lower_is_better=True),
        _trend("High-severity gaps", [run.metrics.high_gaps for run in history], lower_is_better=True),
        _trend("Quality average", [run.metrics.quality_average for run in history], lower_is_better=False),
        _trend("Standards readiness", [run.metrics.standards_readiness for run in history], lower_is_better=False),
        _trend("NFR coverage", [run.metrics.nfr_coverage for run in history], lower_is_better=False),
        _trend("Traceability coverage", [run.metrics.traceability_coverage for run in history], lower_is_better=False),
    ]
    return BenchmarkReport(
        project_name=project,
        current=current,
        previous_runs=previous[-10:],
        trends=trends,
        notes=notes,
    )


def record_and_benchmark(
    bundle: RequirementGapBundle,
    project_name: str = "default",
    run_id: str = "",
    directory: str | Path | None = None,
) -> BenchmarkReport:
    saved = save_run(bundle, project_name=project_name, run_id=run_id, directory=directory)
    return compare_with_history(bundle, project_name=project_name, current=saved, directory=directory)


def _traceability_coverage(bundle: RequirementGapBundle) -> float:
    if not bundle.traceability or not bundle.traceability.rows:
        return 0.0
    uploaded = {artifact.kind.value for artifact in bundle.artifacts}
    field_for = {
        "brd": "brd",
        "fsd": "fsd",
        "user_stories": "user_stories",
        "design": "design",
        "logic_sheet": "logic_sheet",
    }
    fields = [field_for[kind] for kind in uploaded if kind in field_for]
    if not fields:
        return 0.0
    covered = 0
    total = 0
    for row in bundle.traceability.rows:
        for field in fields:
            total += 1
            status = getattr(row, field).status
            if status in {"source", "covered", "partial"}:
                covered += 1
    return covered / total if total else 0.0


def _trend(name: str, series: list[float], lower_is_better: bool) -> MetricTrend:
    current = float(series[-1]) if series else 0.0
    previous = float(series[-2]) if len(series) >= 2 else None
    delta = None if previous is None else round(current - previous, 3)
    if delta is None:
        direction = "baseline"
    elif delta == 0:
        direction = "unchanged"
    elif (delta < 0 and lower_is_better) or (delta > 0 and not lower_is_better):
        direction = "improved"
    else:
        direction = "worsened"
    return MetricTrend(
        name=name,
        current=current,
        previous=previous,
        delta=delta,
        direction=direction,
        series=[float(value) for value in series],
    )


def _safe_project(name: str) -> str:
    cleaned = _SAFE_NAME.sub("-", (name or "default").strip())[:80].strip("-")
    return cleaned or "default"


def _run_dict(run: SavedRun) -> dict:
    return {
        "run_id": run.run_id,
        "project_name": run.project_name,
        "saved_at": run.saved_at,
        "domain_id": run.domain_id,
        "domain_label": run.domain_label,
        "artifacts": run.artifacts,
        "metrics": {
            "gap_count": run.metrics.gap_count,
            "high_gaps": run.metrics.high_gaps,
            "medium_gaps": run.metrics.medium_gaps,
            "low_gaps": run.metrics.low_gaps,
            "quality_average": run.metrics.quality_average,
            "standards_covered": run.metrics.standards_covered,
            "standards_gaps": run.metrics.standards_gaps,
            "standards_readiness": run.metrics.standards_readiness,
            "nfr_covered": run.metrics.nfr_covered,
            "nfr_partial": run.metrics.nfr_partial,
            "nfr_missing": run.metrics.nfr_missing,
            "nfr_coverage": run.metrics.nfr_coverage,
            "traceability_coverage": run.metrics.traceability_coverage,
        },
    }


def _run_from_dict(payload: dict) -> SavedRun:
    metrics = payload.get("metrics") or {}
    return SavedRun(
        run_id=str(payload.get("run_id") or ""),
        project_name=str(payload.get("project_name") or "default"),
        saved_at=str(payload.get("saved_at") or ""),
        domain_id=str(payload.get("domain_id") or ""),
        domain_label=str(payload.get("domain_label") or ""),
        artifacts=list(payload.get("artifacts") or []),
        metrics=RunMetrics(
            gap_count=int(metrics.get("gap_count") or 0),
            high_gaps=int(metrics.get("high_gaps") or 0),
            medium_gaps=int(metrics.get("medium_gaps") or 0),
            low_gaps=int(metrics.get("low_gaps") or 0),
            quality_average=float(metrics.get("quality_average") or 0),
            standards_covered=int(metrics.get("standards_covered") or 0),
            standards_gaps=int(metrics.get("standards_gaps") or 0),
            standards_readiness=float(metrics.get("standards_readiness") or 0),
            nfr_covered=int(metrics.get("nfr_covered") or 0),
            nfr_partial=int(metrics.get("nfr_partial") or 0),
            nfr_missing=int(metrics.get("nfr_missing") or 0),
            nfr_coverage=float(metrics.get("nfr_coverage") or 0),
            traceability_coverage=float(metrics.get("traceability_coverage") or 0),
        ),
    )
