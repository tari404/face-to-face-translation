"""Compose Chinese Markdown from translated units (primary deliverable)."""

from __future__ import annotations

from pathlib import Path

from pdf_trans import PAGE_BREAK_MARKER
from pdf_trans.job import Job
from pdf_trans.report import write_report, write_sidecar
from pdf_trans.segment import load_blocks


def _heading_prefix(block: dict) -> str:
    size = float(block.get("font_size") or 12)
    # Coarse levels from relative size (single-column MVP)
    if size >= 18:
        return "# "
    if size >= 14:
        return "## "
    return "### "


def block_to_markdown(block: dict) -> str | None:
    role = block.get("role")
    page = block.get("page")
    pages = block.get("pages") or [page]

    if role == "junk":
        return None

    if role == "page_break":
        return f"\n{PAGE_BREAK_MARKER}\n"

    if role == "image_skip":
        reason = block.get("skip_reason") or "image"
        label = "图片" if reason == "image" else "不可译/需 OCR"
        return (
            f"\n> **[已跳过：{label} — 原文第 {page} 页]**\n\n"
            f"<!-- skipped: {reason} p.{page} -->\n"
        )

    zh = (block.get("text_zh") or "").strip()
    en = (block.get("text_en") or "").strip()
    if role in ("paragraph", "heading"):
        if not zh:
            # Fallback: keep English so the file stays readable, mark failure
            if en:
                return f"\n<!-- untranslated {block.get('id')} pages={pages} -->\n\n{en}\n"
            return None
        if role == "heading":
            return f"\n{_heading_prefix(block)}{zh}\n"
        return f"\n{zh}\n"

    return None


def compose_markdown(job: Job) -> str:
    blocks = load_blocks(job)
    blocks = sorted(blocks, key=lambda b: b.get("reading_order") or 0)
    parts: list[str] = []
    meta = job.load_meta()
    parts.append(f"<!-- pdf-trans pages={meta.get('pages_label')} -->\n")

    for b in blocks:
        md = block_to_markdown(b)
        if md:
            parts.append(md)

    text = "".join(parts)
    # Normalize excessive blank lines
    while "\n\n\n\n" in text:
        text = text.replace("\n\n\n\n", "\n\n\n")
    return text.strip() + "\n"


def run_compose(job: Job) -> Path:
    job.out_dir.mkdir(parents=True, exist_ok=True)
    md = compose_markdown(job)
    out_path = job.output_md
    out_path.write_text(md, encoding="utf-8")

    state = job.load_state()
    state.phase = "compose"
    job.save_state(state)

    write_sidecar(job)
    write_report(job)
    state = job.load_state()
    state.phase = "done"
    job.save_state(state)
    return out_path
