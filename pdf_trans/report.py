"""report.md and sidecar.jsonl."""

from __future__ import annotations

import json

from pdf_trans.job import Job
from pdf_trans.segment import load_blocks


def write_sidecar(job: Job) -> None:
    blocks = load_blocks(job)
    with job.sidecar_path.open("w", encoding="utf-8") as f:
        for b in blocks:
            f.write(
                json.dumps(
                    {
                        "page": b.get("page"),
                        "pages": b.get("pages"),
                        "block_id": b.get("id"),
                        "role": b.get("role"),
                        "en": b.get("text_en"),
                        "zh": b.get("text_zh"),
                        "status": b.get("status"),
                        "stitched": bool(b.get("stitched")),
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )


def write_report(job: Job, font_warnings: list[str] | None = None) -> None:
    meta = job.load_meta()
    state = job.load_state()
    pages = meta.get("pages") or []
    tokens = state.tokens
    blocks = load_blocks(job)
    skipped = sum(1 for b in blocks if b.get("role") == "image_skip")
    page_breaks = sum(1 for b in blocks if b.get("role") == "page_break")

    lines = [
        "# pdf-trans report",
        "",
        f"- **page_range**: `{meta.get('pages_label')}` ({len(pages)} source pages)",
        f"- **primary_output**: `{job.output_md.name}` (Chinese Markdown)",
        f"- **model_id**: `{meta.get('model_id')}`",
        f"- **region**: `{meta.get('region')}`",
        f"- **aws_profile**: `{meta.get('aws_profile') or '(default credential chain)'}`",
        f"- **dry_run**: `{meta.get('dry_run')}`",
        f"- **phase**: `{state.phase}`",
        "",
        "## Tokens",
        "",
        f"- **input**: {tokens.input}",
        f"- **output**: {tokens.output}",
        f"- **total**: {tokens.total}",
        f"- **calls**: {tokens.calls}",
        f"- **cache_hits**: {tokens.cache_hits}",
        "",
        "## Blocks",
        "",
        f"- translate units total: {state.blocks_total}",
        f"- done: {state.blocks_done}",
        f"- failed: {state.blocks_failed}",
        f"- chunks: {state.chunks_done}/{state.chunks_total}",
        f"- image/OCR skips: {skipped}",
        f"- page-break markers: {page_breaks}",
        f"- cross-page stitches: {meta.get('cross_page_stitches', 0)}",
        "",
        "## OCR",
        "",
        f"- needs_ocr pages: {state.needs_ocr_pages or 'none'}",
        "",
    ]
    if state.errors:
        lines.extend(["## Notes / errors", ""])
        for e in state.errors[:50]:
            lines.append(f"- {e}")
        lines.append("")

    job.report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def format_status(job: Job) -> str:
    meta = job.load_meta()
    state = job.load_state()
    t = state.tokens
    out = str(job.output_md) if job.output_md.exists() else "(pending)"
    return "\n".join(
        [
            f"job={job.root}",
            f"phase={state.phase}",
            f"pages={meta.get('pages_label')} ({len(meta.get('pages') or [])} pages)",
            f"blocks={state.blocks_done}/{state.blocks_total}  failed={state.blocks_failed}",
            f"chunks={state.chunks_done}/{state.chunks_total}",
            f"tokens: input={t.input}  output={t.output}  total={t.total}  (cache_hits={t.cache_hits}, calls={t.calls})",
            f"output_md={out}",
            f"needs_ocr={state.needs_ocr_pages or []}",
            f"updated_at={state.updated_at}",
        ]
    )
