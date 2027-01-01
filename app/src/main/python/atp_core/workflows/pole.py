from __future__ import annotations
import re
from ..models import Plan, Placement, Finding, Workflow, PhotoAsset, PoleInput
from ..pole_names import resolve_pole_identity


def plan(photos: list[PhotoAsset], spec: PoleInput) -> Plan:
    """Pole FIFO by explicit group quotas; templates may live in a separate hidden catalog.

    Existing Pole tabs are optional. When a group has no visible worksheet, the
    caller must supply an explicitly mapped template_sheet_name. The target tab
    is created from the group identity, never inferred from photo metadata.
    """
    result = Plan()
    cursor = 0
    globally_used_names: set[str] = set()
    for group in spec.groups:
        code = group.group_code.strip().upper()
        count = group.photo_count
        batch = photos[cursor:cursor + count]
        if len(batch) != count:
            result.findings.append(Finding(code="PHOTO_QUEUE_SHORT", message=f"Antrean foto Pole {code} kurang: diminta {count}, tersedia {len(batch)}.", severity="error", context={"group":code,"requested":count,"available":len(batch)}))
        cursor += len(batch)

        # The universal template is the only cloning source for every Pole type.
        # Legacy template fields are accepted for payload compatibility but ignored.
        template = "template"
        existing_names = list(group.existing_sheet_names)

        # All Pole sheets have the same capacity because every one is cloned
        # from the universal template. Per-sheet capacity overrides are legacy
        # payload fields and are deliberately ignored.
        template_capacity = spec.max_slots_per_sheet
        capacities = [template_capacity] * len(existing_names)
        if template_capacity < 1:
            result.findings.append(Finding(code="POLE_NO_CLONE_CAPACITY", message=f"Template Pole {template} tidak memiliki slot foto yang valid.", severity="error"))
            continue

        try:
            identity = resolve_pole_identity(code, group.physical_size, group.physical_header)
        except ValueError as exc:
            result.findings.append(Finding(code="POLE_PHYSICAL_TYPE_INVALID", message=str(exc), severity="error", context={"group": code}))
            continue
        base = (group.display_name.strip() if group.display_name else identity.sheet_name) if code == "POLE_UMUM" else identity.sheet_name
        base = re.sub(r"\s*\(\d+\)$", "", base).strip()
        used_names = set(existing_names) | globally_used_names
        # A duplicated photo and its source must never occupy the same sheet.
        # Greedy packing preserves normal order while deferring a conflicting copy
        # to the next available sheet. Copies remain in the same POLE group.
        originals = [photo for photo in batch if not photo.duplicate_of]
        copies = [photo for photo in batch if photo.duplicate_of]
        # Randomize copy placement within its target group's queue while keeping
        # each copy after its source. This distributes copies rather than simply
        # appending all of them at the end of the POLE inventory.
        import random
        randomizer = random.SystemRandom()
        randomizer.shuffle(copies)
        remaining = list(originals)
        for copied_photo in copies:
            source_positions = [i for i, photo in enumerate(remaining)
                                if photo.relative_path == copied_photo.duplicate_of]
            insert_after_source = (source_positions[0] + 1) if source_positions else 0
            insert_at = randomizer.randint(insert_after_source, len(remaining))
            remaining.insert(insert_at, copied_photo)
        sheet_batches = []
        assigned_sheet: dict[str, int] = {}
        while remaining:
            sheet_number = len(sheet_batches)
            current_sheet = []
            deferred = []
            for candidate in remaining:
                conflicts = any(
                    candidate.duplicate_of == placed.relative_path
                    or placed.duplicate_of == candidate.relative_path
                    for placed in current_sheet
                )
                source_sheet = assigned_sheet.get(candidate.duplicate_of or "")
                other_originals_remain = any(not photo.duplicate_of for photo in remaining
                                             if photo.relative_path != candidate.relative_path)
                avoid_adjacent = (source_sheet is not None and sheet_number <= source_sheet + 1
                                  and other_originals_remain)
                if len(current_sheet) < template_capacity and not conflicts and not avoid_adjacent:
                    current_sheet.append(candidate)
                else:
                    deferred.append(candidate)
            if not current_sheet:
                current_sheet.append(deferred.pop(0))
            for photo in current_sheet:
                assigned_sheet[photo.relative_path] = sheet_number
            sheet_batches.append(current_sheet)
            remaining = deferred
        sheet_index = 0
        caption_counter = 1
        next_suffix = 2
        physical_header = identity.c2
        for sheet_batch in sheet_batches:
            if sheet_index < len(existing_names):
                sheet = existing_names[sheet_index]
                capacity = capacities[sheet_index]
            elif sheet_index == 0 and base.casefold() not in {n.casefold() for n in used_names}:
                sheet = base
                capacity = template_capacity
                used_names.add(sheet)
            else:
                while f"{base} ({next_suffix})".casefold() in {n.casefold() for n in used_names}:
                    next_suffix += 1
                sheet = f"{base} ({next_suffix})"
                used_names.add(sheet)
                next_suffix += 1
                capacity = template_capacity
            globally_used_names.add(sheet)
            sheet_index += 1
            if capacity < 1:
                result.findings.append(Finding(code="POLE_NO_SLOTS", message=f"Sheet {sheet} tidak memiliki slot foto valid.", severity="error"))
                break
            take = min(capacity, len(sheet_batch))
            for slot in range(take):
                photo = sheet_batch[slot]
                caption = (f"DESC : {identity.caption_prefix}P{caption_counter:03d}" if spec.caption_mode == "YES" else "")
                result.placements.append(Placement(workflow=Workflow.POLE, group_code=code,
                    photo_path=photo.path, sheet_name=sheet, slot_index=slot + 1,
                    caption=caption, source_index=photo.source_index,
                    template_sheet_name=template, title_text=physical_header,
                    margin_points=spec.margin_points, format_caption=True,
                    write_caption=bool(caption)))
                caption_counter += 1
    if cursor < len(photos):
        result.unassigned.extend(photos[cursor:])
        result.findings.append(Finding(code="UNASSIGNED_PHOTOS", message=f"{len(photos)-cursor} foto tidak terpakai oleh kuota Pole.", context={"count":len(photos)-cursor}))
    return result
