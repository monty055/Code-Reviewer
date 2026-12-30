"""Load uploaded requirement artifacts into structured :class:`Artifact` objects."""

from __future__ import annotations

from pathlib import Path

from .design_extract import DesignExtractError, extract_design_items, extract_figma_url
from .document_extractors import UnsupportedDocumentError
from .document_structure import extract_document
from .requirement_gap_models import Artifact, ArtifactKind, ExtractedItem, LogicRule
from .spreadsheet_reader import SpreadsheetReadError, read_logic_sheet, rules_as_text

_REQUIREMENT_SUFFIXES = {".md", ".markdown", ".txt", ".text", ".docx", ".pdf"}


class ArtifactIngestError(RuntimeError):
    """Raised when an uploaded artifact cannot be ingested."""


def ingest_bytes(kind: ArtifactKind, filename: str, data: bytes) -> Artifact:
    if kind == ArtifactKind.LOGIC_SHEET:
        return _ingest_logic_sheet(filename, data)
    if kind == ArtifactKind.DESIGN:
        return _ingest_design(filename, data)
    return _ingest_requirements_doc(kind, filename, data)


def ingest_path(kind: ArtifactKind, path: str | Path) -> Artifact:
    file_path = Path(path)
    if not file_path.exists():
        raise ArtifactIngestError(f"File not found: {file_path}")
    return ingest_bytes(kind, file_path.name, file_path.read_bytes())


def ingest_figma_url(url: str) -> Artifact:
    try:
        text, labels, filename = extract_figma_url(url)
    except DesignExtractError as exc:
        raise ArtifactIngestError(str(exc)) from exc
    located = [(label, "frame" if label else "design") for label in labels]
    return _design_artifact(filename, text, located)


def _ingest_requirements_doc(kind: ArtifactKind, filename: str, data: bytes) -> Artifact:
    suffix = Path(filename).suffix.lower()
    if suffix not in _REQUIREMENT_SUFFIXES:
        raise ArtifactIngestError(
            f"'{filename}' is not a supported {kind.label} file. Use .md, .txt, .docx, or .pdf."
        )
    try:
        text, items = extract_document(filename, data, kind)
    except UnsupportedDocumentError as exc:
        raise ArtifactIngestError(str(exc)) from exc
    if not text.strip():
        raise ArtifactIngestError(f"'{filename}' is empty.")
    notes = [] if items else [f"No requirement statements were found in '{filename}'."]
    return Artifact(kind=kind, filename=filename, text=text, items=items, notes=notes)


def _ingest_design(filename: str, data: bytes) -> Artifact:
    try:
        text, located = extract_design_items(filename, data)
    except DesignExtractError as exc:
        raise ArtifactIngestError(str(exc)) from exc
    return _design_artifact(filename, text, located)


def _design_artifact(filename: str, text: str, labels: list[str] | list[tuple[str, str]]) -> Artifact:
    items: list[ExtractedItem] = []
    located: list[tuple[str, str]] = []
    for item in labels:
        if isinstance(item, tuple):
            located.append(item)
        else:
            located.append((item, "visible label"))
    for idx, (label, location) in enumerate(located, start=1):
        items.append(
            ExtractedItem(
                item_id=f"D{idx}",
                title=label,
                text=label,
                item_kind="label",
                document=filename,
                artifact_kind=ArtifactKind.DESIGN,
                location=location,
            )
        )
    notes = []
    if not labels:
        notes.append(f"No discrete labels were extracted from {filename}.")
    return Artifact(
        kind=ArtifactKind.DESIGN,
        filename=filename,
        text=text,
        items=items,
        notes=notes,
    )


def _ingest_logic_sheet(filename: str, data: bytes) -> Artifact:
    try:
        rules = read_logic_sheet(filename, data)
    except SpreadsheetReadError as exc:
        raise ArtifactIngestError(str(exc)) from exc

    items = [
        ExtractedItem(
            item_id=rule.rule_id,
            title=rule.rule_id,
            text=rule.summary,
            item_kind="rule",
            document=rule.document,
            artifact_kind=ArtifactKind.LOGIC_SHEET,
            location=_logic_location(rule),
        )
        for rule in rules
    ]
    return Artifact(
        kind=ArtifactKind.LOGIC_SHEET,
        filename=filename,
        text=rules_as_text(rules),
        items=items,
        rules=rules,
    )


def _logic_location(rule: LogicRule) -> str:
    document = rule.document
    if " [" in document and document.endswith("]"):
        sheet = document.rsplit(" [", 1)[1][:-1]
        return f"sheet {sheet}, row {rule.row_number}"
    return f"row {rule.row_number}"
