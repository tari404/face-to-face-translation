import json
from unittest.mock import MagicMock, patch

import pytest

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


def test_mock_first_mention():
    t = MockTranslator()
    parsed, usage = t.translate(
        blocks=[{"id": "p1-b0", "text_en": "Using Amazon Bedrock today."}],
        glossary=[
            {
                "en": "Amazon Bedrock",
                "zh": "亚马逊 Bedrock",
                "already_introduced": False,
            }
        ],
    )
    zh = parsed["blocks"][0]["zh"]
    assert "亚马逊 Bedrock(Amazon Bedrock)" in zh
    assert usage["input_tokens"] > 0
    assert usage["output_tokens"] > 0


def test_cache_key_stable():
    g = [{"en": "A", "zh": "甲", "already_introduced": False}]
    a = cache_key("hello", "model", "v1", "v1", g)
    b = cache_key("hello", "model", "v1", "v1", g)
    assert a == b
    c = cache_key("hello!", "model", "v1", "v1", g)
    assert a != c


def test_extract_json_fenced():
    raw = '```json\n{"blocks":[{"id":"a","zh":"你好"}],"new_terms":[]}\n```'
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
    assert isinstance(js["schema"], str)


def test_response_max_tokens_covers_source():
    blocks = [{"id": "a", "text_en": "x" * 5000}]
    assert response_max_tokens(blocks) >= 5000
    assert response_max_tokens([{"id": "a", "text_en": "hi"}]) == 4096
    assert response_max_tokens([{"id": "a", "text_en": "y" * 40000}]) == 32768


def _ok_response(zh: str = "你好") -> dict:
    body = json.dumps(
        {"blocks": [{"id": "a", "zh": zh}], "new_terms": []},
        ensure_ascii=False,
    )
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
            glossary=[],
            domain="technical",
        )

    kwargs = mock_client.converse.call_args.kwargs
    assert kwargs["outputConfig"] == structured_output_config()
    assert kwargs["inferenceConfig"]["temperature"] == 0.2
    assert kwargs["inferenceConfig"]["maxTokens"] == response_max_tokens(
        [{"id": "a", "text_en": "Hello"}]
    )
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
                glossary=[],
            )
    assert mock_client.converse.call_count == 1


def test_translate_retries_malformed_output(monkeypatch):
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    monkeypatch.delenv("HTTP_PROXY", raising=False)
    monkeypatch.delenv("http_proxy", raising=False)
    monkeypatch.delenv("https_proxy", raising=False)

    mock_client = MagicMock()
    mock_client.converse.side_effect = [
        {
            "stopReason": "malformed_model_output",
            "output": {"message": {"content": [{"text": ""}]}},
            "usage": {},
        },
        _ok_response("甲"),
    ]
    mock_session = MagicMock()
    mock_session.client.return_value = mock_client

    with (
        patch("boto3.Session", return_value=mock_session),
        patch("pdf_trans.bedrock.time.sleep"),
    ):
        parsed, _usage = BedrockTranslator(BedrockConfig()).translate(
            blocks=[{"id": "a", "text_en": "Hello"}],
            glossary=[],
        )
    assert parsed["blocks"][0]["zh"] == "甲"
    assert mock_client.converse.call_count == 2
