"""TDS on freight under the Income-tax Act 2025 (in force 1 Apr 2026), with the 1961 Act for
earlier payments. Rates, thresholds and tolerance come from knowledge/rules/tds.yaml."""

from __future__ import annotations

from datetime import date

from paytrail.domain.money import Paise, pct
from paytrail.knowledge import Knowledge
from paytrail.verify.formats import pan_rate_class


def tax_year(d: date) -> str:
    start = d.year if d.month >= 4 else d.year - 1
    return f"{start}-{str(start + 1)[2:]}"


QUARTERS = {4: "Q1", 5: "Q1", 6: "Q1", 7: "Q2", 8: "Q2", 9: "Q2", 10: "Q3", 11: "Q3", 12: "Q3", 1: "Q4", 2: "Q4", 3: "Q4"}


def quarter_of(d: date) -> tuple[str, str]:
    """('2026-27', 'Q3') for a payment on 3 Dec 2026."""
    return tax_year(d), QUARTERS[d.month]


def statement_due_date(year: str, quarter: str, k: Knowledge) -> date:
    """Due date of the quarterly TDS statement (Form 140) for a tax year's quarter (knowledge/rules/tds.yaml)."""
    dues = k.value("tds.forms", "statement", "due_dates")
    key = next(name for name in dues if name.startswith(quarter + "_"))
    month, day = (int(x) for x in str(dues[key]).split("-"))
    start = int(year[:4])
    return date(start + 1 if month <= 3 or quarter == "Q4" else start, month, day)


def regime(d: date, k: Knowledge) -> str:
    switch = k.rules["tds.contractor.rate"]["effective_from"]
    return "ita2025" if d >= switch else "ita1961"


def section_for(d: date, k: Knowledge) -> str:
    rule = k.rule("tds.contractor.rate")
    return rule["section"] if regime(d, k) == "ita2025" else rule["old_section"]


def expected_rate(pan: str | None, k: Knowledge) -> float:
    if not pan:
        return float(k.value("tds.no_pan_rate", "rate"))
    return float(k.value("tds.contractor.rate", "rate", pan_rate_class(pan, k)))


def tolerance(k: Knowledge) -> Paise:
    return int(k.value("tds.rounding", "tolerance_inr")) * 100


def threshold_crossed(single_payments: list[Paise], k: Knowledge) -> bool:
    """TDS applies if any single sum > 30,000 OR the tax-year aggregate > 1,00,000."""
    rule = k.rule("tds.contractor.threshold")
    single = int(rule["single_payment_limit"]) * 100
    aggregate = int(rule["aggregate_limit_tax_year"]) * 100
    return any(p > single for p in single_payments) or sum(single_payments) > aggregate


def declaration_valid(declaration: dict | None, payment_date: date, first_payment_date: date | None,
                      operator_pan: str, peak_vehicles: int, k: Knowledge) -> tuple[bool, list[str]]:
    """s.393(4) Table Sl.8: business of goods carriages, <=10 carriages at ANY time in the tax
    year, declaration with PAN, renewed per tax year and on file before the first payment."""
    problems: list[str] = []
    if not declaration:
        return False, ["no s.393(4) declaration on file for this payer"]
    year = tax_year(payment_date)
    if declaration.get("tax_year") != year:
        problems.append(f"declaration is for {declaration.get('tax_year')}, payment is in {year}")
    on_file = declaration.get("sent_date") or declaration.get("signed_date")
    first = first_payment_date or payment_date
    if on_file is None or on_file > first:
        problems.append(f"declaration on file {on_file} is after the first payment of the year ({first})")
    if declaration.get("pan") != operator_pan:
        problems.append("PAN on the declaration differs from the operator's PAN")
    limit = int(k.value("tds.exemption.transporter", "max_goods_carriages"))
    if peak_vehicles > limit:
        problems.append(f"operator owned {peak_vehicles} goods carriages at peak (limit {limit})")
    return not problems, problems


def expected_tds(base: Paise, pan: str | None, k: Knowledge) -> Paise:
    return pct(base, expected_rate(pan, k))
