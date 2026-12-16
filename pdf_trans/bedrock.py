"""Amazon Bedrock Converse adapter (+ dry-run mock)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass
from typing import Any, Protocol

from pdf_trans import DEFAULT_MODEL_ID, DEFAULT_REGION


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


SYSTEM_PROMPT = """You are a professional translator. Translate English PDF text blocks into Simplified Chinese.

Rules:
1. Output language: Chinese only (no bilingual body layout).
2. Terminology: if a glossary entry has already_introduced=false (or is a new proper noun/term not yet introduced), write the first mention as 中文(English). If already_introduced=true, write Chinese only — never repeat English in parentheses.
3. Do not translate code, URLs, email addresses, or file paths; keep them as-is.
4. Preserve list numbering and structural markers.
5. Do not invent sections. Keep each block's meaning intact.
6. Output is one JSON object matching the request schema: blocks[{id, zh}] and new_terms[{en, zh}].
Copy every input block id exactly once. Leave new_terms empty when nothing new is introduced.
Do not add markdown fences, commentary, or extra keys.
"""

# Static schema so Bedrock can reuse the compiled grammar (cached ~24h per account).
# Per-request ids stay in the prompt; putting them in the schema would recompile every chunk.
TRANSLATION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["blocks", "new_terms"],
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
        "new_terms": {
            "type": "array",
            "description": "Terms introduced for the first time in this response. Empty if none.",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["en", "zh"],
                "properties": {
                    "en": {
                        "type": "string",
                        "description": "English term as it appears in the source.",
                    },
                    "zh": {
                        "type": "string",
                        "description": "Simplified Chinese rendering of the term.",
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
                    "description": (
                        "Simplified Chinese translations for each source block, "
                        "plus terms introduced for the first time."
                    ),
                    "schema": _TRANSLATION_SCHEMA_JSON,
                }
            },
        }
    }


def response_max_tokens(blocks: list[dict[str, str]], *, floor: int = 4096) -> int:
    """Output cap large enough to finish the JSON object.

    Claude counts about one token per CJK character. Budget the translation at
    the source length, plus JSON scaffolding, and stay under typical model limits.
    """
    source_chars = sum(len(b.get("text_en") or "") for b in blocks)
    needed = source_chars + 64 * len(blocks) + 256
    return min(32768, max(floor, needed))


class Translator(Protocol):
    def translate(
        self,
        *,
        blocks: list[dict[str, str]],
        glossary: list[dict[str, Any]],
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
    glossary: list[dict[str, Any]],
    domain: str | None = None,
) -> str:
    payload = {
        "domain": domain or "general",
        "glossary": glossary,
        "blocks": blocks,
        "instruction": "Translate each block to Chinese per system rules. Return JSON only.",
    }
    return json.dumps(payload, ensure_ascii=False)


def cache_key(
    text_en: str,
    model_id: str,
    prompt_ver: str,
    glossary_ver: str,
    glossary_subset: list[dict[str, Any]],
) -> str:
    blob = json.dumps(
        {
            "text": text_en,
            "model": model_id,
            "prompt_ver": prompt_ver,
            "glossary_ver": glossary_ver,
            "glossary": glossary_subset,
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
    """Read a schema-constrained Converse response.

    A ``max_tokens`` or refusal stop leaves incomplete or non-JSON text even
    when structured outputs is on. Those responses are not translations.
    """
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
    terms = data.get("new_terms")
    if not isinstance(blocks, list) or not isinstance(terms, list):
        raise ValueError("translation response missing blocks or new_terms")
    return data


class MockTranslator:
    """Deterministic offline translator for dry-run / tests."""

    def translate(
        self,
        *,
        blocks: list[dict[str, str]],
        glossary: list[dict[str, Any]],
        domain: str | None = None,
    ) -> tuple[dict[str, Any], dict[str, int]]:
        gloss_map = {g["en"].lower(): g for g in glossary if g.get("en")}
        out_blocks = []
        new_terms: list[dict[str, str]] = []
        for b in blocks:
            en = b["text_en"]
            prefix_parts: list[str] = []
            for key, g in gloss_map.items():
                if key not in en.lower() or not g.get("zh"):
                    continue
                if not g.get("already_introduced"):
                    prefix_parts.append(f"{g['zh']}({g['en']})")
                    new_terms.append({"en": g["en"], "zh": g["zh"]})
                else:
                    prefix_parts.append(str(g["zh"]))
            body = f"[ZH] {en}"
            zh = ("；".join(prefix_parts) + "：" + body) if prefix_parts else body
            out_blocks.append({"id": b["id"], "zh": zh})
        inp = sum(max(1, len(b["text_en"]) // 4) for b in blocks) + 80
        out = sum(max(1, len(x["zh"]) // 2) for x in out_blocks) + 20
        return {"blocks": out_blocks, "new_terms": new_terms}, {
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

        # Prefer explicit env proxies (HTTPS_PROXY / HTTP_PROXY) for region-
        # restricted networks; NO_PROXY stays in the process env for urllib3.
        config = botocore_client_config()
        if self.config.aws_profile:
            session = boto3.Session(profile_name=self.config.aws_profile)
        else:
            # Default credential chain: env vars, shared config/credentials,
            # SSO, instance/task role, etc.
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
        glossary: list[dict[str, Any]],
        domain: str | None = None,
    ) -> tuple[dict[str, Any], dict[str, int]]:
        client = self._get_client()
        user_text = build_user_payload(blocks, glossary, domain)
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
            except Exception as e:  # noqa: BLE001 — retry throttling / transient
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
                # Also retry on HTTP 5xx via response meta when present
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
