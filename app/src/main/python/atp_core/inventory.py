"""Deterministic photo inventory and explicit correction handling.

This module intentionally does not use AI. It extracts only labels that are
explicitly present in folder/file names; uncertain files remain reviewable.
"""
from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Any

from .models import PhotoAsset, Workflow

_STATUS_PATTERNS = {
    "TERBUKA": re.compile(r"(?:^|[^A-Z0-9])(?:TERBUKA|OPEN)(?:$|[^A-Z0-9])", re.I),
    "TERTUTUP": re.compile(r"(?:^|[^A-Z0-9])(?:TERTUTUP|CLOSED)(?:$|[^A-Z0-9])", re.I),
}


def _natural_key(value: str) -> list[Any]:
    return [int(part) if part.isdigit() else part.casefold() for part in re.split(r"(\d+)", value)]


def _tokens(path: str) -> str:
    return " ".join(PurePosixPath(path.replace("\\", "/")).parts)



def _path_parts(text: str) -> list[str]:
    return [part.strip() for part in PurePosixPath(text.replace("\\", "/")).parts if part.strip()]

def _after_splitter_hierarchy(text: str) -> dict[str, Any]:
    """Read splitter group aliases from path components without changing captions."""
    found: list[str] = []
    for part in _path_parts(text):
        match = re.fullmatch(
            r"(?:AFTER\s+)?(?:SPLITTER|SPL|SPL[-_ ]?)(?:[-_ ]*)([1-3])",
            part, re.I,
        )
        if not match:
            match = re.fullmatch(r"(?:AFTER\s+SPLITTER\s+)([1-3])", part, re.I)
        if match:
            found.append(str(int(match.group(1))))
        elif re.fullmatch(r"[1-3]", part):
            # A numeric-only folder is meaningful only in the After Splitter context.
            found.append(str(int(part)))
    unique = list(dict.fromkeys(found))
    return {
        "group_code": unique[0] if len(unique) == 1 else None,
        "codes": unique,
        "ambiguous": len(unique) > 1,
    }

def _opm_hierarchy(text: str) -> dict[str, Any]:
    """Keep OPM parent line and child subgroup as separate inventory metadata."""
    parent_codes: list[str] = []
    child_codes: list[str] = []
    for part in _path_parts(text):
        # Explicit main-group folders, e.g. OPM LINE A / OPM FAT A.
        parent = re.fullmatch(r"OPM\s+(?:LINE|FAT)\s+([A-Z])", part, re.I)
        if parent:
            parent_codes.append(parent.group(1).upper())
        # Child folders may be A01, A02, B01, etc., with optional OPM prefix.
        child = re.fullmatch(r"(?:OPM\s+)?([A-Z])([0-9]{1,3})", part, re.I)
        if child:
            child_codes.append(f"{child.group(1).upper()}{int(child.group(2)):02d}")
        # A combined OPM FAT A01 name carries both parent and child.
        combined = re.fullmatch(r"OPM\s+FAT\s+([A-Z])([0-9]{1,3})", part, re.I)
        if combined:
            parent_codes.append(combined.group(1).upper())
            child_codes.append(f"{combined.group(1).upper()}{int(combined.group(2)):02d}")
    parents = list(dict.fromkeys(parent_codes))
    children = list(dict.fromkeys(child_codes))
    inferred = []
    if not parents and children:
        inferred = list(dict.fromkeys(code[0] for code in children))
        parents = inferred
    mismatch = bool(parents and children and any(code[0] not in parents for code in children))
    ambiguous = len(parents) > 1 or len(children) > 1 or mismatch
    return {
        "parent_group_code": parents[0] if len(parents) == 1 else None,
        "subgroup_code": children[0] if len(children) == 1 else None,
        "parent_group_codes": parents,
        "subgroup_codes": children,
        "parent_inferred": bool(inferred),
        "ambiguous": ambiguous,
    }

def _extract_group(workflow: Workflow, text: str) -> str | None:
    patterns: dict[Workflow, tuple[re.Pattern[str], ...]] = {
        Workflow.FAT_LINE: (
            re.compile(r"(?<![A-Z0-9])FAT\s*LINE\s*[-_: ]?([A-Z]+)(?:[-_ ]?\d+)?(?![A-Z0-9])", re.I),
            re.compile(r"(?<![A-Z0-9])FAT\s+([A-Z]+)(?:[-_ ]?\d+)?(?![A-Z0-9])", re.I),
        ),
        Workflow.FDT: (
            re.compile(r"(?<![A-Z0-9])FDT\s*[-_: ]?([A-Z0-9][A-Z0-9_-]*)(?![A-Z0-9])", re.I),
        ),
        Workflow.POLE: (
            re.compile(r"(?<![A-Z0-9])(?:(?:NEW|EXT)\s+)?POLE(?:\s+(?:NEW|EXT))?\s*[-_: ]?(\d{1,4})(?!\d)", re.I),
        ),
        Workflow.OPM: (
            re.compile(r"(?<![A-Z0-9])OPM\s+FAT\s+([A-Z][A-Z0-9_-]*?)\d{1,3}(?![A-Z0-9])", re.I),
            re.compile(r"(?<![A-Z0-9])OPM\s+LINE\s+([A-Z][A-Z0-9_-]*)(?![A-Z0-9])", re.I),
        ),
    }
    for pattern in patterns.get(workflow, ()):
        match = pattern.search(text)
        if match:
            code = match.group(1).strip("-_: ").upper() or None
            if workflow == Workflow.POLE and code:
                is_ext = bool(re.search(r"(?:^|[^A-Z0-9])EXT(?:$|[^A-Z0-9])", text, re.I))
                return f"POLE_{'EXT_' if is_ext else ''}{code}"
            return code
    return None


def _extract_opm_sheet_number(text: str) -> int | None:
    match = re.search(r"(?<![A-Z0-9])OPM\s+FAT\s+[A-Z][A-Z0-9_-]*?(\d{1,3})(?!\d)", text, re.I)
    return int(match.group(1)) if match else None


def _extract_status(text: str, workflow: Workflow) -> str | None:
    if workflow == Workflow.PUNCHLIST:
        phases = [phase for phase in ("BEFORE", "AFTER") if re.search(rf"(?:^|[^A-Z0-9]){phase}(?:$|[^A-Z0-9])", text, re.I)]
        return phases[0] if len(phases) == 1 else None
    found = [status for status, pattern in _STATUS_PATTERNS.items() if pattern.search(text)]
    return found[0] if len(found) == 1 else None


def build_photo_inventory(
    photos: list[PhotoAsset], workflow: Workflow | str,
    corrections: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return a complete, stable inventory for one selected workflow.

    Correction keys are PhotoAsset.relative_path values. Supported fields are
    ``group_code``, ``status``, ``sheet_number`` and ``order``. Corrections never silently discard
    an asset; invalid corrections raise ValueError.
    """
    wf = Workflow(workflow)
    corrections = corrections or {}
    known_paths = {p.relative_path for p in photos}
    unknown = sorted(set(corrections) - known_paths)
    if unknown:
        raise ValueError("Koreksi merujuk foto yang tidak ditemukan: " + ", ".join(unknown[:10]))

    items: list[dict[str, Any]] = []
    for photo in photos:
        text = _tokens(photo.relative_path)
        suggested_group = _extract_group(wf, text)
        suggested_status = _extract_status(text, wf)
        after_splitter_hierarchy = _after_splitter_hierarchy(photo.relative_path) if wf == Workflow.AFTER_SPLITTER else None
        opm_hierarchy = _opm_hierarchy(photo.relative_path) if wf == Workflow.OPM else None
        if after_splitter_hierarchy is not None and after_splitter_hierarchy.get("group_code"):
            suggested_group = after_splitter_hierarchy["group_code"]
        if opm_hierarchy is not None and opm_hierarchy.get("parent_group_code"):
            suggested_group = opm_hierarchy["parent_group_code"]
        correction = corrections.get(photo.relative_path, {})
        if not isinstance(correction, dict):
            raise ValueError(f"Koreksi {photo.relative_path} harus berupa object")
        group = correction.get("group_code", suggested_group)
        status = correction.get("status", suggested_status)
        suggested_sheet_number = _extract_opm_sheet_number(text) if wf == Workflow.OPM else None
        sheet_number = correction.get("sheet_number", suggested_sheet_number)
        if sheet_number not in (None, ""):
            try:
                sheet_number = int(sheet_number)
                if sheet_number < 1: sheet_number = None
            except (TypeError, ValueError):
                sheet_number = None
        else:
            sheet_number = None
        if group is not None:
            group = str(group).strip().upper() or None
            if group and wf == Workflow.POLE:
                from .pole_names import normalize_pole_group
                group = normalize_pole_group(group)
        if status is not None:
            status = str(status).strip().upper()
            allowed_statuses = {"BEFORE", "AFTER"} if wf == Workflow.PUNCHLIST else {"TERBUKA", "TERTUTUP"}
            if status not in allowed_statuses:
                raise ValueError(f"Status foto {photo.relative_path} tidak valid untuk workflow {wf.value}")
        order = correction.get("order")
        if order is not None:
            if isinstance(order, bool) or not isinstance(order, int) or order < 1:
                raise ValueError(f"Urutan foto {photo.relative_path} harus bilangan bulat positif")
        hierarchy_ambiguous = bool(
            (after_splitter_hierarchy and after_splitter_hierarchy.get("ambiguous"))
            or (opm_hierarchy and opm_hierarchy.get("ambiguous"))
        )
        if hierarchy_ambiguous:
            state = "NEEDS_REVIEW"
            reason = "Struktur ZIP memiliki kode induk/anak yang bertentangan atau lebih dari satu kandidat; periksa hierarki."
        elif wf == Workflow.POLE and not group:
            state = "NEEDS_REVIEW"
            reason = "Identitas Pole tidak ditemukan pada nama folder/file; isi atau koreksi kode Pole."
        elif wf in {Workflow.FAT_LINE, Workflow.POLE} and not group:
            state = "NEEDS_REVIEW"
            reason = "Kode grup tidak ditemukan pada nama folder/file."
        elif wf == Workflow.FAT_LINE and not status:
            state = "NEEDS_REVIEW"
            reason = "Status TERBUKA/TERTUTUP tidak ditemukan pada nama folder/file."
        elif wf == Workflow.OPM and not group:
            state = "NEEDS_REVIEW"
            reason = "Kode Line OPM tidak ditemukan pada nama folder/file; isi atau koreksi kode Line."
        else:
            state = "READY"
            reason = None
        if wf == Workflow.PUNCHLIST and not status:
            state = "NEEDS_REVIEW"
            reason = "Tahap BEFORE/AFTER tidak dapat dipastikan dari nama folder/file."
        items.append({
            "id": photo.relative_path,
            "relative_path": photo.relative_path,
            "filename": photo.filename,
            "sha256": photo.sha256,
            "size_bytes": photo.size_bytes,
            "format": photo.format,
            "source_index": photo.source_index,
            "workflow": wf.value,
            "suggested_group_code": suggested_group,
            "group_code": group,
            "detection_source": "filename_or_folder" if suggested_group else None,
            "detection_confidence": "high" if suggested_group else "unknown",
            "suggested_status": suggested_status,
            "status": status,
            "sheet_number": sheet_number,
            "zip_hierarchy": (
                {"group_code": after_splitter_hierarchy.get("group_code"),
                 "candidate_codes": after_splitter_hierarchy.get("codes", []),
                 "ambiguous": after_splitter_hierarchy.get("ambiguous", False)}
                if after_splitter_hierarchy is not None else
                ({"parent_group_code": opm_hierarchy.get("parent_group_code"),
                  "subgroup_code": opm_hierarchy.get("subgroup_code"),
                  "parent_group_codes": opm_hierarchy.get("parent_group_codes", []),
                  "subgroup_codes": opm_hierarchy.get("subgroup_codes", []),
                  "parent_inferred": opm_hierarchy.get("parent_inferred", False),
                  "ambiguous": opm_hierarchy.get("ambiguous", False)}
                 if opm_hierarchy is not None else None)
            ),
            "order": order,
            "state": state,
            "reason": reason,
            "corrected": bool(correction),
        })

    if wf == Workflow.OPM:
        # Folder names such as "OPM LINE A" identify a line but do not carry
        # a sheet number. In that case, assign sequential 8-photo sheets in
        # natural path order. Mixed explicit/missing numbering is ambiguous
        # and must be corrected rather than silently collapsing everything to A01.
        by_line: dict[str, list[dict[str, Any]]] = {}
        for item in items:
            by_line.setdefault(str(item.get("group_code") or "").upper(), []).append(item)
        for line_code, line_items in by_line.items():
            missing_numbers = [item for item in line_items if item.get("sheet_number") is None]
            if not missing_numbers:
                continue
            if len(missing_numbers) == len(line_items):
                natural_line_items = sorted(line_items, key=lambda item: (_natural_key(item["relative_path"]), item["source_index"]))
                for index, item in enumerate(natural_line_items):
                    item["sheet_number"] = index // 8 + 1
            else:
                for item in missing_numbers:
                    item["state"] = "NEEDS_REVIEW"
                    item["reason"] = "Nomor sheet OPM tidak konsisten: sebagian foto memiliki nomor eksplisit dan sebagian tidak."

    # Stable ordering: explicit user order first; otherwise natural path order.
    items.sort(key=lambda item: (
        item["order"] is None,
        item["order"] if item["order"] is not None else 0,
        _natural_key(item["relative_path"]),
        item["source_index"],
    ))
    ready = sum(item["state"] == "READY" for item in items)
    review = len(items) - ready
    return {
        "workflow": wf.value,
        "total_photos": len(items),
        "ready": ready,
        "needs_review": review,
        "all_accounted_for": ready + review == len(items),
        "items": items,
    }
