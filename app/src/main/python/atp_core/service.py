from __future__ import annotations
from pathlib import Path
from .models import EngineConfig, EngineResult, PhotoAsset, Plan, Finding
from .ingest import scan_photo_paths
from .audit import validate_ooxml


def _safe_exif_transpose(img):
    from PIL import Image, ImageOps
    try:
        return ImageOps.exif_transpose(img)
    except Exception:
        try:
            exif = img.getexif()
            orientation = exif.get(274) if exif else None
            if orientation == 2:
                return img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            elif orientation == 3:
                return img.transpose(Image.Transpose.ROTATE_180)
            elif orientation == 4:
                return img.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
            elif orientation == 5:
                return img.transpose(Image.Transpose.FLIP_LEFT_RIGHT).transpose(Image.Transpose.ROTATE_90)
            elif orientation == 6:
                return img.transpose(Image.Transpose.ROTATE_270)
            elif orientation == 7:
                return img.transpose(Image.Transpose.FLIP_LEFT_RIGHT).transpose(Image.Transpose.ROTATE_270)
            elif orientation == 8:
                return img.transpose(Image.Transpose.ROTATE_90)
        except Exception:
            pass
        return img

def _validate_identity_anchor_output(workbook_path, anchor_name, target_sheets, identity_values, cell_map, template_name):
    """Validate one value-bearing anchor and formula references on every other generated sheet."""
    from openpyxl import load_workbook
    from .models import Finding
    findings = []
    workbook_stream = open(workbook_path, "rb")
    wb = load_workbook(workbook_stream, read_only=True, data_only=False)
    try:
        if anchor_name == template_name or anchor_name not in wb.sheetnames:
            return [Finding(code="IDENTITY_ANCHOR_INVALID", message=f"Identity Anchor tidak valid: {anchor_name}", severity="error")]
        anchor = wb[anchor_name]
        for cell_ref, expected in identity_values.items():
            actual = anchor[cell_ref].value
            if actual != expected:
                findings.append(Finding(code="IDENTITY_ANCHOR_VALUE_MISMATCH",
                    message=f"Nilai identitas pada anchor {anchor_name}!{cell_ref} tidak sesuai.", severity="error",
                    context={"sheet": anchor_name, "cell": cell_ref}))
        for sheet_name in target_sheets:
            if sheet_name == anchor_name:
                continue
            if sheet_name not in wb.sheetnames:
                findings.append(Finding(code="IDENTITY_TARGET_MISSING", message=f"Sheet target identitas tidak ditemukan: {sheet_name}", severity="error"))
                continue
            ws = wb[sheet_name]
            for cell_ref in identity_values:
                col, row = _identity_cell_parts(cell_ref)
                expected_formula = f"'{anchor_name.replace(chr(39), chr(39)*2)}'!${col}${row}"
                actual = ws[cell_ref].value
                if not (isinstance(actual, str) and actual.startswith("=")):
                    findings.append(Finding(code="IDENTITY_REFERENCE_NOT_FORMULA",
                        message=f"Identitas pada {sheet_name}!{cell_ref} tidak menggunakan formula ke anchor.", severity="error",
                        context={"sheet": sheet_name, "cell": cell_ref}))
                elif actual[1:] != expected_formula:
                    findings.append(Finding(code="IDENTITY_REFERENCE_WRONG_ANCHOR",
                        message=f"Formula identitas pada {sheet_name}!{cell_ref} tidak mengarah ke anchor yang benar.", severity="error",
                        context={"sheet": sheet_name, "cell": cell_ref, "expected": expected_formula, "actual": actual}))
    finally:
        wb.close()
        workbook_stream.close()
    return findings


def _identity_cell_parts(cell_ref: str) -> tuple[str, str]:
    import re
    match = re.fullmatch(r"([A-Z]+)([1-9][0-9]*)", str(cell_ref).upper())
    if not match:
        raise ValueError(f"Alamat cell identitas tidak valid: {cell_ref}")
    return match.group(1), match.group(2)


def _previous_workflow_anchor(workflow: str, known_names: list[str], template_name: str) -> str | None:
    """Place a newly introduced workflow after the preceding workflow family."""
    families = [
        ("pole", lambda n: "POLE" in n.upper()),
        ("fdt", lambda n: n.upper().startswith("FDT")),
        ("fat_line", lambda n: n.upper().startswith("FAT LINE")),
        ("before_splitter", lambda n: "BEFORE SPLITTER" in n.upper()),
        ("after_splitter", lambda n: "AFTER SPLITTER" in n.upper()),
        ("opm", lambda n: n.upper().startswith("OPM FAT")),
        ("punchlist", lambda n: n.upper().startswith("PUNCHLIST")),
    ]
    order = [name for name, _ in families]
    try:
        current_index = order.index(workflow)
    except ValueError:
        return template_name if template_name in known_names else (known_names[-1] if known_names else None)
    predicates = dict(families)
    for previous in reversed(order[:current_index]):
        candidates = [name for name in known_names if predicates[previous](name)]
        if candidates:
            return candidates[-1]
    if template_name in known_names:
        return template_name
    return known_names[-1] if known_names else None


def _smart_position_anchor(target_name: str, workflow: str, known_names: list[str], template_name: str, group_code: str = "") -> str | None:
    """Mirror modKustomInput.CariPosisiSisipSheet and workflow-specific fallbacks."""
    import re
    if workflow in {"pole", "fat_line", "fdt"}:
        if workflow == "pole":
            from .pole_names import extract_pole_group
            candidates = []
            for name in known_names:
                if extract_pole_group(name) == group_code:
                    candidates.append(name)
            if candidates:
                return candidates[-1]
            # New Pole groups follow the last existing Pole output group.
            # The source layout is still always the universal `template`.
            all_pole_sheets = [name for name in known_names if extract_pole_group(name) is not None]
            return all_pole_sheets[-1] if all_pole_sheets else _previous_workflow_anchor(workflow, known_names, template_name)
        # FAT/FDT's extra sheets use a parenthesized suffix in the current
        # product naming decision; insert each after the previous same group.
        base = re.sub(r"\s*\(\d+\)$", "", target_name).casefold()
        candidates = [n for n in known_names if n.casefold() == base or re.sub(r"\s*\(\d+\)$", "", n).casefold() == base]
        if candidates:
            return candidates[-1]
        # A new line code (B after A, C after B, etc.) must follow the last
        # existing FAT Line group. Anchoring every new code to the preceding
        # workflow would reverse their visible order as each sheet is inserted.
        if workflow == "fat_line":
            fat_sheets = [n for n in known_names if n.upper().startswith("FAT LINE ")]
            if fat_sheets:
                return fat_sheets[-1]
        return _previous_workflow_anchor(workflow, known_names, template_name)

    if workflow in {"before_splitter", "after_splitter", "opm", "punchlist"}:
        if workflow == "punchlist":
            prefix = "PUNCHLIST"
        elif workflow == "opm":
            # OPM FAT names append a two-digit number directly to the code:
            # `OPM FAT A01`, so strip trailing digits without requiring a space.
            prefix = re.sub(r"\d+$", "", target_name).strip().casefold()
        else:
            prefix = re.sub(r"\s+\d+$", "", target_name).casefold()
        target_match = re.search(r"(\d+)$", target_name)
        target_no = int(target_match.group(1)) if target_match else 0
        candidates = []
        for name in known_names:
            if workflow == "punchlist":
                m = re.fullmatch(r"PUNCHLIST\s+(\d+)", name.strip(), re.I)
                matches_prefix = bool(m)
            else:
                m = re.fullmatch(re.escape(prefix) + r"\s*(\d+)", name, re.I)
                matches_prefix = bool(m)
            if matches_prefix and m and int(m.group(1)) < target_no:
                candidates.append((int(m.group(1)), name))
        if candidates:
            return max(candidates, key=lambda x: x[0])[1]
        if workflow == "opm":
            # When a new OPM code group starts (e.g. B after A), append it after
            # the last OPM sheet, not back before the preceding workflow family.
            opm_sheets = [n for n in known_names if n.upper().startswith("OPM FAT ")]
            if opm_sheets:
                return opm_sheets[-1]
        return _previous_workflow_anchor(workflow, known_names, template_name)
    return _previous_workflow_anchor(workflow, known_names, template_name)


def _sheets_to_restart(sheet_names: list[str], workflows: set[str]) -> list[str]:
    """Return only generated output sheets owned by workflows being rerun.

    The universal `template` identity/source sheet and unrelated workflow sheets
    are preserved. A batch rerun starts selected output workflows fresh.
    """
    import re
    patterns = {
        "pole": re.compile(r"^(?:EXT )?POLE(?: EXT)? \d+(?: \(\d+\))?$", re.I),
        "fdt": re.compile(r"^FDT(?: \(\d+\))?$", re.I),
        "fat_line": re.compile(r"^FAT LINE [A-Z0-9_-]+(?: \(\d+\))?$", re.I),
        "before_splitter": re.compile(r"^.+ BEFORE SPLITTER(?: \d+)?$", re.I),
        "after_splitter": re.compile(r"^.+ AFTER SPLITTER(?: \d+)?$", re.I),
        "opm": re.compile(r"^OPM FAT [A-Z0-9_-]+\d{2,}(?: \(\d+\))?$", re.I),
        "punchlist": re.compile(r"^PUNCHLIST(?: \d+)?$", re.I),
    }
    removed = []
    for name in sheet_names:
        upper = name.upper()
        if upper == "TEMPLATE":
            continue
        matched = False
        for workflow, pattern in patterns.items():
            if workflow in workflows and pattern.fullmatch(name.strip()):
                matched = True
                break
        if matched:
            removed.append(name)
    return removed


def _scan_universal_template(workbook_path, config):
    """Return the one authoritative template capacity and slot profile."""
    from openpyxl import load_workbook
    from .slots import scan_bordered_slots_in_workbook
    wb = load_workbook(workbook_path, read_only=False, data_only=False)
    try:
        name = config.template_sheet_name
        if name not in wb.sheetnames:
            raise ValueError(f"Workbook wajib memiliki sheet sumber cloning '{name}'.")
        slots = scan_bordered_slots_in_workbook(
            wb, name, min_cells=config.min_container_cells,
            max_rows=config.max_scan_rows, max_cols=config.max_scan_columns,
            max_border_track_columns=config.max_border_track_columns,
            top_tolerance_points=config.top_tolerance_points)
        if not slots:
            raise ValueError(f"Sheet '{name}' tidak memiliki slot foto valid.")
        profile = tuple((x.range, x.caption_cell, round(x.width_points, 3),
                         round(x.height_points, 3), round(x.top_points, 3),
                         round(x.left_points, 3)) for x in slots)
        return len(slots), profile
    finally:
        wb.close()


def _worksheet_layout_fingerprint(ws):
    """Stable physical-layout signature; ignores cell values and photo payloads."""
    def dim_rows():
        return tuple(sorted(
            (int(k), v.height, bool(v.hidden), int(v.outlineLevel or 0),
             bool(v.collapsed), int(getattr(v, "style", 0) or 0))
            for k, v in ws.row_dimensions.items()
        ))
    def dim_cols():
        return tuple(sorted(
            (str(k), v.min, v.max, v.width, bool(v.hidden), int(v.outlineLevel or 0),
             bool(v.collapsed), int(getattr(v, "style", 0) or 0))
            for k, v in ws.column_dimensions.items()
        ))
    cells = tuple(sorted(
        (cell.coordinate, cell.style_id)
        for cell in ws._cells.values() if cell.has_style
    ))
    def image_anchors():
        result = []
        for image_obj in getattr(ws, "_images", []):
            anchor = image_obj.anchor
            if hasattr(anchor, "_from"):
                end = getattr(anchor, "_to", None)
                result.append((anchor._from.col, anchor._from.row,
                               anchor._from.colOff, anchor._from.rowOff,
                               None if end is None else (end.col, end.row, end.colOff, end.rowOff)))
            else:
                result.append((str(anchor),))
        return tuple(sorted(result, key=repr))
    def obj_tuple(obj, names):
        return tuple((name, getattr(obj, name, None)) for name in names)
    return (
        ws.max_row, ws.max_column,
        tuple(sorted(str(r) for r in ws.merged_cells.ranges)),
        dim_rows(), dim_cols(), cells,
        obj_tuple(ws.sheet_format, ("defaultColWidth", "defaultRowHeight", "baseColWidth", "zeroHeight",
                                    "outlineLevelRow", "outlineLevelCol")),
        obj_tuple(ws.sheet_view, ("showGridLines", "showRowColHeaders", "rightToLeft", "showZeros")),
        obj_tuple(ws.page_setup, ("orientation", "paperSize", "scale", "fitToWidth", "fitToHeight",
                                  "pageOrder", "blackAndWhite", "draft", "useFirstPageNumber",
                                  "firstPageNumber", "horizontalDpi", "verticalDpi")),
        obj_tuple(ws.page_margins, ("left", "right", "top", "bottom", "header", "footer")),
        obj_tuple(ws.print_options, ("horizontalCentered", "verticalCentered", "headings", "gridLines")),
        (str(ws.print_area).split("!", 1)[-1] if ws.print_area else None),
        ws.print_title_rows, ws.print_title_cols,
        ws.freeze_panes, ws.auto_filter.ref,
    )


class ATPService:
    """UI-agnostic orchestration boundary. Platform adapters call this service."""
    def __init__(self, config: EngineConfig | None = None):
        self.config = config or EngineConfig()
        self._precompressed_paths: set[str] = set()

    def inspect_photos(self, paths: list[str | Path], progress_callback=None):
        return scan_photo_paths(paths, progress_callback=progress_callback)

    def preview_photo_inventory(self, paths: list[str | Path], workflow, corrections=None, *, include_thumbnails: bool = True, progress_callback=None):
        """Inspect photo sources and return a deterministic, correctable inventory."""
        from .inventory import build_photo_inventory
        from .models import Workflow
        from .ingest import safe_extract_archives
        import tempfile
        with tempfile.TemporaryDirectory(prefix="atp_inventory_") as temp:
            root = Path(temp)
            scan_sources: list[Path] = []
            archive_roots: list[tuple[Path, str]] = []
            archives: list[Path] = []
            for raw in paths:
                source = Path(raw)
                if source.is_file() and source.suffix.casefold() == ".zip":
                    archives.append(source)
                else:
                    scan_sources.append(source)
                    if source.is_dir():
                        archives.extend(sorted(source.rglob("*.zip"), key=lambda p: p.as_posix().casefold()))
            total_files = total_bytes = 0
            for index, archive in enumerate(archives, 1):
                destination = root / f"archive_{index:04d}"
                extracted = safe_extract_archives(
                    [archive], destination,
                    max_depth=self.config.max_archive_depth,
                    max_files=self.config.max_archive_files,
                    max_bytes=self.config.max_uncompressed_bytes,
                    progress_callback=progress_callback,
                )
                total_files += len(extracted)
                total_bytes += sum(p.stat().st_size for p in extracted if p.is_file())
                if total_files > self.config.max_archive_files or total_bytes > self.config.max_uncompressed_bytes:
                    raise ValueError("Total batas ekstraksi arsip terlampaui")
                scan_sources.append(destination)
                archive_roots.append((destination, archive.name))
            photos, findings = self.inspect_photos(scan_sources, progress_callback=progress_callback)
            for photo in photos:
                candidate = Path(photo.path)
                for archive_root, archive_name in archive_roots:
                    try:
                        photo.relative_path = f"{archive_name}/{candidate.relative_to(archive_root).as_posix()}"
                        break
                    except ValueError:
                        continue

            # Account for every extracted/source file, not only valid images.
            from .ingest import IMAGE_EXTENSIONS
            photo_by_path = {str(Path(photo.path).resolve()): photo for photo in photos}
            finding_by_path: dict[str, list] = {}
            for finding in findings:
                raw = finding.context.get("path")
                if raw:
                    finding_by_path.setdefault(str(Path(raw).resolve()), []).append(finding)
            source_file_rows = []
            for source in scan_sources:
                candidates = sorted(source.rglob("*") if source.is_dir() else [source], key=lambda p: p.as_posix().casefold())
                for candidate in candidates:
                    if not candidate.is_file():
                        continue
                    resolved = str(candidate.resolve())
                    if candidate.suffix.casefold() == ".zip":
                        classification, reason = "ARCHIVE_CONTAINER", "Arsip diproses dan isinya dipindai terpisah."
                    elif candidate.suffix.casefold() not in IMAGE_EXTENSIONS:
                        classification, reason = "NON_IMAGE_FILE", "Berkas bukan foto; tidak dikirim ke engine injeksi."
                    elif resolved in photo_by_path:
                        classification, reason = "PHOTO_ACCEPTED", None
                    else:
                        related = finding_by_path.get(resolved, [])
                        classification = "PHOTO_REJECTED"
                        reason = "; ".join(f.message for f in related) or "Foto tidak lolos pemeriksaan ingest."
                    try:
                        display_path = candidate.relative_to(source).as_posix() if source.is_dir() else candidate.name
                    except ValueError:
                        display_path = candidate.name
                    for archive_root, archive_name in archive_roots:
                        try:
                            display_path = f"{archive_name}/{candidate.relative_to(archive_root).as_posix()}"
                            break
                        except ValueError:
                            continue
                    source_file_rows.append({"path": display_path, "classification": classification, "reason": reason})

            inventory = build_photo_inventory(photos, Workflow(workflow), corrections)
            # Web adapters may defer thumbnail creation to the dedicated image
            # endpoint so inventories with thousands of photos do not eagerly
            # decode and base64-encode every image in one request.
            if include_thumbnails:
                # Small JPEG previews keep the browser gallery visual without exposing
                # server filesystem paths or requiring a second image-serving endpoint.
                import base64, io
                from PIL import Image, ImageOps

                photos_by_relative = {photo.relative_path: photo for photo in photos}
                for item in inventory.get("items", []):
                    photo = photos_by_relative.get(item.get("relative_path"))
                    if photo is None:
                        item["thumbnail_data_url"] = None
                        continue
                    try:
                        with Image.open(photo.path) as source_image:
                            preview = _safe_exif_transpose(source_image).convert("RGB")
                            preview.thumbnail((240, 180))
                            buffer = io.BytesIO()
                            preview.save(buffer, format="JPEG", quality=68, optimize=True)
                            item["thumbnail_data_url"] = "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
                    except Exception:
                        item["thumbnail_data_url"] = None
            inventory["findings"] = [f.model_dump(mode="json") for f in findings]
            inventory["source_file_count"] = len(source_file_rows)
            inventory["source_files"] = source_file_rows
            inventory["rejected_or_duplicate"] = sum(row["classification"] == "PHOTO_REJECTED" for row in source_file_rows)
            inventory["non_image_files"] = sum(row["classification"] == "NON_IMAGE_FILE" for row in source_file_rows)
            inventory["archive_containers"] = sum(row["classification"] == "ARCHIVE_CONTAINER" for row in source_file_rows)
            inventory["all_accounted_for"] = (
                len(source_file_rows) > 0
                and all(row["classification"] in {"PHOTO_ACCEPTED", "PHOTO_REJECTED", "NON_IMAGE_FILE", "ARCHIVE_CONTAINER"} for row in source_file_rows)
                and inventory["ready"] + inventory["needs_review"] + inventory["rejected_or_duplicate"] == len(photos) + inventory["rejected_or_duplicate"]
            )
            return inventory

    def validate_workbook(self, path: str | Path):
        return validate_ooxml(path)

    def render_preview(self, workbook_path: str | Path, output_dir: str | Path, timeout_seconds: int = 120):
        from .preview import render_workbook_pdf
        return render_workbook_pdf(str(workbook_path), str(output_dir), timeout_seconds=timeout_seconds)

    def summarize(self, photos: list[PhotoAsset], plan: Plan | None = None) -> EngineResult:
        findings = []
        if plan: findings.extend(plan.findings)
        return EngineResult(status="PLANNED" if plan else "INSPECTED", scanned_photos=len(photos), injected_photos=len(plan.placements) if plan else 0, findings=findings)


    def build_plan(self, workflow, photos, spec):
        """Create deterministic workflow placements from user-supplied rules."""
        from .models import Workflow, FatLineInput, FDTInput, BeforeSplitterInput, AfterSplitterInput, OpmFatInput, PoleInput, PunchlistInput
        from .planner import plan_code_workflow, plan_before_splitter, plan_after_splitter, plan_opm_fat, plan_pole, plan_punchlist
        workflow = Workflow(workflow)
        spec = dict(spec or {})
        spec.setdefault("max_slots_per_sheet", self.config.max_slots_per_sheet)
        if workflow == Workflow.FAT_LINE:
            return plan_code_workflow(photos, FatLineInput.model_validate(spec), workflow)
        if workflow == Workflow.FDT:
            return plan_code_workflow(photos, FDTInput.model_validate(spec), workflow)
        if workflow == Workflow.BEFORE_SPLITTER:
            return plan_before_splitter(photos, BeforeSplitterInput.model_validate(spec))
        if workflow == Workflow.AFTER_SPLITTER:
            return plan_after_splitter(photos, AfterSplitterInput.model_validate(spec))
        if workflow == Workflow.OPM:
            if spec.get("line_groups"):
                from .workflows.opm import plan_multi_line
                return plan_multi_line(photos, spec)
            return plan_opm_fat(photos, OpmFatInput.model_validate(spec))
        if workflow == Workflow.POLE:
            return plan_pole(photos, PoleInput.model_validate(spec))
        if workflow == Workflow.PUNCHLIST:
            return plan_punchlist(photos, PunchlistInput.model_validate(spec))
        raise ValueError(f"Workflow belum tersedia pada planner rilis ini: {workflow.value}")

    def generate(self, workbook_path, output_path, photo_paths, workflow, spec, progress_callback=None):
        """Inspect photos/archives, plan one workflow, then mutate a workbook copy."""
        import tempfile
        from pathlib import Path
        from .models import Workflow, PoleInput, SiteIdentityInput, Finding
        from .ingest import safe_extract_archives

        workflow_enum = Workflow(workflow)
        def emit(stage, label, *, status="running", percent=None, message=None):
            if progress_callback:
                progress_callback({"workflow": workflow_enum.value, "status": status, "stage_id": stage, "stage_label": label, "percent": percent, "message": message or label})
        emit("prepare", "Menyiapkan sumber dan konfigurasi")
        spec = dict(spec or {})
        identity_payload = spec.pop("site_identity", None)
        identity_anchor_sheet = spec.pop("identity_anchor_sheet", None)
        precompressed_paths = spec.pop("precompressed_paths", [])
        self._precompressed_paths = {str(Path(p).resolve()) for p in precompressed_paths}
        with tempfile.TemporaryDirectory(prefix="atp_photo_ingest_") as ingest_tmp:
            temp_root = Path(ingest_tmp)
            # Legacy Pole-specific catalog sheets are retired. They are not
            # accepted as cloning sources; `template` is authoritative.
            try:
                from openpyxl import load_workbook
                from .worksheet_cloner import remove_worksheets
                source_wb = load_workbook(workbook_path, read_only=True, data_only=False)
                try:
                    legacy_templates = [name for name in source_wb.sheetnames if name.startswith("_ATP_TPL_")]
                finally:
                    source_wb.close()
                if legacy_templates:
                    cleaned_workbook = temp_root / "workbook_without_legacy_templates.xlsx"
                    remove_worksheets(workbook_path, cleaned_workbook, legacy_templates)
                    workbook_path = cleaned_workbook
            except Exception as exc:
                return {"output_file": None, "injected": 0, "plan": None,
                        "findings": [Finding(code="LEGACY_TEMPLATE_CLEANUP_FAILED",
                                             message=f"Gagal membersihkan master worksheet lama: {exc}",
                                             severity="error")]}
            scan_sources = []
            archive_index = 0
            archive_total_files = 0
            archive_total_bytes = 0
            archive_inputs = []
            archive_roots = []
            for raw in photo_paths:
                path = Path(raw)
                if path.suffix.casefold() == ".zip" and path.is_file():
                    archive_inputs.append(path)
                    continue
                scan_sources.append(path)
                if path.is_dir():
                    archive_inputs.extend(sorted(path.rglob("*.zip"), key=lambda p: p.as_posix().casefold()))
            emit("archive_extract", "Membaca dan mengekstrak arsip ZIP")
            for archive in archive_inputs:
                archive_index += 1
                extract_root = temp_root / f"archive_{archive_index:04d}"
                try:
                    extracted = safe_extract_archives([archive], extract_root,
                        max_depth=self.config.max_archive_depth,
                        max_files=self.config.max_archive_files,
                        max_bytes=self.config.max_uncompressed_bytes)
                    archive_total_files += len(extracted)
                    archive_total_bytes += sum(item.stat().st_size for item in extracted if item.is_file())
                    if archive_total_files > self.config.max_archive_files or archive_total_bytes > self.config.max_uncompressed_bytes:
                        raise ValueError("Total archive extraction limit exceeded across all supplied archives")
                except Exception as exc:
                    return {"output_file": None, "injected": 0, "plan": None,
                            "findings": [Finding(code="ARCHIVE_EXTRACTION_FAILED", message=f"Gagal mengekstrak {archive.name}: {exc}", severity="error")]}
                scan_sources.append(extract_root)
                archive_roots.append((extract_root, archive.name))

            emit("inventory", "Memeriksa foto dan metadata")
            def scan_progress(stage, done, total, filename):
                percent = int(done * 100 / max(1, total))
                emit("inventory_scan", "Memindai file dan memeriksa metadata foto",
                     percent=percent, message=f"Memeriksa file {done}/{total}: {filename}")
            photos, ingest_findings = self.inspect_photos(scan_sources, progress_callback=scan_progress)
            duplicate_lineage = spec.get("duplicate_lineage") or {}
            if isinstance(duplicate_lineage, dict):
                for photo in photos:
                    lineage = duplicate_lineage.get(photo.relative_path)
                    if lineage:
                        source_path = lineage.get("source_path") if isinstance(lineage, dict) else lineage
                        photo.duplicate_of = str(source_path or "") or None
            for photo in photos:
                photo_path = Path(photo.path)
                for archive_root, archive_name in archive_roots:
                    try:
                        rel = photo_path.relative_to(archive_root)
                        photo.relative_path = f"{archive_name}/{rel.as_posix()}"
                        break
                    except ValueError:
                        continue
            try:
                template_capacity, template_slots = _scan_universal_template(workbook_path, self.config)
            except Exception as exc:
                return {"output_file": None, "injected": 0, "plan": None,
                        "findings": [Finding(code="UNIVERSAL_TEMPLATE_INVALID",
                                             message=f"Template universal tidak valid: {exc}",
                                             severity="error")]}
            effective_capacity = min(self.config.max_slots_per_sheet, template_capacity)
            spec["max_slots_per_sheet"] = effective_capacity

            if workflow_enum == Workflow.OPM:
                from .models import OpmFatInput
                if spec.get("line_groups"):
                    # Multi-line OPM batch: each segment carries its own line code,
                    # start sheet and captions, but all placements are planned and
                    # injected in one workbook mutation.
                    normalized_groups = []
                    for group in spec["line_groups"]:
                        normalized = OpmFatInput.model_validate({
                            "code": group.get("code"),
                            "start_sheet_number": group.get("start_sheet_number", 1),
                            "max_slots_per_sheet": spec.get("max_slots_per_sheet", self.config.max_slots_per_sheet),
                            "captions": group.get("captions", []),
                            "update_captions": group.get("update_captions", True),
                        })
                        normalized_groups.append({**normalized.model_dump(mode="json"),
                                                  "photo_count": int(group.get("photo_count", 0))})
                    if not normalized_groups or any(group["photo_count"] < 1 for group in normalized_groups):
                        return {"output_file": None, "injected": 0, "plan": None,
                                "findings": [Finding(code="INVALID_OPM_LINE_GROUPS", message="Multi-line OPM memerlukan grup Line dan jumlah foto positif.", severity="error")]}
                    spec = {"line_groups": normalized_groups,
                            "max_slots_per_sheet": spec.get("max_slots_per_sheet", self.config.max_slots_per_sheet)}
                else:
                    # VBA starts from the smallest existing OPM FAT sequence unless the
                    # caller supplies an explicit custom sheet-number list.
                    from openpyxl import load_workbook
                    import re
                    wb = load_workbook(workbook_path, read_only=True, data_only=False)
                    names = list(wb.sheetnames); wb.close()
                    opm_spec = OpmFatInput.model_validate(spec)
                    code = re.sub(r"[^A-Z0-9_-]", "", opm_spec.code.strip().upper())
                    if not opm_spec.sheet_numbers:
                        prefix = f"OPM FAT {code}".upper()
                        numbers = []
                        for name in names:
                            match = re.fullmatch(re.escape(prefix) + r"(\d+)", name.upper())
                            if match:
                                numbers.append(int(match.group(1)))
                        if numbers:
                            opm_spec = opm_spec.model_copy(update={"start_sheet_number": min(numbers)})
                    spec = opm_spec.model_dump(mode="json")
            if workflow_enum == Workflow.PUNCHLIST:
                from openpyxl import load_workbook
                import re
                from .models import PunchlistInput
                wb = load_workbook(workbook_path, read_only=True, data_only=False)
                names = list(wb.sheetnames); wb.close()
                punch_spec = PunchlistInput.model_validate(spec)
                existing_numbers = {}
                for name in names:
                    match = re.fullmatch(r"PUNCHLIST\s+(\d+)", name.strip(), re.I)
                    if match:
                        existing_numbers[int(match.group(1))] = name
                # New Punchlist runs start from the configured start_sheet_number.
                # Existing tabs are inspected for capacity/template geometry only;
                # they must not silently shift the new sequence to an old minimum.
                from .slots import scan_bordered_slots
                capacities = {}
                try:
                    for number, sheet_name in existing_numbers.items():
                        capacities[number] = len(scan_bordered_slots(
                            str(workbook_path), sheet_name,
                            min_cells=self.config.min_container_cells,
                            max_rows=self.config.max_scan_rows,
                            max_cols=self.config.max_scan_columns,
                            max_border_track_columns=self.config.max_border_track_columns,
                            top_tolerance_points=self.config.top_tolerance_points))
                    template_capacity = None
                    if self.config.template_sheet_name in names:
                        template_capacity = len(scan_bordered_slots(
                            str(workbook_path), self.config.template_sheet_name,
                            min_cells=self.config.min_container_cells,
                            max_rows=self.config.max_scan_rows,
                            max_cols=self.config.max_scan_columns,
                            max_border_track_columns=self.config.max_border_track_columns,
                            top_tolerance_points=self.config.top_tolerance_points))
                except Exception as exc:
                    return {"output_file": None, "injected": 0, "plan": None, "findings": [Finding(code="PUNCHLIST_SCAN_FAILED", message=f"Gagal memindai slot Punchlist: {exc}", severity="error")]}
                punch_spec = punch_spec.model_copy(update={"sheet_capacities_by_number": capacities, "template_capacity": template_capacity})
                spec = punch_spec.model_dump(mode="json")
            if workflow_enum == Workflow.POLE:
                # Pole outputs are regenerated as fresh clones from the universal
                # template. Existing Pole tabs are never treated as physical masters.
                pole_spec = PoleInput.model_validate(spec)
                resolved = [group.model_copy(update={
                    "master_sheet_name": self.config.template_sheet_name,
                    "template_sheet_name": self.config.template_sheet_name,
                    "existing_sheet_names": [],
                    "slot_capacities": [],
                }) for group in pole_spec.groups]
                pole_spec = pole_spec.model_copy(update={
                    "groups": resolved, "max_slots_per_sheet": effective_capacity})
                spec = pole_spec.model_dump(mode="json")

            emit("planning", "Menyusun penempatan foto dan worksheet")
            plan = self.build_plan(workflow_enum, photos, spec)
            formula_updates = {}
            identity_anchor_info = None
            identity_targets = list(dict.fromkeys(item.sheet_name for item in plan.placements))
            if identity_payload:
                identity = SiteIdentityInput.model_validate(identity_payload)
                resolved_map = identity.cell_map
                if resolved_map is None:
                    from .identity import resolve_site_identity_cell_map
                    resolved_map = resolve_site_identity_cell_map(workbook_path, self.config.template_sheet_name)
                identity_updates = identity.to_cell_updates(resolved_map)
                template_updates = identity_updates.get(identity.sheet_name, {})
                if not template_updates:
                    return {"output_file": None, "injected": 0, "plan": plan,
                            "findings": [Finding(code="IDENTITY_VALUES_EMPTY", message="Tidak ada nilai identitas proyek yang dapat ditulis.", severity="error")]}
                if identity_anchor_sheet:
                    from openpyxl import load_workbook
                    anchor_check = load_workbook(workbook_path, read_only=True, data_only=False)
                    try:
                        if identity_anchor_sheet not in anchor_check.sheetnames or identity_anchor_sheet == self.config.template_sheet_name:
                            raise ValueError(f"Identity Anchor tidak ditemukan atau tidak valid: {identity_anchor_sheet}")
                    finally:
                        anchor_check.close()
                    anchor_name = identity_anchor_sheet
                else:
                    if not identity_targets:
                        return {"output_file": None, "injected": 0, "plan": plan,
                                "findings": [Finding(code="IDENTITY_ANCHOR_NOT_CREATED", message="Tidak ada worksheet hasil duplikasi template yang berhasil dibuat untuk menjadi Identity Anchor.", severity="error")]}
                    # The first target in the actual sequential placement order is
                    # the first successful template clone for this Generate run.
                    anchor_name = identity_targets[0]
                    if anchor_name == self.config.template_sheet_name:
                        return {"output_file": None, "injected": 0, "plan": plan,
                                "findings": [Finding(code="IDENTITY_ANCHOR_INVALID", message="Sheet template asli tidak boleh menjadi Identity Anchor.", severity="error")]}
                anchor_values = {anchor_name: template_updates}
                formula_updates = {}
                for target_sheet in identity_targets:
                    if target_sheet == anchor_name:
                        continue
                    refs = {}
                    escaped_anchor = anchor_name.replace("'", "''")
                    for field_name, target_cell in (resolved_map or {}).items():
                        if target_cell in template_updates:
                            refs[target_cell] = f"'{escaped_anchor}'!${_identity_cell_parts(target_cell)[0]}${_identity_cell_parts(target_cell)[1]}"
                    if refs:
                        formula_updates[target_sheet] = refs
                plan.cell_updates = anchor_values
                identity_anchor_info = {"sheet": anchor_name, "cell_map": dict(resolved_map or {}),
                                        "values": dict(template_updates), "targets": identity_targets}
            plan.findings = ingest_findings + plan.findings
            if not plan.placements:
                plan.findings.append(Finding(code="NO_PLACEMENTS", message="Tidak ada foto yang dapat ditempatkan berdasarkan konfigurasi workflow.", severity="error"))
            if any(f.severity == "error" for f in plan.findings):
                return {"output_file": None, "injected": 0, "plan": plan, "findings": plan.findings}
            # Any pre-existing target tabs are outputs from an earlier layout
            # generation, not cloning masters. Remove them and recreate from the
            # current universal template so template edits propagate consistently.
            source_for_apply = Path(workbook_path)
            target_names = list(dict.fromkeys(item.sheet_name for item in plan.placements))
            try:
                from openpyxl import load_workbook
                from .worksheet_cloner import remove_worksheets
                existing_wb = load_workbook(source_for_apply, read_only=True, data_only=False)
                try:
                    existing_targets = [name for name in target_names if name in existing_wb.sheetnames]
                    if workflow_enum == Workflow.POLE:
                        from .pole_names import extract_pole_group
                        existing_targets = list(dict.fromkeys(existing_targets + [
                            name for name in existing_wb.sheetnames
                            if name != self.config.template_sheet_name and extract_pole_group(name) is not None
                        ]))
                finally:
                    existing_wb.close()
                if existing_targets:
                    cleaned_source = temp_root / "workbook_targets_removed.xlsx"
                    remove_worksheets(source_for_apply, cleaned_source, existing_targets)
                    source_for_apply = cleaned_source
            except Exception as exc:
                return {"output_file": None, "injected": 0, "plan": plan,
                        "findings": plan.findings + [Finding(
                            code="WORKSHEET_REBUILD_FAILED",
                            message=f"Gagal menyiapkan worksheet untuk dibuat ulang dari template universal: {exc}",
                            severity="error")]}
            emit("injection", "Menduplikasi template dan menyisipkan foto")
            def injection_progress(done, total, detail):
                percent = int(done * 100 / max(1, total)) if total else 100
                emit("injection", "Menyisipkan foto ke slot workbook",
                     percent=percent, message=f"Injeksi foto {done}/{total}: {detail}")
            result = self.apply_existing_sheet_plan(
                str(source_for_apply), output_path, plan,
                formula_updates=formula_updates, identity_anchor_info=identity_anchor_info,
                identity_targets=identity_targets, identity_anchor_sheet=identity_anchor_sheet,
                progress_callback=injection_progress)
            # The extracted archive tree is temporary. Return relative archive
            # provenance in the public plan instead of dead temporary paths.
            if result.get("output_file"):
                photo_by_path = {photo.path: photo for photo in photos}
                for placement in plan.placements:
                    photo = photo_by_path.get(placement.photo_path)
                    if photo and any(Path(photo.path).is_relative_to(root) for root, _ in archive_roots):
                        placement.photo_path = photo.relative_path
                for photo in plan.unassigned:
                    if any(Path(photo.path).is_relative_to(root) for root, _ in archive_roots):
                        photo.path = photo.relative_path
            result["plan"] = plan
            if result.get("output_file"):
                emit("workflow_validation", "Workflow selesai; menunggu validasi akhir batch", status="running", percent=None)
            else:
                emit("workflow_failed", "Workflow gagal", status="failed", message="Workflow tidak menghasilkan workbook yang valid")
            return result

    def generate_batch(self, workbook_path, output_path, jobs: list[dict], site_identity: dict | None = None, progress_callback=None):
        """Run multiple workflows into one workbook, following configured workflow order.

        Each intermediate workbook is isolated in a temporary directory. The final
        destination is published only after every workflow and final OOXML audit
        succeeds; the original workbook is never overwritten.
        """
        import shutil
        import tempfile
        from pathlib import Path
        from .models import Workflow, Finding
        from .default_template import get_default_template_path
        source = Path(workbook_path) if workbook_path else get_default_template_path()
        output = Path(output_path)
        if source.resolve() == output.resolve():
            raise ValueError("Output tidak boleh menimpa workbook sumber atau template bawaan")
        if output.exists():
            raise FileExistsError(f"File output sudah ada; gunakan nama output baru: {output}")
        if source.suffix.lower() != output.suffix.lower():
            raise ValueError("Ekstensi output harus sama dengan workbook sumber")
        if not jobs:
            return {"output_file": None, "injected": 0, "findings": [Finding(code="NO_WORKFLOW_JOBS", message="Batch harus memiliki minimal satu workflow.", severity="error")]}
        rank = {workflow.value: index for index, workflow in enumerate(self.config.workflow_order)}
        ordered_jobs = sorted(enumerate(jobs), key=lambda pair: (rank.get(str(pair[1].get("workflow", "")), len(rank)), pair[0]))
        total_injected = 0
        all_findings = []
        created_sheets = []
        identity_anchor_sheet = None
        identity_targets = []
        identity_cell_map = {}
        identity_values = {}
        effective_site_identity = site_identity
        if effective_site_identity is None:
            for candidate in jobs:
                candidate_identity = (candidate.get("spec") or {}).get("site_identity")
                if candidate_identity:
                    effective_site_identity = candidate_identity
                    break
        if progress_callback:
            for _, queued_job in ordered_jobs:
                progress_callback({"workflow": str(queued_job.get("progress_workflow") or queued_job.get("workflow")), "status": "queued", "stage_id": "queued", "stage_label": "Menunggu giliran", "percent": None, "message": "Menunggu giliran"})
        with tempfile.TemporaryDirectory(prefix="atp_batch_") as temp_dir:
            temp = Path(temp_dir)
            current = source
            # Re-running a workflow means regenerate it from a clean slate.
            # Remove old generated tabs once, before planning any job, while
            # retaining the universal identity/template sheet and unrelated workflows.
            selected_workflows = {str(job.get("workflow", "")) for job in jobs}
            from openpyxl import load_workbook
            restart_wb = load_workbook(source, read_only=True, data_only=False, keep_vba=source.suffix.lower()==".xlsm")
            try:
                old_generated = _sheets_to_restart(list(restart_wb.sheetnames), selected_workflows)
            finally:
                restart_wb.close()
            if old_generated:
                from .worksheet_cloner import remove_worksheets
                clean_source = temp / f"restart_clean{source.suffix.lower()}"
                remove_worksheets(source, clean_source, old_generated)
                current = clean_source
            for index, job in ordered_jobs:
                workflow = Workflow(job.get("workflow"))
                step_output = temp / f"step_{index+1:03d}{source.suffix.lower()}"
                spec = dict(job.get("spec") or {})
                if effective_site_identity and "site_identity" not in spec:
                    spec["site_identity"] = effective_site_identity
                if identity_anchor_sheet:
                    spec["identity_anchor_sheet"] = identity_anchor_sheet
                # Use a fresh per-workflow adapter instance. It isolates transient
                # photo-preprocessing state between large jobs while sharing the
                # immutable EngineConfig contract for the whole batch.
                job_service = ATPService(self.config)
                progress_workflow = str(job.get("progress_workflow") or workflow.value)
                def workflow_progress(event, wf=progress_workflow):
                    if progress_callback:
                        progress_callback({**event, "workflow": wf})
                if progress_callback:
                    progress_callback({"workflow": progress_workflow, "status": "running", "stage_id": "starting", "stage_label": "Memulai workflow", "percent": None, "message": "Workflow mulai diproses"})
                result = job_service.generate(current, step_output, job.get("photo_paths") or [], workflow, spec, progress_callback=workflow_progress)
                all_findings.extend(result.get("findings", []))
                if not result.get("output_file"):
                    if progress_callback:
                        progress_callback({"workflow": progress_workflow, "status": "failed", "stage_id": "workflow_failed", "stage_label": "Gagal", "percent": None, "message": "Workflow tidak menghasilkan output"})
                    return {"output_file": None, "injected": total_injected + result.get("injected", 0), "failed_workflow": workflow.value, "findings": all_findings}
                total_injected += int(result.get("injected", 0))
                created_sheets.extend(result.get("created_sheets", []))
                if result.get("identity_anchor_sheet"):
                    identity_anchor_sheet = result["identity_anchor_sheet"]
                identity_targets.extend(result.get("identity_targets", []))
                if result.get("identity_cell_map"):
                    identity_cell_map = result["identity_cell_map"]
                if result.get("identity_values"):
                    identity_values = result["identity_values"]
                current = step_output
                if progress_callback:
                    progress_callback({"workflow": progress_workflow, "status": "completed",
                        "stage_id": "workflow_completed", "stage_label": "Pemrosesan workflow selesai",
                        "percent": 100, "message": f"{workflow.value.replace('_', ' ').upper()}: seluruh foto selesai diproses dan pemeriksaan workflow berhasil."})
                # OOXML/Pillow/lxml workspaces are intentionally short-lived per
                # workflow. Collect cyclic image/XML objects before the next large
                # job so multi-workflow mobile batches do not accumulate buffers.
                import gc
                gc.collect()
            output.parent.mkdir(parents=True, exist_ok=True)
            staged_output = output.with_name(output.name + ".tmp")
            try:
                # One staged copy is sufficient. The universal `template` remains
                # the sole internal source sheet and is hidden by the output finalizer.
                shutil.copyfile(current, staged_output)
                if progress_callback:
                    progress_callback({"workflow": "__batch__", "status": "running", "stage_id": "final_validation", "stage_label": "Validasi akhir workbook", "percent": None, "message": "Menjalankan validasi akhir workbook"})
                staged_findings = self.validate_workbook(staged_output)
                if identity_anchor_sheet and identity_targets:
                    staged_findings.extend(_validate_identity_anchor_output(
                        staged_output, identity_anchor_sheet, list(dict.fromkeys(identity_targets)),
                        identity_values, identity_cell_map, self.config.template_sheet_name))
                if any(f.severity == "error" for f in staged_findings):
                    return {"output_file": None, "injected": total_injected, "findings": all_findings + staged_findings}
                import os
                os.replace(staged_output, output)
            finally:
                staged_output.unlink(missing_ok=True)
        # The staged artifact was audited immediately before atomic publication;
        # auditing the byte-identical destination again only doubled disk I/O.
        return {"output_file": str(output), "injected": total_injected, "created_sheets": created_sheets,
                "identity_anchor_sheet": identity_anchor_sheet,
                "identity_targets": list(dict.fromkeys(identity_targets)),
                "findings": all_findings, "workflow_count": len(ordered_jobs)}

    def apply_existing_sheet_plan(self, workbook_path: str, output_path: str, plan: Plan, *,
                                  formula_updates: dict | None = None, identity_anchor_info: dict | None = None,
                                  identity_targets: list[str] | None = None, identity_anchor_sheet: str | None = None,
                                  progress_callback=None):
        """Apply a plan, cloning the configured template for missing target sheets.

        Workbook mutation stays in OOXML. Unsupported clone relationships or
        ambiguous slot capacity fail closed; the original file is never modified.
        """
        import tempfile
        from pathlib import Path
        from openpyxl import load_workbook
        from .slots import scan_bordered_slots
        from .ooxml_injector import inject_images
        from .worksheet_cloner import clone_worksheets
        from .models import Workflow

        formula_updates = formula_updates or {}
        identity_targets = identity_targets or []
        source = Path(workbook_path)
        output = Path(output_path)
        if source.resolve() == output.resolve():
            raise ValueError("Output tidak boleh menimpa workbook sumber")
        if output.exists():
            raise FileExistsError(f"File output sudah ada; gunakan nama output baru: {output}")
        if source.suffix.lower() not in {".xlsx", ".xlsm"}:
            raise ValueError("Format workbook belum didukung; gunakan XLSX atau XLSM")
        if output.suffix.lower() != source.suffix.lower():
            raise ValueError("Ekstensi output harus sama dengan workbook sumber agar format dan macro tetap terjaga")
        # FAT Line C2 is the logical code title, not the numbered overflow tab.
        # Keep this fallback for callers that construct Placement objects directly.
        import re
        for item in plan.placements:
            if item.workflow == Workflow.FAT_LINE and item.title_text is None:
                item.title_text = re.sub(r"\s*\(\d+\)$", "", item.sheet_name).strip()
        grouped = {}
        for item in plan.placements:
            grouped.setdefault(item.sheet_name, []).append(item)

        wb = load_workbook(source, read_only=True, data_only=False)
        ordered_sheet_names = list(wb.sheetnames)
        sheet_names = set(ordered_sheet_names)
        wb.close()
        missing = [name for name in grouped if name not in sheet_names]
        # Reused sheets must have the same detected slot geometry as the one
        # universal template; otherwise the workbook violates the template contract.
        try:
            template_capacity, template_profile = _scan_universal_template(source, self.config)
            existing_targets = [name for name in grouped if name in sheet_names]
            if existing_targets:
                from openpyxl import load_workbook
                from .slots import scan_bordered_slots_in_workbook
                check_wb = load_workbook(source, read_only=False, data_only=False)
                try:
                    template_fingerprint = _worksheet_layout_fingerprint(check_wb[self.config.template_sheet_name])
                    for target in existing_targets:
                        slots = scan_bordered_slots_in_workbook(
                            check_wb, target,
                            min_cells=self.config.min_container_cells,
                            max_rows=self.config.max_scan_rows,
                            max_cols=self.config.max_scan_columns,
                            max_border_track_columns=self.config.max_border_track_columns,
                            top_tolerance_points=self.config.top_tolerance_points)
                        signature = tuple((x.range, x.caption_cell, round(x.width_points, 3),
                                           round(x.height_points, 3), round(x.top_points, 3),
                                           round(x.left_points, 3)) for x in slots)
                        if (len(slots) != template_capacity or signature != template_profile
                                or _worksheet_layout_fingerprint(check_wb[target]) != template_fingerprint):
                            return {"output_file": None, "injected": 0, "findings": [
                                Finding(code="WORKSHEET_LAYOUT_MISMATCH",
                                        message=f"Worksheet '{target}' tidak identik secara layout dengan sheet template. Perbarui workbook atau hapus sheet lama agar dibuat ulang dari template universal.",
                                        severity="error", context={"sheet": target})]}
                finally:
                    check_wb.close()
        except Exception as exc:
            return {"output_file": None, "injected": 0, "findings": [
                Finding(code="UNIVERSAL_TEMPLATE_INVALID",
                        message=f"Template universal tidak valid: {exc}", severity="error")]}
        planned_target_names = {item.sheet_name for item in plan.placements}
        identity_missing = [name for name in plan.cell_updates if name not in sheet_names and name not in planned_target_names]
        if identity_missing:
            return {"output_file": None, "injected": 0, "findings": [Finding(code="IDENTITY_SHEET_NOT_FOUND", message=f"Sheet identitas tidak ditemukan: {', '.join(identity_missing)}", severity="error")]}
        findings = list(plan.findings)

        working_file = source
        temp_dir_obj = tempfile.TemporaryDirectory(prefix="atp_core_")
        temp_dir = Path(temp_dir_obj.name)
        try:
            if missing:
                template_name = self.config.template_sheet_name
                cloned_path = temp_dir / "workbook_cloned.xlsx"
                try:
                    clone_requests = []
                    # Caption-cell geometry belongs to the universal template and
                    # is identical for every cloned target. Scan it once: calling
                    # scan_bordered_slots(source, template) inside this loop reloads
                    # the entire workbook for every OPM sheet (29 full XLSX parses
                    # for the FDT-2 Line A+B batch), dominating generation time.
                    template_slots = scan_bordered_slots(
                        str(source), template_name,
                        min_cells=self.config.min_container_cells,
                        max_rows=self.config.max_scan_rows,
                        max_cols=self.config.max_scan_columns,
                        max_border_track_columns=self.config.max_border_track_columns,
                        top_tolerance_points=self.config.top_tolerance_points,
                    )
                    clear_caption_cells = [slot.caption_cell for slot in template_slots if slot.caption_cell]
                    # Preserve actual workbook order; workflow positioning uses
                    # the last sheet in the preceding family as its anchor.
                    known_names = list(ordered_sheet_names)
                    for target_name in missing:
                        target_items = grouped[target_name]
                        representative = target_items[0]
                        workflow_name = representative.workflow.value
                        source_template = template_name
                        if source_template not in sheet_names:
                            raise KeyError(f"Sheet sumber cloning universal tidak ditemukan: {source_template}")
                        anchor = _smart_position_anchor(target_name, workflow_name, known_names, source_template, representative.group_code)
                        # Each workflow owns its C2 semantics. Pole passes None to
                        # preserve the physical header; other workflows supply title_text.
                        title_override = representative.title_text
                        clone_requests.append((source_template, target_name, anchor, title_override, clear_caption_cells))
                        known_names.append(target_name)
                    clone_worksheets(source, cloned_path, clone_requests, title_cell=self.config.title_cell)
                except Exception as exc:
                    findings.append(Finding(code="SHEET_CLONE_FAILED", message=f"Gagal membuat worksheet dari template: {exc}", severity="error"))
                    return {"output_file": None, "injected": 0, "findings": findings}
                working_file = cloned_path

            placements = []
            clear_caption_cells_by_sheet = {}
            # Open the OOXML workbook once for the entire slot inventory. Reopening
            # a 100+ MB workbook for every sheet made multi-workflow integration
            # unnecessarily expensive on mobile-class storage.
            from openpyxl import load_workbook
            from .slots import scan_bordered_slots_in_workbook
            scan_wb = load_workbook(working_file, read_only=False, data_only=False)
            try:
                for sheet_name, items in grouped.items():
                    slots = scan_bordered_slots_in_workbook(
                        scan_wb, sheet_name,
                        min_cells=self.config.min_container_cells,
                        max_rows=self.config.max_scan_rows,
                        max_cols=self.config.max_scan_columns,
                        max_border_track_columns=self.config.max_border_track_columns,
                        top_tolerance_points=self.config.top_tolerance_points,
                    )
                    if len(items) > len(slots):
                        findings.append(Finding(code="SLOT_CAPACITY_EXCEEDED", message=f"Sheet '{sheet_name}' memiliki {len(slots)} slot terdeteksi, tetapi {len(items)} foto direncanakan.", severity="error", context={"sheet": sheet_name, "slots": len(slots), "photos": len(items)}))
                        continue
                    if items and items[0].workflow == Workflow.POLE:
                        clear_caption_cells_by_sheet[sheet_name] = [slot.caption_cell for slot in slots if slot.caption_cell]
                    for item, slot in zip(items, slots):
                        fallback_margin = self.config.pole_margin_points if item.workflow == Workflow.POLE else self.config.margin_points
                        placement_margin = item.margin_points if item.margin_points is not None else fallback_margin
                        placements.append((sheet_name, slot, item.photo_path, item.caption, item.title_text, placement_margin, item.format_caption, item.write_caption, str(Path(item.photo_path).resolve()) in self._precompressed_paths))
            finally:
                scan_wb.close()
            if any(f.severity == "error" for f in findings):
                return {"output_file": None, "injected": 0, "findings": findings}

            try:
                count = inject_images(
                    str(working_file), str(output), placements,
                    margin_points=self.config.margin_points,
                    safety_inset_points=self.config.safety_inset_points,
                    min_shape_size_points=self.config.min_shape_size_points,
                    max_pixel=self.config.max_pixel,
                    jpeg_quality=self.config.jpeg_quality,
                    cell_updates=plan.cell_updates,
                    formula_updates=formula_updates,
                    clear_caption_cells_by_sheet=clear_caption_cells_by_sheet,
                    progress_callback=progress_callback,
                )
            except Exception as exc:
                import traceback
                tb = traceback.format_exc()
                findings.append(Finding(code="OOXML_INJECTION_FAILED", message=f"{exc}\n{tb}", severity="error"))
                return {"output_file": None, "injected": 0, "findings": findings}

            # The bundled master template is visible in the pristine package so the workbook
            # remains valid before generation. Hide it after output worksheets have been created.
            from .worksheet_cloner import set_worksheet_state
            set_worksheet_state(output, self.config.template_sheet_name, "veryHidden")
            findings.extend(self.validate_workbook(output))
            if identity_anchor_info:
                identity_validation = _validate_identity_anchor_output(
                    output, identity_anchor_info["sheet"], identity_targets,
                    identity_anchor_info["values"], identity_anchor_info["cell_map"],
                    self.config.template_sheet_name)
                findings.extend(identity_validation)
            if any(f.severity == "error" for f in findings):
                output.unlink(missing_ok=True)
                return {"output_file": None, "injected": count, "findings": findings}
            return {"output_file": str(output), "injected": count, "created_sheets": missing,
                    "identity_anchor_sheet": identity_anchor_info["sheet"] if identity_anchor_info else identity_anchor_sheet,
                    "identity_targets": identity_targets if identity_anchor_info else [],
                    "identity_cell_map": identity_anchor_info["cell_map"] if identity_anchor_info else {},
                    "identity_values": identity_anchor_info["values"] if identity_anchor_info else {},
                    "findings": findings}
        finally:
            temp_dir_obj.cleanup()
