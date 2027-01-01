from __future__ import annotations

"""Conservative OOXML worksheet cloning.

Copies a worksheet part without round-tripping the workbook through openpyxl.
Only relationship types whose semantics are safe to duplicate/share are accepted.
Unknown relationship types fail closed rather than silently dropping workbook features.
"""

import re
import zipfile
from pathlib import Path
from posixpath import dirname, normpath, relpath
from lxml import etree

NS = {
    "main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
    "ct": "http://schemas.openxmlformats.org/package/2006/content-types",
}
REL_BASE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"


def _xml(data: bytes):
    return etree.fromstring(data)


def _ser(root) -> bytes:
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _rels_path(part: str) -> str:
    folder, name = part.rsplit("/", 1)
    return f"{folder}/_rels/{name}.rels"


def _resolve(source_part: str, target: str) -> str:
    if target.startswith("/"):
        return normpath(target.lstrip("/"))
    return normpath(dirname(source_part) + "/" + target)


def _target(source_part: str, target_part: str) -> str:
    return relpath(target_part, dirname(source_part))


def _next_number(files: dict[str, bytes], pattern: str) -> int:
    nums = [int(m.group(1)) for name in files if (m := re.fullmatch(pattern, name))]
    return max(nums, default=0) + 1


def _next_rid(root) -> str:
    nums = [int(m.group(1)) for e in root if (m := re.fullmatch(r"rId(\d+)", e.get("Id", "")))]
    return f"rId{max(nums, default=0) + 1}"


def _sheet_maps(files: dict[str, bytes]):
    workbook = _xml(files["xl/workbook.xml"])
    rels = _xml(files["xl/_rels/workbook.xml.rels"])
    relmap = {e.get("Id"): e.get("Target") for e in rels}
    mapping = {}
    for sheet in workbook.xpath(".//main:sheets/main:sheet", namespaces=NS):
        rid = sheet.get(f"{{{NS['r']}}}id")
        mapping[sheet.get("name")] = _resolve("xl/workbook.xml", relmap[rid])
    return workbook, rels, mapping


def _unique_sheet_name(name: str, existing: set[str]) -> str:
    clean = name.strip()
    if not clean or len(clean) > 31 or any(c in clean for c in "[]:*?/\\"):
        raise ValueError(f"Nama worksheet tidak valid menurut aturan Excel: {name!r}")
    if clean.casefold() in {x.casefold() for x in existing}:
        raise ValueError(f"Worksheet sudah ada: {clean}")
    return clean


def _clear_cell_contents(sheet_root, cell_ref: str) -> None:
    """Equivalent to VBA Range.ClearContents while retaining cell formatting."""
    cells = sheet_root.xpath(f".//main:c[@r='{cell_ref}']", namespaces=NS)
    for cell in cells:
        for child in list(cell):
            cell.remove(child)
        cell.attrib.pop("t", None)


def clone_worksheets(input_path: str | Path, output_path: str | Path, requests: list[tuple], *, title_cell: str = "C2") -> list[str]:
    """Clone template sheets for missing targets. requests=(template_name,new_sheet_name).

    Existing source workbook is never modified. Drawing XML is cloned to a new part;
    referenced media are shared read-only. Printer settings are copied to a new part.
    Unsupported per-sheet relationships are rejected.
    """
    src, out = Path(input_path), Path(output_path)
    if not requests:
        if src.resolve() != out.resolve(): out.write_bytes(src.read_bytes())
        return []
    with zipfile.ZipFile(src, "r") as zin:
        files = {n: zin.read(n) for n in zin.namelist()}
    workbook, workbook_rels, sheet_map = _sheet_maps(files)
    existing = set(sheet_map)
    content = _xml(files["[Content_Types].xml"])
    created: list[str] = []

    for request in requests:
        template_name, raw_new_name = request[:2]
        after_sheet_name = request[2] if len(request) > 2 else None
        title_override = request[3] if len(request) > 3 else raw_new_name
        clear_caption_cells = request[4] if len(request) > 4 else []
        new_name = _unique_sheet_name(raw_new_name, existing)
        if template_name not in sheet_map:
            raise KeyError(f"Template worksheet tidak ditemukan: {template_name}")
        ordered_sheets = workbook.xpath(".//main:sheets/main:sheet", namespaces=NS)
        source_sheet_index = next(i for i, sh in enumerate(ordered_sheets) if sh.get("name") == template_name)
        if after_sheet_name and after_sheet_name in existing:
            anchor_index = next(i for i, sh in enumerate(ordered_sheets) if sh.get("name") == after_sheet_name)
            insert_index = anchor_index + 1
        else:
            insert_index = len(ordered_sheets)
        if source_sheet_index >= insert_index:
            source_sheet_index += 1
        new_local_sheet_index = insert_index
        source_sheet = sheet_map[template_name]
        _sheet_pat = r'xl/worksheets/sheet(\d+)\.xml'
        _next_sheet_num = _next_number(files, _sheet_pat)
        new_sheet = f"xl/worksheets/sheet{_next_sheet_num}.xml"
        sheet_root = _xml(files[source_sheet])
        new_rels = _xml(files[_rels_path(source_sheet)]) if _rels_path(source_sheet) in files else etree.Element(f"{{{NS['rel']}}}Relationships", nsmap={None: NS['rel']})

        # Clone each relationship with explicit semantics.
        source_rels = list(new_rels)
        for rel in source_rels:
            rel_type = rel.get("Type", "")
            target = rel.get("Target", "")
            if not target or rel.get("TargetMode") == "External":
                continue
            target_part = _resolve(source_sheet, target)
            if target_part not in files:
                raise ValueError(f"Relationship template rusak: {target_part} tidak ditemukan")
            if rel_type.endswith("/drawing"):
                _drawing_pat = r'xl/drawings/drawing(\d+)\.xml'
                new_drawing = f"xl/drawings/drawing{_next_number(files, _drawing_pat)}.xml"
                files[new_drawing] = files[target_part]
                old_drawing_rels = _rels_path(target_part)
                new_drawing_rels = _rels_path(new_drawing)
                if old_drawing_rels in files:
                    # Drawing rels may point to media. Media are immutable and safely shared.
                    draw_rels = _xml(files[old_drawing_rels])
                    for dr in draw_rels:
                        dt = dr.get("Target", "")
                        if dt and dr.get("TargetMode") != "External":
                            resolved = _resolve(target_part, dt)
                            if resolved not in files:
                                raise ValueError(f"Drawing relationship rusak: {resolved}")
                            dr.set("Target", _target(new_drawing, resolved))
                    files[new_drawing_rels] = _ser(draw_rels)
                rel.set("Target", _target(new_sheet, new_drawing))
                _ensure_override(content, new_drawing, "application/vnd.openxmlformats-officedocument.drawing+xml")
            elif rel_type.endswith("/printerSettings"):
                _new_printer_pat = r'xl/printerSettings/printerSettings(\d+)\.bin'
                new_printer = f"xl/printerSettings/printerSettings{_next_number(files, _new_printer_pat)}.bin"
                files[new_printer] = files[target_part]
                rel.set("Target", _target(new_sheet, new_printer))
            elif rel_type.endswith("/hyperlink"):
                # External hyperlinks are safe to retain; internal hyperlink targets remain workbook-relative.
                pass
            else:
                raise ValueError(f"Cloning dihentikan: relationship worksheet belum didukung ({rel_type})")

        # C2 is changed only when the workflow explicitly supplies its header.
        # Otherwise the current universal template value is retained.
        if title_override is not None:
            _set_inline_cell(sheet_root, title_cell, str(title_override))
        for cell_ref in clear_caption_cells or []:
            _clear_cell_contents(sheet_root, str(cell_ref))
        files[new_sheet] = _ser(sheet_root)
        new_rels_part = _rels_path(new_sheet)
        if len(new_rels): files[new_rels_part] = _ser(new_rels)

        # Add sheet record and workbook relationship.
        rid = _next_rid(workbook_rels)
        sheet_ids = [int(s.get("sheetId", "0")) for s in workbook.xpath(".//main:sheets/main:sheet", namespaces=NS)]
        sheet_id = max(sheet_ids, default=0) + 1
        sheets_el = workbook.find(f"{{{NS['main']}}}sheets")
        new_sheet_el = etree.Element(f"{{{NS['main']}}}sheet", name=new_name, sheetId=str(sheet_id), attrib={f"{{{NS['r']}}}id": rid})
        sheets_el.insert(insert_index, new_sheet_el)
        etree.SubElement(workbook_rels, f"{{{NS['rel']}}}Relationship", Id=rid, Type=REL_BASE + "worksheet", Target=_target("xl/workbook.xml", new_sheet))
        # Worksheet-scoped names are indexed by workbook sheet order. Inserting
        # a sheet in the middle shifts existing scopes at/after that position.
        defined = workbook.find(f"{{{NS['main']}}}definedNames")
        if defined is not None:
            for defined_name in list(defined):
                local_id = defined_name.get("localSheetId")
                if local_id is not None and int(local_id) >= insert_index:
                    defined_name.set("localSheetId", str(int(local_id) + 1))
            for defined_name in list(defined):
                if defined_name.get("localSheetId") == str(source_sheet_index):
                    clone_name = etree.fromstring(etree.tostring(defined_name))
                    clone_name.set("localSheetId", str(new_local_sheet_index))
                    if clone_name.text:
                        clone_name.text = re.sub(r"(?i)(?<![A-Za-z0-9_'])" + re.escape(template_name) + r"!", "'" + new_name.replace("'", "''") + "'!", clone_name.text)
                        clone_name.text = re.sub(r"(?i)'" + re.escape(template_name) + r"'!", "'" + new_name.replace("'", "''") + "'!", clone_name.text)
                    defined.append(clone_name)
        _ensure_override(content, new_sheet, "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml")
        created.append(new_name)
        existing.add(new_name)
        sheet_map[new_name] = new_sheet

    # Force formula recalculation after duplicating worksheets.
    calc = workbook.find(f"{{{NS['main']}}}calcPr")
    if calc is None:
        calc = etree.SubElement(workbook, f"{{{NS['main']}}}calcPr")
    calc.set("fullCalcOnLoad", "1")
    calc.set("forceFullCalc", "1")
    files["xl/workbook.xml"] = _ser(workbook)
    files["xl/_rels/workbook.xml.rels"] = _ser(workbook_rels)
    files["[Content_Types].xml"] = _ser(content)

    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as zout:
        for name, data in files.items(): zout.writestr(name, data)
    return created


def _ensure_override(content, part: str, content_type: str):
    if not content.xpath(f'.//ct:Override[@PartName="/{part}"]', namespaces=NS):
        etree.SubElement(content, f"{{{NS['ct']}}}Override", PartName="/" + part, ContentType=content_type)


def _set_inline_cell(sheet_root, coord: str, value: str):
    match = re.fullmatch(r"([A-Z]+)(\d+)", coord.upper())
    if not match: raise ValueError(f"Alamat cell tidak valid: {coord}")
    row_num = int(match.group(2))
    cells = sheet_root.xpath(f'.//main:c[@r="{coord.upper()}"]', namespaces=NS)
    if cells:
        cell = cells[0]
    else:
        sheet_data = sheet_root.find(f"{{{NS['main']}}}sheetData")
        row = sheet_data.find(f"{{{NS['main']}}}row[@r='{row_num}']")
        if row is None:
            row = etree.Element(f"{{{NS['main']}}}row", r=str(row_num))
            sheet_data.append(row)
            ordered = sorted(list(sheet_data), key=lambda e: int(e.get("r", "0")))
            for child in list(sheet_data): sheet_data.remove(child)
            for child in ordered: sheet_data.append(child)
        cell = etree.SubElement(row, f"{{{NS['main']}}}c", r=coord.upper())
    style = cell.get("s")
    for child in list(cell): cell.remove(child)
    cell.set("t", "inlineStr")
    if style is not None: cell.set("s", style)
    inline = etree.SubElement(cell, f"{{{NS['main']}}}is")
    text = etree.SubElement(inline, f"{{{NS['main']}}}t")
    text.text = value


def remove_worksheets(input_path: str | Path, output_path: str | Path, sheet_names: list[str]) -> list[str]:
    """Remove named internal worksheets from a workbook without reserializing Excel.

    Intended for finalization after all workflow sheets have been cloned from an
    internal template. Unrelated worksheet parts, media, styles, and workbook
    relationships are retained. The source workbook is never overwritten.
    """
    src, out = Path(input_path), Path(output_path)
    if src.resolve() == out.resolve():
        raise ValueError("Output tidak boleh menimpa workbook sumber")
    with zipfile.ZipFile(src, "r") as zin:
        files = {name: zin.read(name) for name in zin.namelist()}
    workbook = _xml(files["xl/workbook.xml"])
    workbook_rels = _xml(files["xl/_rels/workbook.xml.rels"])
    content = _xml(files["[Content_Types].xml"])
    rel_map = {rel.get("Id"): rel for rel in workbook_rels}
    sheets = workbook.xpath(".//main:sheets/main:sheet", namespaces=NS)
    requested = set(sheet_names)
    matches = [sheet for sheet in sheets if sheet.get("name") in requested]
    removed_names = [sheet.get("name") for sheet in matches]
    if not matches:
        if src.resolve() != out.resolve():
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(src.read_bytes())
        return []
    if len(matches) >= len(sheets):
        raise ValueError("Tidak dapat menghapus seluruh worksheet workbook")

    # Remove worksheet-local defined names and remap localSheetId indexes.
    removed_indexes = sorted(sheets.index(sheet) for sheet in matches)
    defined = workbook.find(f"{{{NS['main']}}}definedNames")
    if defined is not None:
        for name in list(defined):
            local_id = name.get("localSheetId")
            if local_id is not None and int(local_id) in removed_indexes:
                defined.remove(name)
            elif local_id is not None:
                old = int(local_id)
                shift = sum(1 for idx in removed_indexes if idx < old)
                name.set("localSheetId", str(old - shift))

    removed_parts: list[str] = []
    removed_related_parts: list[str] = []
    for sheet in matches:
        rid = sheet.get(f"{{{NS['r']}}}id")
        rel = rel_map.get(rid)
        if rel is None:
            raise ValueError(f"Worksheet relationship missing for {sheet.get('name')}")
        target = rel.get("Target", "")
        sheet_part = _resolve("xl/workbook.xml", target)
        removed_parts.append(sheet_part)
        rel_part = _rels_path(sheet_part)
        if rel_part in files:
            sheet_rels = _xml(files[rel_part])
            for sheet_rel in sheet_rels:
                rel_target = sheet_rel.get("Target", "")
                if not rel_target or sheet_rel.get("TargetMode") == "External":
                    continue
                related = _resolve(sheet_part, rel_target)
                # Delete worksheet-owned drawing/printer parts only if no other
                # worksheet relationship still points at the same package part.
                if sheet_rel.get("Type", "").endswith(("/drawing", "/printerSettings", "/vmlDrawing")):
                    removed_related_parts.append(related)
            del files[rel_part]
        del rel_map[rid]
        workbook_rels.remove(rel)
        workbook.find(f"{{{NS['main']}}}sheets").remove(sheet)

    # Remove the worksheet parts and their content-type declarations.
    for part in removed_parts:
        files.pop(part, None)
        content.xpath(f'.//ct:Override[@PartName="/{part}"]', namespaces=NS)
        for node in content.xpath(f'.//ct:Override[@PartName="/{part}"]', namespaces=NS):
            node.getparent().remove(node)

    remaining_targets = set()
    for name in list(files):
        if not name.endswith(".rels") or "/_rels/" not in name:
            continue
        try:
            relroot = _xml(files[name])
        except Exception:
            continue
        source_part = name.replace("/_rels/", "/")[:-5]
        for rel in relroot:
            target = rel.get("Target", "")
            if target and rel.get("TargetMode") != "External":
                remaining_targets.add(_resolve(source_part, target))
    for part in removed_related_parts:
        if part in remaining_targets:
            continue
        files.pop(part, None)
        files.pop(_rels_path(part), None)
        for node in content.xpath(f'.//ct:Override[@PartName="/{part}"]', namespaces=NS):
            node.getparent().remove(node)

    # Removing a workflow sheet also removes its drawing. Its image relationship
    # parts may now be orphaned even though the media files themselves are not
    # direct worksheet relationships. Garbage-collect only media no remaining
    # package relationship references; shared template/unrelated-workflow media
    # stays intact. This prevents repeated workflow regeneration from bloating
    # the workbook with unreachable image payloads.
    remaining_media_targets = set()
    for rel_name, rel_data in files.items():
        if not rel_name.endswith(".rels") or "/_rels/" not in rel_name:
            continue
        try:
            rel_root = _xml(rel_data)
        except Exception:
            continue
        rel_source = rel_name.replace("/_rels/", "/")[:-5]
        for rel in rel_root:
            target = rel.get("Target", "")
            if target and rel.get("TargetMode") != "External":
                remaining_media_targets.add(_resolve(rel_source, target))
    for part in list(files):
        if part.startswith("xl/media/") and part not in remaining_media_targets:
            files.pop(part, None)
            for node in content.xpath(f'.//ct:Override[@PartName="/{part}"]', namespaces=NS):
                node.getparent().remove(node)

    files["xl/workbook.xml"] = _ser(workbook)
    files["xl/_rels/workbook.xml.rels"] = _ser(workbook_rels)
    files["[Content_Types].xml"] = _ser(content)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as zout:
            for name, data in files.items():
                zout.writestr(name, data)
        tmp.replace(out)
    finally:
        tmp.unlink(missing_ok=True)
    return removed_names


def set_worksheet_state(workbook_path: str | Path, sheet_name: str, state: str) -> None:
    """Set worksheet visibility by patching workbook.xml without rewriting workbook parts."""
    if state not in {"visible", "hidden", "veryHidden"}:
        raise ValueError(f"Status worksheet tidak valid: {state}")
    path = Path(workbook_path)
    temp_path = path.with_name(path.name + ".state.tmp")
    try:
        with zipfile.ZipFile(path, "r") as src, zipfile.ZipFile(temp_path, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as dst:
            found = False
            for item in src.infolist():
                data = src.read(item.filename)
                if item.filename == "xl/workbook.xml":
                    root = _xml(data)
                    matches = root.xpath(".//main:sheets/main:sheet[@name=$name]", namespaces=NS, name=sheet_name)
                    if len(matches) != 1:
                        raise ValueError(f"Worksheet tidak ditemukan atau ambigu: {sheet_name}")
                    matches[0].set("state", state)
                    data = _ser(root)
                    found = True
                dst.writestr(item, data)
            if not found:
                raise ValueError("Part xl/workbook.xml tidak ditemukan")
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)
