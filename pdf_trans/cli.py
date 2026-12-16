"""pdf-trans CLI: init / run / resume / status."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from pdf_trans import DEFAULT_MODEL_ID, DEFAULT_REGION, __version__
from pdf_trans.job import Job
from pdf_trans.pages import parse_pages, pages_label
from pdf_trans.pipeline import resume_pipeline, run_pipeline
from pdf_trans.report import format_status, write_sidecar


def _add_aws_args(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--aws-profile",
        default=None,
        help=(
            "Optional AWS shared-config profile. If omitted, uses the default "
            "credential chain (env vars, default profile, instance/task role, etc.)."
        ),
    )
    p.add_argument(
        "--region",
        default=DEFAULT_REGION,
        help=f"AWS region (default {DEFAULT_REGION})",
    )
    p.add_argument(
        "--model-id",
        default=DEFAULT_MODEL_ID,
        help=f"Bedrock model id (default {DEFAULT_MODEL_ID})",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pdf-trans",
        description=(
            "Translate English PDF pages to readable Chinese Markdown via Amazon Bedrock."
        ),
    )
    parser.add_argument("--version", action="version", version=f"pdf-trans {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    init_p = sub.add_parser("init", help="Create a job directory from a source PDF")
    init_p.add_argument("pdf", type=Path, help="Source English PDF")
    init_p.add_argument("--out", type=Path, required=True, help="Job output directory")
    init_p.add_argument("--pages", default=None, help="Page range, e.g. 10-30 or 1,5-7")
    init_p.add_argument("--domain", default=None, help="Optional domain hint for the translator")
    init_p.add_argument("--concurrency", type=int, default=4)
    init_p.add_argument(
        "--dry-run",
        action="store_true",
        help="Use mock translator (no Bedrock calls); for local pipeline tests",
    )
    _add_aws_args(init_p)

    run_p = sub.add_parser("run", help="Run or continue the translation pipeline")
    run_p.add_argument("job", type=Path, help="Job directory")
    run_p.add_argument("--pages", default=None, help="Override page range")
    run_p.add_argument(
        "--from",
        dest="from_stage",
        default=None,
        choices=["extract", "segment", "translate", "compose"],
    )
    run_p.add_argument("--concurrency", type=int, default=None)
    run_p.add_argument("--dry-run", action="store_true", help="Force mock translator for this run")
    _add_aws_args(run_p)

    resume_p = sub.add_parser("resume", help="Resume from the last incomplete phase")
    resume_p.add_argument("job", type=Path)

    status_p = sub.add_parser("status", help="Show job progress and token usage")
    status_p.add_argument("job", type=Path)

    export_p = sub.add_parser("export-sidecar", help="Write en/zh sidecar JSONL")
    export_p.add_argument("job", type=Path)
    export_p.add_argument("-o", "--output", type=Path, default=None)

    return parser


def cmd_init(args: argparse.Namespace) -> int:
    job = Job.init(
        args.pdf,
        args.out,
        pages=args.pages,
        aws_profile=args.aws_profile,
        region=args.region,
        model_id=args.model_id,
        domain=args.domain,
        dry_run=args.dry_run,
        concurrency=args.concurrency,
    )
    meta = job.load_meta()
    print(f"Initialized job at {job.root}")
    print(f"pages={meta['pages_label']} ({len(meta['pages'])} pages)")
    print(f"model_id={meta['model_id']} region={meta['region']} dry_run={meta['dry_run']}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    job = Job(args.job)
    if not job.meta_path.exists():
        print(f"Not a job directory: {job.root}", file=sys.stderr)
        return 1
    meta = job.load_meta()

    if args.aws_profile is not None:
        meta["aws_profile"] = args.aws_profile
    if args.region:
        meta["region"] = args.region
    if args.model_id:
        meta["model_id"] = args.model_id
    if args.concurrency is not None:
        meta["concurrency"] = args.concurrency
    if args.dry_run:
        meta["dry_run"] = True
    # Keep prompt_ver current for new runs
    from pdf_trans import PROMPT_VER

    meta["prompt_ver"] = PROMPT_VER
    meta["output"] = "markdown"

    if args.pages:
        page_list = parse_pages(args.pages, int(meta["page_count"]))
        meta["pages"] = page_list
        meta["pages_label"] = pages_label(page_list)

    job.save_meta(meta)
    run_pipeline(job, from_stage=args.from_stage)
    print(format_status(job))
    print(f"output={job.output_md if job.output_md.exists() else '(pending)'}")
    return 0


def cmd_resume(args: argparse.Namespace) -> int:
    job = Job(args.job)
    if not job.meta_path.exists():
        print(f"Not a job directory: {job.root}", file=sys.stderr)
        return 1
    resume_pipeline(job)
    print(format_status(job))
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    job = Job(args.job)
    if not job.meta_path.exists():
        print(f"Not a job directory: {job.root}", file=sys.stderr)
        return 1
    print(format_status(job))
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    job = Job(args.job)
    write_sidecar(job)
    dest = args.output or job.sidecar_path
    if args.output and args.output.resolve() != job.sidecar_path.resolve():
        dest.write_text(job.sidecar_path.read_text(encoding="utf-8"), encoding="utf-8")
    print(f"Wrote {dest}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers = {
        "init": cmd_init,
        "run": cmd_run,
        "resume": cmd_resume,
        "status": cmd_status,
        "export-sidecar": cmd_export,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
