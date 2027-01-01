from __future__ import annotations
import asyncio, hashlib, json, logging, os, re, secrets, tempfile, threading, time, uuid, zipfile
from pathlib import Path
from typing import Any
from fastapi import FastAPI, File, Form, HTTPException, UploadFile, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from atp_core.models import EngineConfig
from atp_core.service import ATPService
from universal_atp_config.registry import ATPConfiguration, ConfigValidationError
from .config_api import router as config_router, config_to_engine_values, parse_configuration

APP_VERSION = "0.4.11-beta2"
MAX_UPLOAD_BYTES = int(os.getenv("ATP_WEB_MAX_UPLOAD_BYTES", str(2 * 1024**3)))
MAX_FILES = int(os.getenv("ATP_WEB_MAX_FILES", "5000"))
JOB_ROOT = Path(os.getenv("ATP_WEB_JOB_DIR", "data/jobs")).resolve()


def _safe_exif_transpose(img):
    from PIL import Image, ImageOps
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

def _cleanup_stale_jobs_on_startup(max_age_seconds: int = 7200) -> None:
    try:
        if not JOB_ROOT.exists():
            return
        now = time.time()
        for child in JOB_ROOT.iterdir():
            try:
                if now - child.stat().st_mtime > max_age_seconds:
                    if child.is_dir():
                        shutil.rmtree(child, ignore_errors=True)
                    else:
                        child.unlink(missing_ok=True)
            except Exception:
                pass
    except Exception:
        pass

_cleanup_stale_jobs_on_startup()
JOB_ROOT.mkdir(parents=True, exist_ok=True)
MAX_CONCURRENT_JOBS = max(1, int(os.getenv("ATP_WEB_MAX_CONCURRENT_JOBS", "1")))
JOB_SEMAPHORE = asyncio.Semaphore(MAX_CONCURRENT_JOBS)
PUBLIC_MODE = os.getenv("ATP_WEB_PUBLIC_MODE", "0").strip() == "1"
API_TOKEN = os.getenv("ATP_WEB_API_TOKEN", "").strip()
JOB_RETENTION_SECONDS = max(3600, int(os.getenv("ATP_WEB_JOB_RETENTION_HOURS", "24")) * 3600)
JOB_MAX_AGE_SECONDS = max(JOB_RETENTION_SECONDS, int(os.getenv("ATP_WEB_JOB_MAX_AGE_HOURS", "72")) * 3600)
UPLOAD_ROOT = JOB_ROOT / "upload_parts"
UPLOAD_ROOT.mkdir(parents=True, exist_ok=True)
UPLOAD_CHUNK_BYTES = max(1024 * 1024, min(16 * 1024 * 1024, int(os.getenv("ATP_WEB_UPLOAD_CHUNK_MB", "4")) * 1024 * 1024))
UPLOAD_RETENTION_SECONDS = max(3600, int(os.getenv("ATP_WEB_UPLOAD_RETENTION_HOURS", "24")) * 3600)
_UPLOAD_SALT_PATH = UPLOAD_ROOT / ".upload_salt"
try:
    salt_fd = os.open(_UPLOAD_SALT_PATH, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
    with os.fdopen(salt_fd, "w", encoding="ascii") as salt_file:
        salt_file.write(secrets.token_hex(32))
except FileExistsError:
    pass
UPLOAD_SALT = _UPLOAD_SALT_PATH.read_text(encoding="ascii").strip()
MIN_FREE_DISK_BYTES = max(512 * 1024**2, int(os.getenv("ATP_WEB_MIN_FREE_DISK_GB", "2")) * 1024**3)
if PUBLIC_MODE and len(API_TOKEN) < 32:
    raise RuntimeError("ATP_WEB_PUBLIC_MODE=1 memerlukan ATP_WEB_API_TOKEN minimal 32 karakter acak.")
try:
    pass
except OSError:
    pass

app = FastAPI(title="WORKBOOK GENERATOR", version=APP_VERSION,
              docs_url=None if PUBLIC_MODE else "/docs", redoc_url=None if PUBLIC_MODE else "/redoc",
              openapi_url=None if PUBLIC_MODE else "/openapi.json")
app.include_router(config_router, prefix="/api")
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")

# Diagnostic 422 handler: preserve FastAPI response contract while exposing the
# exact validation detail in the Termux server console/log (never logs uploads).
@app.exception_handler(HTTPException)
async def diagnostic_http_exception_handler(request: Request, exc: HTTPException):
    if exc.status_code == 422:
        logging.getLogger("atp.validation").error(
            "[API-422] method=%s path=%s detail=%s",
            request.method, request.url.path,
            json.dumps(exc.detail, ensure_ascii=False, default=str)
        )
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
        headers=exc.headers,
    )


_cleanup_guard = threading.Lock()
_last_cleanup_run = time.monotonic()

@app.middleware("http")
async def api_authentication(request, call_next):
    global _last_cleanup_run
    now_mono = time.monotonic()
    if now_mono - _last_cleanup_run >= 900 and _cleanup_guard.acquire(blocking=False):
        try:
            await run_in_threadpool(_cleanup_orphan_jobs)
            _last_cleanup_run = now_mono
        finally:
            _cleanup_guard.release()
    if PUBLIC_MODE:
        scheme = request.url.scheme
        if os.getenv("ATP_WEB_TRUST_PROXY", "0").strip() == "1":
            scheme = request.headers.get("x-forwarded-proto", scheme).split(",", 1)[0].strip().lower()
        if scheme != "https":
            return JSONResponse({"detail": "Mode publik hanya menerima HTTPS. Konfigurasikan TLS langsung atau reverse proxy tepercaya."}, status_code=426)
    if API_TOKEN and request.url.path.startswith("/api/") and request.url.path != "/api/auth/status":
        import hmac
        supplied = request.headers.get("authorization", "")
        token = supplied[7:].strip() if supplied.lower().startswith("bearer ") else ""
        if not token or not hmac.compare_digest(token, API_TOKEN):
            return JSONResponse({"detail": "Token akses tidak valid atau belum diisi."}, status_code=401)
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


@app.get("/api/auth/status")
def auth_status():
    return {"required": bool(API_TOKEN), "public_mode": PUBLIC_MODE}


def _acquire_global_job_lock():
    """Acquire one bounded heavy-job slot across all Uvicorn worker processes."""
    import fcntl
    for slot in range(MAX_CONCURRENT_JOBS):
        handle = (JOB_ROOT / f".job_slot_{slot}.lock").open("a+")
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return handle
        except BlockingIOError:
            handle.close()
    return None


def _release_global_job_lock(handle):
    if handle is None:
        return
    try:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except Exception:
        pass
    try: handle.close()
    except Exception: pass


def _storage_snapshot() -> dict:
    """Return bounded storage diagnostics without exposing file names."""
    import shutil
    total_bytes = 0
    active_sessions = 0
    now = time.time()
    for child in JOB_ROOT.iterdir():
        if not child.is_dir():
            continue
        try:
            if child.name.startswith("inventory_") and (child / "inventory_session.json").is_file():
                meta = _read_inventory_session(child)
                updated = float(meta.get("updated_at", meta.get("created_at", now)))
                created = float(meta.get("created_at", updated))
                if now - updated <= JOB_RETENTION_SECONDS and now - created <= JOB_MAX_AGE_SECONDS:
                    active_sessions += 1
            for root, dirs, files in os.walk(child):
                dirs[:] = [d for d in dirs if not (Path(root) / d).is_symlink()]
                for filename in files:
                    path = Path(root) / filename
                    try:
                        if not path.is_symlink():
                            total_bytes += path.stat().st_size
                    except OSError:
                        continue
        except OSError:
            continue
    usage = shutil.disk_usage(JOB_ROOT)
    def human_bytes(value: int) -> str:
        amount = float(max(0, value))
        for unit in ("B", "KB", "MB", "GB", "TB"):
            if amount < 1024 or unit == "TB":
                return f"{amount:.1f} {unit}" if unit != "B" else f"{int(amount)} B"
            amount /= 1024
        return f"{amount:.1f} TB"

    can_accept_upload = usage.free > MIN_FREE_DISK_BYTES
    warning_threshold = MIN_FREE_DISK_BYTES * 1.5
    if not can_accept_upload:
        storage_state = "full"
        storage_message = "Ruang kosong mencapai batas cadangan. Upload baru dihentikan."
    elif usage.free <= warning_threshold:
        storage_state = "low"
        storage_message = "Ruang penyimpanan menipis. Periksa dan bersihkan data proyek yang sudah tidak diperlukan."
    else:
        storage_state = "normal"
        storage_message = "Ruang penyimpanan tersedia."

    # Numeric fields are retained for backward compatibility. The `display`
    # object is intended for readable diagnostics and endpoint consumers.
    return {
        "free_bytes": usage.free, "total_bytes": usage.total,
        "staged_bytes": total_bytes, "active_sessions": active_sessions,
        "reserve_bytes": MIN_FREE_DISK_BYTES,
        "retention_seconds": JOB_RETENTION_SECONDS,
        "max_age_seconds": JOB_MAX_AGE_SECONDS,
        "can_accept_upload": can_accept_upload,
        "status": storage_state,
        "message": storage_message,
        "display": {
            "free_space": human_bytes(usage.free),
            "total_space": human_bytes(usage.total),
            "temporary_data": human_bytes(total_bytes),
            "reserve_space": human_bytes(MIN_FREE_DISK_BYTES),
            "active_sessions": active_sessions,
            "session_retention": f"{JOB_RETENTION_SECONDS // 3600} jam sejak aktivitas terakhir",
            "maximum_session_age": f"{JOB_MAX_AGE_SECONDS // 3600} jam",
            "upload_status": "Bisa menerima upload" if can_accept_upload else "Upload ditahan",
        },
    }


@app.get("/api/storage/status")
def storage_status():
    return _storage_snapshot()


def _cleanup_orphan_jobs():
    import shutil, time
    for child in JOB_ROOT.iterdir():
        if child.name.startswith(".job_slot_") or not child.is_dir():
            continue
        try:
            if child == UPLOAD_ROOT:
                upload_cutoff = time.time() - UPLOAD_RETENTION_SECONDS
                for upload_dir in child.iterdir():
                    if upload_dir.is_dir() and upload_dir.stat().st_mtime < upload_cutoff:
                        shutil.rmtree(upload_dir, ignore_errors=True)
                continue
            meta = {}
            if child.name.startswith("inventory_") and (child / "inventory_session.json").is_file():
                try: meta = json.loads((child / "inventory_session.json").read_text(encoding="utf-8"))
                except Exception: meta = {}
            created = float(meta.get("created_at", child.stat().st_mtime)) if meta else child.stat().st_mtime
            updated = float(meta.get("updated_at", created)) if meta else child.stat().st_mtime
            if time.time() - updated > JOB_RETENTION_SECONDS or time.time() - created > JOB_MAX_AGE_SECONDS:
                shutil.rmtree(child, ignore_errors=True)
        except OSError:
            continue


_cleanup_orphan_jobs()

def _retention_sweeper(stop_event: threading.Event):
    while not stop_event.wait(900):
        try: _cleanup_orphan_jobs()
        except Exception: pass

@app.get("/", response_class=HTMLResponse)
def index():
    return (Path(__file__).parent / "static" / "index.html").read_text(encoding="utf-8")

@app.get("/api/health")
def health():
    return {"status":"ok", "web_version":APP_VERSION, "core_version":"0.12.0", "engine":"server-side", "max_concurrent_jobs":MAX_CONCURRENT_JOBS, "upload_chunk_bytes":UPLOAD_CHUNK_BYTES, "idle_retention_seconds":JOB_RETENTION_SECONDS, "max_job_age_seconds":JOB_MAX_AGE_SECONDS}

def _validated_site_identity(payload: dict) -> dict:
    configuration = payload.get("configuration") or {}
    identity = payload.get("site_identity") or (configuration.get("site_identity") if isinstance(configuration, dict) else None) or {}
    if not isinstance(identity, dict):
        raise ValueError("Identitas proyek harus berupa object")
    required = {"region": "Region", "olt_name": "OLT Name", "cluster_name": "Cluster Name", "cluster_id": "Cluster ID"}
    missing = [label for key, label in required.items() if not str(identity.get(key) or "").strip()]
    if missing:
        raise ValueError("Identitas proyek wajib diisi: " + ", ".join(missing))
    return identity

@app.post("/api/project/validate")
def validate_project(payload: dict):
    try:
        config = parse_configuration(payload.get("configuration", {}))
        identity = _validated_site_identity(payload)
        jobs = payload.get("jobs") or []
        if not jobs: raise ValueError("Pilih minimal satu workflow")
        allowed = {"pole","fdt","fat_line","before_splitter","after_splitter","opm","opm_fat","punchlist"}
        for job in jobs:
            if job.get("workflow") not in allowed: raise ValueError(f"Workflow tidak dikenal: {job.get('workflow')}")
            if not isinstance(job.get("spec", {}), dict): raise ValueError("Spec workflow harus berupa object JSON")
        return {"valid":True,"workflow_count":len(jobs),"identity":identity}
    except (TypeError, ValueError, ConfigValidationError) as exc:
        raise HTTPException(422, str(exc)) from exc

@app.post("/api/upload/init")
async def init_resumable_upload(payload: dict):
    """Create or resume a per-file upload. Chunks are durable on disk."""
    name = str(payload.get("filename") or "upload.bin").replace("\\", "/").split("/")[-1]
    size = int(payload.get("size") or 0)
    client_key = str(payload.get("client_key") or "")
    if not name or name in {".", ".."} or len(name) > 240 or "\x00" in name or size <= 0 or size > MAX_UPLOAD_BYTES:
        raise HTTPException(422, "Nama atau ukuran file upload tidak valid")
    if not client_key or len(client_key) > 512:
        raise HTTPException(422, "Identitas upload tidak valid")
    client_key_hash = hashlib.sha256(client_key.encode("utf-8")).hexdigest()
    # Stable opaque ID avoids an O(number_of_uploads) directory scan for each
    # file when a user selects thousands of sources. Only the hash is persisted.
    upload_id = hashlib.sha256((UPLOAD_SALT + client_key_hash + str(size)).encode("utf-8")).hexdigest()[:32]
    folder = UPLOAD_ROOT / upload_id
    import shutil, fcntl
    capacity_lock = (UPLOAD_ROOT / ".capacity.lock").open("a+")
    try:
        fcntl.flock(capacity_lock.fileno(), fcntl.LOCK_EX)
        if folder.is_dir() and (folder / "upload.json").is_file():
            try: meta = json.loads((folder / "upload.json").read_text(encoding="utf-8"))
            except Exception: meta = {}
            if meta.get("client_key_hash") == client_key_hash and meta.get("size") == size:
                received = sorted(int(p.stem) for p in (folder / "chunks").glob("*.part")) if not meta.get("completed") else []
                return {"upload_id":upload_id,"chunk_size":UPLOAD_CHUNK_BYTES,"received_chunks":received,"resumed":True,"completed":bool(meta.get("completed"))}
            raise HTTPException(409, "Identitas upload bertabrakan; muat ulang halaman dan coba kembali.")
        # Chunks and the atomically assembled final file coexist briefly.
        if shutil.disk_usage(JOB_ROOT).free - (2 * size) < MIN_FREE_DISK_BYTES:
            raise HTTPException(507, "Ruang penyimpanan server tidak cukup untuk upload dan finalisasi file dengan cadangan disk yang aman.")
        (folder / "chunks").mkdir(parents=True)
        meta = {"upload_id":upload_id,"filename":name,"size":size,"client_key_hash":client_key_hash,"created_at":time.time(),"completed":False}
        (folder / "upload.json").write_text(json.dumps(meta), encoding="utf-8")
        return {"upload_id":upload_id,"chunk_size":UPLOAD_CHUNK_BYTES,"received_chunks":[],"resumed":False,"completed":False}
    finally:
        try: fcntl.flock(capacity_lock.fileno(), fcntl.LOCK_UN)
        finally: capacity_lock.close()


@app.put("/api/upload/{upload_id}/chunk/{chunk_index}")
async def put_upload_chunk(upload_id: str, chunk_index: int, request: Request):
    if not re.fullmatch(r"[a-f0-9]{32}", upload_id) or chunk_index < 0:
        raise HTTPException(404, "Upload tidak ditemukan")
    folder = UPLOAD_ROOT / upload_id
    try: meta = json.loads((folder / "upload.json").read_text(encoding="utf-8"))
    except Exception: raise HTTPException(404, "Upload tidak ditemukan")
    if meta.get("completed"): return {"received":True,"already_completed":True}
    count = (int(meta["size"]) + UPLOAD_CHUNK_BYTES - 1) // UPLOAD_CHUNK_BYTES
    if chunk_index >= count: raise HTTPException(416, "Nomor chunk di luar rentang")
    body = await request.body()
    expected = min(UPLOAD_CHUNK_BYTES, int(meta["size"]) - chunk_index * UPLOAD_CHUNK_BYTES)
    if len(body) != expected: raise HTTPException(422, f"Ukuran chunk tidak sesuai; diharapkan {expected} byte")
    import shutil
    if shutil.disk_usage(JOB_ROOT).free - len(body) < MIN_FREE_DISK_BYTES:
        raise HTTPException(507, "Upload dijeda karena ruang disk mendekati batas cadangan. Bebaskan ruang lalu ulangi chunk ini.")
    target = folder / "chunks" / f"{chunk_index:08d}.part"
    temp = target.with_suffix(".tmp")
    temp.write_bytes(body); os.replace(temp, target)
    os.utime(folder, None)
    return {"received":True,"chunk_index":chunk_index,"bytes":len(body)}


@app.post("/api/upload/{upload_id}/complete")
async def complete_resumable_upload(upload_id: str):
    if not re.fullmatch(r"[a-f0-9]{32}", upload_id): raise HTTPException(404, "Upload tidak ditemukan")
    folder = UPLOAD_ROOT / upload_id
    try: meta = json.loads((folder / "upload.json").read_text(encoding="utf-8"))
    except Exception: raise HTTPException(404, "Upload tidak ditemukan")
    if meta.get("completed"):
        return {"upload_id":upload_id,"filename":meta["filename"],"size":meta["size"],"sha256":meta["sha256"]}
    count = (int(meta["size"]) + UPLOAD_CHUNK_BYTES - 1) // UPLOAD_CHUNK_BYTES
    parts = [folder / "chunks" / f"{i:08d}.part" for i in range(count)]
    if any(not part.is_file() for part in parts):
        missing = [i for i, part in enumerate(parts) if not part.is_file()]
        raise HTTPException(409, {"message":"Upload belum lengkap","missing_chunks":missing[:100]})
    import hashlib, shutil
    if shutil.disk_usage(JOB_ROOT).free - int(meta["size"]) < MIN_FREE_DISK_BYTES:
        raise HTTPException(507, "Ruang disk tidak cukup untuk merakit file upload. Chunk yang sudah diterima tetap disimpan; bebaskan ruang lalu ulangi finalisasi.")
    target = folder / meta["filename"]
    digest = hashlib.sha256()
    total = 0
    with target.open("wb") as out:
        for part in parts:
            with part.open("rb") as src:
                while block := src.read(1024 * 1024):
                    out.write(block); digest.update(block); total += len(block)
    if total != int(meta["size"]):
        target.unlink(missing_ok=True); raise HTTPException(422, "Ukuran file hasil perakitan tidak cocok")
    meta.update({"completed":True,"sha256":digest.hexdigest(),"completed_at":time.time()})
    (folder / "upload.json").write_text(json.dumps(meta), encoding="utf-8")
    import shutil
    shutil.rmtree(folder / "chunks", ignore_errors=True)
    os.utime(folder, None)
    return {"upload_id":upload_id,"filename":meta["filename"],"size":total,"sha256":meta["sha256"]}


def _inventory_progress_path(progress_id: str) -> Path:
    return JOB_ROOT / f".inventory_progress_{progress_id}.json"


def _write_inventory_progress(progress_id: str, state: dict) -> None:
    if not re.fullmatch(r"[a-f0-9]{32}", progress_id):
        return
    path = _inventory_progress_path(progress_id)
    temp = JOB_ROOT / f".inventory_progress_{progress_id}.{uuid.uuid4().hex}.tmp"
    state = {**state, "progress_id": progress_id, "updated_at": time.time()}
    temp.write_text(json.dumps(state, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(temp, path)


@app.get("/api/inventory/progress/{progress_id}")
def get_inventory_progress(progress_id: str):
    if not re.fullmatch(r"[a-f0-9]{32}", progress_id):
        raise HTTPException(404, "ID progres inventaris tidak valid.")
    path = _inventory_progress_path(progress_id)
    if not path.is_file():
        raise HTTPException(404, "Progres inventaris belum tersedia.")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise HTTPException(503, "Progres inventaris sedang diperbarui.")


@app.post("/api/inventory/preview-upload")
async def preview_inventory_from_uploads(payload: dict):
    workflow = str(payload.get("workflow") or "")
    upload_ids = payload.get("upload_ids") or []
    corrections = payload.get("corrections") or {}
    precompressed_files = payload.get("precompressed_files") or []
    progress_id = str(payload.get("progress_id") or "")
    if progress_id and not re.fullmatch(r"[a-f0-9]{32}", progress_id):
        raise HTTPException(422, "ID progres inventaris tidak valid")
    if not isinstance(precompressed_files, list) or any(not isinstance(x, str) or "::" not in x for x in precompressed_files):
        raise HTTPException(422, "Metadata foto terkompresi tidak valid")
    if not isinstance(upload_ids, list) or not upload_ids or len(upload_ids) > MAX_FILES:
        raise HTTPException(422, "Daftar upload tidak valid")
    if not isinstance(corrections, dict): raise HTTPException(422, "Koreksi harus berupa object")
    from atp_core.models import Workflow
    try: workflow_enum = Workflow.OPM if workflow == "opm_fat" else Workflow(workflow)
    except ValueError as exc: raise HTTPException(422, f"Workflow tidak dikenal: {workflow}") from exc
    _cleanup_orphan_jobs()
    if JOB_SEMAPHORE.locked(): raise HTTPException(503, "Server sedang sibuk. Coba kembali beberapa saat lagi.", headers={"Retry-After":"15"})
    await JOB_SEMAPHORE.acquire(); global_lock = _acquire_global_job_lock()
    if global_lock is None:
        JOB_SEMAPHORE.release(); raise HTTPException(503, "Kapasitas pemrosesan penuh. Coba kembali beberapa saat lagi.", headers={"Retry-After":"15"})
    workdir = JOB_ROOT / ("inventory_" + uuid.uuid4().hex)
    try:
        workdir.mkdir(parents=True)
        import shutil
        sources=[]; total_bytes=0; digest_targets={}
        for i, upload_id in enumerate(upload_ids, 1):
            if not isinstance(upload_id, str) or not re.fullmatch(r"[a-f0-9]{32}", upload_id): raise HTTPException(422, "ID upload tidak valid")
            folder=UPLOAD_ROOT / upload_id
            meta=json.loads((folder / "upload.json").read_text(encoding="utf-8"))
            if not meta.get("completed"): raise HTTPException(409, f"Upload {meta.get('filename')} belum lengkap")
            source=folder / meta["filename"]
            if not source.is_file(): raise HTTPException(410, "File upload tidak tersedia")
            total_bytes += source.stat().st_size
            if total_bytes > MAX_UPLOAD_BYTES: raise HTTPException(413, "Total upload melebihi batas server")
            import shutil
            if shutil.disk_usage(JOB_ROOT).free - source.stat().st_size < MIN_FREE_DISK_BYTES:
                raise HTTPException(507, "Penyimpanan hampir penuh. Sesi foto yang masih berlaku tidak akan dihapus otomatis. Hapus/unduh proyek lama atau kosongkan ruang, lalu ulangi pemeriksaan; upload yang sudah selesai akan dipertahankan sementara.")
            target=workdir / f"{i:05d}_{meta['filename']}"
            digest=str(meta.get("sha256") or "")
            if digest and digest in digest_targets:
                try: os.link(digest_targets[digest], target)
                except OSError: shutil.copyfile(source, target)
            else:
                shutil.copyfile(source,target)
                if digest: digest_targets[digest]=target
            sources.append(str(target))
        engine=ATPService(EngineConfig())
        if progress_id:
            _write_inventory_progress(progress_id, {"status":"running", "stage_id":"zip_inspection", "stage_label":"Mengekstrak ZIP dan memeriksa struktur", "percent":None, "message":"Membaca struktur arsip dan menyiapkan seluruh file untuk pemindaian."})
        def inventory_scan_progress(stage, done, total, filename):
            percent = int(done * 100 / max(1, total)) if total else None
            if stage == "zip_extract":
                label = "Mengekstrak isi ZIP"
                message = f"Mengekstrak entri {done}/{total}: {filename}"
                stage_id = "zip_extract"
            else:
                label = "Memindai foto dan membaca metadata"
                message = f"Memeriksa file {done}/{total}: {filename}"
                stage_id = "photo_scan"
            _write_inventory_progress(progress_id, {"status":"running", "stage_id":stage_id, "stage_label":label, "percent":percent, "message":message, "completed_files":done, "total_files":total})
        result=await run_in_threadpool(engine.preview_photo_inventory,sources,workflow_enum,corrections, include_thumbnails=False, progress_callback=inventory_scan_progress if progress_id else None)
        session_id=uuid.uuid4().hex
        stored=dict(result); stored["items"]=[{k:v for k,v in item.items() if k != "thumbnail_data_url"} for item in result.get("items",[])]
        now=time.time()
        metadata={"session_id":session_id,"workflow":workflow,"sources":[Path(x).name for x in sources],"source_aliases":[Path(x).name for x in sources],"corrections":corrections,"precompressed_files":precompressed_files,"created_at":now,"updated_at":now,"result":stored,"upload_sha256":[json.loads((UPLOAD_ROOT / uid / "upload.json").read_text()).get("sha256") for uid in upload_ids]}
        (workdir / "inventory_session.json").write_text(json.dumps(metadata,ensure_ascii=False),encoding="utf-8")
        result["session_id"]=session_id; result["session_expires_in"]=JOB_RETENTION_SECONDS; result["precompressed_files"]=precompressed_files
        if progress_id:
            _write_inventory_progress(progress_id, {"status":"completed", "stage_id":"inventory_complete", "stage_label":"Inventaris selesai diperiksa", "percent":100, "message":f"{result['total_photos']} foto ditemukan · {result['ready']} siap · {result['needs_review']} perlu ditinjau."})
        result["items"]=[{k:v for k,v in item.items() if k != "thumbnail_data_url"} | {"thumbnail_url":f"/api/inventory/session/{session_id}/photo?variant=thumb&path="+__import__('urllib.parse').parse.quote(item.get("relative_path", ""),safe="")} for item in result.get("items",[])]
        # Upload staging is no longer needed after durable job staging.
        import shutil
        for uid in upload_ids: shutil.rmtree(UPLOAD_ROOT / uid,ignore_errors=True)
        return result
    except HTTPException as exc:
        if progress_id:
            _write_inventory_progress(progress_id, {"status":"failed", "stage_id":"inventory_failed", "stage_label":"Pemeriksaan gagal", "percent":None, "message":str(exc.detail)})
        raise
    except Exception as exc:
        if progress_id:
            _write_inventory_progress(progress_id, {"status":"failed", "stage_id":"inventory_failed", "stage_label":"Pemeriksaan gagal", "percent":None, "message":str(exc)})
        import traceback; raise HTTPException(422,f"Inventaris gagal diproses: {exc}\n{traceback.format_exc()}") from exc
    finally:
        if not (workdir / "inventory_session.json").exists(): _cleanup(workdir)
        _release_global_job_lock(global_lock); JOB_SEMAPHORE.release()


@app.get("/api/inventory/session/{session_id}")
async def restore_inventory_session(session_id: str):
    if not re.fullmatch(r"[a-f0-9]{32}", session_id): raise HTTPException(404,"Sesi tidak ditemukan")
    workdir = next((p for p in JOB_ROOT.glob("inventory_*") if p.is_dir() and _read_inventory_session(p).get("session_id")==session_id),None)
    if workdir is None: raise HTTPException(404,"Sesi tidak ditemukan atau sudah kedaluwarsa")
    meta=_read_inventory_session(workdir); now=time.time(); created=float(meta.get("created_at",now)); updated=float(meta.get("updated_at",created))
    if now-updated>JOB_RETENTION_SECONDS or now-created>JOB_MAX_AGE_SECONDS:
        _cleanup(workdir); raise HTTPException(410,"Sesi inventaris sudah kedaluwarsa")
    sources=meta.get("sources",[])
    if not sources or any(not (workdir/name).is_file() for name in sources): raise HTTPException(410,"Sumber foto sesi tidak tersedia")
    meta["updated_at"]=now; (workdir/"inventory_session.json").write_text(json.dumps(meta,ensure_ascii=False),encoding="utf-8"); os.utime(workdir,None)
    result=dict(meta.get("result") or {}); result["session_id"]=session_id; result["session_expires_in"]=JOB_RETENTION_SECONDS; result["corrections"]=meta.get("corrections", {}); result["precompressed_files"]=meta.get("precompressed_files", [])
    result["items"]=[{**item,"thumbnail_url":f"/api/inventory/session/{session_id}/photo?variant=thumb&path="+__import__('urllib.parse').parse.quote(item.get("relative_path", ""),safe="")} for item in result.get("items",[])]
    return result



def _find_zip_member_flexible(zf: zipfile.ZipFile, alias: str, rel: str):
    raw_alias = str(alias)
    clean_stem = re.sub(r"^\d+_", "", Path(raw_alias).stem)
    rel_norm = rel.replace("\\", "/")
    cands = []
    if rel_norm.startswith(raw_alias + "/"):
        cands.append(rel_norm[len(raw_alias) + 1:])
    if clean_stem and rel_norm.startswith(clean_stem + "/"):
        cands.append(rel_norm[len(clean_stem) + 1:])
    cands.append(rel_norm)
    names = zf.namelist()
    norm_map = {n.replace("\\", "/"): n for n in names}
    for c in cands:
        if c in norm_map:
            return norm_map[c]
    rel_suffix = "/" + rel_norm.lstrip("/")
    for n_norm, n_orig in norm_map.items():
        if n_norm == rel_norm or n_norm.endswith(rel_suffix) or rel_norm.endswith("/" + n_norm):
            return n_orig
    return None

@app.get("/api/inventory/session/{session_id}/photo")
def inventory_session_photo(session_id: str, path: str, variant: str = "original"):
    if not re.fullmatch(r"[a-f0-9]{32}",session_id): raise HTTPException(404,"Sesi tidak ditemukan")
    # FastAPI has already URL-decoded query parameters; do not decode twice.
    rel=path.replace("\\","/")
    if rel.startswith("/") or ".." in Path(rel).parts: raise HTTPException(400,"Path foto tidak valid")
    workdir=next((p for p in JOB_ROOT.glob("inventory_*") if p.is_dir() and _read_inventory_session(p).get("session_id")==session_id),None)
    if workdir is None: raise HTTPException(404,"Sesi tidak ditemukan")
    meta=_read_inventory_session(workdir)
    now=time.time()
    if now-float(meta.get("updated_at",meta.get("created_at",now)))>JOB_RETENTION_SECONDS or now-float(meta.get("created_at",now))>JOB_MAX_AGE_SECONDS:
        _cleanup(workdir); raise HTTPException(410,"Sesi inventaris sudah kedaluwarsa")
    if now-float(meta.get("updated_at",now))>300:
        meta["updated_at"]=now
        (workdir/"inventory_session.json").write_text(json.dumps(meta,ensure_ascii=False),encoding="utf-8")
        os.utime(workdir,None)
    source_bytes=None; source_path=None; filename=Path(rel).name
    aliases=meta.get("source_aliases", meta.get("sources", []))
    for stored_name, alias in zip(meta.get("sources", []), aliases):
        stored=workdir/stored_name
        if not stored.is_file(): continue
        if stored.suffix.casefold()==".zip":
            raw_alias = str(alias)
            clean_stem = re.sub(r"^\d+_", "", Path(raw_alias).stem)
            candidate_members = []
            if rel.startswith(raw_alias + "/"):
                candidate_members.append(rel[len(raw_alias)+1:])
            if clean_stem and rel.startswith(clean_stem + "/"):
                candidate_members.append(rel[len(clean_stem)+1:])
            candidate_members.append(rel)
            try:
                with zipfile.ZipFile(stored) as zf:
                    names = zf.namelist()
                    norm_map = {n.replace("\\", "/"): n for n in names}
                    hit = None
                    for cand in candidate_members:
                        if cand in norm_map:
                            hit = norm_map[cand]; break
                    if hit is None:
                        rel_suffix = "/" + rel.lstrip("/")
                        for n_norm, n_orig in norm_map.items():
                            if n_norm == rel or n_norm.endswith(rel_suffix) or rel.endswith("/" + n_norm):
                                hit = n_orig; break
                    if hit is not None:
                        info = zf.getinfo(hit)
                        if info.file_size > 100*1024*1024: raise HTTPException(413,"Foto terlalu besar untuk preview")
                        source_bytes = zf.read(info); filename = Path(hit).name
                        break
            except zipfile.BadZipFile:
                raise HTTPException(422,"Arsip sumber rusak")
        elif rel in {str(alias), stored.name, stored_name, Path(str(alias)).name}:
            source_path=stored; filename=str(alias); break
    if source_path is not None:
        media=__import__('mimetypes').guess_type(filename)[0] or "application/octet-stream"
        if variant=="thumb":
            from PIL import Image,ImageOps
            import io
            try:
                with Image.open(source_path) as im:
                    from PIL import ImageFile; ImageFile.LOAD_TRUNCATED_IMAGES=True; im=_safe_exif_transpose(im).convert("RGB"); im.thumbnail((240,180)); out=io.BytesIO(); im.save(out,"JPEG",quality=70); return Response(out.getvalue(),media_type="image/jpeg",headers={"Cache-Control":"private, max-age=300"})
            except Exception: raise HTTPException(415,"Foto tidak dapat ditampilkan")
        else: return FileResponse(source_path,media_type=media,headers={"Cache-Control":"private, max-age=300"})
    if source_bytes is None: raise HTTPException(404,"Foto tidak ditemukan dalam sesi")
    if variant=="thumb":
        from PIL import Image,ImageOps
        import io
        try:
            with Image.open(io.BytesIO(source_bytes)) as im:
                im=_safe_exif_transpose(im).convert("RGB"); im.thumbnail((240,180)); out=io.BytesIO(); im.save(out,"JPEG",quality=70,optimize=True); source_bytes=out.getvalue()
        except Exception: raise HTTPException(415,"Foto tidak dapat ditampilkan")
        media="image/jpeg"
    else: media=__import__('mimetypes').guess_type(filename)[0] or "application/octet-stream"
    return Response(source_bytes,media_type=media,headers={"Cache-Control":"private, max-age=300"})


@app.post("/api/inventory/preview")
async def preview_inventory(
    workflow: str = Form(...),
    files: list[UploadFile] = File(...),
    corrections: str = Form("{}"),
):
    """Upload a workflow's photo sources and return a correctable inventory."""
    from atp_core.models import Workflow
    try:
        workflow_enum = Workflow.OPM if workflow == "opm_fat" else Workflow(workflow)
    except ValueError as exc:
        raise HTTPException(422, f"Workflow tidak dikenal: {workflow}") from exc
    if not files:
        raise HTTPException(422, "Pilih minimal satu foto atau ZIP")
    _cleanup_orphan_jobs()
    if len(files) > MAX_FILES:
        raise HTTPException(413, f"Maksimal {MAX_FILES} berkas per permintaan")
    try:
        correction_map = json.loads(corrections or "{}")
        if not isinstance(correction_map, dict):
            raise ValueError("Koreksi harus berupa object JSON")
    except (json.JSONDecodeError, ValueError) as exc:
        raise HTTPException(422, f"Format koreksi tidak valid: {exc}") from exc
    if JOB_SEMAPHORE.locked():
        raise HTTPException(503, "Server sedang memproses proyek lain. Coba beberapa saat lagi.", headers={"Retry-After":"15"})
    await JOB_SEMAPHORE.acquire()
    global_lock = _acquire_global_job_lock()
    if global_lock is None:
        JOB_SEMAPHORE.release()
        raise HTTPException(503, "Server sedang memproses job pada worker lain. Coba beberapa saat lagi.", headers={"Retry-After":"15"})
    workdir = JOB_ROOT / ("inventory_" + uuid.uuid4().hex)
    total_bytes = 0
    try:
        workdir.mkdir(parents=True, exist_ok=False)
        try: os.chmod(workdir, 0o777)
        except OSError: pass
        sources = []
        for index, upload in enumerate(files, 1):
            raw_name = (upload.filename or "upload.bin").replace("\\", "/").split("/")[-1]
            if not raw_name or raw_name in {".", ".."}:
                raise HTTPException(422, "Nama file upload tidak valid")
            target = workdir / f"{index:05d}_{raw_name}"
            with target.open("xb") as output:
                while True:
                    chunk = await upload.read(1024 * 1024)
                    if not chunk:
                        break
                    total_bytes += len(chunk)
                    if total_bytes > MAX_UPLOAD_BYTES:
                        raise HTTPException(413, f"Total upload melebihi batas {MAX_UPLOAD_BYTES} byte")
                    output.write(chunk)
            sources.append(str(target))
            await upload.close()
        engine = ATPService(EngineConfig())
        result = await run_in_threadpool(engine.preview_photo_inventory, sources, workflow_enum, correction_map, include_thumbnails=False)
        result["upload_file_count"] = len(files)
        result["upload_bytes"] = total_bytes
        session_id = uuid.uuid4().hex
        stored_result = dict(result)
        stored_result["items"] = [{k: v for k, v in item.items() if k != "thumbnail_data_url"}
                                   for item in result.get("items", [])]
        metadata = {"session_id": session_id, "workflow": workflow, "sources": [Path(x).name for x in sources],
                    "source_aliases": [Path(x).name for x in sources],
                    "corrections": correction_map, "created_at": time.time(), "updated_at": time.time(),
                    "result": stored_result}
        (workdir / "inventory_session.json").write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
        result["session_id"] = session_id
        result["session_expires_in"] = JOB_RETENTION_SECONDS
        result["items"] = [{k:v for k,v in item.items() if k != "thumbnail_data_url"} | {"thumbnail_url": f"/api/inventory/session/{session_id}/photo?variant=thumb&path=" + __import__('urllib.parse').parse.quote(item.get("relative_path", ""), safe="")} for item in result.get("items", [])]
        return result
    except HTTPException:
        raise
    except (ValueError, OSError, zipfile.BadZipFile) as exc:
        raise HTTPException(422, str(exc)) from exc
    finally:
        # Successful inventory sessions stay in private staging so corrections
        # can be applied without uploading the original archive again. The
        # normal retention sweeper removes expired sessions.
        if not (workdir / "inventory_session.json").exists():
            _cleanup(workdir)
        _release_global_job_lock(global_lock)
        JOB_SEMAPHORE.release()


def _inventory_result_without_excluded(result: dict, excluded_paths: set[str]) -> dict:
    if not excluded_paths:
        return result
    result = dict(result)
    items = [item for item in (result.get("items") or []) if item.get("relative_path") not in excluded_paths]
    result["items"] = items
    result["total_photos"] = len(items)
    result["ready"] = sum(1 for item in items if item.get("state") == "READY")
    result["needs_review"] = sum(1 for item in items if item.get("state") != "READY")
    result["all_accounted_for"] = True
    result["excluded_by_user"] = len(excluded_paths)
    return result


def _read_inventory_photo_bytes(metadata: dict, workdir: Path, source_path: str) -> tuple[bytes, str]:
    rel = str(source_path or "").replace("\\", "/")
    if rel.startswith("/") or ".." in Path(rel).parts:
        raise HTTPException(400, "Path foto tidak valid")
    aliases = metadata.get("source_aliases", metadata.get("sources", []))
    for stored_name, alias in zip(metadata.get("sources", []), aliases):
        stored = workdir / stored_name
        if not stored.is_file():
            continue
        if stored.suffix.casefold() == ".zip":
            try:
                with zipfile.ZipFile(stored) as zf:
                    hit = _find_zip_member_flexible(zf, str(alias), rel)
                    if hit is not None:
                        info = zf.getinfo(hit)
                        if info.file_size > 100 * 1024 * 1024:
                            raise HTTPException(413, "Foto terlalu besar")
                        return zf.read(info), Path(hit).name
            except zipfile.BadZipFile:
                raise HTTPException(422, "Arsip sumber rusak")
        elif rel in {str(alias), stored.name, stored_name, Path(str(alias)).name}:
            return stored.read_bytes(), Path(str(alias)).name
    raise HTTPException(404, "Foto sumber tidak ditemukan dalam sesi")

def _merge_inventory_corrections(existing: dict, incoming: dict) -> dict:
    """Merge per-photo correction deltas without losing previously saved fields."""
    if not isinstance(existing, dict) or not isinstance(incoming, dict):
        raise ValueError("Koreksi inventaris harus berupa object")
    merged = {str(path): dict(fields) for path, fields in existing.items() if isinstance(fields, dict)}
    for path, fields in incoming.items():
        if not isinstance(fields, dict):
            raise ValueError(f"Koreksi foto {path} harus berupa object")
        merged.setdefault(str(path), {}).update(fields)
    return merged


@app.post("/api/inventory/session/{session_id}/corrections")
async def correct_inventory_session(session_id: str, payload: dict):
    if not re.fullmatch(r"[a-f0-9]{32}", session_id):
        raise HTTPException(404, "Sesi inventaris tidak ditemukan")
    workdir = JOB_ROOT / f"inventory_{session_id}"
    # Session directory names are generated independently; resolve by metadata
    # so clients cannot supply arbitrary filesystem paths.
    if not workdir.is_dir():
        matches = [p for p in JOB_ROOT.glob("inventory_*") if p.is_dir() and (p / "inventory_session.json").is_file()]
        workdir = next((p for p in matches if _read_inventory_session(p).get("session_id") == session_id), None)
    if workdir is None or not workdir.is_dir():
        raise HTTPException(404, "Sesi inventaris tidak ditemukan atau sudah kedaluwarsa")
    try:
        metadata = _read_inventory_session(workdir)
        if metadata.get("session_id") != session_id:
            raise HTTPException(404, "Sesi inventaris tidak ditemukan")
        now = time.time()
        if now - float(metadata.get("updated_at", metadata.get("created_at", 0))) > JOB_RETENTION_SECONDS or now - float(metadata.get("created_at", now)) > JOB_MAX_AGE_SECONDS:
            _cleanup(workdir)
            raise HTTPException(410, "Sesi inventaris sudah kedaluwarsa")
        incoming_corrections = payload.get("corrections", {})
        if not isinstance(incoming_corrections, dict):
            raise HTTPException(422, "Koreksi harus berupa object")
        # The browser submits only the current edit delta. Merge it into the
        # persisted map so saving a later FAT Line status/group edit cannot
        # discard corrections saved in an earlier pass.
        corrections = _merge_inventory_corrections(
            metadata.get("corrections", {}), incoming_corrections
        )
        sources = [str(workdir / name) for name in metadata.get("sources", [])]
        if not sources or any(not Path(x).is_file() for x in sources):
            raise HTTPException(410, "Sumber foto sesi tidak tersedia")
        from atp_core.models import Workflow
        workflow_enum = Workflow.OPM if metadata["workflow"] == "opm_fat" else Workflow(metadata["workflow"])
        if JOB_SEMAPHORE.locked():
            raise HTTPException(503, "Server sedang memproses proyek lain. Coba beberapa saat lagi.", headers={"Retry-After":"15"})
        await JOB_SEMAPHORE.acquire()
        global_lock = _acquire_global_job_lock()
        if global_lock is None:
            JOB_SEMAPHORE.release()
            raise HTTPException(503, "Server sedang memproses job pada worker lain. Coba beberapa saat lagi.", headers={"Retry-After":"15"})
        try:
            engine = ATPService(EngineConfig())
            result = await run_in_threadpool(engine.preview_photo_inventory, sources, workflow_enum, corrections, include_thumbnails=False)
            excluded = set(metadata.get("excluded_paths", []))
            result = _inventory_result_without_excluded(result, excluded)
            lineage = metadata.get("duplicate_lineage", {})
            for item in result.get("items", []):
                if item.get("relative_path") in lineage:
                    item["duplicate_of"] = lineage[item["relative_path"]].get("source_path")
                    item["duplicate_target_group"] = lineage[item["relative_path"]].get("target_group")
            result["session_id"] = session_id
            result["session_expires_in"] = JOB_RETENTION_SECONDS
            metadata["corrections"] = corrections
            stored_result = dict(result)
            stored_result["items"] = [{k: v for k, v in item.items() if k != "thumbnail_data_url"}
                                       for item in result.get("items", [])]
            metadata["result"] = stored_result
            metadata["updated_at"] = time.time()
            (workdir / "inventory_session.json").write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
            os.utime(workdir, None)
            result["corrections"] = corrections
            result["items"] = [{k:v for k,v in item.items() if k != "thumbnail_data_url"} | {"thumbnail_url":f"/api/inventory/session/{session_id}/photo?variant=thumb&path="+__import__('urllib.parse').parse.quote(item.get("relative_path", ""),safe="")} for item in result.get("items", [])]
            return result
        finally:
            _release_global_job_lock(global_lock)
            JOB_SEMAPHORE.release()
    except HTTPException:
        raise
    except (ValueError, OSError, KeyError, json.JSONDecodeError) as exc:
        raise HTTPException(422, f"Koreksi inventaris gagal: {exc}") from exc


@app.post("/api/inventory/session/{session_id}/photos/delete")
async def delete_inventory_photos(session_id: str, payload: dict):
    if not re.fullmatch(r"[a-f0-9]{32}", session_id):
        raise HTTPException(404, "Sesi inventaris tidak ditemukan")
    workdir = next((p for p in JOB_ROOT.glob("inventory_*") if p.is_dir() and _read_inventory_session(p).get("session_id") == session_id), None)
    if workdir is None:
        raise HTTPException(404, "Sesi inventaris tidak ditemukan atau kedaluwarsa")
    metadata = _read_inventory_session(workdir)
    paths = payload.get("paths") or []
    if not isinstance(paths, list) or not paths or any(not isinstance(x, str) for x in paths):
        raise HTTPException(422, "Pilih minimal satu foto yang akan dihapus.")
    current = {item.get("relative_path") for item in (metadata.get("result") or {}).get("items", [])}
    if any(path not in current for path in paths):
        raise HTTPException(404, "Sebagian foto yang dipilih tidak ditemukan pada inventaris aktif.")
    metadata["excluded_paths"] = sorted(set(metadata.get("excluded_paths", [])) | set(paths))
    sources = [str(workdir / name) for name in metadata.get("sources", [])]
    from atp_core.models import Workflow
    workflow_enum = Workflow.OPM if metadata["workflow"] == "opm_fat" else Workflow(metadata["workflow"])
    if JOB_SEMAPHORE.locked():
        raise HTTPException(503, "Server sedang sibuk. Coba kembali beberapa saat lagi.", headers={"Retry-After":"10"})
    await JOB_SEMAPHORE.acquire(); global_lock = _acquire_global_job_lock()
    if global_lock is None:
        JOB_SEMAPHORE.release(); raise HTTPException(503, "Kapasitas pemrosesan penuh.", headers={"Retry-After":"10"})
    try:
        engine = ATPService(EngineConfig())
        result = await run_in_threadpool(engine.preview_photo_inventory, sources, workflow_enum, metadata.get("corrections", {}), include_thumbnails=False)
        result = _inventory_result_without_excluded(result, set(metadata["excluded_paths"]))
        metadata["result"] = result; metadata["updated_at"] = time.time()
        (workdir / "inventory_session.json").write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8"); os.utime(workdir, None)
        result["session_id"] = session_id; result["corrections"] = metadata.get("corrections", {})
        result["precompressed_files"] = metadata.get("precompressed_files", [])
        result["items"] = [{**item, "thumbnail_url":f"/api/inventory/session/{session_id}/photo?variant=thumb&path="+__import__('urllib.parse').parse.quote(item.get("relative_path", ""), safe="")} for item in result.get("items", [])]
        return result
    finally:
        _release_global_job_lock(global_lock); JOB_SEMAPHORE.release()


@app.post("/api/inventory/session/{session_id}/photos/duplicate")
async def duplicate_inventory_photo(session_id: str, payload: dict):
    if not re.fullmatch(r"[a-f0-9]{32}", session_id):
        raise HTTPException(404, "Sesi inventaris tidak ditemukan")
    workdir = next((p for p in JOB_ROOT.glob("inventory_*") if p.is_dir() and _read_inventory_session(p).get("session_id") == session_id), None)
    if workdir is None:
        raise HTTPException(404, "Sesi inventaris tidak ditemukan atau kedaluwarsa")
    metadata = _read_inventory_session(workdir)
    if metadata.get("workflow") != "pole":
        raise HTTPException(422, "Duplikasi foto hanya tersedia untuk workflow POLE.")
    source_path = str(payload.get("path") or "")
    target_group = str(payload.get("target_group") or "").strip().upper()
    try:
        from atp_core.pole_names import normalize_pole_group
        target_group = normalize_pole_group(target_group)
    except Exception as exc:
        raise HTTPException(422, f"POLE tujuan tidak valid: {exc}") from exc
    count = payload.get("count", 1)
    if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 20:
        raise HTTPException(422, "Jumlah salinan harus 1 sampai 20.")
    active_items = {item.get("relative_path"): item for item in (metadata.get("result") or {}).get("items", [])}
    if source_path not in active_items or source_path in set(metadata.get("excluded_paths", [])):
        raise HTTPException(404, "Foto sumber tidak ditemukan atau sudah dihapus dari inventaris.")
    if target_group not in {str(item.get("group_code") or "").upper() for item in active_items.values()}:
        raise HTTPException(422, "POLE tujuan harus sudah terdaftar pada inventaris. Tambahkan kelompok POLE terlebih dahulu.")
    raw, filename = _read_inventory_photo_bytes(metadata, workdir, source_path)
    import hashlib
    lineage = metadata.setdefault("duplicate_lineage", {})
    corrections = metadata.setdefault("corrections", {})
    for _ in range(count):
        alias = f"{len(metadata.get('sources', []))+1:05d}_duplicate_{uuid.uuid4().hex}_{Path(filename).name}"
        stored_name = alias
        (workdir / stored_name).write_bytes(raw)
        metadata.setdefault("sources", []).append(stored_name)
        metadata.setdefault("source_aliases", []).append(alias)
        lineage[alias] = {"source_path": source_path, "target_group": target_group, "lineage_id": hashlib.sha256((session_id+source_path+alias).encode()).hexdigest()[:24]}
        corrections[alias] = {"group_code": target_group}
    sources = [str(workdir / name) for name in metadata.get("sources", [])]
    from atp_core.models import Workflow
    if JOB_SEMAPHORE.locked():
        raise HTTPException(503, "Server sedang sibuk. Coba kembali beberapa saat lagi.", headers={"Retry-After":"10"})
    await JOB_SEMAPHORE.acquire(); global_lock = _acquire_global_job_lock()
    if global_lock is None:
        JOB_SEMAPHORE.release(); raise HTTPException(503, "Kapasitas pemrosesan penuh.", headers={"Retry-After":"10"})
    try:
        engine = ATPService(EngineConfig())
        result = await run_in_threadpool(engine.preview_photo_inventory, sources, Workflow.POLE, corrections, include_thumbnails=False)
        result = _inventory_result_without_excluded(result, set(metadata.get("excluded_paths", [])))
        for item in result.get("items", []):
            if item.get("relative_path") in lineage:
                item["duplicate_of"] = lineage[item["relative_path"]].get("source_path")
                item["duplicate_target_group"] = lineage[item["relative_path"]].get("target_group")
        metadata["result"] = result; metadata["updated_at"] = time.time()
        (workdir / "inventory_session.json").write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8"); os.utime(workdir, None)
        result["session_id"] = session_id; result["corrections"] = corrections
        result["precompressed_files"] = metadata.get("precompressed_files", [])
        result["items"] = [{**item, "thumbnail_url":f"/api/inventory/session/{session_id}/photo?variant=thumb&path="+__import__('urllib.parse').parse.quote(item.get("relative_path", ""), safe="")} for item in result.get("items", [])]
        return result
    finally:
        _release_global_job_lock(global_lock); JOB_SEMAPHORE.release()


def _read_inventory_session(path: Path) -> dict:
    try:
        return json.loads((path / "inventory_session.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _legacy_identity_external_links_are_isolated(zf: zipfile.ZipFile) -> bool:
    """Allow only the known obsolete identity-sheet external formula dependency."""
    from lxml import etree
    import posixpath, re
    names = set(zf.namelist())
    if "xl/workbook.xml" not in names or "xl/_rels/workbook.xml.rels" not in names:
        return False
    workbook = etree.fromstring(zf.read("xl/workbook.xml"))
    rels = etree.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
    rel_by_id = {r.get("Id"): r for r in rels}
    old = next((x for x in workbook.xpath("//*[local-name()='sheet']")
                if (x.get("name") or "").casefold() == "implementasi cluster"), None)
    if old is None:
        return False
    rid = old.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
    rel = rel_by_id.get(rid)
    if rel is None or not rel.get("Type", "").endswith("/worksheet"):
        return False
    target_part = rel.get("Target", "")
    old_part = target_part.lstrip("/") if target_part.startswith("/") else posixpath.normpath(posixpath.join("xl", target_part))
    external_formula = re.compile(r"\[\d+\]")
    # Any external-workbook formula outside the obsolete sheet blocks migration.
    for part in names:
        if not part.startswith("xl/worksheets/") or not part.endswith(".xml"):
            continue
        root = etree.fromstring(zf.read(part))
        for node in root.xpath("//*[local-name()='f']"):
            if node.text and external_formula.search(node.text) and part != old_part:
                return False
    # Only the workbook externalLink relation and its own externalLinkPath
    # relationships are tolerated. Other external targets remain forbidden.
    for part in names:
        if not part.endswith(".rels"):
            continue
        root = etree.fromstring(zf.read(part))
        for rel_node in root:
            if rel_node.get("TargetMode", "").casefold() == "external":
                if part.startswith("xl/externalLinks/_rels/") and rel_node.get("Type", "").endswith("/externalLinkPath"):
                    continue
                return False
            if rel_node.get("Type", "").endswith("/externalLink") and part != "xl/_rels/workbook.xml.rels":
                return False
    return True


def _validate_xlsx_package(path: Path, *, allow_legacy_identity_external_links: bool = False) -> None:
    """Fail-closed ZIP/OOXML package checks before openpyxl parses an upload."""
    import stat
    if not zipfile.is_zipfile(path):
        raise ValueError("File bukan ZIP/OOXML yang valid")
    with zipfile.ZipFile(path) as zf:
        safe_legacy_external_links = allow_legacy_identity_external_links and _legacy_identity_external_links_are_isolated(zf)
        infos = zf.infolist()
        if len(infos) > 20000:
            raise ValueError("Workbook memiliki terlalu banyak komponen internal")
        total = 0
        for info in infos:
            name = info.filename.replace("\\", "/")
            parts = Path(name).parts
            mode = (info.external_attr >> 16) & 0xFFFF
            if name.startswith("/") or ".." in parts or stat.S_ISLNK(mode):
                raise ValueError(f"Komponen workbook memiliki path tidak aman: {name}")
            total += info.file_size
            if total > 2_000_000_000:
                raise ValueError("Ukuran hasil ekstraksi workbook melebihi 2 GB")
            if info.compress_size and info.file_size / info.compress_size > 250:
                raise ValueError(f"Rasio kompresi komponen terlalu tinggi: {name}")
            if name.casefold().endswith("vbaproject.bin"):
                raise ValueError("Workbook berisi VBA; dukungan .xlsm belum diaktifkan")
            if name.startswith("xl/externalLinks/") and not safe_legacy_external_links:
                raise ValueError("Workbook dengan external links ditolak untuk mencegah ketergantungan eksternal")
        bad = zf.testzip()
        if bad:
            raise ValueError(f"CRC komponen workbook rusak: {bad}")
        for info in infos:
            if info.filename.endswith(".rels"):
                data = zf.read(info).decode("utf-8", errors="ignore")
                if "TargetMode=\"External\"" in data or "TargetMode='External'" in data:
                    if not (safe_legacy_external_links and info.filename.startswith("xl/externalLinks/_rels/")):
                        raise ValueError("Workbook memiliki relationship eksternal yang tidak diizinkan")


def _prepare_custom_template(source: Path, destination: Path):
    from atp_core.template_migration import migrate_obsolete_identity_sheet
    from atp_core.identity import resolve_site_identity_cell_map
    from atp_core.template_registry import TemplateRegistry
    _validate_xlsx_package(source, allow_legacy_identity_external_links=True)
    migration = migrate_obsolete_identity_sheet(source, destination)
    # Retire legacy Pole-specific internal masters. The workbook's only cloning
    # source is now the universal `template` worksheet.
    from openpyxl import load_workbook
    from atp_core.worksheet_cloner import remove_worksheets
    check_wb = load_workbook(destination, read_only=True, data_only=False)
    try:
        legacy_pole_masters = [name for name in check_wb.sheetnames if name.startswith("_ATP_TPL_")]
    finally:
        check_wb.close()
    if legacy_pole_masters:
        cleaned = destination.with_name(destination.stem + "_UNIVERSAL.xlsx")
        remove_worksheets(destination, cleaned, legacy_pole_masters)
        cleaned.replace(destination)
    _validate_xlsx_package(destination)
    identity_map = resolve_site_identity_cell_map(destination, "template")
    required = {"region", "olt_name", "cluster_name", "cluster_id"}
    missing = sorted(required - set(identity_map))
    if missing:
        raise ValueError("Label identitas wajib tidak ditemukan pada sheet 'template': " + ", ".join(missing))
    sheets = TemplateRegistry.inspect_workbook(destination)
    master = next((x for x in sheets if x["sheet_name"].casefold() == "template"), None)
    if not master or master["capacity"] < 1:
        raise ValueError("Workbook Template harus memiliki sheet 'template' dengan slot foto terdeteksi.")
    from atp_core.pole_names import extract_pole_group, normalize_pole_group
    visible_pole_groups = sorted({normalize_pole_group(extract_pole_group(item["sheet_name"]))
        for item in sheets if not item["hidden"] and not item["sheet_name"].startswith("_ATP_TPL_")
        and extract_pole_group(item["sheet_name"])})
    return {"sheets": sheets, "identity_map": identity_map, "migration": migration,
            "visible_pole_groups": visible_pole_groups}


@app.get("/api/template/catalog")
def template_catalog():
    from atp_core.default_template import get_default_template_path
    from atp_core.template_registry import TemplateRegistry
    entries = TemplateRegistry.inspect_workbook(get_default_template_path())
    template = next(entry for entry in entries if entry["sheet_name"].casefold() == "template")
    return {"source": "bundled_default", "universal_template": template,
            "pole_templates": [], "template_source_count": 1}


@app.post("/api/template/inspect")
async def inspect_template(workbook: UploadFile = File(...)):
    """Validate an uploaded XLSX template without mutating it."""
    from atp_core.template_registry import TemplateRegistry
    name = Path(workbook.filename or "template.xlsx").name
    if Path(name).suffix.casefold() != ".xlsx":
        raise HTTPException(422, "Template kustom sementara hanya menerima .xlsx. File .xlsm ditolak sampai preservasi VBA dapat diverifikasi.")
    temp_dir = JOB_ROOT / ("template_check_" + uuid.uuid4().hex)
    temp_dir.mkdir(parents=True, exist_ok=False)
    target = temp_dir / "template.xlsx"
    try:
        size = 0
        with target.open("xb") as dst:
            while True:
                chunk = await workbook.read(1024 * 1024)
                if not chunk: break
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(413, "Workbook template melebihi batas upload")
                dst.write(chunk)
        migrated = temp_dir / "TEMPLATE_MIGRATED.xlsx"
        prepared = _prepare_custom_template(target, migrated)
        template = next(x for x in prepared["sheets"] if x["sheet_name"].casefold() == "template")
        return {"valid": True, "filename": name, "size_bytes": size, "sheets": prepared["sheets"],
                "template_sheet": template["sheet_name"], "template_capacity": template["capacity"],
                "identity_map": prepared["identity_map"], "migration": prepared["migration"],
                "visible_pole_groups": prepared["visible_pole_groups"],
                "macro_support": False, "message": "Struktur template dan label identitas terdeteksi. Pemeriksaan ini belum menjamin semua workflow kompatibel; validasi lanjutan tetap dilakukan saat generate."}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(422, f"Template tidak dapat dibaca: {exc}") from exc
    finally:
        await workbook.close()
        _cleanup(temp_dir)


@app.post("/api/captions/parse")
async def parse_captions(file: UploadFile = File(...), delimiter: str = Form("auto")):
    """Read simple TXT/CSV caption sources, preserving blank rows and order."""
    import csv, io
    name = Path(file.filename or "").name
    suffix = Path(name).suffix.casefold()
    if suffix not in {".txt", ".csv"}:
        raise HTTPException(422, "Sumber caption saat ini menerima TXT atau CSV. Workbook Dokumen ATP memerlukan pemetaan kolom yang terverifikasi.")
    raw = await file.read(MAX_UPLOAD_BYTES + 1)
    await file.close()
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "File caption melebihi batas upload")
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(422, "File caption harus menggunakan UTF-8 atau UTF-8 BOM") from exc
    if suffix == ".txt":
        lines = content.splitlines()
    else:
        if delimiter == "auto":
            try: dialect = csv.Sniffer().sniff(content[:4096], delimiters=",;\t")
            except csv.Error: dialect = csv.excel
        else:
            dialect = csv.excel
            dialect.delimiter = delimiter if delimiter in {",", ";", "\t"} else ","
        rows = list(csv.reader(io.StringIO(content), dialect))
        header = [cell.strip().casefold() for cell in rows[0]] if rows else []
        caption_labels = {"caption", "value", "nilai", "power", "dbm", "hasil", "measurement", "rx power"}
        caption_index = next((i for i, cell in enumerate(header) if cell in caption_labels or "caption" in cell or "dbm" in cell), None)
        if caption_index is not None:
            rows = rows[1:]
        elif rows and len(rows[0]) > 1 and rows[0][0].strip().casefold().startswith("port"):
            caption_index = len(rows[0]) - 1
        else:
            caption_index = 0
        lines = [row[caption_index] if len(row) > caption_index else "" for row in rows]
    from atp_core.caption_integration import normalize_power_value
    values = []
    for value in lines:
        raw_value = str(value).strip()
        normalized = normalize_power_value(raw_value)
        values.append(normalized if normalized else raw_value)
    return {"filename": name, "count": len(values), "captions": values,
            "empty_positions": [i + 1 for i, value in enumerate(values) if not value]}


def _expand_and_order_inventory(engine: ATPService, workflow: str, raw_sources: list[str],
                                corrections: dict, workdir: Path, precompressed_keys: set[str] | None = None,
                                excluded_paths: set[str] | None = None, progress_callback=None) -> tuple[list[str], dict, list[str]]:
    """Expand ZIPs safely, validate explicit classifications, and create planner FIFO order."""
    from atp_core.ingest import safe_extract_archives
    from atp_core.models import Workflow
    from atp_core.inventory import _natural_key
    import re
    root = workdir / "inventory_sources" / workflow
    root.mkdir(parents=True, exist_ok=True)
    path_map: dict[str, str] = {}
    direct: list[str] = []
    for idx, raw in enumerate(raw_sources, 1):
        source = Path(raw)
        if source.suffix.casefold() == ".zip":
            dest = root / f"archive_{idx:04d}"
            extracted = safe_extract_archives([source], dest,
                max_depth=engine.config.max_archive_depth,
                max_files=engine.config.max_archive_files,
                max_bytes=engine.config.max_uncompressed_bytes,
                progress_callback=progress_callback)
            for item in extracted:
                if item.is_file() and item.suffix.casefold() in {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".tif", ".tiff", ".webp", ".heic"}:
                    key = f"{source.name}/{item.relative_to(dest).as_posix()}"
                    if key in path_map: raise ValueError(f"Path foto duplikat pada arsip: {key}")
                    path_map[key] = str(item)
        else:
            key = source.name
            if key in path_map: raise ValueError(f"Nama foto duplikat; ubah nama file agar unik: {key}")
            path_map[key] = str(source)
            direct.append(str(source))
    inventory_workflow = Workflow.OPM if workflow == "opm_fat" else Workflow(workflow)
    inventory = engine.preview_photo_inventory(raw_sources, inventory_workflow, corrections, include_thumbnails=False, progress_callback=progress_callback)
    excluded_paths = excluded_paths or set()
    inventory = _inventory_result_without_excluded(inventory, excluded_paths)
    precompressed_keys = precompressed_keys or set()
    if inventory.get("needs_review", 0):
        unresolved = [x["relative_path"] for x in inventory["items"] if x["state"] != "READY"]
        raise ValueError(f"Inventaris {workflow} masih memiliki {len(unresolved)} foto yang perlu dikoreksi: " + ", ".join(unresolved[:8]))
    if not inventory.get("all_accounted_for", False):
        raise ValueError(f"Inventaris {workflow} tidak dapat mempertanggungjawabkan seluruh file sumber. Generate dihentikan agar tidak ada file yang terlewat.")
    if inventory.get("needs_review", 0):
        raise ValueError(f"Inventaris {workflow} masih memiliki {inventory['needs_review']} foto yang perlu dikoreksi/dikonfirmasi. Generate dihentikan.")
    if inventory.get("rejected_or_duplicate", 0):
        raise ValueError(f"Inventaris {workflow} menemukan {inventory['rejected_or_duplicate']} file foto rusak atau berformat tidak didukung. Foto duplikat tetap dipertahankan dan hanya diberi peringatan.")
    if not inventory.get("items"):
        raise ValueError(f"Tidak ditemukan foto valid untuk workflow {workflow}.")
    ordered_items = list(inventory["items"])
    # Assign explicit corrections first; unassigned items fill remaining FIFO
    # positions in natural order. Duplicate explicit positions are rejected.
    natural_items = sorted(ordered_items, key=lambda x: _natural_key(x["relative_path"]))
    explicit_orders = [x.get("order") for x in natural_items if x.get("order") is not None]
    if len(explicit_orders) != len(set(explicit_orders)):
        raise ValueError("Dua atau lebih foto memakai nomor urutan yang sama.")
    used_orders = set(explicit_orders)
    next_order = 1
    for item in natural_items:
        if item.get("order") is not None:
            item["_effective_order"] = int(item["order"])
        else:
            while next_order in used_orders: next_order += 1
            item["_effective_order"] = next_order
            used_orders.add(next_order)
            next_order += 1
    ordered_items = sorted(natural_items, key=lambda x: (x["_effective_order"], _natural_key(x["relative_path"])))
    order_key = lambda x: (x.get("_effective_order", 0), _natural_key(x["relative_path"]))
    # Group-based planners consume contiguous FIFO queues. Respect the corrected
    # group identity, then pair TERBUKA/TERTUTUP for the planner's alternating slots.
    if workflow == "fat_line":
        groups: dict[str, list] = {}
        for item in ordered_items: groups.setdefault(str(item["group_code"]).upper(), []).append(item)
        ordered_items = []
        for code, bucket in groups.items():
            opened = sorted([x for x in bucket if x.get("status") == "TERBUKA"], key=order_key)
            closed = sorted([x for x in bucket if x.get("status") == "TERTUTUP"], key=order_key)
            if abs(len(opened) - len(closed)) > 1:
                raise ValueError(f"Grup {code}: jumlah TERBUKA dan TERTUTUP tidak seimbang.")
            for pair in zip(opened, closed): ordered_items.extend(pair)
            ordered_items.extend(opened[len(closed):] if len(opened) > len(closed) else closed[len(opened):])
    elif workflow == "fdt":
        ordered_items = sorted(ordered_items, key=order_key)
    elif workflow == "pole":
        groups: dict[str, list] = {}
        for item in ordered_items: groups.setdefault(str(item["group_code"]).upper(), []).append(item)
        ordered_items = [item for code in groups for item in sorted(groups[code], key=order_key)]
    elif workflow == "opm_fat":
        ordered_items = sorted(ordered_items, key=lambda x: (str(x.get("group_code") or "").upper(), x.get("sheet_number") or 999999, order_key(x)))
    elif workflow == "punchlist":
        before = sorted([x for x in ordered_items if x.get("status") == "BEFORE"], key=order_key)
        after = sorted([x for x in ordered_items if x.get("status") == "AFTER"], key=order_key)
        if len(before) != len(after):
            raise ValueError("Punchlist harus memiliki pasangan BEFORE dan AFTER yang seimbang sebelum generate.")
        ordered_items = [item for pair in zip(before, after) for item in pair]
    _norm_pm = {k.replace("\\", "/"): v for k, v in path_map.items()}
    _base_pm = {Path(k.replace("\\", "/")).name: v for k, v in path_map.items()}
    for _it in ordered_items:
        _rp = str(_it.get("relative_path") or "")
        if _rp not in path_map:
            _nrp = _rp.replace("\\", "/")
            if _nrp in _norm_pm:
                path_map[_rp] = _norm_pm[_nrp]
            elif Path(_nrp).name in _base_pm:
                path_map[_rp] = _base_pm[Path(_nrp).name]
    missing = [x["relative_path"] for x in ordered_items if x["relative_path"] not in path_map]
    if missing:
        raise ValueError("Sebagian foto inventaris tidak dapat dipetakan kembali ke file sumber: " + ", ".join(missing[:8]))
    unknown_precompressed = precompressed_keys - {x["relative_path"] for x in ordered_items}
    if unknown_precompressed:
        raise ValueError("Metadata kompresi tidak cocok dengan foto yang dipindai: " + ", ".join(sorted(unknown_precompressed)[:8]))
    inventory["items"] = ordered_items
    ordered_paths = [path_map[x["relative_path"]] for x in ordered_items]
    precompressed_paths = [path_map[x["relative_path"]] for x in ordered_items if x["relative_path"] in precompressed_keys]
    return ordered_paths, inventory, precompressed_paths


@app.post("/api/captions/dokumen-atp/inspect")
async def inspect_dokumen_atp(file: UploadFile = File(...)):
    name = Path(file.filename or "dokumen_atp.xlsx").name
    if Path(name).suffix.casefold() != ".xlsx":
        raise HTTPException(422, "Dokumen ATP harus berupa .xlsx; file macro-enabled belum didukung.")
    temp_dir = JOB_ROOT / ("dokumen_atp_check_" + uuid.uuid4().hex)
    temp_dir.mkdir(parents=True, exist_ok=False)
    try: os.chmod(temp_dir, 0o777)
    except OSError: pass
    target = temp_dir / "DOKUMEN_ATP.xlsx"
    try:
        size = 0
        with target.open("xb") as dst:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk: break
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES: raise HTTPException(413, "Dokumen ATP melebihi batas upload")
                dst.write(chunk)
        _validate_xlsx_package(target)
        from atp_core.caption_integration import inspect_dokumen_atp
        result = await run_in_threadpool(inspect_dokumen_atp, target)
        result["filename"] = name
        result["size_bytes"] = size
        return result
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(422, f"Dokumen ATP tidak dapat dibaca: {exc}") from exc
    finally:
        await file.close()
        _cleanup(temp_dir)


def _build_opm_distribution_core_jobs(inventory_items, ordered_paths, line_blocks, precompressed_set, capacity=8):
    """Build one multi-line OPM Core job while preserving source sheet numbers.

    Consecutive non-empty blocks become segments in one plan. Empty blocks and
    partial photo groups terminate a segment so later photos cannot shift into
    an earlier OPM sheet/port position.
    """
    by_line_sheet: dict[str, dict[int, list[str]]] = {}
    for item, photo_path in zip(inventory_items, ordered_paths):
        line_code = str(item.get("group_code") or "").upper()
        sheet_number = int(item.get("sheet_number") or 1)
        by_line_sheet.setdefault(line_code, {}).setdefault(sheet_number, []).append(photo_path)

    all_photos = []
    line_groups = []
    skipped_groups = []
    for line_code, sheet_groups in by_line_sheet.items():
        blocks = line_blocks.get(line_code)
        if blocks is None:
            raise ValueError(f"Line {line_code} tidak ditemukan pada sheet E2E OPM Distribution Dokumen ATP.")
        block_by_number = {int(block["sheet_number"]): block for block in blocks}
        run = []

        def flush_run():
            if not run:
                return
            first_sheet = run[0][0]
            photos = []
            captions = []
            for _, photo_group, block in run:
                photos.extend(photo_group)
                captions.extend(block["captions"][:len(photo_group)])
            all_photos.extend(photos)
            line_groups.append({
                "code": line_code,
                "start_sheet_number": first_sheet,
                "photo_count": len(photos),
                "captions": captions,
                "update_captions": True,
            })
            run.clear()

        for sheet_number, photo_group in sorted(sheet_groups.items()):
            block = block_by_number.get(sheet_number)
            if block is None:
                raise ValueError(f"Line {line_code} sheet #{sheet_number} tidak memiliki blok caption pada Dokumen ATP.")
            if len(photo_group) > capacity:
                raise ValueError(f"OPM FAT {line_code}{sheet_number:02d} memiliki {len(photo_group)} foto; maksimum {capacity} foto per blok.")
            if block.get("empty"):
                flush_run()
                skipped_groups.append({"line": line_code, "sheet_number": sheet_number, "photos": len(photo_group),
                    "message": f"OPM FAT {line_code}{sheet_number:02d} dilewati karena seluruh 8 nilai port kosong."})
                continue
            run.append((sheet_number, photo_group, block))
            if len(photo_group) < capacity:
                flush_run()
        flush_run()
    if not all_photos:
        return [], skipped_groups
    return [{"workflow": "opm", "photo_paths": all_photos,
             "spec": {"line_groups": line_groups, "max_slots_per_sheet": capacity,
                      "precompressed_paths": [path for path in all_photos if path in precompressed_set]}}], skipped_groups


def _write_job_progress(workdir: Path, state: dict) -> None:
    """Atomically publish a compact, JSON-safe job progress snapshot."""
    path = workdir / "job_progress.json"
    temp = workdir / f".job_progress.{uuid.uuid4().hex}.tmp"
    state["updated_at"] = time.time()
    state["sequence"] = int(state.get("sequence", 0)) + 1
    temp.write_text(json.dumps(state, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(temp, path)


@app.get("/api/jobs/{job_id}/status")
def get_job_status(job_id: str):
    if not re.fullmatch(r"[a-f0-9]{32}", job_id):
        raise HTTPException(404, "Job tidak ditemukan.")
    workdir = JOB_ROOT / job_id
    status_path = workdir / "job_progress.json"
    if not status_path.is_file():
        raise HTTPException(404, "Status job belum tersedia atau sudah kedaluwarsa.")
    try:
        state = json.loads(status_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise HTTPException(503, "Status job sedang diperbarui. Coba kembali.")
    if state.get("job_id") != job_id or time.time() - float(state.get("created_at", 0)) > JOB_MAX_AGE_SECONDS:
        raise HTTPException(410, "Job sudah kedaluwarsa.")
    if state.get("status") == "completed":
        manifest_path = workdir / "job_manifest.json"
        if manifest_path.is_file():
            try:
                m = json.loads(manifest_path.read_text(encoding="utf-8"))
                art = m.get("artifact") or {}
                state["artifact"] = {
                    "job_id": job_id,
                    "filename": art.get("filename") or m.get("filename") or "Workbook_Dokumentasi.xlsx",
                    "sha256": art.get("sha256") or m.get("sha256") or "",
                    "size_bytes": int(art.get("size_bytes") or m.get("size_bytes") or 0),
                    "download_url": f"/api/jobs/{job_id}/download",
                }
            except Exception:
                pass
    return state




def _completed_job_dir(job_id: str) -> tuple[Path, dict]:
    if not re.fullmatch(r"[a-f0-9]{32}", job_id):
        raise HTTPException(404, "Job tidak ditemukan.")
    workdir = JOB_ROOT / job_id
    progress_path = workdir / "job_progress.json"
    manifest_path = workdir / "job_manifest.json"
    if not workdir.is_dir() or not progress_path.is_file() or not manifest_path.is_file():
        raise HTTPException(404, "Artefak job tidak ditemukan.")
    try:
        progress = json.loads(progress_path.read_text(encoding="utf-8"))
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise HTTPException(503, "Metadata job sedang tidak tersedia.")
    now = time.time()
    created = float(progress.get("created_at", 0))
    updated = float(manifest.get("last_access_at", progress.get("updated_at", created)))
    if progress.get("job_id") != job_id or now - updated > JOB_RETENTION_SECONDS or now - created > JOB_MAX_AGE_SECONDS:
        raise HTTPException(410, "Artefak workbook sudah kedaluwarsa. Silakan Generate ulang.")
    if progress.get("status") != "completed":
        raise HTTPException(409, "Workbook belum selesai divalidasi.")
    artifact = manifest.get("artifact") or {}
    artifact_path = workdir / str(artifact.get("internal_name") or "")
    if not artifact_path.is_file() or artifact_path.parent.resolve() != workdir.resolve():
        raise HTTPException(410, "Artefak workbook tidak lagi tersedia.")
    try:
        digest = hashlib.sha256()
        with artifact_path.open("rb") as source_file:
            for block in iter(lambda: source_file.read(1024 * 1024), b""):
                digest.update(block)
        actual_hash = digest.hexdigest()
    except OSError:
        raise HTTPException(410, "Artefak workbook tidak dapat dibaca.")
    if actual_hash != artifact.get("sha256"):
        raise HTTPException(500, "Validasi integritas artefak gagal.")
    # Refresh idle-retention timestamp atomically. Maximum job age remains
    # absolute and cannot be extended by repeated download requests.
    manifest["last_access_at"] = now
    temp_manifest = workdir / f".job_manifest.{uuid.uuid4().hex}.tmp"
    temp_manifest.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp_manifest, workdir / "job_manifest.json")
    try:
        os.utime(workdir, None)
    except OSError:
        pass
    return workdir, manifest


@app.get("/api/jobs/{job_id}/download")
def download_output(job_id: str):
    workdir, manifest = _completed_job_dir(job_id)
    artifact = manifest["artifact"]
    path = workdir / artifact["internal_name"]
    media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return FileResponse(path, media_type=media_type, filename=artifact["filename"],
                        headers={"X-WG-Artifact-SHA256": artifact["sha256"]})


@app.post("/api/generate")
async def generate(project: str = Form(...), files: list[UploadFile] = File(default=[]), workbook_template: UploadFile | None = File(None), dokumen_atp: UploadFile | None = File(None)):
    """Multipart contract: project JSON + repeated uploads with filename prefix workflow__name."""
    if JOB_SEMAPHORE.locked():
        raise HTTPException(503, "Server sedang memproses proyek lain. Coba beberapa saat lagi.", headers={"Retry-After":"15"})
    try:
        manifest = json.loads(project)
    except json.JSONDecodeError as exc:
        raise HTTPException(400, "Manifest proyek bukan JSON valid") from exc
    try:
        config = parse_configuration(manifest.get("configuration", {}))
    except (TypeError, ValueError, ConfigValidationError) as exc:
        raise HTTPException(422, str(exc)) from exc
    try:
        identity = _validated_site_identity(manifest)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    project_name = str(manifest.get("project_name") or "").strip()
    if not project_name:
        raise HTTPException(422, "Nama file output wajib diisi.")
    if any(ch in project_name for ch in '\\/:*?"<>|'):
        raise HTTPException(422, "Nama file output mengandung karakter yang tidak diizinkan.")
    if len(project_name) > 120:
        raise HTTPException(422, "Nama file output maksimal 120 karakter.")
    if Path(project_name).suffix and Path(project_name).suffix.casefold() != ".xlsx":
        raise HTTPException(422, "Nama file output harus menggunakan ekstensi .xlsx atau tanpa ekstensi.")
    if not any(ch.isalnum() for ch in project_name):
        raise HTTPException(422, "Nama file output harus mengandung huruf atau angka.")
    jobs = manifest.get("jobs") or []
    if not jobs: raise HTTPException(422, "Minimal satu workflow harus diaktifkan")
    requested_job_id = str(manifest.get("job_id") or "")
    if requested_job_id and not re.fullmatch(r"[a-f0-9]{32}", requested_job_id):
        raise HTTPException(422, "ID job tidak valid.")
    if len(files) > MAX_FILES: raise HTTPException(413, f"Maksimal {MAX_FILES} berkas per permintaan")
    inventory_sessions = manifest.get("inventory_sessions") or {}
    if not isinstance(inventory_sessions, dict):
        raise HTTPException(422, "Metadata sesi inventaris tidak valid")
    session_sources: dict[str, list[Path]] = {}
    session_adjustments: dict[str, dict] = {}
    for job in jobs:
        wf = job.get("workflow")
        session_id = inventory_sessions.get(wf)
        if not session_id:
            continue
        if not isinstance(session_id, str) or not re.fullmatch(r"[a-f0-9]{32}", session_id):
            raise HTTPException(422, f"Sesi inventaris {wf} tidak valid")
        session_dir = next((p for p in JOB_ROOT.glob("inventory_*") if p.is_dir() and
                            _read_inventory_session(p).get("session_id") == session_id), None)
        if session_dir is None:
            raise HTTPException(410, f"Sesi inventaris {wf} sudah kedaluwarsa. Jalankan inventaris ulang.")
        session_meta = _read_inventory_session(session_dir)
        if session_meta.get("workflow") != wf:
            raise HTTPException(422, f"Sesi inventaris tidak cocok dengan workflow {wf}")
        now = time.time()
        if now - float(session_meta.get("updated_at", session_meta.get("created_at", 0))) > JOB_RETENTION_SECONDS or now - float(session_meta.get("created_at", now)) > JOB_MAX_AGE_SECONDS:
            _cleanup(session_dir)
            raise HTTPException(410, f"Sesi inventaris {wf} sudah kedaluwarsa. Jalankan inventaris ulang.")
        submitted_corrections = (manifest.get("inventory_corrections") or {}).get(wf, {})
        if submitted_corrections != session_meta.get("corrections", {}):
            raise HTTPException(409, f"Koreksi inventaris {wf} berubah setelah pemeriksaan. Simpan koreksi dan periksa ulang.")
        latest = session_meta.get("result") or {}
        latest = _inventory_result_without_excluded(latest, set(session_meta.get("excluded_paths", [])))
        session_adjustments[wf] = {"excluded_paths": set(session_meta.get("excluded_paths", [])),
                                   "duplicate_lineage": session_meta.get("duplicate_lineage", {})}
        if latest.get("needs_review", 0) or latest.get("rejected_or_duplicate", 0) or not latest.get("all_accounted_for", False):
            raise HTTPException(422, f"Inventaris {wf} belum seluruhnya valid.")
        source_paths = [session_dir / name for name in session_meta.get("sources", [])]
        if not source_paths or any(not path.is_file() for path in source_paths):
            raise HTTPException(410, f"Sumber foto sesi {wf} tidak tersedia.")
        session_sources[wf] = source_paths
    if files and session_sources:
        raise HTTPException(422, "Jangan gabungkan upload foto baru dengan sesi inventaris tersimpan dalam satu permintaan.")
    precompressed_keys = set(manifest.get("precompressed_files") or [])
    if not all(isinstance(key, str) and "::" in key for key in precompressed_keys):
        raise HTTPException(422, "Metadata precompressed tidak valid")
    allowed_precompressed_workflows = {job.get("workflow") for job in jobs}
    if any(key.split("::", 1)[0] not in allowed_precompressed_workflows for key in precompressed_keys):
        raise HTTPException(422, "Metadata precompressed mengacu workflow yang tidak aktif")
    await JOB_SEMAPHORE.acquire()
    global_lock = _acquire_global_job_lock()
    if global_lock is None:
        JOB_SEMAPHORE.release()
        raise HTTPException(503, "Server sedang memproses job pada worker lain. Coba beberapa saat lagi.", headers={"Retry-After":"15"})
    job_id = requested_job_id or uuid.uuid4().hex
    workdir = JOB_ROOT / job_id
    if workdir.exists():
        _release_global_job_lock(global_lock)
        JOB_SEMAPHORE.release()
        raise HTTPException(409, "ID job sudah digunakan. Muat ulang halaman dan coba kembali.")
    total_bytes = 0
    files_by_workflow: dict[str,list[str]] = {}
    workdir_created = False
    try:
        workdir.mkdir(parents=True, exist_ok=False)
        workdir_created = True
        try: os.chmod(workdir, 0o777)
        except OSError: pass
        workflow_states = {str(job.get("workflow")): {"workflow": str(job.get("workflow")), "status": "queued", "stage_id": "queued", "stage_label": "Menunggu giliran", "percent": None, "message": "Menunggu giliran"} for job in jobs}
        progress_state = {"job_id": job_id, "status": "queued", "stage_id": "queued", "stage_label": "Menunggu upload dan validasi input", "message": "Menunggu upload dan validasi input", "workflows": workflow_states, "created_at": time.time(), "updated_at": time.time(), "sequence": 0}
        progress_lock = threading.Lock()
        _write_job_progress(workdir, progress_state)
        def report_progress(event):
            with progress_lock:
                wf = str(event.get("workflow") or "")
                if wf == "__batch__":
                    progress_state.update({k: v for k, v in event.items() if k not in {"workflow", "percent"}})
                    if event.get("stage_id") == "final_validation":
                        progress_state["percent"] = max(int(progress_state.get("percent") or 0), 96)
                    progress_state["current_operation"] = event.get("message") or event.get("stage_label") or ""
                    progress_state["status"] = event.get("status", "running")
                elif wf in workflow_states:
                    workflow_state = workflow_states[wf]
                    previous_stage = workflow_state.get("stage_id")
                    next_stage = event.get("stage_id")
                    if previous_stage and previous_stage not in {"queued", "starting"} and previous_stage != next_stage and workflow_state.get("status") == "running":
                        workflow_state["last_successful_stage"] = previous_stage
                    previous_percent = int(workflow_state.get("percent") or 0)
                    workflow_state.update({k: v for k, v in event.items() if k != "workflow"})
                    # Stage percentages are milestone percentages, not timers. They
                    # advance only when the core reports that a concrete stage began.
                    stage_milestones = {
                        "starting": 2, "prepare": 5, "archive_extract": 15,
                        "inventory_validation": 25, "inventory": 35,
                        "inventory_ready": 42, "planning": 52,
                        "injection": 65, "workflow_validation": 92,
                        "final_validation": 96,
                    }
                    if event.get("status") == "completed":
                        workflow_state.update({"status":"completed", "stage_id":"workflow_completed",
                            "stage_label":"Pemrosesan workflow selesai", "percent":100})
                    elif event.get("status") == "failed":
                        workflow_state["percent"] = min(int(workflow_state.get("percent") or 0), 99)
                    elif event.get("stage_id") == "preflight_extract" and isinstance(event.get("percent"), (int, float)):
                        workflow_state["percent"] = max(previous_percent, 15 + int(event["percent"] * 0.10))
                    elif event.get("stage_id") == "preflight_scan" and isinstance(event.get("percent"), (int, float)):
                        workflow_state["percent"] = max(previous_percent, 25 + int(event["percent"] * 0.17))
                    elif event.get("stage_id") == "inventory_scan" and isinstance(event.get("percent"), (int, float)):
                        workflow_state["percent"] = max(previous_percent, 45 + int(event["percent"] * 0.10))
                    elif event.get("stage_id") == "injection" and isinstance(event.get("percent"), (int, float)):
                        workflow_state["percent"] = max(previous_percent, 65 + int(event["percent"] * 0.25))
                    elif event.get("stage_id") in stage_milestones:
                        workflow_state["percent"] = max(int(workflow_state.get("percent") or 0), stage_milestones[event["stage_id"]])
                    workflow_state["current_operation"] = event.get("message") or event.get("stage_label") or ""
                    active_states = [x for x in workflow_states.values() if x.get("status") != "not_used"]
                    done_weight = sum(float(x.get("percent") or 0) for x in active_states)
                    progress_state["percent"] = min(95, int(done_weight / max(1, len(active_states)) * 0.95))
                    progress_state["current_operation"] = event.get("message") or event.get("stage_label") or ""
                    progress_state.update({k: v for k, v in event.items() if k not in {"workflow", "percent"}})
                    progress_state["status"] = "failed" if event.get("status") == "failed" else "running"
                _write_job_progress(workdir, progress_state)
        if session_sources:
            import shutil
            for wf, source_paths in session_sources.items():
                target_dir = workdir / wf
                target_dir.mkdir(exist_ok=True)
                for index, source_path in enumerate(source_paths, 1):
                    target = target_dir / f"{index:05d}_{source_path.name.split('_', 1)[-1]}"
                    shutil.copyfile(source_path, target)
                    files_by_workflow.setdefault(wf, []).append(str(target))
        for up in files:
            raw_name = Path(up.filename or "upload.bin").name
            if "__" not in raw_name:
                raise HTTPException(422, f"Nama upload harus diawali workflow__, berkas: {raw_name}")
            workflow, safe_name = raw_name.split("__",1)
            if workflow not in {j.get("workflow") for j in jobs}:
                raise HTTPException(422, f"Upload workflow {workflow} tidak ada di manifest")
            if not safe_name or safe_name in {".",".."}:
                raise HTTPException(422, "Nama file tidak valid")
            target_dir = workdir / workflow
            target_dir.mkdir(exist_ok=True)
            target = target_dir / f"{len(files_by_workflow.get(workflow, [])) + 1:05d}_{safe_name}"
            with target.open("wb") as dst:
                while True:
                    chunk = await up.read(1024*1024)
                    if not chunk: break
                    total_bytes += len(chunk)
                    if total_bytes > MAX_UPLOAD_BYTES:
                        raise HTTPException(413, f"Total upload melebihi batas {MAX_UPLOAD_BYTES} byte")
                    dst.write(chunk)
            files_by_workflow.setdefault(workflow, []).append(str(target))
            await up.close()
        with progress_lock:
            progress_state.update({"status":"running", "stage_id":"upload_received", "stage_label":"Upload diterima", "message":f"{len(files)} berkas diterima · {total_bytes:,} byte tersimpan", "percent":3, "current_operation":"Memeriksa kelengkapan berkas upload"})
            _write_job_progress(workdir, progress_state)
        for job in jobs:
            wf = job["workflow"]
            if not files_by_workflow.get(wf):
                raise HTTPException(422, f"Belum ada foto/ZIP untuk workflow {wf}")
        # Core config is constructed per request; no global mutation between projects.
        engine_values = config_to_engine_values(config.values)
        engine_values["max_archive_files"] = min(engine_values.get("max_archive_files", MAX_FILES), MAX_FILES)
        engine_values["workflow_order"] = ["opm" if w == "opm_fat" else w for w in config.workflow_order]
        engine = ATPService(EngineConfig(**engine_values))
        workbook_source = None
        custom_template_metadata = None
        if workbook_template is not None:
            template_name = Path(workbook_template.filename or "template.xlsx").name
            if Path(template_name).suffix.casefold() != ".xlsx":
                raise HTTPException(422, "Workbook Template kustom harus .xlsx; .xlsm belum diterima karena preservasi VBA belum diverifikasi.")
            template_path = workdir / "CUSTOM_TEMPLATE.xlsx"
            with template_path.open("xb") as dst:
                while True:
                    chunk = await workbook_template.read(1024 * 1024)
                    if not chunk: break
                    total_bytes += len(chunk)
                    if total_bytes > MAX_UPLOAD_BYTES:
                        raise HTTPException(413, f"Total upload melebihi batas {MAX_UPLOAD_BYTES} byte")
                    dst.write(chunk)
            await workbook_template.close()
            try:
                migrated_template = workdir / "CUSTOM_TEMPLATE_MIGRATED.xlsx"
                custom_template_metadata = _prepare_custom_template(template_path, migrated_template)
            except Exception as exc:
                raise HTTPException(422, f"Workbook Template tidak valid: {exc}") from exc
            workbook_source = str(migrated_template)
        dokumen_atp_data = None
        caption_sources = manifest.get("caption_sources") or {}
        if dokumen_atp is not None:
            dokumen_name = Path(dokumen_atp.filename or "dokumen_atp.xlsx").name
            if Path(dokumen_name).suffix.casefold() != ".xlsx":
                raise HTTPException(422, "Dokumen ATP harus .xlsx; .xlsm belum didukung.")
            dokumen_path = workdir / "DOKUMEN_ATP.xlsx"
            with dokumen_path.open("xb") as dst:
                while True:
                    chunk = await dokumen_atp.read(1024 * 1024)
                    if not chunk: break
                    total_bytes += len(chunk)
                    if total_bytes > MAX_UPLOAD_BYTES:
                        raise HTTPException(413, f"Total upload melebihi batas {MAX_UPLOAD_BYTES} byte")
                    dst.write(chunk)
            await dokumen_atp.close()
            try:
                _validate_xlsx_package(dokumen_path)
                from atp_core.caption_integration import inspect_dokumen_atp
                dokumen_atp_data = await run_in_threadpool(inspect_dokumen_atp, dokumen_path)
            except Exception as exc:
                raise HTTPException(422, f"Dokumen ATP tidak valid: {exc}") from exc
        elif any(v == "dokumen_atp" for v in caption_sources.values()):
            raise HTTPException(422, "Sumber Dokumen ATP dipilih tetapi file Dokumen ATP belum diunggah.")

        inventory_corrections = manifest.get("inventory_corrections") or {}
        if not isinstance(inventory_corrections, dict):
            raise HTTPException(422, "inventory_corrections harus berupa object")
        core_jobs = []
        inventory_summaries = {}
        generation_warnings = []
        for job in jobs:
            ui_wf = job["workflow"]
            core_wf = "opm" if ui_wf == "opm_fat" else ui_wf
            spec = dict(job.get("spec") or {})
            # Inventory is the authoritative file ordering layer. For grouped
            # workflows, explicit group counts are derived from corrected labels.
            report_progress({"workflow": ui_wf, "status": "running", "stage_id": "inventory_validation", "stage_label": "Membaca dan memeriksa sumber foto", "percent": 25, "message": "Mengekstrak ZIP bersarang, memindai foto, membaca metadata, menerapkan koreksi, dan menyusun urutan inventaris"})
            try:
                relative_precompressed = {key.split("::", 1)[1] for key in precompressed_keys if key.startswith(ui_wf + "::")}
                ordered_paths, inventory_result, precompressed_paths = _expand_and_order_inventory(
                    engine, ui_wf, files_by_workflow[ui_wf],
                    inventory_corrections.get(ui_wf, {}), workdir, relative_precompressed,
                    session_adjustments.get(ui_wf, {}).get("excluded_paths", set()),
                    progress_callback=lambda stage, done, total, filename, wf=ui_wf: report_progress({
                        "workflow": wf, "status":"running",
                        "stage_id":"preflight_extract" if stage == "zip_extract" else "preflight_scan",
                        "stage_label":"Mengekstrak ZIP" if stage == "zip_extract" else "Memindai inventaris dan memeriksa metadata",
                        "percent": int(done * 100 / max(1, total)) if total else None,
                        "message":f"{'Ekstraksi' if stage == 'zip_extract' else 'Pemeriksaan'} {done}/{total}: {filename}"}))
            except (ValueError, OSError, zipfile.BadZipFile) as exc:
                raise HTTPException(422, str(exc)) from exc
            inventory_summaries[ui_wf] = {"total_photos": inventory_result["total_photos"],
                "ready": inventory_result["ready"], "needs_review": inventory_result["needs_review"]}
            duplicate_findings = [finding for finding in inventory_result.get("findings", [])
                                  if finding.get("code") == "DUPLICATE_PHOTO"]
            if duplicate_findings:
                generation_warnings.append(
                    f"{len(duplicate_findings)} foto terindikasi duplikat pada workflow {ui_wf}; seluruh foto tetap dipertahankan dan tidak dihapus otomatis.")
            report_progress({"workflow": ui_wf, "status": "running", "stage_id": "inventory_ready", "stage_label": "Inventaris terverifikasi", "percent": None, "message": f"{inventory_result['total_photos']} foto terdaftar; menyiapkan aturan workflow"})
            precompressed_set = set(precompressed_paths)
            spec["precompressed_paths"] = precompressed_paths
            if ui_wf == "fdt":
                counts_from_form = spec.get("photo_counts_by_code") or {}
                requested = int(counts_from_form.get("FDT", sum(int(v) for v in counts_from_form.values()) if counts_from_form else len(inventory_result["items"])))
                if requested != len(inventory_result["items"]):
                    raise HTTPException(422, f"Jumlah foto FDT pada formulir ({requested}) tidak sama dengan hasil inventaris ({len(inventory_result['items'])}).")
                spec["codes"] = ["FDT"]
                spec["photo_counts_by_code"] = {"FDT": requested}
            elif ui_wf == "fat_line":
                actual = {code: sum(1 for item in inventory_result["items"] if str(item["group_code"]).upper() == code)
                          for code in dict.fromkeys(str(item["group_code"]).upper() for item in inventory_result["items"])}
                requested = {str(k).upper(): int(v) for k, v in (spec.get("photo_counts_by_code") or {}).items()}
                if any(not (code.isascii() and code.isalpha()) for code in requested):
                    raise HTTPException(422, "Kode FAT Line hanya boleh berupa huruf A–Z tanpa angka atau simbol.")
                if actual != {k: v for k, v in requested.items() if v > 0}:
                    raise HTTPException(422, f"Jumlah foto FAT Line tidak cocok. Inventaris: {actual}; formulir: {requested}.")
                spec["codes"] = list(actual)
                spec["photo_counts_by_code"] = actual
                spec["status_by_photo"] = {str(item.get("relative_path") or ""): str(item.get("status") or "") for item in inventory_result["items"]}
            elif ui_wf == "pole":
                actual = {code: sum(1 for item in inventory_result["items"] if str(item["group_code"]).upper() == code)
                          for code in dict.fromkeys(str(item["group_code"]).upper() for item in inventory_result["items"])}
                from atp_core.pole_names import normalize_pole_group, extract_pole_group
                requested = {normalize_pole_group(str(g.get("group_code", ""))): int(g.get("photo_count", 0)) for g in spec.get("groups", [])}
                if actual != {k: v for k, v in requested.items() if v > 0}:
                    raise HTTPException(422, f"Jumlah foto Pole tidak cocok. Inventaris: {actual}; formulir: {requested}.")
                group_configs = {normalize_pole_group(str(g.get("group_code", ""))): dict(g) for g in spec.get("groups", [])}
                final_groups = []
                for code, count in actual.items():
                    group_config = group_configs.get(code, {})
                    physical_size = str(group_config.get("physical_size") or "").strip()
                    physical_header = str(group_config.get("physical_header") or "").strip() or None
                    # Core resolves the canonical Pole identity: two-digit numbers
                    # derive their default size; other numbers require an override.
                    final_groups.append({"group_code": code, "photo_count": count,
                                         "physical_size": physical_size or None,
                                         "physical_header": physical_header,
                                         "caption_prefix": group_config.get("caption_prefix")})
                spec["groups"] = final_groups
            if ui_wf == "after_splitter" and caption_sources.get("after_splitter") == "dokumen_atp":
                feeder_values = (dokumen_atp_data or {}).get("feeder", {}).get("captions", [])
                if not feeder_values:
                    raise HTTPException(422, "Dokumen ATP tidak memiliki nilai port Feeder/Subfeeder yang dapat dipakai untuk After Splitter.")
                spec["captions"] = feeder_values
                spec["update_captions"] = True
            if ui_wf == "opm_fat" and caption_sources.get("opm_fat") == "dokumen_atp":
                distribution = (dokumen_atp_data or {}).get("distribution", {})
                line_blocks = distribution.get("blocks", {})
                try:
                    opm_jobs, skipped_groups = _build_opm_distribution_core_jobs(
                        inventory_result["items"], ordered_paths, line_blocks,
                        precompressed_set, int(spec.get("max_slots_per_sheet", 8)))
                except ValueError as exc:
                    raise HTTPException(422, str(exc)) from exc
                for opm_job in opm_jobs:
                    opm_job["progress_workflow"] = ui_wf
                core_jobs.extend(opm_jobs)
                if skipped_groups:
                    inventory_summaries[ui_wf]["skipped_empty_distribution_groups"] = skipped_groups
                    inventory_summaries[ui_wf]["skipped_photos"] = sum(x["photos"] for x in skipped_groups)
                    generation_warnings.extend(x["message"] for x in skipped_groups)
            elif ui_wf == "opm_fat":
                requested_groups = {str(x.get("code", "")).strip().upper(): int(x.get("photo_count", 0))
                                    for x in (spec.get("line_groups") or [])}
                if requested_groups and any(not k or v < 0 for k, v in requested_groups.items()):
                    raise HTTPException(422, "OPM FAT: kode Line dan kuota foto tidak valid.")
                # One OPM upload may contain several line folders (A, B, ...).
                # Inventory corrections are authoritative; split the FIFO stream
                # into one Core job per line instead of rejecting valid multi-line
                # field archives merely because the form's legacy code is singular.
                grouped_opm: dict[str, list[tuple[dict, str]]] = {}
                for item, photo_path in zip(inventory_result["items"], ordered_paths):
                    line_code = str(item.get("group_code") or "").strip().upper()
                    if not line_code:
                        raise HTTPException(422, "Setiap foto OPM FAT wajib memiliki kode Line yang telah dikonfirmasi.")
                    grouped_opm.setdefault(line_code, []).append((item, photo_path))
                actual_groups = {code: len(pairs) for code, pairs in grouped_opm.items()}
                expected_groups = {code: count for code, count in requested_groups.items() if count > 0}
                if requested_groups and actual_groups != expected_groups:
                    raise HTTPException(422, f"Jumlah foto OPM FAT tidak cocok. Inventaris: {actual_groups}; formulir: {requested_groups}.")
                for line_code, pairs in grouped_opm.items():
                    line_spec = dict(spec)
                    line_spec["code"] = line_code
                    line_spec["start_sheet_number"] = min(int(item.get("sheet_number") or 1) for item, _ in pairs)
                    line_spec["update_captions"] = bool(spec.get("update_captions", False))
                    line_spec["precompressed_paths"] = [photo_path for _, photo_path in pairs if photo_path in precompressed_set]
                    core_jobs.append({"workflow": core_wf, "progress_workflow": ui_wf, "photo_paths": [photo_path for _, photo_path in pairs], "spec": line_spec})
            elif ui_wf != "opm_fat":
                core_jobs.append({"workflow":core_wf, "progress_workflow":ui_wf, "photo_paths":ordered_paths, "spec":spec})
        if not core_jobs:
            raise HTTPException(422, "Tidak ada foto yang dapat dibuat menjadi sheet. Periksa blok caption Distribution yang kosong atau workflow aktif.")
        # Site ID remains optional; the four project identity fields are mandatory.
        try:
            result = await run_in_threadpool(engine.generate_batch, workbook_source, str(workdir / ("FINAL_ATP" + (Path(workbook_source).suffix if workbook_source else ".xlsx"))), core_jobs, identity, report_progress)
        except (ValueError, KeyError, FileExistsError) as exc:
            raise HTTPException(422, str(exc)) from exc
        output = result.get("output_file")
        if not output or not Path(output).is_file():
            raw_findings = [f.model_dump(mode="json") if hasattr(f, "model_dump") else f for f in result.get("findings", [])]
            errors_first = sorted(raw_findings, key=lambda x: 0 if (isinstance(x, dict) and x.get("severity") == "error") else 1)
            first_err = next((x.get("message") for x in errors_first if isinstance(x, dict) and x.get("severity") == "error"), None)
            msg = f"Core gagal menghasilkan workbook: {first_err}" if first_err else "Core gagal menghasilkan workbook"
            raise HTTPException(422, {"message": msg, "findings": errors_first[:10]})
        output_path = Path(output)
        safe_project = "".join(c for c in str(manifest.get("project_name") or "") if c.isalnum() or c in "-_ ").strip() or ""
        if not safe_project:
            raise HTTPException(422, "Nama file output tidak valid.")
        if safe_project.lower().endswith(".xlsx"):
            safe_project = safe_project[:-5].rstrip(" .") or "Workbook Dokumentasi"
        output_ext = output_path.suffix.lower()
        final_name = f"{safe_project}{output_ext}"
        media_type = ("application/vnd.ms-excel.sheet.macroEnabled.12" if output_ext == ".xlsm" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        # Publish a stable internal artifact before exposing Preview/Download.
        internal_name = "artifact" + output_ext
        artifact_path = workdir / internal_name
        if output_path.resolve() != artifact_path.resolve():
            os.replace(output_path, artifact_path)
        artifact_digest = hashlib.sha256()
        artifact_size_for_hash = max(1, artifact_path.stat().st_size)
        hashed_bytes = 0
        with artifact_path.open("rb") as artifact_file:
            while True:
                block = artifact_file.read(1024 * 1024)
                if not block:
                    break
                artifact_digest.update(block); hashed_bytes += len(block)
                with progress_lock:
                    progress_state.update({"status":"running", "stage_id":"artifact_hash",
                        "stage_label":"Memverifikasi integritas artefak",
                        "message":f"Menghitung SHA-256: {hashed_bytes:,} / {artifact_size_for_hash:,} byte",
                        "current_operation":f"Menghitung SHA-256: {hashed_bytes:,} / {artifact_size_for_hash:,} byte",
                        "percent":97 + min(2, int(hashed_bytes * 2 / artifact_size_for_hash))})
                    _write_job_progress(workdir, progress_state)
        artifact_hash = artifact_digest.hexdigest()
        artifact_meta = {"internal_name": internal_name, "filename": final_name,
                         "sha256": artifact_hash, "size_bytes": artifact_path.stat().st_size}
        diagnostic_result = {k: v for k, v in result.items() if k != "plan"}
        if "findings" in diagnostic_result:
            diagnostic_result["findings"] = [
                item.model_dump(mode="json") if hasattr(item, "model_dump") else item
                for item in diagnostic_result["findings"]
            ]
        job_manifest = {"job_id": job_id, "site_identity": identity, "core_version": "0.12.0",
                        "inventory": inventory_summaries, "warnings": generation_warnings,
                        "last_access_at": time.time(), "artifact": artifact_meta,
                        "dokumen_atp": ({"feeder_detected": (dokumen_atp_data or {}).get("detected", {}).get("feeder", False),
                                         "distribution_detected": (dokumen_atp_data or {}).get("detected", {}).get("distribution", False)} if dokumen_atp_data else None),
                        "result": diagnostic_result}
        (workdir / "job_manifest.json").write_text(json.dumps(job_manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        with progress_lock:
            progress_state.update({"status": "completed", "stage_id": "completed",
                "stage_label": "Selesai dan tervalidasi",
                "message": "Workbook berhasil dibuat, divalidasi, dan artefak tersimpan.",
                "percent": 100, "artifact": {"filename": final_name, "sha256": artifact_hash,
                "size_bytes": artifact_meta["size_bytes"]}})
            _write_job_progress(workdir, progress_state)
        _cleanup_job_payload_keep_artifact(workdir, internal_name)
        try:
            os.utime(workdir, None)
        except OSError:
            pass
        response_headers = {
            "X-WG-Job-ID": job_id,
            "X-WG-Artifact-SHA256": artifact_hash,
            "X-WG-Artifact-Size": str(artifact_meta["size_bytes"]),
            "X-WG-Download-URL": f"/api/jobs/{job_id}/download",
        }
        if generation_warnings:
            import urllib.parse
            visible_warnings = generation_warnings[:20]
            if len(generation_warnings) > 20:
                visible_warnings.append(f"{len(generation_warnings) - 20} pengecualian lain tidak ditampilkan di notifikasi ringkas.")
            response_headers["X-WG-Warnings"] = urllib.parse.quote(json.dumps(visible_warnings, ensure_ascii=False))
            response_headers["X-WG-Warnings-Count"] = str(len(generation_warnings))
        _release_global_job_lock(global_lock)
        JOB_SEMAPHORE.release()
        global_lock = None
        return FileResponse(artifact_path, media_type=media_type, filename=final_name, headers=response_headers)
    except Exception as exc:
        try:
            if workdir_created and workdir.exists() and (workdir / "job_progress.json").is_file():
                state = json.loads((workdir / "job_progress.json").read_text(encoding="utf-8"))
                detail = getattr(exc, "detail", None)
                error_text = str(detail if detail is not None else exc)[:1000]
                error_code = f"HTTP_{getattr(exc, 'status_code', 500)}" if isinstance(exc, HTTPException) else type(exc).__name__
                state.update({"status": "failed", "stage_id": "request_failed", "stage_label": "Proses gagal", "message": error_text, "error_message": error_text, "error_code": error_code})
                workflow_map = state.get("workflows", {})
                failed_one = any(item.get("status") == "failed" for item in workflow_map.values())
                for workflow_state in workflow_map.values():
                    if workflow_state.get("status") == "running" or (not failed_one and workflow_state.get("status") == "queued"):
                        workflow_state.update({"status": "failed", "stage_id": "request_failed", "stage_label": "Proses gagal", "message": error_text, "error_message": error_text, "error_code": error_code})
                        failed_one = True
                _write_job_progress(workdir, state)
                _cleanup_job_payload_keep_progress(workdir)
        except Exception:
            if workdir_created:
                _cleanup(workdir)
        if global_lock is not None:
            _release_global_job_lock(global_lock)
            JOB_SEMAPHORE.release()
        raise

def _cleanup_job_payload_keep_artifact(path: Path, artifact_name: str):
    """Discard uploaded sources after success while retaining artifact and job metadata."""
    import shutil
    keep = {"job_progress.json", "job_manifest.json", artifact_name}
    for child in Path(path).iterdir():
        if child.name in keep:
            continue
        try:
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)
        except OSError:
            continue


def _cleanup_job_payload_keep_progress(path: Path):
    """Discard uploaded inputs after failure while retaining the small status record until TTL."""
    import shutil
    for child in path.iterdir():
        if child.name == "job_progress.json":
            continue
        try:
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)
        except OSError:
            continue


def _cleanup_and_release(path: Path, global_lock=None, session_paths=None):
    if (Path(path) / "job_progress.json").is_file():
        _cleanup_job_payload_keep_progress(Path(path))
    else:
        _cleanup(path)
    for session_path in session_paths or []:
        _cleanup(Path(session_path))
    _release_global_job_lock(global_lock)
    JOB_SEMAPHORE.release()

def _cleanup(path: Path):
    import shutil
    shutil.rmtree(path, ignore_errors=True)
