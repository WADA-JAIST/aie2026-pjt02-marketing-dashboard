import json
from io import BytesIO
from urllib.request import Request

import pytest

from mkdash import summary


def test_summary_sends_only_aggregates_to_loopback(monkeypatch):
    captured = {}

    class Response(BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    def fake_urlopen(request, timeout):
        captured["request"] = request
        captured["timeout"] = timeout
        return Response(
            json.dumps(
                {"response": "優先して進捗を確認してください。"}, ensure_ascii=False
            ).encode()
        )

    monkeypatch.setattr(summary, "urlopen", fake_urlopen)
    result = summary.summarize_dashboard(
        [{"severity": "高", "message": "申込率が低下"}],
        [{"course_name": "講座A", "actual": 10, "target": 20, "raw_csv": "not sent"}],
        "2026-12-11",
        base_url="http://127.0.0.1:11434/",
        model="qwen2.5:3b",
        timeout=3,
    )

    request = captured["request"]
    assert isinstance(request, Request)
    assert request.full_url == "http://127.0.0.1:11434/api/generate"
    assert captured["timeout"] == 3
    body = json.loads(request.data)
    assert body["model"] == "qwen2.5:3b"
    assert "raw_csv" not in body["prompt"]
    assert result == "優先して進捗を確認してください。"


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1:11434",
        "http://example.com:11434",
        "http://user:pass@127.0.0.1:11434",
        "http://@127.0.0.1:11434",
        "http://127.0.0.1:0",
        "http://127.0.0.1:11434/other",
    ],
)
def test_summary_rejects_non_local_or_ambiguous_urls(url):
    with pytest.raises(summary.SummaryError):
        summary.summarize_dashboard([], [], "2026-12-11", base_url=url)


def test_summary_rejects_empty_model():
    with pytest.raises(summary.SummaryError, match="MKDASH_OLLAMA_MODEL"):
        summary.summarize_dashboard([], [], "2026-12-11", model=" ")


def test_summary_supports_ipv6_loopback(monkeypatch):
    captured = {}

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        return BytesIO(b'{"response":"ok"}')

    monkeypatch.setattr(summary, "urlopen", fake_urlopen)
    assert summary.summarize_dashboard([], [], "2026-12-11", base_url="http://[::1]:11434") == "ok"
    assert captured["url"] == "http://[::1]:11434/api/generate"


def test_summary_reports_connection_errors(monkeypatch):
    def fail_urlopen(*args, **kwargs):
        from urllib.error import URLError

        raise URLError("refused")

    monkeypatch.setattr(summary, "urlopen", fail_urlopen)
    with pytest.raises(summary.SummaryError, match="ローカル Ollama に接続できません"):
        summary.summarize_dashboard([], [], "2026-12-11")
