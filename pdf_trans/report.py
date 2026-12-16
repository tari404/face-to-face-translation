"""report.md and sidecar.jsonl."""

from __future__ import annotations

import json
from typing import Any

from pdf_trans.glossary import TermBank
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
                        "block_id": b.get("id"),
                        "role": b.get("role"),
                        "en": b.get("text_en"),
                        "zh": b.get("text_zh"),
                        "status": b.get("status"),
                        "cross_page_group_id": b.get("cross_page_group_id"),
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )


def write_report(job: Job, font_warnings: list[str] | None = None) -> None:
    meta = job.load_meta()
    state = job.load_state()
    bank = TermBank(job.terms_path)
    stats = bank.stats()
    pages = meta.get("pages") or []
    tokens = state.tokens

    lines = [
        "# pdf-trans report",
        "",
        f"- **page_range**: `{meta.get('pages_label')}` ({len(pages)} pages in output)",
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
        f"- total: {state.blocks_total}",
        f"- done: {state.blocks_done}",
        f"- failed: {state.blocks_failed}",
        f"- chunks: {state.chunks_done}/{state.chunks_total}",
        "",
        "## Layout / OCR",
        "",
        f"- needs_ocr pages: {state.needs_ocr_pages or 'none'}",
        f"- cross_page_reflow: {state.cross_page_reflow}",
        f"- overflow_blocks: {state.overflow_blocks}",
        f"- cross_page_groups (segment): {meta.get('cross_page_groups', 0)}",
        "",
        "## Glossary",
        "",
        f"- terms total: {stats['total']}",
        f"- introduced: {stats['introduced']}",
        f"- conflicts: {stats['conflicts']}",
        "",
    ]
    if font_warnings:
        lines.extend(["## Fonts", ""])
        for w in font_warnings:
            lines.append(f"- {w}")
        lines.append("")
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
    return "\n".join(
        [
            f"job={job.root}",
            f"phase={state.phase}",
            f"pages={meta.get('pages_label')} ({len(meta.get('pages') or [])} pages)",
            f"blocks={state.blocks_done}/{state.blocks_total}  failed={state.blocks_failed}",
            f"chunks={state.chunks_done}/{state.chunks_total}",
            f"tokens: input={t.input}  output={t.output}  total={t.total}  (cache_hits={t.cache_hits}, calls={t.calls})",
            f"needs_ocr={state.needs_ocr_pages or []}",
            f"updated_at={state.updated_at}",
        ]
    )
