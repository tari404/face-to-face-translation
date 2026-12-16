"""PyMuPDF text extraction (no OCR)."""

from __future__ import annotations

import json
from typing import Any

import pymupdf as fitz

from pdf_trans.job import Job


def extract_page(doc: fitz.Document, page_index0: int) -> dict[str, Any]:
    page = doc[page_index0]
    page_no = page_index0 + 1
    d = page.get_text("dict", flags=fitz.TEXT_PRESERVE_WHITESPACE)
    spans: list[dict[str, Any]] = []
    images: list[dict[str, Any]] = []
    char_count = 0

    for bi, block in enumerate(d.get("blocks") or []):
        if block.get("type") != 0:
            bbox = list(block.get("bbox") or [0, 0, 0, 0])
            images.append(
                {
                    "id": f"p{page_no}-img{bi}",
                    "bbox": bbox,
                    "kind": "image",
                }
            )
            continue
        for li, line in enumerate(block.get("lines") or []):
            for si, span in enumerate(line.get("spans") or []):
                text = span.get("text") or ""
                if not text.strip():
                    continue
                bbox = list(span.get("bbox") or [0, 0, 0, 0])
                char_count += len(text.strip())
                spans.append(
                    {
                        "id": f"p{page_no}-blk{bi}-ln{li}-sp{si}",
                        "text": text,
                        "bbox": bbox,
                        "font": span.get("font") or "",
                        "size": float(span.get("size") or 0),
                        "flags": int(span.get("flags") or 0),
                        "color": span.get("color"),
                        "origin": list(span.get("origin") or [bbox[0], bbox[1]]),
                    }
                )

    image_only = char_count == 0
    return {
        "page": page_no,
        "width": float(page.rect.width),
        "height": float(page.rect.height),
        "char_count": char_count,
        "needs_ocr": image_only,
        "image_only": image_only,
        "spans": spans,
        "images": images,
    }


def run_extract(job: Job) -> list[int]:
    """Extract selected pages; return list of needs_ocr page numbers."""
    meta = job.load_meta()
    pages: list[int] = meta["pages"]
    job.ensure_dirs()
    needs_ocr: list[int] = []

    doc = fitz.open(job.source_pdf)
    try:
        for page_no in pages:
            data = extract_page(doc, page_no - 1)
            if data["needs_ocr"]:
                needs_ocr.append(page_no)
            out = job.extract_dir / f"page-{page_no:04d}.json"
            out.write_text(
                json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
    finally:
        doc.close()

    state = job.load_state()
    state.phase = "extract"
    state.needs_ocr_pages = needs_ocr
    job.save_state(state)
    return needs_ocr


def load_extract_page(job: Job, page_no: int) -> dict[str, Any]:
    path = job.extract_dir / f"page-{page_no:04d}.json"
    return json.loads(path.read_text(encoding="utf-8"))
