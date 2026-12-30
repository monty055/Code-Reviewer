import io
import zipfile
from pathlib import Path

import pytest

flask = pytest.importorskip("flask")

from reviewer_agent.webapp import create_app

REQUIREMENTS_TEXT = """## Login

As a user, I want to log in so that I can access my account.

### Acceptance Criteria

- AC-1: Reject invalid passwords.
- AC-2: Issue a token on success.
"""


@pytest.fixture()
def client():
    app = create_app()
    app.testing = True
    return app.test_client()


def test_index_page_loads(client):
    resp = client.get("/")
    assert resp.status_code == 200
    assert b"Source Code Reviewer Agent" in resp.data
    assert b"Requirement Gap Analysis" in resp.data
    assert b">BFS<" in resp.data
    assert b">CMS<" in resp.data
    assert b"Standards library" in resp.data


def test_status_endpoint(client):
    resp = client.get("/api/status")
    assert resp.status_code == 200
    assert "llm_configured" in resp.get_json()


def test_example_requirements_endpoint(client):
    resp = client.get("/api/example/requirements")
    assert resp.status_code == 200
    data = resp.get_json()
    assert "User Authentication" in data["text"]


def test_review_requires_requirements(client):
    resp = client.post("/api/review", data={"use_example_source": "true"})
    assert resp.status_code == 400
    assert "requirements" in resp.get_json()["error"].lower()


def test_review_requires_source(client):
    resp = client.post("/api/review", data={"requirements_text": REQUIREMENTS_TEXT})
    assert resp.status_code == 400
    assert "source" in resp.get_json()["error"].lower()


def test_review_rejects_garbled_pasted_requirements_text(client):
    garbled = "".join(chr(c) for c in range(1, 40)) * 50
    resp = client.post(
        "/api/review",
        data={"requirements_text": garbled, "use_example_source": "true"},
    )
    assert resp.status_code == 400
    assert "doesn't look like" in resp.get_json()["error"]


def test_review_rejects_binary_requirements_upload(client):
    fake_zip_bytes = b"PK\x03\x04" + bytes(range(256)) * 4
    data = {
        "requirements_file": (io.BytesIO(fake_zip_bytes), "export.mdux"),
        "use_example_source": "true",
    }
    resp = client.post("/api/review", data=data, content_type="multipart/form-data")
    assert resp.status_code == 400
    assert "doesn't look like" in resp.get_json()["error"]


def test_review_with_example_source(client):
    resp = client.post(
        "/api/review",
        data={"requirements_text": REQUIREMENTS_TEXT, "use_example_source": "true"},
    )
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["feature_count"] == 1
    assert data["report"]["features"][0]["title"] == "Login"
    assert "# Source Code Review Report" in data["markdown"]
    assert "Requirement Compliance Index (RCI) Report" in data["html"]


def test_review_with_uploaded_folder_files(client):
    data = {
        "requirements_text": REQUIREMENTS_TEXT,
        "source_files": [
            (io.BytesIO(b"def login(password):\n    reject_invalid(password)\n"), "login.py"),
        ],
    }
    resp = client.post("/api/review", data=data, content_type="multipart/form-data")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["file_count"] == 1


def test_review_with_uploaded_zip(client):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("app/login.py", "def login(password):\n    reject_invalid(password)\n")
    buf.seek(0)

    data = {
        "requirements_text": REQUIREMENTS_TEXT,
        "source_zip": (buf, "src.zip"),
    }
    resp = client.post("/api/review", data=data, content_type="multipart/form-data")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["file_count"] == 1
    assert body["report"]["features"][0]["matched_files"] == ["app/login.py"]


def test_review_with_multiple_folders_combined(client):
    data = {
        "requirements_text": REQUIREMENTS_TEXT,
        "source_files": [
            (io.BytesIO(b"def login(password):\n    reject_invalid(password)\n"), "backend/login.py"),
            (io.BytesIO(b"export function login() {}\n"), "frontend/login.ts"),
        ],
    }
    resp = client.post("/api/review", data=data, content_type="multipart/form-data")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["file_count"] == 2
    matched = set(body["report"]["features"][0]["matched_files"])
    assert matched == {"backend/login.py", "frontend/login.ts"}


def test_review_with_multiple_zip_archives_combined(client):
    frontend_buf = io.BytesIO()
    with zipfile.ZipFile(frontend_buf, "w") as zf:
        zf.writestr("src/login.ts", "export function login() {}\n")
    frontend_buf.seek(0)

    backend_buf = io.BytesIO()
    with zipfile.ZipFile(backend_buf, "w") as zf:
        zf.writestr("src/login.py", "def login(password):\n    reject_invalid(password)\n")
    backend_buf.seek(0)

    data = {
        "requirements_text": REQUIREMENTS_TEXT,
        "source_zip": [
            (frontend_buf, "frontend.zip"),
            (backend_buf, "backend.zip"),
        ],
    }
    resp = client.post("/api/review", data=data, content_type="multipart/form-data")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["file_count"] == 2
    matched = set(body["report"]["features"][0]["matched_files"])
    # Each zip's contents are namespaced by the archive's filename to avoid collisions.
    assert matched == {"frontend/src/login.ts", "backend/src/login.py"}


def test_review_with_folder_and_zip_combined(client):
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w") as zf:
        zf.writestr("login.py", "def login(password):\n    reject_invalid(password)\n")
    zip_buf.seek(0)

    data = {
        "requirements_text": REQUIREMENTS_TEXT,
        "source_files": [
            (io.BytesIO(b"export function login() {}\n"), "frontend/login.ts"),
        ],
        "source_zip": (zip_buf, "backend.zip"),
    }
    resp = client.post("/api/review", data=data, content_type="multipart/form-data")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["file_count"] == 2


def test_requirement_gap_sample_returns_both_reports_and_extracted_list(client):
    resp = client.post(
        "/api/requirement-gaps",
        data={"use_sample_set": "true", "use_sample_versions": "true", "domain": "bfs"},
    )
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["report_1"]["finding_count"] > 0
    assert data["report_2"]["checklist_name"] == "Standards library 2026.12.29.2: BFS"
    assert "report_3" not in data
    assert data["extracted_requirements"]
    assert data["extracted_requirements"][0]["location"]
    assert data["version_comparison"]["changed"]
    assert any(
        change["older_text"] == "Daily transfer limit is 3000."
        and change["newer_text"] == "Daily transfer limit is 5000."
        for change in data["version_comparison"]["changed"]
    )
    current_docs = {item["document"] for item in data["extracted_requirements"]}
    assert "brd.md" in current_docs
    assert "brd_v1.md" not in current_docs
    conflict_docs = {
        evidence["document"]
        for finding in data["report_1"]["findings"]
        if finding["title"] == "Conflicting daily transfer limit"
        for evidence in finding["evidence"]
    }
    assert "brd_v1.md" not in conflict_docs
    categories = {finding["category"] for finding in data["report_1"]["findings"]}
    assert "Missing" in categories or "Partial" in categories
    assert "Conflicting" in categories
    assert "Ambiguous" in categories
    assert "Duplicate" in categories
    assert "Missing section" in categories
    assert data["quality"]["scores"]
    assert data["quality"]["scores"][0]["reasons"]
    assert data["test_scenarios"]["scenarios"]
    assert data["traceability"]["rows"]
    assert data["nfr_report"]["categories"]
    assert {item["category"] for item in data["nfr_report"]["categories"]} >= {
        "Security",
        "Performance and scalability",
        "Availability and reliability",
        "Accessibility",
        "Usability",
        "Browser and device compatibility",
        "Backup and disaster recovery",
        "Data privacy",
        "Logging and monitoring",
        "Maintainability",
    }


def test_requirement_gap_standards_report_changes_with_domain(client):
    bfs = client.post("/api/requirement-gaps", data={"use_sample_set": "true", "domain": "bfs"}).get_json()
    cms = client.post("/api/requirement-gaps", data={"use_sample_set": "true", "domain": "cms"}).get_json()
    assert bfs["report_2"]["checklist_name"] != cms["report_2"]["checklist_name"]
    assert bfs["report_2"]["results"][0]["item_id"].startswith("BFS-")
    assert cms["report_2"]["results"][0]["item_id"].startswith("CMS-")
    library = client.get("/api/standards-library").get_json()
    assert library["library_version"] == "2026.12.29.2"
    assert {domain["domain_id"] for domain in library["domains"]} == {
        "bfs",
        "insurance",
        "retail",
        "life_science",
        "cms",
    }


def test_requirement_gap_excel_and_pdf_export(client):
    excel = client.post("/api/requirement-gaps/export", data={"use_sample_set": "true", "domain": "bfs", "format": "xlsx"})
    pdf = client.post("/api/requirement-gaps/export", data={"use_sample_set": "true", "domain": "bfs", "format": "pdf"})
    assert excel.status_code == 200
    assert excel.data[:2] == b"PK"
    from openpyxl import load_workbook

    workbook = load_workbook(io.BytesIO(excel.data))
    assert "Traceability matrix" in workbook.sheetnames
    assert "Security and NFR" in workbook.sheetnames
    assert pdf.status_code == 200
    assert pdf.data.startswith(b"%PDF-")


def test_requirement_gap_v2_dashboard_fields(client):
    first = client.post(
        "/api/requirement-gaps",
        data={"use_sample_set": "true", "use_sample_versions": "true", "domain": "bfs", "project_name": "web-demo"},
    )
    second = client.post(
        "/api/requirement-gaps",
        data={"use_sample_set": "true", "use_sample_versions": "true", "domain": "bfs", "project_name": "web-demo"},
    )
    assert first.status_code == 200
    assert second.status_code == 200
    data = second.get_json()
    assert data["change_impact"]["impact_count"] >= 1
    assert data["readiness"]["disclaimer"]
    assert "not a certification" in data["readiness"]["disclaimer"].lower()
    assert data["readiness"]["status"]
    assert data["readiness"]["blocking_items"]
    assert data["benchmark"]["previous_runs"]
    assert data["benchmark"]["trends"]
    status = client.get("/api/jira/status").get_json()
    assert status["configured"] is False
    assert "File upload still works" in status["message"]
    missing = client.post("/api/jira/import", json={"project": "BANK"})
    assert missing.status_code == 400
    assert "Jira is not configured" in missing.get_json()["error"]
    settings = client.post(
        "/api/jira/settings",
        json={"url": "https://example.atlassian.net", "email": "ba@example.com", "api_token": "secret-token-value"},
    )
    assert settings.status_code == 200
    body = settings.get_json()
    assert body["configured"] is True
    assert "secret-token-value" not in str(body)
    assert "api_token" not in body


def test_requirement_gap_reads_uploaded_csv_logic_sheet(client):
    csv_bytes = (
        b"rule_id,field,condition,outcome\n"
        b"R-01,password,length < 8,reject login\n"
    )
    resp = client.post(
        "/api/requirement-gaps",
        data={
            "domain": "retail",
            "brd_file": (io.BytesIO(b"## Login\n\n- Password must be at least 8 characters.\n"), "brd.md"),
            "logic_file": (io.BytesIO(csv_bytes), "rules.csv"),
        },
    )
    assert resp.status_code == 200
    data = resp.get_json()
    assert any(row["item_kind"] == "rule" for row in data["extracted_requirements"])
    assert data["artifact_count"] == 2


def test_gap_analysis_endpoint(client):
    resp = client.post("/api/gap-analysis", data={"requirements_text": REQUIREMENTS_TEXT})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["feature_count"] == 1
    assert data["report"]["features"][0]["title"] == "Login"
    assert "# Requirements Gap Analysis Report" in data["markdown"]


def test_gap_analysis_requires_requirements(client):
    resp = client.post("/api/gap-analysis", data={})
    assert resp.status_code == 400
    assert "requirements" in resp.get_json()["error"].lower()


def test_release_gap_analysis_endpoint(client):
    resp = client.post(
        "/api/release-gap-analysis",
        data={
            "user_stories_text": """Release 24
JIRA-101
As a user, I should be able to upload an image.
Maximum file size is subject to R&D confirmation.
""",
            "release_notes_text": """Release 24
Included:
- Image upload functionality
""",
        },
    )

    assert resp.status_code == 200
    data = resp.get_json()
    assert data["report"]["release_validation"]["validation_status"] == "PASSED"
    assert data["report"]["findings"][1]["status"] == "Missing"
    assert "GAP-001" in data["markdown"]


def test_release_gap_analysis_reports_mismatch_without_comparing(client):
    resp = client.post(
        "/api/release-gap-analysis",
        data={
            "user_stories_text": "Release 24\nJIRA-1\nAs a user, I can log in.",
            "release_notes_text": "Release 23\n- Login",
        },
    )

    assert resp.status_code == 200
    report = resp.get_json()["report"]
    assert report["comparison_status"] == "Stopped"
    assert report["findings"] == []


def test_release_gap_analysis_requires_both_documents(client):
    resp = client.post(
        "/api/release-gap-analysis",
        data={"user_stories_text": "Release 24\nJIRA-1\nAs a user, I can log in."},
    )

    assert resp.status_code == 400
    assert "Development Release Notes" in resp.get_json()["error"]


def test_test_cases_endpoint(client):
    resp = client.post("/api/test-cases", data={"requirements_text": REQUIREMENTS_TEXT})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["feature_count"] == 1
    assert data["suite"]["test_cases"]
    assert "# Generated Test Cases" in data["markdown"]


def test_export_test_cases_markdown(client):
    resp = client.post(
        "/api/export/test-cases",
        data={"requirements_text": REQUIREMENTS_TEXT, "format": "markdown"},
    )
    assert resp.status_code == 200
    assert resp.data.startswith(b"# Generated Test Cases")


def test_export_test_cases_csv(client):
    resp = client.post(
        "/api/export/test-cases",
        data={"requirements_text": REQUIREMENTS_TEXT, "format": "csv"},
    )
    assert resp.status_code == 200
    assert resp.data.startswith(b"ID,Feature,Criterion")


def test_export_test_cases_pdf(client):
    pytest.importorskip("reportlab")
    resp = client.post(
        "/api/export/test-cases",
        data={"requirements_text": REQUIREMENTS_TEXT, "format": "pdf"},
    )
    assert resp.status_code == 200
    assert resp.data.startswith(b"%PDF-")


def test_export_test_cases_docx(client):
    pytest.importorskip("docx")
    resp = client.post(
        "/api/export/test-cases",
        data={"requirements_text": REQUIREMENTS_TEXT, "format": "docx"},
    )
    assert resp.status_code == 200
    assert resp.data[:2] == b"PK"


def test_export_test_cases_rejects_unsupported_format(client):
    resp = client.post(
        "/api/export/test-cases",
        data={"requirements_text": REQUIREMENTS_TEXT, "format": "xml"},
    )
    assert resp.status_code == 400


def test_zip_path_traversal_is_sanitized(client):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("../../evil.py", "print('evil')\n")
        zf.writestr("login.py", "def login(password):\n    reject_invalid(password)\n")
    buf.seek(0)

    data = {
        "requirements_text": REQUIREMENTS_TEXT,
        "source_zip": (buf, "src.zip"),
    }
    resp = client.post("/api/review", data=data, content_type="multipart/form-data")
    assert resp.status_code == 200
    body = resp.get_json()
    # The traversal entry should have been sanitized into the temp dir, not escaped it.
    assert body["file_count"] == 2
