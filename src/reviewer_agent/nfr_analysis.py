"""Security and non-functional requirement gap analysis.

This report is separate from the document-gap and standards reports. It reuses
V1 NFR statement extraction, then classifies each statement into a fixed set of
quality categories.
"""

from __future__ import annotations

import re

from .cross_document import extract_nfr_statements, is_nfr_item, vague_terms_in
from .requirement_gap_models import Artifact, Evidence, ExtractedItem, NfrCategoryResult, NfrReport

NFR_CATEGORIES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "security",
        "Security",
        (
            "encrypt", "plain text", "plaintext", "password", "authentication", "authori",
            "access control", "lock", "otp", "one-time password", "mfa", "tls", "https",
            "session timeout", "session time-out", "security",
        ),
    ),
    (
        "performance",
        "Performance and scalability",
        (
            "response time", "latency", "throughput", "performance", "scalab",
            "concurrent", "fast", "quickly",
        ),
    ),
    (
        "availability",
        "Availability and reliability",
        ("availability", "uptime", "reliab", "failover", "sla", "recovery time"),
    ),
    (
        "accessibility",
        "Accessibility",
        ("accessib", "wcag", "screen reader", "aria", "contrast", "keyboard"),
    ),
    (
        "usability",
        "Usability",
        ("usab", "user-friendly", "user friendly", "intuitive", "easy to use", "ux"),
    ),
    (
        "compatibility",
        "Browser and device compatibility",
        ("chrome", "firefox", "safari", "edge", "browser", "mobile", "device", "responsive", "ios", "android"),
    ),
    (
        "backup",
        "Backup and disaster recovery",
        ("backup", "disaster recovery", "rto", "rpo", "restore", "failover"),
    ),
    (
        "privacy",
        "Data privacy",
        ("privacy", "personal data", "pii", "gdpr", "dpdp", "consent", "retention", "personal information"),
    ),
    (
        "logging",
        "Logging and monitoring",
        ("audit log", "audit trail", "logging", "monitor", "observab", "alert"),
    ),
    (
        "maintainability",
        "Maintainability",
        ("maintainab", "modular", "technical debt", "code quality", "supportab"),
    ),
)

_MEASURABLE_RE = re.compile(
    r"\d|encrypt|plain text|chrome|firefox|safari|wcag|rto|rpo|backup|audit",
    re.I,
)


def analyze_nfr_gaps(artifacts: list[Artifact]) -> NfrReport:
    statements = _candidate_statements(artifacts)
    results = [_assess_category(category_id, label, keywords, statements) for category_id, label, keywords in NFR_CATEGORIES]
    notes = [
        "This report covers security and non-functional requirements only. It is separate from document gaps and the standards library.",
        "NFR statements are collected with the V1 extractor, then matched to each category by wording.",
        "Covered means a measurable statement addresses the category. Partial means the topic is mentioned but vague, unmeasurable, or incomplete.",
    ]
    if not statements:
        notes.append("No requirement statements were extracted, so every category is missing.")
    return NfrReport(categories=results, notes=notes)


def _candidate_statements(artifacts: list[Artifact]) -> list[ExtractedItem]:
    found = list(extract_nfr_statements(artifacts))
    seen = {(item.document, item.text.lower()) for item in found}
    for artifact in artifacts:
        for item in artifact.items:
            if item.item_kind not in {"requirement", "rule"}:
                continue
            key = (item.document, item.text.lower())
            if key in seen:
                continue
            if is_nfr_item(item) or _matches_any_category(item.text):
                seen.add(key)
                found.append(item)
    return found


def _assess_category(
    category_id: str,
    label: str,
    keywords: tuple[str, ...],
    statements: list[ExtractedItem],
) -> NfrCategoryResult:
    matched = [item for item in statements if _matches(item, keywords)]
    vague_flags: list[str] = []
    evidence: list[Evidence] = []
    references: list[str] = []
    measurable = False
    for item in matched:
        vague = vague_terms_in(item.text)
        for term in vague:
            vague_flags.append(f'{item.document}: "{term}" in "{_short(item.text)}"')
        if _MEASURABLE_RE.search(item.text) and not vague:
            measurable = True
        evidence.append(
            Evidence(
                document=item.document,
                artifact_kind=item.artifact_kind.label,
                excerpt=item.text,
                location=item.location or item.item_id,
            )
        )
        ref = f"{item.artifact_kind.label} / {item.document}"
        if item.location:
            ref += f" ({item.location})"
        if ref not in references:
            references.append(ref)

    if not matched:
        status = "missing"
        recommendation = f"Add a measurable {label.lower()} requirement, or record that the category is out of scope."
    elif vague_flags and not measurable:
        status = "partial"
        recommendation = (
            f"Replace vague {label.lower()} wording with a measurable condition, threshold, or acceptance rule."
        )
    elif vague_flags or not measurable:
        status = "partial"
        recommendation = (
            f"Keep the {label.lower()} statements that are already specific, and make the remaining wording measurable."
        )
    else:
        status = "covered"
        recommendation = f"Keep the cited {label.lower()} statements aligned across the BRD, FSD, and stories."

    return NfrCategoryResult(
        category_id=category_id,
        category=label,
        status=status,
        evidence=evidence[:6],
        document_references=references,
        vague_flags=vague_flags,
        recommendation=recommendation,
    )


def _matches_any_category(text: str) -> bool:
    lowered = text.lower()
    return any(_keyword_in(lowered, keyword) for _id, _label, keywords in NFR_CATEGORIES for keyword in keywords)


def _matches(item: ExtractedItem, keywords: tuple[str, ...]) -> bool:
    haystack = f"{item.title} {item.text}".lower()
    return any(_keyword_in(haystack, keyword) for keyword in keywords)


def _keyword_in(haystack: str, keyword: str) -> bool:
    if keyword.endswith(" ") or " " in keyword or "-" in keyword:
        return keyword in haystack
    return re.search(rf"(?<![a-z]){re.escape(keyword)}", haystack) is not None


def _short(text: str, limit: int = 120) -> str:
    compact = re.sub(r"\s+", " ", text).strip()
    return compact if len(compact) <= limit else compact[: limit - 1].rstrip() + "…"
