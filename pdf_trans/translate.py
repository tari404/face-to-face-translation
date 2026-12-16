"""Translate blocks via Bedrock/mock with disk cache, rate limit, glossary."""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from threading import Lock
from typing import Any

from pdf_trans.bedrock import BedrockConfig, cache_key, make_translator
from pdf_trans.glossary import TermBank
from pdf_trans.job import Job
from pdf_trans.segment import load_blocks, save_blocks


def _approx_tokens(text: str) -> int:
    # Rough EN heuristic; enough for packing budgets
    return max(1, len(text) // 4)


def _source_text(block: dict[str, Any]) -> str:
    if block.get("text_en_full") and block.get("cross_page_part") == 0:
        return block["text_en_full"]
    return block.get("text_en") or ""


def translation_units(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Blocks that need a Bedrock call (skip deferred cross-page parts)."""
    units = []
    for b in blocks:
        if b.get("role") in ("header", "footer"):
            # Still translate headers/footers once
            pass
        if b.get("defer_translate"):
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
        # Cross-page group is atomic — never split away from its packing, but alone OK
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
    bank = TermBank(job.terms_path)
    seed = meta.get("seed_glossary")
    if seed and Path(seed).exists() and not bank.terms:
        bank.load_seed_csv(Path(seed))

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
    conflicts: list[str] = []

    def process_chunk(idx: int, chunk: list[dict[str, Any]]) -> dict[str, Any]:
        texts = [_source_text(b) for b in chunk]
        joined = "\n".join(texts)
        # Snapshot glossary hits under lock for stable cache key + prompt
        with lock:
            gloss_hits: list[dict[str, Any]] = []
            seen = set()
            for t in texts:
                for h in bank.hits_for(t):
                    k = h["en"].lower()
                    if k not in seen:
                        seen.add(k)
                        gloss_hits.append(h)

        key = cache_key(
            joined,
            meta["model_id"],
            meta["prompt_ver"],
            meta["glossary_ver"],
            gloss_hits,
        )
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
                "gloss_hits": gloss_hits,
            }

        req_blocks = [{"id": b["id"], "text_en": _source_text(b)} for b in chunk]
        limiter.wait()
        parsed, usage = translator.translate(
            blocks=req_blocks,
            glossary=gloss_hits,
            domain=meta.get("domain"),
        )
        _save_cache(
            cache_path,
            {
                "key": key,
                "block_ids": [b["id"] for b in chunk],
                "glossary": gloss_hits,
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
            "gloss_hits": gloss_hits,
        }

    results: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        futs = {pool.submit(process_chunk, i, ch): i for i, ch in enumerate(chunks)}
        for fut in as_completed(futs):
            results.append(fut.result())

    # Apply in stable chunk order
    results.sort(key=lambda r: r["idx"])
    done = 0
    failed = 0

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
                if zh:
                    b["text_zh"] = zh
                    b["status"] = "done"
                    done += 1
                else:
                    b["status"] = "failed"
                    failed += 1
                    state.errors.append(f"missing translation for {bid}")

            # Propagate cross-page group translation to deferred part
            for bid in r["block_ids"]:
                b = by_id.get(bid)
                if not b or not b.get("cross_page_group_id"):
                    continue
                if b.get("cross_page_part") != 0:
                    continue
                gid = b["cross_page_group_id"]
                for other in blocks:
                    if (
                        other.get("cross_page_group_id") == gid
                        and other.get("cross_page_part") == 1
                    ):
                        other["text_zh"] = b.get("text_zh")
                        other["status"] = b.get("status")
                        other["shared_translation"] = True

            conf = bank.merge_new_terms(resp.get("new_terms") or [])
            conflicts.extend(conf)
            for h in r.get("gloss_hits") or []:
                if not h.get("already_introduced"):
                    bank.mark_introduced(h["en"])

            state.chunks_done += 1
            bank.save()
            job.save_state(state)

    # Also mark deferred blocks counted
    for b in blocks:
        if b.get("defer_translate") and b.get("status") == "done":
            done += 1

    state.blocks_done = sum(1 for b in blocks if b.get("status") == "done")
    state.blocks_failed = sum(1 for b in blocks if b.get("status") == "failed")
    state.phase = "translate"
    if conflicts:
        state.errors.extend(f"glossary conflict: {c}" for c in conflicts[:20])
    save_blocks(job, blocks)
    bank.save()
    job.save_state(state)
