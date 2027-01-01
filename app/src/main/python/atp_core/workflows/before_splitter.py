from __future__ import annotations
from ..models import Plan, Placement, Finding, Workflow, PhotoAsset, BeforeSplitterInput
from .common import clean_splitter_prefix, sequence_number, check_sheet_name


def plan(photos: list[PhotoAsset], spec: BeforeSplitterInput) -> Plan:
    result = Plan()
    if not photos:
        result.findings.append(Finding(code="NO_PHOTOS", message="Tidak ada foto untuk Before Splitter.", severity="error"))
        return result
    prefix = clean_splitter_prefix(spec.prefix)
    base = f"{prefix} BEFORE SPLITTER".strip()
    for idx, photo in enumerate(photos):
        offset, slot = divmod(idx, spec.max_slots_per_sheet)
        sheet = f"{base} {sequence_number(spec, offset)}".strip()
        if not check_sheet_name(result, sheet, "Before Splitter"):
            return result
        result.placements.append(Placement(workflow=Workflow.BEFORE_SPLITTER, photo_path=photo.path,
            sheet_name=sheet, slot_index=slot + 1, caption=f"DES : BEFORE SPLITTER {idx+1}",
            source_index=photo.source_index, title_text=sheet, margin_points=spec.margin_points))
    return result
