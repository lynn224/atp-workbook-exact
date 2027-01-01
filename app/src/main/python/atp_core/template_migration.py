"""Conservative migration away from the obsolete IMPLEMENTASI CLUSTER sheet."""
from __future__ import annotations

import re
import shutil
import zipfile
from pathlib import Path
from lxml import etree

from .worksheet_cloner import remove_worksheets

NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
OLD = "IMPLEMENTASI CLUSTER"
_REF = re.compile(r"(?:'IMPLEMENTASI CLUSTER'|IMPLEMENTASI CLUSTER)!\$?([A-Z]{1,3})\$?(\d+)", re.I)


def _xml(data: bytes):
    return etree.fromstring(data)


def _redirect_formula(text: str, location: str) -> tuple[str, int]:
    if OLD.casefold() not in text.casefold():
        return text, 0
    refs = list(_REF.finditer(text))
    if not refs:
        raise ValueError(f"Referensi '{OLD}' pada {location} tidak dapat dipetakan dengan aman.")
    for match in refs:
        col, row = match.group(1).upper(), int(match.group(2))
        if col not in {"F", "G"} or row not in {2, 3, 4, 5}:
            raise ValueError(f"Referensi '{OLD}'!{col}{row} pada {location} bukan rentang identitas F2:G5; migrasi dihentikan.")
    updated, count = re.subn(r"(?:'IMPLEMENTASI CLUSTER'|IMPLEMENTASI CLUSTER)!", "'template'!", text, flags=re.I)
    return updated, count


def migrate_obsolete_identity_sheet(source: str | Path, output: str | Path) -> dict:
    """Redirect only old identity-cell formulas and remove the obsolete sheet.

    Any non-identity reference to the old worksheet fails closed rather than
    performing a global string replacement.
    """
    src, out = Path(source), Path(output)
    if src.resolve() == out.resolve():
        raise ValueError("Output migrasi tidak boleh menimpa workbook sumber")
    with zipfile.ZipFile(src, "r") as zin:
        files = {name: zin.read(name) for name in zin.namelist()}
    if "xl/workbook.xml" not in files or "xl/_rels/workbook.xml.rels" not in files:
        raise ValueError("Paket bukan workbook Excel OOXML yang valid")
    workbook = _xml(files["xl/workbook.xml"])
    sheets = workbook.xpath(".//m:sheets/m:sheet", namespaces={"m": NS_MAIN})
    old_sheets = [s for s in sheets if (s.get("name") or "").casefold() == OLD.casefold()]
    template_sheets = [s for s in sheets if (s.get("name") or "").casefold() == "template"]
    if old_sheets and not template_sheets:
        raise ValueError("Workbook memiliki IMPLEMENTASI CLUSTER tetapi tidak memiliki sheet 'template'; migrasi tidak aman.")
    if old_sheets:
        old_index = next(i for i, sheet in enumerate(sheets) if sheet is old_sheets[0])
        defined_names = workbook.xpath(".//m:definedNames/m:definedName", namespaces={"m": NS_MAIN})
        for defined_name in list(defined_names):
            if (defined_name.get("name") or "").casefold() == "_xlnm.print_area" and defined_name.get("localSheetId") == str(old_index):
                defined_name.getparent().remove(defined_name)
        files["xl/workbook.xml"] = etree.tostring(workbook, xml_declaration=True, encoding="UTF-8", standalone=True)

    redirected = 0
    touched_parts = []
    for part_name, data in list(files.items()):
        if not part_name.endswith(".xml"):
            continue
        try:
            root = _xml(data)
        except Exception:
            continue
        changed = False
        # Formula nodes in worksheet parts.
        for formula in root.xpath("//*[local-name()='f' or local-name()='definedName']"):
            if formula.text and OLD.casefold() in formula.text.casefold():
                formula.text, count = _redirect_formula(formula.text, f"{part_name}:{formula.getparent().get('r') or formula.get('name') or 'formula'}")
                redirected += count
                changed = True
        if changed:
            files[part_name] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
            touched_parts.append(part_name)

    # Reject any remaining formula/defined-name dependency; ordinary cell text
    # and the obsolete tab-name attribute are not formula dependencies.
    for part_name, data in files.items():
        if not part_name.endswith(".xml"):
            continue
        try: root = _xml(data)
        except Exception: continue
        for node in root.xpath("//*[local-name()='f' or local-name()='definedName']"):
            if node.text and OLD.casefold() in node.text.casefold():
                raise ValueError(f"Referensi formula '{OLD}' yang belum terpetakan ditemukan pada {part_name}.")

    if not template_sheets and any(OLD.casefold() in data.decode("utf-8", errors="ignore").casefold() for name, data in files.items() if name.endswith(".xml")):
        raise ValueError("Referensi IMPLEMENTASI CLUSTER ditemukan tetapi sheet 'template' tidak ada.")

    temp = out.with_name(out.stem + ".migrating.xlsx")
    temp.parent.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as zout:
            for name, data in files.items():
                zout.writestr(name, data)
        if old_sheets:
            removed = remove_worksheets(temp, out, [OLD])
        else:
            shutil.copyfile(temp, out)
            removed = []
    finally:
        temp.unlink(missing_ok=True)

    removed_external_links = _remove_orphaned_external_links(out)
    return {"legacy_sheet_removed": bool(removed), "redirected_formula_references": redirected,
            "updated_parts": touched_parts, "removed_sheets": removed,
            "removed_orphaned_external_links": removed_external_links}


def _remove_orphaned_external_links(path: Path) -> int:
    """Remove stale external-link package parts only when no formulas still use them."""
    with zipfile.ZipFile(path, "r") as zin:
        files = {name: zin.read(name) for name in zin.namelist()}
    workbook = _xml(files["xl/workbook.xml"])
    workbook_rels = _xml(files["xl/_rels/workbook.xml.rels"])
    has_external = bool(workbook.xpath("//*[local-name()='externalReferences']")) or any(
        node.get("Type", "").endswith("/externalLink") for node in workbook_rels)
    if not has_external:
        return 0

    external_formula = re.compile(r"\[\d+\]")
    for part_name, data in files.items():
        if not part_name.endswith(".xml") or part_name.startswith("xl/externalLinks/"):
            continue
        try:
            root = _xml(data)
        except Exception:
            continue
        for node in root.xpath("//*[local-name()='f' or local-name()='definedName']"):
            if node.text and external_formula.search(node.text):
                raise ValueError(f"External workbook formula masih digunakan pada {part_name}; tautan eksternal tidak dapat dibuang dengan aman.")

    # Reject any unrelated external relationship before deleting the orphaned link.
    for part_name, data in files.items():
        if not part_name.endswith(".rels"):
            continue
        root = _xml(data)
        for node in root:
            if node.get("TargetMode", "").casefold() == "external":
                if not part_name.startswith("xl/externalLinks/_rels/") or not node.get("Type", "").endswith("/externalLinkPath"):
                    raise ValueError(f"Relationship eksternal non-template ditemukan pada {part_name}; migrasi dihentikan.")

    for node in workbook.xpath("//*[local-name()='externalReferences']"):
        node.getparent().remove(node)
    for node in list(workbook_rels):
        if node.get("Type", "").endswith("/externalLink"):
            workbook_rels.remove(node)
    files["xl/workbook.xml"] = etree.tostring(workbook, xml_declaration=True, encoding="UTF-8", standalone=True)
    files["xl/_rels/workbook.xml.rels"] = etree.tostring(workbook_rels, xml_declaration=True, encoding="UTF-8", standalone=True)
    content_types = _xml(files["[Content_Types].xml"])
    for node in content_types.xpath("//*[local-name()='Override']"):
        if (node.get("PartName") or "").startswith("/xl/externalLinks/"):
            node.getparent().remove(node)
    files["[Content_Types].xml"] = etree.tostring(content_types, xml_declaration=True, encoding="UTF-8", standalone=True)
    removed_parts = [name for name in files if name.startswith("xl/externalLinks/")]
    for name in removed_parts:
        files.pop(name, None)
    temporary = path.with_name(path.stem + ".external-cleanup.xlsx")
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as zout:
            for name, data in files.items():
                zout.writestr(name, data)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return len(removed_parts)
