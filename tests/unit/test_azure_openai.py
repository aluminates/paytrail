"""The OpenAI-on-Azure provider with a fake client (no network): translation both ways, a tool loop
through the real runtime, malformed-argument recovery and the forced tool on the loop's nudge."""

from __future__ import annotations

import json
from types import SimpleNamespace as NS

import pytest


@pytest.fixture(autouse=True)
def chat_api(monkeypatch, request):
    """These tests cover the Chat Completions path (api: chat); test_azure_responses.py covers api: responses."""
    from paytrail.knowledge import get_knowledge

    if "env" in request.fixturenames:
        request.getfixturevalue("env")  # env reloads knowledge: patch the config it loads

    cfg = get_knowledge().agents["providers"]["azure_openai"]
    monkeypatch.setitem(cfg, "api", "chat")
    monkeypatch.setitem(cfg, "reasoning_effort", "none")


def call(id_: str, name: str, arguments: str) -> NS:
    return NS(id=id_, type="function", function=NS(name=name, arguments=arguments))


def reply(*, text: str | None = None, calls: list | None = None, finish: str = "tool_calls") -> NS:
    return NS(choices=[NS(message=NS(content=text, tool_calls=calls), finish_reason=finish)],
              usage=NS(prompt_tokens=100, completion_tokens=20), model="gpt-6-luna")


class FakeClient:
    def __init__(self, replies: list[NS]):
        self.replies = list(replies)
        self.requests: list[dict] = []
        self.chat = NS(completions=NS(create=self._create))

    def _create(self, **kwargs):
        self.requests.append(json.loads(json.dumps(kwargs, default=str)))
        return self.replies.pop(0)


SUBMIT = {"name": "submit_x", "description": "Submit.",
          "input_schema": {"type": "object", "properties": {"verdict": {"type": "string"}}, "required": ["verdict"]}}


def llm(client):
    from paytrail.agents.llm import AzureOpenAILLM

    return AzureOpenAILLM(client=client)


def test_tool_specs_and_history_translate_to_chat_completions():
    from paytrail.agents.llm import to_openai_messages, to_openai_tools

    assert to_openai_tools([SUBMIT]) == [{"type": "function", "function": {
        "name": "submit_x", "description": "Submit.", "parameters": SUBMIT["input_schema"]}}]
    history = [
        {"role": "user", "content": "Task"},
        {"role": "assistant", "content": [{"type": "text", "text": "Looking"},
                                          {"type": "tool_use", "id": "c1", "name": "get_x", "input": {"a": 1}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1", "content": "{}"},
                                     {"type": "tool_result", "tool_use_id": "c2", "content": "bad", "is_error": True}]},
    ]
    assert to_openai_messages("SYS", history) == [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "Task"},
        {"role": "assistant", "content": "Looking", "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "get_x", "arguments": '{"a": 1}'}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "{}"},
        {"role": "tool", "tool_call_id": "c2", "content": "[error] bad"},
    ]


def test_response_maps_to_our_blocks_stop_reasons_and_usage():
    fake = FakeClient([reply(text="ok", calls=[call("c1", "submit_x", '{"verdict": "contest"}')]),
                       reply(text="done", finish="stop"), reply(text="cut", finish="length"),
                       reply(text="cut again", finish="length")])
    model = llm(fake)
    r = model.create("SYS", [SUBMIT], [{"role": "user", "content": "go"}])
    assert r.content == [{"type": "text", "text": "ok"},
                         {"type": "tool_use", "id": "c1", "name": "submit_x", "input": {"verdict": "contest"}}]
    assert (r.stop_reason, r.input_tokens, r.output_tokens, r.model) == ("tool_use", 100, 20, "gpt-6-luna")
    assert fake.requests[0]["model"] == model.model and fake.requests[0]["tool_choice"] == "auto"
    assert "api_version" not in fake.requests[0] and "api-version" not in json.dumps(fake.requests[0])
    assert model.create("SYS", [SUBMIT], [{"role": "user", "content": "go"}]).stop_reason == "end_turn"
    assert model.create("SYS", [SUBMIT], [{"role": "user", "content": "go"}]).stop_reason == "max_tokens"  # after 1 retry


def test_malformed_arguments_get_an_error_result_and_a_second_try():
    fake = FakeClient([reply(calls=[call("c1", "submit_x", '{"verdict": "contest"')]),
                       reply(calls=[call("c2", "submit_x", '{"verdict": "contest"}')])])
    r = llm(fake).create("SYS", [SUBMIT], [{"role": "user", "content": "go"}])
    assert r.tool_uses == [{"type": "tool_use", "id": "c2", "name": "submit_x", "input": {"verdict": "contest"}}]
    assert r.input_tokens == 200  # both calls counted
    repair = fake.requests[1]["messages"][-2:]
    assert repair[0]["role"] == "assistant" and repair[0]["tool_calls"][0]["id"] == "c1"
    assert repair[1]["role"] == "tool" and repair[1]["tool_call_id"] == "c1" and "not valid JSON" in repair[1]["content"]


def test_malformed_arguments_that_never_heal_do_not_crash():
    fake = FakeClient([reply(calls=[call(f"c{i}", "submit_x", "not json")]) for i in range(4)])
    r = llm(fake).create("SYS", [SUBMIT], [{"role": "user", "content": "go"}])
    assert r.tool_uses == [] and r.stop_reason == "end_turn"
    assert r.malformed_tool_calls == 4 and r.repairs == 3


def test_repairs_are_logged_and_capped_at_three_per_run():
    model = llm(FakeClient([reply(calls=[call("a1", "submit_x", "{bad")]),
                            reply(calls=[call("a2", "submit_x", '{"verdict": "x"}')]),
                            reply(calls=[call("b1", "submit_x", "{bad")]),
                            reply(calls=[call("b2", "submit_x", "{bad")]),
                            reply(calls=[call("b3", "submit_x", "{bad")])]))
    first = model.create("SYS", [SUBMIT], [{"role": "user", "content": "go"}])
    assert first.repairs == 1 and first.tool_uses
    assert first.events[0]["provider"] == "malformed_tool_call" and first.events[0]["tool"] == "submit_x"
    assert first.events[0]["attempt"] == 1 and first.events[0]["action"] == "repair" and first.events[0]["error"]
    second = model.create("SYS", [SUBMIT], [{"role": "user", "content": "go"}])  # same run: 2 repairs left
    assert second.repairs == 2 and not second.tool_uses and second.malformed_tool_calls == 3
    assert [e["attempt"] for e in second.events] == [2, 3, 4]
    assert second.events[-1]["action"] == "dropped (repair cap reached)"


def test_length_stop_retries_once_with_double_the_limit():
    fake = FakeClient([reply(text="", finish="length"),
                       reply(calls=[call("c1", "submit_x", '{"verdict": "contest"}')])])
    model = llm(fake)
    r = model.create("SYS", [SUBMIT], [{"role": "user", "content": "go"}])
    assert r.tool_uses and fake.requests[0]["max_completion_tokens"] == model.max_tokens
    assert fake.requests[1]["max_completion_tokens"] == min(2 * model.max_tokens, model.max_tokens_cap)
    assert r.events == [{"provider": "length_retry", "max_completion_tokens": [16000, 32000]}]


def test_limits_come_from_knowledge():
    from paytrail.knowledge import get_knowledge

    model = llm(FakeClient([]))
    limits = get_knowledge().agents["providers"]["azure_openai"]
    assert (model.max_tokens, model.max_tokens_cap) == (limits["max_completion_tokens"], limits["max_completion_tokens_cap"])


def test_dropped_temperature_is_logged(caplog):
    import httpx
    import openai

    request = httpx.Request("POST", "https://x.openai.azure.com/openai/v1/chat/completions")
    rejected = openai.BadRequestError("Unsupported value: 'temperature' does not support 0",
                                      response=httpx.Response(400, request=request), body=None)

    class NoTemperature(FakeClient):
        def _create(self, **kwargs):
            if "temperature" in kwargs:
                raise rejected
            return super()._create(**kwargs)

    model = llm(NoTemperature([reply(calls=[call("c1", "submit_x", '{"verdict": "x"}')]),
                               reply(calls=[call("c2", "submit_x", '{"verdict": "x"}')])]))
    with caplog.at_level("WARNING"):
        first = model.create("SYS", [SUBMIT], [{"role": "user", "content": "go"}])
    assert first.events == [{"provider": "temperature_dropped", "deployment": model.model}]
    assert "rejected temperature" in caplog.text
    assert model.create("SYS", [SUBMIT], [{"role": "user", "content": "go"}]).events == []  # remembered for the run


def test_tool_loop_ends_in_a_judged_submit_and_nudge_forces_the_tool(env, monkeypatch):
    from paytrail.agents import runtime
    from paytrail.agents.runtime import AgentSpec, Tool
    from paytrail.db.models import AgentRun
    from paytrail.db.session import init_db, session_scope
    from paytrail.observability import run_report
    from paytrail.knowledge import get_knowledge
    from paytrail.settings import reset_settings_cache

    monkeypatch.setenv("LLM_MODE", "live")
    reset_settings_cache()
    init_db(drop=True)
    fake = FakeClient([
        reply(calls=[call("c0", "get_case", "{oops")]),                    # malformed: repaired inside the provider
        reply(calls=[call("c1", "get_case", "{}")]),                       # step 1: a read-only tool
        reply(text="I think we should contest.", finish="stop"),           # no tool call -> the loop nudges
        reply(calls=[call("c2", "submit_x", '{"verdict": "accept"}')]),    # judged: rejected once
        reply(calls=[call("c3", "submit_x", '{"verdict": "contest"}')]),   # accepted
    ])
    monkeypatch.setattr(runtime, "make_llm", lambda: llm(fake))
    judged = []

    def judge(sub):
        judged.append(sub["verdict"])
        return [] if sub["verdict"] == "contest" else ["verdict must be one of ['contest']"]

    spec = AgentSpec(loop="deduction", subject="test:1", system="SYS", task="Resolve D1.",
                     tools=[Tool("get_case", "The case.", {"type": "object", "properties": {}}, lambda _: {"amount": 1})],
                     submit=Tool("submit_x", "Submit.", SUBMIT["input_schema"], judge))
    with session_scope() as s:
        result = runtime.run(s, spec, get_knowledge())
    assert result.outcome == "submitted" and result.submission == {"verdict": "contest"} and result.revisions == 1
    assert judged == ["accept", "contest"]
    with session_scope() as s:
        row = s.get(AgentRun, result.run_id)
        assert row.malformed_tool_calls == 1 and row.steps == 2  # the repair counts toward max_steps
        assert row.log[0] == {"provider": "malformed_tool_call", "attempt": 1, "tool": "get_case",
                              "error": row.log[0]["error"], "action": "repair"}
        report = run_report.report(s)
        assert report["claude"]["malformed_tool_calls"] == 1
    second, third, fourth = fake.requests[2], fake.requests[3], fake.requests[4]
    assert {"role": "tool", "tool_call_id": "c1", "content": '{"amount": 1}'} in second["messages"]
    assert second["tool_choice"] == "auto"
    assert third["tool_choice"] == {"type": "function", "function": {"name": "submit_x"}}  # forced on the nudge
    assert third["messages"][-1] == {"role": "user", "content": "Call submit_x now."}
    rejected = fourth["messages"][-1]
    assert rejected["tool_call_id"] == "c2" and rejected["content"].startswith("[error] The checks found")


@pytest.mark.parametrize("status,hint", [(404, "ends with /openai/v1/ and the deployment name"),
                                         (401, "check the key / Entra ID")])
def test_status_errors_carry_a_hint(status, hint):
    import httpx
    import openai

    response = httpx.Response(status, request=httpx.Request("POST", "https://x.openai.azure.com/openai/v1/chat/completions"),
                              headers={"apim-request-id": "abc"})
    error = openai.APIStatusError("nope", response=response, body=None)

    class Failing(FakeClient):
        def _create(self, **kwargs):
            raise error

    with pytest.raises(RuntimeError, match=hint):
        llm(Failing([])).create("SYS", [SUBMIT], [{"role": "user", "content": "go"}])


def test_base_url_and_provider_selection(monkeypatch):
    from paytrail.agents.llm import AnthropicLLM, AzureOpenAILLM, azure_openai_base_url, make_llm
    from paytrail.settings import reset_settings_cache

    assert azure_openai_base_url("https://r.openai.azure.com/openai/v1") == "https://r.openai.azure.com/openai/v1/"
    assert azure_openai_base_url("https://r.services.ai.azure.com/openai/v1/").endswith("/openai/v1/")
    for bad in ("https://r.openai.azure.com/", "https://example.com/openai/v1/", "http://r.openai.azure.com/openai/v1/"):
        with pytest.raises(RuntimeError, match="must look like"):
            azure_openai_base_url(bad)
    monkeypatch.setattr(AzureOpenAILLM, "__init__", lambda self: None)
    monkeypatch.setattr(AnthropicLLM, "__init__", lambda self: None)
    for provider, cls in (("azure_openai", AzureOpenAILLM), ("foundry", AnthropicLLM), ("anthropic", AnthropicLLM)):
        monkeypatch.setenv("LLM_PROVIDER", provider)
        reset_settings_cache()
        assert type(make_llm()) is cls
    reset_settings_cache()


def test_reasoning_effort_is_sent_and_dropped_once_if_unknown(caplog):
    import httpx
    import openai

    request = httpx.Request("POST", "https://x.openai.azure.com/openai/v1/chat/completions")
    unknown = openai.BadRequestError("Unrecognized request argument supplied: reasoning_effort",
                                     response=httpx.Response(400, request=request), body=None)

    class NoReasoning(FakeClient):
        def _create(self, **kwargs):
            if "reasoning_effort" in kwargs:
                raise unknown
            return super()._create(**kwargs)

    sent = FakeClient([reply(calls=[call("c1", "submit_x", '{"verdict": "x"}')])])
    model = llm(sent)
    model.create("SYS", [SUBMIT], [{"role": "user", "content": "go"}])
    assert (model.api, sent.requests[0]["reasoning_effort"]) == ("chat", "none")  # tools on chat need "none"

    model = llm(NoReasoning([reply(calls=[call("c1", "submit_x", '{"verdict": "x"}')])]))
    with caplog.at_level("WARNING"):
        r = model.create("SYS", [SUBMIT], [{"role": "user", "content": "go"}])
    assert r.tool_uses and r.events == [{"provider": "reasoning_effort_dropped", "deployment": model.model,
                                         "reasoning_effort": "none"}]
    assert "does not accept reasoning_effort" in caplog.text and model.reasoning_effort is None


def test_tools_with_reasoning_on_chat_explain_the_fix():
    import httpx
    import openai

    request = httpx.Request("POST", "https://x.openai.azure.com/openai/v1/chat/completions")
    error = openai.BadRequestError("Function tools with reasoning_effort are not supported for gpt-6-luna in "
                                   "/v1/chat/completions. To use function tools, use /v1/responses or set "
                                   "reasoning_effort to 'none'.", response=httpx.Response(400, request=request), body=None)

    class Rejecting(FakeClient):
        def _create(self, **kwargs):
            raise error

    with pytest.raises(RuntimeError, match="reasoning_effort: none or api: responses"):
        llm(Rejecting([])).create("SYS", [SUBMIT], [{"role": "user", "content": "go"}])
