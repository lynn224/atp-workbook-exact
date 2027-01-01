"""Caption-source adapters for manual lists, TXT/CSV and Dokumen ATP workbooks.

The workbook reader intentionally extracts only the agreed Feeder/Subfeeder
and E2E OPM Distribution layouts. It preserves every port position, including
empty cells, and never shifts later ports to fill a blank.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

_NUMERIC = r"[+-]?(?:\d+(?:[.,]\d+)?|[.,]\d+)"
_PAREN_NUMBER = re.compile(rf"\(\s*({_NUMERIC})\s*\)")
_SIGNED_OR_DECIMAL = re.compile(rf"(?<![A-Z0-9])({_NUMERIC})(?![A-Z0-9])", re.I)
_INTEGER = re.compile(r"(?<![A-Z0-9])([+-]?\d+)(?![A-Z0-9])", re.I)
_LINE_CODE = re.compile(r"e2e\s+opm\s+distribution(?:\s+line)?\s*[-_: ]*([A-Z0-9]+)", re.I)


def _text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).replace("\u00a0", " ").strip()


def normalize_power_value(value: Any) -> str:
    """Extract a numeric power value; parenthesized values have priority.

    Decimal commas become dots. Positive values receive a leading minus;
    negative values retain their sign. Empty/non-numeric values remain empty.
    """
    raw = _text(value)
    if not raw:
        return ""
    # Port ordinals are labels, not measured power values.
    raw = re.sub(r"\bport\s*0*\d+\s*[:=\-]?\s*", "", raw, flags=re.I)
    match = _PAREN_NUMBER.search(raw)
    if not match:
        match = _SIGNED_OR_DECIMAL.search(raw)
    if not match:
        match = _INTEGER.search(raw)
    if not match:
        return ""
    number = match.group(1).replace(",", ".")
    if number.startswith("+"):
        number = number[1:]
    if not number.startswith("-"):
        number = "-" + number
    if number.startswith("-."):
        number = number.replace("-.", "-0.", 1)
    return number


def _natural_key(value: str):
    return [int(x) if x.isdigit() else x.casefold() for x in re.split(r"(\d+)", value)]


def _merged_height(ws, row: int, col: int) -> int:
    for merged in ws.merged_cells.ranges:
        if merged.min_row <= row <= merged.max_row and merged.min_col <= col <= merged.max_col:
            return merged.max_row - merged.min_row + 1
    return 1


def _find_cells(ws, predicate):
    found = []
    seen = set()
    for row in ws.iter_rows():
        for cell in row:
            if predicate(_text(cell.value)):
                coord = (cell.row, cell.column)
                if coord not in seen:
                    seen.add(coord)
                    found.append(cell)
    return sorted(found, key=lambda c: (c.row, c.column))


def _normalize_feeder_before_value(value: Any) -> str:
    """Normalize a Feeder Before Splitter reading without changing its sign.

    Unlike After Splitter loss captions, positive readings in the source are
    meaningful and must not be forced negative.
    """
    raw = _text(value)
    if not raw:
        return ""
    raw = re.sub(r"\bport\s*0*\d+\s*[:=\-]?\s*", "", raw, flags=re.I)
    match = _PAREN_NUMBER.search(raw) or _SIGNED_OR_DECIMAL.search(raw) or _INTEGER.search(raw)
    if not match:
        return ""
    return match.group(1).replace(",", ".")


def _extract_feeder_positions(ws, headers, *, before: bool, ports_per_slot: int = 8) -> list[str]:
    values: list[str] = []
    for slot_no in range(1, 5):
        header_index = ((slot_no - 1) // 2)
        block_index = (slot_no - 1) % 2
        header = headers[header_index]
        for port_no in range(1, ports_per_slot + 1):
            row_no = header.row + 1 + block_index * ports_per_slot + (port_no - 1)
            raw = ws.cell(row_no, header.column).value
            values.append(_normalize_feeder_before_value(raw) if before else normalize_power_value(raw))
    return values


def extract_feeder_captions(workbook_path: str | Path, *, ports_per_slot: int = 8) -> dict[str, Any]:
    wb = load_workbook(workbook_path, read_only=False, data_only=True)
    captions: list[str] = []
    before_captions: list[str] = []
    source_sheets: list[str] = []
    warnings: list[str] = []
    try:
        sheets = sorted(
            [ws for ws in wb.worksheets if "feeder" in ws.title.casefold() or "subfeeder" in ws.title.casefold()],
            key=lambda ws: _natural_key(ws.title),
        )
        for ws in sheets:
            after_headers = _find_cells(ws, lambda value: "after splitter" in value.casefold())
            before_headers = _find_cells(ws, lambda value: "before splitter" in value.casefold())
            if len(after_headers) < 2:
                warnings.append(f"{ws.title}: header 'After Splitter' kurang dari dua; sheet dilewati.")
                continue
            source_sheets.append(ws.title)
            # Four logical splitter slots map to two headers and two vertical blocks.
            captions.extend(_extract_feeder_positions(ws, after_headers, before=False, ports_per_slot=ports_per_slot))
            if len(before_headers) >= 2:
                before_captions.extend(_extract_feeder_positions(ws, before_headers, before=True, ports_per_slot=ports_per_slot))
            elif before_headers:
                warnings.append(f"{ws.title}: header 'Before Splitter' tidak lengkap; nilai Before Splitter tidak diekstrak.")
    finally:
        wb.close()
    if not source_sheets:
        warnings.append("Tidak ditemukan sheet Feeder/Subfeeder dengan minimal dua header After Splitter.")
    return {
        "captions": captions,
        "count": len(captions),
        "populated_count": sum(bool(value) for value in captions),
        "before_captions": before_captions,
        "before_count": len(before_captions),
        "before_populated_count": sum(bool(value) for value in before_captions),
        "source_sheets": source_sheets,
        "warnings": warnings,
    }


def extract_distribution_captions(workbook_path: str | Path, *, ports_per_block: int = 8, inputs_per_anchor: int = 2, rows_per_input_block: int = 16) -> dict[str, Any]:
    """Extract OPM captions as independent eight-port sheet blocks.

    Each Test (dBm) anchor contains two input blocks. Sheet numbering advances
    for every block, including all-empty blocks, so later non-empty sheets keep
    their original OPM FAT number rather than being shifted forward.
    """
    wb = load_workbook(workbook_path, read_only=False, data_only=True)
    blocks: dict[str, list[dict[str, Any]]] = {}
    source_sheets: dict[str, list[str]] = {}
    empty_lines: list[str] = []
    warnings: list[str] = []
    try:
        sheets = sorted(
            [ws for ws in wb.worksheets if "e2e opm distribution" in ws.title.casefold()],
            key=lambda ws: _natural_key(ws.title),
        )
        for ws in sheets:
            match = _LINE_CODE.search(ws.title)
            if not match:
                warnings.append(f"{ws.title}: kode Line tidak dapat diekstrak dari nama sheet.")
                continue
            line_code = match.group(1).upper()
            anchors = _find_cells(ws, lambda value: "test" in value.casefold() and "dbm" in value.casefold())
            if not anchors:
                warnings.append(f"{ws.title}: anchor Test (dBm) tidak ditemukan.")
                continue
            line_blocks = blocks.setdefault(line_code, [])
            source_sheets.setdefault(line_code, []).append(ws.title)
            for anchor in anchors:
                base_row = anchor.row + _merged_height(ws, anchor.row, anchor.column)
                for block_index in range(inputs_per_anchor):
                    values = []
                    for port_no in range(1, ports_per_block + 1):
                        row_no = base_row + block_index * rows_per_input_block + (port_no - 1)
                        values.append(normalize_power_value(ws.cell(row_no, anchor.column).value))
                    line_blocks.append({
                        "sheet_number": len(line_blocks) + 1,
                        "anchor_index": anchors.index(anchor) + 1,
                        "block_index": block_index + 1,
                        "source_sheet": ws.title,
                        "captions": values,
                        "empty": not any(values),
                    })
    finally:
        wb.close()
    lines: dict[str, list[str]] = {}
    for line_code, line_blocks in blocks.items():
        values = [value for block in line_blocks if not block["empty"] for value in block["captions"]]
        if values:
            lines[line_code] = values
        else:
            empty_lines.append(line_code)
    if not sheets:
        warnings.append("Tidak ditemukan sheet E2E OPM Distribution.")
    return {"lines": lines, "blocks": blocks, "source_sheets": source_sheets,
            "empty_lines": empty_lines, "warnings": warnings}


def inspect_dokumen_atp(workbook_path: str | Path) -> dict[str, Any]:
    feeder = extract_feeder_captions(workbook_path)
    distribution = extract_distribution_captions(workbook_path)
    return {"feeder": feeder, "distribution": distribution,
            "detected": {"feeder": bool(feeder["captions"]), "distribution": bool(distribution["lines"])}}
