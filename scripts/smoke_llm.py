"""Check the agent model connection: Claude (Anthropic API or Azure AI Foundry) or an OpenAI model on Azure.

  python scripts/smoke_llm.py                 # LLM_PROVIDER from .env: one tool call
  python scripts/smoke_llm.py --check         # validate the configuration only (no network)
  LLM_PROVIDER=azure_openai python scripts/smoke_llm.py
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ["LLM_MODE"] = "live"

from paytrail.agents.llm import check_config, make_llm, model_name, request_ids  # noqa: E402
from paytrail.settings import get_settings  # noqa: E402


def describe(s) -> str:
    if s.llm_provider == "azure_openai":
        from paytrail.agents.llm import default_reasoning_effort
        from paytrail.knowledge import get_knowledge

        cfg = (get_knowledge().agents.get("providers") or {}).get("azure_openai") or {}
        api = cfg.get("api") or "chat"
        return (f"provider: azure_openai; base_url: {s.azure_openai_base_url or '-'}; deployment: "
                f"{s.azure_openai_deployment or '-'}; api: {api}; "
                f"reasoning_effort: {default_reasoning_effort(api, cfg.get('reasoning_effort'))}")
    where = s.anthropic_foundry_base_url or s.anthropic_foundry_resource or "-"
    return f"provider: {s.llm_provider}; resource: {where}; model/deployment: {model_name(s)}"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="validate the configuration without calling the model")
    args = parser.parse_args()
    s = get_settings()
    print(describe(s))
    problems = check_config(s)
    for p in problems:
        print("problem:", p)
    if args.check or problems:
        print("config OK" if not problems else "config has problems")
        sys.exit(1 if problems else 0)

    llm = make_llm()
    tool = {"name": "submit_answer", "description": "Submit the answer.",
            "input_schema": {"type": "object", "properties": {"template": {"type": "string"}}, "required": ["template"]}}
    started = time.perf_counter()
    try:
        response = llm.create(
            "You write WhatsApp messages with placeholders only. Never type digits; use {{fact:<key>}}.",
            [tool],
            [{"role": "user", "content": "Ask the driver, in Kannada, to get LR {{fact:lr_no}} stamped. Call submit_answer."}],
        )
    except Exception as error:  # 401/403/404 carry a hint; every failure prints the provider request ids
        print(f"call failed: {error}")
        print(f"request ids: {request_ids(error.__cause__ or error)}")
        sys.exit(1)
    seconds = time.perf_counter() - started
    if getattr(llm, "api", None):
        print(f"api: {llm.api}; reasoning_effort sent: {llm.reasoning_effort or 'not sent (dropped)'}")
    print(f"deployment/model requested: {llm.model}; served: {response.model}; stop: {response.stop_reason}; "
          f"{seconds:.1f}s; tokens {response.input_tokens} in / {response.output_tokens} out "
          f"({response.reasoning_tokens} reasoning)")
    for use in response.tool_uses:
        print("tool call:", use["name"], use["input"])
    if not response.tool_uses:
        print("text:", response.text[:400])


if __name__ == "__main__":
    main()
