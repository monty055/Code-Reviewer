"""Import Jira user stories and create Jira issues for gap findings.

Credentials come from environment variables or a settings form stored only in
process memory. The API token is never written to logs, saved run history, or
API responses.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
from dataclasses import dataclass
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin, urlparse
from urllib.request import Request, urlopen

from .artifact_ingest import ingest_bytes
from .requirement_gap_models import Artifact, ArtifactKind, CrossDocFinding, RequirementGapBundle

logger = logging.getLogger(__name__)

JIRA_NOT_CONFIGURED = (
    "Jira is not configured. Set JIRA_URL, JIRA_EMAIL, and JIRA_API_TOKEN, "
    "or enter them in the Jira settings form. File upload still works."
)

HttpTransport = Callable[[str, str, dict[str, str], bytes | None], tuple[int, bytes]]

_RUNTIME_SETTINGS: dict[str, str] = {}
_TOKEN_KEYS = ("api_token", "token", "jira_api_token", "password")


class JiraError(RuntimeError):
    """Raised when Jira is not configured or a Jira request fails."""


@dataclass
class JiraSettings:
    url: str
    email: str
    api_token: str

    @property
    def configured(self) -> bool:
        return bool(self.url and self.email and self.api_token)


def redact_secret(text: str, secret: str | None = None) -> str:
    """Remove the API token and Authorization material from a message."""

    cleaned = text or ""
    token = secret if secret is not None else current_settings().api_token
    if token:
        cleaned = cleaned.replace(token, "[redacted]")
    cleaned = re.sub(r"(?i)(authorization:\s*)(\S+)", r"\1[redacted]", cleaned)
    cleaned = re.sub(r"(?i)(api[_-]?token[\"']?\s*[:=]\s*[\"']?)([^\"'\s]+)", r"\1[redacted]", cleaned)
    return cleaned


def current_settings() -> JiraSettings:
    url = (_RUNTIME_SETTINGS.get("url") or os.environ.get("JIRA_URL") or "").strip()
    email = (_RUNTIME_SETTINGS.get("email") or os.environ.get("JIRA_EMAIL") or "").strip()
    token = (_RUNTIME_SETTINGS.get("api_token") or os.environ.get("JIRA_API_TOKEN") or "").strip()
    return JiraSettings(url=url.rstrip("/"), email=email, api_token=token)


def jira_configured() -> bool:
    return current_settings().configured


def jira_status() -> dict:
    settings = current_settings()
    source = "settings form" if _RUNTIME_SETTINGS.get("api_token") else ("environment" if settings.configured else "")
    return {
        "configured": settings.configured,
        "url": settings.url,
        "email": settings.email,
        "source": source,
        "message": (
            f"Jira is configured from the {source}."
            if settings.configured
            else JIRA_NOT_CONFIGURED
        ),
    }


def save_runtime_settings(url: str, email: str, api_token: str) -> dict:
    """Store Jira settings in memory. The token is not logged or returned."""

    url = (url or "").strip().rstrip("/")
    email = (email or "").strip()
    api_token = (api_token or "").strip()
    if not url or not email or not api_token:
        raise JiraError("Jira URL, email, and API token are all required.")
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise JiraError("Jira URL must be an http or https address.")
    _RUNTIME_SETTINGS["url"] = url
    _RUNTIME_SETTINGS["email"] = email
    _RUNTIME_SETTINGS["api_token"] = api_token
    logger.info("Jira settings saved for %s as %s", url, email)
    return jira_status()


def clear_runtime_settings() -> dict:
    _RUNTIME_SETTINGS.clear()
    logger.info("Jira settings form values were cleared.")
    return jira_status()


def import_user_stories(
    project: str = "",
    jql: str = "",
    transport: HttpTransport | None = None,
) -> Artifact:
    settings = current_settings()
    if not settings.configured:
        raise JiraError(JIRA_NOT_CONFIGURED)
    query = (jql or "").strip()
    project = (project or "").strip()
    if not query:
        if not project:
            raise JiraError("Provide a Jira project key or a JQL query.")
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]+", project):
            raise JiraError("Jira project key must be letters, numbers, or underscores.")
        query = f'project = "{project}" AND issuetype in (Story, "User Story") ORDER BY key ASC'
    issues = search_issues(query, settings=settings, transport=transport)
    if not issues and project and not (jql or "").strip():
        issues = search_issues(f'project = "{project}" ORDER BY key ASC', settings=settings, transport=transport)
    if not issues:
        raise JiraError("Jira returned no user stories for that project or JQL.")
    markdown = issues_to_markdown(issues, project=project or "Jira")
    filename = f"jira-{(project or 'jql').lower()}-user-stories.md"
    artifact = ingest_bytes(ArtifactKind.USER_STORIES, filename, markdown.encode("utf-8"))
    artifact.notes.append(f"Imported {len(issues)} Jira issue(s) as a user-stories artifact.")
    return artifact


def search_issues(
    jql: str,
    settings: JiraSettings | None = None,
    transport: HttpTransport | None = None,
    max_results: int = 50,
) -> list[dict]:
    settings = settings or current_settings()
    if not settings.configured:
        raise JiraError(JIRA_NOT_CONFIGURED)
    params = urlencode(
        {
            "jql": jql,
            "maxResults": str(max_results),
            "fields": "summary,description,issuetype,status,labels",
        }
    )
    payload = _request_json("GET", f"/rest/api/2/search?{params}", settings, transport=transport)
    issues = payload.get("issues") if isinstance(payload, dict) else None
    if not isinstance(issues, list):
        raise JiraError("Jira search did not return an issue list.")
    return issues


def create_gap_issues(
    bundle: RequirementGapBundle,
    project: str,
    issue_type: str = "Task",
    transport: HttpTransport | None = None,
) -> list[dict]:
    settings = current_settings()
    if not settings.configured:
        raise JiraError(JIRA_NOT_CONFIGURED)
    project = (project or "").strip()
    if not project:
        raise JiraError("Provide a Jira project key to create issues.")
    findings = list(bundle.cross_document.findings) if bundle.cross_document else []
    created: list[dict] = []
    for finding in findings:
        created.append(
            create_issue(
                project=project,
                summary=_issue_summary(finding),
                description=_issue_description(finding, bundle),
                issue_type=issue_type or "Task",
                settings=settings,
                transport=transport,
            )
        )
    return created


def create_issue(
    project: str,
    summary: str,
    description: str,
    issue_type: str = "Task",
    settings: JiraSettings | None = None,
    transport: HttpTransport | None = None,
) -> dict:
    settings = settings or current_settings()
    body = {
        "fields": {
            "project": {"key": project},
            "summary": summary[:255],
            "description": description,
            "issuetype": {"name": issue_type},
        }
    }
    payload = _request_json(
        "POST",
        "/rest/api/2/issue",
        settings,
        body=json.dumps(body).encode("utf-8"),
        transport=transport,
    )
    if not isinstance(payload, dict) or not payload.get("key"):
        raise JiraError("Jira did not return a created issue key.")
    return {"key": payload.get("key"), "id": payload.get("id"), "self": payload.get("self", "")}


def issues_to_markdown(issues: list[dict], project: str = "Jira") -> str:
    lines = [f"# {project} user stories", "", "Imported from Jira as a user-stories artifact.", ""]
    for issue in issues:
        key = str(issue.get("key") or "UNKNOWN")
        fields = issue.get("fields") or {}
        summary = str(fields.get("summary") or key).strip()
        description = _plain_description(fields.get("description"))
        lines.append(f"## {key}: {summary}")
        lines.append("")
        if description:
            lines.append(description)
            lines.append("")
        else:
            lines.append(f"As a user, I want {summary} so that the Jira story is implemented.")
            lines.append("")
        criteria = _acceptance_lines(description)
        if criteria:
            lines.append("### Acceptance Criteria")
            lines.append("")
            lines.extend(f"- {item}" for item in criteria)
            lines.append("")
    return "\n".join(lines).strip() + "\n"


def _acceptance_lines(description: str) -> list[str]:
    found: list[str] = []
    for raw in description.splitlines():
        line = raw.strip().lstrip("-*").strip()
        if not line:
            continue
        if re.match(r"(?i)(ac-?\d+|acceptance)", line) or raw.strip().startswith(("-", "*")):
            found.append(line)
    return found[:12]


def _plain_description(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        return _adf_text(value).strip()
    return str(value).strip()


def _adf_text(node) -> str:
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        return "".join(_adf_text(item) for item in node)
    if not isinstance(node, dict):
        return ""
    node_type = node.get("type")
    if node_type == "text":
        return str(node.get("text") or "")
    if node_type in {"hardBreak", "rule"}:
        return "\n"
    parts = [_adf_text(child) for child in node.get("content") or []]
    joined = "".join(parts)
    if node_type in {"paragraph", "heading", "listItem", "blockquote"}:
        return joined + "\n"
    if node_type in {"bulletList", "orderedList"}:
        return joined
    return joined


def _issue_summary(finding: CrossDocFinding) -> str:
    return f"[{finding.severity.value}] {finding.category.value}: {finding.title}"


def _issue_description(finding: CrossDocFinding, bundle: RequirementGapBundle) -> str:
    lines = [
        finding.description,
        "",
        f"Recommendation: {finding.recommendation}",
        f"Domain: {bundle.domain_label}",
        "",
        "Evidence:",
    ]
    for item in finding.evidence:
        location = f" ({item.location})" if item.location else ""
        lines.append(f"- {item.artifact_kind} / {item.document}{location}: {item.excerpt}")
    lines.append("")
    lines.append("Created from a requirement gap analysis finding. This is not a certification.")
    return "\n".join(lines)


def _request_json(
    method: str,
    path: str,
    settings: JiraSettings,
    body: bytes | None = None,
    transport: HttpTransport | None = None,
) -> dict:
    url = urljoin(settings.url + "/", path.lstrip("/"))
    headers = {
        "Accept": "application/json",
        "Authorization": _basic_auth(settings.email, settings.api_token),
    }
    if body is not None:
        headers["Content-Type"] = "application/json"
    try:
        status, raw = (transport or _default_transport)(method, url, headers, body)
    except JiraError:
        raise
    except Exception as exc:
        raise JiraError(redact_secret(f"Jira request failed: {exc}", settings.api_token)) from None
    if status >= 400:
        detail = redact_secret(raw.decode("utf-8", errors="replace")[:400], settings.api_token)
        raise JiraError(f"Jira returned HTTP {status}. {detail}".strip())
    if not raw:
        return {}
    try:
        payload = json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise JiraError("Jira returned a response that was not JSON.") from exc
    return payload if isinstance(payload, dict) else {"value": payload}


def _basic_auth(email: str, token: str) -> str:
    encoded = base64.b64encode(f"{email}:{token}".encode("utf-8")).decode("ascii")
    return f"Basic {encoded}"


def _default_transport(method: str, url: str, headers: dict[str, str], body: bytes | None) -> tuple[int, bytes]:
    request = Request(url, data=body, headers=headers, method=method)
    try:
        with urlopen(request, timeout=30) as response:
            return response.getcode() or 200, response.read()
    except HTTPError as exc:
        return exc.code, exc.read() or b""
    except URLError as exc:
        raise JiraError(redact_secret(f"Could not reach Jira: {exc.reason}")) from None
