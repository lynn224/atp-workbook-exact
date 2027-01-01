from __future__ import annotations
import argparse
import json
from pathlib import Path
from .service import ATPService


def main():
    parser = argparse.ArgumentParser(prog="atp-core")
    sub = parser.add_subparsers(dest="cmd", required=True)
    scan = sub.add_parser("scan")
    scan.add_argument("paths", nargs="+")
    validate = sub.add_parser("validate")
    validate.add_argument("workbook")
    generate = sub.add_parser("generate")
    generate.add_argument("workbook")
    generate.add_argument("output")
    generate.add_argument("workflow", choices=["pole", "fat_line", "fdt", "before_splitter", "after_splitter", "opm", "punchlist"])
    generate.add_argument("--spec", required=True, help="File JSON berisi aturan workflow")
    config_group = generate.add_mutually_exclusive_group()
    config_group.add_argument("--profile", help="Template profile JSON yang fingerprint-nya harus cocok")
    config_group.add_argument("--config", help="EngineConfig JSON")
    generate.add_argument("photos", nargs="+")
    preview = sub.add_parser("preview")
    preview.add_argument("workbook")
    preview.add_argument("output_dir")
    profile_save = sub.add_parser("profile-save")
    profile_save.add_argument("workbook")
    profile_save.add_argument("profile")
    profile_save.add_argument("--name", default="default")
    profile_save.add_argument("--config", help="EngineConfig JSON yang disimpan ke profile")
    profile_check = sub.add_parser("profile-check")
    profile_check.add_argument("workbook")
    profile_check.add_argument("profile")
    profile_check.add_argument("--allow-mismatch", action="store_true")
    batch = sub.add_parser("generate-batch")
    batch.add_argument("workbook")
    batch.add_argument("output")
    batch.add_argument("--jobs", required=True, help="JSON file berisi array jobs workflow dan photo_paths")
    batch_config = batch.add_mutually_exclusive_group()
    batch_config.add_argument("--profile", help="Template profile JSON yang fingerprint-nya harus cocok")
    batch_config.add_argument("--config", help="EngineConfig JSON")
    args = parser.parse_args()
    service = ATPService()
    config_path = getattr(args, "config", None)
    profile_path = getattr(args, "profile", None)
    if args.cmd in {"generate", "generate-batch"}:
        if config_path:
            from .config import load_config
            service = ATPService(load_config(config_path))
        elif profile_path:
            from .profiles import load_template_profile
            config, _ = load_template_profile(args.workbook, profile_path)
            service = ATPService(config)
    elif args.cmd == "profile-save" and config_path:
        from .config import load_config
        service = ATPService(load_config(config_path))
    if args.cmd == "scan":
        photos, findings = service.inspect_photos(args.paths)
        result = {"photos": [p.model_dump(mode="json") for p in photos], "findings": [f.model_dump(mode="json") for f in findings]}
    elif args.cmd == "validate":
        findings = service.validate_workbook(args.workbook)
        result = {"valid": not any(f.severity == "error" for f in findings), "findings": [f.model_dump(mode="json") for f in findings]}
    elif args.cmd == "preview":
        pdf, findings = service.render_preview(args.workbook, args.output_dir)
        result = {"pdf": pdf, "findings": [f.model_dump(mode="json") for f in findings]}
    elif args.cmd == "profile-save":
        from .profiles import save_template_profile
        if args.config:
            from .config import load_config
            service = ATPService(load_config(args.config))
        result = save_template_profile(args.workbook, service.config, args.profile, name=args.name)
    elif args.cmd == "profile-check":
        from .profiles import load_template_profile
        config, metadata = load_template_profile(args.workbook, args.profile, require_fingerprint_match=not args.allow_mismatch)
        result = {"metadata": metadata, "config": config.model_dump(mode="json")}
    elif args.cmd == "generate-batch":
        jobs = json.loads(Path(args.jobs).read_text(encoding="utf-8"))
        result = service.generate_batch(args.workbook, args.output, jobs)
        result["findings"] = [f.model_dump(mode="json") if hasattr(f, "model_dump") else f for f in result.get("findings", [])]
    else:
        spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
        generated = service.generate(args.workbook, args.output, args.photos, args.workflow, spec)
        plan = generated.pop("plan", None)
        result = {**generated, "plan": plan.model_dump(mode="json") if plan else None}
        result["findings"] = [f.model_dump(mode="json") for f in result.get("findings", [])]
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
