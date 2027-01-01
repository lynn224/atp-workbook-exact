from __future__ import annotations
import re
from ..models import Plan, Placement, Finding, Workflow, PhotoAsset, OpmFatInput
from .common import sequence_number, check_sheet_name


def normalize_caption(raw: str) -> str:
    """Mirror OPM NormalisasiIsiCaption; deliberately distinct from After Splitter."""
    value = str(raw or "").strip()
    if not value:
        return ""
    if "DESC" in value.upper() and "PORT" in value.upper():
        match = re.search(r"\(([^)]*)\)", value)
        if match:
            value = match.group(1).strip()
    elif value.startswith("(") and value.endswith(")"):
        value = value[1:-1].strip()
    if not value.startswith("-"):
        try:
            float(value.replace(",", "."))
            value = "-" + value
        except ValueError:
            pass
    return value.upper()


def plan(photos: list[PhotoAsset], spec: OpmFatInput) -> Plan:
    result = Plan()
    code = re.sub(r"[^A-Z0-9_-]", "", spec.code.strip().upper())
    if not code:
        result.findings.append(Finding(code="INVALID_OPM_CODE", message="Kode OPM FAT tidak valid.", severity="error"))
        return result
    if not photos:
        result.findings.append(Finding(code="NO_PHOTOS", message="Tidak ada foto untuk OPM FAT.", severity="error"))
        return result
    for idx, photo in enumerate(photos):
        offset, slot = divmod(idx, spec.max_slots_per_sheet)
        number = sequence_number(spec, offset)
        sheet = f"OPM FAT {code}{number:02d}"
        if not check_sheet_name(result, sheet, "OPM FAT"):
            return result
        caption = ""
        if spec.update_captions and idx < len(spec.captions):
            value = normalize_caption(spec.captions[idx])
            if value:
                caption = f"DESC : PORT {slot + 1} ({value})"
        result.placements.append(Placement(workflow=Workflow.OPM, group_code=code,
            photo_path=photo.path, sheet_name=sheet, slot_index=slot + 1, caption=caption,
            source_index=photo.source_index, title_text=sheet, margin_points=spec.margin_points,
            # Empty/missing OPM values intentionally clear stale captions.
            format_caption=True, write_caption=bool(caption)))
    if spec.update_captions and len(spec.captions) not in (0, len(photos)):
        result.findings.append(Finding(code="CAPTION_COUNT_MISMATCH", message=f"Jumlah caption {len(spec.captions)} tidak sama dengan jumlah foto {len(photos)}; caption kosong akan dikosongkan.", context={"captions":len(spec.captions),"photos":len(photos)}))
    return result


def plan_multi_line(photos: list[PhotoAsset], spec: dict) -> Plan:
    """Plan multiple OPM Line segments in one pass and one OOXML mutation."""
    result = Plan()
    cursor = 0
    for group in spec.get("line_groups", []):
        count = int(group.get("photo_count", 0))
        if count < 1:
            result.findings.append(Finding(code="INVALID_OPM_LINE_COUNT", message="Jumlah foto setiap Line OPM harus positif.", severity="error"))
            continue
        batch = photos[cursor:cursor + count]
        if len(batch) != count:
            result.findings.append(Finding(code="PHOTO_QUEUE_SHORT", message=f"Antrean foto OPM Line {group.get('code')} kurang: diminta {count}, tersedia {len(batch)}.", severity="error"))
        cursor += len(batch)
        sub_spec = OpmFatInput.model_validate({
            "code": group.get("code"),
            "start_sheet_number": group.get("start_sheet_number", 1),
            "max_slots_per_sheet": spec.get("max_slots_per_sheet", 8),
            "captions": group.get("captions", []),
            "update_captions": group.get("update_captions", True),
        })
        sub_plan = plan(batch, sub_spec)
        result.placements.extend(sub_plan.placements)
        result.findings.extend(sub_plan.findings)
        result.unassigned.extend(sub_plan.unassigned)
    if cursor < len(photos):
        result.unassigned.extend(photos[cursor:])
        result.findings.append(Finding(code="UNASSIGNED_PHOTOS", message=f"{len(photos)-cursor} foto tidak terpakai oleh seluruh grup Line OPM.", context={"count":len(photos)-cursor}))
    return result
