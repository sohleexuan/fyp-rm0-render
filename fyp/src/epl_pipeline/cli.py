"""Windows-friendly CLI. Local build and verification require no network."""

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from .acquisition import acquire
from .io import read_json
from .pipeline import run_pipeline, validate_config, verify_dataset


def main(argv=None):
    parser = argparse.ArgumentParser(description="EPL FYP Increment 1 pipeline")
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="Project root, defaults to current directory")
    sub = parser.add_subparsers(dest="command", required=True)
    acq = sub.add_parser("acquire", help="Download immutable real season CSVs")
    acq.add_argument("--config", default="config/pipeline.json")
    acq.add_argument("--snapshot", default=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"))
    build = sub.add_parser("build", help="Clean, feature-engineer, split and report from a frozen snapshot")
    build.add_argument("--config", default="config/pipeline.json")
    build.add_argument("--snapshot", required=True, type=Path)
    build.add_argument("--dataset-version", required=True)
    check = sub.add_parser("verify", help="Verify saved artifact integrity and quality status")
    check.add_argument("--dataset-version", required=True)
    args = parser.parse_args(argv)
    root = args.root.resolve()
    try:
        if args.command == "acquire":
            config = read_json(root / args.config)
            validate_config(config)
            print(acquire(root, config, args.snapshot))
        elif args.command == "build":
            summary = run_pipeline(root, root / args.snapshot, root / args.config, args.dataset_version)
            print(json.dumps({k: summary[k] for k in ("dataset_version", "status", "total_accepted", "total_quarantined", "total_duplicates", "core_ready_count", "blocking_errors")}, indent=2))
            return 0 if summary["status"] == "passed" else 2
        else:
            from .acquisition import safe_name
            version = safe_name(args.dataset_version)
            count = verify_dataset(root / "data/processed" / version)
            summary = read_json(root / "reports" / version / "quality_summary.json")
            print(f"Verified {count} matching rows; quality status: {summary['status']}")
            return 0 if summary["status"] == "passed" else 2
    except (ValueError, OSError, KeyError) as exc:
        parser.exit(2, f"Pipeline error: {exc}\n")
    return 0
