from pdf_trans.bedrock import MockTranslator, cache_key, extract_json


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
