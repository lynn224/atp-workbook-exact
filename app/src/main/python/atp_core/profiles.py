from __future__ import annotations
import hashlib, json
from pathlib import Path
from .models import EngineConfig

def workbook_fingerprint(path: str | Path) -> str:
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''): h.update(block)
    return h.hexdigest()

def save_template_profile(workbook_path: str | Path, config: EngineConfig, profile_path: str | Path, name: str='default') -> dict:
    data={'schema_version':'1.0','profile_name':name,'template_sha256':workbook_fingerprint(workbook_path),'config':config.model_dump(mode='json')}
    Path(profile_path).write_text(json.dumps(data,indent=2,ensure_ascii=False),encoding='utf-8')
    return data


def load_template_profile(workbook_path: str | Path, profile_path: str | Path, *, require_fingerprint_match: bool = True) -> tuple[EngineConfig, dict]:
    """Load a saved template profile and optionally enforce workbook fingerprint."""
    data = json.loads(Path(profile_path).read_text(encoding="utf-8"))
    if data.get("schema_version") != "1.0":
        raise ValueError(f"Unsupported template profile schema: {data.get('schema_version')}")
    expected = data.get("template_sha256")
    actual = workbook_fingerprint(workbook_path)
    if require_fingerprint_match and expected != actual:
        raise ValueError("Template fingerprint mismatch; profile does not belong to this workbook version")
    config = EngineConfig.model_validate(data.get("config") or {})
    metadata = {k: v for k, v in data.items() if k != "config"}
    metadata["fingerprint_matches"] = expected == actual
    return config, metadata
