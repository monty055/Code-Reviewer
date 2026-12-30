"""Data structures for multi-document requirement gap analysis.

This workflow compares uploaded BRD, FSD, user-story, design, and logic-sheet
artifacts with each other, and checks the uploaded set against the controlled
standards library. It is independent of the source-code review models and of
the single-document gap-analysis models.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class ArtifactKind(str, Enum):
    BRD = "brd"
    FSD = "fsd"
    USER_STORIES = "user_stories"
    DESIGN = "design"
    LOGIC_SHEET = "logic_sheet"

    @property
    def label(self) -> str:
        return {
            ArtifactKind.BRD: "BRD",
            ArtifactKind.FSD: "FSD",
            ArtifactKind.USER_STORIES: "User stories",
            ArtifactKind.DESIGN: "Design",
            ArtifactKind.LOGIC_SHEET: "Logic sheet",
        }[self]


class FindingSeverity(str, Enum):
    HIGH = "High"
    MEDIUM = "Medium"
    LOW = "Low"


class CrossDocCategory(str, Enum):
    MISSING = "Missing"
    PARTIAL = "Partial"
    AMBIGUOUS = "Ambiguous"
    CONFLICTING = "Conflicting"
    DUPLICATE = "Duplicate"
    MISSING_SECTION = "Missing section"


@dataclass
class Evidence:
    """A citation that names the source document and quotes the relevant text."""

    document: str
    artifact_kind: str
    excerpt: str
    location: str = ""


@dataclass
class ExtractedItem:
    """One requirement, design label, or logic rule pulled from an artifact."""

    item_id: str
    title: str
    text: str
    item_kind: str
    document: str
    artifact_kind: ArtifactKind
    location: str = ""


@dataclass
class LogicRule:
    """One structured rule read from a logic sheet row."""

    rule_id: str
    fields: dict[str, str]
    document: str
    row_number: int

    @property
    def summary(self) -> str:
        parts = [f"{key}: {value}" for key, value in self.fields.items() if value]
        return "; ".join(parts)


@dataclass
class Artifact:
    """One uploaded (or sample) input after text/structure extraction."""

    kind: ArtifactKind
    filename: str
    text: str
    items: list[ExtractedItem] = field(default_factory=list)
    rules: list[LogicRule] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class CrossDocFinding:
    category: CrossDocCategory
    severity: FindingSeverity
    title: str
    description: str
    recommendation: str
    evidence: list[Evidence] = field(default_factory=list)


@dataclass
class ChecklistResult:
    """One standards-library entry, with readiness evidence."""

    item_id: str
    title: str
    expectation: str
    covered: bool
    severity: FindingSeverity
    evidence: list[Evidence] = field(default_factory=list)
    recommendation: str = ""
    status: str = ""
    framework: str = ""
    version: str = ""
    reference: str = ""
    applicability: str = ""
    source_url: str = ""
    assessed_by: str = "heuristic"


@dataclass
class CrossDocumentReport:
    artifacts: list[str]
    findings: list[CrossDocFinding] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def finding_count(self) -> int:
        return len(self.findings)


@dataclass
class StandardsReport:
    domain_id: str
    domain_label: str
    checklist_name: str
    results: list[ChecklistResult] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    library_version: str = ""
    framework_names: list[str] = field(default_factory=list)
    disclaimer: str = ""

    @property
    def gap_count(self) -> int:
        return sum(1 for item in self.results if not item.covered)

    @property
    def covered_count(self) -> int:
        return sum(1 for item in self.results if item.covered)


@dataclass
class VersionChange:
    """One added, removed, or changed requirement between two versions."""

    change: str
    item_id: str
    older_text: str
    newer_text: str
    older_document: str
    newer_document: str
    older_location: str = ""
    newer_location: str = ""


@dataclass
class VersionComparison:
    older_document: str
    newer_document: str
    document_kind: str
    added: list[VersionChange] = field(default_factory=list)
    removed: list[VersionChange] = field(default_factory=list)
    changed: list[VersionChange] = field(default_factory=list)
    unchanged_count: int = 0


@dataclass
class DimensionScore:
    """One quality dimension for a requirement, with the reasons behind the score."""

    name: str
    score: int
    reasons: list[str] = field(default_factory=list)


@dataclass
class RequirementQualityScore:
    """Quality scores for one extracted requirement or logic rule."""

    item_id: str
    text: str
    document: str
    artifact_kind: str
    location: str
    item_kind: str
    clarity: DimensionScore
    testability: DimensionScore
    completeness: DimensionScore
    atomicity: DimensionScore
    consistency: DimensionScore
    overall: int
    reasons: list[str] = field(default_factory=list)


@dataclass
class QualityReport:
    scores: list[RequirementQualityScore] = field(default_factory=list)
    average_overall: float = 0.0
    notes: list[str] = field(default_factory=list)

    @property
    def requirement_count(self) -> int:
        return len(self.scores)


@dataclass
class TestScenario:
    """One drafted test scenario tied to a requirement or a gap."""

    scenario_id: str
    title: str
    requirement_id: str
    source_document: str
    scenario_type: str
    preconditions: str
    steps: list[str] = field(default_factory=list)
    expected_result: str = ""
    related_gap: str = ""
    generated_by: str = "heuristic"


@dataclass
class TestScenarioReport:
    scenarios: list[TestScenario] = field(default_factory=list)
    generation_mode: str = "heuristic"
    notes: list[str] = field(default_factory=list)

    @property
    def scenario_count(self) -> int:
        return len(self.scenarios)


@dataclass
class TraceabilityCell:
    """Where a requirement appears in one artifact type."""

    status: str
    excerpt: str = ""
    document: str = ""
    location: str = ""


@dataclass
class TraceabilityRow:
    """One requirement and its appearances across the uploaded set and test scenarios."""

    requirement_id: str
    text: str
    source_document: str
    source_kind: str
    source_location: str
    brd: TraceabilityCell
    fsd: TraceabilityCell
    user_stories: TraceabilityCell
    design: TraceabilityCell
    logic_sheet: TraceabilityCell
    test_scenarios: TraceabilityCell


@dataclass
class TraceabilityMatrix:
    rows: list[TraceabilityRow] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def row_count(self) -> int:
        return len(self.rows)


@dataclass
class NfrCategoryResult:
    """Coverage of one security or NFR category across the uploaded set."""

    category_id: str
    category: str
    status: str
    evidence: list[Evidence] = field(default_factory=list)
    document_references: list[str] = field(default_factory=list)
    vague_flags: list[str] = field(default_factory=list)
    recommendation: str = ""


@dataclass
class NfrReport:
    categories: list[NfrCategoryResult] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def covered_count(self) -> int:
        return sum(1 for item in self.categories if item.status == "covered")

    @property
    def partial_count(self) -> int:
        return sum(1 for item in self.categories if item.status == "partial")

    @property
    def missing_count(self) -> int:
        return sum(1 for item in self.categories if item.status == "missing")


@dataclass
class ImpactedItem:
    """One related requirement, document, design frame, logic rule, scenario, or matrix row."""

    kind: str
    identifier: str
    text: str
    document: str = ""
    location: str = ""
    reason: str = ""


@dataclass
class ChangeImpact:
    """What a single added, removed, or changed requirement affects."""

    change: str
    item_id: str
    older_text: str
    newer_text: str
    source_document: str
    affected_requirements: list[ImpactedItem] = field(default_factory=list)
    affected_documents: list[ImpactedItem] = field(default_factory=list)
    affected_design_frames: list[ImpactedItem] = field(default_factory=list)
    affected_logic_rules: list[ImpactedItem] = field(default_factory=list)
    affected_test_scenarios: list[ImpactedItem] = field(default_factory=list)
    affected_traceability_rows: list[ImpactedItem] = field(default_factory=list)


@dataclass
class ChangeImpactReport:
    older_document: str = ""
    newer_document: str = ""
    impacts: list[ChangeImpact] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def impact_count(self) -> int:
        return len(self.impacts)


@dataclass
class RunMetrics:
    """Comparable metrics saved from one analysis run."""

    gap_count: int = 0
    high_gaps: int = 0
    medium_gaps: int = 0
    low_gaps: int = 0
    quality_average: float = 0.0
    standards_covered: int = 0
    standards_gaps: int = 0
    standards_readiness: float = 0.0
    nfr_covered: int = 0
    nfr_partial: int = 0
    nfr_missing: int = 0
    nfr_coverage: float = 0.0
    traceability_coverage: float = 0.0


@dataclass
class SavedRun:
    run_id: str
    project_name: str
    saved_at: str
    domain_id: str
    domain_label: str
    artifacts: list[str] = field(default_factory=list)
    metrics: RunMetrics = field(default_factory=RunMetrics)


@dataclass
class MetricTrend:
    name: str
    current: float
    previous: float | None
    delta: float | None
    direction: str
    series: list[float] = field(default_factory=list)


@dataclass
class BenchmarkReport:
    project_name: str
    current: SavedRun | None = None
    previous_runs: list[SavedRun] = field(default_factory=list)
    trends: list[MetricTrend] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class BlockingItem:
    source: str
    severity: str
    title: str
    detail: str


@dataclass
class ReleaseReadinessReport:
    """Combined readiness view. This is an assessment, not a certification."""

    status: str
    disclaimer: str
    open_gaps_by_severity: dict[str, int] = field(default_factory=dict)
    standards_readiness: float = 0.0
    nfr_coverage: float = 0.0
    quality_average: float = 0.0
    traceability_coverage: float = 0.0
    blocking_items: list[BlockingItem] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class RequirementGapBundle:
    """Document-gap and standards-checklist results from one run."""

    domain_id: str
    domain_label: str
    artifacts: list[Artifact]
    cross_document: CrossDocumentReport | None
    standards: StandardsReport
    analysis_mode: str = "heuristic"
    notes: list[str] = field(default_factory=list)
    version_comparison: VersionComparison | None = None
    quality: QualityReport | None = None
    test_scenarios: TestScenarioReport | None = None
    traceability: TraceabilityMatrix | None = None
    nfr: NfrReport | None = None
    change_impact: ChangeImpactReport | None = None
    benchmark: BenchmarkReport | None = None
    readiness: ReleaseReadinessReport | None = None
    project_name: str = "default"
    run_id: str = ""
