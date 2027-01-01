from __future__ import annotations
from pathlib import Path


def get_default_template_path() -> Path:
    """Return the bundled, sanitized workbook template pack."""
    path = Path(__file__).parent / "templates" / "atp_default_template.xlsx"
    if not path.is_file():
        raise FileNotFoundError("Bundled ATP default template pack is missing")
    return path


def default_template_metadata() -> dict:
    return {
        "template_id": "atp-universal-template-v1",
        "version": "2",
        "format": "xlsx",
        "source_profile": "FDT-2 standard workbook, sanitized",
        "workflows": ["pole", "fdt", "fat_line", "before_splitter", "after_splitter", "opm", "punchlist"],
        "template_source": "template",
        "template_policy": "single_universal_clone_source",
        "layout_policy": "all_generated_worksheets_clone_the_current_template_layout",
        "capacity_policy": "scan_actual_template_slots_then_apply_advanced_configuration_cap",
        "pole_type_policy": {
            "categories": ["NEW", "EXT"],
            "identity_fields": ["group_number", "category", "resolved_physical_size"],
            "physical_size_default": "derive_from_two_digit_pole_number",
            "physical_size_manual_override": True,
            "supports_custom_sizes": True,
            "header_rule": "POLE CLUSTER {category} {resolved_physical_size} inch",
        },
        "identity_sheet": "template",
        "identity_cells": {"region": "F2", "olt_name": "F3", "cluster_name": "F4", "cluster_id": "F5"},
    }
