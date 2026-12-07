"""Form 168 (the annual tax statement, formerly 26AS): what each deductor reported as TDS on the
operator's PAN. Reconciled per payer and quarter against the TDS-family lines on our remittances.
A shortfall after the quarter's Form 140 due date becomes a TDS_NOT_IN_168 line.

Layout (CSV, '|' or tab separated; a title line and other text before the header are ignored):
  Deductor TAN | Deductor Name | Section | Payment Date | Amount Paid | Tax Deducted | Quarter
  BLRD07310Q   | Dharwad Cement Traders | 393 | 2026-11-05 | 38,000.00 | 380.00 | Q3
Columns are found by header words, in any order; Quarter is optional (derived from the payment
date). Any other layout comes back with problems and goes to the review queue.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from paytrail.db.models import ComplianceDoc, Deduction, Remittance, Shipper
from paytrail.domain.dates import parse_date
from paytrail.domain.money import rupees
from paytrail.knowledge import Knowledge
from paytrail.verify import tds as tds_rules

# header words per column; first match wins, so "tax deducted" is tried before "deductor"
COLUMNS = (("tds", ("tax deducted", "tds amount", "tds")), ("tan", ("tan",)), ("name", ("name", "deductor")),
           ("section", ("section",)), ("date", ("date",)), ("paid", ("amount paid", "paid", "credited")),
           ("quarter", ("quarter", "qtr")))
REQUIRED = {"tan", "date", "tds"}
EXCLUDED_TAGS = {"TDS_NOT_IN_168"}  # our own reconciliation lines are not TDS the payer deducted


@dataclass
class Form168:
    rows: list[dict[str, Any]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    def by_tan_quarter(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for row in self.rows:
            key = quarter_key(row["tan"], row["tax_year"], row["quarter"])
            out[key] = out.get(key, 0) + row["tds"]
        return out


def quarter_key(tan: str, year: str, quarter: str) -> str:
    return f"{tan}|{year} {quarter}"


def _cells(line: str) -> list[str]:
    if "|" in line:
        parts = line.strip().strip("|").split("|")
    elif "\t" in line:
        parts = line.split("\t")
    else:
        parts = next(csv.reader([line]))
    return [c.strip() for c in parts]


def _role(header: str) -> str | None:
    h = header.lower()
    for role, words in COLUMNS:
        if any(w in h for w in words):
            return role
    return None


def parse(text: str) -> Form168:
    out = Form168()
    roles: list[str | None] | None = None
    for raw in text.splitlines():
        if not raw.strip():
            continue
        cells = _cells(raw)
        if roles is None:
            candidate = [_role(c) for c in cells]
            if REQUIRED <= set(candidate):
                roles = candidate
            continue
        if len(cells) != len(roles):
            continue
        row = {role: cell for role, cell in zip(roles, cells, strict=True) if role}
        paid_on = parse_date(row.get("date"))
        if paid_on is None or not re.fullmatch(r"[A-Z]{4}\d{5}[A-Z]", row.get("tan", "").upper()):
            out.problems.append(f"row not read: {raw.strip()[:80]}")
            continue
        try:
            tds = rupees(row["tds"])
            paid = rupees(row["paid"]) if row.get("paid") else 0
        except (ValueError, ArithmeticError):
            out.problems.append(f"amount not read: {raw.strip()[:80]}")
            continue
        year, quarter = tds_rules.quarter_of(paid_on)
        out.rows.append({"tan": row["tan"].upper(), "name": row.get("name", ""), "section": row.get("section", ""),
                         "payment_date": paid_on.isoformat(), "paid": paid, "tds": tds, "tax_year": year,
                         "quarter": quarter})
    if roles is None:
        out.problems.append("Form 168 layout not recognised: no header with TAN, date and tax deducted")
    elif not out.rows:
        out.problems.append("no TDS rows read")
    return out


def store(session: Session, operator_id: int, parsed: Form168, evidence_id: int | None, received: date) -> ComplianceDoc:
    years = sorted({row["tax_year"] for row in parsed.rows})
    doc = ComplianceDoc(operator_id=operator_id, kind="form_168", tax_year=years[-1] if years else None,
                        signed_date=received, evidence_id=evidence_id,
                        data={"rows": parsed.rows, "by_tan_quarter": parsed.by_tan_quarter()})
    session.add(doc)
    session.flush()
    return doc


@dataclass
class Result:
    shipper: Shipper
    tax_year: str
    quarter: str
    ours: int
    reported: int
    due: date
    status: str  # ok | shortfall | not_due
    remittance: Remittance | None = None

    @property
    def difference(self) -> int:
        return self.ours - self.reported

    def as_dict(self) -> dict[str, Any]:
        return {"payer": self.shipper.name, "shipper_code": self.shipper.code, "tan": self.shipper.tan,
                "quarter": f"{self.tax_year} {self.quarter}", "our_tds": self.ours, "form168_tds": self.reported,
                "difference": self.difference, "statement_due": self.due.isoformat(), "status": self.status}


def _our_lines(session: Session, shipper_id: int, k: Knowledge) -> list[tuple[Deduction, Remittance]]:
    rows = session.execute(select(Deduction, Remittance).join(Remittance, Deduction.remittance_id == Remittance.id)
                           .where(Remittance.shipper_id == shipper_id)).all()
    return [(d, r) for d, r in rows
            if d.tag and d.tag not in EXCLUDED_TAGS and k.tag(d.tag).get("family") == "tds"]


def reconcile(session: Session, doc: ComplianceDoc, k: Knowledge, as_of: date) -> list[Result]:
    reported = (doc.data or {}).get("by_tan_quarter", {})
    rows = (doc.data or {}).get("rows", [])
    results = []
    for shipper in session.scalars(select(Shipper).where(Shipper.operator_id == doc.operator_id)).all():
        if not shipper.tan:
            continue
        quarters: dict[tuple[str, str], list[tuple[Deduction, Remittance]]] = {}
        for d, r in _our_lines(session, shipper.id, k):
            quarters.setdefault(tds_rules.quarter_of(r.payment_date), []).append((d, r))
        for (year, quarter), lines in sorted(quarters.items()):
            ours = sum(d.amount for d, _ in lines)
            shown = int(reported.get(quarter_key(shipper.tan, year, quarter), 0))
            due = tds_rules.statement_due_date(year, quarter, k)
            if as_of <= due:
                status = "not_due"
            elif ours - shown > tds_rules.tolerance(k):
                status = "shortfall"
            else:
                status = "ok"
            result = Result(shipper, year, quarter, ours, shown, due, status)
            if status == "shortfall":
                result.remittance = _missing_remittance(lines, rows, shipper.tan, k)
            results.append(result)
    return results


def _missing_remittance(lines: list[tuple[Deduction, Remittance]], rows: list[dict], tan: str,
                        k: Knowledge) -> Remittance:
    """The remittance whose TDS has no Form 168 row (same date, amount within tolerance; each row matches
    one remittance). When two remittances share a date and amount, either may be named: the amount is right."""
    tol = tds_rules.tolerance(k)
    unused = [(row["payment_date"], row["tds"]) for row in rows if row["tan"] == tan]
    unmatched = []
    for d, r in sorted(lines, key=lambda x: (x[1].payment_date, x[1].id)):
        hit = next((row for row in unused if row[0] == r.payment_date.isoformat() and abs(row[1] - d.amount) <= tol), None)
        if hit:
            unused.remove(hit)
        else:
            unmatched.append(r)
    return unmatched[0] if unmatched else max((r for _, r in lines), key=lambda r: r.payment_date)


def shortfall_line(session: Session, result: Result) -> Deduction | None:
    """A TDS_NOT_IN_168 line on the remittance whose TDS is missing (None if already raised)."""
    rem = result.remittance
    label = f"{result.tax_year} {result.quarter}"
    if any(d.tag == "TDS_NOT_IN_168" and label in d.reason_text for d in rem.deductions):
        return None
    first = next((d for d in rem.deductions if d.trip_id), None)
    line = Deduction(remittance_id=rem.id, bill_id=first.bill_id if first else None, trip_id=first.trip_id if first else None,
                     line_ref="F168", amount=result.ours,
                     reason_text=f"TDS deducted in {label} not reflected in Form 168")
    session.add(line)
    session.flush()
    return line


def reported_tds(session: Session, operator_id: int, tan: str | None, payment_date: date) -> int | None:
    """TDS the latest Form 168 shows for this payer and quarter; None before any Form 168 is uploaded."""
    if not tan:
        return None
    year, quarter = tds_rules.quarter_of(payment_date)
    doc = session.scalars(select(ComplianceDoc).where(
        ComplianceDoc.operator_id == operator_id, ComplianceDoc.kind == "form_168", ComplianceDoc.tax_year == year)
        .order_by(ComplianceDoc.id.desc())).first()
    if doc is None:
        return None
    return int((doc.data or {}).get("by_tan_quarter", {}).get(quarter_key(tan, year, quarter), 0))
