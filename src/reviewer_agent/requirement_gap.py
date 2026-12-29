"""Orchestrate multi-document requirement gap analysis.

The document-gap report compares uploaded artifacts, including version
comparison when an older and a newer upload are marked. The standards report
assesses the same set against selected entries from the controlled library.
Heuristic analysis always runs. An optional LLM pass may add notes only when
it cites library entry IDs; failures fall back to the heuristic reports.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .advanced_analysis import (
    compare_versions,
    find_duplicates,
    find_internal_contradictions,
    find_missing_sections,
)
from .artifact_ingest import ArtifactIngestError, ingest_figma_url, ingest_path
from .cross_document import compare_artifacts
from .llm_client import is_configured
from .requirement_gap_models import Artifact, ArtifactKind, RequirementGapBundle, VersionComparison
from .standards_analysis import accept_library_citations, analyze_standards
from .standards_library import load_library, selected_entries

SAMPLE_DIRNAME = "requirement_gap"

SAMPLE_FILES: tuple[tuple[ArtifactKind, str], ...] = (
    (ArtifactKind.BRD, "brd.md"),
    (ArtifactKind.FSD, "fsd.md"),
    (ArtifactKind.USER_STORIES, "user_stories.md"),
    (ArtifactKind.DESIGN, "design_export.json"),
    (ArtifactKind.LOGIC_SHEET, "logic_sheet.csv"),
)

SAMPLE_VERSION_FILES = (
    (ArtifactKind.BRD, "brd_v1.md"),
    (ArtifactKind.BRD, "brd.md"),
)


def sample_dir(examples_root: Path) -> Path:
    return examples_root / SAMPLE_DIRNAME


def load_sample_artifacts(examples_root: Path) -> list[Artifact]:
    root = sample_dir(examples_root)
    artifacts: list[Artifact] = []
    for kind, filename in SAMPLE_FILES:
        artifacts.append(ingest_path(kind, root / filename))
    return artifacts


def load_sample_versions(examples_root: Path) -> tuple[Artifact, Artifact]:
    root = sample_dir(examples_root)
    older = ingest_path(ArtifactKind.BRD, root / "brd_v1.md")
    newer = ingest_path(ArtifactKind.BRD, root / "brd.md")
    return older, newer


def run_requirement_gap_analysis(
    artifacts: list[Artifact],
    domain_id: str = "bfs",
    use_llm: bool = False,
    figma_url: str | None = None,
    older_version: Artifact | None = None,
    newer_version: Artifact | None = None,
    framework_ids: list[str] | None = None,
) -> RequirementGapBundle:
    domain, _entries, _names = selected_entries(domain_id, framework_ids)
    loaded = list(artifacts)
    notes: list[str] = []

    if figma_url:
        loaded.append(ingest_figma_url(figma_url))

    version_comparison: VersionComparison | None = None
    if older_version and newer_version:
        version_comparison = compare_versions(older_version, newer_version)
        # The older upload is compared only as a version. Gap and standards
        # checks use the current set, including the newer upload when it was
        # not already part of that set.
        if all(existing.filename != newer_version.filename for existing in loaded):
            loaded.append(newer_version)

    if not loaded:
        raise ArtifactIngestError("Upload at least one artifact, or load the sample set.")

    cross_document = compare_artifacts(loaded)
    cross_document.findings.extend(find_duplicates(loaded))
    cross_document.findings.extend(find_internal_contradictions(loaded))
    cross_document.findings.extend(find_missing_sections(loaded))
    standards = analyze_standards(loaded, domain.domain_id, framework_ids)

    mode = "heuristic"
    if use_llm:
        llm_note = _optional_llm_note(loaded, domain.domain_id, framework_ids)
        if llm_note:
            notes.append(llm_note)

    return RequirementGapBundle(
        domain_id=domain.domain_id,
        domain_label=domain.label,
        artifacts=loaded,
        cross_document=cross_document,
        standards=standards,
        analysis_mode=mode,
        notes=notes,
        version_comparison=version_comparison,
    )


def _optional_llm_note(
    artifacts: list[Artifact],
    domain_id: str,
    framework_ids: list[str] | None,
) -> str:
    if not is_configured():
        return "LLM analysis was requested, but no API key is configured. Heuristic reports were used."
    allowed = {entry.id for entry in selected_entries(domain_id, framework_ids)[1]}
    library = load_library()
    catalog = [
        {"id": entry.id, "reference": entry.reference, "requirement": entry.requirement}
        for entry in selected_entries(domain_id, framework_ids)[1]
    ]
    try:
        from openai import OpenAI
        import os

        excerpts = "\n\n".join(
            f"{artifact.kind.label} {artifact.filename}:\n{artifact.text[:1200]}" for artifact in artifacts[:6]
        )
        client = OpenAI(api_key=os.environ.get("OPENAI_API_KEY") or os.environ.get("REVIEWER_LLM_API_KEY"))
        response = client.chat.completions.create(
            model=os.environ.get("REVIEWER_LLM_MODEL", "gpt-4o-mini"),
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Assess the documents only against the supplied library entries. "
                        "Return JSON: {\"cited_ids\": [..], \"note\": \"...\"}. "
                        "cited_ids may contain only ids from the supplied list. "
                        "Do not invent standards, frameworks, or clause numbers. "
                        f"Library version {library.library_version}."
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps({"library_entries": catalog, "documents": excerpts}),
                },
            ],
            temperature=0,
        )
        raw = (response.choices[0].message.content or "").strip()
        cited, note = _parse_llm_assessment(raw, allowed)
        if not cited and not note:
            return "LLM review returned no library-cited note."
        cited_text = ", ".join(cited) if cited else "no library ids"
        return f"LLM review note citing {cited_text}: {note}" if note else f"LLM review cited {cited_text}."
    except Exception:
        return "LLM review was unavailable. Heuristic reports were used."


def _parse_llm_assessment(raw: str, allowed_ids: set[str]) -> tuple[list[str], str]:
    payload_text = raw
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if match:
        payload_text = match.group(0)
    try:
        payload = json.loads(payload_text)
    except json.JSONDecodeError:
        return [], ""
    cited = accept_library_citations([str(item) for item in payload.get("cited_ids") or []], allowed_ids)
    note = str(payload.get("note") or "").strip()
    return cited, note
