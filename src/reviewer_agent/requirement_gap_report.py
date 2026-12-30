"""Render the requirement-gap reports as Markdown or JSON."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from .advanced_analysis import extracted_requirement_list
from .requirement_gap_models import (
    BenchmarkReport,
    ChangeImpactReport,
    ChecklistResult,
    CrossDocFinding,
    CrossDocumentReport,
    Evidence,
    NfrReport,
    QualityReport,
    ReleaseReadinessReport,
    RequirementGapBundle,
    StandardsReport,
    TestScenarioReport,
    TraceabilityMatrix,
    VersionComparison,
)


def render_cross_document_markdown(report: CrossDocumentReport) -> str:
    lines = [
        "# Report 1 — Gaps among the uploaded documents",
        "",
        f"- **Generated:** {_now()}",
        f"- **Artifacts compared:** {', '.join(report.artifacts) or 'none'}",
        f"- **Findings:** {report.finding_count}",
        "",
        "This report lists missing, partial, ambiguous, and conflicting requirements, "
        "plus duplicate requirements and missing sections that the comparison already detects. "
        "Each finding cites the source document and a page, section, sheet and row, or frame.",
        "",
    ]
    for note in report.notes:
        lines.append(f"_{note}_")
        lines.append("")

    if report.findings:
        lines.append("## Findings")
        lines.append("")
        for finding in report.findings:
            lines.extend(_cross_finding_md(finding))
    elif not report.notes:
        lines.append("_No gaps identified._")
        lines.append("")

    lines.append("---")
    lines.append(
        "_Heuristic comparison of the uploaded artifacts. "
        "Treat each finding as a prompt for a human reviewer._"
    )
    return "\n".join(lines) + "\n"


def render_standards_markdown(report: StandardsReport) -> str:
    lines = [
        "# Report 2 — Standards readiness assessment",
        "",
        f"- **Generated:** {_now()}",
        f"- **Domain:** {report.domain_label}",
        f"- **Library:** {report.checklist_name}",
        f"- **Library version:** {report.library_version}",
        f"- **Frameworks:** {', '.join(report.framework_names) or 'none'}",
        f"- **Addressed items:** {report.covered_count}",
        f"- **Gaps:** {report.gap_count}",
        "",
        report.disclaimer
        or "This is a readiness assessment against selected library entries. It is not a compliance certification.",
        "",
        "Each row cites a library entry ID. The assessment does not invent standards.",
        "",
    ]
    for note in report.notes:
        lines.append(f"_{note}_")
        lines.append("")

    lines.append("## Checklist")
    lines.append("")
    lines.append("| ID | Framework | Reference | Status | Requirement |")
    lines.append("|---|---|---|---|---|")
    for result in report.results:
        status = result.status or ("Addressed" if result.covered else "Not addressed")
        lines.append(
            f"| {result.item_id} | {_escape(result.framework)} {result.version} | "
            f"{_escape(result.reference)} | {status} | {_escape(result.expectation)} |"
        )
    lines.append("")

    gaps = [result for result in report.results if not result.covered]
    lines.append("## Gaps")
    lines.append("")
    if not gaps:
        lines.append("_Every checklist item was mentioned in the uploaded set._")
        lines.append("")
    for result in gaps:
        lines.extend(_checklist_gap_md(result, report.checklist_name))

    covered = [result for result in report.results if result.covered]
    if covered:
        lines.append("## Covered items and evidence")
        lines.append("")
        for result in covered:
            lines.append(f"### {result.item_id}: {result.title}")
            lines.append("")
            lines.append(result.expectation)
            lines.append("")
            lines.append(f"- **Assessed by:** {result.assessed_by}")
            lines.append(f"- **Recommendation:** {result.recommendation}")
            lines.append("")
            _evidence_md(lines, result.evidence)
    return "\n".join(lines) + "\n"


def render_bundle_json(bundle: RequirementGapBundle) -> str:
    payload = {
        "domain_id": bundle.domain_id,
        "domain_label": bundle.domain_label,
        "analysis_mode": bundle.analysis_mode,
        "notes": bundle.notes,
        "artifacts": [
            {
                "kind": artifact.kind.value,
                "kind_label": artifact.kind.label,
                "filename": artifact.filename,
                "item_count": len(artifact.items),
                "rule_count": len(artifact.rules),
                "notes": artifact.notes,
            }
            for artifact in bundle.artifacts
        ],
        "report_1_cross_document": None
        if bundle.cross_document is None
        else _cross_dict(bundle.cross_document),
        "report_2_standards": _standards_dict(bundle.standards),
        "extracted_requirements": extracted_requirement_list(bundle.artifacts),
        "version_comparison": None
        if bundle.version_comparison is None
        else version_comparison_dict(bundle.version_comparison),
        "quality_scores": None if bundle.quality is None else quality_dict(bundle.quality),
        "test_scenarios": None if bundle.test_scenarios is None else test_scenarios_dict(bundle.test_scenarios),
        "traceability_matrix": None if bundle.traceability is None else traceability_dict(bundle.traceability),
        "nfr_report": None if bundle.nfr is None else nfr_dict(bundle.nfr),
        "change_impact": None if bundle.change_impact is None else change_impact_dict(bundle.change_impact),
        "benchmark": None if bundle.benchmark is None else benchmark_dict(bundle.benchmark),
        "readiness": None if bundle.readiness is None else readiness_dict(bundle.readiness),
        "project_name": bundle.project_name,
        "run_id": bundle.run_id,
    }
    return json.dumps(payload, indent=2)


def render_extracted_markdown(bundle: RequirementGapBundle) -> str:
    lines = [
        "# Extracted requirements",
        "",
        "Requirements, design labels, and logic rules extracted automatically from the uploaded artifacts.",
        "",
    ]
    rows = extracted_requirement_list(bundle.artifacts)
    if not rows:
        lines.append("_No requirements were extracted._")
        return "\n".join(lines) + "\n"
    lines.append("| Document | Type | ID | Location | Extracted text |")
    lines.append("|---|---|---|---|---|")
    for row in rows:
        lines.append(
            f"| {_escape(row['document'])} | {_escape(row['artifact_kind'])} | "
            f"{_escape(row['item_id'])} | {_escape(row['location'])} | {_escape(row['text'])} |"
        )
    lines.append("")
    return "\n".join(lines) + "\n"


def render_version_markdown(comparison: VersionComparison) -> str:
    lines = [
        "# Document version comparison",
        "",
        f"- **Older version:** `{comparison.older_document}`",
        f"- **Newer version:** `{comparison.newer_document}`",
        f"- **Document type:** {comparison.document_kind}",
        f"- **Added:** {len(comparison.added)}",
        f"- **Removed:** {len(comparison.removed)}",
        f"- **Changed:** {len(comparison.changed)}",
        f"- **Unchanged:** {comparison.unchanged_count}",
        "",
    ]
    for title, changes in (
        ("Added requirements", comparison.added),
        ("Removed requirements", comparison.removed),
        ("Changed requirements", comparison.changed),
    ):
        lines.append(f"## {title}")
        lines.append("")
        if not changes:
            lines.append("_None._")
            lines.append("")
            continue
        for change in changes:
            if change.change == "changed":
                lines.append(f"- **Older** ({change.older_location or change.older_document}): {_escape(change.older_text)}")
                lines.append(f"  **Newer** ({change.newer_location or change.newer_document}): {_escape(change.newer_text)}")
            elif change.change == "added":
                lines.append(f"- ({change.newer_location or change.newer_document}) {_escape(change.newer_text)}")
            else:
                lines.append(f"- ({change.older_location or change.older_document}) {_escape(change.older_text)}")
        lines.append("")
    return "\n".join(lines) + "\n"


def version_comparison_dict(comparison: VersionComparison) -> dict:
    def change_dict(change) -> dict:
        return {
            "change": change.change,
            "item_id": change.item_id,
            "older_text": change.older_text,
            "newer_text": change.newer_text,
            "older_document": change.older_document,
            "newer_document": change.newer_document,
            "older_location": change.older_location,
            "newer_location": change.newer_location,
        }

    return {
        "older_document": comparison.older_document,
        "newer_document": comparison.newer_document,
        "document_kind": comparison.document_kind,
        "unchanged_count": comparison.unchanged_count,
        "added": [change_dict(item) for item in comparison.added],
        "removed": [change_dict(item) for item in comparison.removed],
        "changed": [change_dict(item) for item in comparison.changed],
    }


def render_quality_markdown(report: QualityReport) -> str:
    lines = [
        "# Requirement quality scores",
        "",
        f"- **Requirements scored:** {report.requirement_count}",
        f"- **Average overall score:** {report.average_overall}",
        "",
    ]
    for note in report.notes:
        lines.append(f"_{note}_")
        lines.append("")
    lines.append("| Document | ID | Overall | Clarity | Testability | Completeness | Atomicity | Consistency | Requirement |")
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for item in report.scores:
        lines.append(
            f"| {_escape(item.document)} | {_escape(item.item_id)} | {item.overall} | "
            f"{item.clarity.score} | {item.testability.score} | {item.completeness.score} | "
            f"{item.atomicity.score} | {item.consistency.score} | {_escape(item.text)} |"
        )
    lines.append("")
    for item in report.scores:
        lines.append(f"## {item.item_id} — {item.document}")
        lines.append("")
        lines.append(item.text)
        lines.append("")
        for reason in item.reasons:
            lines.append(f"- {reason}")
        lines.append("")
    return "\n".join(lines) + "\n"


def render_test_scenarios_markdown(report: TestScenarioReport) -> str:
    lines = [
        "# Draft test scenarios",
        "",
        f"- **Generation mode:** {report.generation_mode}",
        f"- **Scenarios:** {report.scenario_count}",
        "",
    ]
    for note in report.notes:
        lines.append(f"_{note}_")
        lines.append("")
    for scenario in report.scenarios:
        lines.append(f"## {scenario.scenario_id}: {scenario.title}")
        lines.append("")
        lines.append(f"- **Requirement:** {scenario.requirement_id} ({scenario.source_document})")
        lines.append(f"- **Type:** {scenario.scenario_type}")
        lines.append(f"- **Generated by:** {scenario.generated_by}")
        if scenario.related_gap:
            lines.append(f"- **Related gap:** {scenario.related_gap}")
        lines.append(f"- **Preconditions:** {scenario.preconditions}")
        lines.append("- **Steps:**")
        for step in scenario.steps:
            lines.append(f"  1. {step}")
        lines.append(f"- **Expected result:** {scenario.expected_result}")
        lines.append("")
    return "\n".join(lines) + "\n"


def render_traceability_markdown(matrix: TraceabilityMatrix) -> str:
    lines = [
        "# Requirement traceability matrix",
        "",
        f"- **Rows:** {matrix.row_count}",
        "",
    ]
    for note in matrix.notes:
        lines.append(f"_{note}_")
        lines.append("")
    lines.append("| ID | Source | Requirement | BRD | FSD | User stories | Design | Logic sheet | Test scenarios |")
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for row in matrix.rows:
        lines.append(
            "| "
            + " | ".join(
                [
                    _escape(row.requirement_id),
                    _escape(f"{row.source_kind} / {row.source_document}"),
                    _escape(row.text),
                    _escape(_cell_text(row.brd)),
                    _escape(_cell_text(row.fsd)),
                    _escape(_cell_text(row.user_stories)),
                    _escape(_cell_text(row.design)),
                    _escape(_cell_text(row.logic_sheet)),
                    _escape(_cell_text(row.test_scenarios)),
                ]
            )
            + " |"
        )
    lines.append("")
    return "\n".join(lines) + "\n"


def render_nfr_markdown(report: NfrReport) -> str:
    lines = [
        "# Security and NFR gap analysis",
        "",
        f"- **Covered:** {report.covered_count}",
        f"- **Partial:** {report.partial_count}",
        f"- **Missing:** {report.missing_count}",
        "",
    ]
    for note in report.notes:
        lines.append(f"_{note}_")
        lines.append("")
    for item in report.categories:
        lines.append(f"## {item.category}: {item.status}")
        lines.append("")
        lines.append(f"- **Recommendation:** {item.recommendation}")
        if item.document_references:
            lines.append(f"- **Documents:** {'; '.join(item.document_references)}")
        if item.vague_flags:
            lines.append("- **Vague or unmeasurable:**")
            for flag in item.vague_flags:
                lines.append(f"  - {flag}")
        lines.append("")
        _evidence_md(lines, item.evidence)
    return "\n".join(lines) + "\n"


def quality_dict(report: QualityReport) -> dict:
    return {
        "requirement_count": report.requirement_count,
        "average_overall": report.average_overall,
        "notes": report.notes,
        "scores": [
            {
                "item_id": item.item_id,
                "text": item.text,
                "document": item.document,
                "artifact_kind": item.artifact_kind,
                "location": item.location,
                "item_kind": item.item_kind,
                "overall": item.overall,
                "clarity": _dimension_dict(item.clarity),
                "testability": _dimension_dict(item.testability),
                "completeness": _dimension_dict(item.completeness),
                "atomicity": _dimension_dict(item.atomicity),
                "consistency": _dimension_dict(item.consistency),
                "reasons": item.reasons,
            }
            for item in report.scores
        ],
    }


def test_scenarios_dict(report: TestScenarioReport) -> dict:
    return {
        "generation_mode": report.generation_mode,
        "scenario_count": report.scenario_count,
        "notes": report.notes,
        "scenarios": [
            {
                "scenario_id": scenario.scenario_id,
                "title": scenario.title,
                "requirement_id": scenario.requirement_id,
                "source_document": scenario.source_document,
                "scenario_type": scenario.scenario_type,
                "preconditions": scenario.preconditions,
                "steps": scenario.steps,
                "expected_result": scenario.expected_result,
                "related_gap": scenario.related_gap,
                "generated_by": scenario.generated_by,
            }
            for scenario in report.scenarios
        ],
    }


def traceability_dict(matrix: TraceabilityMatrix) -> dict:
    return {
        "row_count": matrix.row_count,
        "notes": matrix.notes,
        "rows": [
            {
                "requirement_id": row.requirement_id,
                "text": row.text,
                "source_document": row.source_document,
                "source_kind": row.source_kind,
                "source_location": row.source_location,
                "brd": _cell_dict(row.brd),
                "fsd": _cell_dict(row.fsd),
                "user_stories": _cell_dict(row.user_stories),
                "design": _cell_dict(row.design),
                "logic_sheet": _cell_dict(row.logic_sheet),
                "test_scenarios": _cell_dict(row.test_scenarios),
            }
            for row in matrix.rows
        ],
    }


def nfr_dict(report: NfrReport) -> dict:
    return {
        "covered_count": report.covered_count,
        "partial_count": report.partial_count,
        "missing_count": report.missing_count,
        "notes": report.notes,
        "categories": [
            {
                "category_id": item.category_id,
                "category": item.category,
                "status": item.status,
                "document_references": item.document_references,
                "vague_flags": item.vague_flags,
                "recommendation": item.recommendation,
                "evidence": [_evidence_dict(evidence) for evidence in item.evidence],
            }
            for item in report.categories
        ],
    }


def change_impact_dict(report: ChangeImpactReport) -> dict:
    def items(values) -> list[dict]:
        return [
            {
                "kind": item.kind,
                "identifier": item.identifier,
                "text": item.text,
                "document": item.document,
                "location": item.location,
                "reason": item.reason,
            }
            for item in values
        ]

    return {
        "older_document": report.older_document,
        "newer_document": report.newer_document,
        "impact_count": report.impact_count,
        "notes": report.notes,
        "impacts": [
            {
                "change": impact.change,
                "item_id": impact.item_id,
                "older_text": impact.older_text,
                "newer_text": impact.newer_text,
                "source_document": impact.source_document,
                "affected_requirements": items(impact.affected_requirements),
                "affected_documents": items(impact.affected_documents),
                "affected_design_frames": items(impact.affected_design_frames),
                "affected_logic_rules": items(impact.affected_logic_rules),
                "affected_test_scenarios": items(impact.affected_test_scenarios),
                "affected_traceability_rows": items(impact.affected_traceability_rows),
            }
            for impact in report.impacts
        ],
    }


def benchmark_dict(report: BenchmarkReport) -> dict:
    def run_dict(run) -> dict | None:
        if run is None:
            return None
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

    return {
        "project_name": report.project_name,
        "current": run_dict(report.current),
        "previous_runs": [run_dict(run) for run in report.previous_runs],
        "trends": [
            {
                "name": trend.name,
                "current": trend.current,
                "previous": trend.previous,
                "delta": trend.delta,
                "direction": trend.direction,
                "series": trend.series,
            }
            for trend in report.trends
        ],
        "notes": report.notes,
    }


def readiness_dict(report: ReleaseReadinessReport) -> dict:
    return {
        "status": report.status,
        "disclaimer": report.disclaimer,
        "open_gaps_by_severity": report.open_gaps_by_severity,
        "standards_readiness": report.standards_readiness,
        "nfr_coverage": report.nfr_coverage,
        "quality_average": report.quality_average,
        "traceability_coverage": report.traceability_coverage,
        "blocking_items": [
            {
                "source": item.source,
                "severity": item.severity,
                "title": item.title,
                "detail": item.detail,
            }
            for item in report.blocking_items
        ],
        "notes": report.notes,
    }


def render_change_impact_markdown(report: ChangeImpactReport) -> str:
    lines = [
        "# Change impact analysis",
        "",
        f"- **Older document:** {report.older_document or 'none'}",
        f"- **Newer document:** {report.newer_document or 'none'}",
        f"- **Changed requirements:** {report.impact_count}",
        "",
    ]
    for note in report.notes:
        lines.append(f"_{note}_")
        lines.append("")
    for impact in report.impacts:
        title = impact.newer_text or impact.older_text
        lines.append(f"## {impact.change}: {impact.item_id}")
        lines.append("")
        if impact.older_text:
            lines.append(f"- **Older:** {_escape(impact.older_text)}")
        if impact.newer_text:
            lines.append(f"- **Newer:** {_escape(impact.newer_text)}")
        lines.append(f"- **Source document:** {impact.source_document}")
        lines.append("")
        for heading, values in (
            ("Affected requirements", impact.affected_requirements),
            ("Affected documents", impact.affected_documents),
            ("Affected design frames", impact.affected_design_frames),
            ("Affected logic rules", impact.affected_logic_rules),
            ("Affected test scenarios", impact.affected_test_scenarios),
            ("Affected traceability rows", impact.affected_traceability_rows),
        ):
            lines.append(f"### {heading}")
            lines.append("")
            if not values:
                lines.append("_None identified._")
            for item in values:
                location = f" ({item.location})" if item.location else ""
                lines.append(f"- **{item.identifier}** {item.document}{location}: {_escape(item.text)}")
            lines.append("")
        _ = title
    return "\n".join(lines) + "\n"


def render_benchmark_markdown(report: BenchmarkReport) -> str:
    lines = [
        "# Historical project benchmarking",
        "",
        f"- **Project:** {report.project_name}",
        f"- **Earlier runs:** {len(report.previous_runs)}",
        "",
    ]
    for note in report.notes:
        lines.append(f"_{note}_")
        lines.append("")
    lines.append("| Metric | Current | Previous | Delta | Direction |")
    lines.append("|---|---|---|---|---|")
    for trend in report.trends:
        previous = "—" if trend.previous is None else trend.previous
        delta = "—" if trend.delta is None else trend.delta
        lines.append(f"| {trend.name} | {trend.current} | {previous} | {delta} | {trend.direction} |")
    lines.append("")
    return "\n".join(lines) + "\n"


def render_readiness_markdown(report: ReleaseReadinessReport) -> str:
    lines = [
        "# Release readiness dashboard",
        "",
        f"- **Status:** {report.status}",
        f"- **Standards readiness:** {report.standards_readiness}",
        f"- **NFR coverage:** {report.nfr_coverage}",
        f"- **Quality average:** {report.quality_average}",
        f"- **Traceability coverage:** {report.traceability_coverage}",
        "",
        report.disclaimer,
        "",
        "## Open gaps by severity",
        "",
    ]
    for severity, count in report.open_gaps_by_severity.items():
        lines.append(f"- **{severity}:** {count}")
    lines.append("")
    lines.append("## Blocking items")
    lines.append("")
    if not report.blocking_items:
        lines.append("_No blocking items were listed._")
        lines.append("")
    for item in report.blocking_items:
        lines.append(f"- **{item.severity} / {item.source}:** {item.title}. {_escape(item.detail)}")
    lines.append("")
    return "\n".join(lines) + "\n"


def render_cross_document_json(report: CrossDocumentReport) -> str:
    return json.dumps(_cross_dict(report), indent=2)


def render_standards_json(report: StandardsReport) -> str:
    return json.dumps(_standards_dict(report), indent=2)


def _cross_dict(report: CrossDocumentReport) -> dict:
    return {
        "artifacts": report.artifacts,
        "finding_count": report.finding_count,
        "notes": report.notes,
        "findings": [_finding_dict(finding) for finding in report.findings],
    }


def _standards_dict(report: StandardsReport) -> dict:
    return {
        "domain_id": report.domain_id,
        "domain_label": report.domain_label,
        "checklist_name": report.checklist_name,
        "library_version": report.library_version,
        "framework_names": report.framework_names,
        "disclaimer": report.disclaimer,
        "covered_count": report.covered_count,
        "gap_count": report.gap_count,
        "notes": report.notes,
        "results": [_checklist_dict(result) for result in report.results],
    }


def _finding_dict(finding: CrossDocFinding) -> dict:
    return {
        "category": finding.category.value,
        "severity": finding.severity.value,
        "title": finding.title,
        "description": finding.description,
        "recommendation": finding.recommendation,
        "evidence": [_evidence_dict(item) for item in finding.evidence],
    }


def _checklist_dict(result: ChecklistResult) -> dict:
    return {
        "item_id": result.item_id,
        "title": result.title,
        "expectation": result.expectation,
        "covered": result.covered,
        "severity": result.severity.value,
        "recommendation": result.recommendation,
        "status": result.status or ("Addressed" if result.covered else "Not addressed"),
        "framework": result.framework,
        "version": result.version,
        "reference": result.reference,
        "applicability": result.applicability,
        "source_url": result.source_url,
        "assessed_by": result.assessed_by,
        "evidence": [_evidence_dict(item) for item in result.evidence],
    }


def _evidence_dict(item: Evidence) -> dict:
    return {
        "document": item.document,
        "artifact_kind": item.artifact_kind,
        "excerpt": item.excerpt,
        "location": item.location,
    }


def _cross_finding_md(finding: CrossDocFinding) -> list[str]:
    lines = [
        f"### {finding.category.value}: {finding.title}",
        "",
        f"- **Severity:** {finding.severity.value}",
        f"- {finding.description}",
        f"- **Recommendation:** {finding.recommendation}",
        "",
        "Evidence:",
        "",
    ]
    _evidence_md(lines, finding.evidence)
    return lines


def _checklist_gap_md(result: ChecklistResult, checklist_name: str) -> list[str]:
    lines = [
        f"### {result.item_id}: {result.title}",
        "",
        f"- **Library:** {checklist_name}",
        f"- **Framework:** {result.framework} {result.version}",
        f"- **Reference:** {result.reference}",
        f"- **Source:** {result.source_url}",
        f"- **Applicability:** {result.applicability}",
        f"- **Status:** {result.status or 'Not addressed'}",
        f"- **Assessed by:** {result.assessed_by}",
        f"- **Severity:** {result.severity.value}",
        f"- {result.expectation}",
        f"- **Recommendation:** {result.recommendation}",
        "",
    ]
    if result.evidence:
        _evidence_md(lines, result.evidence)
    return lines


def _evidence_md(lines: list[str], evidence: list[Evidence]) -> None:
    if not evidence:
        lines.append("_No supporting excerpt was found in the uploaded set._")
        lines.append("")
        return
    for item in evidence:
        location = f" ({item.location})" if item.location else ""
        lines.append(
            f"- **{item.artifact_kind} / {item.document}**{location}: {_escape(item.excerpt)}"
        )
    lines.append("")


def _escape(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ").strip()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _dimension_dict(score) -> dict:
    return {"name": score.name, "score": score.score, "reasons": score.reasons}


def _cell_dict(cell) -> dict:
    return {
        "status": cell.status,
        "excerpt": cell.excerpt,
        "document": cell.document,
        "location": cell.location,
    }


def _cell_text(cell) -> str:
    parts = [cell.status]
    if cell.document:
        parts.append(cell.document)
    if cell.excerpt:
        parts.append(cell.excerpt)
    return " — ".join(parts)
