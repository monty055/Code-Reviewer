"""Render the requirement-gap reports as Markdown or JSON."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from .advanced_analysis import extracted_requirement_list
from .requirement_gap_models import (
    ChecklistResult,
    CrossDocFinding,
    CrossDocumentReport,
    Evidence,
    NfrCategoryResult,
    NfrReport,
    RequirementGapBundle,
    StandardsReport,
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
            _evidence_md(lines, result.evidence)
    return "\n".join(lines) + "\n"


def render_nfr_markdown(report: NfrReport) -> str:
    lines = [
        "# Report 3 — Non-functional requirement gap analysis",
        "",
        f"- **Generated:** {_now()}",
        f"- **Covered:** {report.covered_count}",
        f"- **Partial:** {report.partial_count}",
        f"- **Missing:** {report.missing_count}",
        "",
        "Each category is marked Covered, Partial, or Missing. "
        "Evidence cites the source documents. Vague or unmeasurable statements are flagged.",
        "",
    ]
    for note in report.notes:
        lines.append(f"_{note}_")
        lines.append("")

    lines.append("| ID | Category | Status |")
    lines.append("|---|---|---|")
    for result in report.categories:
        lines.append(f"| {result.category_id} | {_escape(result.category)} | {result.status.value} |")
    lines.append("")

    for result in report.categories:
        lines.extend(_nfr_category_md(result))
    return "\n".join(lines) + "\n"


def render_nfr_json(report: NfrReport) -> str:
    return json.dumps(_nfr_dict(report), indent=2)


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
    lines.append("| Document | Type | ID | Extracted text |")
    lines.append("|---|---|---|---|")
    for row in rows:
        lines.append(
            f"| {_escape(row['document'])} | {_escape(row['artifact_kind'])} | "
            f"{_escape(row['item_id'])} | {_escape(row['text'])} |"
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


def _nfr_dict(report: NfrReport) -> dict:
    return {
        "covered_count": report.covered_count,
        "partial_count": report.partial_count,
        "missing_count": report.missing_count,
        "notes": report.notes,
        "categories": [_nfr_category_dict(result) for result in report.categories],
    }


def _nfr_category_dict(result: NfrCategoryResult) -> dict:
    return {
        "category_id": result.category_id,
        "category": result.category,
        "status": result.status.value,
        "recommendation": result.recommendation,
        "evidence": [_evidence_dict(item) for item in result.evidence],
        "vague_statements": [_evidence_dict(item) for item in result.vague_statements],
    }


def _nfr_category_md(result: NfrCategoryResult) -> list[str]:
    lines = [
        f"## {result.category_id}: {result.category}",
        "",
        f"- **Status:** {result.status.value}",
        f"- **Recommendation:** {result.recommendation}",
        "",
        "Evidence:",
        "",
    ]
    _evidence_md(lines, result.evidence)
    lines.append("Vague or unmeasurable statements:")
    lines.append("")
    if result.vague_statements:
        _evidence_md(lines, result.vague_statements)
    else:
        lines.append("_None flagged._")
        lines.append("")
    return lines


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
    return [
        f"### {result.item_id}: {result.title}",
        "",
        f"- **Library:** {checklist_name}",
        f"- **Framework:** {result.framework} {result.version}",
        f"- **Reference:** {result.reference}",
        f"- **Source:** {result.source_url}",
        f"- **Applicability:** {result.applicability}",
        f"- **Status:** {result.status or 'Not addressed'}",
        f"- **Severity:** {result.severity.value}",
        f"- {result.expectation}",
        f"- **Recommendation:** {result.recommendation}",
        "",
    ]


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
