"""Smoke tests with realistic DOCX and PDF requirement documents."""

import io
from xml.sax.saxutils import escape

import pytest

from reviewer_agent.artifact_ingest import ingest_bytes
from reviewer_agent.requirement_gap import run_requirement_gap_analysis
from reviewer_agent.requirement_gap_export import render_gap_excel, render_gap_pdf
from reviewer_agent.requirement_gap_models import ArtifactKind

docx = pytest.importorskip("docx")
pypdf = pytest.importorskip("pypdf")
pytest.importorskip("reportlab")
openpyxl = pytest.importorskip("openpyxl")


def _brd_docx() -> bytes:
    document = docx.Document()
    document.add_heading("Claims & Reimbursements Portal – Business Requirements", 0)
    document.add_heading("1. Introduction", 1)
    document.add_paragraph("This document describes the purpose and scope of the new claims portal.")
    document.add_heading("2. Claim Submission", 1)
    document.add_paragraph(
        "BR-101: The system shall allow members & brokers to submit reimbursement claims online. "
        "Each claim must include the invoice date and the amount in the format <CCY> <amount>."
    )
    document.add_paragraph(
        "The claims portal shall reject any single claim where the claimed amount exceeds ₹50,000 "
        "unless a supervisor has approved it.",
        style="List Bullet",
    )
    document.add_paragraph("Supporting invoices may be uploaded as PDF or JPEG files.", style="List Bullet")
    table = document.add_table(rows=3, cols=3)
    rows = [
        ("Req ID", "Requirement", "Priority"),
        ("BR-201", "The system shall acknowledge each claim within 24 hours.", "Must"),
        ("BR-202", "Claims with amount < 500 & no attachments shall be auto-approved.", "Should"),
    ]
    for row, values in zip(table.rows, rows):
        for cell, value in zip(row.cells, values):
            cell.text = value
    document.add_heading("3. Security & Compliance", 1)
    document.add_paragraph("The system shall enforce role-based access control for adjusters and supervisors.")
    document.add_paragraph("The system shall not store bank account numbers in plain text.")
    document.add_paragraph("The system shall encrypt all member data at rest using AES-256.")
    document.add_paragraph("Daily backups of the claims database shall be taken and restore tests run quarterly.")
    document.add_paragraph("The dashboard should be intuitive and easy to use.")
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _fsd_pdf() -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate

    styles = getSampleStyleSheet()

    def footer(canvas, doc):
        canvas.drawString(72, 40, f"Confidential – Claims Portal FSD    Page {doc.page}")

    def h(text):
        return Paragraph(escape(text), styles["Heading2"])

    def p(text):
        return Paragraph(escape(text), styles["BodyText"])

    story = [
        Paragraph("Claims Portal Functional Specification", styles["Title"]),
        h("3.1 Online Claim Intake"),
        p(
            "FS-01 The application shall provide a web form through which members & brokers submit "
            "reimbursement claims online, capturing the invoice date, the claimed amount and the "
            "treatment category selected from a configurable list maintained by operations."
        ),
        p("FS-02 The application shall validate that the claimed amount is > 0 and < 1,000,000."),
        PageBreak(),
        h("3.2 Acknowledgement & Auto-approval"),
        p("FS-03 The system shall acknowledge each claim within 48 hours."),
        p("• Claims with amount < 500 & no attachments shall be auto-approved."),
        p("• The reference field uses the placeholder <claim-id> in notification templates."),
        PageBreak(),
        h("3.3 Access & Audit"),
        p(
            "FS-04 The application shall record every change to a claim in a tamper-evident audit log "
            "that stores the user identifier, the timestamp and the previous and new values."
        ),
        p("FS-05 The application shall encrypt all member data at rest using AES-256."),
    ]
    buffer = io.BytesIO()
    SimpleDocTemplate(buffer, pagesize=A4).build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()


@pytest.fixture(scope="module")
def documents():
    return (
        ingest_bytes(ArtifactKind.BRD, "claims_brd.docx", _brd_docx()),
        ingest_bytes(ArtifactKind.FSD, "claims_fsd.pdf", _fsd_pdf()),
    )


@pytest.fixture(scope="module")
def bundle(documents):
    return run_requirement_gap_analysis(list(documents), domain_id="bfs")


def _find(artifact, needle):
    matches = [item for item in artifact.items if needle in item.text]
    assert len(matches) == 1, [item.text for item in artifact.items]
    return matches[0]


def test_docx_extraction_keeps_ids_sections_and_tables(documents):
    brd, _ = documents
    item = _find(brd, "submit reimbursement claims online")
    assert item.item_id == "BR-101"
    assert item.location == "section 2. Claim Submission"
    assert "members & brokers" in item.text and "<CCY> <amount>" in item.text

    row = _find(brd, "acknowledge each claim")
    assert row.item_id == "BR-201"
    assert row.location == "section 2. Claim Submission"
    assert "< 500 & no attachments" in _find(brd, "auto-approved").text
    assert _find(brd, "AES-256").location == "section 3. Security & Compliance"
    texts = [item.text for item in brd.items]
    assert not any("Req ID" in text for text in texts)
    assert not any("purpose and scope" in text for text in texts)


def test_pdf_extraction_joins_wrapped_lines_and_cites_pages(documents):
    _, fsd = documents
    first = _find(fsd, "web form")
    assert first.item_id == "FS-01"
    assert first.text.endswith("maintained by operations.")
    assert first.location.startswith("page 1")
    assert "3.1 Online Claim Intake" in first.location
    assert _find(fsd, "acknowledge each claim").location.startswith("page 2")
    assert _find(fsd, "<claim-id>").location.startswith("page 2")
    audit = _find(fsd, "audit log")
    assert audit.location.startswith("page 3") and "previous and new values" in audit.text
    assert not any("Confidential" in item.text for item in fsd.items)


def test_findings_cite_real_locations(bundle):
    findings = bundle.cross_document.findings
    conflicts = [f for f in findings if f.category.value == "Conflicting"]
    assert len(conflicts) == 1, [f.description for f in conflicts]
    assert "acknowledge" in conflicts[0].description
    assert any(e.location.startswith("page 2") for e in conflicts[0].evidence)
    for finding in findings:
        for evidence in finding.evidence:
            assert evidence.location
            if evidence.document == "claims_fsd.pdf" and evidence.location not in {"document", "document set", "document structure"}:
                assert evidence.location.startswith("page ")
    status = {r.item_id: r for r in bundle.standards.results}
    assert status["BFS-ISO27001-A.8.24"].status == "Addressed"
    assert status["BFS-ISO27001-A.8.15"].evidence[0].location.startswith("page 3")


def test_exports_preserve_special_characters(bundle):
    workbook = openpyxl.load_workbook(io.BytesIO(render_gap_excel(bundle)))
    cells = [str(c) for row in workbook["Extracted requirements"].iter_rows(values_only=True) for c in row]
    assert any("< 500 & no attachments" in c for c in cells)
    assert any("₹50,000" in c for c in cells)

    reader = pypdf.PdfReader(io.BytesIO(render_gap_pdf(bundle)))
    text = " ".join(" ".join(page.extract_text().split()) for page in reader.pages)
    assert "< 500 & no attachments" in text
    assert "<claim-id>" in text
    assert "members & brokers" in text


def test_excel_export_tolerates_control_characters_and_formulas():
    artifact = ingest_bytes(
        ArtifactKind.BRD, "odd.txt", b"=SUM(A1:A9) must equal the invoice total.\nThe system shall log\x0c every export.\n"
    )
    bundle = run_requirement_gap_analysis([artifact], domain_id="bfs")
    workbook = openpyxl.load_workbook(io.BytesIO(render_gap_excel(bundle)))
    for row in workbook["Extracted requirements"].iter_rows():
        assert all(cell.data_type != "f" for cell in row)
    assert render_gap_pdf(bundle).startswith(b"%PDF-")
