from unittest.mock import MagicMock, patch

from pdf_trans.bedrock import BedrockConfig, BedrockTranslator, proxies_from_env
from pdf_trans.cli import build_parser


def test_proxies_from_env(monkeypatch):
    monkeypatch.delenv("HTTP_PROXY", raising=False)
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    monkeypatch.delenv("http_proxy", raising=False)
    monkeypatch.delenv("https_proxy", raising=False)
    assert proxies_from_env() == {}

    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7890")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:7890")
    assert proxies_from_env() == {
        "http": "http://127.0.0.1:7890",
        "https": "http://127.0.0.1:7890",
    }


def test_aws_profile_optional_on_cli():
    parser = build_parser()
    args = parser.parse_args(
        ["init", "book.pdf", "--out", "./work/book", "--pages", "1-2"]
    )
    assert args.aws_profile is None


def test_bedrock_client_uses_proxy_and_default_session(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:8080")
    monkeypatch.delenv("HTTP_PROXY", raising=False)
    monkeypatch.delenv("http_proxy", raising=False)
    monkeypatch.delenv("https_proxy", raising=False)

    mock_session = MagicMock()
    mock_client = MagicMock()
    mock_session.client.return_value = mock_client

    with patch("boto3.Session", return_value=mock_session) as session_cls:
        translator = BedrockTranslator(
            BedrockConfig(aws_profile=None, region="ap-southeast-1")
        )
        client = translator._get_client()

    assert client is mock_client
    session_cls.assert_called_once_with()  # default chain — no profile_name
    kwargs = mock_session.client.call_args.kwargs
    assert kwargs["region_name"] == "ap-southeast-1"
    assert kwargs["config"].proxies == {"https": "http://proxy.example:8080"}
    assert kwargs["config"].read_timeout >= 120


def test_bedrock_client_optional_profile(monkeypatch):
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    monkeypatch.delenv("HTTP_PROXY", raising=False)
    monkeypatch.delenv("http_proxy", raising=False)
    monkeypatch.delenv("https_proxy", raising=False)

    mock_session = MagicMock()
    mock_session.client.return_value = MagicMock()

    with patch("boto3.Session", return_value=mock_session) as session_cls:
        translator = BedrockTranslator(
            BedrockConfig(aws_profile="my-bedrock", region="us-west-2")
        )
        translator._get_client()

    session_cls.assert_called_once_with(profile_name="my-bedrock")
