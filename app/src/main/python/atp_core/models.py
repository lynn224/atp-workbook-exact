from __future__ import annotations
from enum import Enum
from pathlib import Path
from typing import Any
from pydantic import BaseModel, Field, field_validator, model_validator

class Workflow(str, Enum):
    POLE = "pole"
    FDT = "fdt"
    FAT_LINE = "fat_line"
    BEFORE_SPLITTER = "before_splitter"
    AFTER_SPLITTER = "after_splitter"
    OPM = "opm"
    PUNCHLIST = "punchlist"

class PhotoStatus(str, Enum):
    TERBUKA = "TERBUKA"
    TERTUTUP = "TERTUTUP"
    UNMAPPED = "BELUM TERPETAKAN"

class Finding(BaseModel):
    code: str
    message: str
    severity: str = "warning"
    context: dict[str, Any] = Field(default_factory=dict)

class PhotoAsset(BaseModel):
    path: str
    relative_path: str
    filename: str
    sha256: str
    size_bytes: int
    format: str
    source_index: int
    workflow: Workflow | None = None
    group_code: str | None = None
    status: PhotoStatus | None = None
    duplicate_of: str | None = None
    findings: list[Finding] = Field(default_factory=list)

class PhotoGroup(BaseModel):
    workflow: Workflow
    code: str
    photos: list[PhotoAsset]

class Placement(BaseModel):
    workflow: Workflow
    group_code: str = ""
    photo_path: str
    sheet_name: str
    slot_index: int
    slot_range: str = ""
    caption: str
    source_index: int
    template_sheet_name: str | None = None
    title_text: str | None = None
    margin_points: float | None = None
    format_caption: bool = True
    write_caption: bool = True

class Plan(BaseModel):
    placements: list[Placement] = Field(default_factory=list)
    unassigned: list[PhotoAsset] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    cell_updates: dict[str, dict[str, str]] = Field(default_factory=dict)

class EngineConfig(BaseModel):
    # Migrated modATPConfig defaults. Pole margin is intentionally updated to 5 pt.
    max_pixel: int = 1200
    jpeg_quality: int = 60
    max_slots_per_sheet: int = 8
    safety_inset_points: float = 0.25
    min_shape_size_points: float = 1.0
    shape_delete_tolerance_points: float = 0.5
    margin_points: float = 5.0
    pole_margin_points: float = 5.0
    min_container_cells: int = 16
    max_scan_rows: int = 200
    max_scan_columns: int = 30
    max_border_track_columns: int = 40
    top_tolerance_points: float = 5.0
    template_sheet_name: str = "template"
    default_fat_sheet_prefix: str = "FAT LINE"
    punchlist_sheet_prefix: str = "PUNCHLIST"
    title_cell: str = "C2"
    # Retained for profile compatibility; OPM Feeder/Distribution is not in v1 scope.
    opm_max_port_no: int = 8
    opm_header_after_splitter: str = "after splitter"
    opm_ports_per_slot: int = 8
    opm_slots_per_page: int = 4
    opm_output_base_prefix: str = "E2E OPM Distribution"
    opm_input_sheet_prefix: str = "OPM FAT "
    opm_output_anchor_text: str = "Test (dBm)"
    opm_clear_rows_under_anchor: int = 32
    opm_rows_per_input_block: int = 16
    opm_inputs_per_anchor: int = 2
    opm_max_anchors_per_page: int = 5
    max_archive_depth: int = 4
    max_archive_files: int = 10000
    max_uncompressed_bytes: int = 2_000_000_000
    workflow_order: list[Workflow] = Field(default_factory=lambda: [Workflow.POLE, Workflow.FDT, Workflow.FAT_LINE, Workflow.BEFORE_SPLITTER, Workflow.AFTER_SPLITTER, Workflow.OPM])
    value_sources: dict[str, str] = Field(default_factory=lambda: {"max_pixel":"VBA:modATPConfig","jpeg_quality":"VBA:modATPConfig","max_slots_per_sheet":"VBA:modATPConfig","safety_inset_points":"VBA:modATPConfig","min_shape_size_points":"VBA:modATPConfig","shape_delete_tolerance_points":"VBA:modATPConfig","margin_points":"VBA:modATPConfig","pole_margin_points":"product_override:5pt","min_container_cells":"VBA:modATPConfig","max_scan_rows":"VBA:modATPConfig","max_scan_columns":"VBA:modATPConfig","max_border_track_columns":"VBA:modATPConfig","top_tolerance_points":"VBA:modATPConfig","template_sheet_name":"VBA:modATPConfig","default_fat_sheet_prefix":"VBA:modATPConfig","punchlist_sheet_prefix":"VBA:modATPConfig","title_cell":"VBA:modATPConfig"})

    @model_validator(mode="after")
    def validate_config(self):
        if self.max_pixel < 1 or not 1 <= self.jpeg_quality <= 95:
            raise ValueError("max_pixel harus positif dan jpeg_quality harus 1–95")
        if self.max_slots_per_sheet < 1 or self.min_container_cells < 1:
            raise ValueError("Kapasitas slot dan ukuran minimum container harus positif")
        if min(self.max_scan_rows, self.max_scan_columns, self.max_border_track_columns) < 1:
            raise ValueError("Batas scanner harus positif")
        if min(self.margin_points, self.pole_margin_points, self.safety_inset_points,
               self.min_shape_size_points, self.shape_delete_tolerance_points,
               self.top_tolerance_points) < 0:
            raise ValueError("Margin/toleransi tidak boleh negatif")
        if min(self.max_archive_depth, self.max_archive_files, self.max_uncompressed_bytes) < 1:
            raise ValueError("Batas ekstraksi arsip harus positif")
        if len(self.workflow_order) != len(set(self.workflow_order)):
            raise ValueError("workflow_order tidak boleh berisi workflow duplikat")
        return self

class FatLineInput(BaseModel):
    base_sheet_name: str = "FAT LINE"
    codes: list[str]
    photo_counts_by_code: dict[str, int]
    start_sheet_number_by_code: dict[str, int] = Field(default_factory=dict)
    status_by_photo: dict[str, str] = Field(default_factory=dict)
    max_slots_per_sheet: int = 8
    margin_points: float | None = None

    @model_validator(mode="after")
    def validate_config(self):
        if any(not (str(code).isascii() and str(code).isalpha()) for code in self.codes):
            raise ValueError("Kode FAT Line hanya boleh berupa huruf A–Z tanpa angka atau simbol")
        if any(str(status).upper() not in {"TERBUKA", "TERTUTUP"} for status in self.status_by_photo.values()):
            raise ValueError("Status FAT Line harus TERBUKA atau TERTUTUP")
        if self.max_slots_per_sheet < 1:
            raise ValueError("max_slots_per_sheet harus minimal 1")
        if self.margin_points is not None and self.margin_points < 0:
            raise ValueError("margin_points tidak boleh negatif")
        return self


class FDTInput(BaseModel):
    # FDT follows the same code-group + open/closed sequencing pattern as FAT Line.
    base_sheet_name: str = "FDT"
    codes: list[str]
    photo_counts_by_code: dict[str, int]
    start_sheet_number_by_code: dict[str, int] = Field(default_factory=dict)
    max_slots_per_sheet: int = 8
    margin_points: float | None = None

    @model_validator(mode="after")
    def validate_config(self):
        if self.max_slots_per_sheet < 1:
            raise ValueError("max_slots_per_sheet harus minimal 1")
        if self.margin_points is not None and self.margin_points < 0:
            raise ValueError("margin_points tidak boleh negatif")
        return self


class EngineResult(BaseModel):
    status: str
    output_file: str | None = None
    scanned_photos: int = 0
    injected_photos: int = 0
    findings: list[Finding] = Field(default_factory=list)
    metrics: dict[str, Any] = Field(default_factory=dict)

class BeforeSplitterInput(BaseModel):
    prefix: str = ""
    start_sheet_number: int = 1
    sheet_numbers: list[int] = Field(default_factory=list)
    max_slots_per_sheet: int = 8

    margin_points: float | None = None
    @model_validator(mode="after")
    def validate_sequence(self):
        if self.start_sheet_number < 1 or self.max_slots_per_sheet < 1:
            raise ValueError("start_sheet_number dan max_slots_per_sheet harus minimal 1")
        if any(n < 1 for n in self.sheet_numbers):
            raise ValueError("Semua nomor sheet harus minimal 1")
        if len(self.sheet_numbers) != len(set(self.sheet_numbers)):
            raise ValueError("Nomor sheet tidak boleh duplikat")
        if self.margin_points is not None and self.margin_points < 0:
            raise ValueError("margin_points tidak boleh negatif")
        return self

class AfterSplitterInput(BaseModel):
    prefix: str = ""
    start_sheet_number: int = 1
    sheet_numbers: list[int] = Field(default_factory=list)
    max_slots_per_sheet: int = 8
    captions: list[str] = Field(default_factory=list)
    update_captions: bool = True

    margin_points: float | None = None
    @field_validator("captions", mode="before")
    @classmethod
    def normalize_caption_input(cls, value):
        if value is None:
            return []
        if isinstance(value, str):
            # Mirrors VBA's comma/semicolon/newline delimiter handling.
            import re
            return [part.strip().upper() for part in re.split(r"[,;\r\n\t]+", value) if part.strip()]
        return value

    @model_validator(mode="after")
    def validate_sequence(self):
        if self.start_sheet_number < 1 or self.max_slots_per_sheet < 1:
            raise ValueError("start_sheet_number dan max_slots_per_sheet harus minimal 1")
        if any(n < 1 for n in self.sheet_numbers):
            raise ValueError("Semua nomor sheet harus minimal 1")
        if len(self.sheet_numbers) != len(set(self.sheet_numbers)):
            raise ValueError("Nomor sheet tidak boleh duplikat")
        if self.margin_points is not None and self.margin_points < 0:
            raise ValueError("margin_points tidak boleh negatif")
        return self

class OpmFatInput(BaseModel):
    code: str
    start_sheet_number: int = 1
    sheet_numbers: list[int] = Field(default_factory=list)
    max_slots_per_sheet: int = 8
    captions: list[str] = Field(default_factory=list)
    update_captions: bool = True

    margin_points: float | None = None
    @field_validator("captions", mode="before")
    @classmethod
    def normalize_caption_input(cls, value):
        if value is None:
            return []
        if isinstance(value, str):
            import re
            return [part.strip().upper() for part in re.split(r"[,;\r\n\t]+", value) if part.strip()]
        return value

    @model_validator(mode="after")
    def validate_sequence(self):
        if not self.code.strip():
            raise ValueError("Kode OPM FAT wajib diisi")
        if self.start_sheet_number < 1 or self.max_slots_per_sheet < 1:
            raise ValueError("Nomor awal dan kapasitas slot harus minimal 1")
        if any(n < 1 for n in self.sheet_numbers) or len(self.sheet_numbers) != len(set(self.sheet_numbers)):
            raise ValueError("Nomor sheet OPM FAT harus positif dan tidak duplikat")
        if self.margin_points is not None and self.margin_points < 0:
            raise ValueError("margin_points tidak boleh negatif")
        return self


class PoleGroupInput(BaseModel):
    """Explicit Pole group quota; every output is cloned from the universal template."""
    group_code: str
    photo_count: int = Field(ge=0)
    master_sheet_name: str | None = None
    template_sheet_name: str | None = None
    physical_header: str | None = None
    physical_size: str | None = None
    caption_prefix: str | None = None
    existing_sheet_names: list[str] = Field(default_factory=list)
    slot_capacities: list[int] = Field(default_factory=list)
    display_name: str | None = None

    @field_validator("group_code")
    @classmethod
    def normalize_group(cls, value):
        from .pole_names import normalize_pole_group
        return normalize_pole_group(value)

    @model_validator(mode="after")
    def validate_group(self):
        if self.physical_size is not None:
            import re
            size = re.sub(r"\s+", "", str(self.physical_size))
            # Accept the common inch suffix users type in the UI (7/2.5"),
            # then store the normalized dimension without the suffix.
            size = size.replace('”', '"').replace('″', '"').rstrip('"').rstrip("'")
            if not size or not re.fullmatch(r"\d+(?:[,.]\d+)?/\d+(?:[,.]\d+)?", size):
                raise ValueError("physical_size harus berupa ukuran seperti '7/5', '7/2,5', '7/2.5' atau '9/3'.")
            self.physical_size = size
        if self.physical_header is not None and not str(self.physical_header).strip():
            raise ValueError("physical_header tidak boleh kosong jika diisi")
        if self.caption_prefix is not None:
            self.caption_prefix = str(self.caption_prefix).strip().upper()
            if self.caption_prefix not in {"", "EXT"}:
                raise ValueError("caption_prefix hanya mendukung kosong atau EXT")
        if any(capacity < 0 for capacity in self.slot_capacities):
            raise ValueError("slot_capacities tidak boleh negatif")
        if len(self.existing_sheet_names) != len(set(self.existing_sheet_names)):
            raise ValueError("existing_sheet_names tidak boleh duplikat")
        return self

class PoleInput(BaseModel):
    groups: list[PoleGroupInput]
    caption_mode: str = "YES"
    max_slots_per_sheet: int = 8
    margin_points: float | None = None

    @field_validator("caption_mode")
    @classmethod
    def validate_caption_mode(cls, value):
        value = str(value).strip().upper()
        if value not in {"YES", "NO"}:
            raise ValueError("caption_mode harus YES atau NO")
        return value

    @model_validator(mode="after")
    def validate_groups(self):
        if self.max_slots_per_sheet < 1:
            raise ValueError("max_slots_per_sheet harus minimal 1")
        if self.margin_points is not None and self.margin_points < 0:
            raise ValueError("margin_points tidak boleh negatif")
        codes = [g.group_code for g in self.groups]
        if len(codes) != len(set(codes)):
            raise ValueError("Kode grup Pole tidak boleh duplikat")
        return self


class PunchlistInput(BaseModel):
    work_types: list[str] = Field(default_factory=list)
    start_sheet_number: int = 1
    sheet_numbers: list[int] = Field(default_factory=list)
    max_slots_per_sheet: int = 8
    margin_points: float | None = None
    sheet_capacities_by_number: dict[int, int] = Field(default_factory=dict)
    template_capacity: int | None = None

    @field_validator("work_types", mode="before")
    @classmethod
    def normalize_work_types(cls, value):
        if value is None:
            return []
        if isinstance(value, str):
            import re
            return [part.strip().upper() for part in re.split(r"[,;\r\n\t]+", value) if part.strip()]
        return [str(part).strip().upper() for part in value if str(part).strip()]

    @model_validator(mode="after")
    def validate_sequence(self):
        if self.start_sheet_number < 1 or self.max_slots_per_sheet < 1:
            raise ValueError("Nomor awal dan kapasitas slot harus minimal 1")
        if self.margin_points is not None and self.margin_points < 0:
            raise ValueError("margin_points tidak boleh negatif")
        if self.template_capacity is not None and self.template_capacity < 0:
            raise ValueError("template_capacity tidak boleh negatif")
        if any(k < 1 or v < 0 for k, v in self.sheet_capacities_by_number.items()):
            raise ValueError("Kapasitas sheet Punchlist tidak valid")
        if any(n < 1 for n in self.sheet_numbers) or len(self.sheet_numbers) != len(set(self.sheet_numbers)):
            raise ValueError("Nomor sheet Punchlist harus positif dan tidak duplikat")
        return self


class SiteIdentityInput(BaseModel):
    """Explicit site identity values and worksheet cell mapping."""
    region: str | None = None
    olt_name: str | None = None
    cluster_name: str | None = None
    cluster_id: str | None = None
    site_id: str | None = None
    sheet_name: str = "template"
    cell_map: dict[str, str] | None = None
    prefixes: dict[str, str] = Field(default_factory=lambda: {
        "region": "", "olt_name": ": ", "cluster_name": ": ", "cluster_id": ": "
    })

    def to_cell_updates(self, resolved_cell_map: dict[str, str] | None = None) -> dict[str, dict[str, str]]:
        values = {
            "region": self.region, "olt_name": self.olt_name,
            "cluster_name": self.cluster_name, "cluster_id": self.cluster_id,
            "site_id": self.site_id
        }
        updates = {}
        for key, value in values.items():
            if value is None or not str(value).strip():
                continue
            mapping = self.cell_map or resolved_cell_map or {}
            cell = mapping.get(key)
            if not cell:
                if key == "site_id":
                    continue
                raise ValueError(f"Mapping cell untuk {key} belum ditentukan")
            import re
            if not re.fullmatch(r"[A-Z]{1,3}[1-9][0-9]*", str(cell).upper()):
                raise ValueError(f"Alamat cell identitas tidak valid untuk {key}: {cell}")
            updates[str(cell).upper()] = self.prefixes.get(key, "") + str(value).strip()
        return {self.sheet_name: updates} if updates else {}
