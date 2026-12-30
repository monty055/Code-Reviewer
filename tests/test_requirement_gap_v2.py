import json
import logging
from pathlib import Path

import pytest

from reviewer_agent.change_impact import analyze_change_impact
from reviewer_agent.cli import main
from reviewer_agent.jira_integration import (
    JIRA_NOT_CONFIGURED,
    JiraError,
    clear_runtime_settings,
    create_gap_issues,
    current_settings,
    import_user_stories,
    jira_configured,
    redact_secret,
    save_runtime_settings,
)
from reviewer_agent.release_readiness import DISCLAIMER, assess_release_readiness
from reviewer_agent.requirement_gap import load_sample_artifacts, load_sample_versions, run_requirement_gap_analysis
from reviewer_agent.run_history import load_runs, record_and_benchmark

EXAMPLES = Path(__file__).parent.parent / "examples"
TOKEN = "jira-secret-token-do-not-log"


class FakeJira:
    def __init__(self):
        self.calls = []
        self.created = []

    def __call__(self, method, url, headers, body):
        self.calls.append({"method": method, "url": url, "headers": headers, "body": body})
        if "Authorization" in headers:
            assert TOKEN not in url
        if method == "GET" and "/rest/api/2/search" in url:
            payload = {
                "issues": [
                    {
                        "key": "BANK-12",
                        "fields": {
                            "summary": "Customer login",
                            "description": "As a customer, I want to log in with email and password.\n- AC-1: Password must be at least 8 characters.",
                            "issuetype": {"name": "Story"},
                        },
                    },
                    {
                        "key": "BANK-18",
                        "fields": {
                            "summary": "Daily transfer limit",
                            "description": {
                                "type": "doc",
                                "content": [
                                    {
                                        "type": "paragraph",
                                        "content": [{"type": "text", "text": "Daily transfer limit is 5000."}],
                                    }
                                ],
                            },
                            "issuetype": {"name": "Story"},
                        },
                    },
                ]
            }
            return 200, json.dumps(payload).encode("utf-8")
        if method == "POST" and url.endswith("/rest/api/2/issue"):
            key = f"BANK-{100 + len(self.created)}"
            self.created.append(json.loads(body.decode("utf-8")))
            return 201, json.dumps({"key": key, "id": str(100 + len(self.created))}).encode("utf-8")
        return 404, b'{"error":"not found"}'


def _configure_jira():
    save_runtime_settings("https://example.atlassian.net", "ba@example.com", TOKEN)


def test_jira_is_unconfigured_by_default():
    clear_runtime_settings()
    assert jira_configured() is False
    with pytest.raises(JiraError, match="Jira is not configured"):
        import_user_stories(project="BANK")
    assert "File upload still works" in JIRA_NOT_CONFIGURED


def test_jira_import_uses_mocked_api_and_never_logs_token(caplog):
    _configure_jira()
    fake = FakeJira()
    with caplog.at_level(logging.INFO):
        artifact = import_user_stories(project="BANK", transport=fake)
    assert artifact.filename.startswith("jira-bank")
    assert "BANK-12" in artifact.text
    assert "Password must be at least 8 characters." in artifact.text
    assert "Daily transfer limit is 5000." in artifact.text
    assert any(item.item_kind == "requirement" for item in artifact.items)
    assert TOKEN not in caplog.text
    assert all(TOKEN not in call["url"] for call in fake.calls)
    assert current_settings().api_token == TOKEN


def test_jira_jql_import_and_issue_creation_use_mocked_api():
    _configure_jira()
    fake = FakeJira()
    artifact = import_user_stories(jql="project = BANK AND key = BANK-12", transport=fake)
    assert "BANK-18" in artifact.text
    bundle = run_requirement_gap_analysis(load_sample_artifacts(EXAMPLES), domain_id="bfs", save_history=False)
    created = create_gap_issues(bundle, project="BANK", transport=fake)
    assert created
    assert created[0]["key"].startswith("BANK-")
    assert fake.created
    assert fake.created[0]["fields"]["project"]["key"] == "BANK"
    assert TOKEN not in json.dumps(fake.created)


def test_settings_form_rejects_missing_token_and_redacts_secrets():
    with pytest.raises(JiraError):
        save_runtime_settings("https://example.atlassian.net", "ba@example.com", "")
    _configure_jira()
    assert "secret" not in redact_secret(f"failed with {TOKEN}", TOKEN)
    status = save_runtime_settings("https://example.atlassian.net", "ba@example.com", TOKEN)
    assert "api_token" not in status
    assert TOKEN not in json.dumps(status)


def test_change_impact_lists_related_artifacts_from_the_matrix():
    older, newer = load_sample_versions(EXAMPLES)
    artifacts = load_sample_artifacts(EXAMPLES)
    bundle = run_requirement_gap_analysis(
        artifacts,
        domain_id="bfs",
        older_version=older,
        newer_version=newer,
        save_history=False,
    )
    report = bundle.change_impact or analyze_change_impact(bundle)
    assert report.impact_count >= 1
    limit_change = next(
        impact
        for impact in report.impacts
        if "Daily transfer limit is 3000." in impact.older_text and "Daily transfer limit is 5000." in impact.newer_text
    )
    assert limit_change.affected_traceability_rows
    assert limit_change.affected_documents
    assert any("logic" in item.kind or item.document.endswith(".csv") for item in limit_change.affected_logic_rules) or limit_change.affected_logic_rules
    assert limit_change.affected_requirements
    kinds = {
        "requirements": limit_change.affected_requirements,
        "documents": limit_change.affected_documents,
        "traceability": limit_change.affected_traceability_rows,
    }
    assert all(kinds.values())


def test_history_saves_runs_and_reports_trends(tmp_path):
    artifacts = load_sample_artifacts(EXAMPLES)
    first = run_requirement_gap_analysis(
        artifacts, domain_id="bfs", project_name="retail-bank", history_dir=tmp_path, run_id="run-1"
    )
    second = run_requirement_gap_analysis(
        artifacts, domain_id="bfs", project_name="retail-bank", history_dir=tmp_path, run_id="run-2"
    )
    saved = load_runs("retail-bank", tmp_path)
    assert len(saved) == 2
    assert first.benchmark is not None
    assert second.benchmark is not None
    assert second.benchmark.previous_runs
    names = {trend.name for trend in second.benchmark.trends}
    assert names >= {"Gap count", "Quality average", "Standards readiness", "NFR coverage"}
    gap_trend = next(trend for trend in second.benchmark.trends if trend.name == "Gap count")
    assert gap_trend.previous == first.benchmark.current.metrics.gap_count
    assert len(gap_trend.series) == 2
    dumped = (tmp_path / "retail-bank").glob("*.json")
    for path in dumped:
        text = path.read_text(encoding="utf-8")
        assert TOKEN not in text
        assert "api_token" not in text


def test_release_readiness_is_an_assessment_with_blocking_items():
    bundle = run_requirement_gap_analysis(load_sample_artifacts(EXAMPLES), domain_id="bfs", save_history=False)
    report = bundle.readiness or assess_release_readiness(bundle)
    assert report.status in {"Not ready", "Needs attention", "Ready for review"}
    assert "not a certification" in report.disclaimer.lower()
    assert report.disclaimer == DISCLAIMER
    assert set(report.open_gaps_by_severity) == {"High", "Medium", "Low"}
    assert report.blocking_items
    assert report.quality_average > 0
    assert 0 <= report.standards_readiness <= 1
    assert 0 <= report.nfr_coverage <= 1
    assert 0 <= report.traceability_coverage <= 1


def test_cli_writes_v2_reports(tmp_path):
    out = tmp_path / "out"
    code = main(
        [
            "requirement-gaps",
            "--sample",
            "--sample-versions",
            "--domain",
            "bfs",
            "--project-name",
            "cli-demo",
            "--history-dir",
            str(tmp_path / "history"),
            "--output-dir",
            str(out),
        ]
    )
    assert code == 0
    assert (out / "change-impact.md").exists()
    assert (out / "benchmark.md").exists()
    readiness = (out / "release-readiness.md").read_text(encoding="utf-8")
    assert "not a certification" in readiness.lower()
    assert "Change impact analysis" in (out / "change-impact.md").read_text(encoding="utf-8")


def test_record_and_benchmark_without_prior_runs(tmp_path):
    bundle = run_requirement_gap_analysis(load_sample_artifacts(EXAMPLES), domain_id="bfs", save_history=False)
    report = record_and_benchmark(bundle, project_name="fresh", run_id="only", directory=tmp_path)
    assert report.previous_runs == []
    assert any("No earlier runs" in note for note in report.notes)
