from __future__ import annotations
import hashlib, os, re, stat, zipfile, tempfile
from pathlib import Path, PurePosixPath
from PIL import Image
from .models import PhotoAsset, Finding

SUPPORTED = {"JPEG", "PNG", "BMP", "GIF"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".tif", ".tiff", ".webp", ".heic"}

def _digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()

def _natural_key(value: str):
    return [int(part) if part.isdigit() else part.casefold() for part in re.split(r"(\d+)", value)]

def scan_photo_paths(paths: list[str | Path], progress_callback=None) -> tuple[list[PhotoAsset], list[Finding]]:
    photos, findings, seen = [], [], set()
    index = 0
    candidates_by_source = [sorted(p.rglob("*") if p.is_dir() else [p], key=lambda x: _natural_key(str(x.relative_to(p)) if p.is_dir() else x.name)) for p in map(Path, paths)]
    total_candidates = sum(len(candidates) for candidates in candidates_by_source)
    scanned_candidates = 0
    for raw, candidates in zip(paths, candidates_by_source):
        p = Path(raw)
        for f in candidates:
            scanned_candidates += 1
            if progress_callback:
                progress_callback("photo_scan", scanned_candidates, total_candidates, f.name)
            if not f.is_file() or f.suffix.casefold() not in IMAGE_EXTENSIONS:
                continue
            try:
                with Image.open(f) as im:
                    fmt = (im.format or "").upper()
                    im.verify()
                if fmt not in SUPPORTED:
                    findings.append(Finding(code="UNSUPPORTED_IMAGE", message=f"Format tidak didukung: {f}", context={"path": str(f), "format": fmt}))
                    continue
                digest = _digest(f)
                index += 1
                if digest in seen:
                    # A byte-identical image is a warning, not a rejection. Keep
                    # every source item in inventory; users decide whether to remove it.
                    findings.append(Finding(code="DUPLICATE_PHOTO", message=f"Foto duplikat terdeteksi (tetap dipertahankan): {f}", context={"path": str(f), "sha256": digest}))
                else:
                    seen.add(digest)
                relative = str(f.relative_to(p)) if p.is_dir() else f.name
                photos.append(PhotoAsset(path=str(f.resolve()), relative_path=relative, filename=f.name, sha256=digest, size_bytes=f.stat().st_size, format=fmt, source_index=index))
            except Exception as exc:
                findings.append(Finding(code="INVALID_IMAGE", message=f"File gambar rusak/tidak terbaca: {f}: {exc}", severity="error", context={"path": str(f)}))
    return photos, findings

def safe_extract_archives(archive_paths: list[str | Path], dest: str | Path, *, max_depth: int = 4, max_files: int = 10000, max_bytes: int = 2_000_000_000, progress_callback=None) -> list[Path]:
    """Extract ZIPs recursively while preserving every archive's folder context.

    Nested archives are unpacked into a directory named after the nested ZIP,
    preventing same-named files from unrelated nested folders from colliding.
    Limits apply cumulatively across the complete archive tree.
    """
    root = Path(dest).resolve(); root.mkdir(parents=True, exist_ok=True)
    extracted: list[Path] = []; total_bytes = 0; total_files = 0
    queue = [(Path(p), 0, root) for p in archive_paths]
    while queue:
        archive, depth, base = queue.pop(0)
        if depth >= max_depth:
            raise ValueError(f"Batas kedalaman ZIP bertingkat terlampaui: {archive.name}")
        base = base.resolve()
        if root not in base.parents and base != root:
            raise ValueError("Lokasi ekstraksi ZIP keluar dari direktori kerja.")
        with zipfile.ZipFile(archive) as zf:
            archive_entries = zf.infolist()
            archive_total = max(1, len(archive_entries))
            for archive_index, info in enumerate(archive_entries, 1):
                if info.is_dir():
                    continue
                mode = (info.external_attr >> 16) & 0xFFFF
                if stat.S_ISLNK(mode):
                    raise ValueError(f"ZIP symlink ditolak: {info.filename}")
                rel = PurePosixPath(info.filename)
                if rel.is_absolute() or ".." in rel.parts or "\\" in info.filename:
                    raise ValueError(f"Path ZIP tidak aman: {info.filename}")
                total_files += 1; total_bytes += info.file_size
                if total_files > max_files or total_bytes > max_bytes:
                    raise ValueError("Batas jumlah file atau ukuran hasil ekstraksi ZIP terlampaui")
                if info.file_size and info.compress_size == 0:
                    raise ValueError(f"Rasio kompresi ZIP tidak valid: {info.filename}")
                if info.compress_size and info.file_size / info.compress_size > 1000:
                    raise ValueError(f"Rasio kompresi ZIP terlalu tinggi: {info.filename}")
                target = (base / Path(*rel.parts)).resolve()
                if base not in target.parents and target != base:
                    raise ValueError(f"Path ZIP keluar dari folder ekstraksi: {info.filename}")
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.exists():
                    raise ValueError(f"File ZIP duplikat/bertabrakan: {info.filename}")
                with zf.open(info) as src, target.open("xb") as dst:
                    written = 0
                    while True:
                        block = src.read(1024 * 1024)
                        if not block: break
                        written += len(block)
                        if written > info.file_size or written > max_bytes:
                            raise ValueError(f"Ukuran aktual file ZIP melebihi batas: {info.filename}")
                        dst.write(block)
                extracted.append(target)
                if progress_callback:
                    progress_callback("zip_extract", archive_index, archive_total, f"{archive.name} → {info.filename}")
                if target.suffix.casefold() == ".zip":
                    nested_base = target.parent / target.stem
                    nested_base.mkdir(parents=True, exist_ok=True)
                    queue.append((target, depth + 1, nested_base))
    return extracted
