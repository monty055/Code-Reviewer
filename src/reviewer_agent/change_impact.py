"""Show what a requirement change affects, using the traceability matrix."""

from __future__ import annotations

import re

from .requirement_gap_models import (
    ChangeImpact,
    ChangeImpactReport,
    ImpactedItem,
    RequirementGapBundle,
    TraceabilityCell,
    TraceabilityRow,
    VersionChange,
    VersionComparison,
)

_CELL_FIELDS = (
    ("brd", "requirement"),
    ("fsd", "requirement"),
    ("user_stories", "requirement"),
    ("design", "design"),
    ("logic_sheet", "logic"),
    ("test_scenarios", "scenario"),
)


def analyze_change_impact(bundle: RequirementGapBundle) -> ChangeImpactReport:
    comparison = bundle.version_comparison
    matrix = bundle.traceability
    notes = [
        "Impact uses the traceability matrix from this run. A restatement in different words can be missed.",
        "Each changed requirement lists related requirements, documents, design frames, logic rules, test scenarios, and matrix rows.",
    ]
    if comparison is None:
        notes.append("Mark an older and a newer document version to run change impact analysis.")
        return ChangeImpactReport(notes=notes)
    if matrix is None or not matrix.rows:
        notes.append("No traceability rows were available, so related items could not be listed.")
        return ChangeImpactReport(
            older_document=comparison.older_document,
            newer_document=comparison.newer_document,
            notes=notes,
        )

    impacts = [_impact_for(change, comparison, matrix.rows, bundle) for change in _all_changes(comparison)]
    if not impacts:
        notes.append("The version comparison found no added, removed, or changed requirements.")
    return ChangeImpactReport(
        older_document=comparison.older_document,
        newer_document=comparison.newer_document,
        impacts=impacts,
        notes=notes,
    )


def _all_changes(comparison: VersionComparison) -> list[VersionChange]:
    return [*comparison.changed, *comparison.added, *comparison.removed]


def _impact_for(
    change: VersionChange,
    comparison: VersionComparison,
    rows: list[TraceabilityRow],
    bundle: RequirementGapBundle,
) -> ChangeImpact:
    seed_text = change.newer_text or change.older_text
    matched_rows = [row for row in rows if _row_matches_change(row, change, seed_text)]
    if not matched_rows:
        matched_rows = [row for row in rows if _token_overlap(row.text, seed_text) >= 0.35]

    requirements: list[ImpactedItem] = []
    documents: list[ImpactedItem] = []
    frames: list[ImpactedItem] = []
    rules: list[ImpactedItem] = []
    scenarios: list[ImpactedItem] = []
    matrix_rows: list[ImpactedItem] = []

    source_document = change.newer_document if change.change != "removed" else change.older_document
    _add_unique(
        documents,
        ImpactedItem(
            kind="document",
            identifier=source_document,
            text=source_document,
            document=source_document,
            reason="Document whose requirement changed.",
        ),
    )

    for row in matched_rows:
        _add_unique(
            matrix_rows,
            ImpactedItem(
                kind="traceability",
                identifier=row.requirement_id,
                text=row.text,
                document=row.source_document,
                location=row.source_location,
                reason="Traceability row for the changed requirement or a related statement.",
            ),
        )
        _add_unique(
            requirements,
            ImpactedItem(
                kind="requirement",
                identifier=row.requirement_id,
                text=row.text,
                document=row.source_document,
                location=row.source_location,
                reason="Requirement on the matched traceability row.",
            ),
        )
        _add_unique(
            documents,
            ImpactedItem(
                kind="document",
                identifier=row.source_document,
                text=row.source_document,
                document=row.source_document,
                location=row.source_location,
                reason="Source document of a matched traceability row.",
            ),
        )
        for field, kind in _CELL_FIELDS:
            cell: TraceabilityCell = getattr(row, field)
            _collect_cell(cell, kind, field, requirements, documents, frames, rules, scenarios)

    _collect_related_rows(seed_text, matched_rows, rows, requirements, documents, frames, rules, scenarios, matrix_rows)
    _collect_scenarios(seed_text, bundle, scenarios)
    _collect_design_and_rules(seed_text, bundle, frames, rules, documents)

    return ChangeImpact(
        change=change.change,
        item_id=change.item_id,
        older_text=change.older_text,
        newer_text=change.newer_text,
        source_document=source_document,
        affected_requirements=requirements,
        affected_documents=documents,
        affected_design_frames=frames,
        affected_logic_rules=rules,
        affected_test_scenarios=scenarios,
        affected_traceability_rows=matrix_rows,
    )


def _collect_cell(
    cell: TraceabilityCell,
    kind: str,
    field: str,
    requirements: list[ImpactedItem],
    documents: list[ImpactedItem],
    frames: list[ImpactedItem],
    rules: list[ImpactedItem],
    scenarios: list[ImpactedItem],
) -> None:
    if cell.status in {"missing", "not uploaded"}:
        return
    document = cell.document or field
    if cell.document:
        _add_unique(
            documents,
            ImpactedItem(
                kind="document",
                identifier=cell.document,
                text=cell.document,
                document=cell.document,
                location=cell.location,
                reason=f"{field.replace('_', ' ')} column is {cell.status}.",
            ),
        )
    item = ImpactedItem(
        kind=kind,
        identifier=cell.location or cell.document or field,
        text=cell.excerpt or cell.status,
        document=document,
        location=cell.location,
        reason=f"Traceability {field.replace('_', ' ')} cell is {cell.status}.",
    )
    if kind == "design":
        _add_unique(frames, item)
    elif kind == "logic":
        _add_unique(rules, item)
    elif kind == "scenario":
        _add_unique(scenarios, item)
    elif cell.excerpt:
        _add_unique(requirements, item)


def _collect_related_rows(
    seed_text: str,
    matched_rows: list[TraceabilityRow],
    rows: list[TraceabilityRow],
    requirements: list[ImpactedItem],
    documents: list[ImpactedItem],
    frames: list[ImpactedItem],
    rules: list[ImpactedItem],
    scenarios: list[ImpactedItem],
    matrix_rows: list[ImpactedItem],
) -> None:
    matched_ids = {(row.requirement_id, row.source_document, row.text) for row in matched_rows}
    for row in rows:
        key = (row.requirement_id, row.source_document, row.text)
        if key in matched_ids:
            continue
        if _token_overlap(row.text, seed_text) < 0.4:
            continue
        _add_unique(
            matrix_rows,
            ImpactedItem(
                kind="traceability",
                identifier=row.requirement_id,
                text=row.text,
                document=row.source_document,
                location=row.source_location,
                reason="Related traceability row with overlapping wording.",
            ),
        )
        _add_unique(
            requirements,
            ImpactedItem(
                kind="requirement",
                identifier=row.requirement_id,
                text=row.text,
                document=row.source_document,
                location=row.source_location,
                reason="Related requirement with overlapping wording.",
            ),
        )
        for field, kind in _CELL_FIELDS:
            _collect_cell(getattr(row, field), kind, field, requirements, documents, frames, rules, scenarios)


def _collect_scenarios(seed_text: str, bundle: RequirementGapBundle, scenarios: list[ImpactedItem]) -> None:
    if not bundle.test_scenarios:
        return
    for scenario in bundle.test_scenarios.scenarios:
        haystack = f"{scenario.title} {scenario.expected_result} {' '.join(scenario.steps)}"
        if _token_overlap(haystack, seed_text) < 0.3 and not _shares_number(haystack, seed_text):
            continue
        _add_unique(
            scenarios,
            ImpactedItem(
                kind="scenario",
                identifier=scenario.scenario_id,
                text=scenario.title,
                document=scenario.source_document,
                location=scenario.requirement_id,
                reason="Draft test scenario overlaps the changed requirement.",
            ),
        )


def _collect_design_and_rules(
    seed_text: str,
    bundle: RequirementGapBundle,
    frames: list[ImpactedItem],
    rules: list[ImpactedItem],
    documents: list[ImpactedItem],
) -> None:
    for artifact in bundle.artifacts:
        for item in artifact.items:
            overlap = _token_overlap(item.text, seed_text)
            if overlap < 0.35 and not _shares_number(item.text, seed_text):
                continue
            target = frames if item.item_kind == "label" else rules if item.item_kind == "rule" else None
            if target is None:
                continue
            _add_unique(
                documents,
                ImpactedItem(
                    kind="document",
                    identifier=artifact.filename,
                    text=artifact.filename,
                    document=artifact.filename,
                    reason="Artifact contains a related design frame or logic rule.",
                ),
            )
            _add_unique(
                target,
                ImpactedItem(
                    kind="design" if item.item_kind == "label" else "logic",
                    identifier=item.item_id,
                    text=item.text,
                    document=item.document,
                    location=item.location,
                    reason="Extracted item overlaps the changed requirement.",
                ),
            )


def _row_matches_change(row: TraceabilityRow, change: VersionChange, seed_text: str) -> bool:
    if change.item_id and row.requirement_id == change.item_id and _token_overlap(row.text, seed_text) >= 0.3:
        return True
    if _normalize(row.text) in {_normalize(change.older_text), _normalize(change.newer_text)} - {""}:
        return True
    return _token_overlap(row.text, seed_text) >= 0.55


def _token_overlap(left: str, right: str) -> float:
    left_tokens = set(_normalize(left).split())
    right_tokens = set(_normalize(right).split())
    if not left_tokens or not right_tokens:
        return 0.0
    return len(left_tokens & right_tokens) / len(left_tokens | right_tokens)


def _shares_number(left: str, right: str) -> bool:
    left_nums = set(re.findall(r"\d+", left or ""))
    right_nums = set(re.findall(r"\d+", right or ""))
    return bool(left_nums and right_nums and left_nums & right_nums and _token_overlap(left, right) >= 0.2)


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", (text or "").lower())).strip()


def _add_unique(items: list[ImpactedItem], item: ImpactedItem) -> None:
    key = (item.kind, item.identifier, item.document, item.text)
    if any((existing.kind, existing.identifier, existing.document, existing.text) == key for existing in items):
        return
    items.append(item)
