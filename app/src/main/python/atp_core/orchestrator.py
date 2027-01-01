"""Project-level workflow orchestration facade."""
from __future__ import annotations
from pathlib import Path
from .project_config import ProjectConfig, ProjectConfigurationManager
from .service import ATPService


class ProjectOrchestrator:
    def __init__(self, service: ATPService | None = None):
        self.service = service or ATPService()
        self.config_manager = ProjectConfigurationManager()

    def validate(self, project: ProjectConfig | dict | str | Path) -> ProjectConfig:
        return project if isinstance(project, ProjectConfig) else self.config_manager.validate(project)

    def plan_summary(self, project: ProjectConfig | dict | str | Path) -> dict:
        config = self.validate(project)
        rows = []
        for index, job in enumerate(config.jobs, 1):
            photo_count = 0
            missing = []
            for raw in job.photo_paths:
                path = Path(raw)
                if not path.exists():
                    missing.append(str(path))
                elif path.is_file():
                    photo_count += 1
                elif path.is_dir():
                    # Do not recursively enumerate potentially huge photo trees
                    # during preflight; actual bounded archive/file scanning occurs
                    # once inside the workflow service.
                    photo_count = None
            rows.append({"index": index, "workflow": job.workflow.value, "photo_sources": job.photo_paths, "estimated_files": photo_count, "missing_sources": missing, "spec": job.spec})
        return {"project_name": config.project_name, "output": config.output, "jobs": rows, "ready": all(not row["missing_sources"] for row in rows)}

    def execute(self, project: ProjectConfig | dict | str | Path) -> dict:
        config = self.validate(project)
        summary = self.plan_summary(config)
        if not summary["ready"]:
            raise FileNotFoundError(f"Sumber foto tidak ditemukan: {summary}")
        payload = self.config_manager.to_batch_payload(config)
        return self.service.generate_batch(None, payload["output"], payload["jobs"], payload["site_identity"])
