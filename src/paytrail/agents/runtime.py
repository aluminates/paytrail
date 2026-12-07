"""The shared agent loop: Claude calls read-only tools until it submits; the submission is judged
by the verifier and the draft checker; problems go back once; anything else ends in the human
review queue. No tool sends anything: the submit tool only hands a draft to the outbox."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from paytrail.agents.llm import LLMResponse, MockLLM, live, make_llm
from paytrail.db.models import AgentRun
from paytrail.knowledge import Knowledge
from paytrail.read.pii import PiiMap, mask_obj


@dataclass
class Tool:
    name: str
    description: str
    input_schema: dict[str, Any]
    fn: Callable[[dict[str, Any]], Any]

    def spec(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "input_schema": self.input_schema}


@dataclass
class AgentSpec:
    loop: str
    subject: str
    system: str
    task: str
    tools: list[Tool]
    submit: Tool  # fn = judge: returns a list of problems ([] = accepted)
    mock_plan: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    mock_policy: Callable[[dict[str, Any]], dict[str, Any]] | None = None


@dataclass
class AgentResult:
    submission: dict[str, Any] | None
    outcome: str  # submitted | review | error
    stopped: str | None
    run_id: int
    steps: int
    revisions: int


def _llm_for(spec: AgentSpec):
    if live():
        return make_llm()  # LLM_PROVIDER: anthropic | foundry | azure_openai
    return MockLLM(plan=list(spec.mock_plan), submit_tool=spec.submit.name, policy=spec.mock_policy or (lambda r: {}))


def run(session: Session, spec: AgentSpec, k: Knowledge, pii: PiiMap | None = None) -> AgentResult:
    cfg = k.agents
    llm = _llm_for(spec)
    pii = pii or PiiMap()
    tools = {t.name: t for t in spec.tools}
    specs = [t.spec() for t in spec.tools] + [spec.submit.spec()]
    messages: list[dict[str, Any]] = [{"role": "user", "content": spec.task}]
    log: list[dict[str, Any]] = []
    steps = revisions = tokens_in = tokens_out = malformed = 0
    nudged = False
    started = time.perf_counter()
    submission: dict[str, Any] | None = None
    stopped: str | None = None
    model = ""

    for _ in range(int(cfg["max_steps"]) + int(cfg["max_revisions"]) + 3):
        try:
            response: LLMResponse = llm.create(spec.system, specs, messages)
        except Exception as error:  # API failure -> review, never a guess
            stopped = f"LLM call failed: {type(error).__name__}: {error}"
            break
        model = response.model or model
        tokens_in += response.input_tokens
        tokens_out += response.output_tokens
        log.extend(response.events)  # provider notes: malformed-call repairs, length retries, dropped temperature
        malformed += response.malformed_tool_calls
        steps += response.repairs
        if response.stop_reason in ("refusal", "max_tokens"):
            stopped = f"stopped: {response.stop_reason}"
            break
        messages.append({"role": "assistant", "content": response.content})
        uses = response.tool_uses
        if not uses:
            if nudged:
                stopped = f"ended without calling {spec.submit.name}"
                break
            nudged = True
            log.append({"said": response.text[:500]})
            messages.append({"role": "user", "content": f"Call {spec.submit.name} now."})
            continue
        results = []
        accepted = None
        for use in uses:
            block: dict[str, Any] = {"type": "tool_result", "tool_use_id": use["id"]}
            if use["name"] == spec.submit.name:
                problems = spec.submit.fn(dict(use["input"]))
                log.append({"tool": use["name"], "input": use["input"], "problems": problems})
                if problems:
                    if revisions < int(cfg["max_revisions"]):
                        revisions += 1
                        block.update(content="The checks found these problems. Fix them and submit again:\n"
                                     + "\n".join(f"- {p}" for p in problems), is_error=True)
                    else:
                        stopped = "submission still failed the checks after revision: " + "; ".join(problems)
                        block.update(content="Rejected.", is_error=True)
                else:
                    accepted = dict(use["input"])
                    block.update(content="Accepted. The draft goes to the owner for approval.")
            elif use["name"] in tools:
                steps += 1
                try:
                    output = mask_obj(tools[use["name"]].fn(dict(use["input"])), pii)
                    block.update(content=json.dumps(output, default=str))
                except Exception as error:
                    block.update(content=f"Tool error: {error}", is_error=True)
                log.append({"tool": use["name"], "input": use["input"]})
            else:
                block.update(content=f"Unknown tool {use['name']}", is_error=True)
            block["_name"] = use["name"]
            results.append(block)
        messages.append({"role": "user", "content": [{k2: v for k2, v in b.items() if k2 != "_name"} for b in results]}
                        if live() else {"role": "user", "content": results})
        if accepted is not None:
            submission = accepted
            break
        if stopped:
            break
        if steps > int(cfg["max_steps"]):
            stopped = f"step limit ({cfg['max_steps']}) reached"
            break

    outcome = "submitted" if submission is not None else ("error" if stopped and stopped.startswith("LLM") else "review")
    row = AgentRun(loop=spec.loop, subject=spec.subject, model=model or cfg["model"],
                   prompt_version=k.version, knowledge_version=k.version, steps=steps, revisions=revisions,
                   input_tokens=tokens_in, output_tokens=tokens_out, seconds=round(time.perf_counter() - started, 3),
                   outcome=outcome, stopped=stopped, malformed_tool_calls=malformed,
                   log=json.loads(json.dumps(log, default=str)))
    session.add(row)
    session.flush()
    return AgentResult(submission, outcome, stopped, row.id, steps, revisions)
