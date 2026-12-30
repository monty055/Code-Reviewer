import io
import json
from pathlib import Path

from openpyxl import load_workbook

from reviewer_agent.cli import main
from reviewer_agent.nfr_analysis import NFR_CATEGORIES, analyze_nfr_gaps
from reviewer_agent.quality_scoring import score_requirements
from reviewer_agent.requirement_gap import load_sample_artifacts, run_requirement_gap_analysis
from reviewer_agent.requirement_gap_export import render_gap_excel, render_gap_pdf
from reviewer_agent.requirement_gap_models import ArtifactKind
from reviewer_agent.requirement_gap_report import render_bundle_json
from reviewer_agent.test_scenarios import generate_test_scenarios
from reviewer_agent.traceability import build_traceability_matrix
from reviewer_agent.artifact_ingest import ingest_bytes

EXAMPLES = Path(__file__).parent.parent / "examples"


def _sample_bundle():
    return run_requirement_gap_analysis(load_sample_artifacts(EXAMPLES), domain_id="bfs")


def test_quality_scores_cover_each_extracted_requirement_with_reasons():
    bundle = _sample_bundle()
    assert bundle.quality is not None
    assert bundle.quality.requirement_count >= 10
    scored_texts = {item.text for item in bundle.quality.scores}
    assert "Password must be at least 8 characters." in scored_texts
    vague = next(item for item in bundle.quality.scores if "fast and user-friendly" in item.text)
    precise = next(item for item in bundle.quality.scores if item.text == "Password must be at least 8 characters.")
    assert vague.testability.score < precise.testability.score
    assert vague.clarity.score < precise.clarity.score
    assert vague.reasons
    assert all(0 <= item.overall <= 100 for item in bundle.quality.scores)
    conflicted = [
        item
        for item in bundle.quality.scores
        if "Daily transfer limit is" in item.text and item.consistency.score < 100
    ]
    assert conflicted
    assert bundle.quality.average_overall > 0


def test_heuristic_test_scenarios_cover_requirements_and_gaps():
    artifacts = load_sample_artifacts(EXAMPLES)
    bundle = run_requirement_gap_analysis(artifacts, domain_id="bfs")
    report = bundle.test_scenarios
    assert report is not None
    assert report.generation_mode == "heuristic"
    assert report.scenario_count > 0
    types = {scenario.scenario_type for scenario in report.scenarios}
    assert "Positive" in types or "Negative" in types
    assert "Boundary" in types
    assert "Gap" in types
    assert any("5000" in scenario.title or "5000" in scenario.expected_result for scenario in report.scenarios)
    assert any(scenario.related_gap for scenario in report.scenarios)
    assert all(scenario.generated_by == "heuristic" for scenario in report.scenarios)


def test_llm_scenarios_are_used_when_a_stub_model_returns_valid_ids():
    artifacts = load_sample_artifacts(EXAMPLES)
    findings = run_requirement_gap_analysis(artifacts, domain_id="bfs").cross_document.findings
    item = next(item for artifact in artifacts for item in artifact.items if item.item_kind == "requirement")

    def complete(_system, _user):
        return json.dumps(
            {
                "scenarios": [
                    {
                        "requirement_id": item.item_id,
                        "title": "LLM login scenario",
                        "scenario_type": "Positive",
                        "preconditions": "Customer is on the login screen.",
                        "steps": ["Enter a valid email and password.", "Submit the form."],
                        "expected_result": "The customer sees account balances.",
                        "related_gap": "",
                    },
                    {
                        "requirement_id": "INVENTED-99",
                        "title": "Should be dropped",
                        "scenario_type": "Positive",
                        "steps": ["Do something."],
                        "expected_result": "Ignored.",
                    },
                ]
            }
        )

    report = generate_test_scenarios(artifacts, findings, complete=complete)
    assert report.generation_mode == "llm"
    assert report.scenario_count == 1
    assert report.scenarios[0].title == "LLM login scenario"
    assert report.scenarios[0].generated_by == "llm"


def test_llm_scenario_failure_falls_back_to_heuristics():
    artifacts = load_sample_artifacts(EXAMPLES)

    def complete(_system, _user):
        raise RuntimeError("model unavailable")

    report = generate_test_scenarios(artifacts, [], complete=complete)
    assert report.generation_mode == "heuristic"
    assert report.scenario_count > 0
    assert any("Heuristic scenarios are shown" in note for note in report.notes)


def test_traceability_matrix_maps_requirements_across_artifacts_and_scenarios():
    bundle = _sample_bundle()
    matrix = bundle.traceability
    assert matrix is not None
    assert matrix.row_count >= 10
    password_rows = [row for row in matrix.rows if "Password must be at least 8 characters." in row.text]
    assert password_rows
    brd_row = next(row for row in password_rows if row.source_document == "brd.md")
    assert brd_row.brd.status == "source"
    assert brd_row.fsd.status in {"covered", "partial"}
    assert brd_row.test_scenarios.status == "covered"
    assert "TS-" in brd_row.test_scenarios.excerpt
    email_row = next(row for row in matrix.rows if "email notification" in row.text.lower() and row.source_document == "brd.md")
    assert email_row.fsd.status in {"missing", "partial"}
    logic_rows = [row for row in matrix.rows if row.source_kind == "Logic sheet"]
    assert logic_rows
    assert any(row.logic_sheet.status == "source" for row in logic_rows)


def test_nfr_report_covers_the_ten_categories_with_status_and_flags():
    bundle = _sample_bundle()
    report = bundle.nfr
    assert report is not None
    assert [item.category for item in report.categories] == [label for _id, label, _kw in NFR_CATEGORIES]
    by_id = {item.category_id: item for item in report.categories}
    assert by_id["security"].status in {"covered", "partial"}
    assert by_id["security"].evidence
    assert by_id["privacy"].status in {"covered", "partial"}
    assert by_id["compatibility"].status in {"covered", "partial"}
    assert by_id["performance"].status == "partial"
    assert any("fast" in flag for flag in by_id["performance"].vague_flags)
    assert by_id["usability"].status == "partial"
    assert any("user-friendly" in flag or "fast" in flag for flag in by_id["usability"].vague_flags)
    assert by_id["accessibility"].status == "missing"
    assert by_id["backup"].status == "missing"
    assert by_id["logging"].status == "missing"
    assert by_id["maintainability"].status == "missing"
    assert by_id["availability"].status == "missing"
    assert all(item.recommendation for item in report.categories)
    assert report.missing_count >= 4


def test_nfr_analysis_reuses_extracted_statements_from_a_single_brd():
    brd = ingest_bytes(
        ArtifactKind.BRD,
        "brd.md",
        b"## Non-functional requirements\n\n- Passwords must never be stored in plain text.\n- The portal should be fast.\n",
    )
    report = analyze_nfr_gaps([brd])
    by_id = {item.category_id: item for item in report.categories}
    assert by_id["security"].status in {"covered", "partial"}
    assert by_id["performance"].vague_flags


def test_v11_results_are_in_json_excel_and_pdf_exports():
    bundle = _sample_bundle()
    payload = json.loads(render_bundle_json(bundle))
    assert payload["quality_scores"]["scores"]
    assert payload["test_scenarios"]["scenarios"]
    assert payload["traceability_matrix"]["rows"]
    assert payload["nfr_report"]["categories"]
    workbook = load_workbook(io.BytesIO(render_gap_excel(bundle)))
    assert "Quality scores" in workbook.sheetnames
    assert "Test scenarios" in workbook.sheetnames
    assert "Traceability matrix" in workbook.sheetnames
    assert "Security and NFR" in workbook.sheetnames
    matrix = workbook["Traceability matrix"]
    headers = [cell.value for cell in next(matrix.iter_rows(min_row=1, max_row=1))]
    assert headers[:3] == ["ID", "Source", "Requirement"]
    assert "Test scenarios" in headers
    pdf = render_gap_pdf(bundle)
    assert pdf.startswith(b"%PDF-")
    assert len(pdf) > 2000


def test_cli_writes_v11_markdown_reports(tmp_path):
    exit_code = main(
        [
            "requirement-gaps",
            "--sample",
            "--domain",
            "bfs",
            "--output-dir",
            str(tmp_path),
        ]
    )
    assert exit_code == 0
    quality = (tmp_path / "quality-scores.md").read_text(encoding="utf-8")
    scenarios = (tmp_path / "test-scenarios.md").read_text(encoding="utf-8")
    matrix = (tmp_path / "traceability-matrix.md").read_text(encoding="utf-8")
    nfr = (tmp_path / "nfr-report.md").read_text(encoding="utf-8")
    assert "Requirement quality scores" in quality
    assert "Clarity" in quality
    assert "Draft test scenarios" in scenarios
    assert "Requirement traceability matrix" in matrix
    assert "Security and NFR gap analysis" in nfr
    assert "Accessibility" in nfr
    workbook = load_workbook(tmp_path / "requirement-gaps.xlsx")
    assert "Traceability matrix" in workbook.sheetnames


def test_identical_statements_in_one_document_collapse_to_one_row():
    bundle = _sample_bundle()
    password = "Password must be at least 8 characters."
    extracted = [
        item
        for artifact in bundle.artifacts
        if artifact.filename == "brd.md"
        for item in artifact.items
        if item.text == password
    ]
    assert len(extracted) == 2
    assert any(
        finding.category.value == "Duplicate" and password in finding.description
        for finding in bundle.cross_document.findings
    )

    quality_rows = [
        item for item in bundle.quality.scores if item.document == "brd.md" and item.text == password
    ]
    matrix_rows = [
        row for row in bundle.traceability.rows if row.source_document == "brd.md" and row.text == password
    ]
    assert len(quality_rows) == 1
    assert quality_rows[0].item_id == "R2"
    assert quality_rows[0].consistency.score < 100
    assert len(matrix_rows) == 1
    assert matrix_rows[0].requirement_id == "R2"

    for document in {item.document for item in bundle.quality.scores}:
        texts = [item.text.strip().lower() for item in bundle.quality.scores if item.document == document]
        assert len(texts) == len(set(texts))
    for document in {row.source_document for row in bundle.traceability.rows}:
        texts = [row.text.strip().lower() for row in bundle.traceability.rows if row.source_document == document]
        assert len(texts) == len(set(texts))


def test_existing_v1_reports_still_run_with_v11_fields():
    bundle = _sample_bundle()
    assert bundle.cross_document.findings
    assert bundle.standards.results
    assert bundle.quality and bundle.test_scenarios and bundle.traceability and bundle.nfr
    scores = score_requirements(bundle.artifacts, bundle.cross_document.findings)
    matrix = build_traceability_matrix(bundle.artifacts, bundle.test_scenarios.scenarios)
    assert scores.requirement_count == bundle.quality.requirement_count
    assert matrix.row_count == bundle.traceability.row_count
