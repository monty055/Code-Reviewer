"""Heuristic comparison of uploaded requirement artifacts.

Findings name the source documents and quote the evidence. The comparison
looks for missing coverage, inconsistent required/optional statements, and
contradictory numeric rules.
"""

from __future__ import annotations

import re
from collections import defaultdict

from .requirement_gap_models import (
    Artifact,
    ArtifactKind,
    CrossDocCategory,
    CrossDocFinding,
    CrossDocumentReport,
    Evidence,
    ExtractedItem,
    FindingSeverity,
)
from .text_utils import extract_keywords

_STOP_EXTRA = {
    "customer", "customers", "portal", "every", "successful", "using",
    "their", "them", "they", "account", "accounts", "screen", "accepts",
    "send", "more", "least", "after", "require", "required", "optional",
    "name", "greater", "function", "accept", "before", "their",
}

_DESIGN_SYNONYMS = {
    "login": {"login", "signin", "sign"},
    "signin": {"login", "signin", "sign"},
    "sign": {"login", "signin", "sign"},
}

_CONSTRAINTS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    (
        "password_min_length",
        "minimum password length",
        re.compile(
            r"password.{0,48}?(?:at least|minimum(?: of)?|min(?:imum)?)\s+(\d+)"
            r"|(?:at least|minimum(?: of)?)\s+(\d+)\s*(?:characters|chars).{0,24}password"
            r"|password.{0,40}length\s*<\s*(\d+)"
            r"|length\s*<\s*(\d+).{0,40}password",
            re.IGNORECASE,
        ),
    ),
    (
        "daily_transfer_limit",
        "daily transfer limit",
        re.compile(
            r"daily(?:\s+transfer)?\s+limit.{0,24}?(\d+(?:\.\d+)?)"
            r"|daily_transfer_limit.{0,48}?(\d+(?:\.\d+)?)"
            r"|exceed\s+(\d+(?:\.\d+)?)",
            re.IGNORECASE,
        ),
    ),
    (
        "session_timeout_minutes",
        "session timeout",
        re.compile(r"session\s+timeout.{0,32}?(\d+)\s*minutes?", re.IGNORECASE),
    ),
    (
        "lockout_attempts",
        "failed-attempt lockout",
        re.compile(
            r"(?:after|failed)\s+(\d+)\s+(?:consecutive\s+)?(?:failed\s+)?(?:login\s+|sign[- ]in\s+)?attempts"
            r"|failed attempts\s*>=\s*(\d+)",
            re.IGNORECASE,
        ),
    ),
    (
        "otp_threshold",
        "one-time password threshold",
        re.compile(
            r"(?:transfers?|amount|payment)s?\s+(?:of\s+)?(\d+)\s+or more.{0,48}(?:one-time password|otp)"
            r"|amount\s*>=\s*(\d+).{0,24}(?:one-time password|otp)"
            r"|otp.{0,24}amount\s*>=\s*(\d+)",
            re.IGNORECASE,
        ),
    ),
)

_OBLIGATION_RE = re.compile(
    r"\b(?P<subject>[A-Za-z][A-Za-z0-9 /_-]{2,40}?)\s+(?:name\s+)?is\s+(?P<mode>required|optional|mandatory)\b",
    re.IGNORECASE,
)

_COVERAGE_PAIRS: tuple[tuple[ArtifactKind, ArtifactKind], ...] = (
    (ArtifactKind.BRD, ArtifactKind.FSD),
    (ArtifactKind.BRD, ArtifactKind.USER_STORIES),
    (ArtifactKind.FSD, ArtifactKind.USER_STORIES),
    (ArtifactKind.USER_STORIES, ArtifactKind.FSD),
    (ArtifactKind.LOGIC_SHEET, ArtifactKind.FSD),
    (ArtifactKind.LOGIC_SHEET, ArtifactKind.USER_STORIES),
    (ArtifactKind.DESIGN, ArtifactKind.USER_STORIES),
    (ArtifactKind.DESIGN, ArtifactKind.FSD),
)


def compare_artifacts(artifacts: list[Artifact]) -> CrossDocumentReport:
    names = [f"{artifact.kind.label}: {artifact.filename}" for artifact in artifacts]
    report = CrossDocumentReport(artifacts=names)
    if len(artifacts) < 2:
        report.notes.append(
            "Report 1 needs at least two uploaded artifacts. "
            "Upload another document, design, or logic sheet to compare coverage."
        )
        return report

    findings: list[CrossDocFinding] = []
    findings.extend(_constraint_contradictions(artifacts))
    findings.extend(_obligation_inconsistencies(artifacts))
    findings.extend(_missing_coverage(artifacts))
    findings.extend(_missing_nfr_coverage(artifacts))
    findings.extend(_ambiguous_statements(artifacts))
    report.findings = _dedupe(findings)
    if not report.findings:
        report.notes.append("No cross-document gaps were identified by the heuristic comparison.")
    return report


def _missing_coverage(artifacts: list[Artifact]) -> list[CrossDocFinding]:
    by_kind: dict[ArtifactKind, list[Artifact]] = defaultdict(list)
    for artifact in artifacts:
        by_kind[artifact.kind].append(artifact)

    findings: list[CrossDocFinding] = []
    for source_kind, target_kind in _COVERAGE_PAIRS:
        sources = by_kind.get(source_kind) or []
        targets = by_kind.get(target_kind) or []
        if not sources or not targets:
            continue
        target_text = "\n".join(artifact.text for artifact in targets).lower()
        target_names = ", ".join(artifact.filename for artifact in targets)
        for source in sources:
            for item in _coverage_items(source):
                coverage = _coverage_level(item, target_text)
                if coverage == "covered":
                    continue
                category = CrossDocCategory.PARTIAL if coverage == "partial" else CrossDocCategory.MISSING
                findings.append(
                    CrossDocFinding(
                        category=category,
                        severity=_coverage_severity(source_kind, target_kind),
                        title=(
                            f"{item.title} is only partly covered in {target_kind.label}"
                            if category == CrossDocCategory.PARTIAL
                            else f"{item.title} is not covered in {target_kind.label}"
                        ),
                        description=(
                            f"{source.kind.label} '{source.filename}' states \"{_short(item.text)}\", "
                            f"and {target_kind.label} ({target_names}) "
                            + (
                                "mentions related wording but does not fully cover that statement."
                                if category == CrossDocCategory.PARTIAL
                                else "does not cover that statement."
                            )
                        ),
                        recommendation=(
                            f"Add the missing behavior to the {target_kind.label}, "
                            f"or record that {source.kind.label} item as out of scope."
                        ),
                        evidence=[
                            Evidence(
                                document=source.filename,
                                artifact_kind=source.kind.label,
                                excerpt=_short(item.text),
                                location=item.location or item.item_id,
                            ),
                            Evidence(
                                document=target_names,
                                artifact_kind=target_kind.label,
                                excerpt="No matching statement found.",
                                location="document set",
                            ),
                        ],
                    )
                )
    return findings


def _missing_nfr_coverage(artifacts: list[Artifact]) -> list[CrossDocFinding]:
    """Compare non-functional statements across requirements documents."""

    from .nfr_analysis import nfr_statements

    sources = [
        artifact
        for artifact in artifacts
        if artifact.kind in {ArtifactKind.BRD, ArtifactKind.FSD, ArtifactKind.USER_STORIES}
    ]
    findings: list[CrossDocFinding] = []
    for source in sources:
        targets = [artifact for artifact in sources if artifact.filename != source.filename]
        if not targets:
            continue
        for statement in nfr_statements(source):
            item = ExtractedItem(
                item_id="NFR",
                title="Non-functional requirement",
                text=statement,
                item_kind="requirement",
                document=source.filename,
                artifact_kind=source.kind,
                location=_location_for_statement(source, statement),
            )
            for target in targets:
                coverage = _coverage_level(item, target.text.lower())
                if coverage == "covered":
                    continue
                category = CrossDocCategory.PARTIAL if coverage == "partial" else CrossDocCategory.MISSING
                findings.append(
                    CrossDocFinding(
                        category=category,
                        severity=FindingSeverity.MEDIUM,
                        title=(
                            f"Non-functional requirement only partly covered in {target.filename}"
                            if category == CrossDocCategory.PARTIAL
                            else f"Non-functional requirement missing from {target.filename}"
                        ),
                        description=(
                            f"{source.kind.label} '{source.filename}' states \"{_short(statement)}\", "
                            f"and {target.kind.label} '{target.filename}' does not cover that non-functional requirement."
                        ),
                        recommendation=(
                            f"Carry this non-functional requirement into {target.filename}, "
                            "or record that it does not apply to that document."
                        ),
                        evidence=[
                            Evidence(
                                source.filename,
                                source.kind.label,
                                statement,
                                _location_for_statement(source, statement),
                            ),
                            Evidence(target.filename, target.kind.label, "No matching non-functional statement found.", "document"),
                        ],
                    )
                )
    return findings


def _coverage_items(artifact: Artifact) -> list[ExtractedItem]:
    if artifact.kind == ArtifactKind.DESIGN:
        return [item for item in artifact.items if _design_label_is_comparable(item.text)]
    if artifact.kind == ArtifactKind.LOGIC_SHEET:
        return list(artifact.items)
    # Compare requirement statements, not every feature heading.
    requirements = [item for item in artifact.items if item.item_kind == "requirement"]
    return requirements or [item for item in artifact.items if item.item_kind == "feature"]


def _design_label_is_comparable(label: str) -> bool:
    words = [word for word in re.findall(r"[A-Za-z]{3,}", label)]
    if not words:
        return False
    generic = {"login", "home", "page", "screen", "frame", "button", "title", "portal", "retail", "banking"}
    if label.lower() in {"retail banking portal", "document"}:
        return False
    return any(word.lower() not in generic for word in words) and len(label) >= 4


def _coverage_level(item: ExtractedItem, target_text: str) -> str:
    if _item_covered(item, target_text):
        return "covered"
    tokens = [token for token in _content_tokens(item.text) if not token.isdigit() and len(token) >= 5]
    if not tokens:
        tokens = _label_tokens(item.text) if item.item_kind == "label" else _content_tokens(item.text)
    if not tokens:
        return "missing"
    target_tokens = set(re.findall(r"[a-z0-9]+", target_text.lower()))
    hits = sum(1 for token in tokens if _token_present(token, target_tokens, target_text))
    if hits:
        return "partial"
    return "missing"


def _item_covered(item: ExtractedItem, target_text: str) -> bool:
    target_tokens = set(_content_tokens(target_text))
    # Also keep shorter design words such as "sign".
    target_tokens.update(re.findall(r"[a-z0-9]+", target_text.lower()))

    if item.item_kind == "label":
        tokens = _label_tokens(item.text)
        if not tokens:
            return True
        return all(_token_present(token, target_tokens, target_text) for token in tokens)

    if item.item_kind == "rule":
        field_tokens = _rule_field_tokens(item)
        if not field_tokens:
            return True
        return all(_token_present(token, target_tokens, target_text) for token in field_tokens)

    tokens = [token for token in _content_tokens(item.text) if not token.isdigit() and len(token) >= 5]
    if not tokens:
        tokens = [token for token in _content_tokens(item.text) if not token.isdigit()]
    if not tokens:
        return True
    hits = sum(1 for token in tokens if _token_present(token, target_tokens, target_text))
    token_covered = hits >= max(1, (len(tokens) * 3 + 4) // 5)
    if hits == len(tokens):
        return True
    bigrams = _content_bigrams(item.text)
    if bigrams:
        normalized_target = _normalize_phrase(target_text)
        phrase_covered = any(bigram in normalized_target for bigram in bigrams)
        return token_covered and phrase_covered
    return token_covered


def _content_bigrams(text: str) -> list[str]:
    words = [
        word
        for word in re.findall(r"[a-z0-9]+", text.lower().replace("-", " "))
        if len(word) >= 4 and word not in _STOP_EXTRA
    ]
    return [f"{left} {right}" for left, right in zip(words, words[1:])]


def _normalize_phrase(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", text.lower().replace("-", " "))).strip()


def _token_present(token: str, target_tokens: set[str], target_text: str) -> bool:
    if token in target_tokens:
        return True
    if len(token) >= 5 and re.search(rf"\b{re.escape(token)}\b", target_text):
        return True
    for synonym in _DESIGN_SYNONYMS.get(token, ()):
        if synonym in target_tokens:
            return True
    return False


def _label_tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    skip = {"the", "and", "for", "screen", "page", "button"}
    return [word for word in words if len(word) >= 3 and word not in skip]


def _rule_field_tokens(item: ExtractedItem) -> list[str]:
    # Logic items store "field: daily_transfer_limit; ..." in the summary.
    match = re.search(r"field:\s*([^;]+)", item.text, re.IGNORECASE)
    source = match.group(1) if match else item.text
    return [token for token in _content_tokens(source) if not token.isdigit() and token not in {"field"}]


def _content_tokens(text: str) -> list[str]:
    keywords = extract_keywords(text, min_len=4)
    tokens = [token for token in keywords if token not in _STOP_EXTRA]
    tokens.extend(re.findall(r"\d+", text))
    return list(dict.fromkeys(tokens))


def _coverage_severity(source_kind: ArtifactKind, target_kind: ArtifactKind) -> FindingSeverity:
    if source_kind in {ArtifactKind.BRD, ArtifactKind.LOGIC_SHEET}:
        return FindingSeverity.HIGH
    if source_kind == ArtifactKind.DESIGN:
        return FindingSeverity.MEDIUM
    return FindingSeverity.MEDIUM


def _constraint_contradictions(artifacts: list[Artifact]) -> list[CrossDocFinding]:
    grouped: dict[str, list[tuple[Artifact, str, str]]] = defaultdict(list)
    labels = {key: label for key, label, _pattern in _CONSTRAINTS}

    for artifact in artifacts:
        for key, _label, pattern in _CONSTRAINTS:
            for match in pattern.finditer(artifact.text):
                value = next((group for group in match.groups() if group), None)
                if not value:
                    continue
                excerpt = _excerpt_around(artifact.text, match.start(), match.end())
                grouped[key].append((artifact, _normalize_number(value), excerpt))

    findings: list[CrossDocFinding] = []
    for key, hits in grouped.items():
        values = {value for _artifact, value, _excerpt in hits}
        if len(values) < 2:
            continue
        evidence = []
        seen_docs: set[tuple[str, str]] = set()
        for artifact, value, excerpt in hits:
            marker = (artifact.filename, value)
            if marker in seen_docs:
                continue
            seen_docs.add(marker)
            evidence.append(
                Evidence(
                    document=artifact.filename,
                    artifact_kind=artifact.kind.label,
                    excerpt=excerpt,
                    location=_location_for_statement(artifact, excerpt),
                )
            )
        rendered = ", ".join(sorted(values))
        findings.append(
            CrossDocFinding(
                category=CrossDocCategory.CONFLICTING,
                severity=FindingSeverity.HIGH,
                title=f"Conflicting {labels[key]}",
                description=(
                    f"The uploaded documents state different values for {labels[key]}: {rendered}."
                ),
                recommendation=f"Choose one {labels[key]} and update every document, design note, and logic rule to match.",
                evidence=evidence,
            )
        )
    return findings


def _obligation_inconsistencies(artifacts: list[Artifact]) -> list[CrossDocFinding]:
    grouped: dict[str, list[tuple[Artifact, str, str]]] = defaultdict(list)
    for artifact in artifacts:
        for match in _OBLIGATION_RE.finditer(artifact.text):
            subject = re.sub(r"\s+", " ", match.group("subject")).strip().lower()
            mode = match.group("mode").lower()
            if mode == "mandatory":
                mode = "required"
            excerpt = _excerpt_around(artifact.text, match.start(), match.end())
            grouped[subject].append((artifact, mode, excerpt))

    findings: list[CrossDocFinding] = []
    for subject, hits in grouped.items():
        modes = {mode for _artifact, mode, _excerpt in hits}
        if modes != {"required", "optional"}:
            continue
        evidence = [
            Evidence(
                document=artifact.filename,
                artifact_kind=artifact.kind.label,
                excerpt=excerpt,
                location=_location_for_statement(artifact, excerpt),
            )
            for artifact, _mode, excerpt in hits
        ]
        findings.append(
            CrossDocFinding(
                category=CrossDocCategory.CONFLICTING,
                severity=FindingSeverity.HIGH,
                title=f"{subject} is required in one document and optional in another",
                description=(
                    f"The uploaded documents disagree on whether {subject} is required or optional."
                ),
                recommendation=f"State one rule for {subject} and align the BRD, FSD, stories, and logic sheet.",
                evidence=evidence,
            )
        )
    return findings


_AMBIGUOUS_TERMS = (
    "fast",
    "user-friendly",
    "user friendly",
    "appropriate",
    "adequate",
    "timely",
    "as needed",
    "etc.",
    "and so on",
    "seamless",
    "robust",
    "easy to use",
)


def _ambiguous_statements(artifacts: list[Artifact]) -> list[CrossDocFinding]:
    findings: list[CrossDocFinding] = []
    for artifact in artifacts:
        if artifact.kind == ArtifactKind.DESIGN:
            continue
        for item in artifact.items:
            if item.item_kind not in {"requirement", "rule", "feature"}:
                continue
            lowered = item.text.lower()
            term = next((candidate for candidate in _AMBIGUOUS_TERMS if candidate in lowered), "")
            if not term:
                continue
            if re.search(r"\d", item.text):
                continue
            findings.append(
                CrossDocFinding(
                    category=CrossDocCategory.AMBIGUOUS,
                    severity=FindingSeverity.MEDIUM,
                    title=f"Ambiguous requirement in {artifact.filename}",
                    description=(
                        f"{artifact.kind.label} '{artifact.filename}' uses \"{term}\" without a measurable condition: "
                        f"\"{_short(item.text)}\"."
                    ),
                    recommendation="Replace the vague wording with a measurable rule, limit, or acceptance condition.",
                    evidence=[
                        Evidence(
                            document=artifact.filename,
                            artifact_kind=artifact.kind.label,
                            excerpt=_short(item.text),
                            location=item.location or item.item_id,
                        )
                    ],
                )
            )
    return findings


def _location_for_statement(artifact: Artifact, statement: str) -> str:
    needle_tokens = set(re.findall(r"[a-z0-9]+", statement.lower()))
    best_location = ""
    best_score = 0
    for item in artifact.items:
        item_tokens = set(re.findall(r"[a-z0-9]+", item.text.lower()))
        score = len(needle_tokens & item_tokens)
        if score > best_score:
            best_score = score
            best_location = item.location or item.item_id
    if best_location:
        return best_location
    if artifact.items:
        return artifact.items[0].location or "document"
    return "document"


def _normalize_number(value: str) -> str:
    if "." in value:
        return str(float(value))
    return str(int(value))


def _excerpt_around(text: str, start: int, end: int, radius: int = 70) -> str:
    left = max(0, start - radius)
    right = min(len(text), end + radius)
    if left > 0:
        boundary = text.find(" ", left, start)
        if boundary != -1:
            left = boundary + 1
    if right < len(text):
        boundary = text.rfind(" ", end, right)
        if boundary != -1:
            right = boundary
    excerpt = re.sub(r"\s+", " ", text[left:right]).strip()
    return excerpt


def _short(text: str, limit: int = 180) -> str:
    compact = re.sub(r"\s+", " ", text).strip()
    if len(compact) <= limit:
        return compact
    return compact[: limit - 1].rstrip() + "…"


def _dedupe(findings: list[CrossDocFinding]) -> list[CrossDocFinding]:
    seen: set[tuple[str, str, str]] = set()
    unique: list[CrossDocFinding] = []
    for finding in findings:
        key = (finding.category.value, finding.title, finding.description)
        if key in seen:
            continue
        seen.add(key)
        unique.append(finding)
    severity_order = {FindingSeverity.HIGH: 0, FindingSeverity.MEDIUM: 1, FindingSeverity.LOW: 2}
    unique.sort(key=lambda item: (severity_order[item.severity], item.category.value, item.title))
    return unique
