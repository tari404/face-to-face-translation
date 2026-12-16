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
    """Optional botocore Config so Bedrock calls use env proxies when set."""
    from botocore.config import Config

    proxies = proxies_from_env()
    kwargs: dict[str, Any] = {}
    if proxies:
        kwargs["proxies"] = proxies
    # retries still handled in translate(); keep defaults otherwise
    return Config(**kwargs) if kwargs else Config()


SYSTEM_PROMPT = """You are a professional translator. Translate English PDF text blocks into Simplified Chinese.

Rules:
1. Output language: Chinese only (no bilingual body layout).
2. Terminology: if a glossary entry has already_introduced=false (or is a new proper noun/term not yet introduced), write the first mention as 中文(English). If already_introduced=true, write Chinese only — never repeat English in parentheses.
3. Do not translate code, URLs, email addresses, or file paths; keep them as-is.
4. Preserve list numbering and structural markers.
5. Do not invent sections. Keep each block's meaning intact.
6. Respond with JSON only, shaped as:
{"blocks":[{"id":"...","zh":"..."}],"new_terms":[{"en":"...","zh":"..."}]}
Every input block id must appear exactly once in blocks.
"""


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
                    inferenceConfig={"temperature": self.config.temperature},
                )
                parts = resp.get("output", {}).get("message", {}).get("content") or []
                text = "".join(p.get("text", "") for p in parts if "text" in p)
                parsed = extract_json(text)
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
                    or "5" == getattr(e, "response", {}).get("ResponseMetadata", {}).get("HTTPStatusCode", 0).__str__()[:1]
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
