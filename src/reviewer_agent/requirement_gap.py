"""Orchestrate multi-document requirement gap analysis.

The document-gap report compares uploaded artifacts, including version
comparison when an older and a newer upload are marked. The standards report
assesses the same set against selected entries from the controlled library.
Heuristic analysis always runs. An optional LLM pass may reassess each
standards entry; failures fall back to the heuristic results.
"""

from __future__ import annotations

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
from .nfr_analysis import analyze_nfr_gaps
from .quality_scoring import score_requirements
from .requirement_gap_models import Artifact, ArtifactKind, RequirementGapBundle, VersionComparison
from .standards_analysis import analyze_standards
from .standards_library import selected_entries
from .standards_llm import apply_llm_assessment
from .test_scenarios import generate_test_scenarios
from .traceability import build_traceability_matrix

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
    domain, entries, _names = selected_entries(domain_id, framework_ids)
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
    already = {e.excerpt for f in cross_document.findings if f.category.value == "Conflicting" for e in f.evidence}
    cross_document.findings.extend(
        f for f in find_internal_contradictions(loaded) if not all(e.excerpt in already for e in f.evidence)
    )
    cross_document.findings.extend(find_missing_sections(loaded))
    standards = analyze_standards(loaded, domain.domain_id, framework_ids)

    mode = "heuristic"
    notes.extend(note for artifact in loaded for note in artifact.notes)
    if use_llm:
        if not is_configured():
            standards.notes.append("LLM assessment was requested, but no API key is configured. Heuristic results are shown.")
        elif apply_llm_assessment(standards, loaded, entries):
            mode = "heuristic+llm"

    findings = list(cross_document.findings)
    quality = score_requirements(loaded, findings)
    test_scenarios = generate_test_scenarios(loaded, findings, use_llm=use_llm)
    if test_scenarios.generation_mode == "llm":
        mode = "heuristic+llm" if mode == "heuristic" else mode
    traceability = build_traceability_matrix(loaded, test_scenarios.scenarios)
    nfr = analyze_nfr_gaps(loaded)

    return RequirementGapBundle(
        domain_id=domain.domain_id,
        domain_label=domain.label,
        artifacts=loaded,
        cross_document=cross_document,
        standards=standards,
        analysis_mode=mode,
        notes=notes,
        version_comparison=version_comparison,
        quality=quality,
        test_scenarios=test_scenarios,
        traceability=traceability,
        nfr=nfr,
    )
