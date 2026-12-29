"""Assess uploaded artifacts against selected standards-library entries.

The checklist comes only from the versioned library. This module does not
invent standards, clause numbers, or compliance conclusions.
"""

from __future__ import annotations

import re

from .requirement_gap_models import (
    Artifact,
    ChecklistResult,
    Evidence,
    FindingSeverity,
    StandardsReport,
)
from .standards_library import LibraryEntry, load_library, selected_entries

_VAGUE = ("fast", "user-friendly", "user friendly", "appropriate", "adequate", "as needed", "etc")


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
    if not artifacts:
        report.notes.append("Upload at least one artifact to run the standards checklist.")
        report.results = [_uncovered(entry) for entry in entries]
        return report

    report.results = [_evaluate_entry(entry, artifacts) for entry in entries]
    report.notes.append(
        "This is a readiness assessment against the selected library entries. "
        "It is not a compliance certification."
    )
    report.notes.append(
        "Applicable frameworks are included only when selected for this run."
    )
    return report


def accept_library_citations(candidate_ids: list[str], allowed_ids: set[str]) -> list[str]:
    """Keep only citations that name a library entry selected for this run."""

    kept: list[str] = []
    for item_id in candidate_ids:
        cleaned = (item_id or "").strip()
        if cleaned in allowed_ids and cleaned not in kept:
            kept.append(cleaned)
    return kept


def _evaluate_entry(entry: LibraryEntry, artifacts: list[Artifact]) -> ChecklistResult:
    evidence: list[Evidence] = []
    vague_only = False
    for artifact in artifacts:
        excerpt, location = _first_keyword_hit(artifact, entry.match_keywords)
        if not excerpt:
            continue
        evidence.append(
            Evidence(
                document=artifact.filename,
                artifact_kind=artifact.kind.label,
                excerpt=excerpt,
                location=location,
            )
        )
        if any(term in excerpt.lower() for term in _VAGUE) and not re.search(r"\d", excerpt):
            vague_only = True
    if evidence and not vague_only:
        status = "Addressed"
        covered = True
        severity = FindingSeverity.LOW
        recommendation = (
            f"Confirm the cited text is specific enough for {entry.id} "
            f"({entry.reference}). This is not a compliance conclusion."
        )
    elif evidence:
        status = "Partial"
        covered = False
        severity = FindingSeverity.MEDIUM
        recommendation = (
            f"Replace the vague wording with a measurable requirement for library entry {entry.id}."
        )
    else:
        return _uncovered(entry)
    return ChecklistResult(
        item_id=entry.id,
        title=entry.reference,
        expectation=entry.requirement,
        covered=covered,
        severity=severity,
        evidence=evidence,
        recommendation=recommendation,
        status=status,
        framework=entry.framework,
        version=entry.version,
        reference=entry.reference,
        applicability=entry.applicability,
        source_url=entry.source_url,
    )


def _uncovered(entry: LibraryEntry) -> ChecklistResult:
    return ChecklistResult(
        item_id=entry.id,
        title=entry.reference,
        expectation=entry.requirement,
        covered=False,
        severity=FindingSeverity.HIGH,
        evidence=[],
        recommendation=(
            f"Add a requirement that addresses library entry {entry.id}, "
            "or record that this entry is out of scope for the run."
        ),
        status="Not addressed",
        framework=entry.framework,
        version=entry.version,
        reference=entry.reference,
        applicability=entry.applicability,
        source_url=entry.source_url,
    )


def _first_keyword_hit(artifact: Artifact, keywords: tuple[str, ...]) -> tuple[str, str]:
    if not keywords:
        return "", ""
    for item in artifact.items:
        lowered = item.text.lower()
        if any(keyword in lowered for keyword in keywords):
            return re.sub(r"\s+", " ", item.text).strip(), item.location or item.item_id
    lowered = artifact.text.lower()
    for keyword in keywords:
        idx = lowered.find(keyword)
        if idx < 0:
            continue
        start = max(0, idx - 50)
        end = min(len(artifact.text), idx + len(keyword) + 70)
        excerpt = re.sub(r"\s+", " ", artifact.text[start:end]).strip()
        return excerpt, _location_near(artifact, excerpt)
    return "", ""


def _location_near(artifact: Artifact, excerpt: str) -> str:
    needle = excerpt[:40].lower()
    for item in artifact.items:
        if needle and needle[:20] in item.text.lower():
            return item.location or item.item_id
    if artifact.items:
        return artifact.items[0].location or "document"
    return "document"
