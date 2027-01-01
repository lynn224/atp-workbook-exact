from __future__ import annotations
import re
from ..models import Plan, Placement, Finding, Workflow, PhotoAsset, AfterSplitterInput
from .common import clean_splitter_prefix, sequence_number, check_sheet_name


def clean_caption_value(raw: str) -> str:
    """Mirror modAfterSplitter.AmbilIsiCaptionBersih, not the OPM normalizer."""
    value = str(raw or "").strip()
    if not value:
        return ""
    match = re.search(r"\((.*?)\)", value)
    if match:
        value = match.group(1)
    elif "DESC" in value.upper() or "PORT" in value.upper():
        nums = re.findall(r"-?\d+(?:[.,]\d+)?", value)
        if nums:
            value = nums[-1]
    value = value.strip()
    while value.startswith(("(", "-")):
        value = value[1:].strip()
    while value.endswith(")"):
        value = value[:-1].strip()
    return value


def plan(photos: list[PhotoAsset], spec: AfterSplitterInput) -> Plan:
    result = Plan()
    if not photos:
        result.findings.append(Finding(code="NO_PHOTOS", message="Tidak ada foto untuk After Splitter.", severity="error"))
        return result
    prefix = clean_splitter_prefix(spec.prefix)
    base = f"{prefix} AFTER SPLITTER".strip()
    for idx, photo in enumerate(photos):
        offset, slot = divmod(idx, spec.max_slots_per_sheet)
        sheet = f"{base} {sequence_number(spec, offset)}".strip()
        if not check_sheet_name(result, sheet, "After Splitter"):
            return result
        caption = ""
        if spec.update_captions and idx < len(spec.captions):
            value = clean_caption_value(spec.captions[idx])
            if value:
                caption = f"DESC : PORT {slot + 1} (-{value})"
        # Product rule: captions are optional. If the user supplies no value,
        # clear the target caption cell rather than preserving stale text.
        result.placements.append(Placement(workflow=Workflow.AFTER_SPLITTER, photo_path=photo.path,
            sheet_name=sheet, slot_index=slot + 1, caption=caption, source_index=photo.source_index,
            title_text=sheet, margin_points=spec.margin_points, format_caption=True,
            write_caption=bool(caption)))
    if spec.update_captions and len(spec.captions) not in (0, len(photos)):
        result.findings.append(Finding(code="CAPTION_COUNT_MISMATCH", message=f"Jumlah caption {len(spec.captions)} tidak sama dengan jumlah foto {len(photos)}; nilai kosong akan mengosongkan caption.", context={"captions":len(spec.captions),"photos":len(photos)}))
    return result
