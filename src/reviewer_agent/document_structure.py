"""Split requirement documents into located statements.

Each DOCX, PDF, Markdown, or text upload is first reduced to blocks
(headings, paragraphs, list items, table rows) in reading order. Blocks are
then turned into individual requirement statements that keep the page and
section they came from.
"""

from __future__ import annotations

import io
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from .document_extractors import UnsupportedDocumentError, extract_text
from .requirement_gap_models import ArtifactKind, ExtractedItem

_ID = r"[A-Z][A-Za-z]{0,9}(?:[-_.][A-Za-z]{1,9}){0,2}[-_.]?\d+(?:[.\-]\d+)*[a-z]?"
_ID_PREFIX_RE = re.compile(
    rf"^[\[(]?({_ID})[\])]?(?:\s*[:|–—]\s*|\s+-\s+|\.\s+|\s+)(?=\S)(.*)$"
)
_ID_ONLY_RE = re.compile(rf"^(?:{_ID}|\d+(?:\.\d+)*\.?)$")
# Prefixes that look like IDs but are usually technical terms.
_NOT_ID_RE = re.compile(r"^(?:AES|SHA|TLS|ISO|IEC|PCI|WCAG|UTF|IPV|HTTP|COVID|MD|RSA|SOC|OAUTH|SAML|FIPS|NIST|RFC|CVE|CWE|A|Q|H|FY|V)[-_.]?\d", re.I)
_BULLET_RE = re.compile(r"^\s*(?:[-*+•▪●◦○■□➢➤►‣⁃∙·\uf0b7\uf0a7\uf0d8\uf076\x7f]|o(?=\s{1,}[A-Z]))\s*(.*\S)\s*$")
_NUMBERED_RE = re.compile(r"^\s*(?:\(?(\d{1,3})[.)]|\(?([a-z])[.)]|\((?:[ivx]{1,4})\))\s+(.*\S)\s*$")
_OUTLINE_RE = re.compile(r"^(\d{1,2}(?:\.\d{1,2}){1,4})\.?\s+(.*\S)$")
_MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*\S)\s*#*$")
_PAGE_NUMBER_RE = re.compile(r"^(?:page\s*)?\d{1,4}(?:\s*(?:of|/)\s*\d{1,4})?$", re.I)
_TOC_RE = re.compile(r"(?:\.{4,}|(?:\. ){4,}|…{2,})\s*\d+$")
_TABLE_HEADER_RE = re.compile(
    r"^(?:s\.? ?no\.?|#|(?:req(?:uirement)?\.? )?id|ref)\s+(?:requirement|description|title|name)\b[\w /]{0,60}$", re.I
)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_MODAL_RE = re.compile(
    r"\b(?:shall|must|should|will|needs? to|has to|have to|is required|are required|required|"
    r"mandatory|optional|cannot|can't|may not|is able to|are able to|allows?|enables?|supports?|"
    r"displays?|validates?|ensures?|provides?|at least|at most|no more than|within|minimum|maximum|"
    r"limit|as an? .{2,40}?,? i (?:want|need|would like)|given|when|then)\b",
    re.I,
)
_BACKGROUND_SECTION_RE = re.compile(
    r"\b(?:introduction|overview|purpose|background|executive summary|document (?:control|history|information)|"
    r"revision history|version history|change (?:log|history)|document approvals?|approval history|sign[- ]?off|glossary|"
    r"definitions|acronyms|abbreviations|references|table of contents|contents|distribution|"
    r"stakeholders|audience|objectives?|goals?|assumptions|out of scope|scope)\b",
    re.I,
)
_SKIP_SECTION_RE = re.compile(
    r"\b(?:document (?:control|history|information)|revision history|version history|change (?:log|history)|"
    r"document approvals?|approval history|sign[- ]?off|glossary|glossary of terms|acronyms|abbreviations|table of contents|"
    r"distribution list|out of scope)\b",
    re.I,
)
_SUBHEADING_RE = re.compile(r"^(?:acceptance criteri(?:a|on)|definition of done|dod|ac|description|details)\s*:?$", re.I)
_STRICT_MODAL_RE = re.compile(r"\b(?:shall|must|should)\b", re.I)
_REQUIREMENT_COLUMN_RE = re.compile(r"requirement|description|statement|rule|criteria|story|detail|text|need|specification", re.I)
_ID_COLUMN_RE = re.compile(r"(?:^|\W)(?:id|ref|reference|no|number|key|#)(?:$|\W)|^#$", re.I)
_META_COLUMN_RE = re.compile(r"priority|moscow|status|owner|source|category|type|release|phase|module|trace|author|date|version|comments?|remarks?", re.I)


@dataclass
class Block:
    kind: str  # heading | para | bullet | row
    text: str
    page: int | None = None
    item_id: str = ""


def clean_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text.replace("\u00ad", ""))
    text = text.replace("\u200b", "").replace("\ufeff", "")
    return re.sub(r"\s+", " ", _CONTROL_RE.sub(" ", text)).strip()


def extract_document(filename: str, data: bytes, kind: ArtifactKind = ArtifactKind.BRD) -> tuple[str, list[ExtractedItem]]:
    """Return (plain text, located requirement statements)."""

    suffix = Path(filename).suffix.lower()
    if suffix == ".docx":
        blocks = _docx_blocks(filename, data)
    elif suffix == ".pdf":
        blocks = _pdf_blocks(filename, data)
    else:
        blocks = _text_blocks(extract_text(filename, data))
    text = "\n".join(
        ("## " + b.text) if b.kind == "heading" else (f"{b.item_id}: {b.text}" if b.item_id else b.text)
        for b in blocks
    )
    return text, _to_items(blocks, filename, kind)


# ---------------------------------------------------------------- sources


def _docx_blocks(filename: str, data: bytes) -> list[Block]:
    try:
        import docx
        from docx.table import Table
        from docx.text.paragraph import Paragraph
    except ImportError as exc:
        raise UnsupportedDocumentError(
            f"Reading '{filename}' requires the 'python-docx' package. "
            'Install it with: pip install -e ".[docs]"'
        ) from exc
    try:
        document = docx.Document(io.BytesIO(data))
        blocks: list[Block] = []

        def walk(parent) -> None:
            for child in parent.iterchildren():
                tag = child.tag.rsplit("}", 1)[-1]
                if tag == "p":
                    block = _docx_paragraph(Paragraph(child, document))
                    if block:
                        blocks.append(block)
                elif tag == "tbl":
                    rows = []
                    for row in Table(child, document).rows:
                        cells, seen = [], set()
                        for cell in row.cells:
                            if id(cell._tc) in seen:
                                continue
                            seen.add(id(cell._tc))
                            cells.append(clean_text(cell.text))
                        rows.append(cells)
                    blocks.extend(_table_blocks(rows))
                elif tag in {"sdt", "sdtContent", "customXml"}:
                    walk(child)

        walk(document.element.body)
    except Exception as exc:
        raise UnsupportedDocumentError(f"Could not read '{filename}' as a .docx file: {exc}") from exc
    return blocks


def _docx_paragraph(paragraph) -> Block | None:
    text = clean_text(paragraph.text)
    if not text:
        return None
    style = (paragraph.style.name if paragraph.style is not None else "") or ""
    lowered = style.lower()
    if lowered.startswith("toc"):
        return None
    if lowered.startswith("heading") or lowered in {"title", "subtitle"}:
        return Block("heading", text)
    xml = paragraph._p.xml
    listed = lowered.startswith("list") or "<w:numPr" in xml
    bullet = _BULLET_RE.match(text)
    if listed or bullet:
        return Block("bullet", bullet.group(1) if bullet else text)
    runs = [run for run in paragraph.runs if run.text.strip()]
    if runs and all(run.bold for run in runs) and _looks_like_heading(text, strict=False):
        return Block("heading", text.rstrip(":"))
    if _looks_like_heading(text, strict=True):
        return Block("heading", text.rstrip(":"))
    numbered = _NUMBERED_RE.match(text)
    if numbered:
        return Block("bullet", numbered.group(3))
    return Block("para", text)


def _pdf_blocks(filename: str, data: bytes) -> list[Block]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise UnsupportedDocumentError(
            f"Reading '{filename}' requires the 'pypdf' package. "
            'Install it with: pip install -e ".[docs]"'
        ) from exc
    try:
        reader = PdfReader(io.BytesIO(data))
        pages = [(index, (page.extract_text() or "").splitlines()) for index, page in enumerate(reader.pages, start=1)]
    except Exception as exc:
        raise UnsupportedDocumentError(f"Could not read '{filename}' as a .pdf file: {exc}") from exc
    if not any("".join(lines).strip() for _n, lines in pages):
        raise UnsupportedDocumentError(
            f"No readable text could be extracted from '{filename}' (it may be a scanned/image-only PDF)."
        )
    pages = _drop_running_lines(pages)
    blocks: list[Block] = []
    for number, lines in pages:
        blocks.extend(_lines_to_blocks(lines, page=number, wrapped=True))
    return _join_across_pages(blocks)


def _drop_running_lines(pages):
    def key(line: str) -> str:
        return re.sub(r"\d+", "#", clean_text(line).lower())

    counts: Counter[str] = Counter()
    for _n, lines in pages:
        filled = [line for line in lines if line.strip()]
        counts.update({key(line) for line in filled[:2] + filled[-2:]})
    threshold = max(2, (len(pages) + 1) // 2)
    running = {k for k, c in counts.items() if len(pages) > 1 and c >= threshold}

    result = []
    for number, lines in pages:
        filled = [i for i, line in enumerate(lines) if line.strip()]
        edges = set(filled[:2] + filled[-2:])
        kept = []
        for i, line in enumerate(lines):
            text = clean_text(line)
            outer = i in (filled[0], filled[-1])
            furniture = outer or bool(re.search(r"page|confidential|proprietary|©|copyright|internal use|version", text, re.I))
            if i in edges and furniture and (
                _PAGE_NUMBER_RE.match(text)
                or (key(line) in running and not _STRICT_MODAL_RE.search(text) and not text[:1].islower())
            ):
                continue
            kept.append(line)
        result.append((number, kept))
    return result


def _join_across_pages(blocks: list[Block]) -> list[Block]:
    joined: list[Block] = []
    for block in blocks:
        prev = joined[-1] if joined else None
        if (
            prev
            and prev.page != block.page
            and prev.kind in {"para", "bullet"}
            and block.kind == "para"
            and not _ends_sentence(prev.text)
            and (block.text[:1].islower() or len(prev.text) > 60)
        ):
            prev.text = _join(prev.text, block.text)
            continue
        joined.append(block)
    return joined


def _text_blocks(text: str) -> list[Block]:
    lines = text.lstrip("\ufeff").splitlines()
    blocks: list[Block] = []
    buffer: list[str] = []
    table: list[list[str]] = []
    fenced = False

    def flush() -> None:
        if buffer:
            blocks.extend(_lines_to_blocks(buffer, page=None, wrapped=False))
            buffer.clear()
        if table:
            blocks.extend(_table_blocks(table))
            table.clear()

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            fenced = not fenced
            continue
        if fenced:
            continue
        if stripped.startswith("|") and stripped.count("|") >= 2:
            if buffer:
                flush()
            cells = [clean_text(_strip_md(c)) for c in stripped.strip("|").split("|")]
            if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                table.append(cells)
            continue
        if table:
            flush()
        if re.fullmatch(r"(?:-{3,}|\*{3,}|_{3,}|={3,})", stripped):
            buffer.append("")
            continue
        buffer.append(line)
    flush()
    return blocks


def _strip_md(text: str) -> str:
    text = re.sub(r"(\*\*|__)(.+?)\1", r"\2", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    return re.sub(r"\[([^\]]+)\]\((?:https?://|#)[^)]*\)", r"\1", text)


# ---------------------------------------------------------------- layout


def _ends_sentence(text: str) -> bool:
    return text.rstrip("\"')”’]").endswith((".", "!", "?", ";", ":"))


def _join(left: str, right: str) -> str:
    if re.search(r"[a-z]-$", left) and right[:1].islower():
        return left + right
    return f"{left} {right}"


def _split_id(text: str) -> tuple[str, str]:
    match = _ID_PREFIX_RE.match(text)
    if not match:
        return "", text
    ident, rest = match.group(1), match.group(2)
    if _NOT_ID_RE.match(ident):
        return "", text
    separator = text[: match.start(2)]
    explicit = bool(re.search(r"[:|–—\])]|\s-\s", separator))
    if not explicit and not re.search(r"[-_.]", ident):
        return "", text
    return ident, rest.strip()


def _looks_like_heading(text: str, *, strict: bool) -> bool:
    if len(text) > 90 or len(text.split()) > 12 or text.endswith((".", ",", ";")):
        return False
    if _STRICT_MODAL_RE.search(text) or re.search(r"\b(?:will|can)\b", text, re.I):
        return False
    if _split_id(text)[0]:
        return False
    if _OUTLINE_RE.match(text) or re.match(r"^(?:\d{1,2}\.?|[IVX]{1,4}\.)\s+[A-Z]", text):
        return True
    if _SUBHEADING_RE.match(text):
        return True
    if text.endswith(":") and len(text.split()) <= 6:
        return True
    if strict:
        return False
    letters = [c for c in text if c.isalpha()]
    if len(letters) < 3 or not text[0].isupper() or re.search(r"[<>=]|\d{3,}", text):
        return False
    return len(text.split()) <= 8 and not re.search(r"\b(?:is|are|has|have)\b", text, re.I)


def _lines_to_blocks(lines: list[str], *, page: int | None, wrapped: bool) -> list[Block]:
    blocks: list[Block] = []
    lengths = sorted(len(line.strip()) for line in lines if line.strip())
    width = lengths[int(len(lengths) * 0.9)] if lengths else 0
    open_block: Block | None = None
    prev_len = 0

    for index, raw in enumerate(lines):
        raw = raw.rstrip()
        bullet = _BULLET_RE.match(raw)
        line = clean_text(raw)
        if not line:
            open_block = None
            continue
        if _TOC_RE.search(line):
            open_block = None
            continue
        if not wrapped:
            heading = _MD_HEADING_RE.match(line)
            if heading:
                blocks.append(Block("heading", _strip_md(heading.group(2)), page))
                open_block = None
                continue
            line = _strip_md(line)
            bullet = _BULLET_RE.match(line)
        if wrapped and _TABLE_HEADER_RE.match(line):
            open_block = None
            continue
        if wrapped and re.fullmatch(_ID, line) and re.search(r"[-_.]", line) and not _NOT_ID_RE.match(line):
            open_block = Block("bullet", "", page, item_id=line)
            blocks.append(open_block)
            prev_len = 0
            continue
        if open_block is not None and not open_block.text:
            open_block.text = line
            prev_len = len(line)
            continue
        following = next((clean_text(x) for x in lines[index + 1 : index + 4] if x.strip()), "")
        continuing = open_block is not None and not _ends_sentence(open_block.text)

        numbered = _NUMBERED_RE.match(line)
        outline = _OUTLINE_RE.match(line)
        if bullet and not raw.lstrip().startswith("--"):
            open_block = Block("bullet", clean_text(bullet.group(1)), page)
            blocks.append(open_block)
        elif (numbered or outline) and not (continuing and wrapped and line[:1].isdigit() and following[:1].islower() and len(line) > 60):
            body = numbered.group(3) if numbered else outline.group(2)
            is_heading = (
                _looks_like_heading(line, strict=True)
                and not _MODAL_RE.search(body)
                and not following[:1].islower()
                and (outline is not None or (wrapped and len(body.split()) <= 8))
            )
            if is_heading:
                blocks.append(Block("heading", line.rstrip(":"), page))
                open_block = None
            else:
                open_block = Block("bullet", body, page, item_id=outline.group(1) if outline else "")
                blocks.append(open_block)
        elif _split_id(line)[0]:
            open_block = Block("bullet", line, page)
            blocks.append(open_block)
        elif not (continuing and line[:1].islower()) and (
            _looks_like_heading(line, strict=not wrapped)
            and not (wrapped and continuing and open_block.kind == "bullet")
            and not (wrapped and following[:1].islower())
            and not (wrapped and len(line) > 0.8 * width > 40 and following and not _ends_sentence(line))
        ):
            blocks.append(Block("heading", line.rstrip(":"), page))
            open_block = None
        elif open_block is not None and _continues(open_block, line, prev_len, width, wrapped):
            open_block.text = _join(open_block.text, line)
        else:
            open_block = Block("para", line, page)
            blocks.append(open_block)
        prev_len = len(line)
    return blocks


def _continues(block: Block, line: str, prev_len: int, width: int, wrapped: bool) -> bool:
    if block.text.endswith(":"):
        return False
    if line[:1].islower():
        return True
    if _ends_sentence(block.text):
        # A full-width PDF line that happens to end on a sentence boundary.
        return wrapped and block.kind == "bullet" and width >= 60 and prev_len >= 0.92 * width and not re.match(r"(?:Given|When|Then|And|As an?)\b", line)
    if wrapped:
        return prev_len >= min(50, 0.7 * width)
    return block.kind == "bullet" or prev_len >= 60


def _table_blocks(rows: list[list[str]]) -> list[Block]:
    rows = [row for row in rows if any(row)]
    if not rows:
        return []
    header = rows[0]
    has_header = len(rows) > 1 and all(len(c) <= 40 for c in header) and not any(
        _ID_ONLY_RE.match(c) or _STRICT_MODAL_RE.search(c) for c in header
    )
    if not has_header:
        return [_row_block(row) for row in rows if any(row)]

    id_col = next((i for i, c in enumerate(header) if _ID_COLUMN_RE.search(c)), None)
    text_cols = [i for i, c in enumerate(header) if i != id_col and _REQUIREMENT_COLUMN_RE.search(c)]
    blocks = []
    for row in rows[1:]:
        if not text_cols:
            pairs = [f"{h}: {c}" if h else c for h, c in zip(header, row) if c]
            blocks.append(Block("row", "; ".join(pairs)))
            continue
        ident = row[id_col] if id_col is not None and id_col < len(row) else ""
        parts = []
        for i, cell in enumerate(row):
            if not cell or i == id_col:
                continue
            name = header[i] if i < len(header) else ""
            if i in text_cols:
                parts.append(cell)
            elif not _META_COLUMN_RE.search(name):
                parts.append(f"{name}: {cell}" if name else cell)
        if parts:
            blocks.append(Block("row", " — ".join(parts), item_id=ident if ident and not ident.isdigit() else ""))
    return blocks


def _row_block(row: list[str]) -> Block:
    cells = [c for c in row if c]
    if len(cells) > 1 and _ID_ONLY_RE.match(cells[0]):
        return Block("row", " — ".join(cells[1:]), item_id="" if cells[0].rstrip(".").isdigit() else cells[0])
    return Block("row", ": ".join(cells) if len(cells) == 2 else " — ".join(cells))


# ---------------------------------------------------------------- statements


def _to_items(blocks: list[Block], filename: str, kind: ArtifactKind) -> list[ExtractedItem]:
    structured = any(b.kind in {"bullet", "row"} or _split_id(b.text)[0] for b in blocks)
    section = ""
    candidates: list[tuple[ExtractedItem, bool]] = []
    counter = 0
    for block in blocks:
        if block.kind == "heading":
            if not _SUBHEADING_RE.match(block.text):
                section = block.text
            continue
        ident, text = (block.item_id, block.text) if block.item_id else _split_id(block.text)
        if len(text) < 8 or not re.search(r"[A-Za-z]{2}", text):
            continue
        if _SKIP_SECTION_RE.search(section):
            continue
        keep = True
        if block.kind == "para" and not ident:
            if _BACKGROUND_SECTION_RE.search(section) and not _STRICT_MODAL_RE.search(text):
                keep = False
            elif structured and not _MODAL_RE.search(text) and not re.search(r"\d", text):
                keep = False
        elif block.kind in {"bullet", "row"} and not ident and re.search(r"\b(?:out of scope|table of contents)\b", section, re.I):
            keep = False

        parts = [part for part in (f"page {block.page}" if block.page else "", f"section {section}" if section else "") if part]
        pieces = _split_long(text) if not ident else [text]
        for piece in pieces:
            item_id = ident
            if not item_id and keep:
                counter += 1
                item_id = f"R{counter}"
            candidates.append(
                (
                    ExtractedItem(
                        item_id=item_id,
                        text=piece,
                        title=section or item_id,
                        document=filename,
                        artifact_kind=kind,
                        item_kind="requirement",
                        location=", ".join(parts) or "document body",
                    ),
                    keep,
                )
            )
    kept = [item for item, keep in candidates if keep]
    if kept:
        return kept
    fallback = [item for item, _keep in candidates]
    for index, item in enumerate(fallback, start=1):
        item.item_id = item.item_id or f"R{index}"
    return fallback


def _split_long(text: str) -> list[str]:
    """Break long prose paragraphs into sentences so each can be compared."""

    if len(text) <= 400:
        return [text]
    return [s for s in re.split(r"(?<=[.!?])\s+(?=[A-Z])", text) if len(s) >= 8]
