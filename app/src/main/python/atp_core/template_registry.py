"""Universal workbook template inspection and Pole identity helpers.

This module deliberately does not maintain workflow-specific template mappings.
The only accepted cloning source is the workbook worksheet named ``template``.
"""
from __future__ import annotations

from pathlib import Path
from openpyxl import load_workbook

from .pole_names import resolve_pole_identity
from .slots import scan_bordered_slots_in_workbook


class TemplateRegistry:
    """Compatibility façade for inspecting the single universal template."""

    @classmethod
    def inspect_workbook(
        cls, workbook_path: str | Path, *, min_cells=16, max_rows=200,
        max_cols=30, max_border_track_columns=40, top_tolerance_points=5.0,
    ):
        wb = load_workbook(workbook_path, read_only=False, data_only=False)
        try:
            name = "template"
            if name not in wb.sheetnames:
                raise ValueError("Workbook wajib memiliki sheet 'template' sebagai satu-satunya sumber cloning.")
            slots = scan_bordered_slots_in_workbook(
                wb, name, min_cells=min_cells, max_rows=max_rows, max_cols=max_cols,
                max_border_track_columns=max_border_track_columns,
                top_tolerance_points=top_tolerance_points,
            )
            return [{
                "sheet_name": name,
                "capacity": len(slots),
                "hidden": wb[name].sheet_state != "visible",
            }]
        finally:
            wb.close()

    @staticmethod
    def pole_definition(
        user_value: str, *, template_sheet: str = "template", capacity: int,
        physical_size: str | None = None, physical_header: str | None = None,
    ) -> dict:
        if str(template_sheet).casefold() != "template":
            raise ValueError("Semua tipe Pole wajib menggunakan sumber cloning universal 'template'.")
        identity = resolve_pole_identity(user_value, physical_size, physical_header)
        return {
            "workflow": "pole",
            "group_code": identity.group_code,
            "sheet_name": identity.sheet_name,
            "c2": identity.c2,
            "category": identity.category,
            "number": identity.number,
            "physical_size": identity.physical_size,
            "template_sheet": "template",
            "capacity": capacity,
        }
