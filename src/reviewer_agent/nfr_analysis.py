"""Non-functional requirement gap analysis.

Report 3 checks the uploaded set against ten NFR categories. Each category
is marked Covered, Partial, or Missing, with document evidence, vague or
unmeasurable statements, and a recommendation.
"""

from __future__ import annotations

import re

from .requirement_gap_models import (
    Artifact,
    Evidence,
    NfrCategoryResult,
    NfrReport,
    NfrStatus,
)

NFR_CATEGORIES: tuple[tuple[str, str, tuple[str, ...], str], ...] = (
    (
        "NFR-01",
        "Security requirements",
        ("security", "authentication", "authorization", "encrypt", "encryption", "password", "lock", "otp", "one-time password", "access control", "plain text"),
        "State authentication, access control, and protection of sensitive data with testable rules.",
    ),
    (
        "NFR-02",
        "Performance and scalability",
        ("performance", "response time", "latency", "throughput", "concurrent", "scalability", "scalable", "capacity", "fast"),
        "State response time, throughput, or capacity with a number and a unit.",
    ),
    (
        "NFR-03",
        "Availability and reliability",
        ("availability", "uptime", "reliability", "reliable", "failover", "sla"),
        "State an availability target, such as uptime percentage, and how failures are handled.",
    ),
    (
        "NFR-04",
        "Accessibility",
        ("accessibility", "accessible", "wcag", "screen reader", "contrast", "keyboard"),
        "State the accessibility expectation in measurable terms, such as keyboard access or contrast.",
    ),
    (
        "NFR-05",
        "Usability",
        ("usability", "user-friendly", "user friendly", "intuitive", "easy to use", "learnability"),
        "Replace general usability wording with a task, a user, and a measurable success condition.",
    ),
    (
        "NFR-06",
        "Browser and device compatibility",
        ("browser", "chrome", "firefox", "safari", "edge", "mobile", "tablet", "responsive", "device compatibility"),
        "Name the supported browsers, devices, and versions.",
    ),
    (
        "NFR-07",
        "Backup and disaster recovery",
        ("backup", "disaster recovery", "restore", "recovery point", "recovery time"),
        "State backup frequency and restore or recovery targets.",
    ),
    (
        "NFR-08",
        "Data privacy",
        ("privacy", "personal data", "pii", "consent", "data retention", "gdpr"),
        "State what personal data is collected, why, how long it is kept, and who may see it.",
    ),
    (
        "NFR-09",
        "Logging and monitoring",
        ("logging", "audit log", "audit trail", "monitoring", "monitor", "logged"),
        "State which events are logged or monitored, and how long logs are kept.",
    ),
    (
        "NFR-10",
        "Maintainability",
        ("maintainability", "maintainable", "modular", "documentation", "coding standard"),
        "State maintainability expectations, such as documentation or modular boundaries.",
    ),
)

_VAGUE_TERMS = (
    "fast",
    "quickly",
    "user-friendly",
    "user friendly",
    "easy",
    "intuitive",
    "secure",
    "reliable",
    "scalable",
    "robust",
    "appropriate",
    "adequate",
    "as needed",
    "etc",
)

_MEASURABLE_RE = re.compile(
    r"\d+|percent|%|seconds?|minutes?|hours?|days?|milliseconds?|ms\b|chrome|firefox|safari|wcag",
    re.IGNORECASE,
)


def analyze_nfr(artifacts: list[Artifact]) -> NfrReport:
    report = NfrReport()
    if not artifacts:
        report.notes.append("Upload at least one artifact to run non-functional requirement gap analysis.")
    for category_id, name, keywords, recommendation in NFR_CATEGORIES:
        report.categories.append(_evaluate_category(artifacts, category_id, name, keywords, recommendation))
    report.notes.append(
        "This report covers non-functional requirements only. "
        "Functional gaps stay in Report 1 and the domain checklist stays in Report 2."
    )
    return report


_CROSS_DOC_NFR_KEYWORDS = (
    "encrypt",
    "encryption",
    "plain text",
    "personal data",
    "privacy",
    "session timeout",
    "response time",
    "fast",
    "user-friendly",
    "user friendly",
    "chrome",
    "mobile browser",
    "accessibility",
    "backup",
    "disaster recovery",
    "availability",
    "uptime",
    "audit log",
    "monitoring",
    "maintainab",
)


def nfr_statements(artifact: Artifact) -> list[str]:
    """Return non-functional statements that should be traced across documents."""

    statements: list[str] = []
    for raw in re.split(r"[\n]+", artifact.text):
        line = raw.strip(" -\t")
        if len(line) < 8:
            continue
        lowered = line.lower()
        if any(keyword in lowered for keyword in _CROSS_DOC_NFR_KEYWORDS):
            statements.append(line)
    return statements


def _evaluate_category(
    artifacts: list[Artifact],
    category_id: str,
    name: str,
    keywords: tuple[str, ...],
    recommendation: str,
) -> NfrCategoryResult:
    evidence: list[Evidence] = []
    vague: list[Evidence] = []
    measurable = False

    for artifact in artifacts:
        for statement in _matching_statements(artifact.text, keywords):
            item = Evidence(
                document=artifact.filename,
                artifact_kind=artifact.kind.label,
                excerpt=statement,
                location=name,
            )
            evidence.append(item)
            if _is_vague(statement):
                vague.append(item)
            if _MEASURABLE_RE.search(statement) and not _is_vague(statement):
                measurable = True
            elif _MEASURABLE_RE.search(statement):
                # A number plus vague wording is still only partial.
                measurable = measurable or False

    if not evidence:
        status = NfrStatus.MISSING
        recommendation_text = f"{name} are missing from the uploaded set. {recommendation}"
    elif measurable and not vague:
        status = NfrStatus.COVERED
        recommendation_text = f"Confirm the cited {name.lower()} are complete and testable."
    else:
        status = NfrStatus.PARTIAL
        if vague:
            recommendation_text = (
                f"{name} are mentioned, but some statements are vague or unmeasurable. {recommendation}"
            )
        else:
            recommendation_text = (
                f"{name} are mentioned without a measurable condition. {recommendation}"
            )

    return NfrCategoryResult(
        category_id=category_id,
        category=name,
        status=status,
        evidence=evidence,
        vague_statements=vague,
        recommendation=recommendation_text,
    )


def _matching_statements(text: str, keywords: tuple[str, ...]) -> list[str]:
    matches: list[str] = []
    for raw in re.split(r"[\n]+", text):
        line = re.sub(r"\s+", " ", raw).strip(" -\t")
        if not line:
            continue
        lowered = line.lower()
        if any(keyword in lowered for keyword in keywords):
            matches.append(line)
    return list(dict.fromkeys(matches))


def _is_vague(statement: str) -> bool:
    lowered = statement.lower()
    return any(term in lowered for term in _VAGUE_TERMS)
