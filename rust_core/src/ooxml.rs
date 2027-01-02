use crate::{classify, read_photo_bytes, PhotoEntry};
use quick_xml::events::Event;
use quick_xml::reader::Reader;
use serde::Serialize;
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, HashMap};
use std::fs::File;
use std::io::{Read, Write};
use zip::write::SimpleFileOptions;
use zip::{CompressionMethod, ZipArchive, ZipWriter};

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
        Err(e) => {
            return XlsxInspectResult {
                ok: false,
                sheets: vec![],
                media_count: 0,
                error: Some(format!("Gagal membuka XLSX: {}", e)),
            }
        }
    };
    let mut archive = match ZipArchive::new(file) {
        Ok(a) => a,
        Err(e) => {
            return XlsxInspectResult {
                ok: false,
                sheets: vec![],
                media_count: 0,
                error: Some(format!("XLSX tidak valid: {}", e)),
            }
        }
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

fn normalize_label(raw: &str) -> String {
    let cleaned: String = raw.chars().map(|c| if c == ':' || c == '：' { ' ' } else { c }).collect();
    cleaned.split_whitespace().collect::<Vec<_>>().join(" ").to_lowercase()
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
    let mut idx = 0usize;
    for b in letters.bytes() {
        if b.is_ascii_alphabetic() {
            idx = idx * 26 + ((b.to_ascii_uppercase() - b'A') as usize + 1);
        }
    }
    idx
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
    s.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
        .replace('\'', "&apos;")
}

fn parse_shared_strings(xml: &str) -> Vec<String> {
    let mut out = Vec::new();
    let mut reader = Reader::from_str(xml);
    let mut buf = Vec::new();
    let mut in_si = false;
    let mut in_t = false;
    let mut cur = String::new();
    loop {
        match reader.read_event_into(&mut buf) {
            Ok(Event::Start(ref e)) => {
                let n = e.local_name();
                if n.as_ref() == b"si" { in_si = true; cur.clear(); }
                else if in_si && n.as_ref() == b"t" { in_t = true; }
            }
            Ok(Event::Text(e)) => {
                if in_si && in_t {
                    if let Ok(t) = e.unescape() { cur.push_str(&t); }
                }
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
                            let mut sname = String::new();
                            let mut srid = String::new();
                            for attr in e.attributes().flatten() {
                                let k = attr.key.as_ref();
                                if k == b"name" {
                                    if let Ok(v) = attr.unescape_value() { sname = v.to_string(); }
                                } else if k == b"r:id" || k.ends_with(b":id") {
                                    if let Ok(v) = attr.unescape_value() { srid = v.to_string(); }
                                }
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
                            let mut id = String::new();
                            let mut target = String::new();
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
    let mut cur_coord = String::new();
    let mut cur_type = String::new();
    let mut in_v = false;
    let mut in_t = false;
    let mut cur_val = String::new();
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
                if in_v || in_t {
                    if let Ok(t) = e.unescape() { cur_val.push_str(&t); }
                }
            }
            Ok(Event::End(ref e)) => {
                let n = e.local_name();
                if n.as_ref() == b"v" { in_v = false; }
                else if n.as_ref() == b"t" { in_t = false; }
                else if n.as_ref() == b"c" {
                    let text = if cur_type == "s" {
                        cur_val.trim().parse::<usize>().ok().and_then(|i| shared_strings.get(i)).cloned().unwrap_or_default()
                    } else {
                        cur_val.clone()
                    };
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

fn sanitize_sheet_name(raw: &str) -> String {
    let cleaned: String = raw
        .chars()
        .map(|c| match c {
            '\\' | '/' | '?' | '*' | '[' | ']' | ':' => ' ',
            _ => c,
        })
        .collect();
    let trimmed = cleaned.split_whitespace().collect::<Vec<_>>().join(" ");
    if trimmed.len() > 31 { trimmed[..31].to_string() } else { trimmed }
}

fn build_drawing_xml(count: usize) -> String {
    // 2 kolom x 4 baris (grid 8 foto per sheet) di area standar ATP
    let coords = [
        (1, 10, 6, 22),
        (8, 10, 13, 22),
        (1, 24, 6, 36),
        (8, 24, 13, 36),
        (1, 38, 6, 50),
        (8, 38, 13, 50),
        (1, 52, 6, 64),
        (8, 52, 13, 64),
    ];
    let mut xml = String::from(
        r#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?><xdr:wsDr xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">"#,
    );
    for i in 0..count.min(coords.len()) {
        let (c1, r1, c2, r2) = coords[i];
        let id = i + 1;
        xml.push_str(&format!(
            r#"<xdr:twoCellAnchor editAs="oneCell"><xdr:from><xdr:col>{c1}</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>{r1}</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:from><xdr:to><xdr:col>{c2}</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>{r2}</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:to><xdr:pic><xdr:nvPicPr><xdr:cNvPr id="{id}" name="Photo {id}"/><xdr:cNvPicPr/></xdr:nvPicPr><xdr:blipFill><a:blip r:embed="rId{id}"/><a:stretch><a:fillRect/></a:stretch></xdr:blipFill><xdr:spPr><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></xdr:spPr></xdr:pic><xdr:clientData/></xdr:twoCellAnchor>"#
        ));
    }
    xml.push_str("</xdr:wsDr>");
    xml
}

fn build_drawing_rels(media_names: &[String]) -> String {
    let mut xml = String::from(
        r#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">"#,
    );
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
                ok: false,
                output_path: String::new(),
                size_bytes: 0,
                sha256: String::new(),
                sheets_created: 0,
                photos_injected: 0,
                identity_filled: vec![],
                warnings: vec![],
                error: Some(format!("Manifest JSON tidak valid: {}", e)),
            }
        }
    };

    let mut identity_vals: HashMap<String, String> = HashMap::new();
    if let Some(obj) = manifest.get("identity").and_then(|v| v.as_object()) {
        for (k, v) in obj {
            if let Some(s) = v.as_str() {
                if !s.trim().is_empty() {
                    identity_vals.insert(k.clone(), s.trim().to_string());
                }
            }
        }
    }

    let tpl_file = match File::open(template_path) {
        Ok(f) => f,
        Err(e) => {
            return GenerateResult {
                ok: false,
                output_path: String::new(),
                size_bytes: 0,
                sha256: String::new(),
                sheets_created: 0,
                photos_injected: 0,
                identity_filled: vec![],
                warnings: vec![],
                error: Some(format!("Gagal membuka template XLSX: {}", e)),
            }
        }
    };
    let mut archive = match ZipArchive::new(tpl_file) {
        Ok(a) => a,
        Err(e) => {
            return GenerateResult {
                ok: false,
                output_path: String::new(),
                size_bytes: 0,
                sha256: String::new(),
                sheets_created: 0,
                photos_injected: 0,
                identity_filled: vec![],
                warnings: vec![],
                error: Some(format!("Template XLSX tidak valid: {}", e)),
            }
        }
    };

    let shared_strings = if let Ok(mut ss) = archive.by_name("xl/sharedStrings.xml") {
        let mut xml = String::new();
        let _ = ss.read_to_string(&mut xml);
        parse_shared_strings(&xml)
    } else {
        Vec::new()
    };

    let target_sheet_path = find_sheet_target_path(&mut archive, "template");
    let mut identity_filled = Vec::new();
    let mut warnings = Vec::new();
    let mut base_sheet_xml = String::new();

    if let Some(ref spath) = target_sheet_path {
        if let Ok(mut s_entry) = archive.by_name(spath) {
            if s_entry.read_to_string(&mut base_sheet_xml).is_ok() {
                let targets = find_identity_targets(&base_sheet_xml, &shared_strings);
                for (key, (coord, row_num)) in targets {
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

    // Kumpulkan foto dari inventory_sessions berdasarkan manifest
    let mut grouped_sheets: BTreeMap<String, Vec<PhotoEntry>> = BTreeMap::new();
    if let Some(inv_sessions) = manifest.get("inventory_sessions").and_then(|v| v.as_object()) {
        for (wf, sid_val) in inv_sessions {
            if let Some(sid) = sid_val.as_str() {
                if let Some(entries) = sessions.get(sid) {
                    for ph in entries {
                        let base_name = if wf == "pole" && !ph.group_code.is_empty() {
                            classify::pole_sheet_title(&ph.group_code)
                        } else if wf == "opm_fat" && !ph.group_code.is_empty() {
                            format!("OPM {}", ph.group_code)
                        } else if !ph.group_code.is_empty() {
                            format!("{} {}", wf.to_uppercase(), ph.group_code)
                        } else {
                            wf.to_uppercase().replace('_', " ")
                        };
                        grouped_sheets
                            .entry(sanitize_sheet_name(&base_name))
                            .or_default()
                            .push(ph.clone());
                    }
                }
            }
        }
    }

    // Pecah grup yang > 8 foto ke sheet lanjutan (mis. POLE 72 (2))
    let mut final_sheets: Vec<(String, Vec<PhotoEntry>)> = Vec::new();
    for (title, list) in grouped_sheets {
        if list.len() <= 8 {
            final_sheets.push((title, list));
        } else {
            for (ci, chunk) in list.chunks(8).enumerate() {
                let sname = if ci == 0 {
                    title.clone()
                } else {
                    sanitize_sheet_name(&format!("{} ({})", title, ci + 1))
                };
                final_sheets.push((sname, chunk.to_vec()));
            }
        }
    }

    // Baca seluruh file template ke memori dulu agar bebas dimodifikasi
    let mut files: BTreeMap<String, Vec<u8>> = BTreeMap::new();
    for i in 0..archive.len() {
        if let Ok(mut entry) = archive.by_index(i) {
            if entry.is_file() {
                let mut buf = Vec::new();
                if entry.read_to_end(&mut buf).is_ok() {
                    files.insert(entry.name().to_string(), buf);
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

    if !final_sheets.is_empty() && !base_sheet_xml.is_empty() {
        let mut wb_xml = files
            .get("xl/workbook.xml")
            .and_then(|b| String::from_utf8(b.clone()).ok())
            .unwrap_or_default();
        let mut wb_rels = files
            .get("xl/_rels/workbook.xml.rels")
            .and_then(|b| String::from_utf8(b.clone()).ok())
            .unwrap_or_default();
        let mut content_types = files
            .get("[Content_Types].xml")
            .and_then(|b| String::from_utf8(b.clone()).ok())
            .unwrap_or_default();

        if !content_types.contains("Extension=\"jpeg\"") {
            content_types = content_types.replace(
                "</Types>",
                r#"<Default Extension="jpeg" ContentType="image/jpeg"/><Default Extension="jpg" ContentType="image/jpeg"/><Default Extension="png" ContentType="image/png"/></Types>"#,
            );
        }

        let mut next_sheet_num = 100usize;
        let mut next_rid_num = 100usize;
        let mut next_sheet_id = 100usize;

        for (sheet_title, sheet_photos) in &final_sheets {
            let snum = next_sheet_num;
            let rnum = next_rid_num;
            let sid = next_sheet_id;
            next_sheet_num += 1;
            next_rid_num += 1;
            next_sheet_id += 1;

            let sheet_file = format!("xl/worksheets/sheet{}.xml", snum);
            let sheet_rels_file = format!("xl/worksheets/_rels/sheet{}.xml.rels", snum);
            let drawing_file = format!("xl/drawings/drawing{}.xml", snum);
            let drawing_rels_file = format!("xl/drawings/_rels/drawing{}.xml.rels", snum);

            let mut cloned_xml = base_sheet_xml.clone();
            replace_or_insert_cell(&mut cloned_xml, "C2", "2", sheet_title);
            if !cloned_xml.contains("<drawing r:id=") {
                cloned_xml = cloned_xml.replace(
                    "</worksheet>",
                    r#"<drawing r:id="rIdDraw1"/></worksheet>"#,
                );
            }
            files.insert(sheet_file.clone(), cloned_xml.into_bytes());

            let sheet_rels_xml = format!(
                r#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rIdDraw1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/drawing" Target="../drawings/drawing{}.xml"/></Relationships>"#,
                snum
            );
            files.insert(sheet_rels_file, sheet_rels_xml.into_bytes());

            let mut media_names = Vec::new();
            for ph in sheet_photos {
                if let Some(raw_bytes) = read_photo_bytes(ph) {
                    let ext = if ph.name.to_lowercase().ends_with(".png") { "png" } else { "jpg" };
                    let mname = format!("wg_img_{}.{}", media_counter, ext);
                    media_counter += 1;
                    files.insert(format!("xl/media/{}", mname), raw_bytes);
                    media_names.push(mname);
                    photos_injected += 1;
                }
            }

            files.insert(drawing_file, build_drawing_xml(media_names.len()).into_bytes());
            files.insert(drawing_rels_file, build_drawing_rels(&media_names).into_bytes());

            let sheet_tag = format!(
                r#"<sheet name="{}" sheetId="{}" r:id="rId{}"/>"#,
                xml_escape(sheet_title),
                sid,
                rnum
            );
            wb_xml = wb_xml.replace("</sheets>", &format!("{}</sheets>", sheet_tag));

            let rel_tag = format!(
                r#"<Relationship Id="rId{}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{}.xml"/>"#,
                rnum, snum
            );
            wb_rels = wb_rels.replace("</Relationships>", &format!("{}</Relationships>", rel_tag));

            let ct_ws = format!(
                r#"<Override PartName="/xl/worksheets/sheet{}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/drawings/drawing{}.xml" ContentType="application/vnd.openxmlformats-officedocument.drawing+xml"/>"#,
                snum, snum
            );
            content_types = content_types.replace("</Types>", &format!("{}</Types>", ct_ws));

            sheets_created += 1;
        }

        // Sembunyikan sheet template di workbook hasil
        if !final_sheets.is_empty() {
            wb_xml = wb_xml.replace("name=\"template\" ", "name=\"template\" state=\"hidden\" ");
        }

        files.insert("xl/workbook.xml".to_string(), wb_xml.into_bytes());
        files.insert("xl/_rels/workbook.xml.rels".to_string(), wb_rels.into_bytes());
        files.insert("[Content_Types].xml".to_string(), content_types.into_bytes());
    }

    let out_file = match File::create(output_path) {
        Ok(f) => f,
        Err(e) => {
            return GenerateResult {
                ok: false,
                output_path: String::new(),
                size_bytes: 0,
                sha256: String::new(),
                sheets_created,
                photos_injected,
                identity_filled,
                warnings,
                error: Some(format!("Gagal membuat file output XLSX: {}", e)),
            }
        }
    };

    let mut writer = ZipWriter::new(out_file);
    let opts = SimpleFileOptions::default().compression_method(CompressionMethod::Deflated);
    for (name, data) in files {
        if writer.start_file(&name, opts).is_ok() {
            let _ = writer.write_all(&data);
        }
    }
    if let Err(e) = writer.finish() {
        return GenerateResult {
            ok: false,
            output_path: String::new(),
            size_bytes: 0,
            sha256: String::new(),
            sheets_created,
            photos_injected,
            identity_filled,
            warnings,
            error: Some(format!("Gagal memfinalisasi XLSX: {}", e)),
        };
    }

    let mut final_bytes = Vec::new();
    let size_bytes = match File::open(output_path).and_then(|mut f| f.read_to_end(&mut final_bytes)) {
        Ok(n) => n as u64,
        Err(e) => {
            return GenerateResult {
                ok: false,
                output_path: String::new(),
                size_bytes: 0,
                sha256: String::new(),
                sheets_created,
                photos_injected,
                identity_filled,
                warnings,
                error: Some(format!("Gagal verifikasi hasil XLSX: {}", e)),
            }
        }
    };

    let digest = Sha256::digest(&final_bytes);
    let sha256: String = digest.iter().map(|b| format!("{:02x}", b)).collect();

    GenerateResult {
        ok: true,
        output_path: output_path.to_string(),
        size_bytes,
        sha256,
        sheets_created,
        photos_injected,
        identity_filled,
        warnings,
        error: None,
    }
}
