"""System prompts: the shared rules + the loop's prompt + knowledge briefs."""

from __future__ import annotations

from pathlib import Path

from paytrail.knowledge import brief

HERE = Path(__file__).parent


def load(name: str) -> str:
    return (HERE / name).read_text(encoding="utf-8")


def system(loop_prompt: str, operator_name: str, briefs: tuple[str, ...] = ("glossary",)) -> str:
    parts = [load("common.md").replace("{operator_name}", operator_name), load(loop_prompt)]
    for name in briefs:
        parts.append(f"<knowledge_brief name='{name}'>\n{brief(name)}\n</knowledge_brief>")
    return "\n\n".join(parts)
