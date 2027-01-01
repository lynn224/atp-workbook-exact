"""Validated project configuration and persistence helpers."""
from __future__ import annotations
import json
from pathlib import Path
from typing import Any
from pydantic import BaseModel, Field, ConfigDict, model_validator
from .models import SiteIdentityInput, Workflow


class ProjectJob(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workflow: Workflow
    photo_paths: list[str] = Field(default_factory=list)
    spec: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_job(self):
        if not self.photo_paths:
            raise ValueError(f"Workflow {self.workflow.value}: photo_paths wajib diisi")
        if any(not str(p).strip() for p in self.photo_paths):
            raise ValueError(f"Workflow {self.workflow.value}: photo_paths tidak boleh kosong")
        return self


class ProjectConfig(BaseModel):
    """User-facing project manifest; independent of UI and transport."""
    model_config = ConfigDict(extra="forbid")
    project_name: str = "ATP Project"
    output: str
    site_identity: SiteIdentityInput
    jobs: list[ProjectJob]
    schema_version: str = "1.0"

    @model_validator(mode="after")
    def validate_project(self):
        if not self.output.strip():
            raise ValueError("Lokasi output wajib diisi")
        if not self.jobs:
            raise ValueError("Minimal satu workflow harus dipilih")
        # Multiple jobs of the same workflow are permitted; the orchestrator
        # preserves their declared order within that workflow family.
        return self


class ProjectConfigurationManager:
    def validate(self, payload: dict | str | Path) -> ProjectConfig:
        if isinstance(payload, (str, Path)):
            raw = json.loads(Path(payload).read_text(encoding="utf-8"))
        else:
            raw = payload
        return ProjectConfig.model_validate(raw)

    def load(self, path: str | Path) -> ProjectConfig:
        return self.validate(path)

    def save(self, config: ProjectConfig, path: str | Path) -> Path:
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(destination.name + ".tmp")
        temporary.write_text(config.model_dump_json(indent=2), encoding="utf-8")
        temporary.replace(destination)
        return destination

    def to_batch_payload(self, config: ProjectConfig) -> dict:
        return {
            "output": config.output,
            "site_identity": config.site_identity.model_dump(exclude_none=True),
            "jobs": [job.model_dump(mode="json") for job in config.jobs],
        }
