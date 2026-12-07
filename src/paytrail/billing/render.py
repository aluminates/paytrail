"""Bill and evidence-packet rendering: HTML always; PDF when WeasyPrint is installed (extra 'pdf')."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from paytrail.domain.money import inr

TEMPLATES = Path(__file__).parent / "templates"
_env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html"]))
_env.filters["inr"] = inr


def bill_html(context: dict[str, Any]) -> str:
    from paytrail.knowledge import get_knowledge

    context = {"sac": get_knowledge().value("gst.place_of_supply.transport", "sac"), **context}
    return _env.get_template("bill.html").render(**context)


def packet_html(context: dict[str, Any]) -> str:
    return _env.get_template("packet.html").render(**context)


def to_pdf(html: str, out: Path) -> Path | None:
    try:
        from weasyprint import HTML  # type: ignore
    except Exception:
        return None
    HTML(string=html).write_pdf(out)
    return out


def interest_statement_html(context: dict[str, Any]) -> str:
    return _env.get_template("interest_statement.html").render(**context)


def timestamp_sheet_html(context: dict[str, Any]) -> str:
    return _env.get_template("timestamp_sheet.html").render(**context)
