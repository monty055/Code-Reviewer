"""Score extracted requirements for clarity, testability, completeness, atomicity, and consistency."""

from __future__ import annotations

import re

from .cross_document import unmeasurable_term_in, vague_term_in
from .requirement_gap_models import (
    Artifact,
    CrossDocFinding,
    DimensionScore,
    ExtractedItem,
    QualityReport,
    RequirementQualityScore,
)

_SCORED_KINDS = {"requirement", "rule"}
_MODAL_RE = re.compile(
    r"\b(?:shall|must|should|will|cannot|can't|must not|shall not|required|optional|may)\b",
    re.I,
)
_VERB_RE = re.compile(
    r"\b(?:shall|must|should|will|can|cannot|accepts?|rejects?|sends?|stores?|encrypt\w*|"
    r"locks?|requires?|allows?|provides?|displays?|works?|defaults?|creates?|updates?|"
    r"deletes?|validat\w*|logs?|records?)\b",
    re.I,
)
_AND_SPLIT_RE = re.compile(r"\b(?:and|or)\b", re.I)
_SENTENCE_RE = re.compile(r"[.!?]+")
_NUMBER_RE = re.compile(r"\d")
_PRONOUN_RE = re.compile(r"\b(?:it|they|them|this|that|these|those)\b", re.I)
_RULE_FIELD_RE = re.compile(r"\b(?:field|condition|outcome)\s*:", re.I)


def score_requirements(
    artifacts: list[Artifact],
    findings: list[CrossDocFinding] | None = None,
) -> QualityReport:
    findings = findings or []
    conflict_excerpts = _excerpts_for(findings, "Conflicting")
    duplicate_excerpts = _excerpts_for(findings, "Duplicate")
    scores: list[RequirementQualityScore] = []
    for item in _scored_items(artifacts):
        scores.append(_score_item(item, conflict_excerpts, duplicate_excerpts))
    average = round(sum(item.overall for item in scores) / len(scores), 1) if scores else 0.0
    notes = [
        "Scores run from 0 to 100. Each dimension lists the reasons that lowered or supported the score.",
        "Heuristic scoring uses wording, measurable conditions, and conflicts already found in the uploaded set.",
    ]
    if not scores:
        notes.append("No requirements or logic rules were extracted to score.")
    return QualityReport(scores=scores, average_overall=average, notes=notes)


def _scored_items(artifacts: list[Artifact]) -> list[ExtractedItem]:
    items: list[ExtractedItem] = []
    seen: set[tuple[str, str, str]] = set()
    for artifact in artifacts:
        for item in artifact.items:
            if item.item_kind not in _SCORED_KINDS:
                continue
            key = (item.document, item.item_id, item.text)
            if key in seen:
                continue
            seen.add(key)
            items.append(item)
    return items


def _score_item(
    item: ExtractedItem,
    conflict_excerpts: set[str],
    duplicate_excerpts: set[str],
) -> RequirementQualityScore:
    clarity = _clarity(item)
    testability = _testability(item)
    completeness = _completeness(item)
    atomicity = _atomicity(item)
    consistency = _consistency(item, conflict_excerpts, duplicate_excerpts)
    overall = round(
        (clarity.score + testability.score + completeness.score + atomicity.score + consistency.score) / 5
    )
    reasons = [
        f"Clarity {clarity.score}: {clarity.reasons[0]}",
        f"Testability {testability.score}: {testability.reasons[0]}",
        f"Completeness {completeness.score}: {completeness.reasons[0]}",
        f"Atomicity {atomicity.score}: {atomicity.reasons[0]}",
        f"Consistency {consistency.score}: {consistency.reasons[0]}",
    ]
    return RequirementQualityScore(
        item_id=item.item_id,
        text=item.text,
        document=item.document,
        artifact_kind=item.artifact_kind.label,
        location=item.location,
        item_kind=item.item_kind,
        clarity=clarity,
        testability=testability,
        completeness=completeness,
        atomicity=atomicity,
        consistency=consistency,
        overall=overall,
        reasons=reasons,
    )


def _clarity(item: ExtractedItem) -> DimensionScore:
    score = 100
    reasons: list[str] = []
    words = item.text.split()
    vague = vague_term_in(item.text) or unmeasurable_term_in(item.text)
    if vague:
        score -= 35
        reasons.append(f'Uses vague wording "{vague}" that a reader cannot interpret the same way.')
    if len(words) < 5:
        score -= 25
        reasons.append("The statement is too short to name the actor, action, and condition.")
    if not _VERB_RE.search(item.text) and item.item_kind != "rule":
        score -= 15
        reasons.append("No clear action verb was found.")
    if _PRONOUN_RE.search(item.text) and len(words) < 12:
        score -= 10
        reasons.append("A pronoun is used without a nearby named subject.")
    if not reasons:
        reasons.append("The statement names a concrete action without vague placeholders.")
    return DimensionScore("clarity", _clamp(score), reasons)


def _testability(item: ExtractedItem) -> DimensionScore:
    score = 100
    reasons: list[str] = []
    vague = unmeasurable_term_in(item.text)
    has_number = bool(_NUMBER_RE.search(item.text))
    has_modal = bool(_MODAL_RE.search(item.text))
    if vague:
        score -= 40
        reasons.append(f'"{vague}" is not measurable, so a pass or fail result cannot be judged.')
    if not has_number and not has_modal and item.item_kind != "rule":
        score -= 25
        reasons.append("No measurable value, limit, or obligation verb was found.")
    if item.item_kind == "rule" and not _RULE_FIELD_RE.search(item.text) and not has_number:
        score -= 20
        reasons.append("The logic rule does not state a field, condition, or numeric threshold.")
    if has_number and not vague:
        reasons.append("A numeric or named condition can be checked with a test.")
    if not reasons:
        reasons.append("The obligation can be checked against an observable outcome.")
    return DimensionScore("testability", _clamp(score), reasons)


def _completeness(item: ExtractedItem) -> DimensionScore:
    score = 100
    reasons: list[str] = []
    if item.item_kind == "rule":
        missing = [name for name in ("field", "condition", "outcome") if f"{name}:" not in item.text.lower()]
        if missing:
            score -= 20 * len(missing)
            reasons.append("The logic rule is missing " + ", ".join(missing) + ".")
        else:
            reasons.append("The logic rule names a field, a condition, and an outcome.")
    else:
        if not _VERB_RE.search(item.text):
            score -= 30
            reasons.append("The requirement does not state what the system must do.")
        if not _MODAL_RE.search(item.text) and not _NUMBER_RE.search(item.text):
            score -= 20
            reasons.append("The requirement does not state whether the behavior is mandatory or optional.")
        if len(item.text.split()) < 6:
            score -= 15
            reasons.append("The requirement omits the condition or the expected result.")
        if not reasons:
            reasons.append("The requirement states an action and enough context to implement it.")
    return DimensionScore("completeness", _clamp(score), reasons)


def _atomicity(item: ExtractedItem) -> DimensionScore:
    score = 100
    reasons: list[str] = []
    sentences = [part for part in _SENTENCE_RE.split(item.text) if part.strip()]
    obligations = len(_MODAL_RE.findall(item.text))
    conjunctions = len(_AND_SPLIT_RE.findall(item.text))
    if len(sentences) > 1:
        score -= 25
        reasons.append("The statement contains more than one sentence and may hide two requirements.")
    if obligations > 1:
        score -= 20
        reasons.append("More than one obligation verb appears in the same statement.")
    if conjunctions >= 2 or (conjunctions == 1 and obligations >= 1 and " and " in item.text.lower() and len(item.text.split()) > 16):
        score -= 15
        reasons.append("Joined clauses may need to be split so each requirement can be tested on its own.")
    if not reasons:
        reasons.append("The statement describes one behavior that can be accepted or rejected on its own.")
    return DimensionScore("atomicity", _clamp(score), reasons)


def _consistency(
    item: ExtractedItem,
    conflict_excerpts: set[str],
    duplicate_excerpts: set[str],
) -> DimensionScore:
    score = 100
    reasons: list[str] = []
    excerpt = item.text.strip().lower()
    if any(excerpt in cited or cited in excerpt for cited in conflict_excerpts):
        score -= 45
        reasons.append("This statement conflicts with another requirement in the uploaded set.")
    if any(excerpt in cited or cited in excerpt for cited in duplicate_excerpts):
        score -= 15
        reasons.append("The same requirement is repeated, so later edits can drift apart.")
    if not reasons:
        reasons.append("No conflicting or duplicate statement was found for this requirement.")
    return DimensionScore("consistency", _clamp(score), reasons)


def _excerpts_for(findings: list[CrossDocFinding], category: str) -> set[str]:
    excerpts: set[str] = set()
    for finding in findings:
        if finding.category.value != category:
            continue
        for evidence in finding.evidence:
            excerpts.add(evidence.excerpt.strip().lower())
    return excerpts


def _clamp(score: int) -> int:
    return max(0, min(100, score))
