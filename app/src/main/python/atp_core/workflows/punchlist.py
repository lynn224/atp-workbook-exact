from __future__ import annotations
from ..models import Plan, Placement, Finding, Workflow, PhotoAsset, PunchlistInput
from .common import sequence_number, check_sheet_name


def plan(photos: list[PhotoAsset], spec: PunchlistInput) -> Plan:
    result = Plan()
    if not photos:
        result.findings.append(Finding(code="NO_PHOTOS", message="Tidak ada foto untuk Punchlist Cluster.", severity="error"))
        return result
    photo_index = 0
    sheet_offset = 0
    pair_count = (len(photos) + 1) // 2
    if spec.work_types and len(spec.work_types) < pair_count:
        result.findings.append(Finding(
            code="PUNCHLIST_WORK_TYPE_COUNT_MISMATCH",
            message=(f"Punchlist memiliki {pair_count} pasangan pekerjaan, tetapi hanya "
                     f"{len(spec.work_types)} jenis pekerjaan yang diberikan."),
            severity="error",
            context={"photo_count": len(photos), "required_work_types": pair_count,
                     "provided_work_types": len(spec.work_types)},
        ))
        return result
    if len(photos) % 2:
        result.findings.append(Finding(
            code="PUNCHLIST_UNPAIRED_PHOTO",
            message="Jumlah foto Punchlist ganjil; foto terakhir hanya memiliki pasangan BEFORE atau AFTER.",
            severity="warning",
            context={"photo_count": len(photos), "unpaired_source_index": photos[-1].source_index},
        ))
    while photo_index < len(photos):
        number = sequence_number(spec, sheet_offset)
        sheet = f"PUNCHLIST {number}"
        if not check_sheet_name(result, sheet, "Punchlist"):
            return result
        capacity = int(spec.sheet_capacities_by_number.get(number, spec.template_capacity if spec.template_capacity is not None else spec.max_slots_per_sheet))
        if capacity < 1:
            result.findings.append(Finding(code="PUNCHLIST_NO_SLOTS", message=f"Sheet {sheet} tidak memiliki slot foto valid.", severity="error"))
            return result
        take = min(capacity, len(photos) - photo_index)
        for slot in range(take):
            idx = photo_index
            work_type = spec.work_types[idx // 2].strip().upper() if idx // 2 < len(spec.work_types) else ""
            phase = "BEFORE" if idx % 2 == 0 else "AFTER"
            caption = f"DESC : {phase}" + (f" {work_type}" if work_type else "")
            result.placements.append(Placement(workflow=Workflow.PUNCHLIST, photo_path=photos[idx].path,
                sheet_name=sheet, slot_index=slot + 1, caption=caption, source_index=photos[idx].source_index,
                title_text="PUNCHLIST CLUSTER", margin_points=spec.margin_points))
            photo_index += 1
        sheet_offset += 1
    return result
