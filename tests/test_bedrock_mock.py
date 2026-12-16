import json
from unittest.mock import MagicMock, patch

import pytest

from pdf_trans import PAGE_BREAK_MARKER
from pdf_trans.bedrock import (
    TRANSLATION_SCHEMA,
    BedrockConfig,
    BedrockTranslator,
    MockTranslator,
    cache_key,
    extract_json,
    response_max_tokens,
    structured_output_config,
)


def test_mock_free_translation():
    t = MockTranslator()
    parsed, usage = t.translate(
        blocks=[{"id": "p1-b0", "text_en": "Using Amazon Bedrock today."}],
    )
    zh = parsed["blocks"][0]["zh"]
    assert zh.startswith("[ZH]")
    assert "中文(" not in zh
    assert "new_terms" not in parsed
    assert usage["input_tokens"] > 0


def test_mock_preserves_page_break():
    t = MockTranslator()
    parsed, _ = t.translate(blocks=[{"id": "pb", "text_en": PAGE_BREAK_MARKER}])
    assert parsed["blocks"][0]["zh"] == PAGE_BREAK_MARKER


def test_cache_key_stable():
    a = cache_key("hello", "model", "v2")
    b = cache_key("hello", "model", "v2")
    assert a == b
    assert a != cache_key("hello!", "model", "v2")


def test_extract_json_fenced():
    raw = '```json\n{"blocks":[{"id":"a","zh":"你好"}]}\n```'
    data = extract_json(raw)
    assert data["blocks"][0]["zh"] == "你好"


def _objects(schema):
    found = []
    if isinstance(schema, dict):
        if schema.get("type") == "object":
            found.append(schema)
        for value in schema.values():
            found.extend(_objects(value))
    elif isinstance(schema, list):
        for item in schema:
            found.extend(_objects(item))
    return found


def test_translation_schema_is_bedrock_structured_output():
    for obj in _objects(TRANSLATION_SCHEMA):
        assert obj["additionalProperties"] is False
        assert set(obj["required"]) == set(obj["properties"])
    cfg = structured_output_config()
    js = cfg["textFormat"]["structure"]["jsonSchema"]
    assert cfg["textFormat"]["type"] == "json_schema"
    assert json.loads(js["schema"]) == TRANSLATION_SCHEMA
    assert "new_terms" not in TRANSLATION_SCHEMA["properties"]


def test_response_max_tokens_covers_source():
    blocks = [{"id": "a", "text_en": "x" * 5000}]
    assert response_max_tokens(blocks) >= 5000
    assert response_max_tokens([{"id": "a", "text_en": "hi"}]) == 4096


def _ok_response(zh: str = "你好") -> dict:
    body = json.dumps({"blocks": [{"id": "a", "zh": zh}]}, ensure_ascii=False)
    return {
        "stopReason": "end_turn",
        "output": {"message": {"role": "assistant", "content": [{"text": body}]}},
        "usage": {"inputTokens": 10, "outputTokens": 4},
    }


def test_translate_sends_json_schema(monkeypatch):
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    monkeypatch.delenv("HTTP_PROXY", raising=False)
    monkeypatch.delenv("http_proxy", raising=False)
    monkeypatch.delenv("https_proxy", raising=False)

    mock_client = MagicMock()
    mock_client.converse.return_value = _ok_response()
    mock_session = MagicMock()
    mock_session.client.return_value = mock_client

    with patch("boto3.Session", return_value=mock_session):
        parsed, usage = BedrockTranslator(BedrockConfig()).translate(
            blocks=[{"id": "a", "text_en": "Hello"}],
            domain="technical",
        )

    kwargs = mock_client.converse.call_args.kwargs
    assert kwargs["outputConfig"] == structured_output_config()
    assert "glossary" not in kwargs["messages"][0]["content"][0]["text"]
    assert parsed["blocks"][0]["zh"] == "你好"
    assert usage == {"input_tokens": 10, "output_tokens": 4}


def test_translate_rejects_truncated_output(monkeypatch):
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    monkeypatch.delenv("HTTP_PROXY", raising=False)
    monkeypatch.delenv("http_proxy", raising=False)
    monkeypatch.delenv("https_proxy", raising=False)

    mock_client = MagicMock()
    mock_client.converse.return_value = {
        "stopReason": "max_tokens",
        "output": {"message": {"content": [{"text": '{"blocks":['}]}},
        "usage": {"inputTokens": 3, "outputTokens": 4096},
    }
    mock_session = MagicMock()
    mock_session.client.return_value = mock_client

    with patch("boto3.Session", return_value=mock_session):
        with pytest.raises(RuntimeError, match="maxTokens"):
            BedrockTranslator(BedrockConfig(max_retries=1)).translate(
                blocks=[{"id": "a", "text_en": "Hello"}],
            )
