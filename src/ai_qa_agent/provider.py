import os

import httpx


class ProviderError(RuntimeError):
    """Provider request or response error."""


class OpenRouterClient:
    def __init__(self, api_key=None, model=None, base_url=None, timeout=45.0):
        self.api_key = api_key or os.getenv("OPENROUTER_API_KEY")
        self.model = model or os.getenv("OPENROUTER_MODEL", "openai/gpt-4o-mini")
        self.base_url = (base_url or os.getenv(
            "OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"
        )).rstrip("/")
        self.timeout = timeout

    async def chat(self, messages: list[dict[str, str]], max_tokens: int = 2500) -> str:
        if not self.api_key:
            raise ProviderError("OPENROUTER_API_KEY is not configured")
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://github.com/Gowtham843/ai-qa-agent",
            "X-Title": "AI QA Agent",
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(
                    f"{self.base_url}/chat/completions",
                    headers=headers,
                    json={"model": self.model, "messages": messages,
                          "max_tokens": max_tokens, "temperature": 0.1},
                )
                response.raise_for_status()
                data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderError(f"OpenRouter request failed: {exc}") from exc
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError("Provider response did not contain message content") from exc
        if not isinstance(content, str) or not content.strip():
            raise ProviderError("Provider returned empty message content")
        return content.strip()
