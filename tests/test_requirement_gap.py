import io
from pathlib import Path

from openpyxl import Workbook

from reviewer_agent.advanced_analysis import compare_versions, find_duplicates, find_missing_sections
from reviewer_agent.artifact_ingest import ingest_bytes, ingest_path
from reviewer_agent.cli import main
from reviewer_agent.requirement_gap import load_sample_artifacts, load_sample_versions, run_requirement_gap_analysis
from reviewer_agent.requirement_gap_export import render_gap_excel, render_gap_pdf
from reviewer_agent.requirement_gap_models import ArtifactKind
from reviewer_agent.requirement_gap_report import (
    render_bundle_json,
    render_cross_document_markdown,
    render_standards_markdown,
)
from reviewer_agent.standards_analysis import accept_library_citations
from reviewer_agent.standards_library import load_library
from reviewer_agent.spreadsheet_reader import read_logic_sheet

EXAMPLES = Path(__file__).parent.parent / "examples"
SAMPLE = EXAMPLES / "requirement_gap"


def test_csv_logic_sheet_is_read_as_structured_rules():
    rules = read_logic_sheet("logic_sheet.csv", (SAMPLE / "logic_sheet.csv").read_bytes())
    assert rules[0].rule_id == "R-01"
    assert rules[0].fields["field"] == "password"
    assert rules[0].fields["condition"] == "length < 8"
    assert rules[2].fields["field"] == "daily_transfer_limit"


def test_xlsx_logic_sheet_is_read_as_structured_rules():
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["rule_id", "field", "condition", "outcome"])
    sheet.append(["R-10", "daily_transfer_limit", "amount would exceed 5000", "reject transfer"])
    buffer = io.BytesIO()
    workbook.save(buffer)

    rules = read_logic_sheet("rules.xlsx", buffer.getvalue())
    assert len(rules) == 1
    assert rules[0].rule_id == "R-10"
    assert rules[0].fields["outcome"] == "reject transfer"

    artifact = ingest_bytes(ArtifactKind.LOGIC_SHEET, "rules.xlsx", buffer.getvalue())
    assert artifact.rules[0].fields["field"] == "daily_transfer_limit"
    assert artifact.items[0].item_kind == "rule"


def test_extracted_requirements_are_listed_for_each_sample_document():
    artifacts = load_sample_artifacts(EXAMPLES)
    bundle = run_requirement_gap_analysis(artifacts, domain_id="bfs")
    texts = [item.text for artifact in bundle.artifacts for item in artifact.items]
    assert any("Daily transfer limit is 5000" in text for text in texts)
    assert any(item.item_kind == "rule" for artifact in bundle.artifacts for item in artifact.items)
    assert any(item.item_kind == "label" for artifact in bundle.artifacts for item in artifact.items)
    payload = render_bundle_json(bundle)
    assert "extracted_requirements" in payload
    assert "Password must be at least 8 characters." in payload


def test_duplicate_requirements_are_identified_in_the_brd():
    artifacts = load_sample_artifacts(EXAMPLES)
    findings = find_duplicates(artifacts)
    assert any(finding.category.value == "Duplicate" and "brd.md" in finding.title for finding in findings)
    assert any("Password must be at least 8 characters." in finding.description for finding in findings)


def test_contradictory_limits_and_password_lengths_are_identified():
    bundle = run_requirement_gap_analysis(load_sample_artifacts(EXAMPLES), domain_id="bfs")
    titles = [finding.title for finding in bundle.cross_document.findings if finding.category.value == "Conflicting"]
    assert any("daily transfer limit" in title for title in titles)
    assert any("password length" in title for title in titles)
    evidence_docs = {
        evidence.document
        for finding in bundle.cross_document.findings
        if finding.category.value == "Conflicting"
        for evidence in finding.evidence
    }
    assert "fsd.md" in evidence_docs
    assert "user_stories.md" in evidence_docs


def test_missing_sections_are_detected_for_brd_and_fsd():
    findings = find_missing_sections(load_sample_artifacts(EXAMPLES))
    titles = [finding.title for finding in findings]
    assert any("BRD is missing a scope section" in title for title in titles)
    assert any("FSD is missing an external interfaces section" in title for title in titles)
    assert all(finding.evidence[0].document for finding in findings)


def test_version_comparison_shows_added_and_changed_requirements():
    older, newer = load_sample_versions(EXAMPLES)
    comparison = compare_versions(older, newer)
    assert any("email notification" in change.newer_text for change in comparison.added)
    assert any(
        change.older_text == "Daily transfer limit is 3000." and change.newer_text == "Daily transfer limit is 5000."
        for change in comparison.changed
    )
    assert comparison.unchanged_count >= 1


def test_requirement_mentioned_in_one_document_but_missing_in_another():
    bundle = run_requirement_gap_analysis(load_sample_artifacts(EXAMPLES), domain_id="bfs")
    missing = [
        finding
        for finding in bundle.cross_document.findings
        if finding.category.value in {"Missing", "Partial"}
    ]
    assert any("email notification" in finding.description for finding in missing)
    assert any("Forgot password" in finding.title for finding in missing)
    assert any(finding.evidence[0].document == "brd.md" for finding in missing)


def test_standards_library_entries_have_required_fields_and_five_domains():
    library = load_library()
    assert [domain.domain_id for domain in library.domains] == [
        "bfs",
        "insurance",
        "retail",
        "life_science",
        "cms",
    ]
    for domain in library.domains:
        for framework in domain.frameworks:
            for entry in framework.entries:
                assert entry.id and entry.framework and entry.version
                assert entry.reference and entry.requirement and entry.applicability and entry.source_url


def test_domain_checklist_changes_with_the_selected_domain():
    artifacts = load_sample_artifacts(EXAMPLES)
    bfs = run_requirement_gap_analysis(artifacts, domain_id="bfs")
    cms = run_requirement_gap_analysis(artifacts, domain_id="cms")
    assert bfs.standards.checklist_name == "Standards library 2026.12.29.2: BFS"
    assert cms.standards.checklist_name == "Standards library 2026.12.29.2: CMS"
    assert {item.item_id for item in bfs.standards.results} != {item.item_id for item in cms.standards.results}
    assert all(item.item_id.startswith("BFS-ISO27001-") for item in bfs.standards.results)
    assert "not a compliance certification" in bfs.standards.disclaimer.lower()


def test_applicable_frameworks_are_assessed_only_when_selected():
    artifacts = load_sample_artifacts(EXAMPLES)
    core = run_requirement_gap_analysis(artifacts, domain_id="bfs")
    with_pci = run_requirement_gap_analysis(artifacts, domain_id="bfs", framework_ids=["pci-dss", "rbi-dpsc"])
    assert all(not item.item_id.startswith("BFS-PCI-") for item in core.standards.results)
    assert any(item.item_id.startswith("BFS-PCI-") for item in with_pci.standards.results)
    assert any(item.item_id.startswith("BFS-RBI-") for item in with_pci.standards.results)


def test_llm_citations_keep_only_selected_library_ids():
    allowed = {"BFS-ISO27001-A.8.24"}
    assert accept_library_citations(["BFS-ISO27001-A.8.24", "INVENTED-CLAUSE-9"], allowed) == ["BFS-ISO27001-A.8.24"]


def test_sample_gap_report_flags_missing_partial_ambiguous_and_conflicting():
    bundle = run_requirement_gap_analysis(load_sample_artifacts(EXAMPLES), domain_id="bfs")
    categories = {finding.category.value for finding in bundle.cross_document.findings}
    assert {"Missing", "Partial", "Ambiguous", "Conflicting"} <= categories
    ambiguous = [finding for finding in bundle.cross_document.findings if finding.category.value == "Ambiguous"]
    assert any("fast" in finding.description for finding in ambiguous)
    assert any(evidence.location for finding in bundle.cross_document.findings for evidence in finding.evidence)


def test_cross_document_checks_include_non_functional_requirements():
    bundle = run_requirement_gap_analysis(load_sample_artifacts(EXAMPLES), domain_id="bfs")
    missing = [
        finding
        for finding in bundle.cross_document.findings
        if finding.category.value in {"Missing", "Partial"}
    ]
    assert any("non-functional" in finding.title.lower() or "plain text" in finding.description for finding in missing)
    assert any("encrypted" in finding.description or "Chrome" in finding.description for finding in missing)


def test_reports_render_library_ids_and_excel_and_pdf_exports():
    bundle = run_requirement_gap_analysis(load_sample_artifacts(EXAMPLES), domain_id="bfs")
    report_1 = render_cross_document_markdown(bundle.cross_document)
    report_2 = render_standards_markdown(bundle.standards)
    assert report_1.startswith("# Report 1")
    assert "Missing" in report_1
    assert "Duplicate" in report_1
    assert "section Customer Login" in report_1 or any(
        "section" in evidence.location for finding in bundle.cross_document.findings for evidence in finding.evidence
    )
    assert report_2.startswith("# Report 2")
    assert "Standards library 2026.12.29.2: BFS" in report_2
    assert "BFS-ISO27001-A.8.24" in report_2
    assert "compliance certification" in report_2
    assert "GEN-01" not in report_2
    workbook = render_gap_excel(bundle)
    assert workbook[:2] == b"PK"
    pdf = render_gap_pdf(bundle)
    assert pdf.startswith(b"%PDF-")


def test_pdf_requirement_cites_the_page_number(tmp_path):
    from reportlab.pdfgen import canvas

    pdf_path = tmp_path / "brd.pdf"
    document = canvas.Canvas(str(pdf_path))
    document.drawString(72, 720, "Customer Login")
    document.drawString(72, 700, "Password must be at least 8 characters.")
    document.showPage()
    document.drawString(72, 720, "Funds Transfer")
    document.drawString(72, 700, "Daily transfer limit is 5000.")
    document.save()

    artifact = ingest_path(ArtifactKind.BRD, pdf_path)
    locations = {item.text: item.location for item in artifact.items}
    assert any(location.startswith("page 2") for text, location in locations.items() if "5000" in text)


def test_design_json_and_png_extract_visible_labels():
    design = ingest_path(ArtifactKind.DESIGN, SAMPLE / "design_export.json")
    labels = {item.text for item in design.items}
    assert "Forgot password" in labels
    assert "Sign in" in labels
    assert any(item.location == "frame Login" for item in design.items if item.text == "Forgot password")

    image = ingest_path(ArtifactKind.DESIGN, SAMPLE / "design_screen.png")
    image_text = image.text.lower()
    assert "password" in image_text
    assert "forgot" in image_text


def test_cli_requirement_gaps_sample_and_versions(tmp_path):
    exit_code = main(
        [
            "requirement-gaps",
            "--sample",
            "--sample-versions",
            "--domain",
            "bfs",
            "--output-dir",
            str(tmp_path),
        ]
    )
    assert exit_code == 0
    report_1 = (tmp_path / "report-1-document-gaps.md").read_text(encoding="utf-8")
    report_2 = (tmp_path / "report-2-standards-readiness.md").read_text(encoding="utf-8")
    extracted = (tmp_path / "extracted-requirements.md").read_text(encoding="utf-8")
    versions = (tmp_path / "version-comparison.md").read_text(encoding="utf-8")
    assert "Report 1" in report_1
    assert "Standards library 2026.12.29.2: BFS" in report_2
    assert (tmp_path / "requirement-gaps.xlsx").read_bytes()[:2] == b"PK"
    assert (tmp_path / "requirement-gaps.pdf").read_bytes().startswith(b"%PDF-")
    assert "Extracted requirements" in extracted
    assert "Daily transfer limit is 3000." in versions
    assert "Daily transfer limit is 5000." in versions
    assert "brd_v1.md" not in report_1


def test_report_1_needs_two_artifacts_but_report_2_can_run_on_one():
    brd = ingest_path(ArtifactKind.BRD, SAMPLE / "brd.md")
    bundle = run_requirement_gap_analysis([brd], domain_id="insurance")
    categories = {finding.category.value for finding in bundle.cross_document.findings}
    assert "Missing" not in categories
    assert "Duplicate" in categories
    assert any("at least two" in note for note in bundle.cross_document.notes)
    assert bundle.standards.checklist_name == "Standards library 2026.12.29.2: Insurance"
    assert bundle.standards.results


def test_repeated_statement_does_not_duplicate_a_conflict():
    bundle = run_requirement_gap_analysis(load_sample_artifacts(EXAMPLES), domain_id="bfs")
    conflicts = [
        finding.title
        for finding in bundle.cross_document.findings
        if finding.category.value == "Conflicting"
        and any("characters" in evidence.excerpt for evidence in finding.evidence)
    ]
    assert conflicts == ["Conflicting minimum password length"]
