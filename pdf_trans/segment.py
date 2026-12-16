"""Segment spans into reading-order units; stitch across pages; insert page markers."""

from __future__ import annotations

import json
import re
from typing import Any

from pdf_trans import PAGE_BREAK_MARKER
from pdf_trans.extract import load_extract_page
from pdf_trans.job import Job

_SENTENCE_END = re.compile(r'[.!?…]["\')\]]*\s*$')
_HYPHEN_END = re.compile(r"-\s*$")
_LOWER_START = re.compile(r"^[a-z]")
_PAGE_NUM_ONLY = re.compile(r"^\s*\d{1,4}\s*$")
_HEADER_FOOTER_MAX_FRAC = 0.08
_SHORT_HEADING_CHARS = 80


def _role_for(
    text: str,
    size: float,
    median_size: float,
    bbox: list[float],
    page_h: float,
) -> str:
    if _PAGE_NUM_ONLY.match(text or ""):
        return "junk"
    y0, y1 = float(bbox[1]), float(bbox[3])
    band = page_h * _HEADER_FOOTER_MAX_FRAC
    # Only treat as running header/footer when the whole box sits in the band
    # (avoids marking stitched body that merely starts near the top).
    if y1 <= band and len(text) < 120:
        return "junk"
    if y0 >= page_h - band and len(text) < 120:
        return "junk"
    if size >= median_size * 1.25 and len(text) <= _SHORT_HEADING_CHARS:
        return "heading"
    return "paragraph"


def _cluster_lines(spans: list[dict[str, Any]], y_tol: float = 2.5) -> list[list[dict[str, Any]]]:
    if not spans:
        return []
    ordered = sorted(spans, key=lambda s: (round(s["bbox"][1], 1), s["bbox"][0]))
    lines: list[list[dict[str, Any]]] = []
    cur: list[dict[str, Any]] = [ordered[0]]
    cur_y = ordered[0]["bbox"][1]
    for sp in ordered[1:]:
        if abs(sp["bbox"][1] - cur_y) <= y_tol:
            cur.append(sp)
        else:
            lines.append(sorted(cur, key=lambda s: s["bbox"][0]))
            cur = [sp]
            cur_y = sp["bbox"][1]
    lines.append(sorted(cur, key=lambda s: s["bbox"][0]))
    return lines


def _merge_line_text(line: list[dict[str, Any]]) -> tuple[str, list[float], float, str]:
    texts = [s["text"] for s in line]
    if not any(t.endswith(" ") or t.startswith(" ") for t in texts[:-1]):
        text = " ".join(t.strip() for t in texts if t.strip())
    else:
        text = re.sub(r"\s+", " ", "".join(texts).strip())
    x0 = min(s["bbox"][0] for s in line)
    y0 = min(s["bbox"][1] for s in line)
    x1 = max(s["bbox"][2] for s in line)
    y1 = max(s["bbox"][3] for s in line)
    sizes = [float(s["size"]) for s in line]
    fonts = [s.get("font") or "" for s in line]
    size = sorted(sizes)[len(sizes) // 2]
    font = max(set(fonts), key=fonts.count) if fonts else ""
    return text, [x0, y0, x1, y1], size, font


def _lines_to_blocks(
    lines: list[tuple[str, list[float], float, str]],
    page_no: int,
    page_h: float,
    median_size: float,
) -> list[dict[str, Any]]:
    if not lines:
        return []

    blocks: list[dict[str, Any]] = []
    buf_text: list[str] = []
    buf_bbox: list[float] | None = None
    buf_size = median_size
    buf_font = ""
    reading = 0

    def flush() -> None:
        nonlocal buf_text, buf_bbox, buf_size, buf_font, reading
        if not buf_text or buf_bbox is None:
            return
        text = re.sub(r"\s+", " ", " ".join(buf_text)).strip()
        text = re.sub(r"(\w)-\s+(\w)", r"\1\2", text)
        role = _role_for(text, buf_size, median_size, buf_bbox, page_h)
        reading += 1
        blocks.append(
            {
                "id": f"p{page_no}-b{len(blocks)}",
                "page": page_no,
                "pages": [page_no],
                "role": role,
                "bbox": buf_bbox,
                "font_size": buf_size,
                "font_name": buf_font,
                "reading_order": page_no * 10000 + reading,
                "text_en": text,
                "text_zh": None,
                "status": "pending" if role not in ("junk", "page_break", "image_skip") else "skip",
            }
        )
        buf_text = []
        buf_bbox = None

    for text, bbox, size, font in lines:
        if not text.strip():
            continue
        if buf_bbox is None:
            buf_text = [text]
            buf_bbox = list(bbox)
            buf_size = size
            buf_font = font
            continue

        gap = bbox[1] - buf_bbox[3]
        line_h = max(1.0, buf_bbox[3] - buf_bbox[1])
        new_para = gap > line_h * 1.35 or (
            size >= buf_size * 1.2 and len(text) < _SHORT_HEADING_CHARS
        )
        if bbox[0] > buf_bbox[0] + 12 and gap > line_h * 0.4:
            new_para = True

        if new_para:
            flush()
            buf_text = [text]
            buf_bbox = list(bbox)
            buf_size = size
            buf_font = font
        else:
            buf_text.append(text)
            buf_bbox = [
                min(buf_bbox[0], bbox[0]),
                min(buf_bbox[1], bbox[1]),
                max(buf_bbox[2], bbox[2]),
                max(buf_bbox[3], bbox[3]),
            ]
            buf_size = (buf_size + size) / 2
            buf_font = font or buf_font

    flush()
    return blocks


def segment_page(page_data: dict[str, Any]) -> list[dict[str, Any]]:
    spans = page_data.get("spans") or []
    page_no = int(page_data["page"])
    page_h = float(page_data["height"])
    blocks: list[dict[str, Any]] = []

    for img in page_data.get("images") or []:
        blocks.append(
            {
                "id": img.get("id") or f"p{page_no}-img",
                "page": page_no,
                "pages": [page_no],
                "role": "image_skip",
                "bbox": img.get("bbox"),
                "font_size": 0,
                "font_name": "",
                "reading_order": page_no * 10000,
                "text_en": "",
                "text_zh": None,
                "status": "skip",
                "skip_reason": "image",
            }
        )

    if not spans:
        if page_data.get("image_only") or page_data.get("needs_ocr"):
            blocks.append(
                {
                    "id": f"p{page_no}-ocr",
                    "page": page_no,
                    "pages": [page_no],
                    "role": "image_skip",
                    "bbox": None,
                    "font_size": 0,
                    "font_name": "",
                    "reading_order": page_no * 10000 + 1,
                    "text_en": "",
                    "text_zh": None,
                    "status": "skip",
                    "skip_reason": "needs_ocr" if page_data.get("needs_ocr") else "image_only",
                }
            )
        return blocks

    sizes = [float(s["size"]) for s in spans if s.get("size")]
    median_size = sorted(sizes)[len(sizes) // 2] if sizes else 11.0
    raw_lines = _cluster_lines(spans)
    lines = [_merge_line_text(ln) for ln in raw_lines]
    text_blocks = _lines_to_blocks(lines, page_no=page_no, page_h=page_h, median_size=median_size)
    # Images first (top), then text in order — reassign reading_order stably
    for i, b in enumerate(blocks + text_blocks):
        b["reading_order"] = page_no * 10000 + i + 1
    return blocks + text_blocks


def _ends_incomplete(text: str) -> bool:
    t = (text or "").rstrip()
    if not t:
        return False
    if _HYPHEN_END.search(t):
        return True
    if _SENTENCE_END.search(t):
        return False
    if t[-1] in ",:;—" or t[-1].isalnum():
        return True
    return False


def _starts_continuation(text: str) -> bool:
    t = (text or "").lstrip()
    if not t:
        return False
    if _LOWER_START.match(t):
        return True
    if t[0] in "\"'([{":
        return True
    return False


def _join_en(left: str, right: str) -> str:
    left = left.rstrip()
    right = right.lstrip()
    if left.endswith("-") and right and right[0].islower():
        return left[:-1] + right
    return re.sub(r"\s+", " ", (left.rstrip("-") + " " + right).strip())


def stitch_cross_page(blocks: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Merge incomplete end-of-page paragraphs into the next page's continuation.

    Returns (new_block_list, stitch_count). Page-break markers are inserted later.
    """
    # Work on a copy grouped by page, preserving non-body roles
    by_page: dict[int, list[dict[str, Any]]] = {}
    for b in blocks:
        by_page.setdefault(int(b["page"]), []).append(b)

    pages = sorted(by_page.keys())
    stitches = 0
    for i in range(len(pages) - 1):
        p_a, p_b = pages[i], pages[i + 1]
        if p_b != p_a + 1:
            continue
        body_a = [b for b in by_page[p_a] if b.get("role") in ("paragraph", "heading")]
        body_b = [b for b in by_page[p_b] if b.get("role") in ("paragraph", "heading")]
        if not body_a or not body_b:
            continue
        last = body_a[-1]
        first = body_b[0]
        if last.get("role") == "heading" or first.get("role") == "heading":
            continue
        if not _ends_incomplete(last.get("text_en") or ""):
            continue
        if not (
            _starts_continuation(first.get("text_en") or "")
            or first.get("role") == "paragraph"
        ):
            continue

        last["text_en"] = _join_en(last.get("text_en") or "", first.get("text_en") or "")
        pages_span = sorted(set((last.get("pages") or [last["page"]]) + (first.get("pages") or [first["page"]])))
        last["pages"] = pages_span
        last["stitched"] = True
        # Drop the continuation block from page b
        by_page[p_b] = [b for b in by_page[p_b] if b is not first]
        stitches += 1

    out: list[dict[str, Any]] = []
    for p in pages:
        out.extend(by_page[p])
    return out, stitches


def insert_page_breaks(blocks: list[dict[str, Any]], pages: list[int]) -> list[dict[str, Any]]:
    """Insert 【分页】 markers after the last unit of each page except the final selected page."""
    if len(pages) <= 1:
        return blocks
    page_set = set(pages)
    last_index_for_page: dict[int, int] = {}
    for i, b in enumerate(blocks):
        # Attribute stitch blocks to their last spanned page for break placement
        span = b.get("pages") or [b["page"]]
        for p in span:
            if p in page_set:
                last_index_for_page[p] = i

    inserts: list[tuple[int, dict[str, Any]]] = []
    for p in pages[:-1]:
        if p not in last_index_for_page:
            continue
        idx = last_index_for_page[p]
        inserts.append(
            (
                idx + 1,
                {
                    "id": f"pagebreak-after-p{p}",
                    "page": p,
                    "pages": [p],
                    "role": "page_break",
                    "bbox": None,
                    "font_size": 0,
                    "font_name": "",
                    "reading_order": (p + 1) * 10000 - 1,
                    "text_en": PAGE_BREAK_MARKER,
                    "text_zh": PAGE_BREAK_MARKER,
                    "status": "done",
                },
            )
        )

    # Apply inserts from the end so indices stay valid
    out = list(blocks)
    for idx, marker in sorted(inserts, key=lambda x: x[0], reverse=True):
        out.insert(idx, marker)
    # Normalize reading_order
    for i, b in enumerate(out):
        b["reading_order"] = i + 1
        b["id"] = b.get("id") or f"u{i+1}"
    return out


def run_segment(job: Job) -> list[dict[str, Any]]:
    meta = job.load_meta()
    pages: list[int] = meta["pages"]
    job.ensure_dirs()

    all_blocks: list[dict[str, Any]] = []
    for page_no in pages:
        page_data = load_extract_page(job, page_no)
        all_blocks.extend(segment_page(page_data))

    all_blocks.sort(key=lambda b: (b.get("page", 0), b.get("reading_order", 0)))
    all_blocks, stitches = stitch_cross_page(all_blocks)
    all_blocks = insert_page_breaks(all_blocks, pages)

    with job.blocks_path.open("w", encoding="utf-8") as f:
        for b in all_blocks:
            f.write(json.dumps(b, ensure_ascii=False) + "\n")

    state = job.load_state()
    state.phase = "segment"
    state.blocks_total = len(
        [b for b in all_blocks if b.get("role") in ("paragraph", "heading")]
    )
    state.blocks_done = 0
    state.blocks_failed = 0
    job.save_state(state)

    meta["cross_page_stitches"] = stitches
    meta["page_break_marker"] = PAGE_BREAK_MARKER
    job.save_meta(meta)
    return all_blocks


def load_blocks(job: Job) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    with job.blocks_path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                blocks.append(json.loads(line))
    return blocks


def save_blocks(job: Job, blocks: list[dict[str, Any]]) -> None:
    with job.blocks_path.open("w", encoding="utf-8") as f:
        for b in blocks:
            f.write(json.dumps(b, ensure_ascii=False) + "\n")
