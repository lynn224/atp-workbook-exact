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
struct PhotoEntry {
    index: usize,
    name: String,
    size: u64,
    source_path: String,
    in_zip: bool,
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
    let raw_paths: String = match env.get_string(&zip_path) {
        Ok(s) => s.into(),
        Err(e) => return env.new_string(json_err(&e.to_string())).unwrap().into_raw(),
    };

    let paths: Vec<String> = if raw_paths.trim_start().starts_with('[') {
        serde_json::from_str(&raw_paths).unwrap_or_else(|_| vec![raw_paths.clone()])
    } else {
        vec![raw_paths]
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
                            photos.push(PhotoEntry {
                                index: photos.len(),
                                name,
                                size: entry.size(),
                                source_path: path.clone(),
                                in_zip: true,
                            });
                        }
                    }
                }
            }
        } else if is_image_name(&path) {
            let meta_size = std::fs::metadata(&path).map(|m| m.len()).unwrap_or(0);
            let fname = path.split('/').last().unwrap_or(&path).to_string();
            photos.push(PhotoEntry {
                index: photos.len(),
                name: fname,
                size: meta_size,
                source_path: path,
                in_zip: false,
            });
        } else {
            rejected.push(serde_json::json!({ "path": path, "reason": "Format file tidak didukung (gunakan ZIP/JPG/PNG)" }));
        }
    }

    if photos.is_empty() && !rejected.is_empty() {
        let msg = rejected[0]["reason"].as_str().unwrap_or("Tidak ada foto valid ditemukan");
        return env.new_string(json_err(msg)).unwrap().into_raw();
    }

    let count = photos.len();
    let items: Vec<serde_json::Value> = photos
        .iter()
        .map(|ph| {
            let fname = ph.name.split('/').last().unwrap_or(&ph.name);
            let thumb = format!("/api/inventory/session/{}/photo?path={}", sid, ph.name);
            serde_json::json!({
                "index": ph.index,
                "path": ph.name,
                "relative_path": ph.name,
                "name": fname,
                "filename": fname,
                "size": ph.size,
                "status": "ready",
                "needs_review": false,
                "group_code": "",
                "thumbnail_url": thumb
            })
        })
        .collect();

    if let Ok(mut st) = STATE.lock() {
        st.sessions.insert(sid.clone(), photos);
    }

    let res = serde_json::json!({
        "ok": true,
        "session_id": sid,
        "photo_count": count,
        "total_photos": count,
        "ready": count,
        "needs_review": 0,
        "rejected": rejected,
        "items": items,
        "photos": items,
        "corrections": {}
    })
    .to_string();
    env.new_string(res).unwrap().into_raw()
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

    let raw = if photo.in_zip {
        let file = match File::open(&photo.source_path) {
            Ok(f) => f,
            Err(_) => return empty,
        };
        let mut archive = match ZipArchive::new(file) {
            Ok(a) => a,
            Err(_) => return empty,
        };
        let mut entry = match archive.by_name(&photo.name) {
            Ok(e) => e,
            Err(_) => return empty,
        };
        let mut buf = Vec::new();
        if entry.read_to_end(&mut buf).is_err() {
            return empty;
        }
        buf
    } else {
        match std::fs::read(&photo.source_path) {
            Ok(b) => b,
            Err(_) => return empty,
        }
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

    if let Ok(mut st) = STATE.lock() {
        st.last_job_status = serde_json::json!({
            "ok": true,
            "job_id": jid,
            "status": "running",
            "percent": 35,
            "stage_label": "Menyusun workbook di Rust Core",
            "current_operation": "Membaca template dan mengisi identitas proyek."
        })
        .to_string();
    }

    let result = ooxml::generate_workbook(&tpath, &opath, &mjson);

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
