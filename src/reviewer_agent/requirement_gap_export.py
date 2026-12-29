"""Export a requirement-gap run as Excel or PDF."""

from __future__ import annotations

import io
from xml.sax.saxutils import escape

from .advanced_analysis import extracted_requirement_list
from .requirement_gap_models import RequirementGapBundle


class GapExportError(RuntimeError):
    """Raised when an export dependency is missing or export fails."""


def render_gap_excel(bundle: RequirementGapBundle) -> bytes:
    try:
        from openpyxl import Workbook
    except ImportError as exc:
        raise GapExportError(
            'Exporting to Excel requires openpyxl. Install it with: pip install -e ".[sheets]"'
        ) from exc

    workbook = Workbook()
    summary = workbook.active
    summary.title = "Summary"
    summary.append(["Field", "Value"])
    summary.append(["Domain", bundle.domain_label])
    summary.append(["Library", bundle.standards.checklist_name])
    summary.append(["Library version", bundle.standards.library_version])
    summary.append(["Frameworks", ", ".join(bundle.standards.framework_names)])
    summary.append(["Disclaimer", bundle.standards.disclaimer])
    summary.append(["Artifacts", ", ".join(artifact.filename for artifact in bundle.artifacts)])

    extracted = workbook.create_sheet("Extracted requirements")
    extracted.append(["Document", "Type", "ID", "Location", "Text"])
    for row in extracted_requirement_list(bundle.artifacts):
        extracted.append([row["document"], row["artifact_kind"], row["item_id"], row["location"], row["text"]])

    gaps = workbook.create_sheet("Document gaps")
    gaps.append(["Category", "Severity", "Title", "Description", "Recommendation", "Evidence"])
    if bundle.cross_document:
        for finding in bundle.cross_document.findings:
            gaps.append(
                [
                    finding.category.value,
                    finding.severity.value,
                    finding.title,
                    finding.description,
                    finding.recommendation,
                    _evidence_text(finding.evidence),
                ]
            )

    checklist = workbook.create_sheet("Standards checklist")
    checklist.append(
        ["ID", "Framework", "Version", "Reference", "Status", "Requirement", "Applicability", "Source", "Evidence"]
    )
    for result in bundle.standards.results:
        checklist.append(
            [
                result.item_id,
                result.framework,
                result.version,
                result.reference,
                result.status,
                result.expectation,
                result.applicability,
                result.source_url,
                _evidence_text(result.evidence),
            ]
        )

    if bundle.version_comparison:
        versions = workbook.create_sheet("Version comparison")
        versions.append(["Change", "Older", "Newer", "Older location", "Newer location"])
        comparison = bundle.version_comparison
        for change in comparison.added + comparison.removed + comparison.changed:
            versions.append(
                [
                    change.change,
                    change.older_text,
                    change.newer_text,
                    change.older_location,
                    change.newer_location,
                ]
            )

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def render_gap_pdf(bundle: RequirementGapBundle) -> bytes:
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import letter
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer
    except ImportError as exc:
        raise GapExportError(
            'Exporting to PDF requires reportlab. Install it with: pip install -e ".[export]"'
        ) from exc

    styles = getSampleStyleSheet()
    body = styles["BodyText"]
    body.fontSize = 8
    heading = styles["Heading2"]

    def para(text: str, style=body) -> Paragraph:
        return Paragraph(escape(text or "").replace("\n", "<br/>"), style)

    story = [
        Paragraph("Requirement gap report", styles["Heading1"]),
        para(f"Domain: {bundle.domain_label}"),
        para(f"Library: {bundle.standards.checklist_name}"),
        para(bundle.standards.disclaimer),
        Spacer(1, 8),
        Paragraph("Extracted requirements", heading),
    ]
    for row in extracted_requirement_list(bundle.artifacts):
        story.append(para(f"{row['document']} ({row['location']}): {row['text']}"))

    story.append(Paragraph("Document gaps", heading))
    if bundle.cross_document and bundle.cross_document.findings:
        for finding in bundle.cross_document.findings:
            story.append(
                para(
                    f"{finding.category.value} / {finding.severity.value}: {finding.title}. "
                    f"{finding.description} Evidence: {_evidence_text(finding.evidence)}"
                )
            )
    else:
        story.append(para("No document gaps were identified."))

    story.append(Paragraph("Standards readiness assessment", heading))
    story.append(para("This is not a compliance certification."))
    for result in bundle.standards.results:
        story.append(
            para(
                f"{result.item_id} [{result.status}] {result.framework} {result.version} "
                f"{result.reference}: {result.expectation} Evidence: {_evidence_text(result.evidence)}"
            )
        )

    if bundle.version_comparison:
        story.append(Paragraph("Version comparison", heading))
        comparison = bundle.version_comparison
        story.append(para(f"{comparison.older_document} to {comparison.newer_document}"))
        for change in comparison.added + comparison.removed + comparison.changed:
            story.append(
                para(
                    f"{change.change}: older '{change.older_text}' ({change.older_location}); "
                    f"newer '{change.newer_text}' ({change.newer_location})"
                )
            )

    buffer = io.BytesIO()
    document = SimpleDocTemplate(buffer, pagesize=letter, title="Requirement gap report")
    document.build(story)
    return buffer.getvalue()


def _evidence_text(evidence) -> str:
    parts = []
    for item in evidence:
        location = f" ({item.location})" if item.location else ""
        parts.append(f"{item.document}{location}: {item.excerpt}")
    return " | ".join(parts)
