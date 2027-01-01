from __future__ import annotations
import os, re, zipfile
from pathlib import Path
from posixpath import dirname, normpath, relpath
from lxml import etree
from PIL import Image, ImageOps

def _safe_exif_transpose(img):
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

from openpyxl.utils import get_column_letter
from .slots import Slot

NS = {
 'main':'http://schemas.openxmlformats.org/spreadsheetml/2006/main',
 'r':'http://schemas.openxmlformats.org/officeDocument/2006/relationships',
 'rel':'http://schemas.openxmlformats.org/package/2006/relationships',
 'xdr':'http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing',
 'a':'http://schemas.openxmlformats.org/drawingml/2006/main',
 'ct':'http://schemas.openxmlformats.org/package/2006/content-types',
}
EMU_PER_POINT = 12700

def _xml(data: bytes): return etree.fromstring(data)
def _ser(root): return etree.tostring(root, xml_declaration=True, encoding='UTF-8', standalone=True)
def _rels_path(part: str) -> str:
    d, n = part.rsplit('/',1); return f"{d}/_rels/{n}.rels"
def _resolve(base_part: str, target: str) -> str:
    if target.startswith('/'): return target.lstrip('/')
    return normpath(dirname(base_part) + '/' + target)
def _rel_target(source_part: str, target_part: str) -> str:
    return relpath(target_part, dirname(source_part))
def _next_rid(root):
    nums=[]
    for e in root:
        m=re.fullmatch(r'rId(\d+)',e.get('Id',''))
        if m: nums.append(int(m.group(1)))
    return f"rId{max(nums,default=0)+1}"
def _find_sheet_part(z: zipfile.ZipFile, sheet_name: str) -> str:
    wb=_xml(z.read('xl/workbook.xml')); rels=_xml(z.read('xl/_rels/workbook.xml.rels'))
    mapping={e.get('Id'):e.get('Target') for e in rels}
    for sh in wb.xpath('.//main:sheets/main:sheet',namespaces=NS):
        if sh.get('name')==sheet_name:
            return _resolve('xl/workbook.xml',mapping[sh.get('{%s}id'%NS['r'])])
    raise KeyError(sheet_name)
def _sheet_drawing_part(z, sheet_part: str):
    relp=_rels_path(sheet_part)
    if relp in z.namelist():
        relroot=_xml(z.read(relp))
        for e in relroot:
            if e.get('Type','').endswith('/drawing'):
                return _resolve(sheet_part,e.get('Target')), relroot
        return None, relroot
    return None, etree.Element('{%s}Relationships'%NS['rel'],nsmap={None:NS['rel']})
def _image_bytes(path: str, max_pixel: int, quality: int):
    """Encode one photo while deterministically closing every Pillow image."""
    import io
    p = Path(path)
    with Image.open(p) as original:
        oriented = _safe_exif_transpose(original)
        try:
            converted = oriented.convert('RGB' if oriented.mode not in ('RGBA', 'LA') else 'RGBA')
            try:
                converted.thumbnail((max_pixel, max_pixel), Image.Resampling.LANCZOS)
                buffer = io.BytesIO()
                if converted.mode == 'RGBA':
                    converted.save(buffer, format='PNG', optimize=True)
                    return buffer.getvalue(), 'png', 'image/png'
                converted.save(buffer, format='JPEG', quality=quality, optimize=True)
                return buffer.getvalue(), 'jpeg', 'image/jpeg'
            finally:
                converted.close()
        finally:
            if oriented is not original:
                oriented.close()

def _precompressed_image_bytes(path: str):
    """Pass through browser-preprocessed JPEG/PNG bytes without re-encoding."""
    p = Path(path)
    with Image.open(p) as im:
        fmt = (im.format or "").upper()
        im.verify()
    if fmt == "JPEG": return p.read_bytes(), "jpeg", "image/jpeg"
    if fmt == "PNG": return p.read_bytes(), "png", "image/png"
    raise ValueError(f"File bertanda precompressed harus JPEG/PNG, ditemukan: {fmt or p.suffix}")


def inject_images(workbook_path: str, output_path: str, placements: list[tuple], *, margin_points: float=5.0, safety_inset_points: float=0.25, min_shape_size_points: float=1.0, max_pixel: int=1200, jpeg_quality: int=60, cell_updates: dict[str, dict[str, str]] | None = None, formula_updates: dict[str, dict[str, str]] | None = None, clear_caption_cells_by_sheet: dict[str, list[str]] | None = None, progress_callback=None) -> int:
    """Append image anchors into existing sheets while preserving unrelated ZIP parts.

    placements carry sheet, slot, image, caption, title, margin, and caption-format flag.
    Optional title/caption formatting and cell updates preserve the workbook's style records.
    """
    src=Path(workbook_path); out=Path(output_path); out.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(src,'r') as zin:
        files={n:zin.read(n) for n in zin.namelist()}
    # Keep mutable parts in memory; do not use a workbook re-serializer. Continue
    # the generated-media sequence across batch workflow passes to avoid replacing
    # photos embedded by an earlier workflow in the same output workbook.
    import re
    existing_media_numbers = [int(m.group(1)) for name in files
                              if (m := re.fullmatch(r"xl/media/image_atp_(\d+)\.(?:jpe?g|png)", name, re.I))]
    image_counter = max(existing_media_numbers, default=0) + 1
    # Resolve workbook sheet relationships once. The previous implementation
    # reparsed workbook.xml and workbook.xml.rels for every photo placement,
    # which made large batches needlessly quadratic in XML parsing overhead.
    sheet_parts = _sheet_parts_from_files(files)
    content=_xml(files['[Content_Types].xml'])
    styles_root = _xml(files['xl/styles.xml']) if 'xl/styles.xml' in files else None
    caption_style_cache = {}
    wrap_style_cache = {}
    sheet_roots = {}
    sheet_rels_cache = {}
    drawing_for_sheet = {}
    drawing_roots = {}
    drawing_rels_cache = {}
    drawing_next_rid = {}
    drawing_next_pic_id = {}
    # Existing Pole sheets can contain stale placeholder captions from the
    # supplied workbook. Clear every slot caption first; placements below then
    # repopulate only slots that receive a new photo.
    for sheet_name, cell_refs in (clear_caption_cells_by_sheet or {}).items():
        sheet_part = sheet_parts[sheet_name]
        sheet_roots[sheet_part] = _xml(files[sheet_part])
        for cell_ref in cell_refs:
            _set_inline_cell(sheet_roots[sheet_part], cell_ref, "")
    total_placements = len(placements)
    if progress_callback:
        progress_callback(0, total_placements, "Menyiapkan injeksi foto")
    for placement_index, placement in enumerate(placements, 1):
        sheet_name, slot, image_path, caption = placement[:4]
        title_text = placement[4] if len(placement) > 4 else None
        placement_margin = float(placement[5]) if len(placement) > 5 and placement[5] is not None else margin_points
        format_caption = bool(placement[6]) if len(placement) > 6 else True
        write_caption = bool(placement[7]) if len(placement) > 7 else format_caption
        is_precompressed = bool(placement[8]) if len(placement) > 8 else False
        try:
            sheet_part = sheet_parts[sheet_name]
        except KeyError:
            raise KeyError(sheet_name) from None
        if sheet_part not in sheet_roots:
            sheet_roots[sheet_part] = _xml(files[sheet_part])
        if sheet_part not in drawing_for_sheet:
            sheet_rels_part = _rels_path(sheet_part)
            sheet_rels_cache[sheet_part] = (_xml(files[sheet_rels_part]) if sheet_rels_part in files
                else etree.Element('{%s}Relationships' % NS['rel'], nsmap={None:NS['rel']}))
            drawing_part = None
            for rel in sheet_rels_cache[sheet_part]:
                if rel.get('Type','').endswith('/drawing'):
                    drawing_part = _resolve(sheet_part, rel.get('Target')); break
            if drawing_part is None:
                nums = [int(m.group(1)) for n in files
                        for m in [re.fullmatch(r'xl/drawings/drawing(\d+)\.xml', n)] if m]
                nums += [int(m.group(1)) for n in drawing_roots
                         for m in [re.fullmatch(r'xl/drawings/drawing(\d+)\.xml', n)] if m]
                drawing_part = f"xl/drawings/drawing{max(nums, default=0)+1}.xml"
                drawing_roots[drawing_part] = etree.Element('{%s}wsDr' % NS['xdr'], nsmap={'xdr':NS['xdr'],'a':NS['a']})
                rid = _next_rid(sheet_rels_cache[sheet_part])
                etree.SubElement(sheet_rels_cache[sheet_part], '{%s}Relationship' % NS['rel'],
                    Id=rid, Type='http://schemas.openxmlformats.org/officeDocument/2006/relationships/drawing',
                    Target=_rel_target(sheet_part, drawing_part))
                d = etree.SubElement(sheet_roots[sheet_part], '{%s}drawing' % NS['main'])
                d.set('{%s}id' % NS['r'], rid)
                if not content.xpath(f'.//ct:Override[@PartName="/{drawing_part}"]', namespaces=NS):
                    etree.SubElement(content, '{%s}Override' % NS['ct'], PartName='/' + drawing_part,
                                     ContentType='application/vnd.openxmlformats-officedocument.drawing+xml')
            elif drawing_part not in drawing_roots:
                drawing_roots[drawing_part] = _xml(files[drawing_part])
            draw_rels_part = _rels_path(drawing_part)
            if drawing_part not in drawing_rels_cache:
                drawing_rels_cache[drawing_part] = (_xml(files[draw_rels_part]) if draw_rels_part in files
                    else etree.Element('{%s}Relationships' % NS['rel'], nsmap={None:NS['rel']}))
            drawing_for_sheet[sheet_part] = drawing_part
            # Relationship IDs and non-visual picture IDs are monotonically
            # allocated per drawing. Compute their starting values once, not
            # by scanning the growing XML tree for every inserted image.
            drawing_next_rid[drawing_part] = _next_rid_number(drawing_rels_cache[drawing_part])
            existing_ids = [int(e.get('id')) for e in drawing_roots[drawing_part].xpath('.//xdr:cNvPr[@id]', namespaces=NS)
                            if (e.get('id') or '').isdigit()]
            drawing_next_pic_id[drawing_part] = max(existing_ids, default=0) + 1
        drawing_part = drawing_for_sheet[sheet_part]
        drawing_root = drawing_roots[drawing_part]
        draw_rels = drawing_rels_cache[drawing_part]
        img_data, ext, ctype = (_precompressed_image_bytes(image_path) if is_precompressed
                                else _image_bytes(image_path, max_pixel, jpeg_quality))
        img_name = f"image_atp_{image_counter:04d}.{ext}"; image_counter += 1
        img_part = f"xl/media/{img_name}"; files[img_part] = img_data
        if not content.xpath(f'.//ct:Default[@Extension="{ext}"]', namespaces=NS):
            etree.SubElement(content, '{%s}Default' % NS['ct'], Extension=ext, ContentType=ctype)
        _remove_overlapping_anchors(drawing_root, draw_rels, slot)
        rid = f"rId{drawing_next_rid[drawing_part]}"
        drawing_next_rid[drawing_part] += 1
        etree.SubElement(draw_rels, '{%s}Relationship' % NS['rel'], Id=rid,
            Type='http://schemas.openxmlformats.org/officeDocument/2006/relationships/image',
            Target=_rel_target(drawing_part, img_part))
        pic_id = drawing_next_pic_id[drawing_part]
        drawing_next_pic_id[drawing_part] += 1
        _append_picture_anchor(drawing_root, slot, rid, placement_margin,
                               safety_inset_points, min_shape_size_points, pic_id)
        sheet_root = sheet_roots[sheet_part]
        if format_caption and slot.caption_cell:
            _ensure_caption_area(sheet_root, slot, bool(caption), styles_root, caption_style_cache)
            if write_caption:
                _set_inline_cell(sheet_root, slot.caption_cell, caption or "")
        if title_text:
            _set_inline_cell(sheet_root, "C2", title_text)
            _ensure_cell_wrap(sheet_root, "C2", styles_root, wrap_style_cache)
        for cell_ref, cell_value in (cell_updates or {}).get(sheet_name, {}).items():
            _set_inline_cell(sheet_root, cell_ref, str(cell_value))
            _ensure_cell_wrap(sheet_root, cell_ref, styles_root, wrap_style_cache)
        if progress_callback:
            progress_callback(placement_index, total_placements, f"{Path(image_path).name} → {sheet_name}")

    # Serialize each mutable OOXML part once, after all placements are applied.
    for sheet_part, root in sheet_roots.items():
        files[sheet_part] = _ser(root)
        rels_part = _rels_path(sheet_part)
        if len(sheet_rels_cache[sheet_part]):
            files[rels_part] = _ser(sheet_rels_cache[sheet_part])
    for drawing_part, root in drawing_roots.items():
        files[drawing_part] = _ser(root)
        files[_rels_path(drawing_part)] = _ser(drawing_rels_cache[drawing_part])
    # Identity values/formulas may target sheets without image placements.
    # Apply both maps independently and preserve existing cell styles.
    for sheet_name, updates in (cell_updates or {}).items():
        sheet_part = sheet_parts[sheet_name]
        sheet_root = _xml(files[sheet_part])
        for cell_ref, cell_value in updates.items():
            _set_inline_cell(sheet_root, cell_ref, str(cell_value))
            _ensure_cell_wrap(sheet_root, cell_ref, styles_root, wrap_style_cache)
        files[sheet_part] = _ser(sheet_root)
    for sheet_name, updates in (formula_updates or {}).items():
        sheet_part = sheet_parts[sheet_name]
        sheet_root = _xml(files[sheet_part])
        for cell_ref, formula in updates.items():
            _set_formula_cell(sheet_root, cell_ref, formula)
            _ensure_cell_wrap(sheet_root, cell_ref, styles_root, wrap_style_cache)
        files[sheet_part] = _ser(sheet_root)
    if any(updates for updates in (formula_updates or {}).values()):
        # Formula cells are emitted without cached results. Ask spreadsheet apps
        # to recalculate the workbook on open rather than showing stale values.
        workbook_root = _xml(files['xl/workbook.xml'])
        calc_pr = workbook_root.find('{%s}calcPr' % NS['main'])
        if calc_pr is None:
            calc_pr = etree.Element('{%s}calcPr' % NS['main'])
            following_tags = {
                'oleSize', 'customWorkbookViews', 'pivotCaches', 'smartTagPr',
                'smartTagTypes', 'webPublishing', 'fileRecoveryPr',
                'webPublishObjects', 'extLst',
            }
            insert_at = next((index for index, child in enumerate(workbook_root)
                              if etree.QName(child).localname in following_tags), len(workbook_root))
            workbook_root.insert(insert_at, calc_pr)
        calc_pr.set('calcMode', 'auto')
        calc_pr.set('fullCalcOnLoad', '1')
        calc_pr.set('forceFullCalc', '1')
        files['xl/workbook.xml'] = _ser(workbook_root)
    if styles_root is not None:
        files['xl/styles.xml'] = _ser(styles_root)
    files['[Content_Types].xml']=_ser(content)
    tmp = out.with_name(out.name + ".tmp")
    try:
        with zipfile.ZipFile(tmp,'w',zipfile.ZIP_DEFLATED,compresslevel=1) as zout:
            for name,data in files.items(): zout.writestr(name,data)
        os.replace(tmp, out)
    finally:
        if tmp.exists():
            tmp.unlink()
    return len(placements)



def _cell_ref(col: int, row: int) -> str:
    return f"{get_column_letter(col)}{row}"


def _ref_bounds(ref: str):
    import re
    from openpyxl.utils.cell import column_index_from_string
    match = re.fullmatch(r"([A-Z]+)(\d+):([A-Z]+)(\d+)", ref.upper())
    if not match:
        return None
    return (int(match.group(2)), column_index_from_string(match.group(1)),
            int(match.group(4)), column_index_from_string(match.group(3)))


def _ensure_caption_area(sheet_root, slot: Slot, bold: bool, styles_root, style_cache: dict):
    """Ensure the caption row is merged across the slot and center/wrap formatted."""
    if not slot.caption_cell:
        return
    row = slot.max_row + 1
    start = _cell_ref(slot.min_col, row)
    end = _cell_ref(slot.max_col, row)
    target = f"{start}:{end}"
    merges = sheet_root.find(f"{{{NS['main']}}}mergeCells")
    if merges is None:
        merges = etree.Element(f"{{{NS['main']}}}mergeCells")
        sheet_data = sheet_root.find(f"{{{NS['main']}}}sheetData")
        insert_at = list(sheet_root).index(sheet_data) + 1 if sheet_data is not None else len(sheet_root)
        sheet_root.insert(insert_at, merges)
    merged_ok = False
    target_bounds = _ref_bounds(target)
    for merge in merges:
        bounds = _ref_bounds(merge.get("ref", ""))
        if not bounds:
            continue
        r1, c1, r2, c2 = bounds
        tr1, tc1, tr2, tc2 = target_bounds
        intersects = r1 <= tr2 and r2 >= tr1 and c1 <= tc2 and c2 >= tc1
        if intersects:
            if bounds == target_bounds:
                merged_ok = True
                break
            raise ValueError(f"Caption merge {merge.get('ref')} bertumpang tindih dengan area target {target}; proses dihentikan.")
    if not merged_ok:
        # Do not discard text that happens to occupy a cell in the merge area.
        for col in range(slot.min_col + 1, slot.max_col + 1):
            ref = _cell_ref(col, row)
            cells = sheet_root.xpath(f'.//main:c[@r="{ref}"]', namespaces=NS)
            if cells and any((node.text or "").strip() for node in cells[0].xpath('.//main:v|.//main:t', namespaces=NS)):
                raise ValueError(f"Caption cell {ref} berisi data; merge otomatis dibatalkan.")
        etree.SubElement(merges, f"{{{NS['main']}}}mergeCell", ref=target)
        merges.set("count", str(len(merges)))

    cells = sheet_root.xpath(f'.//main:c[@r="{start}"]', namespaces=NS)
    if not cells:
        _set_inline_cell(sheet_root, start, "")
        cells = sheet_root.xpath(f'.//main:c[@r="{start}"]', namespaces=NS)
    cell = cells[0]
    if styles_root is None:
        return
    style_id = int(cell.get("s", "0"))
    cache_key = (style_id, bold)
    if cache_key in style_cache:
        cell.set("s", str(style_cache[cache_key]))
        return
    cell_xfs = styles_root.find(f"{{{NS['main']}}}cellXfs")
    fonts = styles_root.find(f"{{{NS['main']}}}fonts")
    if cell_xfs is None or fonts is None or style_id >= len(cell_xfs):
        return
    base_xf = cell_xfs[style_id]
    font_id = int(base_xf.get("fontId", "0"))
    font = fonts[font_id] if font_id < len(fonts) else None
    has_bold = font is not None and font.find(f"{{{NS['main']}}}b") is not None
    alignment = base_xf.find(f"{{{NS['main']}}}alignment")
    aligned = (alignment is not None and alignment.get("horizontal") == "center"
               and alignment.get("vertical") == "center" and alignment.get("wrapText") in {"1", "true"})
    if aligned and (not bold or has_bold):
        style_cache[cache_key] = style_id
        return
    new_font_id = font_id
    if bold and not has_bold and font is not None:
        new_font = etree.fromstring(etree.tostring(font))
        etree.SubElement(new_font, f"{{{NS['main']}}}b")
        fonts.append(new_font)
        fonts.set("count", str(len(fonts)))
        new_font_id = len(fonts) - 1
    new_xf = etree.fromstring(etree.tostring(base_xf))
    new_xf.set("fontId", str(new_font_id))
    if bold and not has_bold:
        new_xf.set("applyFont", "1")
    old_alignment = new_xf.find(f"{{{NS['main']}}}alignment")
    if old_alignment is not None:
        new_xf.remove(old_alignment)
    etree.SubElement(new_xf, f"{{{NS['main']}}}alignment", horizontal="center", vertical="center", wrapText="1")
    new_xf.set("applyAlignment", "1")
    cell_xfs.append(new_xf)
    cell_xfs.set("count", str(len(cell_xfs)))
    new_style_id = len(cell_xfs) - 1
    cell.set("s", str(new_style_id))
    style_cache[cache_key] = new_style_id



def _ensure_cell_wrap(sheet_root, coord: str, styles_root, style_cache: dict) -> None:
    """Enable wrapText for an injected text cell without discarding its style."""
    if styles_root is None:
        return
    coord = str(coord).upper()
    cells = sheet_root.xpath(f'.//main:c[@r="{coord}"]', namespaces=NS)
    if not cells:
        return
    cell = cells[0]
    try:
        style_id = int(cell.get("s", "0"))
    except (TypeError, ValueError):
        style_id = 0
    if style_id in style_cache:
        cell.set("s", str(style_cache[style_id]))
        return
    cell_xfs = styles_root.find(f"{{{NS['main']}}}cellXfs")
    if cell_xfs is None or style_id >= len(cell_xfs):
        return
    base_xf = cell_xfs[style_id]
    alignment = base_xf.find(f"{{{NS['main']}}}alignment")
    if alignment is not None and alignment.get("wrapText") in {"1", "true"}:
        style_cache[style_id] = style_id
        return
    new_xf = etree.fromstring(etree.tostring(base_xf))
    new_alignment = new_xf.find(f"{{{NS['main']}}}alignment")
    if new_alignment is None:
        new_alignment = etree.SubElement(new_xf, f"{{{NS['main']}}}alignment")
    new_alignment.set("wrapText", "1")
    new_xf.set("applyAlignment", "1")
    cell_xfs.append(new_xf)
    cell_xfs.set("count", str(len(cell_xfs)))
    new_style_id = len(cell_xfs) - 1
    cell.set("s", str(new_style_id))
    style_cache[style_id] = new_style_id


def _sheet_parts_from_files(files):
    """Build a worksheet-name -> package-part map from workbook relationships."""
    wb = _xml(files['xl/workbook.xml'])
    rels = _xml(files['xl/_rels/workbook.xml.rels'])
    mapping = {e.get('Id'): e.get('Target') for e in rels}
    result = {}
    for sheet in wb.xpath('.//main:sheets/main:sheet', namespaces=NS):
        rid = sheet.get('{%s}id' % NS['r'])
        target = mapping.get(rid)
        if target:
            result[sheet.get('name')] = _resolve('xl/workbook.xml', target)
    return result


def _next_rid_number(root):
    """Return the next numeric rId suffix for a relationship collection."""
    maximum = 0
    for element in root:
        match = re.fullmatch(r'rId(\d+)', element.get('Id', ''))
        if match:
            maximum = max(maximum, int(match.group(1)))
    return maximum + 1


def _find_sheet_part_from_files_dict(files, sheet_name):
    wb=_xml(files['xl/workbook.xml']); rels=_xml(files['xl/_rels/workbook.xml.rels']); mapping={e.get('Id'):e.get('Target') for e in rels}
    for sh in wb.xpath('.//main:sheets/main:sheet',namespaces=NS):
        if sh.get('name')==sheet_name: return _resolve('xl/workbook.xml',mapping[sh.get('{%s}id'%NS['r'])])
    raise KeyError(sheet_name)


def _find_sheet_part_from_files(files, sheet_name):
    wb=_xml(files['xl/workbook.xml']); rels=_xml(files['xl/_rels/workbook.xml.rels']); mapping={e.get('Id'):e.get('Target') for e in rels}
    for sh in wb.xpath('.//main:sheets/main:sheet',namespaces=NS):
        if sh.get('name')==sheet_name: return _resolve('xl/workbook.xml',mapping[sh.get('{%s}id'%NS['r'])])
    raise KeyError(sheet_name)


def _remove_overlapping_anchors(drawing_root, draw_rels, slot):
    """Remove only drawing anchors intersecting the target photo slot.

    This mirrors VBA's slot-scoped overlap cleanup while preserving all drawings
    outside the target rectangle. Relationships are removed only when no remaining
    drawing element references them.
    """
    removed_refs = set()
    for anchor in list(drawing_root):
        fr = anchor.find('{%s}from' % NS['xdr'])
        to = anchor.find('{%s}to' % NS['xdr'])
        if fr is None or to is None:
            continue
        def val(parent, tag):
            node = parent.find('{%s}%s' % (NS['xdr'], tag))
            try:
                return int(node.text or '0') if node is not None else 0
            except (TypeError, ValueError):
                return 0
        c1, r1 = val(fr, 'col'), val(fr, 'row')
        c2, r2 = val(to, 'col'), val(to, 'row')
        overlaps = c1 < slot.max_col and c2 > slot.min_col - 1 and r1 < slot.max_row and r2 > slot.min_row - 1
        if overlaps:
            # Only photo anchors are replaced automatically. A textbox, shape,
            # chart, or graphic frame intersecting the slot is ambiguous: stop
            # rather than deleting a logo/label or another workbook object.
            if anchor.find('.//{%s}pic' % NS['xdr']) is None:
                raise ValueError(f"Drawing non-photo intersecting slot {slot.range}; replacement dihentikan agar elemen template tidak terhapus.")
            for node in anchor.iter():
                for attr in ('{%s}embed' % NS['r'], '{%s}link' % NS['r'], '{%s}id' % NS['r']):
                    value = node.get(attr)
                    if value:
                        removed_refs.add(value)
            drawing_root.remove(anchor)
    if removed_refs:
        remaining = set()
        for node in drawing_root.iter():
            for attr in ('{%s}embed' % NS['r'], '{%s}link' % NS['r'], '{%s}id' % NS['r']):
                value = node.get(attr)
                if value:
                    remaining.add(value)
        for rel in list(draw_rels):
            if rel.get('Id') in removed_refs and rel.get('Id') not in remaining:
                draw_rels.remove(rel)


def _assert_slot_not_occupied(drawing_root, slot):
    """Fail closed rather than silently stacking over an existing drawing."""
    for anchor in drawing_root:
        fr=anchor.find('{%s}from'%NS['xdr']); to=anchor.find('{%s}to'%NS['xdr'])
        if fr is None or to is None: continue
        def val(parent,tag):
            el=parent.find('{%s}%s'%(NS['xdr'],tag))
            try: return int(el.text or '0') if el is not None else 0
            except ValueError: return 0
        c1,r1=val(fr,'col'),val(fr,'row')
        c2,r2=val(to,'col'),val(to,'row')
        if c1 < slot.max_col and c2 > slot.min_col-1 and r1 < slot.max_row and r2 > slot.min_row-1:
            raise ValueError(f"Slot {slot.range} sudah memiliki drawing; penggantian otomatis belum diaktifkan untuk mencegah penghapusan elemen yang salah.")


def _append_picture_anchor(root,slot,rid,margin_points,safety_inset_points,min_shape_size_points,pic_id):
    margin=max(0.0,float(margin_points))
    inset=0.0
    if slot.width_points and slot.height_points and (slot.width_points <= 2*margin or slot.height_points <= 2*margin):
        margin=0.0; inset=max(0.0,float(safety_inset_points))
    if slot.width_points and slot.height_points:
        if min(slot.width_points-2*(margin+inset),slot.height_points-2*(margin+inset)) < float(min_shape_size_points):
            raise ValueError(f'Slot {slot.range} terlalu kecil setelah margin/inset untuk ukuran shape minimum')
    m=int((margin+inset)*EMU_PER_POINT)
    anchor=etree.SubElement(root,'{%s}twoCellAnchor'%NS['xdr'],editAs='oneCell')
    fr=etree.SubElement(anchor,'{%s}from'%NS['xdr'])
    for tag,val in [('col',slot.min_col-1),('colOff',m),('row',slot.min_row-1),('rowOff',m)]: etree.SubElement(fr,'{%s}%s'%(NS['xdr'],tag)).text=str(val)
    to=etree.SubElement(anchor,'{%s}to'%NS['xdr'])
    for tag,val in [('col',slot.max_col),('colOff',-m),('row',slot.max_row),('rowOff',-m)]: etree.SubElement(to,'{%s}%s'%(NS['xdr'],tag)).text=str(val)
    pic=etree.SubElement(anchor,'{%s}pic'%NS['xdr'])
    nv=etree.SubElement(pic,'{%s}nvPicPr'%NS['xdr']); etree.SubElement(nv,'{%s}cNvPr'%NS['xdr'],id=str(pic_id),name=f"ATP Photo {pic_id}"); etree.SubElement(nv,'{%s}cNvPicPr'%NS['xdr'])
    bf=etree.SubElement(pic,'{%s}blipFill'%NS['xdr']); etree.SubElement(bf,'{%s}blip'%NS['a']).set('{%s}embed'%NS['r'],rid)
    stretch=etree.SubElement(bf,'{%s}stretch'%NS['a']); etree.SubElement(stretch,'{%s}fillRect'%NS['a'])
    sp=etree.SubElement(pic,'{%s}spPr'%NS['xdr']); xf=etree.SubElement(sp,'{%s}xfrm'%NS['a']); etree.SubElement(xf,'{%s}off'%NS['a'],x='0',y='0'); etree.SubElement(xf,'{%s}ext'%NS['a'],cx='0',cy='0')
    geom=etree.SubElement(sp,'{%s}prstGeom'%NS['a'],prst='rect'); etree.SubElement(geom,'{%s}avLst'%NS['a'])
    etree.SubElement(anchor,'{%s}clientData'%NS['xdr'])

def _set_formula_cell(sheet_root, coord, formula):
    """Write an Excel formula cell while retaining its existing style."""
    match = re.fullmatch(r'([A-Z]+)(\d+)', str(coord).upper())
    if not match:
        raise ValueError(f"Alamat cell formula tidak valid: {coord}")
    col, row = match.group(1), int(match.group(2))
    found = sheet_root.xpath(f'.//main:c[@r="{coord}"]', namespaces=NS)
    if found:
        cell = found[0]
    else:
        sheet_data = sheet_root.find('{%s}sheetData' % NS['main'])
        if sheet_data is None:
            raise ValueError("Worksheet tidak memiliki sheetData")
        row_el = sheet_data.find(f'{{{NS["main"]}}}row[@r="{row}"]')
        if row_el is None:
            row_el = etree.Element('{%s}row' % NS['main'], r=str(row))
            sheet_data.append(row_el)
            rows = sorted(list(sheet_data), key=lambda item: int(item.get('r', '0')))
            for item in list(sheet_data):
                sheet_data.remove(item)
            for item in rows:
                sheet_data.append(item)
        cell = etree.SubElement(row_el, '{%s}c' % NS['main'], r=str(coord).upper())
    style = cell.get('s')
    for child in list(cell):
        cell.remove(child)
    cell.attrib.pop('t', None)
    if style is not None:
        cell.set('s', style)
    formula_text = str(formula).strip()
    if formula_text.startswith('='):
        formula_text = formula_text[1:]
    if not formula_text:
        raise ValueError(f"Formula kosong untuk {coord}")
    etree.SubElement(cell, '{%s}f' % NS['main']).text = formula_text


def _set_inline_cell(sheet_root,coord,text):
    m=re.fullmatch(r'([A-Z]+)(\d+)',coord)
    if not m:return
    col,row=m.group(1),int(m.group(2)); cell=sheet_root.xpath(f'.//main:c[@r="{coord}"]',namespaces=NS)
    if cell: c=cell[0]
    else:
        sd=sheet_root.find('{%s}sheetData'%NS['main'])
        row_el=sd.find(f'{{{NS["main"]}}}row[@r="{row}"]')
        if row_el is None:
            row_el=etree.Element('{%s}row'%NS['main'],r=str(row))
            sd.append(row_el)
            rows=sorted(list(sd),key=lambda e:int(e.get('r','0')))
            for e in list(sd): sd.remove(e)
            for e in rows: sd.append(e)
        c=etree.SubElement(row_el,'{%s}c'%NS['main'],r=coord)
    style=c.get('s');
    for child in list(c): c.remove(child)
    c.set('t','inlineStr')
    if style is not None:c.set('s',style)
    isel=etree.SubElement(c,'{%s}is'%NS['main']); t=etree.SubElement(isel,'{%s}t'%NS['main']); t.text=text
