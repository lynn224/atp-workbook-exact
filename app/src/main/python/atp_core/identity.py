from __future__ import annotations

import re
from pathlib import Path
from openpyxl import load_workbook

_LABELS = {
    "site_id": {"site id", "id site", "site identifier"},
    "region": {"region", "wilayah"},
    "olt_name": {"olt name", "nama olt", "olt"},
    "cluster_name": {"cluster name", "nama cluster"},
    "cluster_id": {"cluster id", "id cluster", "id"},
}


def _normalize_label(value) -> str:
    text = str(value or "").strip().casefold()
    text = re.sub(r"[：:]", "", text)
    text = re.sub(r"\s+", " ", text)
    return text


def resolve_site_identity_cell_map(workbook_path: str | Path, sheet_name: str = "template") -> dict[str, str]:
    """Resolve identity value cells from adjacent workbook labels, not fixed addresses."""
    wb = load_workbook(workbook_path, read_only=True, data_only=False)
    try:
        if sheet_name not in wb.sheetnames:
            raise ValueError(f"Sheet identitas tidak ditemukan: {sheet_name}")
        ws = wb[sheet_name]
        matches: dict[str, list[str]] = {key: [] for key in _LABELS}
        for row in ws.iter_rows():
            for cell in row:
                label = _normalize_label(cell.value)
                for key, aliases in _LABELS.items():
                    if label in aliases:
                        matches[key].append(ws.cell(cell.row, cell.column + 1).coordinate)
        resolved = {}
        for key, addresses in matches.items():
            unique = list(dict.fromkeys(addresses))
            if len(unique) > 1:
                raise ValueError(f"Label identitas '{key}' ditemukan lebih dari satu kali: {unique}")
            if unique:
                resolved[key] = unique[0]
        return resolved
    finally:
        wb.close()
