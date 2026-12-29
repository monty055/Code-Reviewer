"""Advanced requirement checks on top of the extracted artifact items.

Covers duplicate requirements, contradictory statements inside one document,
missing expected sections for each document type, and a comparison of an
older and a newer version of the same document.
"""

from __future__ import annotations

import re

from .requirement_gap_models import (
    Artifact,
    ArtifactKind,
    CrossDocCategory,
    CrossDocFinding,
    Evidence,
    ExtractedItem,
    FindingSeverity,
    LogicRule,
    VersionChange,
    VersionComparison,
)

EXPECTED_SECTIONS: dict[ArtifactKind, tuple[tuple[str, tuple[str, ...]], ...]] = {
    ArtifactKind.BRD: (
        ("Purpose or objectives", ("purpose", "objective", "business goal", "why")),
        ("Scope", ("scope", "in scope", "out of scope")),
        ("Stakeholders or users", ("stakeholder", "audience", "customer", "user")),
        ("Business requirements", ("requirement", "business rule", "feature", "shall", "must")),
        ("Assumptions or constraints", ("assumption", "constraint", "dependency", "limitation")),
    ),
    ArtifactKind.FSD: (
        ("Functional behavior", ("functional", "behavior", "shall", "must", "function")),
        ("User interface", ("screen", "interface", "field", "button", "ui")),
        ("Business rules", ("rule", "validation", "limit", "required", "optional")),
        ("Error handling", ("error", "invalid", "reject", "failure", "locked")),
        ("External interfaces", ("api", "integration", "endpoint", "external interface")),
    ),
    ArtifactKind.USER_STORIES: (
        ("User story statement", ("as a", "i want", "so that")),
        ("Acceptance criteria", ("acceptance criteria", "ac-", "given", "must", "cannot")),
    ),
    ArtifactKind.DESIGN: (
        ("Screen or frame names", ("screen", "login", "frame", "page")),
        ("Visible labels", ("email", "password", "button", "submit", "sign")),
    ),
    ArtifactKind.LOGIC_SHEET: (
        ("Rule identifier", ("rule_id", "rule id")),
        ("Condition", ("condition", "when", "if")),
        ("Outcome", ("outcome", "then", "action", "result")),
    ),
}


def find_duplicates(artifacts: list[Artifact]) -> list[CrossDocFinding]:
    findings: list[CrossDocFinding] = []
    for artifact in artifacts:
        items = _requirement_items(artifact)
        for index, left in enumerate(items):
            for right in items[index + 1 :]:
                if left.item_id == right.item_id and left.text == right.text:
                    continue
                if not _is_duplicate(left.text, right.text):
                    continue
                findings.append(
                    CrossDocFinding(
                        category=CrossDocCategory.DUPLICATE,
                        severity=FindingSeverity.MEDIUM,
                        title=f"Duplicate requirement in {artifact.filename}",
                        description=(
                            f"'{artifact.filename}' states the same requirement more than once: "
                            f"\"{_short(left.text)}\" and \"{_short(right.text)}\"."
                        ),
                        recommendation="Keep one statement and remove or merge the duplicate so later changes cannot drift apart.",
                        evidence=[
                            _item_evidence(left),
                            _item_evidence(right),
                        ],
                    )
                )
    return _unique_findings(findings)


def find_internal_contradictions(artifacts: list[Artifact]) -> list[CrossDocFinding]:
    """Flag contradictory numeric or polarity statements inside one document."""

    findings: list[CrossDocFinding] = []
    for artifact in artifacts:
        findings.extend(_numeric_contradictions_in_text(artifact))
        findings.extend(_polarity_contradictions(artifact))
    return findings


def find_missing_sections(artifacts: list[Artifact]) -> list[CrossDocFinding]:
    findings: list[CrossDocFinding] = []
    for artifact in artifacts:
        expected = EXPECTED_SECTIONS.get(artifact.kind, ())
        haystack = _section_haystack(artifact)
        for section_name, keywords in expected:
            if any(keyword in haystack for keyword in keywords):
                continue
            findings.append(
                CrossDocFinding(
                    category=CrossDocCategory.MISSING_SECTION,
                    severity=FindingSeverity.MEDIUM,
                    title=f"{artifact.kind.label} is missing a {section_name.lower()} section",
                    description=(
                        f"{artifact.kind.label} '{artifact.filename}' has no {section_name.lower()} "
                        f"section. Expected signals include: {', '.join(keywords)}."
                    ),
                    recommendation=(
                        f"Add a {section_name.lower()} section to this {artifact.kind.label}, "
                        "or state explicitly that the section does not apply."
                    ),
                    evidence=[
                        Evidence(
                            document=artifact.filename,
                            artifact_kind=artifact.kind.label,
                            excerpt=f"No {section_name.lower()} section was found.",
                            location="document structure",
                        )
                    ],
                )
            )
    return findings


def compare_versions(older: Artifact, newer: Artifact) -> VersionComparison:
    older_items = _requirement_items(older)
    newer_items = _requirement_items(newer)
    comparison = VersionComparison(
        older_document=older.filename,
        newer_document=newer.filename,
        document_kind=newer.kind.label if newer.kind == older.kind else f"{older.kind.label} / {newer.kind.label}",
    )

    used_newer: set[int] = set()
    for old_item in older_items:
        match_index = _best_version_match(old_item, newer_items, used_newer)
        if match_index is None:
            comparison.removed.append(
                VersionChange(
                    change="removed",
                    item_id=old_item.item_id,
                    older_text=old_item.text,
                    newer_text="",
                    older_document=older.filename,
                    newer_document=newer.filename,
                    older_location=old_item.location,
                )
            )
            continue
        used_newer.add(match_index)
        new_item = newer_items[match_index]
        if _normalize(old_item.text) == _normalize(new_item.text):
            comparison.unchanged_count += 1
        else:
            comparison.changed.append(
                VersionChange(
                    change="changed",
                    item_id=new_item.item_id,
                    older_text=old_item.text,
                    newer_text=new_item.text,
                    older_document=older.filename,
                    newer_document=newer.filename,
                    older_location=old_item.location,
                    newer_location=new_item.location,
                )
            )

    for index, new_item in enumerate(newer_items):
        if index in used_newer:
            continue
        comparison.added.append(
            VersionChange(
                change="added",
                item_id=new_item.item_id,
                older_text="",
                newer_text=new_item.text,
                older_document=older.filename,
                newer_document=newer.filename,
                newer_location=new_item.location,
            )
        )
    return comparison


def extracted_requirement_list(artifacts: list[Artifact]) -> list[dict]:
    rows: list[dict] = []
    for artifact in artifacts:
        for item in artifact.items:
            rows.append(
                {
                    "document": artifact.filename,
                    "artifact_kind": artifact.kind.label,
                    "item_id": item.item_id,
                    "item_kind": item.item_kind,
                    "text": item.text,
                    "location": item.location,
                }
            )
    return rows


def _requirement_items(artifact: Artifact) -> list[ExtractedItem]:
    requirements = [item for item in artifact.items if item.item_kind in {"requirement", "rule", "label"}]
    return requirements or list(artifact.items)


def _is_duplicate(left: str, right: str) -> bool:
    left_norm = _normalize(left)
    right_norm = _normalize(right)
    if not left_norm or not right_norm:
        return False
    if left_norm == right_norm:
        return True
    left_tokens = set(left_norm.split())
    right_tokens = set(right_norm.split())
    if not left_tokens or not right_tokens:
        return False
    overlap = len(left_tokens & right_tokens) / len(left_tokens | right_tokens)
    return overlap >= 0.86 and abs(len(left_norm) - len(right_norm)) <= 24


def _best_version_match(old_item: ExtractedItem, newer_items: list[ExtractedItem], used: set[int]) -> int | None:
    best_index = None
    best_score = 0.0
    old_tokens = set(_normalize(old_item.text).split())
    for index, new_item in enumerate(newer_items):
        if index in used:
            continue
        if _normalize(old_item.text) == _normalize(new_item.text):
            return index
        new_tokens = set(_normalize(new_item.text).split())
        if not old_tokens or not new_tokens:
            continue
        score = len(old_tokens & new_tokens) / len(old_tokens | new_tokens)
        if score > best_score:
            best_score = score
            best_index = index
    if best_index is not None and best_score >= 0.45:
        return best_index
    return None


_PASSWORD_RE = re.compile(
    r"password.{0,48}?(?:at least|minimum(?: of)?)\s+(\d+)|(?:at least|minimum(?: of)?)\s+(\d+)\s*(?:characters|chars).{0,24}password",
    re.IGNORECASE,
)
_LIMIT_RE = re.compile(r"daily(?:\s+transfer)?\s+limit.{0,24}?(\d+)", re.IGNORECASE)


def _numeric_contradictions_in_text(artifact: Artifact) -> list[CrossDocFinding]:
    findings: list[CrossDocFinding] = []
    for label, pattern in (("minimum password length", _PASSWORD_RE), ("daily transfer limit", _LIMIT_RE)):
        hits: list[tuple[str, str]] = []
        for match in pattern.finditer(artifact.text):
            value = next((group for group in match.groups() if group), None)
            if value:
                hits.append((value, _excerpt(artifact.text, match.start(), match.end())))
        values = {value for value, _excerpt_text in hits}
        if len(values) < 2:
            continue
        findings.append(
            CrossDocFinding(
                category=CrossDocCategory.CONFLICTING,
                severity=FindingSeverity.HIGH,
                title=f"Contradictory {label} in {artifact.filename}",
                description=f"'{artifact.filename}' states more than one {label}: {', '.join(sorted(values))}.",
                recommendation=f"Keep one {label} in this document.",
                evidence=[
                    Evidence(artifact.filename, artifact.kind.label, excerpt, label)
                    for _value, excerpt in hits
                ],
            )
        )
    return findings


def _polarity_contradictions(artifact: Artifact) -> list[CrossDocFinding]:
    findings: list[CrossDocFinding] = []
    sentences = [part.strip() for part in re.split(r"[\n.]+", artifact.text) if part.strip()]
    required = [sentence for sentence in sentences if re.search(r"\bmust\b|\bshall\b|\brequired\b", sentence, re.I)]
    forbidden = [sentence for sentence in sentences if re.search(r"\bmust not\b|\bshall not\b|\bcannot\b|\bmust never\b", sentence, re.I)]
    for positive in required:
        pos_tokens = set(_normalize(positive).split()) - {"must", "shall", "required", "the", "a"}
        for negative in forbidden:
            neg_tokens = set(_normalize(negative).split()) - {"must", "shall", "not", "cannot", "never", "the", "a"}
            shared = pos_tokens & neg_tokens
            if len(shared) < 2:
                continue
            findings.append(
                CrossDocFinding(
                    category=CrossDocCategory.CONFLICTING,
                    severity=FindingSeverity.HIGH,
                    title=f"Contradictory statements in {artifact.filename}",
                    description=(
                        f"'{artifact.filename}' both requires and forbids the same behavior: "
                        f"\"{_short(positive)}\" versus \"{_short(negative)}\"."
                    ),
                    recommendation="Resolve the contradiction so the document states one rule.",
                    evidence=[
                        Evidence(artifact.filename, artifact.kind.label, positive, "required"),
                        Evidence(artifact.filename, artifact.kind.label, negative, "forbidden"),
                    ],
                )
            )
    return findings


def _section_haystack(artifact: Artifact) -> str:
    parts = [artifact.text.lower()]
    if artifact.kind == ArtifactKind.LOGIC_SHEET:
        for rule in artifact.rules:
            parts.extend(rule.fields.keys())
            parts.append(rule.summary.lower())
    return "\n".join(parts)


def _item_evidence(item: ExtractedItem) -> Evidence:
    return Evidence(
        document=item.document,
        artifact_kind=item.artifact_kind.label,
        excerpt=item.text,
        location=item.location or item.item_id,
    )


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", text.lower())).strip()


def _short(text: str, limit: int = 160) -> str:
    compact = re.sub(r"\s+", " ", text).strip()
    return compact if len(compact) <= limit else compact[: limit - 1].rstrip() + "…"


def _excerpt(text: str, start: int, end: int) -> str:
    return re.sub(r"\s+", " ", text[max(0, start - 40) : min(len(text), end + 40)]).strip()


def _unique_findings(findings: list[CrossDocFinding]) -> list[CrossDocFinding]:
    seen: set[tuple[str, str]] = set()
    unique: list[CrossDocFinding] = []
    for finding in findings:
        key = (finding.title, finding.description)
        if key in seen:
            continue
        seen.add(key)
        unique.append(finding)
    return unique
