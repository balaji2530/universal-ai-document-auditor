"""LLM clients for Anthropic web-search audits and NVIDIA model-only audits."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Protocol

import httpx

API_URL = "https://api.anthropic.com/v1/messages"
GEMINI_API_URL = "https://generativelanguage.googleapis.com/v1beta/models"
DEEPSEEK_MESSAGES_API_URL = "https://api.deepseek.com/anthropic/v1/messages"
BING_SEARCH_API_URL = "https://api.bing.microsoft.com/v7.0/search"
OPENROUTER_API_URL = "https://openrouter.ai/api/v1/chat/completions"


class LLMError(RuntimeError):
    pass


@dataclass
class LLMResult:
    data: dict
    # url -> title, for every page the search tool actually returned.
    retrieved: dict[str, str] = field(default_factory=dict)
    searches: int = 0


class LLMClient(Protocol):
    supports_web_search: bool

    def complete_json(self, *, system: str, user: str, search_uses: int = 0, max_tokens: int = 2500) -> LLMResult: ...


def extract_json(text: str) -> dict:
    """Return the largest JSON object embedded in model output."""
    decoder = json.JSONDecoder()
    best: dict | None = None
    best_len = -1
    for index, char in enumerate(text):
        if char != "{":
            continue
        try:
            value, end = decoder.raw_decode(text[index:])
        except ValueError:
            continue
        if isinstance(value, dict) and end > best_len:
            best, best_len = value, end
    if best is None:
        raise LLMError("The model did not return a JSON object")
    return best


class AnthropicClient:
    supports_web_search = True

    def __init__(self, api_key: str, model: str, timeout: float = 150.0):
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    def complete_json(self, *, system: str, user: str, search_uses: int = 0, max_tokens: int = 2500) -> LLMResult:
        messages: list[dict] = [{"role": "user", "content": user}]
        retrieved: dict[str, str] = {}
        searches = 0
        text_parts: list[str] = []
        for _ in range(4):  # pause_turn continuations
            body: dict = {"model": self.model, "max_tokens": max_tokens, "system": system, "messages": messages}
            if search_uses:
                body["tools"] = [{"type": "web_search_20250305", "name": "web_search", "max_uses": search_uses}]
            try:
                response = httpx.post(
                    API_URL,
                    json=body,
                    timeout=self.timeout,
                    headers={
                        "x-api-key": self.api_key,
                        "anthropic-version": "2023-06-01",
                        "content-type": "application/json",
                    },
                )
            except httpx.HTTPError as exc:
                raise LLMError(f"Could not reach the Anthropic API: {exc}") from exc
            if response.status_code >= 400:
                raise LLMError(f"Anthropic API error {response.status_code}: {response.text[:300]}")
            payload = response.json()
            text_parts = []  # only the final turn's text carries the answer
            for block in payload.get("content", []):
                kind = block.get("type")
                if kind == "text":
                    text_parts.append(block.get("text", ""))
                elif kind == "server_tool_use" and block.get("name") == "web_search":
                    searches += 1
                elif kind == "web_search_tool_result" and isinstance(block.get("content"), list):
                    for item in block["content"]:
                        if item.get("type") == "web_search_result" and item.get("url"):
                            retrieved[item["url"]] = item.get("title", "")
            if payload.get("stop_reason") == "pause_turn":
                messages = [*messages, {"role": "assistant", "content": payload["content"]}]
                continue
            break
        return LLMResult(data=extract_json("\n".join(text_parts)), retrieved=retrieved, searches=searches)


class NvidiaClient:
    supports_web_search = False

    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str = "https://integrate.api.nvidia.com/v1",
        timeout: float = 150.0,
    ):
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def complete_json(self, *, system: str, user: str, search_uses: int = 0, max_tokens: int = 2500) -> LLMResult:
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "max_tokens": max(max_tokens, 16384),
            "temperature": 1,
            "top_p": 0.95,
            "seed": 42,
            "chat_template_kwargs": {"enable_thinking": True},
            "stream": True,
        }
        content_parts: list[str] = []
        finish_reason: str | None = None
        try:
            with httpx.stream(
                "POST",
                f"{self.base_url}/chat/completions",
                json=body,
                timeout=self.timeout,
                headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
            ) as response:
                if response.status_code >= 400:
                    response.read()
                    raise LLMError(f"NVIDIA API error {response.status_code}: {response.text[:300]}")
                for line in response.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if not data or data == "[DONE]":
                        continue
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError as exc:
                        raise LLMError("The NVIDIA API returned an invalid streaming response") from exc
                    choices = chunk.get("choices", [])
                    if not choices:
                        continue
                    choice = choices[0]
                    finish_reason = choice.get("finish_reason") or finish_reason
                    delta = choice.get("delta") or {}
                    content = delta.get("content")
                    if isinstance(content, str):
                        content_parts.append(content)
        except httpx.HTTPError as exc:
            raise LLMError(f"Could not reach the NVIDIA API: {exc}") from exc
        content = "".join(content_parts).strip()
        if not content:
            raise LLMError(f"The NVIDIA API returned no answer text (finish_reason={finish_reason or 'unknown'})")
        return LLMResult(data=extract_json(content))


class GeminiClient:
    supports_web_search = True

    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str = GEMINI_API_URL,
        timeout: float = 150.0,
    ):
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def complete_json(self, *, system: str, user: str, search_uses: int = 0, max_tokens: int = 2500) -> LLMResult:
        body: dict = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {
                "maxOutputTokens": max_tokens,
                "temperature": 0.2,
                "responseMimeType": "application/json",
            },
        }
        if search_uses:
            body["tools"] = [{"google_search": {}}]

        try:
            response = httpx.post(
                f"{self.base_url}/{self.model}:generateContent",
                json=body,
                timeout=self.timeout,
                headers={"x-goog-api-key": self.api_key, "Content-Type": "application/json"},
            )
        except httpx.HTTPError as exc:
            raise LLMError(f"Could not reach the Gemini API: {exc}") from exc
        if response.status_code >= 400:
            raise LLMError(f"Gemini API error {response.status_code}: {response.text[:300]}")

        payload = response.json()
        candidates = payload.get("candidates", [])
        if not candidates:
            block_reason = payload.get("promptFeedback", {}).get("blockReason", "unknown")
            raise LLMError(f"The Gemini API returned no candidate (block_reason={block_reason})")

        candidate = candidates[0]
        parts = candidate.get("content", {}).get("parts", [])
        text = "\n".join(part["text"] for part in parts if isinstance(part.get("text"), str))
        if not text.strip():
            raise LLMError("The Gemini API returned no answer text")

        retrieved: dict[str, str] = {}
        grounding = candidate.get("groundingMetadata", {})
        for chunk in grounding.get("groundingChunks", []):
            web = chunk.get("web", {})
            uri = web.get("uri")
            if uri:
                retrieved[uri] = web.get("title", "")
        searches = len(grounding.get("webSearchQueries", []))
        return LLMResult(data=extract_json(text), retrieved=retrieved, searches=searches)


class DeepSeekClient:
    supports_web_search = True

    def __init__(self, api_key: str, model: str, timeout: float = 150.0):
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    def complete_json(self, *, system: str, user: str, search_uses: int = 0, max_tokens: int = 2500) -> LLMResult:
        body: dict = {
            "model": self.model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": user}],
            "thinking": {"type": "disabled"},
            "stream": False,
        }
        if search_uses:
            body["tools"] = [
                {"type": "deepseek_web_search", "name": "deepseek_web_search"},
                {"type": "deepseek_read_url", "name": "deepseek_read_url"},
            ]

        try:
            response = httpx.post(
                DEEPSEEK_MESSAGES_API_URL,
                json=body,
                timeout=self.timeout,
                headers={
                    "x-api-key": self.api_key,
                    "anthropic-version": "2023-06-01",
                    "Content-Type": "application/json",
                },
            )
        except httpx.HTTPError as exc:
            raise LLMError(f"Could not reach the DeepSeek API: {exc}") from exc
        if response.status_code >= 400:
            raise LLMError(f"DeepSeek API error {response.status_code}: {response.text[:300]}")

        payload = response.json()
        text_parts: list[str] = []
        retrieved: dict[str, str] = {}
        searches = 0
        for block in payload.get("content", []):
            kind = block.get("type")
            if kind == "text":
                text_parts.append(block.get("text", ""))
                for citation in block.get("citations", []):
                    if citation.get("url"):
                        retrieved[citation["url"]] = citation.get("title", "")
            elif kind == "server_tool_use" and block.get("name") == "deepseek_web_search":
                searches += 1
            elif kind == "web_search_tool_result" and isinstance(block.get("content"), list):
                for item in block["content"]:
                    if item.get("type") == "web_search_result" and item.get("url"):
                        retrieved[item["url"]] = item.get("title", "")
            elif kind == "web_fetch_tool_result" and isinstance(block.get("content"), dict):
                item = block["content"]
                if item.get("url"):
                    retrieved[item["url"]] = item.get("title", "")

        return LLMResult(
            data=extract_json("\n".join(text_parts)),
            retrieved=retrieved,
            searches=searches,
        )


class OpenRouterClient:
    supports_web_search = False

    def __init__(self, api_key: str, model: str, timeout: float = 150.0):
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    def complete_json(self, *, system: str, user: str, search_uses: int = 0, max_tokens: int = 2500) -> LLMResult:
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "max_tokens": max_tokens,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
        }

        try:
            response = httpx.post(
                OPENROUTER_API_URL,
                json=body,
                timeout=self.timeout,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "HTTP-Referer": "http://localhost:8001",
                    "X-Title": "TrustChain AI",
                    "Content-Type": "application/json",
                },
            )
        except httpx.HTTPError as exc:
            raise LLMError(f"Could not reach the OpenRouter API: {exc}") from exc
        if response.status_code >= 400:
            raise LLMError(f"OpenRouter API error {response.status_code}: {response.text[:300]}")

        payload = response.json()
        choices = payload.get("choices", [])
        if not choices:
            raise LLMError("The OpenRouter API returned no choices")

        content = choices[0].get("message", {}).get("content", "")
        if not content:
            raise LLMError("The OpenRouter API returned no content")

        return LLMResult(data=extract_json(content))


class AzureClient:
    supports_web_search = True

    def __init__(
        self,
        api_key: str,
        endpoint: str,
        deployment: str,
        bing_search_key: str | None = None,
        api_version: str = "2024-08-01-preview",
        timeout: float = 150.0,
    ):
        self.api_key = api_key
        self.endpoint = endpoint.rstrip("/")
        self.deployment = deployment
        self.bing_search_key = bing_search_key
        self.api_version = api_version
        self.timeout = timeout

    def _search_web(self, query: str, num_results: int = 5) -> dict[str, str]:
        """Perform web search using Bing Search API."""
        if not self.bing_search_key:
            return {}

        try:
            params = {
                "q": query,
                "count": num_results,
                "responseFilter": "webpages",
            }
            response = httpx.get(
                BING_SEARCH_API_URL,
                params=params,
                timeout=30,
                headers={"Ocp-Apim-Subscription-Key": self.bing_search_key},
            )
            if response.status_code >= 400:
                return {}

            data = response.json()
            retrieved: dict[str, str] = {}
            for item in data.get("webPages", {}).get("value", []):
                url = item.get("url", "")
                title = item.get("name", "")
                if url:
                    retrieved[url] = title
            return retrieved
        except httpx.HTTPError:
            return {}

    def complete_json(self, *, system: str, user: str, search_uses: int = 0, max_tokens: int = 2500) -> LLMResult:
        retrieved: dict[str, str] = {}
        searches = 0
        augmented_user = user

        # If web search is requested, perform Bing search and augment the prompt
        if search_uses and self.bing_search_key:
            # Extract search queries from the user prompt (simple heuristic)
            # For better results, we could ask the model to generate search queries first
            search_queries = []
            lines = user.split("\n")
            for line in lines:
                if line.strip() and len(line.strip()) > 10:
                    search_queries.append(line.strip()[:100])

            # Perform searches for the first few queries
            for query in search_queries[:min(search_uses, 3)]:
                results = self._search_web(query, num_results=3)
                if results:
                    searches += 1
                    retrieved.update(results)

            # Augment the user prompt with search results
            if retrieved:
                search_context = "\n\nWeb search results:\n"
                for url, title in list(retrieved.items())[:10]:
                    search_context += f"- {title}: {url}\n"
                augmented_user = user + search_context

        # Call Azure OpenAI API
        body = {
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": augmented_user},
            ],
            "max_tokens": max_tokens,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
        }

        try:
            response = httpx.post(
                f"{self.endpoint}/openai/deployments/{self.deployment}/chat/completions?api-version={self.api_version}",
                json=body,
                timeout=self.timeout,
                headers={
                    "api-key": self.api_key,
                    "Content-Type": "application/json",
                },
            )
        except httpx.HTTPError as exc:
            raise LLMError(f"Could not reach the Azure OpenAI API: {exc}") from exc
        if response.status_code >= 400:
            raise LLMError(f"Azure OpenAI API error {response.status_code}: {response.text[:300]}")

        payload = response.json()
        choices = payload.get("choices", [])
        if not choices:
            raise LLMError("The Azure OpenAI API returned no choices")

        content = choices[0].get("message", {}).get("content", "")
        if not content:
            raise LLMError("The Azure OpenAI API returned no content")

        return LLMResult(data=extract_json(content), retrieved=retrieved, searches=searches)


def get_llm() -> LLMClient | None:
    from app.config import get_settings

    settings = get_settings()
    if not settings.ai_configured:
        return None
    if settings.llm_provider == "nvidia":
        return NvidiaClient(settings.nvidia_api_key, settings.model, settings.nvidia_base_url)
    if settings.llm_provider == "gemini":
        return GeminiClient(settings.gemini_api_key, settings.model)
    if settings.llm_provider == "deepseek":
        return DeepSeekClient(settings.deepseek_api_key, settings.model)
    if settings.llm_provider == "azure":
        return AzureClient(
            settings.azure_api_key,
            settings.azure_endpoint,
            settings.azure_deployment,
            settings.bing_search_key,
        )
    if settings.llm_provider == "openrouter":
        return OpenRouterClient(settings.openrouter_api_key, settings.model)
    return AnthropicClient(settings.anthropic_api_key, settings.model)
