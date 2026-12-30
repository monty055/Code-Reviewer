"""Extract visible text and labels from design uploads.

Supported inputs: PDF, PNG/JPG, plain text, and JSON exports (including a
Figma-style node tree). A Figma file URL is optional and is fetched only
when a Figma token is already configured. Uploads never require a token.
"""

from __future__ import annotations

import io
import json
import os
import re
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from .document_extractors import UnsupportedDocumentError, extract_text

_FIGMA_FILE_RE = re.compile(
    r"figma\.com/(?:file|design|proto)/([A-Za-z0-9]+)",
    re.IGNORECASE,
)
_SKIP_NODE_NAMES = {
    "document",
    "page 1",
    "page",
    "canvas",
}


class DesignExtractError(RuntimeError):
    """Raised when a design artifact cannot be read."""


def figma_token() -> str | None:
    token = os.environ.get("FIGMA_ACCESS_TOKEN") or os.environ.get("FIGMA_TOKEN")
    return token.strip() if token and token.strip() else None


def extract_design_upload(filename: str, data: bytes) -> tuple[str, list[str]]:
    """Return extracted text and a list of visible labels from an upload."""

    text, located = extract_design_items(filename, data)
    return text, [label for label, _location in located]


def extract_design_items(filename: str, data: bytes) -> tuple[str, list[tuple[str, str]]]:
    """Return extracted text and ``(label, location)`` pairs.

    JSON exports cite the frame. PDFs cite the page. Images cite the image.
    """

    suffix = Path(filename).suffix.lower()
    if suffix in {".png", ".jpg", ".jpeg", ".webp"}:
        text = _ocr_image(data, filename)
        return text, [(label, "image") for label in _labels_from_text(text)]
    if suffix == ".pdf":
        pages = _design_pdf_pages(data, filename)
        located: list[tuple[str, str]] = []
        for page_number, page_text in pages:
            for label in _labels_from_text(page_text):
                located.append((label, f"page {page_number}"))
        text = "\n".join(page_text for _page, page_text in pages)
        return text, located
    if suffix == ".json":
        return _extract_json_items(data, filename)
    if suffix in {".txt", ".md", ".markdown", ".text", ""}:
        try:
            text = extract_text(filename or "design.txt", data)
        except UnsupportedDocumentError as exc:
            raise DesignExtractError(str(exc)) from exc
        return text, [(label, "design text") for label in _labels_from_text(text)]
    raise DesignExtractError(
        f"'{filename}' is not a supported design upload. "
        "Use PDF, PNG, JPG, text, or a JSON export."
    )


def extract_figma_url(url: str) -> tuple[str, list[str], str]:
    """Fetch a Figma file when a token is configured.

    Returns ``(text, labels, filename)``. Raises :class:`DesignExtractError`
    when no token is configured or the file cannot be read.
    """

    token = figma_token()
    if not token:
        raise DesignExtractError(
            "A Figma URL can be used only when FIGMA_ACCESS_TOKEN or FIGMA_TOKEN "
            "is already configured. Upload a PDF, image, or JSON/text export instead."
        )

    file_key = _file_key_from_url(url)
    request = Request(
        f"https://api.figma.com/v1/files/{file_key}",
        headers={"X-Figma-Token": token},
    )
    try:
        with urlopen(request, timeout=30) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        raise DesignExtractError(f"Figma returned HTTP {exc.code} for that file URL.") from exc
    except URLError as exc:
        raise DesignExtractError(f"Could not reach Figma: {exc.reason}") from exc
    except json.JSONDecodeError as exc:
        raise DesignExtractError("Figma returned a response that was not JSON.") from exc

    text, labels = _text_and_labels_from_json(payload)
    if not text.strip():
        raise DesignExtractError("No visible text or labels were found in that Figma file.")
    name = str(payload.get("name") or file_key)
    return text, labels, f"figma:{name}"


def _file_key_from_url(url: str) -> str:
    parsed = urlparse(url.strip())
    match = _FIGMA_FILE_RE.search(parsed.netloc + parsed.path)
    if not match:
        # Also accept a bare file key.
        bare = url.strip()
        if re.fullmatch(r"[A-Za-z0-9]{10,}", bare):
            return bare
        raise DesignExtractError(
            "That does not look like a Figma file URL. "
            "Paste a figma.com/design/... or figma.com/file/... link."
        )
    return match.group(1)


def _ocr_image(data: bytes, filename: str) -> str:
    try:
        from PIL import Image
    except ImportError as exc:
        raise DesignExtractError(
            f"Reading '{filename}' requires Pillow. Install it with: pip install -e \".[design]\""
        ) from exc

    try:
        import pytesseract
    except ImportError as exc:
        raise DesignExtractError(
            f"Reading text from '{filename}' requires pytesseract and the Tesseract OCR engine. "
            'Install the Python package with: pip install -e ".[design]"'
        ) from exc

    try:
        image = Image.open(io.BytesIO(data))
        image = image.convert("RGB")
        text = pytesseract.image_to_string(image) or ""
    except pytesseract.TesseractNotFoundError as exc:
        raise DesignExtractError(
            f"Tesseract OCR is not installed, so text cannot be read from '{filename}'. "
            "Install the Tesseract engine, or upload a JSON/text export or a text PDF."
        ) from exc
    except Exception as exc:
        raise DesignExtractError(f"Could not read '{filename}' as an image: {exc}") from exc

    if not text.strip():
        raise DesignExtractError(
            f"No visible text could be read from '{filename}'. "
            "Upload a clearer image, or a JSON/text export of the design."
        )
    return text.strip()


def _extract_json(data: bytes, filename: str) -> tuple[str, list[str]]:
    text, located = _extract_json_items(data, filename)
    return text, [label for label, _location in located]


def _extract_json_items(data: bytes, filename: str) -> tuple[str, list[tuple[str, str]]]:
    try:
        payload = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DesignExtractError(f"Could not read '{filename}' as JSON: {exc}") from exc

    located: list[tuple[str, str]] = []
    lines: list[str] = []
    _walk_json_located(payload, located, lines, frame="")
    unique: list[tuple[str, str]] = []
    seen: set[str] = set()
    for label, location in located:
        if not label or label in seen:
            continue
        seen.add(label)
        unique.append((label, location))
    text = "\n".join(dict.fromkeys(line for line in lines if line))
    if unique and not text:
        text = "\n".join(label for label, _location in unique)
    if not text.strip():
        raise DesignExtractError(f"No visible text or labels were found in '{filename}'.")
    return text, unique


def _design_pdf_pages(data: bytes, filename: str) -> list[tuple[int, str]]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise DesignExtractError(
            f"Reading '{filename}' requires the 'pypdf' package. Install it with: pip install -e \".[docs]\""
        ) from exc
    try:
        reader = PdfReader(io.BytesIO(data))
        pages = [(index, page.extract_text() or "") for index, page in enumerate(reader.pages, start=1)]
    except Exception as exc:
        raise DesignExtractError(f"Could not read '{filename}' as a .pdf file: {exc}") from exc
    if not any(text.strip() for _page, text in pages):
        raise DesignExtractError(
            f"No readable text could be extracted from '{filename}' (it may be a scanned/image-only PDF)."
        )
    return pages


def _text_and_labels_from_json(payload: object) -> tuple[str, list[str]]:
    labels: list[str] = []
    lines: list[str] = []
    _walk_json(payload, labels, lines)
    # Preserve order while dropping duplicates.
    unique_labels = list(dict.fromkeys(label for label in labels if label))
    text = "\n".join(dict.fromkeys(line for line in lines if line))
    if unique_labels and not text:
        text = "\n".join(unique_labels)
    return text, unique_labels


def _walk_json_located(
    node: object,
    located: list[tuple[str, str]],
    lines: list[str],
    frame: str,
) -> None:
    if isinstance(node, dict):
        node_type = str(node.get("type") or "")
        name = str(node.get("name") or "").strip()
        characters = str(node.get("characters") or "").strip()
        next_frame = frame
        if node_type.upper() in {"FRAME", "COMPONENT", "COMPONENT_SET", "INSTANCE"} and name:
            next_frame = name
        location = f"frame {next_frame}" if next_frame else "design"
        if characters:
            located.append((characters, location))
            lines.append(characters)
        if name and name.lower() not in _SKIP_NODE_NAMES and node_type:
            if node_type.upper() in {"FRAME", "COMPONENT", "COMPONENT_SET", "INSTANCE", "TEXT", "GROUP"}:
                located.append((name, location if node_type.upper() != "FRAME" else f"frame {name}"))
                lines.append(name)
        for key in ("screens", "labels", "children", "document", "nodes"):
            if key in node:
                _walk_json_located(node[key], located, lines, next_frame)
        for key, value in node.items():
            if key in {"screens", "labels", "children", "document", "nodes", "name", "characters", "type"}:
                continue
            if isinstance(value, (dict, list)):
                _walk_json_located(value, located, lines, next_frame)
        return

    if isinstance(node, list):
        for item in node:
            if isinstance(item, str) and item.strip():
                location = f"frame {frame}" if frame else "design"
                located.append((item.strip(), location))
                lines.append(item.strip())
            else:
                _walk_json_located(item, located, lines, frame)


def _walk_json(node: object, labels: list[str], lines: list[str]) -> None:
    if isinstance(node, dict):
        node_type = str(node.get("type") or "")
        name = str(node.get("name") or "").strip()
        characters = str(node.get("characters") or "").strip()
        if characters:
            labels.append(characters)
            lines.append(characters)
        if name and name.lower() not in _SKIP_NODE_NAMES and node_type:
            if node_type.upper() in {"FRAME", "COMPONENT", "COMPONENT_SET", "INSTANCE", "TEXT", "GROUP"}:
                labels.append(name)
                lines.append(name)
        for key in ("screens", "labels", "children", "document", "nodes"):
            if key in node:
                _walk_json(node[key], labels, lines)
        # Walk remaining nested objects that were not already covered.
        for key, value in node.items():
            if key in {"screens", "labels", "children", "document", "nodes", "name", "characters", "type"}:
                continue
            if isinstance(value, (dict, list)):
                _walk_json(value, labels, lines)
        return

    if isinstance(node, list):
        for item in node:
            if isinstance(item, str) and item.strip():
                labels.append(item.strip())
                lines.append(item.strip())
            else:
                _walk_json(item, labels, lines)


def _labels_from_text(text: str) -> list[str]:
    labels: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip(" \t-•*")
        if not line:
            continue
        if len(line) <= 80:
            labels.append(line)
        else:
            labels.append(line[:80].rstrip())
    return list(dict.fromkeys(labels))
