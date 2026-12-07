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

from paytrail.knowledge import get_knowledge
from paytrail.settings import get_settings

log = logging.getLogger(__name__)


@dataclass
class LLMResponse:
    content: list[dict[str, Any]]
    stop_reason: str
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = ""
    events: list[dict[str, Any]] = field(default_factory=list)  # provider notes for agent_run.log
    malformed_tool_calls: int = 0
    repairs: int = 0  # extra model calls to repair malformed tool calls (count toward max_steps)
    reasoning_tokens: int = 0  # part of output_tokens (OpenAI reasoning models)

    @property
    def tool_uses(self) -> list[dict[str, Any]]:
        return [b for b in self.content if b.get("type") == "tool_use"]

    @property
    def text(self) -> str:
        return "\n".join(b.get("text", "") for b in self.content if b.get("type") == "text")


FOUNDRY_SCOPE = "https://ai.azure.com/.default"
REQUEST_ID_HEADERS = ("request-id", "apim-request-id", "x-request-id", "x-ms-request-id")


def _tls_kwargs(s, sdk: Any) -> dict[str, Any]:
    """TLS_TRUST=system|bundle: the SDK's own http client, verifying with those roots; certifi keeps the default."""
    from paytrail import tls

    client = tls.http_client(s, factory=sdk.DefaultHttpxClient)
    return {"http_client": client} if client is not None else {}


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
        return anthropic.AnthropicFoundry(**kwargs, **_tls_kwargs(s, anthropic)), f"foundry ({where}, {auth})"
    if s.llm_provider != "anthropic":
        raise RuntimeError(f"LLM_PROVIDER must be anthropic, foundry or azure_openai, not {s.llm_provider!r}")
    if not s.anthropic_api_key:
        raise RuntimeError("LLM_MODE=live needs ANTHROPIC_API_KEY (or LLM_PROVIDER=foundry)")
    return anthropic.Anthropic(api_key=s.anthropic_api_key, **_tls_kwargs(s, anthropic)), "anthropic"


def model_name(s=None) -> str:
    """The Foundry deployment name (CLAUDE_DEPLOYMENT) when set, else the model id in knowledge/agents.yaml."""
    s = s or get_settings()
    return s.claude_deployment or str(get_knowledge().agents["model"])


FOUNDRY_BASE_URL = re.compile(r"^https://[a-z0-9][a-z0-9-]*\.services\.ai\.azure\.com/anthropic/?$")
RESOURCE_NAME = re.compile(r"^[a-z0-9][a-z0-9-]*$")
STATUS_HINTS = {
    "foundry": {401: "wrong key: check ANTHROPIC_FOUNDRY_API_KEY belongs to this resource (or your Entra ID login: az login)",
                403: "wrong resource or no access: check the resource name and that your key/identity has a role on it",
                404: "deployment name not found: the model parameter is the deployment name; check CLAUDE_DEPLOYMENT "
                     "and the resource / base URL"},
    "anthropic": {401: "wrong key: check ANTHROPIC_API_KEY", 403: "the key has no access to this model",
                  404: "model not found: check the model id in knowledge/agents.yaml"},
    "azure_openai": {404: "check base_url ends with /openai/v1/ and the deployment name",
                     401: "check the key / Entra ID", 403: "check the key / Entra ID"},
}


def status_hint(provider: str, status: int | None) -> str | None:
    return STATUS_HINTS.get(provider, {}).get(status or 0)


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
        self.kind = get_settings().llm_provider  # anthropic | foundry: picks the 401/403/404 hint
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
                hint = status_hint(self.kind, error.status_code)
                if hint:
                    raise RuntimeError(f"{error.status_code} from {self.provider}: {hint} [{request_ids(error)}]") from error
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
NUDGE = re.compile(r"^Call (\S+) now\.$")
MAX_REPAIRS_PER_RUN = 3  # malformed tool arguments: repair turns allowed in one agent run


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
    import openai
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
    return OpenAI(base_url=base_url, api_key=key, max_retries=0, **_tls_kwargs(s, openai)), f"azure_openai ({base_url}, {auth})"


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
        if s.anthropic_foundry_base_url:
            if not FOUNDRY_BASE_URL.match(s.anthropic_foundry_base_url.strip()):
                problems.append("ANTHROPIC_FOUNDRY_BASE_URL must look like https://<resource>.services.ai.azure.com/anthropic "
                                f"(got {s.anthropic_foundry_base_url!r})")
        elif s.anthropic_foundry_resource:
            if not RESOURCE_NAME.match(s.anthropic_foundry_resource.strip()):
                problems.append("ANTHROPIC_FOUNDRY_RESOURCE must be the resource name only (lowercase letters, digits, "
                                f"hyphens), not a URL (got {s.anthropic_foundry_resource!r})")
        else:
            problems.append("ANTHROPIC_FOUNDRY_RESOURCE or ANTHROPIC_FOUNDRY_BASE_URL is empty")
        if not s.anthropic_foundry_api_key:
            try:
                import azure.identity  # noqa: F401
            except ImportError:
                problems.append("no ANTHROPIC_FOUNDRY_API_KEY and azure-identity is not installed "
                                "(set the key, or pip install -e \".[azure]\" and az login for Entra ID)")
        if not s.claude_deployment:
            problems.append("CLAUDE_DEPLOYMENT is empty: on Foundry the model parameter is your deployment name "
                            f"(otherwise {model_name(s)!r} from knowledge/agents.yaml is sent)")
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


def default_reasoning_effort(api: str, configured: Any) -> str | None:
    """Chat Completions sends function tools on every call, which gpt-6-luna allows only with effort "none"."""
    if configured is None or str(configured).strip() == "":
        return "none" if api == "chat" else "low"
    return str(configured).strip().lower()


def rejects_parameter(message: str, name: str) -> bool:
    """A 400 saying the deployment does not know the parameter at all (not that a value or combination is wrong)."""
    text = message.lower()
    return name in text and "function tools" not in text and any(
        phrase in text for phrase in ("unsupported parameter", "unrecognized request argument", "unknown parameter",
                                      "is not supported with this model", "extra inputs are not permitted"))


STOP = {"tool_calls": "tool_use", "function_call": "tool_use", "length": "max_tokens", "stop": "end_turn",
        "content_filter": "refusal"}


class AzureOpenAILLM:
    """An OpenAI model on Azure (Foundry / Azure OpenAI v1 endpoint) behind the same create() as Claude.
    One instance serves one agent run, so the repair budget is per run."""

    def __init__(self, client: Any = None) -> None:
        if client is None:
            client, self.provider = build_azure_openai_client()
        else:
            self.provider = "injected"
        self.client = client
        self.model = get_settings().azure_openai_deployment or str(get_knowledge().agents["model"])
        self.cfg = get_knowledge().agents
        limits = (self.cfg.get("providers") or {}).get("azure_openai") or {}
        self.max_tokens = int(limits.get("max_completion_tokens", 16000))
        self.max_tokens_cap = int(limits.get("max_completion_tokens_cap", self.max_tokens * 2))
        self.api = str(limits.get("api") or "chat")
        if self.api not in ("chat", "responses"):
            raise RuntimeError(f"knowledge/agents.yaml providers.azure_openai.api must be chat or responses, not {self.api!r}")
        self.reasoning_effort = default_reasoning_effort(self.api, limits.get("reasoning_effort"))
        self.send_temperature = True
        self.turns: dict[str, list[dict[str, Any]]] = {}  # responses: each assistant turn's items as returned
        self.repairs_used = 0
        self._events: list[dict[str, Any]] = []

    def _call(self, **kwargs: Any) -> Any:
        import openai

        create = self.client.responses.create if self.api == "responses" else self.client.chat.completions.create
        param = "reasoning" if self.api == "responses" else "reasoning_effort"
        for attempt in range(3):
            try:
                if self.send_temperature:
                    kwargs["temperature"] = float(self.cfg.get("temperature", 0.0))
                else:
                    kwargs.pop("temperature", None)
                if self.reasoning_effort and self.api == "responses":
                    kwargs["reasoning"] = {"effort": self.reasoning_effort}
                    kwargs["include"] = ["reasoning.encrypted_content"]  # stateless: reasoning comes back to us
                elif self.reasoning_effort:
                    kwargs["reasoning_effort"] = self.reasoning_effort
                else:
                    for key in ("reasoning", "reasoning_effort", "include"):
                        kwargs.pop(key, None)
                return create(**kwargs)
            except (openai.APIConnectionError, openai.RateLimitError, openai.InternalServerError) as error:
                log.warning("OpenAI call failed (%s, attempt %d/3): %s [%s]", self.provider, attempt + 1,
                            type(error).__name__, request_ids(error))
                if attempt == 2:
                    raise
                time.sleep(2 * (attempt + 1))
            except openai.BadRequestError as error:
                if self.reasoning_effort and rejects_parameter(str(error), param):
                    log.warning("deployment %s does not accept %s=%s; retrying without it [%s]", self.model, param,
                                self.reasoning_effort, request_ids(error))
                    self._events.append({"provider": "reasoning_effort_dropped", "deployment": self.model,
                                         "reasoning_effort": self.reasoning_effort})
                    self.reasoning_effort = None
                    continue
                if "reasoning_effort" in str(error) and "function tools" in str(error).lower():
                    log.error("OpenAI call rejected (%s): %s [%s]", self.provider, error, request_ids(error))
                    raise RuntimeError(f"400 from {self.provider}: this deployment takes function tools on Chat Completions "
                                       "only with reasoning_effort none; set providers.azure_openai.reasoning_effort: none "
                                       f"or api: responses in knowledge/agents.yaml [{request_ids(error)}]") from error
                if self.send_temperature and "temperature" in str(error):  # some reasoning models take only the default
                    self.send_temperature = False
                    log.warning("deployment %s rejected temperature; retrying without it [%s]", self.model,
                                request_ids(error))
                    self._events.append({"provider": "temperature_dropped", "deployment": self.model})
                    continue
                log.error("OpenAI call rejected (%s): %s [%s]", self.provider, error, request_ids(error))
                raise
            except openai.APIStatusError as error:
                hint = status_hint("azure_openai", error.status_code)
                log.error("OpenAI call rejected (%s): %s [%s]", self.provider, error, request_ids(error))
                if hint:
                    raise RuntimeError(f"{error.status_code} from {self.provider}: {hint} [{request_ids(error)}]") from error
                raise
        raise RuntimeError("unreachable")

    def create(self, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> LLMResponse:
        if self.api == "responses":
            return create_responses(self, system, tools, messages)
        forced = forced_tool(messages, tools)
        limit = self.max_tokens
        kwargs: dict[str, Any] = {"model": self.model, "messages": to_openai_messages(system, messages),
                                  "tools": to_openai_tools(tools), "max_completion_tokens": limit,
                                  "tool_choice": {"type": "function", "function": {"name": forced}} if forced else "auto"}
        self._events = []
        tokens_in = tokens_out = malformed = repairs = 0
        length_retried = False
        while True:
            response = self._call(**kwargs)
            usage = getattr(response, "usage", None)
            tokens_in += getattr(usage, "prompt_tokens", 0) or 0
            tokens_out += getattr(usage, "completion_tokens", 0) or 0
            choice = response.choices[0]
            message = choice.message
            content: list[dict[str, Any]] = [{"type": "text", "text": message.content}] if message.content else []
            bad: list[tuple[Any, str]] = []
            for call in message.tool_calls or []:
                try:
                    args = json.loads(call.function.arguments or "{}")
                    if not isinstance(args, dict):
                        raise ValueError("arguments must be a JSON object")
                    content.append({"type": "tool_use", "id": call.id, "name": call.function.name, "input": args})
                except ValueError as error:
                    bad.append((call, str(error)))
            if bad:
                malformed += len(bad)
                repairing = self.repairs_used < MAX_REPAIRS_PER_RUN
                for call, why in bad:
                    self._events.append({"provider": "malformed_tool_call", "attempt": self.repairs_used + 1,
                                         "tool": call.function.name, "error": why[:120],
                                         "action": "repair" if repairing else "dropped (repair cap reached)"})
                if repairing:
                    self.repairs_used += 1
                    repairs += 1
                    kwargs["messages"] = kwargs["messages"] + _repair_messages(message, bad)
                    continue
                # cap reached: hand the loop no tool call, so it nudges or stops for review
                content = [b for b in content if b["type"] == "text"]
            uses = any(b["type"] == "tool_use" for b in content)
            if not uses and choice.finish_reason == "length" and not length_retried:
                bigger = min(limit * 2, self.max_tokens_cap)
                if bigger > limit:
                    self._events.append({"provider": "length_retry", "max_completion_tokens": [limit, bigger]})
                    log.warning("deployment %s hit max_completion_tokens=%d with no tool call; retrying with %d",
                                self.model, limit, bigger)
                    limit, length_retried = bigger, True
                    kwargs["max_completion_tokens"] = bigger
                    continue
            stop = "tool_use" if uses else STOP.get(choice.finish_reason or "stop", "end_turn")
            if stop == "tool_use" and not uses:
                stop = "end_turn"
            return LLMResponse(content=content or [{"type": "text", "text": ""}], stop_reason=stop,
                               input_tokens=tokens_in, output_tokens=tokens_out,
                               model=getattr(response, "model", "") or self.model, events=list(self._events),
                               malformed_tool_calls=malformed, repairs=repairs)


def _repair_messages(message: Any, bad: list[tuple[Any, str]]) -> list[dict[str, Any]]:
    """Answer every call of a malformed turn with an error tool result, so the model can call again."""
    why = {id(call): reason for call, reason in bad}
    out: list[dict[str, Any]] = [{
        "role": "assistant", "content": message.content,
        "tool_calls": [{"id": c.id, "type": "function",
                        "function": {"name": c.function.name, "arguments": c.function.arguments or ""}}
                       for c in message.tool_calls]}]
    for c in message.tool_calls:
        if id(c) in why:
            text = f"[error] arguments were not valid JSON ({why[id(c)]}); call {c.function.name} again with a JSON object"
        else:
            text = "[error] not run: another call in this turn had invalid arguments; repeat it"
        out.append({"role": "tool", "tool_call_id": c.id, "content": text})
    return out


def to_responses_tools(specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # strict defaults to true on the Responses API and needs closed schemas; ours are checked by the judge instead
    return [{"type": "function", "name": t["name"], "description": t.get("description", ""),
             "parameters": t["input_schema"], "strict": False} for t in specs]


def _turn_key(blocks: list[dict[str, Any]]) -> str:
    """An assistant turn is known by its first tool call id (or its text when it called no tool)."""
    first = next((b["id"] for b in blocks if b.get("type") == "tool_use"), None)
    return f"call:{first}" if first else "text:" + _text(blocks)


def _plain(item: Any) -> Any:
    if hasattr(item, "model_dump"):
        return item.model_dump(exclude_none=True)
    if isinstance(item, dict):
        return {k: _plain(v) for k, v in item.items()}
    if isinstance(item, (list, tuple)):
        return [_plain(v) for v in item]
    if hasattr(item, "__dict__"):
        return {k: _plain(v) for k, v in vars(item).items() if v is not None}
    return item


def _output_text(item: dict[str, Any]) -> str:
    return "".join(c.get("text", "") for c in item.get("content") or [] if c.get("type") == "output_text")


def _replay(item: dict[str, Any]) -> dict[str, Any] | None:
    """An output item as the next request's input. Reasoning items go back unchanged (with encrypted_content);
    messages and calls go back without their server ids, which store=False never keeps."""
    kind = item.get("type")
    if kind == "reasoning":
        return item
    if kind == "function_call":
        return {"type": "function_call", "call_id": item["call_id"], "name": item["name"],
                "arguments": item.get("arguments") or ""}
    if kind == "message" and _output_text(item):
        return {"type": "message", "role": "assistant", "content": _output_text(item)}
    return None


def to_responses_input(messages: list[dict[str, Any]],
                       turns: dict[str, list[dict[str, Any]]] | None = None) -> list[dict[str, Any]]:
    """Our Anthropic-shaped history -> Responses input items. An assistant turn this provider produced is
    replayed from `turns` (reasoning items in their original order); otherwise it is rebuilt from our blocks."""
    turns = turns or {}
    out: list[dict[str, Any]] = []
    for m in messages:
        content = m.get("content")
        if m["role"] == "assistant":
            blocks = content if isinstance(content, list) else [{"type": "text", "text": content or ""}]
            stored = turns.get(_turn_key(blocks))
            if stored is not None:
                out.extend(stored)
                continue
            text = _text(blocks)
            if text:
                out.append({"type": "message", "role": "assistant", "content": text})
            out += [{"type": "function_call", "call_id": b["id"], "name": b["name"],
                     "arguments": json.dumps(b.get("input") or {}, ensure_ascii=False)}
                    for b in blocks if b.get("type") == "tool_use"]
            continue
        if isinstance(content, str):
            out.append({"type": "message", "role": "user", "content": content})
            continue
        for b in content or []:
            if b.get("type") == "tool_result":
                text = _text(b.get("content"))
                out.append({"type": "function_call_output", "call_id": b["tool_use_id"],
                            "output": f"[error] {text}" if b.get("is_error") else text})
        text = _text(content)
        if text:
            out.append({"type": "message", "role": "user", "content": text})
    return out


def create_responses(self: AzureOpenAILLM, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> LLMResponse:
    """The Responses API, stateless (store=False, no previous_response_id): reasoning items come back encrypted
    and are replayed with the function calls they preceded, so multi-turn tool use keeps its reasoning."""
    forced = forced_tool(messages, tools)
    limit = self.max_tokens
    kwargs: dict[str, Any] = {"model": self.model, "instructions": system,
                              "input": to_responses_input(messages, self.turns), "tools": to_responses_tools(tools),
                              "max_output_tokens": limit, "store": False,
                              "tool_choice": {"type": "function", "name": forced} if forced else "auto"}
    self._events = []
    tokens_in = tokens_out = reasoning = malformed = repairs = 0
    length_retried = False
    while True:
        response = self._call(**kwargs)
        usage = getattr(response, "usage", None)
        tokens_in += getattr(usage, "input_tokens", 0) or 0
        tokens_out += getattr(usage, "output_tokens", 0) or 0
        reasoning += getattr(getattr(usage, "output_tokens_details", None), "reasoning_tokens", 0) or 0
        items = [_plain(i) for i in getattr(response, "output", None) or []]
        replay = [r for r in map(_replay, items) if r is not None]
        content: list[dict[str, Any]] = []
        bad: list[tuple[dict[str, Any], str]] = []
        for item in items:
            if item.get("type") == "message" and _output_text(item):
                content.append({"type": "text", "text": _output_text(item)})
            elif item.get("type") == "function_call":
                try:
                    args = json.loads(item.get("arguments") or "{}")
                    if not isinstance(args, dict):
                        raise ValueError("arguments must be a JSON object")
                    content.append({"type": "tool_use", "id": item["call_id"], "name": item["name"], "input": args})
                except ValueError as error:
                    bad.append((item, str(error)))
        if bad:
            malformed += len(bad)
            repairing = self.repairs_used < MAX_REPAIRS_PER_RUN
            for item, why in bad:
                self._events.append({"provider": "malformed_tool_call", "attempt": self.repairs_used + 1,
                                     "tool": item["name"], "error": why[:120],
                                     "action": "repair" if repairing else "dropped (repair cap reached)"})
            if repairing:
                self.repairs_used += 1
                repairs += 1
                why_by_call = {item["call_id"]: why for item, why in bad}
                answers = [{"type": "function_call_output", "call_id": r["call_id"], "output": (
                    f"[error] arguments were not valid JSON ({why_by_call[r['call_id']]}); "
                    f"call {r['name']} again with a JSON object" if r["call_id"] in why_by_call
                    else "[error] not run: another call in this turn had invalid arguments; repeat it")}
                    for r in replay if r["type"] == "function_call"]
                kwargs["input"] = kwargs["input"] + replay + answers
                continue
            content = [b for b in content if b["type"] == "text"]  # cap reached: no tool call, the loop nudges
        uses = any(b["type"] == "tool_use" for b in content)
        incomplete = getattr(response, "status", "completed") == "incomplete"
        reason = getattr(getattr(response, "incomplete_details", None), "reason", None)
        if not uses and incomplete and reason == "max_output_tokens" and not length_retried:
            bigger = min(limit * 2, self.max_tokens_cap)
            if bigger > limit:
                self._events.append({"provider": "length_retry", "max_output_tokens": [limit, bigger]})
                log.warning("deployment %s hit max_output_tokens=%d with no tool call; retrying with %d",
                            self.model, limit, bigger)
                limit, length_retried = bigger, True
                kwargs["max_output_tokens"] = bigger
                continue
        if uses:
            stop = "tool_use"
        elif incomplete:
            stop = "refusal" if reason == "content_filter" else "max_tokens"
        else:
            stop = "end_turn"
        content = content or [{"type": "text", "text": ""}]
        kept = {b["id"] for b in content if b["type"] == "tool_use"}
        self.turns[_turn_key(content)] = [r for r in replay if r["type"] != "function_call" or r["call_id"] in kept]
        log.info("responses usage (%s, effort %s): %d in / %d out (%d reasoning)", self.model, self.reasoning_effort,
                 tokens_in, tokens_out, reasoning)
        return LLMResponse(content=content, stop_reason=stop, input_tokens=tokens_in, output_tokens=tokens_out,
                           model=getattr(response, "model", "") or self.model, events=list(self._events),
                           malformed_tool_calls=malformed, repairs=repairs, reasoning_tokens=reasoning)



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
