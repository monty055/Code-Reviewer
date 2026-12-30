"""Combine gap, standards, NFR, quality, and traceability results into a readiness assessment."""

from __future__ import annotations

from .requirement_gap_models import BlockingItem, ReleaseReadinessReport, RequirementGapBundle
from .run_history import metrics_from_bundle

DISCLAIMER = (
    "This is a readiness assessment, not a certification. "
    "It summarizes open gaps, standards readiness, NFR coverage, quality scores, "
    "and traceability coverage from this run so a reviewer can see blocking items."
)


def assess_release_readiness(bundle: RequirementGapBundle) -> ReleaseReadinessReport:
    metrics = metrics_from_bundle(bundle)
    findings = bundle.cross_document.findings if bundle.cross_document else []
    by_severity = {
        "High": sum(1 for item in findings if item.severity.value == "High"),
        "Medium": sum(1 for item in findings if item.severity.value == "Medium"),
        "Low": sum(1 for item in findings if item.severity.value == "Low"),
    }
    blockers: list[BlockingItem] = []
    for finding in findings:
        if finding.severity.value == "High":
            blockers.append(
                BlockingItem(
                    source="Document gaps",
                    severity=finding.severity.value,
                    title=finding.title,
                    detail=finding.description,
                )
            )
    for result in bundle.standards.results:
        if not result.covered and result.severity.value == "High":
            blockers.append(
                BlockingItem(
                    source="Standards readiness",
                    severity=result.severity.value,
                    title=f"{result.item_id}: {result.title}",
                    detail=result.recommendation or result.expectation,
                )
            )
    if bundle.nfr:
        for category in bundle.nfr.categories:
            if category.status == "missing":
                blockers.append(
                    BlockingItem(
                        source="NFR coverage",
                        severity="High",
                        title=f"{category.category} is missing",
                        detail=category.recommendation,
                    )
                )
    if bundle.quality:
        for score in bundle.quality.scores:
            if score.overall < 50:
                blockers.append(
                    BlockingItem(
                        source="Quality scores",
                        severity="Medium",
                        title=f"{score.item_id} scored {score.overall}",
                        detail=score.text,
                    )
                )
    if bundle.traceability:
        missing_rows = [
            row
            for row in bundle.traceability.rows
            if any(
                getattr(row, field).status == "missing"
                for field in ("brd", "fsd", "user_stories", "design", "logic_sheet")
            )
        ]
        if missing_rows and metrics.traceability_coverage < 0.7:
            blockers.append(
                BlockingItem(
                    source="Traceability coverage",
                    severity="Medium",
                    title=f"{len(missing_rows)} matrix row(s) are missing coverage in an uploaded artifact",
                    detail="Review the traceability matrix for requirements that do not appear across the uploaded set.",
                )
            )

    status = _status(metrics, by_severity, blockers)
    notes = [
        DISCLAIMER,
        "Not ready means a high-severity gap, a missing NFR category, low standards readiness, or a low quality average is still open.",
        "Needs attention means remaining medium gaps, partial NFR coverage, or incomplete traceability.",
        "Ready for review means those blocking checks did not fire. A human still needs to confirm the documents.",
    ]
    return ReleaseReadinessReport(
        status=status,
        disclaimer=DISCLAIMER,
        open_gaps_by_severity=by_severity,
        standards_readiness=metrics.standards_readiness,
        nfr_coverage=metrics.nfr_coverage,
        quality_average=metrics.quality_average,
        traceability_coverage=metrics.traceability_coverage,
        blocking_items=blockers[:40],
        notes=notes,
    )


def _status(metrics, by_severity: dict[str, int], blockers: list[BlockingItem]) -> str:
    if (
        by_severity.get("High", 0)
        or metrics.nfr_missing
        or metrics.standards_readiness < 0.5
        or metrics.quality_average < 60
        or any(item.severity == "High" for item in blockers)
    ):
        return "Not ready"
    if (
        by_severity.get("Medium", 0)
        or metrics.nfr_coverage < 0.8
        or metrics.standards_readiness < 0.8
        or metrics.quality_average < 80
        or metrics.traceability_coverage < 0.7
        or blockers
    ):
        return "Needs attention"
    return "Ready for review"
