"""Amazon Bedrock Converse adapter (+ dry-run mock)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass
from typing import Any, Protocol

from pdf_trans import DEFAULT_MODEL_ID, DEFAULT_REGION, PAGE_BREAK_MARKER


def proxies_from_env() -> dict[str, str]:
    """Build a botocore ``proxies`` dict from standard env vars.

    Honors ``HTTPS_PROXY`` / ``HTTP_PROXY`` (and lowercase variants).
    ``NO_PROXY`` / ``no_proxy`` are left in the environment for urllib3/botocore.
    """
    proxies: dict[str, str] = {}
    http = os.environ.get("HTTP_PROXY") or os.environ.get("http_proxy")
    https = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    if http:
        proxies["http"] = http
    if https:
        proxies["https"] = https
    return proxies


def botocore_client_config():
    """botocore Config for Bedrock Runtime calls.

    The first structured-output request compiles a grammar and can take about
    90 seconds, so the read timeout stays above that. Retries stay in
    ``translate()`` rather than stacking on the SDK retry loop.
    """
    from botocore.config import Config

    kwargs: dict[str, Any] = {
        "connect_timeout": 10,
        "read_timeout": 180,
        "retries": {"max_attempts": 1, "mode": "standard"},
    }
    proxies = proxies_from_env()
    if proxies:
        kwargs["proxies"] = proxies
    return Config(**kwargs)


SYSTEM_PROMPT = f"""You are a professional translator. Translate English PDF excerpt blocks into Simplified Chinese Markdown-friendly prose.

Rules:
1. Output language: Simplified Chinese only for each block's zh field.
2. Translate freely and naturally. Do NOT force first-mention forms like 中文(English) unless the source itself needs a rare proper-noun gloss.
3. Ignore junk that leaked into paragraphs: standalone page numbers, running headers/footers, and similar noise.
4. The marker {PAGE_BREAK_MARKER} is a soft page boundary inserted by the extractor — do not treat it as content to translate; if a block is only that marker, copy it unchanged.
5. Do not invent sections. Keep each block's meaning intact. Preserve list numbering when present.
6. Do not translate code, URLs, email addresses, or file paths; keep them as-is.
7. Output one JSON object matching the schema: blocks[{{id, zh}}]. Copy every input block id exactly once. No markdown fences, commentary, or extra keys.
"""

# Static schema so Bedrock can reuse the compiled grammar (cached ~24h per account).
TRANSLATION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["blocks"],
    "properties": {
        "blocks": {
            "type": "array",
            "description": "One Simplified Chinese translation for every input block.",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "zh"],
                "properties": {
                    "id": {
                        "type": "string",
                        "description": "Input block id, copied exactly.",
                    },
                    "zh": {
                        "type": "string",
                        "description": "Simplified Chinese translation of that block.",
                    },
                },
            },
        },
    },
}

_TRANSLATION_SCHEMA_JSON = json.dumps(
    TRANSLATION_SCHEMA, ensure_ascii=False, separators=(",", ":")
)


def structured_output_config() -> dict[str, Any]:
    """Converse ``outputConfig`` that constrains the translation to TRANSLATION_SCHEMA."""
    return {
        "textFormat": {
            "type": "json_schema",
            "structure": {
                "jsonSchema": {
                    "name": "pdf_trans_translation",
                    "description": "Simplified Chinese translations for each source block.",
                    "schema": _TRANSLATION_SCHEMA_JSON,
                }
            },
        }
    }


def response_max_tokens(blocks: list[dict[str, str]], *, floor: int = 4096) -> int:
    """Output cap large enough to finish the JSON object."""
    source_chars = sum(len(b.get("text_en") or "") for b in blocks)
    needed = source_chars + 64 * len(blocks) + 256
    return min(32768, max(floor, needed))


class Translator(Protocol):
    def translate(
        self,
        *,
        blocks: list[dict[str, str]],
        domain: str | None = None,
    ) -> tuple[dict[str, Any], dict[str, int]]:
        """Return (parsed_json, usage_dict with input_tokens/output_tokens)."""


@dataclass
class BedrockConfig:
    model_id: str = DEFAULT_MODEL_ID
    region: str = DEFAULT_REGION
    aws_profile: str | None = None
    temperature: float = 0.2
    max_retries: int = 6


def build_user_payload(
    blocks: list[dict[str, str]],
    domain: str | None = None,
) -> str:
    payload = {
        "domain": domain or "general",
        "blocks": blocks,
        "instruction": (
            "Translate each block to Simplified Chinese per system rules. "
            f"Ignore page-number junk; leave {PAGE_BREAK_MARKER} unchanged if present alone."
        ),
    }
    return json.dumps(payload, ensure_ascii=False)


def cache_key(text_en: str, model_id: str, prompt_ver: str) -> str:
    blob = json.dumps(
        {
            "text": text_en,
            "model": model_id,
            "prompt_ver": prompt_ver,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def extract_json(text: str) -> dict[str, Any]:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{[\s\S]*\}", text)
        if not m:
            raise
        return json.loads(m.group(0))


_COMPLETE_STOPS = {"end_turn", "stop_sequence"}


def parse_structured_response(resp: dict[str, Any]) -> dict[str, Any]:
    """Read a schema-constrained Converse response."""
    stop = resp.get("stopReason") or ""
    if stop == "max_tokens":
        raise RuntimeError(
            "Bedrock hit maxTokens before the structured JSON was complete"
        )
    if stop in {"guardrail_intervened", "content_filtered"}:
        raise RuntimeError(f"Bedrock refused the request ({stop})")
    if stop not in _COMPLETE_STOPS:
        raise RuntimeError(f"malformed_model_output: stopReason={stop or 'missing'}")
    parts = resp.get("output", {}).get("message", {}).get("content") or []
    text = "".join(
        p.get("text", "") for p in parts if isinstance(p, dict) and "text" in p
    )
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("translation response must be a JSON object")
    blocks = data.get("blocks")
    if not isinstance(blocks, list):
        raise ValueError("translation response missing blocks")
    return data


class MockTranslator:
    """Deterministic offline translator for dry-run / tests."""

    def translate(
        self,
        *,
        blocks: list[dict[str, str]],
        domain: str | None = None,
    ) -> tuple[dict[str, Any], dict[str, int]]:
        out_blocks = []
        for b in blocks:
            en = b["text_en"]
            if en.strip() == PAGE_BREAK_MARKER:
                zh = PAGE_BREAK_MARKER
            else:
                zh = f"[ZH] {en}"
            out_blocks.append({"id": b["id"], "zh": zh})
        inp = sum(max(1, len(b["text_en"]) // 4) for b in blocks) + 80
        out = sum(max(1, len(x["zh"]) // 2) for x in out_blocks) + 20
        return {"blocks": out_blocks}, {
            "input_tokens": inp,
            "output_tokens": out,
        }


class BedrockTranslator:
    def __init__(self, config: BedrockConfig):
        self.config = config
        self._client = None

    def _get_client(self):
        if self._client is not None:
            return self._client
        import boto3

        config = botocore_client_config()
        if self.config.aws_profile:
            session = boto3.Session(profile_name=self.config.aws_profile)
        else:
            session = boto3.Session()
        self._client = session.client(
            "bedrock-runtime",
            region_name=self.config.region,
            config=config,
        )
        return self._client

    def translate(
        self,
        *,
        blocks: list[dict[str, str]],
        domain: str | None = None,
    ) -> tuple[dict[str, Any], dict[str, int]]:
        client = self._get_client()
        user_text = build_user_payload(blocks, domain)
        delay = 1.0
        last_err: Exception | None = None
        for attempt in range(self.config.max_retries):
            try:
                resp = client.converse(
                    modelId=self.config.model_id,
                    system=[{"text": SYSTEM_PROMPT}],
                    messages=[
                        {
                            "role": "user",
                            "content": [{"text": user_text}],
                        }
                    ],
                    inferenceConfig={
                        "temperature": self.config.temperature,
                        "maxTokens": response_max_tokens(blocks),
                    },
                    outputConfig=structured_output_config(),
                )
                parsed = parse_structured_response(resp)
                usage = resp.get("usage") or {}
                return parsed, {
                    "input_tokens": int(usage.get("inputTokens") or 0),
                    "output_tokens": int(usage.get("outputTokens") or 0),
                }
            except Exception as e:  # noqa: BLE001
                last_err = e
                name = type(e).__name__
                msg = str(e)
                retryable = (
                    "Throttling" in name
                    or "Throttling" in msg
                    or "TooManyRequests" in msg
                    or "ServiceUnavailable" in name
                    or "malformed_model_output" in msg
                    or isinstance(e, json.JSONDecodeError)
                    or name
                    in {
                        "ReadTimeoutError",
                        "ConnectTimeoutError",
                        "EndpointConnectionError",
                        "ConnectionClosedError",
                    }
                )
                status = None
                if hasattr(e, "response") and isinstance(e.response, dict):
                    status = e.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
                if status and int(status) >= 500:
                    retryable = True
                if not retryable or attempt == self.config.max_retries - 1:
                    raise
                time.sleep(delay)
                delay = min(delay * 2, 60)
        raise RuntimeError(f"Bedrock converse failed: {last_err}")


def make_translator(*, dry_run: bool, config: BedrockConfig) -> Translator:
    if dry_run:
        return MockTranslator()
    return BedrockTranslator(config)
