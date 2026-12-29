"""Load uploaded requirement artifacts into structured :class:`Artifact` objects."""

from __future__ import annotations

import re
from pathlib import Path

from .design_extract import DesignExtractError, extract_design_items, extract_figma_url
from .document_extractors import UnsupportedDocumentError, extract_text
from .requirement_gap_models import Artifact, ArtifactKind, ExtractedItem, LogicRule
from .requirements_parser import parse_requirements_text
from .spreadsheet_reader import SpreadsheetReadError, read_logic_sheet, rules_as_text

_HEADING_RE = re.compile(r"^(#{1,3})\s+(.*\S)\s*$")
_PAGE_RE = re.compile(r"^\[\[page (\d+)\]\]$")
_BULLET_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.*\S)\s*$")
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
        text = _extract_requirement_text(filename, data)
    except UnsupportedDocumentError as exc:
        raise ArtifactIngestError(str(exc)) from exc
    if not text.strip():
        raise ArtifactIngestError(f"No readable text was found in '{filename}'.")

    items = _items_from_requirements_text(kind, filename, text)
    visible = _without_page_markers(text)
    return Artifact(kind=kind, filename=filename, text=visible, items=items)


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


def _items_from_requirements_text(kind: ArtifactKind, filename: str, text: str) -> list[ExtractedItem]:
    items: list[ExtractedItem] = []
    visible = _without_page_markers(text)
    features = parse_requirements_text(visible, source_name=filename)
    for feature in features:
        items.append(
            ExtractedItem(
                item_id=feature.id,
                title=feature.title,
                text=f"{feature.title}. {feature.description}".strip(),
                item_kind="feature",
                document=filename,
                artifact_kind=kind,
                location=_location_for_text(text, feature.title, feature.title),
            )
        )
        for criterion in feature.acceptance_criteria:
            items.append(
                ExtractedItem(
                    item_id=criterion.id,
                    title=criterion.id,
                    text=criterion.text,
                    item_kind="requirement",
                    document=filename,
                    artifact_kind=kind,
                    location=_location_for_text(text, criterion.text, feature.title),
                )
            )

    # Also keep requirement-like bullets that the feature parser may have
    # folded into a description, so BRD prose is still comparable.
    seen = {item.text.strip().lower() for item in items}
    bullet_index = 1
    current_heading = filename
    current_page = ""
    for line in text.splitlines():
        page_marker = _PAGE_RE.match(line.strip())
        if page_marker:
            current_page = f"page {page_marker.group(1)}"
            continue
        heading = _HEADING_RE.match(line)
        if heading:
            current_heading = heading.group(2).strip()
            continue
        bullet = _BULLET_RE.match(line)
        body = bullet.group(1).strip() if bullet else line.strip()
        if not bullet and (not body or body.startswith("#")):
            continue
        if body.lower() in seen or len(body) < 12:
            continue
        seen.add(body.lower())
        items.append(
            ExtractedItem(
                item_id=f"B{bullet_index}",
                title=current_heading,
                text=body,
                item_kind="requirement",
                document=filename,
                artifact_kind=kind,
                location=_join_location(current_page, current_heading),
            )
        )
        bullet_index += 1
    return items


def _extract_requirement_text(filename: str, data: bytes) -> str:
    if Path(filename).suffix.lower() != ".pdf":
        return extract_text(filename, data)
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise UnsupportedDocumentError(
            f"Reading '{filename}' requires the 'pypdf' package. "
            'Install it with: pip install -e ".[docs]"'
        ) from exc
    import io

    try:
        reader = PdfReader(io.BytesIO(data))
        pages = []
        for index, page in enumerate(reader.pages, start=1):
            pages.append(f"[[page {index}]]\n{page.extract_text() or ''}")
    except Exception as exc:
        raise UnsupportedDocumentError(f"Could not read '{filename}' as a .pdf file: {exc}") from exc
    text = "\n\n".join(pages)
    if not _without_page_markers(text).strip():
        raise UnsupportedDocumentError(
            f"No readable text could be extracted from '{filename}' (it may be a scanned/image-only PDF)."
        )
    return text


def _without_page_markers(text: str) -> str:
    lines = [line for line in text.splitlines() if not _PAGE_RE.match(line.strip())]
    return "\n".join(lines)


def _join_location(page: str, section: str) -> str:
    if page and section:
        return f"{page}, section {section}"
    if page:
        return page
    if section:
        return f"section {section}"
    return "document"


def _location_for_text(marked_text: str, needle: str, section: str) -> str:
    page = ""
    current_page = ""
    target = (needle or "").strip().lower()
    for line in marked_text.splitlines():
        marker = _PAGE_RE.match(line.strip())
        if marker:
            current_page = f"page {marker.group(1)}"
            continue
        if target and target[:40] in line.lower():
            page = current_page
            break
    return _join_location(page, section)


def _logic_location(rule: LogicRule) -> str:
    document = rule.document
    if " [" in document and document.endswith("]"):
        sheet = document.rsplit(" [", 1)[1][:-1]
        return f"sheet {sheet}, row {rule.row_number}"
    return f"row {rule.row_number}"
