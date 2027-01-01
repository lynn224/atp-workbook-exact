from __future__ import annotations
import json, os, tempfile
from pathlib import Path
from fastapi import APIRouter, HTTPException
from universal_atp_config.registry import (CONFIG_GROUPS, DEFAULT_CONFIG, ATPConfiguration,
    SiteIdentity, ConfigValidationError, config_to_dict, merge_config_layers)

router = APIRouter(tags=["configuration"])
PROFILE_DIR = Path(os.getenv("ATP_CONFIG_DIR", "data/config_profiles"))

@router.get("/config/schema")
def get_schema():
    return {"groups": CONFIG_GROUPS, "identity_fields": ["site_id", "region", "olt_name", "cluster_name", "cluster_id"],
            "workflow_order": ["pole", "fdt", "fat_line", "before_splitter", "after_splitter", "opm_fat", "punchlist"]}

@router.get("/config/default")
def get_default():
    cfg = ATPConfiguration()
    return config_to_dict(cfg)

def parse_configuration(payload: dict | None = None) -> ATPConfiguration:
    """Build the dataclass configuration from JSON, including nested identity."""
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        raise ConfigValidationError("configuration harus berupa object JSON")
    data = dict(payload)
    identity = data.get("site_identity")
    if isinstance(identity, dict):
        try:
            data["site_identity"] = SiteIdentity(**identity)
        except TypeError as exc:
            raise ConfigValidationError(f"site_identity tidak valid: {exc}") from exc
    elif identity is not None and not isinstance(identity, SiteIdentity):
        raise ConfigValidationError("site_identity harus berupa object JSON")
    try:
        cfg = ATPConfiguration(**data)
        cfg.validate()
        return cfg
    except (TypeError, ValueError, ConfigValidationError) as exc:
        if isinstance(exc, ConfigValidationError):
            raise
        raise ConfigValidationError(str(exc)) from exc

@router.post("/config/validate")
def validate_config(payload: dict):
    try:
        cfg = parse_configuration(payload)
        return {"valid": True, "configuration": config_to_dict(cfg)}
    except (TypeError, ValueError, ConfigValidationError) as exc:
        raise HTTPException(422, str(exc)) from exc

@router.put("/config/profile")
def save_profile(payload: dict):
    profile_type = str(payload.get("profile_type", "project"))
    profile_id = str(payload.get("profile_id", "default"))
    if profile_type not in {"project", "template"} or not profile_id.replace("-", "").replace("_", "").isalnum():
        raise HTTPException(422, "Jenis atau ID profil tidak valid")
    try:
        cfg = parse_configuration(payload.get("configuration", {}))
    except (TypeError, ValueError, ConfigValidationError) as exc:
        raise HTTPException(422, str(exc)) from exc
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    target = PROFILE_DIR / f"{profile_type}_{profile_id}.json"
    fd, tmp = tempfile.mkstemp(prefix=".profile_", dir=PROFILE_DIR)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(config_to_dict(cfg), f, ensure_ascii=False, indent=2)
            f.flush(); os.fsync(f.fileno())
        os.replace(tmp, target)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return {"saved": True, "profile_type": profile_type, "profile_id": profile_id}

@router.get("/config/profile/{profile_type}/{profile_id}")
def get_profile(profile_type: str, profile_id: str):
    if profile_type not in {"project", "template"} or not profile_id.replace("-", "").replace("_", "").isalnum():
        raise HTTPException(404, "Profil tidak ditemukan")
    path = PROFILE_DIR / f"{profile_type}_{profile_id}.json"
    if not path.is_file(): raise HTTPException(404, "Profil tidak ditemukan")
    return json.loads(path.read_text(encoding="utf-8"))

def config_to_engine_values(values: dict) -> dict:
    """Translate all VBA-derived settings to the closest Core EngineConfig fields."""
    mapping = {
      "max_pixel":"max_pixel", "jpeg_quality":"jpeg_quality", "max_slots_per_sheet":"max_slots_per_sheet",
      "safety_inset_pt":"safety_inset_points", "min_shape_size_pt":"min_shape_size_points",
      "shape_cleanup_tolerance_pt":"shape_delete_tolerance_points", "image_margin_pt":"margin_points",
      "pole_image_margin_pt":"pole_margin_points", "min_container_cells":"min_container_cells",
      "max_scan_rows":"max_scan_rows", "max_initial_grid_columns":"max_scan_columns",
      "max_border_trace_columns":"max_border_track_columns", "vertical_sort_tolerance_pt":"top_tolerance_points",
      "template_sheet_name":"template_sheet_name", "fat_line_base_name":"default_fat_sheet_prefix",
      "punchlist_sheet_prefix":"punchlist_sheet_prefix", "sheet_title_cell":"title_cell",
      "max_port_number":"opm_max_port_no", "after_splitter_header_keyword":"opm_header_after_splitter",
      "feeder_ports_per_slot":"opm_ports_per_slot", "feeder_slots_per_page":"opm_slots_per_page",
      "distribution_output_base_prefix":"opm_output_base_prefix", "distribution_input_sheet_prefix":"opm_input_sheet_prefix",
      "distribution_anchor_text":"opm_output_anchor_text", "distribution_rows_below_anchor_to_clear":"opm_clear_rows_under_anchor",
      "distribution_rows_per_input_block":"opm_rows_per_input_block", "distribution_inputs_per_anchor":"opm_inputs_per_anchor",
      "distribution_max_anchors_per_page":"opm_max_anchors_per_page"}
    return {mapping[k]: v for k, v in values.items() if k in mapping}
