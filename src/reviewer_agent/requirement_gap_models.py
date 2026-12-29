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


class NfrStatus(str, Enum):
    COVERED = "Covered"
    PARTIAL = "Partial"
    MISSING = "Missing"


@dataclass
class NfrCategoryResult:
    """Coverage of one non-functional requirement category."""

    category_id: str
    category: str
    status: NfrStatus
    evidence: list[Evidence] = field(default_factory=list)
    vague_statements: list[Evidence] = field(default_factory=list)
    recommendation: str = ""


@dataclass
class NfrReport:
    categories: list[NfrCategoryResult] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def covered_count(self) -> int:
        return sum(1 for item in self.categories if item.status == NfrStatus.COVERED)

    @property
    def partial_count(self) -> int:
        return sum(1 for item in self.categories if item.status == NfrStatus.PARTIAL)

    @property
    def missing_count(self) -> int:
        return sum(1 for item in self.categories if item.status == NfrStatus.MISSING)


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
