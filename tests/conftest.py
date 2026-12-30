import pytest


@pytest.fixture(autouse=True)
def isolate_requirement_gap_history(tmp_path, monkeypatch):
    monkeypatch.setenv("REVIEWER_HISTORY_DIR", str(tmp_path / "history"))
    monkeypatch.delenv("JIRA_URL", raising=False)
    monkeypatch.delenv("JIRA_EMAIL", raising=False)
    monkeypatch.delenv("JIRA_API_TOKEN", raising=False)
    from reviewer_agent.jira_integration import clear_runtime_settings

    clear_runtime_settings()
    yield
    clear_runtime_settings()
