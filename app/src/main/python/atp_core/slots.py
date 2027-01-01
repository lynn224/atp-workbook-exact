from __future__ import annotations

from dataclasses import dataclass
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter


@dataclass(frozen=True)
class Slot:
    sheet_name: str
    min_row: int
    min_col: int
    max_row: int
    max_col: int
    caption_cell: str
    width_points: float = 0.0
    height_points: float = 0.0
    top_points: float = 0.0
    left_points: float = 0.0

    @property
    def range(self) -> str:
        return f"{get_column_letter(self.min_col)}{self.min_row}:{get_column_letter(self.max_col)}{self.max_row}"


def _has_border(cell, side: str) -> bool:
    side_border = getattr(cell.border, side, None)
    return bool(side_border and side_border.style)


def _full_outer_border(ws, r1: int, c1: int, r2: int, c2: int) -> bool:
    if not all(_has_border(ws.cell(r1, c), "top") for c in range(c1, c2 + 1)):
        return False
    if not all(_has_border(ws.cell(r2, c), "bottom") for c in range(c1, c2 + 1)):
        return False
    if not all(_has_border(ws.cell(r, c1), "left") for r in range(r1, r2 + 1)):
        return False
    if not all(_has_border(ws.cell(r, c2), "right") for r in range(r1, r2 + 1)):
        return False
    return True


def _points_before_row(ws, row: int) -> float:
    default = ws.sheet_format.defaultRowHeight or 15
    return sum(ws.row_dimensions[r].height if ws.row_dimensions[r].height is not None else default for r in range(1, row))


def _points_before_col(ws, col: int) -> float:
    default = ws.sheet_format.defaultColWidth or 8.43
    total = 0.0
    for c in range(1, col):
        width = ws.column_dimensions[get_column_letter(c)].width
        total += (((width if width is not None else default) * 7) + 5) * 0.75
    return total


def _make_slot(ws, sheet_name: str, r1: int, c1: int, r2: int, c2: int) -> Slot:
    caption_row = r2 + 1
    caption = ws.cell(caption_row, c1).coordinate if caption_row <= ws.max_row else ""
    default_col = ws.sheet_format.defaultColWidth or 8.43
    width = 0.0
    for c in range(c1, c2 + 1):
        cw = ws.column_dimensions[get_column_letter(c)].width
        width += (((cw if cw is not None else default_col) * 7) + 5) * 0.75
    default_row = ws.sheet_format.defaultRowHeight or 15
    height = sum(ws.row_dimensions[r].height if ws.row_dimensions[r].height is not None else default_row for r in range(r1, r2 + 1))
    return Slot(sheet_name, r1, c1, r2, c2, caption, width, height,
                _points_before_row(ws, r1), _points_before_col(ws, c1))


def _vba_spatial_sort(slots: list[Slot], tolerance_points: float) -> list[Slot]:
    """Replicate VBA's pairwise top-tolerance then left-to-right ordering."""
    result = list(slots)
    for i in range(len(result) - 1):
        for j in range(i + 1, len(result)):
            a, b = result[i], result[j]
            if abs(a.top_points - b.top_points) > tolerance_points:
                if a.top_points > b.top_points:
                    result[i], result[j] = result[j], result[i]
            elif a.left_points > b.left_points:
                result[i], result[j] = result[j], result[i]
    return result


def scan_bordered_slots_in_workbook(
    wb,
    sheet_name: str,
    min_cells: int = 16,
    max_rows: int = 200,
    max_cols: int = 30,
    max_border_track_columns: int = 40,
    top_tolerance_points: float = 5.0,
) -> list[Slot]:
    """Scan one worksheet from an already-open workbook (batch-efficient)."""
    if sheet_name not in wb.sheetnames:
        raise KeyError(f"Worksheet not found: {sheet_name}")
    ws = wb[sheet_name]
    row_limit = min(ws.max_row, max_rows)
    col_limit = min(ws.max_column, max_cols)
    track_col_limit = min(ws.max_column, max_border_track_columns)
    slots: list[Slot] = []
    processed: set[tuple[int, int]] = set()

    # VBA handles a merged range only at its top-left cell.
    merged_map = {}
    for merged in ws.merged_cells.ranges:
        for row in range(merged.min_row, merged.max_row + 1):
            for col in range(merged.min_col, merged.max_col + 1):
                merged_map[(row, col)] = merged

    for r in range(1, row_limit + 1):
        for c in range(1, col_limit + 1):
            if (r, c) in processed:
                continue
            merged = merged_map.get((r, c))
            if merged is not None:
                if r != merged.min_row or c != merged.min_col:
                    processed.add((r, c))
                    continue
                r1, c1, r2, c2 = merged.min_row, merged.min_col, merged.max_row, merged.max_col
                area_count = (r2 - r1 + 1) * (c2 - c1 + 1)
                if area_count >= min_cells and _full_outer_border(ws, r1, c1, r2, c2):
                    slots.append(_make_slot(ws, sheet_name, r1, c1, r2, c2))
                    processed.update((rr, cc) for rr in range(r1, r2 + 1) for cc in range(c1, c2 + 1))
                else:
                    processed.add((r, c))
                continue

            cell = ws.cell(r, c)
            if not (_has_border(cell, "top") and _has_border(cell, "left")):
                processed.add((r, c))
                continue

            c2 = c
            while c2 <= track_col_limit and not _has_border(ws.cell(r, c2), "right"):
                c2 += 1
            if c2 > track_col_limit:
                processed.add((r, c))
                continue

            r2 = r
            while r2 <= row_limit and not _has_border(ws.cell(r2, c), "bottom"):
                r2 += 1
            if r2 > row_limit:
                processed.add((r, c))
                continue

            area_count = (r2 - r + 1) * (c2 - c + 1)
            valid = area_count >= min_cells and _full_outer_border(ws, r, c, r2, c2)
            # Caption rows in ATP templates may themselves have a complete
            # rectangle. Reject the caption rectangle under the image slot.
            if valid and all(_has_border(ws.cell(r2, cc), "top") for cc in range(c, c2 + 1)):
                valid = False
            if valid:
                slots.append(_make_slot(ws, sheet_name, r, c, r2, c2))
                processed.update((rr, cc) for rr in range(r, r2 + 1) for cc in range(c, c2 + 1))
            else:
                processed.add((r, c))

    return _vba_spatial_sort(slots, top_tolerance_points)

def scan_bordered_slots(
    workbook_path: str,
    sheet_name: str,
    min_cells: int = 16,
    max_rows: int = 200,
    max_cols: int = 30,
    max_border_track_columns: int = 40,
    top_tolerance_points: float = 5.0,
) -> list[Slot]:
    """Open a workbook, scan one sheet, and close it safely."""
    wb = load_workbook(workbook_path, read_only=False, data_only=False)
    try:
        return scan_bordered_slots_in_workbook(
            wb, sheet_name, min_cells, max_rows, max_cols,
            max_border_track_columns, top_tolerance_points)
    finally:
        wb.close()
