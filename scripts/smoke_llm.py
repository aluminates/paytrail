"""Check the Claude connection (Anthropic API or Azure AI Foundry), the model or deployment, and tool use.

  python scripts/smoke_llm.py                       # LLM_PROVIDER from .env
  LLM_PROVIDER=foundry python scripts/smoke_llm.py
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ["LLM_MODE"] = "live"

from podpay.agents.llm import AnthropicLLM  # noqa: E402
from podpay.settings import get_settings  # noqa: E402


def main() -> None:
    s = get_settings()
    llm = AnthropicLLM()
    print(f"provider: {llm.provider}; resource: {s.anthropic_foundry_base_url or s.anthropic_foundry_resource or '-'}; "
          f"model/deployment: {llm.model}")
    tool = {"name": "submit_answer", "description": "Submit the answer.",
            "input_schema": {"type": "object", "properties": {"template": {"type": "string"}}, "required": ["template"]}}
    started = time.perf_counter()
    response = llm.create(
        "You write WhatsApp messages with placeholders only. Never type digits; use {{fact:<key>}}.",
        [tool],
        [{"role": "user", "content": "Ask the driver, in Kannada, to get LR {{fact:lr_no}} stamped. Call submit_answer."}],
    )
    seconds = time.perf_counter() - started
    print(f"model requested: {llm.model}; served: {response.model}; stop: {response.stop_reason}; {seconds:.1f}s; "
          f"tokens {response.input_tokens} in / {response.output_tokens} out")
    for use in response.tool_uses:
        print("tool call:", use["name"], use["input"])
    if not response.tool_uses:
        print("text:", response.text[:400])


if __name__ == "__main__":
    main()
