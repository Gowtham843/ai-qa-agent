"""Optional check against the real OpenRouter service. Skipped unless a key is configured.

Run with your own key (it is read from the environment and never stored or printed):

    OPENROUTER_API_KEY=... python -m pytest tests/test_openrouter_live.py -q

Normal CI has no key, so this file is skipped there. The call is tiny (a few tokens).
"""

from __future__ import annotations

import asyncio
import os

import pytest

from ai_qa_agent.provider import OpenRouterClient

pytestmark = pytest.mark.skipif(
    not os.getenv("OPENROUTER_API_KEY"), reason="OPENROUTER_API_KEY is not set"
)


def test_real_openrouter_round_trip():
    reply = asyncio.run(
        OpenRouterClient(timeout=60).chat(
            [{"role": "user", "content": "Reply with the single word: pong"}], max_tokens=16
        )
    )
    assert isinstance(reply, str) and reply.strip()


def test_real_openrouter_rejects_an_invalid_key():
    from ai_qa_agent.provider import ProviderError

    bad = OpenRouterClient(api_key="sk-or-invalid-0000", timeout=60)  # pragma: allowlist secret
    with pytest.raises(ProviderError) as caught:
        asyncio.run(bad.chat([{"role": "user", "content": "ping"}], max_tokens=4))
    assert "sk-or-invalid-0000" not in str(caught.value)  # pragma: allowlist secret
