"""Versioned configuration registry migrated from VBA modATPConfig.

The registry preserves all 28 VBA configuration values. Defaults marked as
project-approved overrides are intentionally different from the legacy VBA
constant while retaining the legacy value in metadata for auditability.
"""
from __future__ import annotations
from dataclasses import dataclass, field, asdict
from copy import deepcopy
from typing import Any, Mapping

class ConfigValidationError(ValueError):
    pass

# key: (group, type, default, legacy_vba_default, min, max, description)
CONFIG_GROUPS: dict[str, dict[str, dict[str, Any]]] = {
    "image_compression": {
        "max_pixel": {"type":"integer", "default":1200, "legacy_default":1200, "min":1, "max":20000, "unit":"px", "vba":"MaxPixel / MAX_PIXEL_DEFAULT"},
        "jpeg_quality": {"type":"integer", "default":60, "legacy_default":60, "min":1, "max":95, "unit":"%", "vba":"JpegQuality / JPEG_QUALITY_DEFAULT"},
    },
    "photo_layout": {
        "max_slots_per_sheet": {"type":"integer", "default":8, "legacy_default":8, "min":1, "max":500, "unit":"slot", "vba":"MaksimalKotakPerSheet / MAKSIMAL_KOTAK_PER_SHEET_DEFAULT"},
        "safety_inset_pt": {"type":"number", "default":0.25, "legacy_default":0.25, "min":0, "max":100, "unit":"pt", "vba":"SafetyInsetPoint / SAFETY_INSET_POINT_DEFAULT"},
        "min_shape_size_pt": {"type":"number", "default":1.0, "legacy_default":1.0, "min":0.1, "max":100, "unit":"pt", "vba":"MinShapeSizePoint / MIN_SHAPE_SIZE_POINT_DEFAULT"},
        "shape_cleanup_tolerance_pt": {"type":"number", "default":0.5, "legacy_default":0.5, "min":0, "max":100, "unit":"pt", "vba":"ToleransiHapusShape / TOLERANSI_HAPUS_SHAPE_DEFAULT"},
        "image_margin_pt": {"type":"number", "default":5.0, "legacy_default":5.0, "min":0, "max":100, "unit":"pt", "vba":"MarginGambarDefault / MARGIN_GAMBAR_DEFAULT"},
        "pole_image_margin_pt": {"type":"number", "default":5.0, "legacy_default":2.0, "min":0, "max":100, "unit":"pt", "vba":"MarginInputPoleDefault / MARGIN_INPUT_POLE_DEFAULT", "approved_override":True},
    },
    "border_scanner": {
        "min_container_cells": {"type":"integer", "default":16, "legacy_default":16, "min":1, "max":100000, "unit":"cell", "vba":"MinCellKontainer / MIN_CELL_KONTAINER_DEFAULT"},
        "max_scan_rows": {"type":"integer", "default":200, "legacy_default":200, "min":1, "max":1048576, "unit":"row", "vba":"MaksBarisScan / MAKS_BARIS_SCAN_DEFAULT"},
        "max_initial_grid_columns": {"type":"integer", "default":30, "legacy_default":30, "min":1, "max":16384, "unit":"column", "vba":"MaksKolomScanGrid / MAKS_KOLOM_SCAN_GRID_DEFAULT"},
        "max_border_trace_columns": {"type":"integer", "default":40, "legacy_default":40, "min":1, "max":16384, "unit":"column", "vba":"MaksKolomLacakBorder / MAKS_KOLOM_LACAK_BORDER_DEFAULT"},
        "vertical_sort_tolerance_pt": {"type":"number", "default":5.0, "legacy_default":5.0, "min":0, "max":1000, "unit":"pt", "vba":"ToleransiUrutanTop / TOLERANSI_URUTAN_TOP_DEFAULT"},
    },
    "sheet_naming": {
        "template_sheet_name": {"type":"string", "default":"template", "legacy_default":"template", "max_length":31, "vba":"NamaTemplate / NAMA_TEMPLATE_DEFAULT"},
        "fat_line_base_name": {"type":"string", "default":"FAT LINE", "legacy_default":"FAT LINE", "max_length":31, "vba":"NamaDefaultFat / NAMA_DEFAULT_FAT_DEFAULT"},
        "punchlist_sheet_prefix": {"type":"string", "default":"PUNCHLIST", "legacy_default":"PUNCHLIST", "max_length":25, "vba":"NamaPrefixPunchlist / NAMA_PREFIX_PUNCHLIST_DEFAULT"},
        "sheet_title_cell": {"type":"string", "default":"C2", "legacy_default":"C2", "max_length":16, "vba":"SelJudulDefault / SEL_JUDUL_DEFAULT"},
    },
    "opm_value_pipeline": {
        "max_port_number": {"type":"integer", "default":8, "legacy_default":8, "min":1, "max":10000, "vba":"OpmMaxPortNo / OPM_MAX_PORT_NO_DEFAULT"},
        "after_splitter_header_keyword": {"type":"string", "default":"after splitter", "legacy_default":"after splitter", "max_length":200, "vba":"OpmHeaderAfterSplitter / OPM_HEADER_AFTER_SPLITTER_DEFAULT"},
        "feeder_ports_per_slot": {"type":"integer", "default":8, "legacy_default":8, "min":1, "max":10000, "vba":"OpmPortsPerSlot / OPM_PORTS_PER_SLOT_DEFAULT"},
        "feeder_slots_per_page": {"type":"integer", "default":4, "legacy_default":4, "min":1, "max":10000, "vba":"OpmSlotsPerPage / OPM_SLOTS_PER_PAGE_DEFAULT"},
        "distribution_output_base_prefix": {"type":"string", "default":"E2E OPM Distribution", "legacy_default":"E2E OPM Distribution", "max_length":31, "vba":"OpmOutputBasePrefix / OPM_OUTPUT_BASE_PREFIX_DEFAULT"},
        "distribution_input_sheet_prefix": {"type":"string", "default":"OPM FAT ", "legacy_default":"OPM FAT ", "max_length":31, "vba":"OpmInputSheetPrefix / OPM_INPUT_SHEET_PREFIX_DEFAULT"},
        "distribution_anchor_text": {"type":"string", "default":"Test (dBm)", "legacy_default":"Test (dBm)", "max_length":200, "vba":"OpmOutputAnchorText / OPM_OUTPUT_ANCHOR_TEXT_DEFAULT"},
        "distribution_rows_below_anchor_to_clear": {"type":"integer", "default":32, "legacy_default":32, "min":0, "max":1048576, "vba":"OpmClearRowsUnderAnchor / OPM_CLEAR_ROWS_UNDER_ANCHOR_DEFAULT"},
        "distribution_rows_per_input_block": {"type":"integer", "default":16, "legacy_default":16, "min":1, "max":1048576, "vba":"OpmRowsPerInputBlock / OPM_ROWS_PER_INPUT_BLOCK_DEFAULT"},
        "distribution_inputs_per_anchor": {"type":"integer", "default":2, "legacy_default":2, "min":1, "max":10000, "vba":"OpmInputsPerAnchor / OPM_INPUTS_PER_ANCHOR_DEFAULT"},
        "distribution_max_anchors_per_page": {"type":"integer", "default":5, "legacy_default":5, "min":1, "max":10000, "vba":"OpmMaxAnchorsPerPage / OPM_MAX_ANCHORS_PER_PAGE_DEFAULT"},
    },
}

DEFAULT_CONFIG: dict[str, Any] = {
    key: spec["default"]
    for group in CONFIG_GROUPS.values()
    for key, spec in group.items()
}

@dataclass
class SiteIdentity:
    site_id: str = ""
    region: str = ""
    olt_name: str = ""
    cluster_name: str = ""
    cluster_id: str = ""
    detected_from_workbook: bool = False
    detection_sources: dict[str, str] = field(default_factory=dict)

    def validate(self, require_complete: bool = False) -> None:
        # Site ID and Cluster ID are intentionally separate fields.
        if self.site_id and self.cluster_id and self.site_id.strip() == self.cluster_id.strip():
            # Equal values may occur in real data, so do not reject; the fields remain distinct.
            pass
        if require_complete:
            missing = [k for k in ("site_id", "region", "olt_name", "cluster_name", "cluster_id") if not str(getattr(self, k)).strip()]
            if missing:
                raise ConfigValidationError("Identitas site belum lengkap: " + ", ".join(missing))

@dataclass
class ATPConfiguration:
    schema_version: int = 1
    values: dict[str, Any] = field(default_factory=lambda: deepcopy(DEFAULT_CONFIG))
    site_identity: SiteIdentity = field(default_factory=SiteIdentity)
    workflow_order: list[str] = field(default_factory=lambda: ["pole", "fdt", "fat_line", "before_splitter", "after_splitter", "opm_fat", "punchlist"])
    workflow_enabled: dict[str, bool] = field(default_factory=dict)
    source_profile_ids: dict[str, str] = field(default_factory=dict)

    def validate(self) -> None:
        unknown = set(self.values) - set(DEFAULT_CONFIG)
        if unknown:
            raise ConfigValidationError("Parameter konfigurasi tidak dikenal: " + ", ".join(sorted(unknown)))
        for group in CONFIG_GROUPS.values():
            for key, spec in group.items():
                value = self.values.get(key, spec["default"])
                typ = spec["type"]
                if typ == "integer" and (isinstance(value, bool) or not isinstance(value, int)):
                    raise ConfigValidationError(f"{key} harus berupa integer")
                if typ == "number" and (isinstance(value, bool) or not isinstance(value, (int, float))):
                    raise ConfigValidationError(f"{key} harus berupa angka")
                if typ == "string" and not isinstance(value, str):
                    raise ConfigValidationError(f"{key} harus berupa teks")
                if "min" in spec and value < spec["min"]:
                    raise ConfigValidationError(f"{key} minimum {spec['min']}")
                if "max" in spec and value > spec["max"]:
                    raise ConfigValidationError(f"{key} maksimum {spec['max']}")
                if "max_length" in spec and len(value) > spec["max_length"]:
                    raise ConfigValidationError(f"{key} maksimal {spec['max_length']} karakter")
        self.site_identity.validate(False)
        allowed = {"pole", "fdt", "fat_line", "before_splitter", "after_splitter", "opm_fat", "punchlist"}
        if len(self.workflow_order) != len(set(self.workflow_order)) or set(self.workflow_order) != allowed:
            raise ConfigValidationError("workflow_order harus memuat tepat tujuh workflow tanpa duplikasi")


def merge_config_layers(defaults: Mapping[str, Any] | None = None,
                        template: Mapping[str, Any] | None = None,
                        project: Mapping[str, Any] | None = None,
                        request: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Precedence: defaults < template profile < project profile < request override."""
    merged = deepcopy(dict(defaults or DEFAULT_CONFIG))
    for layer in (template, project, request):
        if layer:
            unknown = set(layer) - set(DEFAULT_CONFIG)
            if unknown:
                raise ConfigValidationError("Parameter konfigurasi tidak dikenal: " + ", ".join(sorted(unknown)))
            merged.update(deepcopy(dict(layer)))
    cfg = ATPConfiguration(values=merged)
    cfg.validate()
    return merged


def config_to_dict(config: ATPConfiguration) -> dict[str, Any]:
    config.validate()
    return asdict(config)
