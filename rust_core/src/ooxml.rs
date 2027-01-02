use crate::{classify, read_photo_bytes, PhotoEntry};
use exif::{In, Reader as ExifReader, Tag};
use image::codecs::jpeg::JpegEncoder;
use image::imageops::FilterType;
use image::DynamicImage;
use quick_xml::events::Event;
use quick_xml::reader::Reader;
use serde::Serialize;
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, HashMap};
use std::fs::File;
use std::io::{Cursor, Read, Write};
use zip::write::SimpleFileOptions;
use zip::{CompressionMethod, ZipArchive, ZipWriter};

const EMU_PER_POINT: i64 = 12700;
const DEFAULT_MARGIN_PT: i64 = 5;
const MAX_PIXEL: u32 = 1200;
const JPEG_QUALITY: u8 = 60;

#[derive(Debug, Serialize)]
pub struct XlsxInspectResult {
    pub ok: bool,
    pub sheets: Vec<String>,
    pub media_count: usize,
    pub error: Option<String>,
}

#[derive(Debug, Serialize)]
pub struct GenerateResult {
    pub ok: bool,
    pub output_path: String,
    pub size_bytes: u64,
    pub sha256: String,
    pub sheets_created: usize,
    pub photos_injected: usize,
    pub identity_filled: Vec<String>,
    pub warnings: Vec<String>,
    pub error: Option<String>,
}

pub fn inspect_xlsx(path: &str) -> XlsxInspectResult {
    let file = match File::open(path) {
        Ok(f) => f,
        Err(e) => return XlsxInspectResult { ok: false, sheets: vec![], media_count: 0, error: Some(format!("Gagal membuka XLSX: {}", e)) },
    };
    let mut archive = match ZipArchive::new(file) {
        Ok(a) => a,
        Err(e) => return XlsxInspectResult { ok: false, sheets: vec![], media_count: 0, error: Some(format!("XLSX tidak valid: {}", e)) },
    };
    let mut media_count = 0usize;
    for i in 0..archive.len() {
        if let Ok(entry) = archive.by_index(i) {
            if entry.name().starts_with("xl/media/") && entry.is_file() {
                media_count += 1;
            }
        }
    }
    let mut sheets = Vec::new();
    if let Ok(mut wb_entry) = archive.by_name("xl/workbook.xml") {
        let mut xml = String::new();
        if wb_entry.read_to_string(&mut xml).is_ok() {
            let mut reader = Reader::from_str(&xml);
            let mut buf = Vec::new();
            loop {
                match reader.read_event_into(&mut buf) {
                    Ok(Event::Empty(ref e)) | Ok(Event::Start(ref e)) => {
                        if e.local_name().as_ref() == b"sheet" {
                            for attr in e.attributes().flatten() {
                                if attr.key.as_ref() == b"name" {
                                    if let Ok(val) = attr.unescape_value() {
                                        sheets.push(val.to_string());
                                    }
                                }
                            }
                        }
                    }
                    Ok(Event::Eof) | Err(_) => break,
                    _ => {}
                }
                buf.clear();
            }
        }
    }
    XlsxInspectResult { ok: true, sheets, media_count, error: None }
}

fn apply_exif_orientation(img: DynamicImage, raw: &[u8]) -> DynamicImage {
    let mut cursor = Cursor::new(raw);
    let orientation = ExifReader::new()
        .read_from_container(&mut cursor)
        .ok()
        .and_then(|exif| exif.get_field(Tag::Orientation, In::PRIMARY).and_then(|f| f.value.get_uint(0)));
    match orientation {
        Some(2) => img.fliph(),
        Some(3) => img.rotate180(),
        Some(4) => img.flipv(),
        Some(5) => img.fliph().rotate90(),
        Some(6) => img.rotate90(),
        Some(7) => img.fliph().rotate270(),
        Some(8) => img.rotate270(),
        _ => img,
    }
}

fn compress_photo_for_xlsx(raw: &[u8]) -> Option<Vec<u8>> {
    let img = image::load_from_memory(raw).ok()?;
    let oriented = apply_exif_orientation(img, raw);
    let resized = if oriented.width() > MAX_PIXEL || oriented.height() > MAX_PIXEL {
        oriented.resize(MAX_PIXEL, MAX_PIXEL, FilterType::Triangle)
    } else {
        oriented
    };
    let rgb = resized.to_rgb8();
    let mut out = Vec::new();
    let mut enc = JpegEncoder::new_with_quality(&mut out, JPEG_QUALITY);
    enc.encode_image(&DynamicImage::ImageRgb8(rgb)).ok()?;
    Some(out)
}

fn normalize_label(raw: &str) -> String {
    raw.chars()
        .map(|c| if c == ':' || c == '：' { ' ' } else { c })
        .collect::<String>()
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
        .to_lowercase()
}

fn match_identity_key(label: &str) -> Option<&'static str> {
    match label {
        "site id" | "id site" | "site identifier" => Some("site_id"),
        "region" | "wilayah" => Some("region"),
        "olt name" | "nama olt" | "olt" => Some("olt_name"),
        "cluster name" | "nama cluster" => Some("cluster_name"),
        "cluster id" | "id cluster" | "id" => Some("cluster_id"),
        _ => None,
    }
}

fn col_letters_to_index(letters: &str) -> usize {
    letters.bytes().fold(0usize, |acc, b| {
        if b.is_ascii_alphabetic() { acc * 26 + ((b.to_ascii_uppercase() - b'A') as usize + 1) } else { acc }
    })
}

fn index_to_col_letters(mut idx: usize) -> String {
    let mut chars = Vec::new();
    while idx > 0 {
        let rem = (idx - 1) % 26;
        chars.push((b'A' + rem as u8) as char);
        idx = (idx - 1) / 26;
    }
    chars.into_iter().rev().collect()
}

fn next_col_coord(coord: &str) -> Option<(String, String)> {
    let split = coord.find(|c: char| c.is_ascii_digit())?;
    let col = &coord[..split];
    let row = &coord[split..];
    Some((format!("{}{}", index_to_col_letters(col_letters_to_index(col) + 1), row), row.to_string()))
}

fn xml_escape(s: &str) -> String {
    s.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;").replace('"', "&quot;").replace('\'', "&apos;")
}

fn parse_shared_strings(xml: &str) -> Vec<String> {
    let mut out = Vec::new();
    let mut reader = Reader::from_str(xml);
    let mut buf = Vec::new();
    let (mut in_si, mut in_t) = (false, false);
    let mut cur = String::new();
    loop {
        match reader.read_event_into(&mut buf) {
            Ok(Event::Start(ref e)) => {
                let n = e.local_name();
                if n.as_ref() == b"si" { in_si = true; cur.clear(); }
                else if in_si && n.as_ref() == b"t" { in_t = true; }
            }
            Ok(Event::Text(e)) => {
                if in_si && in_t { if let Ok(t) = e.unescape() { cur.push_str(&t); } }
            }
            Ok(Event::End(ref e)) => {
                let n = e.local_name();
                if n.as_ref() == b"t" { in_t = false; }
                else if n.as_ref() == b"si" { in_si = false; out.push(cur.clone()); }
            }
            Ok(Event::Eof) | Err(_) => break,
            _ => {}
        }
        buf.clear();
    }
    out
}

fn find_sheet_target_path(archive: &mut ZipArchive<File>, target_sheet_name: &str) -> Option<String> {
    let mut rid_opt = None;
    if let Ok(mut wb) = archive.by_name("xl/workbook.xml") {
        let mut xml = String::new();
        if wb.read_to_string(&mut xml).is_ok() {
            let mut reader = Reader::from_str(&xml);
            let mut buf = Vec::new();
            loop {
                match reader.read_event_into(&mut buf) {
                    Ok(Event::Empty(ref e)) | Ok(Event::Start(ref e)) => {
                        if e.local_name().as_ref() == b"sheet" {
                            let (mut sname, mut srid) = (String::new(), String::new());
                            for attr in e.attributes().flatten() {
                                let k = attr.key.as_ref();
                                if k == b"name" { if let Ok(v) = attr.unescape_value() { sname = v.to_string(); } }
                                else if k == b"r:id" || k.ends_with(b":id") { if let Ok(v) = attr.unescape_value() { srid = v.to_string(); } }
                            }
                            if sname.eq_ignore_ascii_case(target_sheet_name) && !srid.is_empty() {
                                rid_opt = Some(srid);
                                break;
                            }
                        }
                    }
                    Ok(Event::Eof) | Err(_) => break,
                    _ => {}
                }
                buf.clear();
            }
        }
    }
    let rid = rid_opt?;
    if let Ok(mut rels) = archive.by_name("xl/_rels/workbook.xml.rels") {
        let mut xml = String::new();
        if rels.read_to_string(&mut xml).is_ok() {
            let mut reader = Reader::from_str(&xml);
            let mut buf = Vec::new();
            loop {
                match reader.read_event_into(&mut buf) {
                    Ok(Event::Empty(ref e)) | Ok(Event::Start(ref e)) => {
                        if e.local_name().as_ref() == b"Relationship" {
                            let (mut id, mut target) = (String::new(), String::new());
                            for attr in e.attributes().flatten() {
                                match attr.key.as_ref() {
                                    b"Id" => { if let Ok(v) = attr.unescape_value() { id = v.to_string(); } }
                                    b"Target" => { if let Ok(v) = attr.unescape_value() { target = v.to_string(); } }
                                    _ => {}
                                }
                            }
                            if id == rid && !target.is_empty() {
                                let clean = target.trim_start_matches('/');
                                return Some(if clean.starts_with("xl/") { clean.to_string() } else { format!("xl/{}", clean) });
                            }
                        }
                    }
                    Ok(Event::Eof) | Err(_) => break,
                    _ => {}
                }
                buf.clear();
            }
        }
    }
    None
}

fn find_identity_targets(sheet_xml: &str, shared_strings: &[String]) -> HashMap<String, (String, String)> {
    let mut reader = Reader::from_str(sheet_xml);
    let mut buf = Vec::new();
    let (mut cur_coord, mut cur_type, mut cur_val) = (String::new(), String::new(), String::new());
    let (mut in_v, mut in_t) = (false, false);
    let mut resolved = HashMap::new();
    loop {
        match reader.read_event_into(&mut buf) {
            Ok(Event::Start(ref e)) => {
                let n = e.local_name();
                if n.as_ref() == b"c" {
                    cur_coord.clear(); cur_type.clear(); cur_val.clear();
                    for attr in e.attributes().flatten() {
                        match attr.key.as_ref() {
                            b"r" => { if let Ok(v) = attr.unescape_value() { cur_coord = v.to_string(); } }
                            b"t" => { if let Ok(v) = attr.unescape_value() { cur_type = v.to_string(); } }
                            _ => {}
                        }
                    }
                } else if n.as_ref() == b"v" { in_v = true; }
                else if n.as_ref() == b"t" { in_t = true; }
            }
            Ok(Event::Text(e)) => {
                if in_v || in_t { if let Ok(t) = e.unescape() { cur_val.push_str(&t); } }
            }
            Ok(Event::End(ref e)) => {
                let n = e.local_name();
                if n.as_ref() == b"v" { in_v = false; }
                else if n.as_ref() == b"t" { in_t = false; }
                else if n.as_ref() == b"c" {
                    let text = if cur_type == "s" {
                        cur_val.trim().parse::<usize>().ok().and_then(|i| shared_strings.get(i)).cloned().unwrap_or_default()
                    } else { cur_val.clone() };
                    if let Some(key) = match_identity_key(&normalize_label(&text)) {
                        if !resolved.contains_key(key) {
                            if let Some(pair) = next_col_coord(&cur_coord) {
                                resolved.insert(key.to_string(), pair);
                            }
                        }
                    }
                }
            }
            Ok(Event::Eof) | Err(_) => break,
            _ => {}
        }
        buf.clear();
    }
    resolved
}

fn replace_or_insert_cell(sheet_xml: &mut String, coord: &str, row_num: &str, value: &str) {
    let escaped = xml_escape(value);
    let needle = format!("<c r=\"{}\"", coord);
    if let Some(start) = sheet_xml.find(&needle) {
        if let Some(rel_gt) = sheet_xml[start..].find('>') {
            let tag_end = start + rel_gt;
            let open_tag = &sheet_xml[start..=tag_end];
            let style_attr = open_tag
                .find(" s=\"")
                .and_then(|s_pos| {
                    let rest = &open_tag[s_pos + 4..];
                    rest.find('"').map(|q| format!(" s=\"{}\"", &rest[..q]))
                })
                .unwrap_or_default();
            let replacement = format!("<c r=\"{}\"{} t=\"inlineStr\"><is><t>{}</t></is></c>", coord, style_attr, escaped);
            if open_tag.ends_with("/>") {
                sheet_xml.replace_range(start..=tag_end, &replacement);
                return;
            } else if let Some(rel_close) = sheet_xml[tag_end..].find("</c>") {
                sheet_xml.replace_range(start..(tag_end + rel_close + 4), &replacement);
                return;
            }
        }
    }
    let row_needle = format!("<row r=\"{}\"", row_num);
    if let Some(r_start) = sheet_xml.find(&row_needle) {
        if let Some(rel_end) = sheet_xml[r_start..].find("</row>") {
            let cell_xml = format!("<c r=\"{}\" t=\"inlineStr\"><is><t>{}</t></is></c>", coord, escaped);
            sheet_xml.insert_str(r_start + rel_end, &cell_xml);
        }
    }
}

fn strip_existing_drawing_tags(sheet_xml: &str) -> String {
    let mut out = sheet_xml.to_string();
    while let Some(pos) = out.find("<drawing ") {
        if let Some(end_rel) = out[pos..].find("/>") {
            out.replace_range(pos..(pos + end_rel + 2), "");
        } else {
            break;
        }
    }
    out
}

fn hide_template_sheet_clean(wb_xml: &str) -> String {
    if let Some(s_pos) = wb_xml.find("<sheet ") {
        let mut out = String::new();
        let mut rest = wb_xml;
        while let Some(p) = rest.find("<sheet ") {
            out.push_str(&rest[..p]);
            let after = &rest[p..];
            if let Some(end_rel) = after.find("/>") {
                let tag = &after[..end_rel + 2];
                if tag.contains("name=\"template\"") {
                    let mut fixed = tag.replace(" state=\"visible\"", "").replace(" state=\"hidden\"", "").replace(" state=\"veryHidden\"", "");
                    if let Some(insert_at) = fixed.rfind("/>") {
                        fixed.insert_str(insert_at, " state=\"hidden\"");
                    }
                    out.push_str(&fixed);
                } else {
                    out.push_str(tag);
                }
                rest = &after[end_rel + 2..];
            } else {
                out.push_str(after);
                return out;
            }
        }
        out.push_str(rest);
        let _ = s_pos;
        return out;
    }
    wb_xml.to_string()
}

fn sanitize_sheet_name(raw: &str) -> String {
    let cleaned: String = raw.chars().map(|c| match c { '\\' | '/' | '?' | '*' | '[' | ']' | ':' => ' ', _ => c }).collect();
    let trimmed = cleaned.split_whitespace().collect::<Vec<_>>().join(" ");
    if trimmed.len() > 31 { trimmed[..31].to_string() } else { trimmed }
}

fn extract_logo_anchors(drawing1_xml: &str) -> String {
    if let (Some(start), Some(end)) = (drawing1_xml.find("<oneCellAnchor"), drawing1_xml.rfind("</wsDr>")) {
        let inner = &drawing1_xml[start..end];
        return inner
            .replace("r:embed=\"rId1\"", "r:embed=\"rIdLogo1\"")
            .replace("r:embed=\"rId2\"", "r:embed=\"rIdLogo2\"")
            .replace("<oneCellAnchor", "<xdr:oneCellAnchor")
            .replace("</oneCellAnchor>", "</xdr:oneCellAnchor>")
            .replace("<from>", "<xdr:from>").replace("</from>", "</xdr:from>")
            .replace("<col>", "<xdr:col>").replace("</col>", "</xdr:col>")
            .replace("<colOff>", "<xdr:colOff>").replace("</colOff>", "</xdr:colOff>")
            .replace("<row>", "<xdr:row>").replace("</row>", "</xdr:row>")
            .replace("<rowOff>", "<xdr:rowOff>").replace("</rowOff>", "</xdr:rowOff>")
            .replace("<ext ", "<xdr:ext ")
            .replace("<pic>", "<xdr:pic>").replace("</pic>", "</xdr:pic>")
            .replace("<nvPicPr>", "<xdr:nvPicPr>").replace("</nvPicPr>", "</xdr:nvPicPr>")
            .replace("<cNvPr ", "<xdr:cNvPr ")
            .replace("<cNvPicPr", "<xdr:cNvPicPr").replace("</cNvPicPr>", "</xdr:cNvPicPr>")
            .replace("<blipFill>", "<xdr:blipFill>").replace("</blipFill>", "</xdr:blipFill>")
            .replace("<spPr", "<xdr:spPr").replace("</spPr>", "</xdr:spPr>")
            .replace("<clientData", "<xdr:clientData");
    }
    String::new()
}

fn build_drawing_xml(logo_anchors: &str, count: usize) -> String {
    // 8 slot persis template atp_default_template.xlsx (0-based col/row)
    let slots: [(i64, i64, i64, i64); 8] = [
        (1, 6, 3, 16),   // B7:C16
        (4, 6, 7, 16),   // E7:G16
        (1, 19, 3, 29),  // B20:C29
        (4, 19, 7, 29),  // E20:G29
        (1, 31, 3, 41),  // B32:C41
        (4, 31, 7, 41),  // E32:G41
        (1, 43, 3, 53),  // B44:C53
        (4, 43, 7, 53),  // E44:G53
    ];
    let m = DEFAULT_MARGIN_PT * EMU_PER_POINT;
    let mut xml = String::from(
        r#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?><xdr:wsDr xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">"#,
    );
    xml.push_str(logo_anchors);
    for i in 0..count.min(slots.len()) {
        let (c1, r1, c2, r2) = slots[i];
        let id = i + 10;
        let rid = i + 1;
        xml.push_str(&format!(
            r#"<xdr:twoCellAnchor editAs="oneCell"><xdr:from><xdr:col>{c1}</xdr:col><xdr:colOff>{m}</xdr:colOff><xdr:row>{r1}</xdr:row><xdr:rowOff>{m}</xdr:rowOff></xdr:from><xdr:to><xdr:col>{c2}</xdr:col><xdr:colOff>-{m}</xdr:colOff><xdr:row>{r2}</xdr:row><xdr:rowOff>-{m}</xdr:rowOff></xdr:to><xdr:pic><xdr:nvPicPr><xdr:cNvPr id="{id}" name="ATP Photo {rid}"/><xdr:cNvPicPr/></xdr:nvPicPr><xdr:blipFill><a:blip r:embed="rId{rid}"/><a:stretch><a:fillRect/></a:stretch></xdr:blipFill><xdr:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></xdr:spPr></xdr:pic><xdr:clientData/></xdr:twoCellAnchor>"#
        ));
    }
    xml.push_str("</xdr:wsDr>");
    xml
}

fn build_drawing_rels(include_logos: bool, media_names: &[String]) -> String {
    let mut xml = String::from(
        r#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">"#,
    );
    if include_logos {
        xml.push_str(r#"<Relationship Id="rIdLogo1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="../media/image1.png"/>"#);
        xml.push_str(r#"<Relationship Id="rIdLogo2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="../media/image2.png"/>"#);
    }
    for (i, mname) in media_names.iter().enumerate() {
        xml.push_str(&format!(
            r#"<Relationship Id="rId{}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="../media/{}"/>"#,
            i + 1,
            mname
        ));
    }
    xml.push_str("</Relationships>");
    xml
}

fn caption_cell_for_slot(slot_idx: usize) -> (&'static str, &'static str) {
    match slot_idx {
        0 => ("B17", "17"),
        1 => ("E17", "17"),
        2 => ("B30", "30"),
        3 => ("E30", "30"),
        4 => ("B42", "42"),
        5 => ("E42", "42"),
        6 => ("B54", "54"),
        _ => ("E54", "54"),
    }
}

fn sheet_title_and_header(wf: &str, group_code: &str, chunk_idx: usize) -> (String, String) {
    let code = group_code.trim().to_uppercase();
    let (base, header) = match wf {
        "pole" => {
            let b = if !code.is_empty() { classify::pole_sheet_title(&code) } else { "POLE UMUM".to_string() };
            let h = if code.starts_with("POLE_EXT_") {
                format!("POLE CLUSTER EXT {}", &code["POLE_EXT_".len()..])
            } else if code.starts_with("POLE_") && code != "POLE_UMUM" {
                format!("POLE CLUSTER NEW {}", &code["POLE_".len()..])
            } else {
                b.clone()
            };
            (b, h)
        }
        "fdt" => ("FDT".to_string(), "FDT".to_string()),
        "fat_line" => {
            let b = if !code.is_empty() { format!("FAT LINE {}", code) } else { "FAT LINE".to_string() };
            (b.clone(), b)
        }
        "before_splitter" => {
            let b = format!("BEFORE SPLITTER {}", chunk_idx + 1);
            (b.clone(), b)
        }
        "after_splitter" => {
            let b = format!("AFTER SPLITTER {}", chunk_idx + 1);
            (b.clone(), b)
        }
        "opm_fat" => {
            let c = if code.is_empty() { "A".to_string() } else { code };
            let b = format!("OPM FAT {}{:02}", c, chunk_idx + 1);
            (b.clone(), b)
        }
        "punchlist" => (format!("PUNCHLIST {}", chunk_idx + 1), "PUNCHLIST CLUSTER".to_string()),
        _ => {
            let b = wf.to_uppercase().replace('_', " ");
            (b.clone(), b)
        }
    };
    let sheet_name = if chunk_idx == 0 || matches!(wf, "before_splitter" | "after_splitter" | "opm_fat" | "punchlist") {
        sanitize_sheet_name(&base)
    } else {
        sanitize_sheet_name(&format!("{} ({})", base, chunk_idx + 1))
    };
    (sheet_name, header)
}

fn format_caption(wf: &str, group_code: &str, status: &str, global_idx: usize, slot_idx: usize) -> String {
    let code = group_code.trim().to_uppercase();
    let st = if !status.trim().is_empty() {
        status.trim().to_uppercase()
    } else if wf == "punchlist" {
        if global_idx % 2 == 0 { "BEFORE".to_string() } else { "AFTER".to_string() }
    } else if global_idx % 2 == 0 {
        "TERBUKA".to_string()
    } else {
        "TERTUTUP".to_string()
    };
    match wf {
        "pole" => {
            let pfx = if code.starts_with("POLE_EXT_") { "EXT " } else { "" };
            format!("DESC : {}P{:03}", pfx, global_idx + 1)
        }
        "fdt" => {
            if code.is_empty() || code == "FDT" { format!("DESC : FDT {}", st) } else { format!("DESC : FDT {} {}", code, st) }
        }
        "fat_line" => {
            let fat_no = (global_idx / 2) + 1;
            format!("DESC : FAT {}{:02} {}", code, fat_no, st)
        }
        "before_splitter" => format!("DES : BEFORE SPLITTER {}", global_idx + 1),
        "after_splitter" | "opm_fat" => format!("DESC : PORT {}", slot_idx + 1),
        "punchlist" => format!("DESC : {}", st),
        _ => format!("DESC : {} {}", wf.to_uppercase(), global_idx + 1),
    }
}

pub fn generate_workbook(
    template_path: &str,
    output_path: &str,
    manifest_json: &str,
    sessions: &HashMap<String, Vec<PhotoEntry>>,
) -> GenerateResult {
    let manifest: serde_json::Value = match serde_json::from_str(manifest_json) {
        Ok(v) => v,
        Err(e) => {
            return GenerateResult {
                ok: false, output_path: String::new(), size_bytes: 0, sha256: String::new(),
                sheets_created: 0, photos_injected: 0, identity_filled: vec![], warnings: vec![],
                error: Some(format!("Manifest JSON tidak valid: {}", e)),
            }
        }
    };

    let mut identity_vals: HashMap<String, String> = HashMap::new();
    if let Some(obj) = manifest.get("identity").and_then(|v| v.as_object()) {
        for (k, v) in obj {
            if let Some(s) = v.as_str() {
                if !s.trim().is_empty() { identity_vals.insert(k.clone(), s.trim().to_string()); }
            }
        }
    }

    let tpl_file = match File::open(template_path) {
        Ok(f) => f,
        Err(e) => return GenerateResult { ok: false, output_path: String::new(), size_bytes: 0, sha256: String::new(), sheets_created: 0, photos_injected: 0, identity_filled: vec![], warnings: vec![], error: Some(format!("Gagal membuka template XLSX: {}", e)) },
    };
    let mut archive = match ZipArchive::new(tpl_file) {
        Ok(a) => a,
        Err(e) => return GenerateResult { ok: false, output_path: String::new(), size_bytes: 0, sha256: String::new(), sheets_created: 0, photos_injected: 0, identity_filled: vec![], warnings: vec![], error: Some(format!("Template XLSX tidak valid: {}", e)) },
    };

    let shared_strings = if let Ok(mut ss) = archive.by_name("xl/sharedStrings.xml") {
        let mut xml = String::new();
        let _ = ss.read_to_string(&mut xml);
        parse_shared_strings(&xml)
    } else { Vec::new() };

    let target_sheet_path = find_sheet_target_path(&mut archive, "template");
    let mut identity_filled = Vec::new();
    let mut warnings = Vec::new();
    let mut base_sheet_xml = String::new();

    if let Some(ref spath) = target_sheet_path {
        if let Ok(mut s_entry) = archive.by_name(spath) {
            if s_entry.read_to_string(&mut base_sheet_xml).is_ok() {
                for (key, (coord, row_num)) in find_identity_targets(&base_sheet_xml, &shared_strings) {
                    if let Some(val) = identity_vals.get(&key) {
                        replace_or_insert_cell(&mut base_sheet_xml, &coord, &row_num, val);
                        identity_filled.push(format!("{}={}", key, coord));
                    }
                }
            }
        }
    } else {
        warnings.push("Sheet 'template' tidak ditemukan.".to_string());
    }

    // Baca seluruh file template ke memori
    let mut files: BTreeMap<String, Vec<u8>> = BTreeMap::new();
    for i in 0..archive.len() {
        if let Ok(mut entry) = archive.by_index(i) {
            if entry.is_file() {
                let mut buf = Vec::new();
                if entry.read_to_end(&mut buf).is_ok() { files.insert(entry.name().to_string(), buf); }
            }
        }
    }

    let logo_anchors = files
        .get("xl/drawings/drawing1.xml")
        .and_then(|b| String::from_utf8(b.clone()).ok())
        .map(|s| extract_logo_anchors(&s))
        .unwrap_or_default();
    let include_logos = !logo_anchors.is_empty() && files.contains_key("xl/media/image1.png") && files.contains_key("xl/media/image2.png");

    // Kelompokkan foto per (workflow, group_code)
    let mut groups: BTreeMap<(String, String), Vec<PhotoEntry>> = BTreeMap::new();
    if let Some(inv_sessions) = manifest.get("inventory_sessions").and_then(|v| v.as_object()) {
        for (wf, sid_val) in inv_sessions {
            if let Some(sid) = sid_val.as_str() {
                if let Some(entries) = sessions.get(sid) {
                    for ph in entries {
                        let gkey = if wf == "fdt" || wf == "before_splitter" || wf == "after_splitter" || wf == "punchlist" {
                            String::new()
                        } else {
                            ph.group_code.trim().to_uppercase()
                        };
                        groups.entry((wf.clone(), gkey)).or_default().push(ph.clone());
                    }
                }
            }
        }
    }

    if let Some(ref spath) = target_sheet_path {
        if !base_sheet_xml.is_empty() {
            files.insert(spath.clone(), base_sheet_xml.as_bytes().to_vec());
        }
    }

    let mut sheets_created = 0usize;
    let mut photos_injected = 0usize;
    let mut media_counter = 1usize;

    if !groups.is_empty() && !base_sheet_xml.is_empty() {
        let mut wb_xml = files.get("xl/workbook.xml").and_then(|b| String::from_utf8(b.clone()).ok()).unwrap_or_default();
        let mut wb_rels = files.get("xl/_rels/workbook.xml.rels").and_then(|b| String::from_utf8(b.clone()).ok()).unwrap_or_default();
        let mut content_types = files.get("[Content_Types].xml").and_then(|b| String::from_utf8(b.clone()).ok()).unwrap_or_default();

        if !content_types.contains("Extension=\"jpeg\"") {
            content_types = content_types.replace("</Types>", r#"<Default Extension="jpeg" ContentType="image/jpeg"/></Types>"#);
        }
        if !content_types.contains("Extension=\"jpg\"") {
            content_types = content_types.replace("</Types>", r#"<Default Extension="jpg" ContentType="image/jpeg"/></Types>"#);
        }

        let mut next_num = 100usize;
        for ((wf, gcode), list) in &groups {
            let mut global_idx = 0usize;
            for (chunk_idx, chunk) in list.chunks(8).enumerate() {
                let snum = next_num;
                next_num += 1;

                let (sheet_title, header_text) = sheet_title_and_header(wf, gcode, chunk_idx);
                let sheet_file = format!("xl/worksheets/sheet{}.xml", snum);
                let sheet_rels_file = format!("xl/worksheets/_rels/sheet{}.xml.rels", snum);
                let drawing_file = format!("xl/drawings/drawing{}.xml", snum);
                let drawing_rels_file = format!("xl/drawings/_rels/drawing{}.xml.rels", snum);

                // Bersihkan tag <drawing> lama agar tidak ganda (fix corrupt)
                let mut cloned_xml = strip_existing_drawing_tags(&base_sheet_xml);
                replace_or_insert_cell(&mut cloned_xml, "C2", "2", &header_text);

                let mut media_names = Vec::new();
                for (slot_idx, ph) in chunk.iter().enumerate() {
                    let cap = format_caption(wf, &ph.group_code, &ph.status, global_idx, slot_idx);
                    let (cc, rr) = caption_cell_for_slot(slot_idx);
                    replace_or_insert_cell(&mut cloned_xml, cc, rr, &cap);
                    global_idx += 1;

                    if let Some(raw_bytes) = read_photo_bytes(ph) {
                        if let Some(compressed) = compress_photo_for_xlsx(&raw_bytes) {
                            let mname = format!("wg_img_{}.jpg", media_counter);
                            media_counter += 1;
                            files.insert(format!("xl/media/{}", mname), compressed);
                            media_names.push(mname);
                            photos_injected += 1;
                        }
                    }
                }

                cloned_xml = cloned_xml.replace("</worksheet>", r#"<drawing r:id="rIdDraw1"/></worksheet>"#);
                files.insert(sheet_file, cloned_xml.into_bytes());

                let sheet_rels_xml = format!(
                    r#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rIdDraw1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/drawing" Target="../drawings/drawing{}.xml"/></Relationships>"#,
                    snum
                );
                files.insert(sheet_rels_file, sheet_rels_xml.into_bytes());
                files.insert(drawing_file, build_drawing_xml(&logo_anchors, media_names.len()).into_bytes());
                files.insert(drawing_rels_file, build_drawing_rels(include_logos, &media_names).into_bytes());

                wb_xml = wb_xml.replace(
                    "</sheets>",
                    &format!(r#"<sheet name="{}" sheetId="{}" r:id="rId{}"/></sheets>"#, xml_escape(&sheet_title), snum, snum),
                );
                wb_rels = wb_rels.replace(
                    "</Relationships>",
                    &format!(r#"<Relationship Id="rId{}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{}.xml"/></Relationships>"#, snum, snum),
                );
                content_types = content_types.replace(
                    "</Types>",
                    &format!(r#"<Override PartName="/xl/worksheets/sheet{}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/drawings/drawing{}.xml" ContentType="application/vnd.openxmlformats-officedocument.drawing+xml"/></Types>"#, snum, snum),
                );
                sheets_created += 1;
            }
        }

        wb_xml = hide_template_sheet_clean(&wb_xml);
        files.insert("xl/workbook.xml".to_string(), wb_xml.into_bytes());
        files.insert("xl/_rels/workbook.xml.rels".to_string(), wb_rels.into_bytes());
        files.insert("[Content_Types].xml".to_string(), content_types.into_bytes());
    }

    let out_file = match File::create(output_path) {
        Ok(f) => f,
        Err(e) => return GenerateResult { ok: false, output_path: String::new(), size_bytes: 0, sha256: String::new(), sheets_created, photos_injected, identity_filled, warnings, error: Some(format!("Gagal membuat output XLSX: {}", e)) },
    };

    let mut writer = ZipWriter::new(out_file);
    let opts = SimpleFileOptions::default().compression_method(CompressionMethod::Deflated);
    for (name, data) in files {
        if writer.start_file(&name, opts).is_ok() {
            let _ = writer.write_all(&data);
        }
    }
    if let Err(e) = writer.finish() {
        return GenerateResult { ok: false, output_path: String::new(), size_bytes: 0, sha256: String::new(), sheets_created, photos_injected, identity_filled, warnings, error: Some(format!("Gagal memfinalisasi XLSX: {}", e)) };
    }

    let mut final_bytes = Vec::new();
    let size_bytes = match File::open(output_path).and_then(|mut f| f.read_to_end(&mut final_bytes)) {
        Ok(n) => n as u64,
        Err(e) => return GenerateResult { ok: false, output_path: String::new(), size_bytes: 0, sha256: String::new(), sheets_created, photos_injected, identity_filled, warnings, error: Some(format!("Gagal verifikasi hasil XLSX: {}", e)) },
    };

    let sha256: String = Sha256::digest(&final_bytes).iter().map(|b| format!("{:02x}", b)).collect();
    GenerateResult { ok: true, output_path: output_path.to_string(), size_bytes, sha256, sheets_created, photos_injected, identity_filled, warnings, error: None }
}
