from __future__ import annotations
from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from .service import ATPService
from .project_config import ProjectConfigurationManager
from .orchestrator import ProjectOrchestrator
from .template_registry import TemplateRegistry
from .resource_limits import limited_resource, resource_status

app = FastAPI(title="Universal ATP Core API", version="0.12.0")
service = ATPService()
orchestrator = ProjectOrchestrator(service)
project_config_manager = ProjectConfigurationManager()


@app.get("/health")
def health():
    return {"status": "ok", "service": "universal-atp-core", "version": "0.12.0", "resources": resource_status()}


@app.get("/template/default")
def default_template():
    from .default_template import default_template_metadata
    return default_template_metadata()


@app.get("/templates/registry")
def template_registry():
    from .default_template import get_default_template_path
    try:
        with limited_resource("job") as acquired:
            if not acquired:
                raise HTTPException(503, "Template registry sedang sibuk.", headers={"Retry-After": "10"})
            entries = TemplateRegistry.inspect_workbook(get_default_template_path())
    except Exception as exc:
        raise HTTPException(500, f"Template registry gagal dibaca: {exc}") from exc
    return {"template_id": "atp-standard-id-v1", "templates": entries}


@app.post("/project/validate")
def validate_project(payload: dict):
    try:
        config = project_config_manager.validate(payload)
        summary = orchestrator.plan_summary(config)
        return {"valid": True, "project": config.model_dump(mode="json"), "summary": summary}
    except (ValueError, ValidationError, KeyError) as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/project/generate")
def generate_project(payload: dict):
    try:
        config = project_config_manager.validate(payload)
        with limited_resource("job") as acquired:
            if not acquired:
                raise HTTPException(503, "ATP Core sedang memproses pekerjaan lain. Coba kembali beberapa saat.", headers={"Retry-After": "15"})
            result = orchestrator.execute(config)
        result["project_name"] = config.project_name
        return result
    except HTTPException:
        raise
    except FileExistsError as exc:
        raise HTTPException(409, str(exc)) from exc
    except (ValueError, ValidationError, KeyError, FileNotFoundError) as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/inspect/photos")
def inspect_photos(payload: dict):
    paths = payload.get("paths") or []
    if not paths:
        raise HTTPException(400, "paths wajib diisi")
    with limited_resource("job") as acquired:
        if not acquired:
            raise HTTPException(503, "ATP Core sedang sibuk.", headers={"Retry-After": "10"})
        photos, findings = service.inspect_photos(paths)
    return {"photos": [p.model_dump() for p in photos], "findings": [f.model_dump() for f in findings]}


@app.post("/validate/workbook")
def validate_workbook(payload: dict):
    path = payload.get("workbook")
    if not path or not Path(path).is_file():
        raise HTTPException(400, "Workbook tidak ditemukan")
    with limited_resource("job") as acquired:
        if not acquired:
            raise HTTPException(503, "ATP Core sedang sibuk.", headers={"Retry-After": "10"})
        findings = service.validate_workbook(path)
    return {"valid": not any(f.severity == "error" for f in findings), "findings": [f.model_dump() for f in findings]}


@app.post("/generate")
def generate(payload: dict):
    workbook_value = payload.get("workbook")
    output_value = payload.get("output")
    workbook = Path(workbook_value or "")
    output = Path(output_value or "")
    photos = payload.get("photos") or []
    workflow = payload.get("workflow")
    spec = payload.get("spec") or {}
    if not workbook.is_file():
        raise HTTPException(400, "Workbook sumber tidak ditemukan")
    if not output_value:
        raise HTTPException(400, "Lokasi output wajib diisi")
    if workbook.resolve() == output.resolve():
        raise HTTPException(400, "Output tidak boleh menimpa workbook sumber")
    if not photos:
        raise HTTPException(400, "Daftar foto wajib diisi")
    if not workflow:
        raise HTTPException(400, "Workflow wajib diisi")
    try:
        with limited_resource("job") as acquired:
            if not acquired:
                raise HTTPException(503, "ATP Core sedang sibuk.", headers={"Retry-After": "15"})
            result = service.generate(str(workbook), str(output), photos, workflow, spec)
    except FileExistsError as exc:
        raise HTTPException(409, str(exc)) from exc
    except (ValueError, ValidationError, KeyError) as exc:
        raise HTTPException(422, str(exc)) from exc
    plan = result.pop("plan", None)
    result["plan"] = plan.model_dump(mode="json") if plan else None
    result["findings"] = [f.model_dump(mode="json") for f in result.get("findings", [])]
    return result


@app.post("/generate/batch")
def generate_batch(payload: dict):
    workbook_value = payload.get("workbook")
    output_value = payload.get("output")
    workbook = Path(workbook_value) if workbook_value else None
    if workbook is not None and not workbook.is_file():
        raise HTTPException(400, "Workbook sumber tidak ditemukan")
    if not output_value:
        raise HTTPException(400, "Lokasi output wajib diisi")
    if workbook is not None and workbook.resolve() == Path(output_value).resolve():
        raise HTTPException(400, "Output tidak boleh menimpa workbook sumber")
    try:
        with limited_resource("job") as acquired:
            if not acquired:
                raise HTTPException(503, "ATP Core sedang sibuk.", headers={"Retry-After": "15"})
            result = service.generate_batch(workbook, output_value, payload.get("jobs") or [], payload.get("site_identity"))
    except FileExistsError as exc:
        raise HTTPException(409, str(exc)) from exc
    except (ValueError, ValidationError, KeyError) as exc:
        raise HTTPException(422, str(exc)) from exc
    result["findings"] = [f.model_dump(mode="json") if hasattr(f, "model_dump") else f for f in result.get("findings", [])]
    return result


@app.post("/preview")
def render_preview(payload: dict):
    workbook_value = payload.get("workbook")
    workbook = Path(workbook_value or "")
    if not workbook.is_file():
        raise HTTPException(400, "Workbook tidak ditemukan")
    output_dir = payload.get("output_dir") or str(workbook.parent / ".atp_preview")
    with limited_resource("preview") as acquired:
        if not acquired:
            raise HTTPException(503, "Preview sedang digunakan pekerjaan lain.", headers={"Retry-After": "15"})
        pdf_path, findings = service.render_preview(workbook, output_dir, int(payload.get("timeout_seconds", 120)))
    if not pdf_path:
        raise HTTPException(422, {"message": "Preview PDF gagal dibuat", "findings": [f.model_dump(mode="json") for f in findings]})
    return FileResponse(pdf_path, media_type="application/pdf", filename=Path(pdf_path).name)


@app.get("/preview/ui", response_class=HTMLResponse)
def preview_ui():
    """Minimal PDF.js workbook preview adapter; workflow logic remains in ATPService."""
    page = Path(__file__).parent / "static" / "preview.html"
    if not page.is_file():
        raise HTTPException(404, "Preview UI asset tidak ditemukan")
    return HTMLResponse(page.read_text(encoding="utf-8"))


_static_dir = Path(__file__).parent / "static"
if _static_dir.is_dir():
    app.mount("/static", StaticFiles(directory=_static_dir), name="static")
