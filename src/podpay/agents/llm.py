"""LLM clients with one shape: create(system, tools, messages) -> LLMResponse.

AnthropicLLM calls Claude. MockLLM plays a fixed plan (call these tools, then submit what a
policy function composes) so the loops, judges and outbox run offline and in CI.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from podpay.knowledge import get_knowledge
from podpay.settings import get_settings


@dataclass
class LLMResponse:
    content: list[dict[str, Any]]
    stop_reason: str
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = ""

    @property
    def tool_uses(self) -> list[dict[str, Any]]:
        return [b for b in self.content if b.get("type") == "tool_use"]

    @property
    def text(self) -> str:
        return "\n".join(b.get("text", "") for b in self.content if b.get("type") == "text")


class AnthropicLLM:  # pragma: no cover - needs an API key
    def __init__(self) -> None:
        import anthropic

        s = get_settings()
        if not s.anthropic_api_key:
            raise RuntimeError("LLM_MODE=live needs ANTHROPIC_API_KEY")
        self.client = anthropic.Anthropic(api_key=s.anthropic_api_key)
        self.cfg = get_knowledge().agents

    def create(self, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> LLMResponse:
        import anthropic

        for attempt in range(3):
            try:
                response = self.client.messages.create(
                    model=self.cfg["model"], max_tokens=int(self.cfg["max_tokens"]),
                    temperature=float(self.cfg.get("temperature", 0.0)),
                    system=system, tools=tools, messages=messages,
                )
                break
            except (anthropic.APIConnectionError, anthropic.RateLimitError, anthropic.InternalServerError):
                if attempt == 2:
                    raise
                import time

                time.sleep(2 * (attempt + 1))
        content = []
        for block in response.content:
            if block.type == "text":
                content.append({"type": "text", "text": block.text})
            elif block.type == "tool_use":
                content.append({"type": "tool_use", "id": block.id, "name": block.name, "input": block.input})
        return LLMResponse(content=content, stop_reason=response.stop_reason or "end_turn",
                           input_tokens=response.usage.input_tokens, output_tokens=response.usage.output_tokens,
                           model=response.model)


@dataclass
class MockLLM:
    """Plays: each planned tool call in order, then the submit tool with policy(results)."""

    plan: list[tuple[str, dict[str, Any]]]
    submit_tool: str
    policy: Callable[[dict[str, Any]], dict[str, Any]]
    results: dict[str, Any] = field(default_factory=dict)
    _step: int = 0
    _ids: int = 0

    def _id(self) -> str:
        self._ids += 1
        return f"toolu_mock_{self._ids}"

    def create(self, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> LLMResponse:
        # collect the latest tool results so the policy can use them
        last = messages[-1] if messages else {}
        if last.get("role") == "user" and isinstance(last.get("content"), list):
            for block in last["content"]:
                if block.get("type") == "tool_result" and not block.get("is_error"):
                    name = block.get("_name", "")
                    try:
                        self.results[name] = json.loads(block.get("content") or "null")
                    except json.JSONDecodeError:
                        self.results[name] = block.get("content")
        if self._step < len(self.plan):
            name, args = self.plan[self._step]
            self._step += 1
            return LLMResponse([{"type": "tool_use", "id": self._id(), "name": name, "input": args}], "tool_use",
                               input_tokens=0, output_tokens=0, model="mock")
        return LLMResponse([{"type": "tool_use", "id": self._id(), "name": self.submit_tool, "input": self.policy(self.results)}],
                           "tool_use", model="mock")


def live() -> bool:
    return get_settings().llm_mode == "live"
