use quick_xml::events::Event;
use quick_xml::reader::Reader;
use serde::Serialize;
use std::fs::File;
use std::io::Read;
use zip::ZipArchive;

#[derive(Debug, Serialize)]
pub struct XlsxInspectResult {
    pub ok: bool,
    pub sheets: Vec<String>,
    pub media_count: usize,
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
