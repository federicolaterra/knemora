"""Deterministic test doubles; no real model is required."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any

from app.llm import (
    ChatChunk,
    ChatMessage,
    ChatRequest,
    ChatResponse,
    ChatUsage,
    LLMCapabilities,
    LLMHealth,
)


class FakeLLMProvider:
    """Fake provider with a stable visible answer and hidden-reasoning fixture."""

    @property
    def capabilities(self) -> LLMCapabilities:
        return LLMCapabilities(
            streaming=True,
            structured_output=True,
            cancellation=True,
            max_context_tokens=8192,
        )

    async def health(self) -> LLMHealth:
        return LLMHealth(healthy=True, provider="fake", model="fake-local")

    async def chat(self, request: ChatRequest) -> ChatResponse:
        assert request.messages
        return ChatResponse(
            message=ChatMessage(
                role="assistant", content="<think>private scratchpad</think>Hello from fake."
            ),
            model="fake-local",
            finish_reason="stop",
            usage=ChatUsage(prompt_tokens=3, completion_tokens=4, total_tokens=7),
        )

    async def stream(self, request: ChatRequest) -> AsyncIterator[ChatChunk]:
        assert request.messages
        for delta in ("<think>private ", "scratchpad</think>Hello ", "from fake."):
            yield ChatChunk(delta=delta, model="fake-local")
        yield ChatChunk(delta="", done=True, model="fake-local", finish_reason="stop")


async def post_compile(client: Any, version_id: object) -> Any:
    response = await client.post(f"/api/v1/document-versions/{version_id}/compile")
    if response.status_code != 200:
        return response
    for _ in range(500):
        if response.json()["status"] in ("COMPLETED", "FAILED"):
            return response
        await asyncio.sleep(0.01)
        response = await client.get(f"/api/v1/knowledge-compilation-jobs/{response.json()['id']}")
    raise AssertionError(f"Compilation job never finished: {response.json()}")
