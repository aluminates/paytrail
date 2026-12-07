"""The azure_openai provider on the Responses API with a fake client (no network): a tool loop through the
real runtime to a judged submit, reasoning items carried between turns, the forced tool on the nudge,
an error tool output, and an incomplete (max_output_tokens) response."""

from __future__ import annotations

import json
from types import SimpleNamespace as NS

import pytest

SUBMIT = {"name": "submit_x", "description": "Submit.",
          "input_schema": {"type": "object", "properties": {"verdict": {"type": "string"}}, "required": ["verdict"]}}


def reasoning(n: int) -> dict:
    return {"type": "reasoning", "id": f"rs_{n}", "summary": [], "encrypted_content": f"enc-{n}"}


def fcall(call_id: str, name: str, arguments: str) -> dict:
    return {"type": "function_call", "id": f"fc_{call_id}", "call_id": call_id, "name": name, "arguments": arguments,
            "status": "completed"}


def text(t: str) -> dict:
    return {"type": "message", "id": "msg_1", "role": "assistant", "content": [{"type": "output_text", "text": t}]}


def reply(*items, status: str = "completed", reason: str | None = None) -> NS:
    return NS(output=list(items), status=status, incomplete_details=NS(reason=reason) if reason else None,
              usage=NS(input_tokens=200, output_tokens=50, output_tokens_details=NS(reasoning_tokens=30)),
              model="gpt-6-luna-2026-09-22")


class FakeResponses:
    def __init__(self, replies):
        self.replies = list(replies)
        self.requests: list[dict] = []
        self.responses = NS(create=self._create)

    def _create(self, **kwargs):
        self.requests.append(json.loads(json.dumps(kwargs)))
        return self.replies.pop(0)


@pytest.fixture()
def responses_api(monkeypatch, request):
    from paytrail.knowledge import get_knowledge

    if "env" in request.fixturenames:
        request.getfixturevalue("env")

    cfg = get_knowledge().agents["providers"]["azure_openai"]
    monkeypatch.setitem(cfg, "api", "responses")
    monkeypatch.setitem(cfg, "reasoning_effort", "low")


def llm(client):
    from paytrail.agents.llm import AzureOpenAILLM

    return AzureOpenAILLM(client=client)


def test_request_shape_usage_and_stop_reasons(responses_api):
    fake = FakeResponses([reply(reasoning(1), text("ok"), fcall("c1", "submit_x", '{"verdict": "contest"}')),
                          reply(text("blocked"), status="incomplete", reason="content_filter")])
    model = llm(fake)
    r = model.create("SYS", [SUBMIT], [{"role": "user", "content": "go"}])
    req = fake.requests[0]
    assert req["instructions"] == "SYS" and req["store"] is False and "previous_response_id" not in req
    assert req["input"] == [{"type": "message", "role": "user", "content": "go"}]
    assert req["tools"] == [{"type": "function", "name": "submit_x", "description": "Submit.",
                             "parameters": SUBMIT["input_schema"], "strict": False}]
    assert req["reasoning"] == {"effort": "low"} and req["include"] == ["reasoning.encrypted_content"]
    assert req["tool_choice"] == "auto" and req["max_output_tokens"] == model.max_tokens
    assert r.content == [{"type": "text", "text": "ok"},
                         {"type": "tool_use", "id": "c1", "name": "submit_x", "input": {"verdict": "contest"}}]
    assert (r.stop_reason, r.input_tokens, r.output_tokens, r.reasoning_tokens) == ("tool_use", 200, 50, 30)
    assert model.create("SYS", [SUBMIT], [{"role": "user", "content": "go"}]).stop_reason == "refusal"


def test_incomplete_at_max_output_tokens_retries_once_then_stops(responses_api):
    cut = reply(reasoning(1), status="incomplete", reason="max_output_tokens")
    fake = FakeResponses([cut, cut])
    model = llm(fake)
    r = model.create("SYS", [SUBMIT], [{"role": "user", "content": "go"}])
    assert [q["max_output_tokens"] for q in fake.requests] == [16000, 32000]
    assert r.stop_reason == "max_tokens" and r.events == [{"provider": "length_retry", "max_output_tokens": [16000, 32000]}]


def test_malformed_arguments_are_repaired_with_reasoning_kept(responses_api):
    fake = FakeResponses([reply(reasoning(1), fcall("c1", "submit_x", '{"verdict": ')),
                          reply(reasoning(2), fcall("c2", "submit_x", '{"verdict": "x"}'))])
    r = llm(fake).create("SYS", [SUBMIT], [{"role": "user", "content": "go"}])
    retry = fake.requests[1]["input"]
    assert retry[1:3] == [reasoning(1), {"type": "function_call", "call_id": "c1", "name": "submit_x",
                                         "arguments": '{"verdict": '}]
    assert retry[3]["type"] == "function_call_output" and retry[3]["output"].startswith("[error] arguments were not valid JSON")
    assert r.tool_uses[0]["input"] == {"verdict": "x"} and r.malformed_tool_calls == 1 and r.repairs == 1


def test_tool_loop_carries_reasoning_forces_the_tool_and_ends_in_a_judged_submit(env, monkeypatch, responses_api):
    from paytrail.agents import runtime
    from paytrail.agents.runtime import AgentSpec, Tool
    from paytrail.db.session import init_db, session_scope
    from paytrail.knowledge import get_knowledge
    from paytrail.settings import reset_settings_cache

    monkeypatch.setenv("LLM_MODE", "live")
    reset_settings_cache()
    init_db(drop=True)
    fake = FakeResponses([
        reply(reasoning(1), fcall("c1", "get_case", "{}")),                       # step 1: a read-only tool
        reply(reasoning(2), text("I think we should contest.")),                  # no tool call -> the loop nudges
        reply(reasoning(3), fcall("c2", "submit_x", '{"verdict": "accept"}')),    # judged: rejected once
        reply(reasoning(4), fcall("c3", "submit_x", '{"verdict": "contest"}')),   # accepted
    ])
    monkeypatch.setattr(runtime, "make_llm", lambda: llm(fake))

    def judge(sub):
        return [] if sub["verdict"] == "contest" else ["verdict must be one of ['contest']"]

    spec = AgentSpec(loop="deduction", subject="test:1", system="SYS", task="Resolve D1.",
                     tools=[Tool("get_case", "The case.", {"type": "object", "properties": {}}, lambda _: {"amount": 1})],
                     submit=Tool("submit_x", "Submit.", SUBMIT["input_schema"], judge))
    with session_scope() as s:
        result = runtime.run(s, spec, get_knowledge())
    assert result.outcome == "submitted" and result.submission == {"verdict": "contest"} and result.revisions == 1

    second, third, fourth = (fake.requests[i]["input"] for i in (1, 2, 3))
    # reasoning items come back unchanged, right before the call they preceded, then the tool output
    assert second[1:] == [reasoning(1), {"type": "function_call", "call_id": "c1", "name": "get_case", "arguments": "{}"},
                          {"type": "function_call_output", "call_id": "c1", "output": '{"amount": 1}'}]
    assert third[4:] == [reasoning(2), {"type": "message", "role": "assistant", "content": "I think we should contest."},
                         {"type": "message", "role": "user", "content": "Call submit_x now."}]
    assert fake.requests[2]["tool_choice"] == {"type": "function", "name": "submit_x"}  # forced on the nudge
    assert fake.requests[1]["tool_choice"] == "auto"
    error = fourth[-1]
    assert error["type"] == "function_call_output" and error["call_id"] == "c2"
    assert error["output"].startswith("[error] The checks found")
    assert reasoning(3) in fourth and fourth.index(reasoning(3)) < fourth.index(
        {"type": "function_call", "call_id": "c2", "name": "submit_x", "arguments": '{"verdict": "accept"}'})


def test_history_without_stored_turns_is_rebuilt_from_our_blocks():
    from paytrail.agents.llm import to_responses_input

    history = [{"role": "user", "content": "Task"},
               {"role": "assistant", "content": [{"type": "tool_use", "id": "c1", "name": "get_x", "input": {"a": 1}}]},
               {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1", "content": "bad", "is_error": True}]}]
    assert to_responses_input(history) == [
        {"type": "message", "role": "user", "content": "Task"},
        {"type": "function_call", "call_id": "c1", "name": "get_x", "arguments": '{"a": 1}'},
        {"type": "function_call_output", "call_id": "c1", "output": "[error] bad"}]
