"""Assess uploaded artifacts against selected standards-library entries.

The checklist comes only from the versioned library. This module does not
invent standards, clause numbers, or compliance conclusions.

A match rule is one or more groups joined by `` + ``. Every group must occur
in the same statement. Alternatives inside a group are separated by ``|``,
and ``*`` matches any run of letters inside a word.
"""

from __future__ import annotations

import re
from functools import lru_cache

from .requirement_gap_models import (
    Artifact,
    ArtifactKind,
    ChecklistResult,
    Evidence,
    ExtractedItem,
    FindingSeverity,
    StandardsReport,
)
from .standards_library import LibraryEntry, Threshold, load_library, selected_entries

ADDRESSED = "Addressed"
PARTIAL = "Partial"
NOT_ADDRESSED = "Not addressed"
MAX_EVIDENCE = 3

_VAGUE_RE = re.compile(
    r"\b(?:appropriate(?:ly)?|adequate(?:ly)?|as needed|as required|as applicable|where possible|if possible|"
    r"where applicable|reasonabl[ey]|sufficient(?:ly)?|industry standard|best practices?|etc|tbd|tbc|"
    r"to be (?:determined|decided|confirmed)|may be considered|should be considered|nice to have)\b"
)
_EXCLUDED_RE = re.compile(
    r"\b(?:out of scope|not in scope|not applicable|not required|not needed|will not be (?:implemented|supported|provided)|"
    r"(?:is|are) not supported|future (?:phase|release)|deferred|descoped|won't have)\b"
)

_WORD_NUMBERS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30,
}
_N = r"(\d+(?:\.\d+)?|" + "|".join(_WORD_NUMBERS) + r")"
_TIME = {
    "ms": 0.001, "msec": 0.001, "millisecond": 0.001, "s": 1, "sec": 1, "second": 1,
    "min": 60, "minute": 60, "h": 3600, "hr": 3600, "hour": 3600, "day": 86400,
    "week": 604800, "month": 2629800, "year": 31557600, "yr": 31557600,
}
_PATTERNS = {
    "duration": re.compile(
        rf"(?<![\w.]){_N}\s*(?:(?:business|working|calendar|consecutive)\s+)?"
        r"(milliseconds?|msecs?|ms|seconds?|secs?|s|minutes?|mins?|hours?|hrs?|h|days?|weeks?|months?|years?|yrs?)\b"
    ),
    "length": re.compile(rf"(?<![\w.]){_N}\s*(?:characters?|chars?)\b"),
    "attempts": re.compile(
        rf"(?<![\w.]){_N}\s*(?:(?:consecutive|failed|invalid|unsuccessful|incorrect|wrong|bad|login|log in|sign in|"
        r"authentication|password|access)\s+){0,4}(?:attempts?|tries|retries|failures?)\b"
    ),
    "ratio": re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*:\s*1\b"),
    "percent": re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(?:%|percent|per cent)"),
    "pixels": re.compile(r"(?<![\w.])(\d+)(?:\s*(?:x|by|×)\s*\d+)?\s*(?:css\s*)?(?:px|pixels?)\b"),
    "number": re.compile(r"(?<![\w.])(\d*\.\d+|\d+)(?![\w.]*\d)"),
}


def analyze_standards(
    artifacts: list[Artifact],
    domain_id: str,
    framework_ids: list[str] | None = None,
) -> StandardsReport:
    library = load_library()
    domain, entries, framework_names = selected_entries(domain_id, framework_ids)
    report = StandardsReport(
        domain_id=domain.domain_id,
        domain_label=domain.label,
        checklist_name=f"Standards library {library.library_version}: {domain.label}",
        library_version=library.library_version,
        framework_names=framework_names,
        disclaimer=library.disclaimer,
    )
    statements = evidence_statements(artifacts)
    report.results = [_evaluate_entry(entry, statements) for entry in entries]
    if not artifacts:
        report.notes.append("Upload at least one artifact to run the standards checklist.")
        return report
    report.notes.append(
        "This is a readiness assessment against the selected library entries. "
        "It is not a compliance certification."
    )
    report.notes.append("Applicable frameworks are included only when selected for this run.")
    return report


def evidence_statements(artifacts: list[Artifact]) -> list[ExtractedItem]:
    """Statements that can support a standards entry. Design labels cannot."""

    return [item for a in artifacts if a.kind != ArtifactKind.DESIGN for item in a.items]


def accept_library_citations(candidate_ids: list[str], allowed_ids: set[str]) -> list[str]:
    """Keep only citations that name a library entry selected for this run."""

    kept: list[str] = []
    for item_id in candidate_ids:
        cleaned = (item_id or "").strip()
        if cleaned in allowed_ids and cleaned not in kept:
            kept.append(cleaned)
    return kept


@lru_cache(maxsize=50000)
def normalize(text: str) -> str:
    text = text.lower().replace("’", "'")
    text = re.sub(r"[-_/–—]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _alternative(alt: str) -> str:
    alt = normalize(alt)
    body = r"[a-z0-9]*".join(re.escape(part) for part in alt.split("*"))
    return body


@lru_cache(maxsize=None)
def _compile(rule: str) -> tuple[re.Pattern[str], ...]:
    groups = []
    for group in rule.split(" + "):
        alts = "|".join(_alternative(a) for a in group.split("|") if a.strip())
        groups.append(re.compile(rf"(?<![a-z0-9])(?:{alts})(?![a-z0-9])"))
    return tuple(groups)


def matches(rule: str, text: str) -> bool:
    return all(group.search(text) for group in _compile(rule))


def _any(rules: tuple[str, ...], text: str) -> bool:
    return any(matches(rule, text) for rule in rules)


def _values(threshold: Threshold, text: str) -> list[float]:
    if threshold.near:
        hit = _compile(threshold.near)[0].search(text)
        if hit:
            window = text[hit.end() : hit.end() + 60]
            # Stop at the next metric so one metric's value is not read for another.
            window = re.split(r"\b(?:lcp|inp|cls|largest contentful|interaction to next|cumulative layout)\b", window)[0]
            found = _extract(threshold.kind, window)
            if found:
                return found[:1]
            before = _extract(threshold.kind, text[max(0, hit.start() - 30) : hit.start()])
            return before[-1:]
    return _extract(threshold.kind, text)


def _extract(kind: str, text: str) -> list[float]:
    values = []
    for match in _PATTERNS[kind].finditer(text):
        raw = match.group(1)
        value = float(_WORD_NUMBERS.get(raw, raw))
        if kind == "duration":
            unit = match.group(2)
            if unit not in _TIME:
                unit = unit[:-1]
            value *= _TIME[unit]
        values.append(value)
    return values


def check_threshold(threshold: Threshold, texts: list[str]) -> str:
    """Return '' when the stated values satisfy the limit, else the reason."""

    values = [v for text in texts for v in _values(threshold, normalize(text))]
    if not values:
        return f"The cited text does not state a value ({threshold.label})." if threshold.required else ""
    if threshold.op == "present":
        return ""
    # One statement may mention several numbers (for example 4.5:1 and 3:1),
    # so judge each statement by its most favorable value.
    for text in texts:
        found = _values(threshold, normalize(text))
        if not found:
            continue
        if threshold.op == "min" and max(found) < threshold.value - 1e-9:
            return f"The stated value falls short of the standard ({threshold.label})."
        if threshold.op == "max" and min(found) > threshold.value + 1e-9:
            return f"The stated value exceeds the standard's limit ({threshold.label})."
    return ""


def to_evidence(item: ExtractedItem) -> Evidence:
    excerpt = re.sub(r"\s+", " ", item.text).strip()
    if len(excerpt) > 400:
        excerpt = excerpt[:399].rstrip() + "…"
    return Evidence(item.document, item.artifact_kind.label, excerpt, item.location or item.item_id)


def _pick(items: list[ExtractedItem]) -> list[ExtractedItem]:
    """Prefer one statement per document before adding more from the same one."""

    unique: dict[str, ExtractedItem] = {}
    for item in items:
        unique.setdefault(normalize(item.text), item)
    ordered = list(unique.values())
    first: dict[str, ExtractedItem] = {}
    for item in ordered:
        first.setdefault(item.document, item)
    picked = list(first.values())
    picked += [item for item in ordered if item not in picked]
    return picked[:MAX_EVIDENCE]


def build_result(
    entry: LibraryEntry, status: str, evidence: list[Evidence], recommendation: str, assessed_by: str = "heuristic"
) -> ChecklistResult:
    severity = {ADDRESSED: FindingSeverity.LOW, PARTIAL: FindingSeverity.MEDIUM}.get(status, FindingSeverity.HIGH)
    return ChecklistResult(
        item_id=entry.id,
        title=entry.title or entry.reference,
        expectation=entry.requirement,
        covered=status == ADDRESSED,
        severity=severity,
        evidence=evidence,
        recommendation=recommendation,
        status=status,
        framework=entry.framework,
        version=entry.version,
        reference=entry.reference,
        applicability=entry.applicability,
        source_url=entry.source_url,
        assessed_by=assessed_by,
    )


def not_addressed(entry: LibraryEntry, assessed_by: str = "heuristic") -> ChecklistResult:
    return build_result(
        entry,
        NOT_ADDRESSED,
        [],
        f"Add a requirement that addresses {entry.id} ({entry.title}), or record that this entry is out of scope.",
        assessed_by,
    )


def _evaluate_entry(entry: LibraryEntry, statements: list[ExtractedItem]) -> ChecklistResult:
    strong: list[ExtractedItem] = []
    weak: list[ExtractedItem] = []
    excluded: list[ExtractedItem] = []
    for item in statements:
        text = normalize(item.text)
        if _any(entry.match_keywords, text):
            (excluded if _EXCLUDED_RE.search(text) else strong).append(item)
        elif entry.partial_keywords and _any(entry.partial_keywords, text) and not _EXCLUDED_RE.search(text):
            weak.append(item)

    if strong:
        concrete = [i for i in strong if not _VAGUE_RE.search(normalize(i.text)) or re.search(r"\d", i.text)]
        chosen = _pick(concrete or strong)
        evidence = [to_evidence(i) for i in chosen]
        if not concrete:
            return build_result(entry, PARTIAL, evidence, f"Replace the vague wording with a specific, testable requirement for {entry.id}.")
        if entry.threshold:
            problem = check_threshold(entry.threshold, [i.text for i in concrete])
            if problem:
                failing = [i for i in concrete if _values(entry.threshold, normalize(i.text)) and check_threshold(entry.threshold, [i.text])]
                evidence = [to_evidence(i) for i in _pick(failing or concrete)]
                return build_result(entry, PARTIAL, evidence, f"{problem} State a value that meets {entry.id}.")
        return build_result(
            entry, ADDRESSED, evidence,
            f"Confirm the cited text fully covers {entry.id} ({entry.reference}). This is not a compliance conclusion.",
        )
    if weak:
        return build_result(
            entry, PARTIAL, [to_evidence(i) for i in _pick(weak)],
            f"Only related wording was found. Add a specific requirement for {entry.id}: {entry.requirement}",
        )
    if excluded:
        result = not_addressed(entry)
        result.evidence = [to_evidence(i) for i in _pick(excluded)]
        result.recommendation = f"The cited text appears to exclude or defer this. Confirm whether {entry.id} applies."
        return result
    return not_addressed(entry)
