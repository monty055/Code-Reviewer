"""Export a requirement-gap run as Excel or PDF."""

from __future__ import annotations

import io
import re
from xml.sax.saxutils import escape

from .advanced_analysis import extracted_requirement_list
from .requirement_gap_models import RequirementGapBundle

_ILLEGAL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
# The built-in PDF fonts cover Windows-1252 only.
_PDF_SUBSTITUTES = str.maketrans(
    {"₹": "INR ", "≤": "<=", "≥": ">=", "→": "->", "←": "<-", "✓": "yes", "✔": "yes", "✗": "no", "‑": "-", "−": "-", "●": "•", "▪": "•"}
)


class GapExportError(RuntimeError):
    """Raised when an export dependency is missing or export fails."""


def _clean(value) -> str:
    return _ILLEGAL_RE.sub(" ", str(value if value is not None else ""))


def render_gap_excel(bundle: RequirementGapBundle) -> bytes:
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError as exc:
        raise GapExportError(
            'Exporting to Excel requires openpyxl. Install it with: pip install -e ".[export]"'
        ) from exc

    workbook = Workbook()
    workbook.remove(workbook.active)

    def sheet(title: str, header: list[str], rows: list[list], widths: list[int]) -> None:
        ws = workbook.create_sheet(title)
        for r, row in enumerate([header, *rows], start=1):
            for c, value in enumerate(row, start=1):
                cell = ws.cell(row=r, column=c, value=_clean(value)[:32000])
                cell.data_type = "s"  # never treat document text as a formula
                cell.alignment = Alignment(wrap_text=True, vertical="top")
                if r == 1:
                    cell.font = Font(bold=True, color="FFFFFF")
                    cell.fill = PatternFill("solid", fgColor="33415C")
        for c, width in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(c)].width = width
        ws.freeze_panes = "A2"
        if rows and len(header) > 2:
            ws.auto_filter.ref = ws.dimensions

    standards = bundle.standards
    cross = bundle.cross_document
    summary = [
        ["Domain", bundle.domain_label],
        ["Library", standards.checklist_name],
        ["Library version", standards.library_version],
        ["Frameworks", ", ".join(standards.framework_names)],
        ["Analysis mode", bundle.analysis_mode],
        ["Addressed entries", standards.covered_count],
        ["Gaps", standards.gap_count],
        ["Disclaimer", standards.disclaimer],
        ["Artifacts", ", ".join(artifact.filename for artifact in bundle.artifacts)],
    ]
    notes = [*bundle.notes, *(cross.notes if cross else []), *standards.notes]
    summary += [["Note", note] for note in notes]
    sheet("Summary", ["Field", "Value"], summary, [22, 100])

    sheet(
        "Extracted requirements",
        ["Document", "Type", "ID", "Location", "Text"],
        [[r["document"], r["artifact_kind"], r["item_id"], r["location"], r["text"]] for r in extracted_requirement_list(bundle.artifacts)],
        [24, 14, 12, 32, 90],
    )
    sheet(
        "Document gaps",
        ["Category", "Severity", "Title", "Description", "Recommendation", "Evidence"],
        [
            [f.category.value, f.severity.value, f.title, f.description, f.recommendation, _evidence_text(f.evidence)]
            for f in (cross.findings if cross else [])
        ],
        [16, 10, 36, 60, 40, 70],
    )
    sheet(
        "Standards checklist",
        ["ID", "Framework", "Version", "Reference", "Title", "Status", "Requirement", "Recommendation", "Evidence", "Assessed by", "Applicability", "Source"],
        [
            [r.item_id, r.framework, r.version, r.reference, r.title, r.status, r.expectation, r.recommendation,
             _evidence_text(r.evidence), r.assessed_by, r.applicability, r.source_url]
            for r in standards.results
        ],
        [24, 22, 14, 28, 26, 14, 55, 45, 60, 12, 40, 40],
    )

    if bundle.version_comparison:
        comparison = bundle.version_comparison
        sheet(
            "Version comparison",
            ["Change", "Older", "Newer", "Older location", "Newer location"],
            [
                [c.change, c.older_text, c.newer_text, c.older_location, c.newer_location]
                for c in comparison.added + comparison.removed + comparison.changed
            ],
            [12, 60, 60, 30, 30],
        )

    if bundle.quality:
        sheet(
            "Quality scores",
            ["Document", "ID", "Overall", "Clarity", "Testability", "Completeness", "Atomicity", "Consistency", "Requirement", "Reasons"],
            [
                [
                    item.document, item.item_id, item.overall, item.clarity.score, item.testability.score,
                    item.completeness.score, item.atomicity.score, item.consistency.score, item.text,
                    " | ".join(item.reasons),
                ]
                for item in bundle.quality.scores
            ],
            [22, 12, 10, 10, 12, 14, 12, 12, 70, 70],
        )
    if bundle.test_scenarios:
        sheet(
            "Test scenarios",
            ["ID", "Type", "Requirement", "Document", "Title", "Steps", "Expected result", "Related gap", "Generated by"],
            [
                [
                    scenario.scenario_id, scenario.scenario_type, scenario.requirement_id, scenario.source_document,
                    scenario.title, " | ".join(scenario.steps), scenario.expected_result, scenario.related_gap,
                    scenario.generated_by,
                ]
                for scenario in bundle.test_scenarios.scenarios
            ],
            [12, 12, 14, 22, 40, 60, 50, 36, 14],
        )
    if bundle.traceability:
        sheet(
            "Traceability matrix",
            ["ID", "Source", "Requirement", "BRD", "FSD", "User stories", "Design", "Logic sheet", "Test scenarios"],
            [
                [
                    row.requirement_id,
                    f"{row.source_kind} / {row.source_document}",
                    row.text,
                    _cell_export(row.brd),
                    _cell_export(row.fsd),
                    _cell_export(row.user_stories),
                    _cell_export(row.design),
                    _cell_export(row.logic_sheet),
                    _cell_export(row.test_scenarios),
                ]
                for row in bundle.traceability.rows
            ],
            [12, 24, 50, 36, 36, 36, 36, 36, 28],
        )
    if bundle.nfr:
        sheet(
            "Security and NFR",
            ["Category", "Status", "Documents", "Vague or unmeasurable", "Recommendation", "Evidence"],
            [
                [
                    item.category, item.status, "; ".join(item.document_references),
                    " | ".join(item.vague_flags), item.recommendation, _evidence_text(item.evidence),
                ]
                for item in bundle.nfr.categories
            ],
            [32, 12, 40, 50, 50, 70],
        )
    if bundle.change_impact:
        sheet(
            "Change impact",
            ["Change", "ID", "Older", "Newer", "Documents", "Requirements", "Design frames", "Logic rules", "Test scenarios", "Traceability rows"],
            [
                [
                    impact.change,
                    impact.item_id,
                    impact.older_text,
                    impact.newer_text,
                    "; ".join(item.identifier for item in impact.affected_documents),
                    "; ".join(item.identifier for item in impact.affected_requirements),
                    "; ".join(item.identifier for item in impact.affected_design_frames),
                    "; ".join(item.identifier for item in impact.affected_logic_rules),
                    "; ".join(item.identifier for item in impact.affected_test_scenarios),
                    "; ".join(item.identifier for item in impact.affected_traceability_rows),
                ]
                for impact in bundle.change_impact.impacts
            ],
            [12, 12, 40, 40, 28, 28, 24, 24, 24, 24],
        )
    if bundle.readiness:
        sheet(
            "Release readiness",
            ["Field", "Value"],
            [
                ["Status", bundle.readiness.status],
                ["Disclaimer", bundle.readiness.disclaimer],
                ["High gaps", bundle.readiness.open_gaps_by_severity.get("High", 0)],
                ["Medium gaps", bundle.readiness.open_gaps_by_severity.get("Medium", 0)],
                ["Low gaps", bundle.readiness.open_gaps_by_severity.get("Low", 0)],
                ["Standards readiness", bundle.readiness.standards_readiness],
                ["NFR coverage", bundle.readiness.nfr_coverage],
                ["Quality average", bundle.readiness.quality_average],
                ["Traceability coverage", bundle.readiness.traceability_coverage],
                *[
                    ["Blocking item", f"{item.severity} / {item.source}: {item.title}"]
                    for item in bundle.readiness.blocking_items
                ],
            ],
            [24, 100],
        )

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _pdf_text(text) -> str:
    text = _clean(text).translate(_PDF_SUBSTITUTES)
    text = text.encode("cp1252", errors="replace").decode("cp1252")
    return escape(text).replace("\n", "<br/>")


def render_gap_pdf(bundle: RequirementGapBundle) -> bytes:
    try:
        from reportlab.lib.pagesizes import letter
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer
    except ImportError as exc:
        raise GapExportError(
            'Exporting to PDF requires reportlab. Install it with: pip install -e ".[export]"'
        ) from exc

    styles = getSampleStyleSheet()
    body = styles["BodyText"]
    body.fontSize = 9
    body.leading = 12
    heading = styles["Heading2"]

    def para(text: str, label: str = "") -> Paragraph:
        prefix = f"<b>{_pdf_text(label)}</b> " if label else ""
        return Paragraph(prefix + _pdf_text(text), body)

    standards = bundle.standards
    cross = bundle.cross_document
    story = [
        Paragraph("Requirement gap report", styles["Heading1"]),
        para(bundle.domain_label, "Domain:"),
        para(standards.checklist_name, "Library:"),
        para(", ".join(standards.framework_names), "Frameworks:"),
        para(", ".join(a.filename for a in bundle.artifacts), "Artifacts:"),
        para(standards.disclaimer),
        Spacer(1, 8),
        Paragraph("Report 1: Document gaps", heading),
    ]
    for note in cross.notes if cross else []:
        story.append(para(note))
    if cross and cross.findings:
        for f in cross.findings:
            story.append(para(f.description, f"{f.category.value} / {f.severity.value}: {f.title}."))
            story.append(para(f.recommendation, "Recommendation:"))
            story.append(para(_evidence_text(f.evidence), "Evidence:"))
            story.append(Spacer(1, 4))
    elif not (cross and cross.notes):
        story.append(para("No document gaps were identified."))

    story.append(Paragraph("Report 2: Standards readiness assessment", heading))
    story.append(para(f"{standards.covered_count} addressed, {standards.gap_count} gap(s). This is not a compliance certification."))
    for note in [*bundle.notes, *standards.notes]:
        story.append(para(note))
    for r in standards.results:
        story.append(para(f"{r.framework} {r.version}, {r.reference}: {r.expectation}", f"{r.item_id} [{r.status}] {r.title}."))
        story.append(para(r.recommendation, "Recommendation:"))
        if r.evidence:
            story.append(para(_evidence_text(r.evidence), "Evidence:"))
        story.append(Spacer(1, 4))

    if bundle.version_comparison:
        comparison = bundle.version_comparison
        story.append(Paragraph("Version comparison", heading))
        story.append(para(f"{comparison.older_document} to {comparison.newer_document}"))
        for c in comparison.added:
            story.append(para(f"{c.newer_text} ({c.newer_location})", "Added:"))
        for c in comparison.removed:
            story.append(para(f"{c.older_text} ({c.older_location})", "Removed:"))
        for c in comparison.changed:
            story.append(para(f"'{c.older_text}' ({c.older_location}) became '{c.newer_text}' ({c.newer_location})", "Changed:"))

    if bundle.quality:
        story.append(Paragraph("Requirement quality scores", heading))
        story.append(para(f"{bundle.quality.requirement_count} requirement(s), average overall {bundle.quality.average_overall}."))
        for item in bundle.quality.scores:
            story.append(para(item.text, f"{item.item_id} [{item.overall}] {item.document}."))
            story.append(para(" ".join(item.reasons)))
            story.append(Spacer(1, 3))

    if bundle.test_scenarios:
        story.append(Paragraph("Draft test scenarios", heading))
        story.append(para(f"{bundle.test_scenarios.scenario_count} scenario(s), generated by {bundle.test_scenarios.generation_mode}."))
        for scenario in bundle.test_scenarios.scenarios:
            story.append(para(scenario.expected_result, f"{scenario.scenario_id} [{scenario.scenario_type}] {scenario.title}."))
            story.append(para(" ".join(scenario.steps), "Steps:"))
            story.append(Spacer(1, 3))

    if bundle.traceability:
        story.append(Paragraph("Requirement traceability matrix", heading))
        for row in bundle.traceability.rows:
            story.append(para(row.text, f"{row.requirement_id} from {row.source_document}."))
            story.append(para(
                f"BRD: {_cell_export(row.brd)}; FSD: {_cell_export(row.fsd)}; "
                f"User stories: {_cell_export(row.user_stories)}; Design: {_cell_export(row.design)}; "
                f"Logic sheet: {_cell_export(row.logic_sheet)}; Test scenarios: {_cell_export(row.test_scenarios)}"
            ))
            story.append(Spacer(1, 3))

    if bundle.nfr:
        story.append(Paragraph("Security and NFR gap analysis", heading))
        story.append(para(
            f"{bundle.nfr.covered_count} covered, {bundle.nfr.partial_count} partial, {bundle.nfr.missing_count} missing."
        ))
        for item in bundle.nfr.categories:
            story.append(para(item.recommendation, f"{item.category} [{item.status}]."))
            if item.vague_flags:
                story.append(para("; ".join(item.vague_flags), "Vague or unmeasurable:"))
            if item.evidence:
                story.append(para(_evidence_text(item.evidence), "Evidence:"))
            story.append(Spacer(1, 3))

    if bundle.change_impact:
        story.append(Paragraph("Change impact analysis", heading))
        story.append(para(
            f"{bundle.change_impact.older_document} to {bundle.change_impact.newer_document}: "
            f"{bundle.change_impact.impact_count} changed requirement(s)."
        ))
        for impact in bundle.change_impact.impacts:
            story.append(para(impact.newer_text or impact.older_text, f"{impact.change} {impact.item_id}."))
            story.append(para(
                "Documents: " + ", ".join(item.identifier for item in impact.affected_documents) + ". "
                "Design frames: " + ", ".join(item.identifier for item in impact.affected_design_frames) + ". "
                "Logic rules: " + ", ".join(item.identifier for item in impact.affected_logic_rules) + ". "
                "Test scenarios: " + ", ".join(item.identifier for item in impact.affected_test_scenarios) + "."
            ))
            story.append(Spacer(1, 3))

    if bundle.readiness:
        story.append(Paragraph("Release readiness dashboard", heading))
        story.append(para(bundle.readiness.disclaimer))
        story.append(para(bundle.readiness.status, "Status:"))
        story.append(para(
            f"High {bundle.readiness.open_gaps_by_severity.get('High', 0)}, "
            f"Medium {bundle.readiness.open_gaps_by_severity.get('Medium', 0)}, "
            f"Low {bundle.readiness.open_gaps_by_severity.get('Low', 0)}. "
            f"Standards {bundle.readiness.standards_readiness}, NFR {bundle.readiness.nfr_coverage}, "
            f"quality {bundle.readiness.quality_average}, traceability {bundle.readiness.traceability_coverage}."
        ))
        for item in bundle.readiness.blocking_items:
            story.append(para(item.detail, f"{item.severity} / {item.source}: {item.title}."))

    story.append(Paragraph("Appendix: Extracted requirements", heading))
    for row in extracted_requirement_list(bundle.artifacts):
        story.append(para(row["text"], f"{row['item_id']} - {row['document']} ({row['location']}):"))

    buffer = io.BytesIO()
    SimpleDocTemplate(buffer, pagesize=letter, title="Requirement gap report").build(story)
    return buffer.getvalue()


def _cell_export(cell) -> str:
    parts = [cell.status]
    if cell.document:
        parts.append(cell.document)
    if cell.location:
        parts.append(cell.location)
    if cell.excerpt:
        parts.append(cell.excerpt)
    return " | ".join(parts)


def _evidence_text(evidence) -> str:
    parts = []
    for item in evidence:
        location = f" ({item.location})" if item.location else ""
        parts.append(f"{item.document}{location}: {item.excerpt}")
    return "\n".join(parts)
