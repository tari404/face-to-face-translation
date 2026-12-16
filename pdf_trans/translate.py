"""Translate units via Bedrock/mock with disk cache and rate limit (no glossary)."""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from threading import Lock
from typing import Any

from pdf_trans import PAGE_BREAK_MARKER
from pdf_trans.bedrock import BedrockConfig, cache_key, make_translator
from pdf_trans.job import Job
from pdf_trans.segment import load_blocks, save_blocks


def _approx_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def _source_text(block: dict[str, Any]) -> str:
    return block.get("text_en") or ""


def translation_units(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Blocks that need a Bedrock call."""
    units = []
    for b in blocks:
        role = b.get("role")
        if role in ("junk", "image_skip", "page_break"):
            continue
        if b.get("status") == "skip":
            continue
        if not (_source_text(b) or "").strip():
            continue
        units.append(b)
    return units


def pack_chunks(
    units: list[dict[str, Any]], budget: int = 2500
) -> list[list[dict[str, Any]]]:
    chunks: list[list[dict[str, Any]]] = []
    cur: list[dict[str, Any]] = []
    used = 0
    for b in units:
        t = _approx_tokens(_source_text(b))
        if cur and used + t > budget:
            chunks.append(cur)
            cur = []
            used = 0
        cur.append(b)
        used += t
    if cur:
        chunks.append(cur)
    return chunks


class RateLimiter:
    def __init__(self, min_interval: float = 0.05):
        self.min_interval = min_interval
        self._lock = Lock()
        self._last = 0.0

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            gap = self.min_interval - (now - self._last)
            if gap > 0:
                time.sleep(gap)
            self._last = time.monotonic()


def _chunk_cache_path(job: Job, key: str) -> Path:
    return job.translate_dir / f"chunk-{key[:16]}.json"


def _load_cache(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _save_cache(path: Path, data: dict[str, Any]) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run_translate(job: Job, *, from_scratch: bool = False) -> None:
    meta = job.load_meta()
    state = job.load_state()
    blocks = load_blocks(job)

    dry_run = bool(meta.get("dry_run"))
    translator = make_translator(
        dry_run=dry_run,
        config=BedrockConfig(
            model_id=meta.get("model_id"),
            region=meta.get("region"),
            aws_profile=meta.get("aws_profile"),
        ),
    )

    units = translation_units(blocks)
    chunks = pack_chunks(units, budget=int(meta.get("chunk_token_budget") or 2500))
    state.chunks_total = len(chunks)
    state.chunks_done = 0
    state.phase = "translate"
    job.save_state(state)

    by_id = {b["id"]: b for b in blocks}
    concurrency = max(1, int(meta.get("concurrency") or 4))
    limiter = RateLimiter(min_interval=0.08)
    lock = Lock()

    def process_chunk(idx: int, chunk: list[dict[str, Any]]) -> dict[str, Any]:
        texts = [_source_text(b) for b in chunk]
        joined = "\n".join(texts)
        key = cache_key(joined, meta["model_id"], meta["prompt_ver"])
        cache_path = _chunk_cache_path(job, key)
        cached = None if from_scratch else _load_cache(cache_path)
        if cached and cached.get("response"):
            return {
                "idx": idx,
                "key": key,
                "cache_hit": True,
                "response": cached["response"],
                "usage": {"input_tokens": 0, "output_tokens": 0},
                "block_ids": [b["id"] for b in chunk],
            }

        req_blocks = [{"id": b["id"], "text_en": _source_text(b)} for b in chunk]
        limiter.wait()
        parsed, usage = translator.translate(
            blocks=req_blocks,
            domain=meta.get("domain"),
        )
        _save_cache(
            cache_path,
            {
                "key": key,
                "block_ids": [b["id"] for b in chunk],
                "response": parsed,
                "usage": usage,
            },
        )
        return {
            "idx": idx,
            "key": key,
            "cache_hit": False,
            "response": parsed,
            "usage": usage,
            "block_ids": [b["id"] for b in chunk],
        }

    results: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        futs = {pool.submit(process_chunk, i, ch): i for i, ch in enumerate(chunks)}
        for fut in as_completed(futs):
            results.append(fut.result())

    results.sort(key=lambda r: r["idx"])

    for r in results:
        resp = r["response"] or {}
        zh_map = {item["id"]: item.get("zh") for item in resp.get("blocks") or []}
        with lock:
            if r["cache_hit"]:
                state.tokens.hit_cache()
            else:
                usage = r["usage"]
                state.tokens.add(usage["input_tokens"], usage["output_tokens"])
                job.append_usage(
                    {
                        "chunk_key": r["key"],
                        "input_tokens": usage["input_tokens"],
                        "output_tokens": usage["output_tokens"],
                        "total_tokens": usage["input_tokens"] + usage["output_tokens"],
                        "cache_hit": False,
                    }
                )

            for bid in r["block_ids"]:
                b = by_id.get(bid)
                if not b:
                    continue
                zh = zh_map.get(bid)
                if zh is not None:
                    b["text_zh"] = zh
                    b["status"] = "done"
                else:
                    b["status"] = "failed"
                    state.errors.append(f"missing translation for {bid}")

            state.chunks_done += 1
            job.save_state(state)

    # Ensure page-break markers stay as-is
    for b in blocks:
        if b.get("role") == "page_break":
            b["text_zh"] = b.get("text_zh") or PAGE_BREAK_MARKER
            b["status"] = "done"

    state.blocks_done = sum(
        1
        for b in blocks
        if b.get("role") in ("paragraph", "heading") and b.get("status") == "done"
    )
    state.blocks_failed = sum(
        1
        for b in blocks
        if b.get("role") in ("paragraph", "heading") and b.get("status") == "failed"
    )
    state.phase = "translate"
    save_blocks(job, blocks)
    job.save_state(state)
