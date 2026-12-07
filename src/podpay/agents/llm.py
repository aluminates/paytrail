"""LLM clients with one shape: create(system, tools, messages) -> LLMResponse.

AnthropicLLM calls Claude (Anthropic API or Azure AI Foundry). AzureOpenAILLM calls an OpenAI model on
Azure through Chat Completions and translates both ways, so the loop sees one message format. MockLLM plays a fixed plan (call these tools, then submit what a
policy function composes) so the loops, judges and outbox run offline and in CI.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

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
REQUEST_ID_HEADERS = ("request-id", "apim-request-id", "x-request-id", "x-ms-request-id")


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
        raise RuntimeError(f"LLM_PROVIDER must be anthropic, foundry or azure_openai, not {s.llm_provider!r}")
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


AZURE_OPENAI_HOSTS = (".openai.azure.com", ".services.ai.azure.com")
HINTS = {404: "check base_url ends with /openai/v1/ and the deployment name",
         401: "check the key / Entra ID", 403: "check the key / Entra ID"}
NUDGE = re.compile(r"^Call (\S+) now\.$")
MAX_REPAIRS = 2  # malformed tool arguments: ask the model again at most this often


def azure_openai_base_url(url: str | None) -> str:
    """The v1 endpoint: https://<resource>.openai.azure.com/openai/v1/ or https://<resource>.services.ai.azure.com/openai/v1/."""
    if not url:
        raise RuntimeError("LLM_PROVIDER=azure_openai needs AZURE_OPENAI_BASE_URL")
    url = url.strip()
    if url.endswith("/openai/v1"):
        url += "/"
    host = urlparse(url).hostname or ""
    if urlparse(url).scheme != "https" or not host.endswith(AZURE_OPENAI_HOSTS) or not url.endswith("/openai/v1/"):
        raise RuntimeError(f"AZURE_OPENAI_BASE_URL must look like https://<resource>.openai.azure.com/openai/v1/ or "
                           f"https://<resource>.services.ai.azure.com/openai/v1/ (got {url!r})")
    return url


def build_azure_openai_client(s=None) -> tuple[Any, str]:
    from openai import OpenAI

    s = s or get_settings()
    base_url = azure_openai_base_url(s.azure_openai_base_url)
    if not s.azure_openai_deployment:
        raise RuntimeError("LLM_PROVIDER=azure_openai needs AZURE_OPENAI_DEPLOYMENT (the deployment name, sent as model)")
    if s.azure_openai_api_key:
        key: Any = s.azure_openai_api_key
        auth = "api key"
    else:
        try:
            from azure.identity import DefaultAzureCredential, get_bearer_token_provider
        except ImportError as error:
            raise RuntimeError("LLM_PROVIDER=azure_openai needs AZURE_OPENAI_API_KEY, or the 'azure' extra "
                               "(pip install -e \".[azure]\") for Entra ID") from error
        key = get_bearer_token_provider(DefaultAzureCredential(), FOUNDRY_SCOPE)
        auth = "Entra ID"
    # our own retry loop below; no api-version parameter on the v1 endpoint
    return OpenAI(base_url=base_url, api_key=key, max_retries=0), f"azure_openai ({base_url}, {auth})"


def check_config(s=None) -> list[str]:
    """Offline configuration check for the selected provider (no network). [] = looks usable."""
    s = s or get_settings()
    problems: list[str] = []
    if s.llm_provider == "azure_openai":
        try:
            azure_openai_base_url(s.azure_openai_base_url)
        except RuntimeError as error:
            problems.append(str(error))
        if not s.azure_openai_deployment:
            problems.append("AZURE_OPENAI_DEPLOYMENT is empty")
        if not s.azure_openai_api_key:
            try:
                import azure.identity  # noqa: F401
            except ImportError:
                problems.append("no AZURE_OPENAI_API_KEY and azure-identity is not installed (pip install -e \".[azure]\")")
    elif s.llm_provider == "foundry":
        if not (s.anthropic_foundry_resource or s.anthropic_foundry_base_url):
            problems.append("ANTHROPIC_FOUNDRY_RESOURCE or ANTHROPIC_FOUNDRY_BASE_URL is empty")
    elif s.llm_provider == "anthropic":
        if not s.anthropic_api_key:
            problems.append("ANTHROPIC_API_KEY is empty")
    else:
        problems.append(f"LLM_PROVIDER must be anthropic, foundry or azure_openai, not {s.llm_provider!r}")
    return problems


def to_openai_tools(specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                              "parameters": t["input_schema"]}} for t in specs]


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text", "") for b in content or [] if isinstance(b, dict) and b.get("type") == "text")


def to_openai_messages(system: str, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Our Anthropic-shaped history -> Chat Completions messages."""
    out: list[dict[str, Any]] = [{"role": "system", "content": system}]
    for m in messages:
        content = m.get("content")
        if m["role"] == "assistant":
            blocks = content if isinstance(content, list) else [{"type": "text", "text": content or ""}]
            calls = [{"id": b["id"], "type": "function",
                      "function": {"name": b["name"], "arguments": json.dumps(b.get("input") or {}, ensure_ascii=False)}}
                     for b in blocks if b.get("type") == "tool_use"]
            msg: dict[str, Any] = {"role": "assistant", "content": _text(blocks) or None}
            if calls:
                msg["tool_calls"] = calls
            out.append(msg)
            continue
        if isinstance(content, str):
            out.append({"role": "user", "content": content})
            continue
        for b in content or []:  # tool results first (they answer the previous assistant turn), then any text
            if b.get("type") == "tool_result":
                text = _text(b.get("content"))
                out.append({"role": "tool", "tool_call_id": b["tool_use_id"],
                            "content": f"[error] {text}" if b.get("is_error") else text})
        text = _text(content)
        if text:
            out.append({"role": "user", "content": text})
    return out


def forced_tool(messages: list[dict[str, Any]], specs: list[dict[str, Any]]) -> str | None:
    """The loop's nudge ("Call submit_x now.") names the tool the model must call next."""
    last = messages[-1] if messages else {}
    if last.get("role") == "user" and isinstance(last.get("content"), str):
        m = NUDGE.match(last["content"].strip())
        if m and m.group(1) in {t["name"] for t in specs}:
            return m.group(1)
    return None


STOP = {"tool_calls": "tool_use", "function_call": "tool_use", "length": "max_tokens", "stop": "end_turn",
        "content_filter": "refusal"}


class AzureOpenAILLM:
    """An OpenAI model on Azure (Foundry / Azure OpenAI v1 endpoint) behind the same create() as Claude."""

    def __init__(self, client: Any = None) -> None:
        if client is None:
            client, self.provider = build_azure_openai_client()
        else:
            self.provider = "injected"
        self.client = client
        self.model = get_settings().azure_openai_deployment or str(get_knowledge().agents["model"])
        self.cfg = get_knowledge().agents
        self.send_temperature = True

    def _call(self, **kwargs: Any) -> Any:
        import openai

        for attempt in range(3):
            try:
                if self.send_temperature:
                    kwargs["temperature"] = float(self.cfg.get("temperature", 0.0))
                else:
                    kwargs.pop("temperature", None)
                return self.client.chat.completions.create(**kwargs)
            except (openai.APIConnectionError, openai.RateLimitError, openai.InternalServerError) as error:
                log.warning("OpenAI call failed (%s, attempt %d/3): %s [%s]", self.provider, attempt + 1,
                            type(error).__name__, request_ids(error))
                if attempt == 2:
                    raise
                time.sleep(2 * (attempt + 1))
            except openai.BadRequestError as error:
                if self.send_temperature and "temperature" in str(error):  # some reasoning models take only the default
                    self.send_temperature = False
                    continue
                log.error("OpenAI call rejected (%s): %s [%s]", self.provider, error, request_ids(error))
                raise
            except openai.APIStatusError as error:
                hint = HINTS.get(error.status_code)
                log.error("OpenAI call rejected (%s): %s [%s]", self.provider, error, request_ids(error))
                if hint:
                    raise RuntimeError(f"{error.status_code} from {self.provider}: {hint}") from error
                raise
        raise RuntimeError("unreachable")

    def create(self, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> LLMResponse:
        chat = to_openai_messages(system, messages)
        forced = forced_tool(messages, tools)
        kwargs: dict[str, Any] = {"model": self.model, "messages": chat, "tools": to_openai_tools(tools),
                                  "max_completion_tokens": int(self.cfg["max_tokens"]),
                                  "tool_choice": {"type": "function", "function": {"name": forced}} if forced else "auto"}
        tokens_in = tokens_out = 0
        for repair in range(MAX_REPAIRS + 1):
            response = self._call(**kwargs)
            usage = getattr(response, "usage", None)
            tokens_in += getattr(usage, "prompt_tokens", 0) or 0
            tokens_out += getattr(usage, "completion_tokens", 0) or 0
            choice = response.choices[0]
            message = choice.message
            content: list[dict[str, Any]] = []
            if message.content:
                content.append({"type": "text", "text": message.content})
            bad: list[tuple[Any, str]] = []
            for call in message.tool_calls or []:
                try:
                    args = json.loads(call.function.arguments or "{}")
                    if not isinstance(args, dict):
                        raise ValueError("arguments must be a JSON object")
                    content.append({"type": "tool_use", "id": call.id, "name": call.function.name, "input": args})
                except ValueError as error:
                    bad.append((call, str(error)))
            if not bad or repair == MAX_REPAIRS:
                if bad:  # still malformed: hand the loop no tool call, so it nudges or stops for review
                    content = [b for b in content if b["type"] == "text"] or [{"type": "text", "text": ""}]
                uses = any(b["type"] == "tool_use" for b in content)
                stop = "tool_use" if uses else STOP.get(choice.finish_reason or "stop", "end_turn")
                if stop == "tool_use" and not uses:
                    stop = "end_turn"
                return LLMResponse(content=content, stop_reason=stop, input_tokens=tokens_in, output_tokens=tokens_out,
                                   model=getattr(response, "model", "") or self.model)
            # answer every call of the malformed turn with an error tool result and ask again
            why = {id(call): reason for call, reason in bad}
            replies: list[dict[str, Any]] = [{
                "role": "assistant", "content": message.content,
                "tool_calls": [{"id": c.id, "type": "function",
                                "function": {"name": c.function.name, "arguments": c.function.arguments or ""}}
                               for c in message.tool_calls]}]
            for c in message.tool_calls:
                if id(c) in why:
                    text = (f"[error] arguments were not valid JSON ({why[id(c)]}); "
                            f"call {c.function.name} again with a JSON object")
                else:
                    text = "[error] not run: another call in this turn had invalid arguments; repeat it"
                replies.append({"role": "tool", "tool_call_id": c.id, "content": text})
            kwargs["messages"] = kwargs["messages"] + replies
        raise RuntimeError("unreachable")


def make_llm() -> Any:
    """The live client for LLM_PROVIDER: anthropic | foundry (Claude) or azure_openai (an OpenAI model)."""
    if get_settings().llm_provider == "azure_openai":
        return AzureOpenAILLM()
    return AnthropicLLM()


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
