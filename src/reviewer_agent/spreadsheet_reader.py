"""Read logic sheets (.csv and .xlsx) as structured rules.

Each data row becomes a rule whose columns stay addressable. The sheet is
not flattened into Markdown headings or acceptance-criteria bullets.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

from .requirement_gap_models import LogicRule


class SpreadsheetReadError(RuntimeError):
    """Raised when a logic sheet cannot be read as structured rows."""


def read_logic_sheet(filename: str, data: bytes) -> list[LogicRule]:
    suffix = Path(filename).suffix.lower()
    if suffix == ".csv":
        rows = _read_csv(data, filename)
    elif suffix == ".xlsx":
        rows = _read_xlsx(data, filename)
    elif suffix == ".xls":
        raise SpreadsheetReadError(
            f"'{filename}' is a legacy .xls workbook. Save it as .xlsx or .csv and upload that file."
        )
    else:
        raise SpreadsheetReadError(
            f"'{filename}' is not a logic sheet. Upload a .csv or .xlsx file."
        )

    if not rows:
        raise SpreadsheetReadError(f"No rule rows could be read from '{filename}'.")
    return rows


def rules_as_text(rules: list[LogicRule]) -> str:
    lines = []
    for rule in rules:
        lines.append(f"{rule.rule_id} (row {rule.row_number}): {rule.summary}")
    return "\n".join(lines)


def _read_csv(data: bytes, filename: str) -> list[LogicRule]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise SpreadsheetReadError(f"Could not decode '{filename}' as UTF-8 CSV: {exc}") from exc

    reader = csv.reader(io.StringIO(text))
    raw_rows = [[cell.strip() for cell in row] for row in reader]
    return _rows_to_rules(raw_rows, filename)


def _read_xlsx(data: bytes, filename: str) -> list[LogicRule]:
    try:
        import openpyxl
    except ImportError as exc:
        raise SpreadsheetReadError(
            f"Reading '{filename}' requires the 'openpyxl' package. "
            'Install it with: pip install -e ".[sheets]"'
        ) from exc

    try:
        workbook = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
    except Exception as exc:
        raise SpreadsheetReadError(f"Could not read '{filename}' as an .xlsx workbook: {exc}") from exc

    rules: list[LogicRule] = []
    try:
        for sheet in workbook.worksheets:
            raw_rows: list[list[str]] = []
            for row in sheet.iter_rows(values_only=True):
                raw_rows.append(["" if cell is None else str(cell).strip() for cell in row])
            sheet_rules = _rows_to_rules(raw_rows, filename, sheet_name=sheet.title)
            rules.extend(sheet_rules)
    finally:
        workbook.close()
    return rules


def _rows_to_rules(
    raw_rows: list[list[str]],
    filename: str,
    sheet_name: str | None = None,
) -> list[LogicRule]:
    nonempty = [row for row in raw_rows if any(cell for cell in row)]
    if not nonempty:
        return []

    headers = _normalize_headers(nonempty[0])
    rules: list[LogicRule] = []
    data_rows = nonempty[1:] if _looks_like_header(nonempty[0]) else nonempty
    if data_rows is nonempty:
        headers = [f"column_{idx}" for idx in range(1, len(nonempty[0]) + 1)]

    for offset, row in enumerate(data_rows, start=2 if data_rows is not nonempty else 1):
        if not any(row):
            continue
        fields: dict[str, str] = {}
        for idx, header in enumerate(headers):
            value = row[idx] if idx < len(row) else ""
            if value:
                fields[header] = value
        if not fields:
            continue
        rule_id = _rule_id(fields, len(rules) + 1)
        location_row = offset
        label = filename if not sheet_name else f"{filename} [{sheet_name}]"
        rules.append(
            LogicRule(
                rule_id=rule_id,
                fields=fields,
                document=label,
                row_number=location_row,
            )
        )
    return rules


def _looks_like_header(row: list[str]) -> bool:
    values = [cell for cell in row if cell]
    if not values:
        return False
    numeric = sum(1 for cell in values if cell.replace(".", "", 1).isdigit())
    return numeric < len(values)


def _normalize_headers(row: list[str]) -> list[str]:
    headers: list[str] = []
    seen: dict[str, int] = {}
    for idx, cell in enumerate(row, start=1):
        base = cell.strip() or f"column_{idx}"
        key = base.lower().replace(" ", "_")
        count = seen.get(key, 0) + 1
        seen[key] = count
        headers.append(key if count == 1 else f"{key}_{count}")
    return headers


def _rule_id(fields: dict[str, str], fallback_index: int) -> str:
    for key in ("rule_id", "id", "rule", "ruleid"):
        if fields.get(key):
            return fields[key]
    return f"R{fallback_index}"
