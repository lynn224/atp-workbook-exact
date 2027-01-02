mod classify;
mod ooxml;

use jni::objects::{JClass, JString};
use jni::sys::{jbyteArray, jstring};
use jni::JNIEnv;
use once_cell::sync::Lazy;
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::fs::File;
use std::io::{Cursor, Read};
use std::sync::Mutex;
use zip::ZipArchive;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PhotoEntry {
    pub index: usize,
    pub name: String,
    pub size: u64,
    pub source_path: String,
    pub in_zip: bool,
    pub workflow: String,
    pub group_code: String,
    pub status: String,
    pub sheet_number: Option<usize>,
}

#[derive(Debug, Default)]
struct AppState {
    sessions: HashMap<String, Vec<PhotoEntry>>,
    last_job_status: String,
}

static STATE: Lazy<Mutex<AppState>> = Lazy::new(|| Mutex::new(AppState::default()));

fn json_err(msg: &str) -> String {
    serde_json::json!({ "ok": false, "error": msg }).to_string()
}

fn is_image_name(name: &str) -> bool {
    let lower = name.to_lowercase();
    lower.ends_with(".jpg") || lower.ends_with(".jpeg") || lower.ends_with(".png")
}

fn is_zip_file(path: &str) -> bool {
    if let Ok(mut f) = File::open(path) {
        let mut sig = [0u8; 4];
        if f.read_exact(&mut sig).is_ok() {
            return &sig == b"PK\x03\x04" || &sig == b"PK\x05\x06";
        }
    }
    path.to_lowercase().ends_with(".zip")
}

#[no_mangle]
pub extern "system" fn Java_com_an_wgexact_NativeBridge_nativeHealth(
    mut env: JNIEnv,
    _class: JClass,
) -> jstring {
    let res = serde_json::json!({
        "ok": true,
        "engine": "rust-core",
        "version": env!("CARGO_PKG_VERSION"),
        "http_server": false
    })
    .to_string();
    env.new_string(res).unwrap().into_raw()
}

#[no_mangle]
pub extern "system" fn Java_com_an_wgexact_NativeBridge_nativeScanZip(
    mut env: JNIEnv,
    _class: JClass,
    session_id: JString,
    zip_path: JString,
) -> jstring {
    let sid: String = match env.get_string(&session_id) {
        Ok(s) => s.into(),
        Err(e) => return env.new_string(json_err(&e.to_string())).unwrap().into_raw(),
    };
    let raw_input: String = match env.get_string(&zip_path) {
        Ok(s) => s.into(),
        Err(e) => return env.new_string(json_err(&e.to_string())).unwrap().into_raw(),
    };

    // Bisa menerima JSON array path atau object { workflow, paths }
    let (workflow, paths): (String, Vec<String>) = if raw_input.trim_start().starts_with('{') {
        let v: serde_json::Value = serde_json::from_str(&raw_input).unwrap_or_default();
        let wf = v.get("workflow").and_then(|x| x.as_str()).unwrap_or("pole").to_string();
        let ps = v
            .get("paths")
            .and_then(|x| x.as_array())
            .map(|arr| {
                arr.iter()
                    .filter_map(|i| i.as_str().map(|s| s.to_string()))
                    .collect()
            })
            .unwrap_or_default();
        (wf, ps)
    } else if raw_input.trim_start().starts_with('[') {
        let ps = serde_json::from_str(&raw_input).unwrap_or_else(|_| vec![raw_input.clone()]);
        ("pole".to_string(), ps)
    } else {
        ("pole".to_string(), vec![raw_input])
    };

    let mut photos: Vec<PhotoEntry> = Vec::new();
    let mut rejected: Vec<serde_json::Value> = Vec::new();

    for path in paths {
        if is_zip_file(&path) {
            let file = match File::open(&path) {
                Ok(f) => f,
                Err(e) => {
                    rejected.push(serde_json::json!({ "path": path, "reason": format!("Gagal membuka ZIP: {}", e) }));
                    continue;
                }
            };
            let mut archive = match ZipArchive::new(file) {
                Ok(a) => a,
                Err(e) => {
                    rejected.push(serde_json::json!({ "path": path, "reason": format!("ZIP tidak valid: {}", e) }));
                    continue;
                }
            };
            for i in 0..archive.len() {
                if let Ok(entry) = archive.by_index(i) {
                    if entry.is_file() {
                        let name = entry.name().to_string();
                        if !name.contains("__MACOSX/") && is_image_name(&name) {
                            let cls = classify::classify_photo(&workflow, &name);
                            photos.push(PhotoEntry {
                                index: photos.len(),
                                name,
                                size: entry.size(),
                                source_path: path.clone(),
                                in_zip: true,
                                workflow: workflow.clone(),
                                group_code: cls.group_code.unwrap_or_default(),
                                status: cls.status.unwrap_or_default(),
                                sheet_number: cls.sheet_number,
                            });
                        }
                    }
                }
            }
        } else if is_image_name(&path) {
            let meta_size = std::fs::metadata(&path).map(|m| m.len()).unwrap_or(0);
            let fname = path.split('/').last().unwrap_or(&path).to_string();
            let cls = classify::classify_photo(&workflow, &fname);
            photos.push(PhotoEntry {
                index: photos.len(),
                name: fname,
                size: meta_size,
                source_path: path,
                in_zip: false,
                workflow: workflow.clone(),
                group_code: cls.group_code.unwrap_or_default(),
                status: cls.status.unwrap_or_default(),
                sheet_number: cls.sheet_number,
            });
        } else {
            rejected.push(serde_json::json!({ "path": path, "reason": "Format file tidak didukung (gunakan ZIP/JPG/PNG)" }));
        }
    }

    if photos.is_empty() && !rejected.is_empty() {
        let msg = rejected[0]["reason"].as_str().unwrap_or("Tidak ada foto valid ditemukan");
        return env.new_string(json_err(msg)).unwrap().into_raw();
    }

    let mut ready_count = 0usize;
    let mut review_count = 0usize;
    let items: Vec<serde_json::Value> = photos
        .iter()
        .map(|ph| {
            let cls = classify::classify_photo(&ph.workflow, &ph.name);
            if cls.needs_review {
                review_count += 1;
            } else {
                ready_count += 1;
            }
            let fname = ph.name.split('/').last().unwrap_or(&ph.name);
            let thumb = format!("/api/inventory/session/{}/photo?path={}", sid, ph.name);
            serde_json::json!({
                "id": ph.name,
                "index": ph.index,
                "source_index": ph.index,
                "path": ph.name,
                "relative_path": ph.name,
                "name": fname,
                "filename": fname,
                "size": ph.size,
                "size_bytes": ph.size,
                "workflow": ph.workflow,
                "suggested_group_code": cls.suggested_group_code,
                "group_code": cls.group_code,
                "suggested_status": cls.suggested_status,
                "status": cls.status,
                "sheet_number": ph.sheet_number,
                "state": cls.state,
                "needs_review": cls.needs_review,
                "reason": cls.reason,
                "detection_source": cls.detection_source,
                "detection_confidence": cls.detection_confidence,
                "thumbnail_url": thumb
            })
        })
        .collect();

    let count = photos.len();
    if let Ok(mut st) = STATE.lock() {
        st.sessions.insert(sid.clone(), photos);
    }

    let res = serde_json::json!({
        "ok": true,
        "workflow": workflow,
        "session_id": sid,
        "photo_count": count,
        "total_photos": count,
        "ready": ready_count,
        "needs_review": review_count,
        "all_accounted_for": true,
        "rejected": rejected,
        "items": items,
        "photos": items,
        "corrections": {}
    })
    .to_string();
    env.new_string(res).unwrap().into_raw()
}

pub fn read_photo_bytes(entry: &PhotoEntry) -> Option<Vec<u8>> {
    if entry.in_zip {
        let file = File::open(&entry.source_path).ok()?;
        let mut archive = ZipArchive::new(file).ok()?;
        let mut zentry = archive.by_name(&entry.name).ok()?;
        let mut buf = Vec::new();
        zentry.read_to_end(&mut buf).ok()?;
        Some(buf)
    } else {
        std::fs::read(&entry.source_path).ok()
    }
}

#[no_mangle]
pub extern "system" fn Java_com_an_wgexact_NativeBridge_nativeGetThumbnail(
    mut env: JNIEnv,
    _class: JClass,
    session_id: JString,
    photo_name: JString,
) -> jbyteArray {
    let empty = env.new_byte_array(0).unwrap().into_raw();
    let sid: String = match env.get_string(&session_id) {
        Ok(s) => s.into(),
        Err(_) => return empty,
    };
    let pname: String = match env.get_string(&photo_name) {
        Ok(s) => s.into(),
        Err(_) => return empty,
    };

    let entry_opt = {
        let st = match STATE.lock() {
            Ok(s) => s,
            Err(_) => return empty,
        };
        st.sessions
            .get(&sid)
            .and_then(|list| list.iter().find(|p| p.name == pname).cloned())
    };

    let photo = match entry_opt {
        Some(p) => p,
        None => return empty,
    };

    let raw = match read_photo_bytes(&photo) {
        Some(b) => b,
        None => return empty,
    };

    let img = match image::load_from_memory(&raw) {
        Ok(im) => im.thumbnail(240, 180),
        Err(_) => return empty,
    };

    let mut out = Cursor::new(Vec::new());
    if img.write_to(&mut out, image::ImageFormat::Jpeg).is_err() {
        return empty;
    }

    let bytes = out.into_inner();
    match env.byte_array_from_slice(&bytes) {
        Ok(arr) => arr.into_raw(),
        Err(_) => empty,
    }
}

#[no_mangle]
pub extern "system" fn Java_com_an_wgexact_NativeBridge_nativeGetJobStatus(
    mut env: JNIEnv,
    _class: JClass,
) -> jstring {
    let status = STATE
        .lock()
        .map(|s| {
            if s.last_job_status.is_empty() {
                r#"{"ok":true,"status":"idle"}"#.to_string()
            } else {
                s.last_job_status.clone()
            }
        })
        .unwrap_or_else(|_| json_err("state lock error"));
    env.new_string(status).unwrap().into_raw()
}

#[no_mangle]
pub extern "system" fn Java_com_an_wgexact_NativeBridge_nativeInspectXlsx(
    mut env: JNIEnv,
    _class: JClass,
    xlsx_path: JString,
) -> jstring {
    let path: String = match env.get_string(&xlsx_path) {
        Ok(s) => s.into(),
        Err(e) => return env.new_string(json_err(&e.to_string())).unwrap().into_raw(),
    };
    let result = ooxml::inspect_xlsx(&path);
    let json = serde_json::to_string(&result).unwrap_or_else(|e| json_err(&e.to_string()));
    env.new_string(json).unwrap().into_raw()
}

#[no_mangle]
pub extern "system" fn Java_com_an_wgexact_NativeBridge_nativeGenerateWorkbook(
    mut env: JNIEnv,
    _class: JClass,
    job_id: JString,
    template_path: JString,
    output_path: JString,
    manifest_json: JString,
) -> jstring {
    let jid: String = env.get_string(&job_id).map(|s| s.into()).unwrap_or_default();
    let tpath: String = env.get_string(&template_path).map(|s| s.into()).unwrap_or_default();
    let opath: String = env.get_string(&output_path).map(|s| s.into()).unwrap_or_default();
    let mjson: String = env.get_string(&manifest_json).map(|s| s.into()).unwrap_or_default();

    let session_map = STATE.lock().map(|s| s.sessions.clone()).unwrap_or_default();

    if let Ok(mut st) = STATE.lock() {
        st.last_job_status = serde_json::json!({
            "ok": true,
            "job_id": jid,
            "status": "running",
            "percent": 40,
            "stage_label": "Mengkloning sheet & menyisipkan foto di Rust Core",
            "current_operation": "Membaca template, mengisi identitas, dan menyusun gambar."
        })
        .to_string();
    }

    let result = ooxml::generate_workbook(&tpath, &opath, &mjson, &session_map);

    if let Ok(mut st) = STATE.lock() {
        if result.ok {
            st.last_job_status = serde_json::json!({
                "ok": true,
                "job_id": jid,
                "status": "completed",
                "percent": 100,
                "stage_label": "Selesai",
                "current_operation": "Workbook berhasil dibuat dan diverifikasi SHA-256."
            })
            .to_string();
        } else {
            st.last_job_status = serde_json::json!({
                "ok": false,
                "job_id": jid,
                "status": "failed",
                "percent": 0,
                "error_message": result.error.clone().unwrap_or_else(|| "Generate gagal".to_string())
            })
            .to_string();
        }
    }

    let json = serde_json::to_string(&result).unwrap_or_else(|e| json_err(&e.to_string()));
    env.new_string(json).unwrap().into_raw()
}


#[no_mangle]
pub extern "system" fn Java_com_an_wgexact_NativeBridge_nativeApplyCorrections(
    mut env: JNIEnv,
    _class: JClass,
    session_id: JString,
    corrections_json: JString,
) -> jstring {
    let sid: String = env.get_string(&session_id).map(|s| s.into()).unwrap_or_default();
    let cjson: String = env.get_string(&corrections_json).map(|s| s.into()).unwrap_or_default();
    let corr_val: serde_json::Value = match serde_json::from_str(&cjson) {
        Ok(v) => v,
        Err(e) => return env.new_string(json_err(&format!("JSON koreksi tidak valid: {}", e))).unwrap().into_raw(),
    };
    let mut updated = 0usize;
    if let Ok(mut st) = STATE.lock() {
        if let Some(list) = st.sessions.get_mut(&sid) {
            if let Some(map) = corr_val.as_object() {
                for ph in list.iter_mut() {
                    if let Some(c) = map.get(&ph.name) {
                        if let Some(g) = c.get("group_code").and_then(|x| x.as_str()) {
                            let trimmed = g.trim().to_uppercase();
                            if !trimmed.is_empty() {
                                ph.group_code = trimmed;
                            }
                        }
                        if let Some(s) = c.get("status").and_then(|x| x.as_str()) {
                            let trimmed = s.trim().to_uppercase();
                            if !trimmed.is_empty() {
                                ph.status = trimmed;
                            }
                        }
                        if let Some(sn) = c.get("sheet_number").and_then(|x| x.as_u64()) {
                            if sn >= 1 {
                                ph.sheet_number = Some(sn as usize);
                            }
                        }
                        updated += 1;
                    }
                }
            }
        }
    }
    let res = serde_json::json!({ "ok": true, "updated": updated }).to_string();
    env.new_string(res).unwrap().into_raw()
}
