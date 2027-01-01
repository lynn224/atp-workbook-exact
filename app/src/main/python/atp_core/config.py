from pathlib import Path
import json
from .models import EngineConfig

def load_config(path: str | Path | None = None) -> EngineConfig:
    if path is None or not Path(path).exists():
        return EngineConfig()
    return EngineConfig.model_validate_json(Path(path).read_text(encoding="utf-8"))

def save_config(config: EngineConfig, path: str | Path) -> None:
    Path(path).write_text(config.model_dump_json(indent=2), encoding="utf-8")
