"""Hybrid layout: short overlay, long in-frame reflow, cross-page split_plan."""

from __future__ import annotations

import json
import re
from typing import Any

from pdf_trans.job import Job
from pdf_trans.segment import load_blocks

# Rough CJK width vs Latin: Chinese chars ~ square; expansion factor vs EN
_EXPAND = 1.35
_SHORT_CHAR_LIMIT = 48
_CJK_SENTENCE_BREAK = re.compile(r"(?<=[。！？；])")


def _zh_len(text: str) -> int:
    return len(text or "")


def _fits_overlay(en: str, zh: str, bbox: list[float], font_size: float) -> bool:
    if _zh_len(zh) <= _SHORT_CHAR_LIMIT and _zh_len(zh) <= max(8, int(len(en) * 1.6)):
        w = max(1.0, bbox[2] - bbox[0])
        # Approx: each CJK char ≈ font_size wide
        need = _zh_len(zh) * font_size * 0.95
        return need <= w * 1.15
    return False


def _split_cjk(text: str, max_chars: int) -> list[str]:
    """Split Chinese text preferring sentence boundaries, then by length."""
    text = (text or "").strip()
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]
    parts = [p for p in _CJK_SENTENCE_BREAK.split(text) if p]
    if len(parts) == 1:
        # Hard wrap
        return [text[i : i + max_chars] for i in range(0, len(text), max_chars)]
    out: list[str] = []
    buf = ""
    for p in parts:
        if len(buf) + len(p) <= max_chars:
            buf += p
        else:
            if buf:
                out.append(buf)
            if len(p) <= max_chars:
                buf = p
            else:
                for i in range(0, len(p), max_chars):
                    chunk = p[i : i + max_chars]
                    if i + max_chars < len(p):
                        out.append(chunk)
                    else:
                        buf = chunk
    if buf:
        out.append(buf)
    return out


def _chars_for_box(bbox: list[float], font_size: float, line_height: float = 1.4) -> int:
    w = max(1.0, bbox[2] - bbox[0])
    h = max(1.0, bbox[3] - bbox[1])
    cols = max(1, int(w / (font_size * 0.95)))
    rows = max(1, int(h / (font_size * line_height)))
    return cols * rows


def plan_cross_page_split(
    zh: str,
    bbox_top: list[float],
    bbox_bot: list[float],
    font_size: float,
) -> dict[str, Any]:
    """Split translated cross-page unit across two frames."""
    top_cap = _chars_for_box(bbox_top, font_size)
    # Prefer sentence boundary near capacity
    if len(zh) <= top_cap:
        return {
            "parts": [{"page_part": 0, "text": zh}, {"page_part": 1, "text": ""}],
            "strategy": "fit_top",
            "reflow_note": None,
        }
    # Find break near top_cap
    window = zh[: top_cap + 8]
    breaks = [m.end() for m in re.finditer(r"[。！？；]", window)]
    if breaks:
        cut = breaks[-1]
    else:
        # Avoid orphan punctuation at start of bottom
        cut = top_cap
        while cut > 0 and zh[cut : cut + 1] in "，、）】」』":
            cut -= 1
    top_text = zh[:cut].strip()
    bot_text = zh[cut:].strip()
    note = None
    if not top_text or not bot_text:
        # Fall back: put all on semantically better side (bottom if top tiny)
        note = "cross_page_reflow"
        if len(zh) < top_cap * 0.3:
            return {
                "parts": [{"page_part": 0, "text": ""}, {"page_part": 1, "text": zh}],
                "strategy": "all_bottom",
                "reflow_note": note,
            }
        return {
            "parts": [{"page_part": 0, "text": zh}, {"page_part": 1, "text": ""}],
            "strategy": "all_top",
            "reflow_note": note,
        }
    return {
        "parts": [
            {"page_part": 0, "text": top_text},
            {"page_part": 1, "text": bot_text},
        ],
        "strategy": "sentence_split",
        "reflow_note": note,
    }


def layout_block(block: dict[str, Any]) -> dict[str, Any]:
    en = block.get("text_en") or ""
    zh = block.get("text_zh") or ""
    bbox = list(block.get("bbox") or [0, 0, 100, 20])
    font_size = float(block.get("font_size") or 11)
    mode = "overlay"
    font_size_out = font_size
    overflow = False
    lines: list[str] = []

    if not zh:
        return {
            "block_id": block["id"],
            "page": block["page"],
            "mode": "skip",
            "bbox": bbox,
            "font_size": font_size_out,
            "serif": bool(block.get("serif")),
            "text": "",
            "lines": [],
            "overflow": False,
            "role": block.get("role"),
        }

    if block.get("shared_translation") and block.get("cross_page_part") == 1:
        # Filled via split_plan on group; placeholder until group layout
        mode = "cross_page_part"
    elif _fits_overlay(en, zh, bbox, font_size):
        mode = "overlay"
        lines = [zh]
        # Shrink to fit width if needed
        w = max(1.0, bbox[2] - bbox[0])
        need = _zh_len(zh) * font_size * 0.95
        if need > w:
            font_size_out = max(6.0, font_size * (w / need))
    else:
        mode = "reflow"
        cap = _chars_for_box(bbox, font_size)
        # Expand box height modestly in layout instructions (render may grow y1)
        expand_h = min((bbox[3] - bbox[1]) * (_EXPAND - 1), font_size * 6)
        bbox_ex = [bbox[0], bbox[1], bbox[2], bbox[3] + expand_h]
        cap = _chars_for_box(bbox_ex, font_size)
        lines = _split_cjk(zh, max(4, int((bbox[2] - bbox[0]) / (font_size * 0.95))))
        if sum(len(x) for x in lines) > cap * 1.05:
            # Slightly reduce font
            font_size_out = max(7.0, font_size * 0.9)
            overflow = sum(len(x) for x in lines) > _chars_for_box(bbox_ex, font_size_out)
            bbox = bbox_ex
        else:
            bbox = bbox_ex

    return {
        "block_id": block["id"],
        "page": block["page"],
        "mode": mode,
        "bbox": bbox,
        "font_size": font_size_out,
        "serif": bool(block.get("serif")),
        "text": zh,
        "lines": lines or [zh],
        "overflow": overflow,
        "role": block.get("role"),
        "cross_page_group_id": block.get("cross_page_group_id"),
        "cross_page_part": block.get("cross_page_part"),
    }


def run_layout(job: Job) -> None:
    meta = job.load_meta()
    pages: list[int] = meta["pages"]
    blocks = load_blocks(job)
    by_page: dict[int, list[dict[str, Any]]] = {p: [] for p in pages}
    for b in blocks:
        if b["page"] in by_page:
            by_page[b["page"]].append(b)

    # Handle cross-page groups first
    groups: dict[str, list[dict[str, Any]]] = {}
    for b in blocks:
        gid = b.get("cross_page_group_id")
        if gid:
            groups.setdefault(gid, []).append(b)

    split_plans: dict[str, dict[str, Any]] = {}
    reflow_n = 0
    for gid, members in groups.items():
        members = sorted(members, key=lambda x: int(x.get("cross_page_part") or 0))
        if len(members) < 2:
            continue
        top, bot = members[0], members[1]
        zh = top.get("text_zh") or bot.get("text_zh") or ""
        plan = plan_cross_page_split(
            zh,
            list(top.get("bbox") or [0, 0, 100, 20]),
            list(bot.get("bbox") or [0, 0, 100, 20]),
            float(top.get("font_size") or 11),
        )
        split_plans[gid] = plan
        if plan.get("reflow_note"):
            reflow_n += 1
        # Apply part texts
        for part in plan["parts"]:
            target = top if part["page_part"] == 0 else bot
            target["text_zh_layout"] = part["text"]

    overflow_n = 0
    for page_no in pages:
        instructions = []
        for b in sorted(by_page[page_no], key=lambda x: x.get("reading_order") or 0):
            # Use layout-specific text for cross-page parts when present
            b_view = dict(b)
            if b.get("text_zh_layout") is not None:
                b_view["text_zh"] = b["text_zh_layout"]
            inst = layout_block(b_view)
            if b.get("cross_page_group_id") and b["cross_page_group_id"] in split_plans:
                inst["split_plan"] = split_plans[b["cross_page_group_id"]]
                inst["mode"] = "reflow" if inst.get("text") else "skip"
                if inst.get("text"):
                    inst["lines"] = _split_cjk(
                        inst["text"],
                        max(
                            4,
                            int(
                                (inst["bbox"][2] - inst["bbox"][0])
                                / (float(inst["font_size"]) * 0.95)
                            ),
                        ),
                    )
            if inst.get("overflow"):
                overflow_n += 1
            instructions.append(inst)

        out = {
            "page": page_no,
            "instructions": instructions,
        }
        path = job.layout_dir / f"page-{page_no:04d}.json"
        path.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    state = job.load_state()
    state.phase = "layout"
    state.cross_page_reflow = reflow_n
    state.overflow_blocks = overflow_n
    job.save_state(state)
