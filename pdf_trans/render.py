"""Render Chinese-only PDF for selected pages (hybrid overlay / reflow)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pymupdf as fitz

from pdf_trans.fonts import resolve_fonts
from pdf_trans.job import Job
from pdf_trans.report import write_report, write_sidecar


def _load_layout(job: Job, page_no: int) -> dict[str, Any]:
    path = job.layout_dir / f"page-{page_no:04d}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _fontname_for(inst: dict[str, Any], font_sans: Path | None, font_serif: Path | None) -> str:
    serif = bool(inst.get("serif"))
    fontfile = font_serif if serif else font_sans
    if fontfile and fontfile.is_file():
        return "pdftransserif" if serif else "pdftranssans"
    # PyMuPDF built-in CJK font names
    return "china-ss" if serif else "china-s"


def _cover_and_write(
    page: fitz.Page,
    inst: dict[str, Any],
    font_sans: Path | None,
    font_serif: Path | None,
) -> None:
    mode = inst.get("mode")
    if mode in ("skip", None):
        return
    text = inst.get("text") or ""
    if not text.strip():
        return
    bbox = fitz.Rect(inst["bbox"])
    cover = fitz.Rect(bbox.x0 - 0.5, bbox.y0 - 0.5, bbox.x1 + 0.5, bbox.y1 + 0.5)
    page.draw_rect(cover, color=None, fill=(1, 1, 1), overlay=True)

    fontsize = float(inst.get("font_size") or 11)
    fontname = _fontname_for(inst, font_sans, font_serif)

    if mode == "overlay":
        rc = page.insert_textbox(
            bbox,
            text,
            fontname=fontname,
            fontsize=fontsize,
            align=fitz.TEXT_ALIGN_LEFT,
            color=(0, 0, 0),
        )
        if rc < 0:
            page.insert_textbox(
                bbox,
                text,
                fontname=fontname,
                fontsize=max(6.0, fontsize * 0.85),
                align=fitz.TEXT_ALIGN_LEFT,
                color=(0, 0, 0),
            )
        return

    lines = inst.get("lines") or [text]
    body = "\n".join(lines)
    rc = page.insert_textbox(
        bbox,
        body,
        fontname=fontname,
        fontsize=fontsize,
        align=fitz.TEXT_ALIGN_LEFT,
        color=(0, 0, 0),
    )
    if rc < 0:
        page.insert_textbox(
            bbox,
            body,
            fontname=fontname,
            fontsize=max(6.5, fontsize * 0.85),
            align=fitz.TEXT_ALIGN_LEFT,
            color=(0, 0, 0),
        )


def run_render(job: Job) -> Path:
    meta = job.load_meta()
    pages: list[int] = meta["pages"]
    job.out_dir.mkdir(parents=True, exist_ok=True)

    sans, serif, font_warnings = resolve_fonts(
        meta.get("font_sans"), meta.get("font_serif")
    )

    src = fitz.open(job.source_pdf)
    out = fitz.open()
    try:
        for page_no in pages:
            out.insert_pdf(src, from_page=page_no - 1, to_page=page_no - 1)
            page = out[-1]
            layout = _load_layout(job, page_no)

            if sans and sans.is_file():
                try:
                    page.insert_font(fontname="pdftranssans", fontfile=str(sans))
                except Exception:
                    pass
            if serif and serif.is_file():
                try:
                    page.insert_font(fontname="pdftransserif", fontfile=str(serif))
                except Exception:
                    pass

            for inst in layout.get("instructions") or []:
                _cover_and_write(page, inst, sans, serif)

            footer = f"原文第 {page_no} 页"
            try:
                page.insert_text(
                    fitz.Point(36, page.rect.height - 18),
                    footer,
                    fontsize=8,
                    fontname="china-s",
                    color=(0.4, 0.4, 0.4),
                )
            except Exception:
                page.insert_text(
                    fitz.Point(36, page.rect.height - 18),
                    f"orig p.{page_no}",
                    fontsize=8,
                    color=(0.4, 0.4, 0.4),
                )
    finally:
        src.close()

    out_path = job.output_pdf
    out.save(out_path, deflate=True, garbage=3)
    out.close()

    state = job.load_state()
    state.phase = "render"
    for w in font_warnings:
        if w not in state.errors:
            state.errors.append(w)
    job.save_state(state)

    write_sidecar(job)
    write_report(job, font_warnings=font_warnings)
    state = job.load_state()
    state.phase = "done"
    job.save_state(state)
    return out_path
