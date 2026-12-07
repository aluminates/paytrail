"""LLM clients with one shape: create(system, tools, messages) -> LLMResponse.

AnthropicLLM calls Claude. MockLLM plays a fixed plan (call these tools, then submit what a
policy function composes) so the loops, judges and outbox run offline and in CI.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from podpay.knowledge import get_knowledge
from podpay.settings import get_settings

log = logging.getLogger(__name__)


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


FOUNDRY_SCOPE = "https://ai.azure.com/.default"
REQUEST_ID_HEADERS = ("request-id", "apim-request-id", "x-request-id")


def build_client(s=None) -> tuple[Any, str]:
    """(client, description). LLM_PROVIDER=foundry -> AnthropicFoundry (Azure AI Foundry), else Anthropic."""
    import anthropic

    s = s or get_settings()
    if s.llm_provider == "foundry":
        kwargs: dict[str, Any] = {}
        if s.anthropic_foundry_base_url:
            kwargs["base_url"] = s.anthropic_foundry_base_url
        elif s.anthropic_foundry_resource:
            kwargs["resource"] = s.anthropic_foundry_resource
        else:
            raise RuntimeError("LLM_PROVIDER=foundry needs ANTHROPIC_FOUNDRY_RESOURCE or ANTHROPIC_FOUNDRY_BASE_URL")
        if s.anthropic_foundry_api_key:
            kwargs["api_key"] = s.anthropic_foundry_api_key
            auth = "api key"
        else:
            try:
                from azure.identity import DefaultAzureCredential, get_bearer_token_provider
            except ImportError as error:
                raise RuntimeError("LLM_PROVIDER=foundry needs ANTHROPIC_FOUNDRY_API_KEY, or the 'azure' extra "
                                   "(pip install -e \".[azure]\") for Entra ID") from error
            kwargs["azure_ad_token_provider"] = get_bearer_token_provider(DefaultAzureCredential(), FOUNDRY_SCOPE)
            auth = "Entra ID"
        where = kwargs.get("base_url") or kwargs["resource"]
        return anthropic.AnthropicFoundry(**kwargs), f"foundry ({where}, {auth})"
    if s.llm_provider != "anthropic":
        raise RuntimeError(f"LLM_PROVIDER must be anthropic or foundry, not {s.llm_provider!r}")
    if not s.anthropic_api_key:
        raise RuntimeError("LLM_MODE=live needs ANTHROPIC_API_KEY (or LLM_PROVIDER=foundry)")
    return anthropic.Anthropic(api_key=s.anthropic_api_key), "anthropic"


def model_name(s=None) -> str:
    """The Foundry deployment name (CLAUDE_DEPLOYMENT) when set, else the model id in knowledge/agents.yaml."""
    s = s or get_settings()
    return s.claude_deployment or str(get_knowledge().agents["model"])


def request_ids(error: Exception) -> str:
    headers = getattr(getattr(error, "response", None), "headers", None) or {}
    found = [f"{h}={headers[h]}" for h in REQUEST_ID_HEADERS if h in headers]
    return ", ".join(found) or "no request id"


class AnthropicLLM:
    def __init__(self, client: Any = None) -> None:
        if client is None:
            client, self.provider = build_client()
        else:
            self.provider = "injected"
        self.client = client
        self.model = model_name()
        self.cfg = get_knowledge().agents

    def create(self, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> LLMResponse:
        import anthropic

        for attempt in range(3):
            try:
                response = self.client.messages.create(
                    model=self.model, max_tokens=int(self.cfg["max_tokens"]),
                    temperature=float(self.cfg.get("temperature", 0.0)),
                    system=system, tools=tools, messages=messages,
                )
                break
            except (anthropic.APIConnectionError, anthropic.RateLimitError, anthropic.InternalServerError) as error:
                log.warning("Claude call failed (%s, attempt %d/3): %s [%s]", self.provider, attempt + 1,
                            type(error).__name__, request_ids(error))
                if attempt == 2:
                    raise
                time.sleep(2 * (attempt + 1))
            except anthropic.APIStatusError as error:
                log.error("Claude call rejected (%s): %s [%s]", self.provider, error, request_ids(error))
                raise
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
