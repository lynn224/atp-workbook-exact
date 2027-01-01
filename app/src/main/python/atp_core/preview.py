from __future__ import annotations
import shutil, subprocess
from pathlib import Path
from .models import Finding

def render_workbook_pdf(workbook_path: str, output_dir: str, timeout_seconds: int = 120) -> tuple[str | None, list[Finding]]:
    """Render a temporary workbook copy with LibreOffice; never modifies source workbook."""
    exe=shutil.which('libreoffice') or shutil.which('soffice')
    if not exe:
        return None,[Finding(code='PREVIEW_RENDERER_MISSING',message='LibreOffice/soffice tidak tersedia; preview PDF tidak dapat dibuat.')]
    src=Path(workbook_path).resolve(); out=Path(output_dir).resolve(); out.mkdir(parents=True,exist_ok=True)
    pdf=out/(src.stem+'.pdf')
    pdf.unlink(missing_ok=True)
    try:
        proc=subprocess.run([exe,'--headless','--convert-to','pdf','--outdir',str(out),str(src)],capture_output=True,text=True,timeout=timeout_seconds)
        if proc.returncode != 0 or not pdf.exists():
            return None,[Finding(code='PREVIEW_RENDER_FAILED',message=(proc.stderr or proc.stdout or 'LibreOffice render gagal').strip(),severity='warning')]
        return str(pdf),[]
    except subprocess.TimeoutExpired:
        return None,[Finding(code='PREVIEW_RENDER_TIMEOUT',message='Render preview melewati batas waktu.',severity='warning')]
