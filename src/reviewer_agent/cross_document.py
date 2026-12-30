"""Heuristic comparison of uploaded requirement artifacts.

Findings name the source documents and quote the evidence. The comparison
looks for missing coverage, inconsistent required/optional statements,
opposite obligations, and contradictory numeric rules.
"""

from __future__ import annotations

import re
from collections import defaultdict
from functools import lru_cache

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
    "name", "greater", "function", "accept", "before", "application",
    "allow", "allows", "able", "provide", "provides", "ensure", "ensures",
    "each", "within", "want", "that", "have", "solution", "platform",
    "capability", "ability", "need", "needs", "shall", "must", "should",
    "will", "there", "other", "such", "only", "same", "been", "than",
    "field", "condition", "outcome", "rule", "through", "which", "where",
}

_DESIGN_SYNONYMS = {
    "login": {"login", "signin", "sign"},
    "signin": {"login", "signin", "sign"},
    "sign": {"login", "signin", "sign"},
}

_NUM = r"(?:(?:rs\.?|inr|usd|eur|gbp|[$₹€£])\s*)?(\d[\d,]*(?:\.\d+)?)"

_CONSTRAINTS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    (
        "password_min_length",
        "minimum password length",
        re.compile(
            r"password.{0,48}?(?:at least|minimum(?: length)?(?: of| is|:)?|min\.?)\s+(\d+)\s*(?:characters|chars)"
            r"|(?:at least|minimum(?: of)?)\s+(\d+)\s*(?:characters|chars).{0,24}password"
            r"|password.{0,40}length\s*<\s*(\d+)"
            r"|length\s*<\s*(\d+).{0,40}password",
            re.IGNORECASE,
        ),
    ),
    (
        "daily_transfer_limit",
        "daily transfer limit",
        re.compile(rf"daily[ _](?:transfer|transaction|payment)?[ _]?limit.{{0,48}}?{_NUM}", re.IGNORECASE),
    ),
    (
        "session_timeout_minutes",
        "session timeout",
        re.compile(r"(?:session|idle|inactivity)[ _]time-?out.{0,32}?(\d+)\s*min", re.IGNORECASE),
    ),
    (
        "lockout_attempts",
        "failed-attempt lockout",
        re.compile(
            r"(?:after|failed)\s+(\d+)\s+(?:consecutive\s+)?(?:failed\s+|invalid\s+|unsuccessful\s+)?(?:login\s+|sign[- ]in\s+)?attempts"
            r"|failed attempts\s*>=\s*(\d+)",
            re.IGNORECASE,
        ),
    ),
    (
        "otp_threshold",
        "one-time password threshold",
        re.compile(
            rf"(?:transfers?|amount|payment)s?\s+(?:of\s+)?{_NUM}\s+or more.{{0,48}}(?:one-time password|otp)"
            rf"|amount\s*>=\s*{_NUM}.{{0,24}}(?:one-time password|otp)"
            rf"|otp.{{0,24}}amount\s*>=\s*{_NUM}",
            re.IGNORECASE,
        ),
    ),
)

_OBLIGATION_RE = re.compile(
    r"\b(?P<subject>[A-Za-z][A-Za-z0-9 /_-]{2,40}?)\s+(?:field\s+)?(?:is|are|shall be|must be|should be|will be)\s+"
    r"(?P<mode>required|optional|mandatory)\b",
    re.IGNORECASE,
)
_NEGATIVE_RE = re.compile(r"\b(?:must not|shall not|should not|cannot|can not|can't|must never|shall never|may not|is not allowed|are not allowed|is prohibited)\b", re.I)
_POSITIVE_RE = re.compile(r"\b(?:must|shall|should|can|may|is allowed|are allowed|required)\b", re.I)
_NEGATION_WORDS = {"must", "shall", "should", "not", "cannot", "can", "never", "may", "allowed", "prohibited", "required"}

_UNITS = {
    "ms": ("time", 0.001), "millisecond": ("time", 0.001), "sec": ("time", 1), "second": ("time", 1),
    "min": ("time", 60), "minute": ("time", 60), "hr": ("time", 3600), "hour": ("time", 3600),
    "day": ("time", 86400), "week": ("time", 604800), "month": ("time", 2592000), "year": ("time", 31536000),
    "kb": ("size", 1), "mb": ("size", 1024), "gb": ("size", 1048576),
    "%": ("percent", 1), "percent": ("percent", 1),
}
_QUANTITY_RE = re.compile(
    r"(?<![\w.\-/])(?:(?:rs\.?|inr|usd|eur|gbp|[$₹€£])\s*)?(\d[\d,]*(?:\.\d+)?)"
    r"(?:[\s-]*(?:business |working |calendar )?(milliseconds?|ms|seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?|months?|years?|kb|mb|gb|percent|%))?",
    re.I,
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
_DOC_KINDS = {ArtifactKind.BRD, ArtifactKind.FSD, ArtifactKind.USER_STORIES}

_NFR_RE = re.compile(
    r"\b(?:encrypt\w*|plain ?text|personal data|privacy|session time-?out|response time|latency|throughput|"
    r"user[- ]friendly|chrome|firefox|safari|browsers?|accessib\w*|wcag|backups?|disaster recovery|"
    r"availability|uptime|audit (?:log|trail)s?|monitoring|maintainab\w*|scalab\w*|retention|rto|rpo|"
    r"concurrent users|performance)\b",
    re.I,
)
_NFR_SECTION_RE = re.compile(r"non[- ]?functional|\bnfrs?\b|quality attributes", re.I)

_AMBIGUOUS_RE = re.compile(
    r"\b(fast|quick(?:ly)?|user[- ]friendly|appropriate(?:ly)?|adequate(?:ly)?|timely|as needed|as appropriate|"
    r"as required|if possible|where possible|as soon as possible|asap|etc|and so on|and/or|seamless(?:ly)?|"
    r"robust|easy to use|intuitive|efficient(?:ly)?|reasonable|sufficient(?:ly)?|flexible|tbd|tbc|"
    r"to be (?:determined|decided|confirmed)|state[- ]of[- ]the[- ]art|best efforts?|minimi[sz]e|maximi[sz]e|"
    r"several|various|normally|usually)\b",
    re.I,
)
_PLACEHOLDER_RE = re.compile(r"\b(tbd|tbc|to be (?:determined|decided|confirmed))\b", re.I)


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
    findings.extend(find_conflicts(artifacts))
    findings.extend(_missing_coverage(artifacts))
    findings.extend(_ambiguous_statements(artifacts))
    report.findings = _dedupe(findings)
    if not report.findings:
        report.notes.append("No cross-document gaps were identified by the heuristic comparison.")
    return report


def item_evidence(item: ExtractedItem) -> Evidence:
    return Evidence(item.document, item.artifact_kind.label, _short(item.text, 400), item.location or item.item_id)


def is_nfr_item(item: ExtractedItem) -> bool:
    """True when V1 treats this extracted statement as a non-functional requirement."""

    return _is_nfr(item)


def extract_nfr_statements(artifacts: list[Artifact]) -> list[ExtractedItem]:
    """Return unique NFR statements using the V1 section and keyword extractors."""

    found: list[ExtractedItem] = []
    seen: set[tuple[str, str]] = set()
    for artifact in artifacts:
        for item in artifact.items:
            if not _is_nfr(item):
                continue
            key = (item.document, item.text.lower())
            if key in seen:
                continue
            seen.add(key)
            found.append(item)
    return found


def vague_term_in(text: str) -> str | None:
    """Return a vague or placeholder term when the statement is not already numeric."""

    match = _PLACEHOLDER_RE.search(text)
    if not match and not re.search(r"\d", text):
        match = _AMBIGUOUS_RE.search(text)
    return match.group(1).lower() if match else None


def unmeasurable_term_in(text: str) -> str | None:
    """Return a vague or placeholder term even when a number is also present."""

    match = _PLACEHOLDER_RE.search(text) or _AMBIGUOUS_RE.search(text)
    return match.group(1).lower() if match else None


def vague_terms_in(text: str) -> list[str]:
    """Return every vague or placeholder term in a statement."""

    found: list[str] = []
    for pattern in (_PLACEHOLDER_RE, _AMBIGUOUS_RE):
        for match in pattern.finditer(text):
            term = match.group(1).lower()
            if term not in found:
                found.append(term)
    return found


def assess_coverage(item: ExtractedItem, artifacts: list[Artifact]) -> tuple[str, ExtractedItem | None]:
    """Reuse V1 coverage matching: covered, partial, or missing against a document set."""

    if not artifacts:
        return "missing", None
    return _Target(artifacts).assess(item)


# ---------------------------------------------------------------- conflicts


def find_conflicts(artifacts: list[Artifact]) -> list[CrossDocFinding]:
    """Find conflicts across documents, or inside one when a single artifact is given."""

    internal = len(artifacts) == 1
    findings, used = _constraint_contradictions(artifacts, internal)
    findings.extend(_obligation_inconsistencies(artifacts, internal))
    findings.extend(_paired_conflicts(artifacts, internal, used))
    return findings


def _spans_documents(items: list[ExtractedItem], internal: bool) -> bool:
    return internal or len({(i.document, i.artifact_kind) for i in items}) > 1


def _constraint_contradictions(artifacts, internal):
    grouped: dict[str, list[tuple[ExtractedItem, str]]] = defaultdict(list)
    labels = {key: label for key, label, _pattern in _CONSTRAINTS}
    matched: dict[str, set[int]] = defaultdict(set)
    for artifact in artifacts:
        if artifact.kind == ArtifactKind.DESIGN:
            continue
        for item in artifact.items:
            for key, _label, pattern in _CONSTRAINTS:
                match = pattern.search(item.text)
                if match:
                    value = next(group for group in match.groups() if group)
                    value = _normalize_number(value)
                    matched[key].add(id(item))
                    if not any(i.document == item.document and v == value for i, v in grouped[key]):
                        grouped[key].append((item, value))

    findings, used = [], set()
    for key, hits in grouped.items():
        values = sorted({value for _item, value in hits}, key=float)
        if len(values) < 2 or not _spans_documents([i for i, _v in hits], internal):
            continue
        if not internal and not any(
            a.document != b.document and va != vb for a, va in hits for b, vb in hits
        ):
            continue
        used.update(matched[key])
        where = f"'{artifacts[0].filename}' states" if internal else "The uploaded documents state"
        findings.append(
            CrossDocFinding(
                category=CrossDocCategory.CONFLICTING,
                severity=FindingSeverity.HIGH,
                title=f"Conflicting {labels[key]}" + (f" in {artifacts[0].filename}" if internal else ""),
                description=f"{where} different values for {labels[key]}: {', '.join(values)}.",
                recommendation=f"Choose one {labels[key]} and update every document, design note, and logic rule to match.",
                evidence=[item_evidence(item) for item, _v in hits],
            )
        )
    return findings, used


def _obligation_inconsistencies(artifacts, internal):
    grouped: dict[str, list[tuple[ExtractedItem, str]]] = defaultdict(list)
    for artifact in artifacts:
        if artifact.kind not in _DOC_KINDS:
            continue
        for item in artifact.items:
            match = _OBLIGATION_RE.search(item.text)
            if not match:
                continue
            subject = re.sub(r"^(?:the|a|an|each|every)\s+", "", match.group("subject").strip().lower())
            mode = "optional" if match.group("mode").lower() == "optional" else "required"
            grouped[subject].append((item, mode))

    findings = []
    for subject, hits in grouped.items():
        if {mode for _i, mode in hits} != {"required", "optional"}:
            continue
        if not internal and not any(a.document != b.document and ma != mb for a, ma in hits for b, mb in hits):
            continue
        findings.append(
            CrossDocFinding(
                category=CrossDocCategory.CONFLICTING,
                severity=FindingSeverity.HIGH,
                title=f"{subject} is stated as both required and optional",
                description=f"The cited statements disagree on whether {subject} is required or optional.",
                recommendation=f"State one rule for {subject} and align every document.",
                evidence=[item_evidence(item) for item, _m in hits],
            )
        )
    return findings


def _quantities(text: str) -> list[tuple[str, float, str]]:
    found = []
    for match in _QUANTITY_RE.finditer(text):
        value = float(match.group(1).replace(",", ""))
        unit = (match.group(2) or "").lower()
        if unit and unit != "ms" and unit.endswith("s"):
            unit = unit[:-1]
        dimension, factor = _UNITS.get(unit, ("number", 1))
        found.append((dimension, value * factor, match.group(0).strip()))
    return found


def _paired_conflicts(artifacts, internal, used):
    """Compare closely worded statements for differing values or opposite polarity."""

    docs = [a for a in artifacts if a.kind in _DOC_KINDS]
    pairs = [(a, a) for a in docs] if internal else [(a, b) for i, a in enumerate(docs) for b in docs[i + 1 :]]
    findings = []
    reported: set[tuple[str, str]] = set()
    for left_doc, right_doc in pairs:
        index: dict[str, list[int]] = defaultdict(list)
        for j, item in enumerate(right_doc.items):
            for token in _stems(item.text):
                index[token].append(j)
        for i, left in enumerate(left_doc.items):
            left_tokens = _stems(left.text)
            if len(left_tokens) < 2:
                continue
            candidates = {j for token in left_tokens for j in index.get(token, ())}
            for j in sorted(candidates):
                if internal and j <= i:
                    continue
                right = right_doc.items[j]
                right_tokens = _stems(right.text)
                shared = left_tokens & right_tokens
                similarity = len(shared) / len(left_tokens | right_tokens)
                if len(shared) < 2 or similarity < 0.6:
                    continue
                key = tuple(sorted((left.text.lower(), right.text.lower())))
                if key in reported:
                    continue
                finding = None
                left_neg, right_neg = bool(_NEGATIVE_RE.search(left.text)), bool(_NEGATIVE_RE.search(right.text))
                if left_neg != right_neg and similarity >= 0.75:
                    positive = right if left_neg else left
                    if _POSITIVE_RE.search(positive.text):
                        finding = (
                            "Opposite obligations for the same behavior",
                            f"One statement requires or allows what the other forbids: \"{_short(left.text)}\" versus \"{_short(right.text)}\".",
                            "Resolve the contradiction so both statements describe one rule.",
                        )
                elif left_neg == right_neg and not (id(left) in used and id(right) in used):
                    lq, rq = _quantities(left.text), _quantities(right.text)
                    if len(lq) == 1 and len(rq) == 1 and lq[0][0] == rq[0][0] and lq[0][1] != rq[0][1]:
                        # Bare numbers need near-identical wording.
                        if lq[0][0] != "number" or similarity >= 0.8:
                            finding = (
                                f"Conflicting values: {lq[0][2]} and {rq[0][2]}",
                                f"Closely related statements give different values: \"{_short(left.text)}\" versus \"{_short(right.text)}\".",
                                "Confirm whether both statements describe the same rule, then align the value.",
                            )
                if finding:
                    reported.add(key)
                    findings.append(
                        CrossDocFinding(
                            category=CrossDocCategory.CONFLICTING,
                            severity=FindingSeverity.HIGH,
                            title=finding[0],
                            description=finding[1],
                            recommendation=finding[2],
                            evidence=[item_evidence(left), item_evidence(right)],
                        )
                    )
    return findings


# ---------------------------------------------------------------- coverage


def _stem(word: str) -> str:
    word = word.strip("'-")
    for suffix in ("ations", "ation", "ments", "ment", "ings", "ing", "ies", "ied", "ed", "es", "s", "ly"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            word = word[: -len(suffix)]
            break
    return word.rstrip("e") if len(word) > 4 else word


@lru_cache(maxsize=20000)
def _stems(text: str) -> frozenset[str]:
    text = re.sub(r"\b(?:log|sign)[ -]?(?:in|on)\b", "login", text.lower())
    words = re.findall(r"[a-z][a-z']+", text)
    keep = extract_keywords(" ".join(words), min_len=3)
    return frozenset(_stem(w) for w in keep if w not in _STOP_EXTRA and w not in _NEGATION_WORDS)


class _Target:
    def __init__(self, artifacts: list[Artifact]):
        self.artifacts = artifacts
        self.kind = artifacts[0].kind
        self.names = ", ".join(a.filename for a in artifacts)
        self.text = "\n".join(a.text for a in artifacts).lower()
        self.words = set(re.findall(r"[a-z0-9]+", self.text)) | set(extract_keywords(self.text))
        self.all_stems = set(_stems(self.text))
        self.items = [item for a in artifacts for item in a.items]
        self.index: dict[str, set[int]] = defaultdict(set)
        for i, item in enumerate(self.items):
            context = item.text if item.title == item.item_id else f"{item.text} {item.title}"
            for token in _stems(context):
                self.index[token].add(i)

    def assess(self, item: ExtractedItem) -> tuple[str, ExtractedItem | None]:
        if item.item_kind == "label":
            tokens = _label_tokens(item.text)
        elif item.item_kind == "rule":
            tokens = _rule_field_tokens(item)
        else:
            return self._assess_requirement(item)
        if not tokens:
            return "covered", None
        hits = sum(1 for t in tokens if _token_present(t, self.words) or _stem(t) in self.all_stems)
        if hits == len(tokens):
            return "covered", None
        return ("partial" if hits else "missing"), None

    def _assess_requirement(self, item: ExtractedItem):
        tokens = _stems(item.text)
        if not tokens:
            return "covered", None
        # An explicit cross-reference to the source ID counts as coverage.
        if not re.fullmatch(r"R\d+|AC-?\d+", item.item_id) and re.search(
            rf"(?<![\w-]){re.escape(item.item_id.lower())}(?![\w-])", self.text
        ):
            return "covered", None
        counts: dict[int, int] = defaultdict(int)
        for token in tokens:
            for i in self.index.get(token, ()):
                counts[i] += 1
        if not counts:
            return "missing", None
        best = max(counts, key=lambda i: (counts[i], len(tokens & _stems(self.items[i].text))))
        score = counts[best] / len(tokens)
        overall = len(tokens & self.all_stems) / len(tokens)
        if score >= 0.6 or (len(tokens) >= 6 and score >= 0.45 and overall >= 0.6):
            return "covered", self.items[best]
        if score >= 0.3 and (counts[best] >= 2 or len(tokens) <= 3):
            return "partial", self.items[best]
        return "missing", None


def _is_nfr(item: ExtractedItem) -> bool:
    return item.item_kind == "requirement" and bool(_NFR_SECTION_RE.search(item.title) or _NFR_RE.search(item.text))


def _missing_coverage(artifacts: list[Artifact]) -> list[CrossDocFinding]:
    by_kind: dict[ArtifactKind, list[Artifact]] = defaultdict(list)
    for artifact in artifacts:
        by_kind[artifact.kind].append(artifact)

    pairs = [(s, t, False) for s, t in _COVERAGE_PAIRS if s in by_kind and t in by_kind]
    # Non-functional statements are also checked in the reverse direction.
    for s, t, _ in list(pairs):
        if s in _DOC_KINDS and t in _DOC_KINDS and (t, s) not in _COVERAGE_PAIRS:
            pairs.append((t, s, True))

    findings: list[CrossDocFinding] = []
    for source_kind, target_kind, nfr_only in pairs:
        target = _Target(by_kind[target_kind])
        for source in by_kind[source_kind]:
            seen: set[str] = set()
            for item in source.items:
                if item.text.lower() in seen:
                    continue
                seen.add(item.text.lower())
                if source_kind == ArtifactKind.DESIGN and not _design_label_is_comparable(item.text):
                    continue
                nfr = _is_nfr(item)
                if nfr_only and not nfr:
                    continue
                # Check non-functional statements once, against the FSD when present.
                if nfr and source_kind == ArtifactKind.BRD and target_kind == ArtifactKind.USER_STORIES and ArtifactKind.FSD in by_kind:
                    continue
                if nfr and source_kind == ArtifactKind.FSD and target_kind == ArtifactKind.USER_STORIES and ArtifactKind.BRD in by_kind:
                    continue
                coverage, closest = target.assess(item)
                if coverage == "covered":
                    continue
                partial = coverage == "partial"
                if nfr:
                    title = f"Non-functional requirement {'only partly covered' if partial else 'missing'} in {target_kind.label}"
                else:
                    subject = item.title if item.item_kind != "requirement" else (
                        item.item_id if item.title == item.item_id else f"{item.item_id} ({item.title})"
                    )
                    title = f"{subject} is {'only partly covered' if partial else 'not covered'} in {target_kind.label}"
                evidence = [item_evidence(item)]
                if partial and closest is not None:
                    evidence.append(item_evidence(closest))
                else:
                    evidence.append(Evidence(target.names, target_kind.label, "No matching statement found.", "document set"))
                findings.append(
                    CrossDocFinding(
                        category=CrossDocCategory.PARTIAL if partial else CrossDocCategory.MISSING,
                        severity=FindingSeverity.HIGH
                        if not partial and source_kind in {ArtifactKind.BRD, ArtifactKind.LOGIC_SHEET}
                        else FindingSeverity.MEDIUM,
                        title=title,
                        description=(
                            f"{source_kind.label} '{source.filename}' states \"{_short(item.text)}\", "
                            f"and {target_kind.label} ({target.names}) "
                            + ("has related wording but does not fully cover it." if partial else "does not cover it.")
                        ),
                        recommendation=(
                            f"Add the missing behavior to the {target_kind.label}, "
                            f"or record that this {source_kind.label} item is out of scope."
                        ),
                        evidence=evidence,
                    )
                )
    return findings


def _design_label_is_comparable(label: str) -> bool:
    words = re.findall(r"[A-Za-z]{3,}", label)
    generic = {"login", "home", "page", "screen", "frame", "button", "title", "portal", "retail", "banking"}
    if not words or label.lower() in {"retail banking portal", "document"}:
        return False
    return any(word.lower() not in generic for word in words) and len(label) >= 4


def _token_present(token: str, target_tokens: set[str]) -> bool:
    return token in target_tokens or any(s in target_tokens for s in _DESIGN_SYNONYMS.get(token, ()))


def _label_tokens(text: str) -> list[str]:
    skip = {"the", "and", "for", "screen", "page", "button"}
    return [word for word in re.findall(r"[a-z0-9]+", text.lower()) if len(word) >= 3 and word not in skip]


def _rule_field_tokens(item: ExtractedItem) -> list[str]:
    match = re.search(r"field:\s*([^;]+)", item.text, re.IGNORECASE)
    source = match.group(1) if match else item.text
    return sorted(t for t in extract_keywords(source, min_len=4) if t not in _STOP_EXTRA and t != "id")


# ---------------------------------------------------------------- ambiguity


def _ambiguous_statements(artifacts: list[Artifact]) -> list[CrossDocFinding]:
    findings: list[CrossDocFinding] = []
    for artifact in artifacts:
        if artifact.kind == ArtifactKind.DESIGN:
            continue
        for item in artifact.items:
            match = _PLACEHOLDER_RE.search(item.text)
            if not match and not re.search(r"\d", item.text):
                match = _AMBIGUOUS_RE.search(item.text)
            if not match:
                continue
            findings.append(
                CrossDocFinding(
                    category=CrossDocCategory.AMBIGUOUS,
                    severity=FindingSeverity.MEDIUM,
                    title=f"Ambiguous requirement in {artifact.filename}",
                    description=(
                        f"{artifact.kind.label} '{artifact.filename}' uses \"{match.group(1).lower()}\" without a measurable condition: "
                        f"\"{_short(item.text)}\"."
                    ),
                    recommendation="Replace the vague wording with a measurable rule, limit, or acceptance condition.",
                    evidence=[item_evidence(item)],
                )
            )
    return findings


def _normalize_number(value: str) -> str:
    number = float(value.replace(",", ""))
    return str(int(number)) if number.is_integer() else str(number)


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
    category_order = {c: i for i, c in enumerate((CrossDocCategory.CONFLICTING, CrossDocCategory.MISSING, CrossDocCategory.PARTIAL, CrossDocCategory.AMBIGUOUS))}
    unique.sort(key=lambda f: (severity_order[f.severity], category_order.get(f.category, 9)))
    return unique
