from __future__ import annotations
from ..models import Plan, Placement, Finding, Workflow, PhotoAsset, FDTInput


def plan(photos: list[PhotoAsset], spec: FDTInput) -> Plan:
    """FDT group-and-queue: each explicit group consumes its own FIFO quota."""
    result = Plan()
    cursor = 0
    global_slot_index = 0
    counts = {str(k).strip().upper(): int(v) for k, v in spec.photo_counts_by_code.items()}
    codes = [str(c).strip().upper() for c in spec.codes if str(c).strip()]
    if len(codes) != len(set(codes)):
        result.findings.append(Finding(code="DUPLICATE_GROUP_CODE", message="Identitas grup FDT tidak boleh berulang.", severity="error"))
        return result
    for code in codes:
        if code not in counts:
            result.findings.append(Finding(code="PHOTO_COUNT_MISSING", message=f"Jumlah foto untuk grup FDT {code} wajib diisi.", severity="error"))
            continue
        count = counts[code]
        if count < 0:
            result.findings.append(Finding(code="NEGATIVE_PHOTO_COUNT", message=f"Jumlah foto FDT {code} tidak boleh negatif.", severity="error"))
            continue
        batch = photos[cursor:cursor + count]
        if len(batch) != count:
            result.findings.append(Finding(code="PHOTO_QUEUE_SHORT", message=f"Antrean foto FDT {code} kurang: diminta {count}, tersedia {len(batch)}.", severity="error"))
        cursor += len(batch)
        start = int(spec.start_sheet_number_by_code.get(code, 1))
        if start < 1:
            result.findings.append(Finding(code="INVALID_START_SHEET", message=f"Nomor awal FDT {code} harus positif.", severity="error"))
            continue
        # FDT worksheet identity is fixed: tab and C2 remain exactly "FDT".
        # Group codes are used for FIFO allocation and captions only.
        base_name = spec.base_sheet_name.strip() or "FDT"
        for idx, photo in enumerate(batch):
            group_ordinal = ((start - 1) * spec.max_slots_per_sheet) + idx + 1
            pair_no = ((group_ordinal - 1) // 2) + 1
            status = "TERBUKA" if group_ordinal % 2 else "TERTUTUP"
            sheet_offset, slot = divmod(global_slot_index, spec.max_slots_per_sheet)
            sheet = base_name if sheet_offset == 0 else f"{base_name} ({sheet_offset + 1})"
            # FDT captions identify only the workflow/group and state; unlike FAT,
            # FDT has no ordinal suffix (the source VBA convention is non-numbered).
            caption = f"DESC : FDT {status}" if code == "FDT" else f"DESC : FDT {code} {status}"
            result.placements.append(Placement(workflow=Workflow.FDT, group_code=code,
                photo_path=photo.path, sheet_name=sheet, slot_index=slot + 1, caption=caption,
                source_index=photo.source_index, title_text=base_name, margin_points=spec.margin_points))
            global_slot_index += 1
    if cursor < len(photos):
        result.unassigned.extend(photos[cursor:])
        result.findings.append(Finding(code="UNASSIGNED_PHOTOS", message=f"{len(photos)-cursor} foto tersisa setelah kuota seluruh grup FDT.", context={"count":len(photos)-cursor}))
    return result
