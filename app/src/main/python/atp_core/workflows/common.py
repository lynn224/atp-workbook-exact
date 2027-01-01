from __future__ import annotations
import re


def sequence_number(spec, sheet_offset: int) -> int:
    if sheet_offset < len(spec.sheet_numbers):
        return int(spec.sheet_numbers[sheet_offset])
    if spec.sheet_numbers:
        return int(spec.sheet_numbers[-1]) + (sheet_offset - len(spec.sheet_numbers) + 1)
    return int(spec.start_sheet_number) + sheet_offset


def clean_splitter_prefix(value: str) -> str:
    value = str(value or "").strip().upper()
    value = re.sub(r"[\\/?*\[\]:']", "", value)
    return re.sub(r"\s+", " ", value).strip()


def check_sheet_name(plan, name: str, workflow_label: str) -> bool:
    from ..models import Finding
    if len(name) > 31:
        plan.findings.append(Finding(code="SHEET_NAME_TOO_LONG", message=f"Nama sheet {workflow_label} melebihi batas Excel 31 karakter: {name}", severity="error"))
        return False
    return True
