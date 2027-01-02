use quick_xml::events::Event;
use quick_xml::reader::Reader;
use serde::Serialize;
use sha2::{Digest, Sha256};
use std::collections::HashMap;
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
            reader.config_mut().trim_text(true);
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
                    Ok(Event::Eof) => break,
                    Err(_) => break,
                    _ => {}
                }
                buf.clear();
            }
        }
    }

    XlsxInspectResult {
        ok: true,
        sheets,
        media_count,
        error: None,
    }
}

fn normalize_label(raw: &str) -> String {
    let cleaned: String = raw
        .chars()
        .map(|c| if c == ':' || c == '：' { ' ' } else { c })
        .collect();
    cleaned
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
    let next_idx = col_letters_to_index(col) + 1;
    Some((format!("{}{}", index_to_col_letters(next_idx), row), row.to_string()))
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
                let name = e.local_name();
                if name.as_ref() == b"si" {
                    in_si = true;
                    cur.clear();
                } else if in_si && name.as_ref() == b"t" {
                    in_t = true;
                }
            }
            Ok(Event::Text(e)) => {
                if in_si && in_t {
                    if let Ok(t) = e.unescape() {
                        cur.push_str(&t);
                    }
                }
            }
            Ok(Event::End(ref e)) => {
                let name = e.local_name();
                if name.as_ref() == b"t" {
                    in_t = false;
                } else if name.as_ref() == b"si" {
                    in_si = false;
                    out.push(cur.clone());
                }
            }
            Ok(Event::Eof) => break,
            Err(_) => break,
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
                                    if let Ok(v) = attr.unescape_value() {
                                        sname = v.to_string();
                                    }
                                } else if k == b"r:id" || k.ends_with(b":id") {
                                    if let Ok(v) = attr.unescape_value() {
                                        srid = v.to_string();
                                    }
                                }
                            }
                            if sname.eq_ignore_ascii_case(target_sheet_name) && !srid.is_empty() {
                                rid_opt = Some(srid);
                                break;
                            }
                        }
                    }
                    Ok(Event::Eof) => break,
                    Err(_) => break,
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
                                    b"Id" => {
                                        if let Ok(v) = attr.unescape_value() {
                                            id = v.to_string();
                                        }
                                    }
                                    b"Target" => {
                                        if let Ok(v) = attr.unescape_value() {
                                            target = v.to_string();
                                        }
                                    }
                                    _ => {}
                                }
                            }
                            if id == rid && !target.is_empty() {
                                let clean = target.trim_start_matches('/');
                                return if clean.starts_with("xl/") {
                                    Some(clean.to_string())
                                } else {
                                    Some(format!("xl/{}", clean))
                                };
                            }
                        }
                    }
                    Ok(Event::Eof) => break,
                    Err(_) => break,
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
    let mut resolved: HashMap<String, (String, String)> = HashMap::new();

    loop {
        match reader.read_event_into(&mut buf) {
            Ok(Event::Start(ref e)) => {
                let name = e.local_name();
                if name.as_ref() == b"c" {
                    cur_coord.clear();
                    cur_type.clear();
                    cur_val.clear();
                    for attr in e.attributes().flatten() {
                        match attr.key.as_ref() {
                            b"r" => {
                                if let Ok(v) = attr.unescape_value() {
                                    cur_coord = v.to_string();
                                }
                            }
                            b"t" => {
                                if let Ok(v) = attr.unescape_value() {
                                    cur_type = v.to_string();
                                }
                            }
                            _ => {}
                        }
                    }
                } else if name.as_ref() == b"v" {
                    in_v = true;
                } else if name.as_ref() == b"t" {
                    in_t = true;
                }
            }
            Ok(Event::Text(e)) => {
                if in_v || in_t {
                    if let Ok(t) = e.unescape() {
                        cur_val.push_str(&t);
                    }
                }
            }
            Ok(Event::End(ref e)) => {
                let name = e.local_name();
                if name.as_ref() == b"v" {
                    in_v = false;
                } else if name.as_ref() == b"t" {
                    in_t = false;
                } else if name.as_ref() == b"c" {
                    let text = if cur_type == "s" {
                        cur_val
                            .trim()
                            .parse::<usize>()
                            .ok()
                            .and_then(|i| shared_strings.get(i))
                            .cloned()
                            .unwrap_or_default()
                    } else {
                        cur_val.clone()
                    };
                    let norm = normalize_label(&text);
                    if let Some(key) = match_identity_key(&norm) {
                        if !resolved.contains_key(key) {
                            if let Some((target_coord, row_num)) = next_col_coord(&cur_coord) {
                                resolved.insert(key.to_string(), (target_coord, row_num));
                            }
                        }
                    }
                }
            }
            Ok(Event::Eof) => break,
            Err(_) => break,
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
            let style_attr = if let Some(s_pos) = open_tag.find(" s=\"") {
                let rest = &open_tag[s_pos + 4..];
                rest.find('"').map(|q| format!(" s=\"{}\"", &rest[..q])).unwrap_or_default()
            } else {
                String::new()
            };
            let replacement = format!(
                "<c r=\"{}\"{} t=\"inlineStr\"><is><t>{}</t></is></c>",
                coord, style_attr, escaped
            );

            if open_tag.ends_with("/>") {
                sheet_xml.replace_range(start..=tag_end, &replacement);
                return;
            } else if let Some(rel_close) = sheet_xml[tag_end..].find("</c>") {
                let close_end = tag_end + rel_close + 4;
                sheet_xml.replace_range(start..close_end, &replacement);
                return;
            }
        }
    }

    let row_needle = format!("<row r=\"{}\"", row_num);
    if let Some(r_start) = sheet_xml.find(&row_needle) {
        if let Some(rel_end) = sheet_xml[r_start..].find("</row>") {
            let insert_pos = r_start + rel_end;
            let cell_xml = format!(
                "<c r=\"{}\" t=\"inlineStr\"><is><t>{}</t></is></c>",
                coord, escaped
            );
            sheet_xml.insert_str(insert_pos, &cell_xml);
        }
    }
}

pub fn generate_workbook(template_path: &str, output_path: &str, manifest_json: &str) -> GenerateResult {
    let manifest: serde_json::Value = match serde_json::from_str(manifest_json) {
        Ok(v) => v,
        Err(e) => {
            return GenerateResult {
                ok: false,
                output_path: String::new(),
                size_bytes: 0,
                sha256: String::new(),
                identity_filled: vec![],
                warnings: vec![],
                error: Some(format!("Manifest JSON tidak valid: {}", e)),
            }
        }
    };

    let identity_obj = manifest.get("identity").and_then(|v| v.as_object());
    let mut identity_vals: HashMap<String, String> = HashMap::new();
    if let Some(obj) = identity_obj {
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

    let mut modified_sheet_xml: Option<String> = None;
    if let Some(ref spath) = target_sheet_path {
        if let Ok(mut s_entry) = archive.by_name(spath) {
            let mut sxml = String::new();
            if s_entry.read_to_string(&mut sxml).is_ok() {
                let targets = find_identity_targets(&sxml, &shared_strings);
                for (key, (coord, row_num)) in targets {
                    if let Some(val) = identity_vals.get(&key) {
                        replace_or_insert_cell(&mut sxml, &coord, &row_num, val);
                        identity_filled.push(format!("{}={}", key, coord));
                    }
                }
                modified_sheet_xml = Some(sxml);
            }
        }
    } else {
        warnings.push("Sheet 'template' tidak ditemukan; identitas tidak disisipkan.".to_string());
    }

    warnings.push("Mode Rust Tahap 1: identitas & struktur template tersimpan; injeksi foto per-sheet menyusul di Tahap 2.".to_string());

    let out_file = match File::create(output_path) {
        Ok(f) => f,
        Err(e) => {
            return GenerateResult {
                ok: false,
                output_path: String::new(),
                size_bytes: 0,
                sha256: String::new(),
                identity_filled,
                warnings,
                error: Some(format!("Gagal membuat file output XLSX: {}", e)),
            }
        }
    };

    let mut writer = ZipWriter::new(out_file);
    let opts = SimpleFileOptions::default().compression_method(CompressionMethod::Deflated);

    for i in 0..archive.len() {
        let mut entry = match archive.by_index(i) {
            Ok(e) => e,
            Err(_) => continue,
        };
        let name = entry.name().to_string();
        if entry.is_dir() {
            let _ = writer.add_directory(name, opts);
            continue;
        }

        if let (Some(ref spath), Some(ref new_xml)) = (&target_sheet_path, &modified_sheet_xml) {
            if &name == spath {
                if writer.start_file(&name, opts).is_ok() {
                    let _ = writer.write_all(new_xml.as_bytes());
                }
                continue;
            }
        }

        let mut buf = Vec::new();
        if entry.read_to_end(&mut buf).is_ok() && writer.start_file(&name, opts).is_ok() {
            let _ = writer.write_all(&buf);
        }
    }

    if let Err(e) = writer.finish() {
        return GenerateResult {
            ok: false,
            output_path: String::new(),
            size_bytes: 0,
            sha256: String::new(),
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
        identity_filled,
        warnings,
        error: None,
    }
}
