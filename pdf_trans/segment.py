"""Segment spans into blocks; detect and merge cross-page semantic units."""

from __future__ import annotations

import json
import re
from typing import Any

from pdf_trans.extract import load_extract_page
from pdf_trans.job import Job

# Strong sentence terminators (English)
_SENTENCE_END = re.compile(r'[.!?…]["\')\]]*\s*$')
_HYPHEN_END = re.compile(r"-\s*$")
_LOWER_START = re.compile(r"^[a-z]")
_HEADER_FOOTER_MAX_FRAC = 0.08
_SHORT_HEADING_CHARS = 80


def _is_serif(font_name: str) -> bool:
    n = (font_name or "").lower()
    return any(k in n for k in ("times", "serif", "georgia", "garamond", "cambria"))


def _role_for(text: str, size: float, median_size: float, y0: float, page_h: float) -> str:
    top = y0 < page_h * _HEADER_FOOTER_MAX_FRAC
    bottom = y0 > page_h * (1 - _HEADER_FOOTER_MAX_FRAC)
    if top and len(text) < 120:
        return "header"
    if bottom and len(text) < 120:
        return "footer"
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
    text = "".join(texts)
    # Soft-join if spans don't already have spaces
    if not any(t.endswith(" ") or t.startswith(" ") for t in texts[:-1]):
        text = " ".join(t.strip() for t in texts if t.strip())
    else:
        text = "".join(texts).strip()
        text = re.sub(r"\s+", " ", text)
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
    """Group consecutive lines into paragraph blocks (single-column first)."""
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
        text = " ".join(buf_text)
        text = re.sub(r"\s+", " ", text).strip()
        # De-hyphenate soft line breaks inside paragraph
        text = re.sub(r"(\w)-\s+(\w)", r"\1\2", text)
        role = _role_for(text, buf_size, median_size, buf_bbox[1], page_h)
        reading += 1
        blocks.append(
            {
                "id": f"p{page_no}-b{len(blocks)}",
                "page": page_no,
                "role": role,
                "bbox": buf_bbox,
                "font_size": buf_size,
                "font_name": buf_font,
                "serif": _is_serif(buf_font),
                "reading_order": page_no * 10000 + reading,
                "text_en": text,
                "text_zh": None,
                "cross_page_group_id": None,
                "cross_page_part": None,
                "status": "pending",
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

        # New paragraph heuristics: large vertical gap or much larger font (heading)
        gap = bbox[1] - buf_bbox[3]
        line_h = max(1.0, buf_bbox[3] - buf_bbox[1])
        new_para = gap > line_h * 1.35 or size >= buf_size * 1.2 and len(text) < _SHORT_HEADING_CHARS
        # Indent start of new para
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
    if not spans:
        return []
    sizes = [float(s["size"]) for s in spans if s.get("size")]
    median_size = sorted(sizes)[len(sizes) // 2] if sizes else 11.0
    raw_lines = _cluster_lines(spans)
    lines = [_merge_line_text(ln) for ln in raw_lines]
    return _lines_to_blocks(
        lines,
        page_no=int(page_data["page"]),
        page_h=float(page_data["height"]),
        median_size=median_size,
    )


def _body_blocks(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [b for b in blocks if b.get("role") in ("paragraph", "heading", "caption")]


def _ends_incomplete(text: str) -> bool:
    t = (text or "").rstrip()
    if not t:
        return False
    if _HYPHEN_END.search(t):
        return True
    if _SENTENCE_END.search(t):
        return False
    # Ends with comma/semicolon/colon or mid-word continuation
    if t[-1] in ",:;—" or t[-1].isalnum():
        return True
    return False


def _starts_continuation(text: str) -> bool:
    t = (text or "").lstrip()
    if not t:
        return False
    if _LOWER_START.match(t):
        return True
    # Closing quote / paren continuation
    if t[0] in "\"'([{":
        return True
    return False


def link_cross_page(blocks_by_page: dict[int, list[dict[str, Any]]]) -> int:
    """Mark cross-page semantic units. Returns number of groups created."""
    pages = sorted(blocks_by_page.keys())
    group_n = 0
    for i in range(len(pages) - 1):
        p_a, p_b = pages[i], pages[i + 1]
        if p_b != p_a + 1:
            continue
        body_a = _body_blocks(blocks_by_page[p_a])
        body_b = _body_blocks(blocks_by_page[p_b])
        if not body_a or not body_b:
            continue
        last = body_a[-1]
        first = body_b[0]
        if last.get("role") == "heading" or first.get("role") == "heading":
            continue
        if not _ends_incomplete(last["text_en"]):
            continue
        # Prefer continuation signals; still merge if incomplete end + next is paragraph
        if not (_starts_continuation(first["text_en"]) or first.get("role") == "paragraph"):
            continue

        group_n += 1
        gid = f"cp-{group_n:04d}"
        last["cross_page_group_id"] = gid
        last["cross_page_part"] = 0
        first["cross_page_group_id"] = gid
        first["cross_page_part"] = 1
        # Soft-join text for translation unit stored on part 0
        left = last["text_en"].rstrip()
        right = first["text_en"].lstrip()
        if left.endswith("-") and right and right[0].islower():
            joined = left[:-1] + right
        else:
            joined = (left.rstrip("-") + " " + right).strip()
            joined = re.sub(r"\s+", " ", joined)
        last["text_en_full"] = joined
        first["text_en_full"] = joined
        first["defer_translate"] = True  # translated via group
    return group_n


def run_segment(job: Job) -> list[dict[str, Any]]:
    meta = job.load_meta()
    pages: list[int] = meta["pages"]
    job.ensure_dirs()

    blocks_by_page: dict[int, list[dict[str, Any]]] = {}
    all_blocks: list[dict[str, Any]] = []
    for page_no in pages:
        page_data = load_extract_page(job, page_no)
        page_blocks = segment_page(page_data)
        blocks_by_page[page_no] = page_blocks
        all_blocks.extend(page_blocks)

    groups = link_cross_page(blocks_by_page)

    with job.blocks_path.open("w", encoding="utf-8") as f:
        for b in all_blocks:
            f.write(json.dumps(b, ensure_ascii=False) + "\n")

    state = job.load_state()
    state.phase = "segment"
    state.blocks_total = len(all_blocks)
    state.blocks_done = 0
    state.blocks_failed = 0
    job.save_state(state)

    # Persist cross-page group count lightly via meta note
    meta["cross_page_groups"] = groups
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
