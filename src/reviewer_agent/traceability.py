"""Build a requirement traceability matrix across uploaded artifacts and test scenarios."""

from __future__ import annotations

from collections import defaultdict

from .cross_document import assess_coverage
from .requirement_gap_models import (
    Artifact,
    ArtifactKind,
    ExtractedItem,
    TestScenario,
    TraceabilityCell,
    TraceabilityMatrix,
    TraceabilityRow,
)

_ROW_KINDS = {"requirement", "rule"}
_KIND_ORDER = (
    ArtifactKind.BRD,
    ArtifactKind.FSD,
    ArtifactKind.USER_STORIES,
    ArtifactKind.LOGIC_SHEET,
    ArtifactKind.DESIGN,
)


def build_traceability_matrix(
    artifacts: list[Artifact],
    scenarios: list[TestScenario] | None = None,
) -> TraceabilityMatrix:
    scenarios = scenarios or []
    by_kind: dict[ArtifactKind, list[Artifact]] = defaultdict(list)
    for artifact in artifacts:
        by_kind[artifact.kind].append(artifact)

    rows: list[TraceabilityRow] = []
    seen: set[tuple[str, str, str]] = set()
    for kind in _KIND_ORDER:
        for artifact in by_kind.get(kind, []):
            for item in artifact.items:
                if item.item_kind not in _ROW_KINDS:
                    continue
                key = (item.document, item.item_id, item.text)
                if key in seen:
                    continue
                seen.add(key)
                rows.append(_row_for(item, by_kind, scenarios))

    notes = [
        "Each row is one extracted requirement or logic rule. Columns show whether that statement appears in each artifact type and which test scenarios cover it.",
        "Coverage uses the same vocabulary matching as the document-gap report. A restatement in different words can look missing.",
    ]
    if not rows:
        notes.append("No requirements or logic rules were extracted for the matrix.")
    return TraceabilityMatrix(rows=rows, notes=notes)


def _row_for(
    item: ExtractedItem,
    by_kind: dict[ArtifactKind, list[Artifact]],
    scenarios: list[TestScenario],
) -> TraceabilityRow:
    return TraceabilityRow(
        requirement_id=item.item_id,
        text=item.text,
        source_document=item.document,
        source_kind=item.artifact_kind.label,
        source_location=item.location,
        brd=_cell_for(item, by_kind.get(ArtifactKind.BRD, [])),
        fsd=_cell_for(item, by_kind.get(ArtifactKind.FSD, [])),
        user_stories=_cell_for(item, by_kind.get(ArtifactKind.USER_STORIES, [])),
        design=_cell_for(item, by_kind.get(ArtifactKind.DESIGN, [])),
        logic_sheet=_cell_for(item, by_kind.get(ArtifactKind.LOGIC_SHEET, [])),
        test_scenarios=_scenario_cell(item, scenarios),
    )


def _cell_for(item: ExtractedItem, artifacts: list[Artifact]) -> TraceabilityCell:
    if not artifacts:
        return TraceabilityCell(status="not uploaded")
    if any(artifact.filename == item.document for artifact in artifacts):
        return TraceabilityCell(
            status="source",
            excerpt=item.text,
            document=item.document,
            location=item.location,
        )
    status, match = assess_coverage(item, artifacts)
    names = ", ".join(artifact.filename for artifact in artifacts)
    if status == "missing":
        return TraceabilityCell(status="missing", document=names)
    if match is None:
        return TraceabilityCell(
            status=status,
            excerpt="Matching wording found in the document set.",
            document=names,
        )
    return TraceabilityCell(
        status=status,
        excerpt=match.text,
        document=match.document,
        location=match.location,
    )


def _scenario_cell(item: ExtractedItem, scenarios: list[TestScenario]) -> TraceabilityCell:
    matched = [
        scenario
        for scenario in scenarios
        if scenario.requirement_id == item.item_id and scenario.source_document == item.document
    ]
    if not matched:
        matched = [scenario for scenario in scenarios if scenario.requirement_id == item.item_id]
    if not matched:
        return TraceabilityCell(status="missing")
    ids = ", ".join(scenario.scenario_id for scenario in matched[:8])
    extra = "" if len(matched) <= 8 else f" (+{len(matched) - 8} more)"
    return TraceabilityCell(
        status="covered",
        excerpt=ids + extra,
        document="test scenarios",
        location=matched[0].scenario_id,
    )
