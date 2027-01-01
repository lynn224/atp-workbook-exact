from __future__ import annotations
from ..models import Plan, Placement, Finding, Workflow, PhotoAsset, FatLineInput


def plan(photos: list[PhotoAsset], spec: FatLineInput) -> Plan:
    """FAT Line: explicit code queues; worksheet suffix only for overflow sheets."""
    result = Plan()
    cursor = 0
    counts = {str(k).strip().upper(): int(v) for k, v in spec.photo_counts_by_code.items()}
    codes = [str(c).strip().upper() for c in spec.codes if str(c).strip()]
    invalid = [code for code in codes if not (code.isascii() and code.isalpha())]
    if invalid:
        result.findings.append(Finding(code="INVALID_FAT_LINE_CODE", message="Kode FAT Line hanya boleh berupa huruf A–Z tanpa angka atau simbol: " + ", ".join(invalid), severity="error"))
        return result
    if len(codes) != len(set(codes)):
        result.findings.append(Finding(code="DUPLICATE_GROUP_CODE", message="Kode FAT Line tidak boleh berulang.", severity="error"))
        return result
    for code in codes:
        if code not in counts:
            result.findings.append(Finding(code="PHOTO_COUNT_MISSING", message=f"Jumlah foto untuk kode FAT {code} wajib diisi.", severity="error"))
            continue
        count = counts[code]
        if count < 0:
            result.findings.append(Finding(code="NEGATIVE_PHOTO_COUNT", message=f"Jumlah foto FAT {code} tidak boleh negatif.", severity="error"))
            continue
        batch = photos[cursor:cursor + count]
        if len(batch) != count:
            result.findings.append(Finding(code="PHOTO_QUEUE_SHORT", message=f"Antrean foto FAT {code} kurang: diminta {count}, tersedia {len(batch)}.", severity="error"))
        cursor += len(batch)
        start = int(spec.start_sheet_number_by_code.get(code, 1))
        if start < 1:
            result.findings.append(Finding(code="INVALID_START_SHEET", message=f"Nomor awal FAT {code} harus positif.", severity="error"))
            continue
        base_name = f"{spec.base_sheet_name.strip()} {code}".strip()
        for idx, photo in enumerate(batch):
            offset, slot = divmod(idx, spec.max_slots_per_sheet)
            sheet_no = start + offset
            global_photo_no = ((sheet_no - 1) * spec.max_slots_per_sheet) + slot + 1
            fat_no = ((global_photo_no - 1) // 2) + 1
            status_map = spec.status_by_photo if hasattr(spec, "status_by_photo") else {}
            status = status_map.get(photo.relative_path) or ("TERBUKA" if global_photo_no % 2 else "TERTUTUP")
            sheet = base_name if offset == 0 else f"{base_name} ({offset + 1})"
            caption = f"DESC : FAT {code}{fat_no:02d} {status}"
            result.placements.append(Placement(workflow=Workflow.FAT_LINE, group_code=code,
                photo_path=photo.path, sheet_name=sheet, slot_index=slot + 1, caption=caption,
                source_index=photo.source_index, title_text=base_name, margin_points=spec.margin_points))
    if cursor < len(photos):
        result.unassigned.extend(photos[cursor:])
        result.findings.append(Finding(code="UNASSIGNED_PHOTOS", message=f"{len(photos)-cursor} foto tidak terpakai oleh kuota FAT Line.", context={"count":len(photos)-cursor}))
    return result
