from __future__ import annotations
import zipfile
from pathlib import Path
from posixpath import normpath
from lxml import etree
from PIL import Image
import io
from .models import Finding

NS = {
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
    "ct": "http://schemas.openxmlformats.org/package/2006/content-types",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "xdr": "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing",
}


def _rels_part_for(part: str) -> str:
    folder, name = part.rsplit("/", 1)
    return f"{folder}/_rels/{name}.rels"


def _resolve(source_part: str, target: str) -> str:
    if target.startswith("/"):
        return normpath(target.lstrip("/"))
    from posixpath import dirname
    return normpath(dirname(source_part) + "/" + target)


def validate_ooxml(path: str | Path) -> list[Finding]:
    findings: list[Finding] = []
    p = Path(path)
    try:
        with zipfile.ZipFile(p) as z:
            bad = z.testzip()
            if bad:
                findings.append(Finding(code="ZIP_CRC_FAILURE", message=f"CRC ZIP gagal pada {bad}", severity="error"))
            names = set(z.namelist())
            xml_roots = {}
            for name in names:
                if name.endswith((".xml", ".rels")):
                    try:
                        xml_roots[name] = etree.fromstring(z.read(name))
                    except Exception as exc:
                        findings.append(Finding(code="XML_PARSE_FAILURE", message=f"XML tidak valid: {name}: {exc}", severity="error"))

            # Validate all internal relationship targets and relationship IDs used by XML.
            for rel_part, root in ((n, r) for n, r in xml_roots.items() if n.endswith(".rels")):
                rel_ids = [e.get("Id") for e in root]
                if len(rel_ids) != len(set(rel_ids)):
                    findings.append(Finding(code="DUPLICATE_RELATIONSHIP_ID", message=f"Relationship Id duplikat pada {rel_part}", severity="error"))
                for rel in root:
                    target = rel.get("Target", "")
                    if rel.get("TargetMode") == "External" or not target:
                        continue
                    if rel_part == "_rels/.rels":
                        resolved = normpath(target.lstrip("/"))
                    else:
                        source_part = rel_part.replace("/_rels/", "/")[:-5]
                        resolved = _resolve(source_part, target)
                    if resolved not in names:
                        findings.append(Finding(code="BROKEN_RELATIONSHIP", message=f"Relationship target tidak ditemukan: {rel_part} -> {target}", severity="error"))
                if rel_part != "_rels/.rels":
                    source_part = rel_part.replace("/_rels/", "/")[:-5]
                    source_root = xml_roots.get(source_part)
                    if source_root is not None:
                        used_ids = {value for element in source_root.iter() for attr, value in element.attrib.items() if attr.startswith("{" + NS["r"] + "}")}
                        missing_ids = used_ids - set(rel_ids)
                        if missing_ids:
                            findings.append(Finding(code="MISSING_RELATIONSHIP_ID", message=f"Relationship Id tidak ditemukan pada {source_part}: {', '.join(sorted(missing_ids))}", severity="error"))

            # Every package part must be covered by a content type declaration.
            content_root = xml_roots.get("[Content_Types].xml")
            if content_root is not None:
                defaults = {e.get("Extension", "").lower() for e in content_root.xpath(".//ct:Default", namespaces=NS)}
                overrides = {e.get("PartName", "").lstrip("/") for e in content_root.xpath(".//ct:Override", namespaces=NS)}
                for part in names - {"[Content_Types].xml"}:
                    extension = part.rsplit(".", 1)[-1].lower() if "." in part else ""
                    if part not in overrides and extension not in defaults:
                        findings.append(Finding(code="MISSING_CONTENT_TYPE", message=f"Content type tidak dideklarasikan untuk {part}", severity="error"))

            # Drawing shape IDs must be unique within each drawing part. Also
            # validate the semantic relationship behind every picture's r:embed;
            # a syntactically valid relationship can still point to a non-image part.
            drawing_ns = {
                "xdr": "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing",
                "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
                "r": NS["r"],
            }
            for name, root in xml_roots.items():
                if name.startswith("xl/drawings/") and name.endswith(".xml"):
                    ids = [e.get("id") for e in root.xpath(".//xdr:cNvPr[@id]", namespaces=NS)]
                    if len(ids) != len(set(ids)):
                        findings.append(Finding(code="DUPLICATE_SHAPE_ID", message=f"Shape id duplikat pada {name}", severity="error"))
                    rels_part = _rels_part_for(name)
                    rel_root = xml_roots.get(rels_part)
                    rel_map = {e.get("Id"): e for e in rel_root} if rel_root is not None else {}
                    for picture in root.xpath(".//xdr:pic", namespaces=drawing_ns):
                        embeds = picture.xpath(".//a:blip/@r:embed", namespaces=drawing_ns)
                        if not embeds:
                            findings.append(Finding(code="DRAWING_PICTURE_WITHOUT_BLIP", message=f"Picture tidak memiliki a:blip/r:embed pada {name}", severity="error"))
                            continue
                        for rid in embeds:
                            rel = rel_map.get(rid)
                            if rel is None:
                                findings.append(Finding(code="DRAWING_IMAGE_RELATIONSHIP_MISSING", message=f"Picture pada {name} merujuk relationship {rid} yang tidak tersedia", severity="error"))
                                continue
                            if not rel.get("Type", "").endswith("/image"):
                                findings.append(Finding(code="DRAWING_IMAGE_RELATIONSHIP_TYPE_INVALID", message=f"Relationship {rid} pada {rels_part} bukan relationship image", severity="error"))
                                continue
                            target = rel.get("Target", "")
                            resolved = _resolve(name, target) if target else ""
                            if not resolved.startswith("xl/media/") or resolved not in names:
                                findings.append(Finding(code="DRAWING_IMAGE_TARGET_INVALID", message=f"Picture pada {name} tidak menunjuk media image yang valid: {target}", severity="error"))

            # Verify media payloads are decodable, not merely present in the ZIP.
            for name in names:
                if name.startswith("xl/media/") and name.lower().endswith((".jpg", ".jpeg", ".png", ".bmp", ".gif", ".tif", ".tiff")):
                    try:
                        with Image.open(io.BytesIO(z.read(name))) as image:
                            image.verify()
                    except Exception as exc:
                        findings.append(Finding(code="INVALID_MEDIA_PART", message=f"Media tidak dapat dibaca: {name}: {exc}", severity="error"))
    except Exception as exc:
        findings.append(Finding(code="OOXML_OPEN_FAILURE", message=f"Workbook tidak dapat dibaca sebagai paket OOXML: {exc}", severity="error"))
    return findings
