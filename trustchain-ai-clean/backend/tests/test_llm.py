import json

from app.config import get_settings
from app.services.llm import DeepSeekClient, GeminiClient, NvidiaClient, get_llm


def test_nvidia_is_default_provider(monkeypatch):
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.delenv("TRUSTCHAIN_MODEL", raising=False)
    monkeypatch.delenv("NVIDIA_MODEL", raising=False)
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)

    settings = get_settings()
    client = get_llm()

    assert settings.llm_provider == "nvidia"
    assert settings.model == "nvidia/nemotron-3.5-super-vl-120b-a12b"
    assert client is None


def test_nvidia_client_uses_openai_compatible_chat_completions(monkeypatch):
    captured = {}

    class Response:
        status_code = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def iter_lines(self):
            chunks = [
                {"choices": [{"delta": {"reasoning_content": "Thinking..."}, "finish_reason": None}]},
                {"choices": [{"delta": {"content": 'Result: {"verdict":'}, "finish_reason": None}]},
                {"choices": [{"delta": {"content": '"UNVERIFIABLE"}'}, "finish_reason": "stop"}]},
            ]
            return iter([*(f"data: {json.dumps(chunk)}" for chunk in chunks), "data: [DONE]"])

    def fake_stream(method, url, *, json, timeout, headers):
        captured.update(url=url, method=method, body=json, timeout=timeout, headers=headers)
        return Response()

    monkeypatch.setattr("app.services.llm.httpx.stream", fake_stream)
    client = NvidiaClient("test-key", "nvidia/test-model", "https://example.test/v1/")
    result = client.complete_json(system="system", user="user", search_uses=4, max_tokens=123)

    assert captured["url"] == "https://example.test/v1/chat/completions"
    assert captured["method"] == "POST"
    assert captured["headers"]["Authorization"] == "Bearer test-key"
    assert captured["body"]["model"] == "nvidia/test-model"
    assert captured["body"]["messages"] == [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "user"},
    ]
    assert captured["body"]["stream"] is True
    assert captured["body"]["max_tokens"] == 16384
    assert captured["body"]["chat_template_kwargs"] == {"enable_thinking": True}
    assert result.data == {"verdict": "UNVERIFIABLE"}
    assert result.retrieved == {} and result.searches == 0


def test_get_llm_selects_nvidia_from_environment(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "nvidia")
    monkeypatch.setenv("NVIDIA_API_KEY", "test-key")
    monkeypatch.setenv("NVIDIA_MODEL", "nvidia/custom")
    monkeypatch.setenv("NVIDIA_BASE_URL", "https://example.test/v1")
    monkeypatch.delenv("TRUSTCHAIN_MODEL", raising=False)

    client = get_llm()

    assert isinstance(client, NvidiaClient)
    assert client.model == "nvidia/custom"
    assert client.base_url == "https://example.test/v1"
    assert client.supports_web_search is False


def test_gemini_client_uses_google_search_grounding_and_captures_sources(monkeypatch):
    captured = {}

    class Response:
        status_code = 200

        def json(self):
            return {
                "candidates": [{
                    "content": {"parts": [{"text": '{"verdict":"SUPPORTED"}'}]},
                    "groundingMetadata": {
                        "webSearchQueries": ["claim source"],
                        "groundingChunks": [{"web": {
                            "uri": "https://example.gov/record",
                            "title": "Official record",
                        }}],
                    },
                }],
            }

    def fake_post(url, *, json, timeout, headers):
        captured.update(url=url, body=json, timeout=timeout, headers=headers)
        return Response()

    monkeypatch.setattr("app.services.llm.httpx.post", fake_post)
    client = GeminiClient("test-key", "gemini-3.6-flash")
    result = client.complete_json(system="instructions", user="Check this claim", search_uses=4, max_tokens=1500)

    assert captured["url"].endswith("/gemini-3.6-flash:generateContent")
    assert captured["headers"]["x-goog-api-key"] == "test-key"
    assert captured["body"]["tools"] == [{"google_search": {}}]
    assert captured["body"]["systemInstruction"]["parts"][0]["text"] == "instructions"
    assert result.data == {"verdict": "SUPPORTED"}
    assert result.retrieved == {"https://example.gov/record": "Official record"}
    assert result.searches == 1


def test_get_llm_selects_gemini_from_environment(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.delenv("TRUSTCHAIN_MODEL", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)

    client = get_llm()

    assert isinstance(client, GeminiClient)
    assert client.model == "gemini-3.6-flash"
    assert client.supports_web_search is True


def test_deepseek_client_uses_server_web_tools_and_tracks_returned_sources(monkeypatch):
    captured = {}

    class Response:
        status_code = 200

        def json(self):
            return {
                "content": [
                    {
                        "type": "server_tool_use",
                        "name": "deepseek_web_search",
                        "input": {"action": "search", "query": "claim source"},
                    },
                    {
                        "type": "web_search_tool_result",
                        "content": [{
                            "type": "web_search_result",
                            "url": "https://example.gov/record",
                            "title": "Official record",
                        }],
                    },
                    {
                        "type": "text",
                        "text": '{"verdict":"SUPPORTED"}',
                        "citations": [{
                            "type": "web_search_result_location",
                            "url": "https://example.gov/record",
                            "title": "Official record",
                        }],
                    },
                ],
            }

    def fake_post(url, *, json, timeout, headers):
        captured.update(url=url, body=json, timeout=timeout, headers=headers)
        return Response()

    monkeypatch.setattr("app.services.llm.httpx.post", fake_post)
    client = DeepSeekClient("test-key", "deepseek-flash")
    result = client.complete_json(system="instructions", user="Check this claim", search_uses=4, max_tokens=1500)

    assert captured["url"] == "https://api.deepseek.com/anthropic/v1/messages"
    assert captured["headers"]["x-api-key"] == "test-key"
    assert captured["headers"]["anthropic-version"] == "2023-06-01"
    assert captured["body"]["model"] == "deepseek-flash"
    assert captured["body"]["max_tokens"] == 1500
    assert captured["body"]["thinking"] == {"type": "disabled"}
    assert captured["body"]["tools"] == [
        {"type": "deepseek_web_search", "name": "deepseek_web_search"},
        {"type": "deepseek_read_url", "name": "deepseek_read_url"},
    ]
    assert result.data == {"verdict": "SUPPORTED"}
    assert result.retrieved == {"https://example.gov/record": "Official record"}
    assert result.searches == 1


def test_deepseek_client_omits_web_tools_when_search_is_not_requested(monkeypatch):
    class Response:
        status_code = 200

        def json(self):
            return {"content": [{"type": "text", "text": '{"checkable":false}'}]}

    captured = {}

    def fake_post(url, *, json, timeout, headers):
        captured["body"] = json
        return Response()

    monkeypatch.setattr("app.services.llm.httpx.post", fake_post)
    result = DeepSeekClient("test-key", "deepseek-flash").complete_json(
        system="instructions", user="Extract claims", search_uses=0
    )

    assert "tools" not in captured["body"]
    assert result.data == {"checkable": False}
    assert result.retrieved == {}
    assert result.searches == 0


def test_get_llm_selects_deepseek_from_environment(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    monkeypatch.delenv("TRUSTCHAIN_MODEL", raising=False)
    monkeypatch.delenv("DEEPSEEK_MODEL", raising=False)

    client = get_llm()

    assert isinstance(client, DeepSeekClient)
    assert client.model == "deepseek-flash"
    assert client.supports_web_search is True
