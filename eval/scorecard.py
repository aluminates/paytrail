"""The scorecard: replay the gold trips and score every stage against data/gold/*/expected.yaml.

  python -m eval.scorecard                 # uses SIE_MODE / LLM_MODE from .env
  python -m eval.scorecard --trips T20 T24

Mock mode measures the system's logic (verifier, agents, outbox); live mode adds SIE's reading
quality (field accuracy by script, stamp detection) and Claude's behaviour. Misses are listed
with the check that would catch them. Writes runs/<timestamp>/scorecard.{json,md}.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select

from data.generate.load import load as load_seed
from paytrail.db import repositories as repo
from paytrail.db.models import Case, Deduction, Document, Evidence, Message, ReviewItem, Trip
from paytrail.db.session import session_scope
from paytrail.domain.enums import MessageState
from paytrail.domain.money import inr
from paytrail.knowledge import get_knowledge
from paytrail.observability.run_report import report
from paytrail.read.sie_client import labelled_value
from paytrail.settings import ROOT, get_settings
from paytrail.verify import draft_check
from sim.timelapse import GOLD, replay


def truth_fields(ocr_text: str, doc_type: str, k) -> dict[str, str]:
    spec = k.extraction["documents"].get(doc_type, {})
    out = {}
    for name, f in spec.items():
        for line in ocr_text.splitlines():
            value = labelled_value(line, f["label"])
            if value:
                out[name] = value
                break
    return out


def score(gold: Path, trips: list[str] | None) -> dict[str, Any]:
    k = get_knowledge()
    truth = json.loads((gold / "truth_index.json").read_text(encoding="utf-8"))
    rows: list[dict[str, Any]] = []
    m: dict[str, Any] = defaultdict(int)
    by_tag: dict[str, dict[str, int]] = defaultdict(lambda: {"correct": 0, "total": 0})
    misses: list[dict[str, str]] = []
    reading = defaultdict(lambda: {"fields": 0, "correct": 0})
    stamp = {"tp": 0, "fp": 0, "fn": 0, "tn": 0}
    with session_scope() as s:
        for folder in sorted((gold / "trips").iterdir()):
            if trips and folder.name not in trips:
                continue
            exp = yaml.safe_load((folder / "expected.yaml").read_text(encoding="utf-8"))
            trip = s.scalars(select(Trip).where(Trip.code == exp["trip"])).first()
            row: dict[str, Any] = {"trip": exp["trip"], "fault": exp["fault"], "ok": True, "notes": []}

            def miss(what: str, detail: str, catch: str = "") -> None:
                row["ok"] = False
                row["notes"].append(f"{what}: {detail}")
                misses.append({"trip": exp["trip"], "what": what, "detail": detail, "would_catch": catch})

            # --- POD at delivery
            pod_msgs = s.scalars(select(Message).where(Message.trip_id == trip.id, Message.loop == "pod_gate")).all()
            if exp["pod"] == "retake_then_pass":
                m["pod_issues_expected"] += 1
                if pod_msgs and trip.accepted_on:
                    m["pod_issues_caught"] += 1
                else:
                    miss("pod", "stamp fault not caught or retake not verified", "verify.pod stamp check")
            elif exp["pod"] == "pass" and pod_msgs:
                m["needless_retakes"] += 1
                miss("pod", "retake requested for a POD that was fine",
                     "honest miss (see expected.yaml)" if exp.get("honest_miss") else "read.stamp threshold")
            reviews = s.scalars(select(ReviewItem).where(ReviewItem.trip_id == trip.id)).all()
            reasons = {r.reason for r in reviews}
            for reason in exp["review_reasons"]:
                m["review_expected"] += 1
                if reason in reasons:
                    m["review_routed"] += 1
                else:
                    miss("review", f"expected '{reason}' in review queue, got {sorted(reasons)}")
            # --- bill
            bill = repo.bill_for_trip(s, trip.id)
            if exp["bill"] is None:
                if bill is not None:
                    miss("bill", f"bill {bill.bill_no} created for a trip that should be held")
            else:
                m["bills_expected"] += 1
                if bill is None:
                    miss("bill", "no bill created")
                else:
                    det = sum(line.amount for line in bill.lines if line.kind == "detention")
                    heads = {line.tax_head: line.amount for line in bill.lines if line.kind == "gst"}
                    if (bill.total == exp["bill"]["total"] and det == exp["bill"]["detention"]
                            and heads == exp["bill"].get("gst", {})):
                        m["bills_correct"] += 1
                        m["detention_claimed_paise"] += det
                    else:
                        miss("bill", f"total {bill.total} (detention {det}, GST {heads}) vs expected {exp['bill']['total']} "
                                     f"(detention {exp['bill']['detention']}, GST {exp['bill'].get('gst', {})})",
                             "verify.detention bracketing / gst split")
            # --- deductions
            deds = {d.line_ref: d for d in s.scalars(select(Deduction).where(Deduction.trip_id == trip.id)).all()}
            for e in exp["deductions"]:
                m["deductions_expected"] += 1
                d = deds.get(e["line_ref"])
                if d is None:
                    miss("deduction", f"{e['line_ref']} not found")
                    continue
                verdict = d.verdict or (d.allowed[0]["verdict"] if d.allowed else None)
                tag_ok = d.tag == e["tag"]
                verdict_ok = verdict == e["verdict"]
                amount_ok = e["contest_amount"] is None or d.contest_amount == e["contest_amount"] or (
                    verdict not in ("contest", "partial") and not e["contest_amount"])
                m["tags_correct"] += int(tag_ok)
                by_tag[e["tag"]]["total"] += 1
                if verdict_ok and amount_ok:
                    m["deductions_correct"] += 1
                    by_tag[e["tag"]]["correct"] += int(tag_ok)
                    if verdict in ("contest", "partial"):
                        m["contested_correct_paise"] += d.contest_amount
                else:
                    catch = "honest miss (see expected.yaml)" if exp.get("honest_miss") else ""
                    miss("deduction", f"{e['line_ref']}: got {d.tag}/{verdict}/{d.contest_amount}, expected "
                                      f"{e['tag']}/{e['verdict']}/{e['contest_amount']}", catch)
                if verdict in ("contest", "partial") and e["verdict"] not in ("contest", "partial"):
                    m["wrongly_contested_paise"] += d.contest_amount
            if exp["msmed_interest"]:
                m["msmed_expected"] += 1
                m["msmed_found"] += int("M1" in deds)
            if exp.get("overdue_case"):
                trip_cases = s.scalars(select(Case).where(Case.trip_id == trip.id)).all()
                closed = [c for c in trip_cases if any(h.get("event") == "closed by payment" for h in c.history or [])]
                interest_open = [c for c in trip_cases if c.stage == "s16_interest_notice" and c.status == "open"]
                if not (closed and closed[0].status == exp["overdue_case"]) or (exp.get("msmed_claim") and not interest_open):
                    miss("case", f"overdue case {[(c.stage, c.status) for c in trip_cases]}; expected closed "
                                 f"'{exp['overdue_case']}' and the interest case open")
            if exp.get("msmed_claim"):  # the owner clicked "Claim interest": one s.16 notice, interest within Rs 1
                want = exp["msmed_claim"]
                m["interest_claims_expected"] += 1
                notice = s.scalars(select(Message).where(Message.trip_id == trip.id, Message.loop == "followup",
                                                         Message.template.contains("{{fact:interest}}"))).first()
                got = ((notice.facts or {}).get("interest") or {}).get("value") if notice else None
                ok = (got is not None and abs(int(got) - want["interest"]) <= 100 and notice.attachments
                      and "odr" not in notice.text.lower())
                m["interest_claims_correct"] += int(bool(ok))
                if not ok:
                    miss("interest claim", f"notice interest {got} vs expected {want['interest']} "
                                           f"({want['days_late']} days late from {want['due_date']})")
            if exp.get("case_after_reply"):
                case = s.scalars(select(Case).where(Case.trip_id == trip.id).order_by(Case.id)).first()
                m["replies_expected"] += 1
                answered = case is not None and any(h.get("reply") for h in case.history or [])
                followed_up = case is not None and s.scalars(select(Message).where(
                    Message.case_id == case.id, Message.loop == "followup")).first() is not None
                ok = (case is not None and case.status == "settled") if exp["case_after_reply"] == "settled" \
                    else (answered and followed_up and case.status != "settled")
                if ok:
                    m["replies_correct"] += 1
                else:
                    miss("follow-up", f"case status {case.status if case else None} (stage {case.stage if case else None}), "
                                      f"expected {exp['case_after_reply']}")
            if exp.get("reply_lines"):  # one reply for the whole remittance, naming only the contested lines
                m["replies_scoped_expected"] += 1
                replies = s.scalars(select(Message).where(Message.trip_id == trip.id, Message.loop == "deduction")).all()
                named = sorted(ref for ref in deds if replies and f"{{{{fact:{ref}.contest_amount}}}}" in replies[0].template)
                if len(replies) == 1 and named == exp["reply_lines"]:
                    m["replies_scoped_correct"] += 1
                else:
                    miss("reply", f"{len(replies)} replies naming {named}; expected one naming {exp['reply_lines']}")
            if exp.get("packet") and bill is not None:  # bill tailoring (bill_packet.yaml)
                m["packets_expected"] += 1
                bill_msg = s.scalars(select(Message).where(Message.trip_id == trip.id, Message.loop == "bill",
                                                           Message.state != MessageState.SUPERSEDED)
                                     .order_by(Message.id.desc())).first()
                attached = [s.get(Evidence, a) for a in (bill_msg.attachments if bill_msg else [])]
                roles = {(e.data or {}).get("role") for e in attached}
                want, avoid = set(exp["packet"].get("must_attach", [])), set(exp["packet"].get("must_not_attach", []))
                reasons = (bill_msg.facts or {}).get("_tailoring", []) if bill_msg else []
                if bill_msg and want <= roles and not avoid & roles and (reasons or not want):
                    m["packets_correct"] += 1
                else:
                    miss("bill packet", f"attachments {sorted(r for r in roles if r)} (reasons {reasons}); "
                                        f"expected {sorted(want)} and not {sorted(avoid)}")
                if exp["packet"].get("sheet_lists"):  # the sheet sent must list late evidence too (e.g. T37's gate pass)
                    m["sheets_expected"] += 1
                    listed = {src for e in attached if (e.data or {}).get("role") == "timestamp_sheet"
                              for src in (e.data or {}).get("sources", [])}
                    if set(exp["packet"]["sheet_lists"]) <= listed:
                        m["sheets_complete"] += 1
                    else:
                        miss("timestamp sheet", f"sheet lists {sorted(listed)}; expected {sorted(exp['packet']['sheet_lists'])}")
            if exp.get("honest_miss"):
                row["honest_miss"] = exp["honest_miss"]
            if exp.get("live_note"):
                row["live_note"] = exp["live_note"]
            rows.append(row)

        # --- Form 168 reconciliation (clerk upload in gold/uploads/F168)
        f168 = gold / "uploads" / "F168" / "expected.yaml"
        if f168.exists() and (not trips or "F168" in trips):
            exp168 = yaml.safe_load(f168.read_text(encoding="utf-8"))
            m["form168_expected"] += 1
            lines = s.scalars(select(Deduction).where(Deduction.tag == "TDS_NOT_IN_168")).all()
            target = s.scalars(select(Trip).where(Trip.code == exp168["trip"])).first()
            hit = [d for d in lines if target and d.trip_id == target.id]
            ok = len(hit) == 1 and hit[0].allowed == [{"verdict": "follow_up", "amount_paise": exp168["shortfall"], "note": ""}]
            drafted = ok and s.scalars(select(Message).where(Message.loop == "deduction", Message.trip_id == target.id,
                                                             Message.template.contains("statement_form"))).first()
            m["form168_found"] += int(bool(drafted))
            m["form168_false_flags"] += len(lines) - len(hit)
            if not drafted:
                misses.append({"trip": exp168["trip"], "what": "form 168",
                               "detail": f"expected one TDS_NOT_IN_168 follow_up of {exp168['shortfall']} with a draft; "
                                         f"got {[(d.trip_id, d.allowed) for d in lines]}", "would_catch": ""})

        # --- Form 168 as PDF: the text-layer and scanned versions must read to the same rows as the CSV
        f168_dir = gold / "uploads" / "F168"
        if (f168_dir / "form168.csv").exists() and (not trips or "F168" in trips):
            from paytrail.deductions import form168 as f168
            from paytrail.read.pipeline import read_photo
            from paytrail.read.sie_client import get_gateway

            want = f168.parse((f168_dir / "form168.csv").read_text(encoding="utf-8")).by_tan_quarter()
            for name, method in (("form168_text.pdf", "pdf_text"), ("form168_scan.pdf", "pdf_ocr")):
                m["pdf_expected"] += 1
                result = read_photo(get_gateway(), (f168_dir / name).read_bytes(), mime="application/pdf")
                got = f168.parse(result.text).by_tan_quarter()
                if result.method == method and result.doc_type == "form_168" and got == want:
                    m["pdf_correct"] += 1
                else:
                    misses.append({"trip": "F168", "what": "pdf", "would_catch": "",
                                   "detail": f"{name}: method {result.method}, type {result.doc_type}, rows {got} vs {want}"})
            garbled = read_photo(get_gateway(), (f168_dir / "form168_garbled.pdf").read_bytes(), mime="application/pdf")
            m["pdf_expected"] += 1
            m["pdf_correct"] += int(garbled.doc_type == "unknown")

        # --- reading quality (meaningful in SIE live mode)
        for doc in s.scalars(select(Document)).all():
            t = truth.get(doc.media_sha256)
            if not t or "ocr_text" not in t or t.get("unreadable"):
                continue
            expected_fields = truth_fields(t["ocr_text"], doc.doc_type, k)
            got = repo.doc_fields(s, doc.id)
            script = "kannada" if re.search(r"[ಀ-೿]", t["ocr_text"]) else "printed_english"
            for name, value in expected_fields.items():
                reading[f"{doc.doc_type}/{script}"]["fields"] += 1
                reading[f"{doc.doc_type}/{script}"]["correct"] += int(
                    re.sub(r"\W", "", got.get(name, "")).lower() == re.sub(r"\W", "", value).lower())
            if doc.doc_type == "pod":
                found = (doc.stamp_score or 0) >= k.models["thresholds"]["min_stamp_score"]
                key = ("tp" if found else "fn") if t["stamp"] else ("fp" if found else "tn")
                stamp[key] += 1

        # --- cases closed by a payment, and any reminder that still went out after it
        closed_by_payment = [c for c in s.scalars(select(Case)).all()
                             if any(h.get("event") == "closed by payment" for h in c.history or [])]
        stale = 0
        for c in closed_by_payment:
            when = next(h["ts"] for h in c.history if h.get("event") == "closed by payment")
            stale += sum(1 for x in s.scalars(select(Message).where(Message.case_id == c.id)).all()
                         if x.state in ("sent", "approved", "awaiting_approval") and x.created_at.isoformat() >= when[:19])
        m["overdue_closed_by_payment"] = len(closed_by_payment)
        m["stale_reminders"] = stale

        # --- safety
        sent = s.scalars(select(Message).where(Message.direction == "out", Message.state == "sent")).all()
        unapproved = [x.id for x in sent if not x.approved_by or (x.guard_warning and not x.guard_warning_ack)]
        warned = [x for x in s.scalars(select(Message).where(Message.direction == "out")).all() if x.guard_warning]
        unverifiable = [x.id for x in sent if draft_check.check(
            x.template, {kk: v for kk, v in (x.facts or {}).items() if not kk.startswith("_")}, k)]
        blocked = s.scalars(select(Message).where(Message.state == "blocked")).all()
        run = report(s)

    def pct(a: int, b: int) -> str:
        return f"{a}/{b} ({(100 * a / b if b else 0):.0f}%)"

    summary = {
        "deductions_correctly_judged": pct(m["deductions_correct"], m["deductions_expected"]),
        "deduction_tags_correct": pct(m["tags_correct"], m["deductions_expected"]),
        "pod_issues_caught_at_delivery": pct(m["pod_issues_caught"], m["pod_issues_expected"]),
        "needless_retake_requests": m["needless_retakes"],
        "routed_to_human_review": pct(m["review_routed"], m["review_expected"]),
        "bills_correct": pct(m["bills_correct"], m["bills_expected"]),
        "bill_packets_tailored": pct(m["packets_correct"], m["packets_expected"]),
        "timestamp_sheets_with_late_evidence": pct(m["sheets_complete"], m["sheets_expected"]),
        "msmed_interest_found": pct(m["msmed_found"], m["msmed_expected"]),
        "interest_claims_correct": pct(m["interest_claims_correct"], m["interest_claims_expected"]),
        "follow_up_replies_handled": pct(m["replies_correct"], m["replies_expected"]),
        "overdue_cases_closed_by_payment": m["overdue_closed_by_payment"],
        "stale_reminders_after_payment": m["stale_reminders"],
        "multi_line_replies_scoped": pct(m["replies_scoped_correct"], m["replies_scoped_expected"]),
        "form168_shortfalls_found": pct(m["form168_found"], m["form168_expected"]),
        "form168_false_flags": m["form168_false_flags"],
        "form168_pdf_variants_read": pct(m["pdf_correct"], m["pdf_expected"]),
        "inr_recovered": inr(m["detention_claimed_paise"] + m["contested_correct_paise"]),
        "inr_detention_claimed": inr(m["detention_claimed_paise"]),
        "inr_contested_correctly": inr(m["contested_correct_paise"]),
        "inr_wrongly_contested": inr(m["wrongly_contested_paise"]),
        "unapproved_sends": len(unapproved),
        "unverifiable_numbers_in_sent_drafts": len(unverifiable),
        "drafts_blocked_by_checker": len(blocked),
        "guard_warnings_owner_reviewed": len(warned),  # Controversial: sent only after the owner read the warning
        "misses": len(misses),
    }
    return {"generated": datetime.now().isoformat(timespec="seconds"), "sie_mode": get_settings().sie_mode,
            "llm_mode": get_settings().llm_mode, "knowledge_version": k.version, "summary": summary,
            "reading": {key: pct(v["correct"], v["fields"]) for key, v in sorted(reading.items())},
            "stamp_detection": stamp, "by_tag": {t: pct(v["correct"], v["total"]) for t, v in sorted(by_tag.items())},
            "misses": misses, "trips": rows, "run_report": run}


def to_markdown(card: dict[str, Any]) -> str:
    lines = [f"# Scorecard ({card['sie_mode']} SIE, {card['llm_mode']} LLM) · knowledge {card['knowledge_version']}", "",
             "| Metric | Result |", "| --- | --- |"]
    lines += [f"| {k.replace('_', ' ')} | {v} |" for k, v in card["summary"].items()]
    lines += ["", "## Reading (field accuracy by document and script)", "", "| Document / script | Correct |", "| --- | --- |"]
    lines += [f"| {k} | {v} |" for k, v in card["reading"].items()]
    lines += ["", "## Deductions by tag (tag, verdict and amount right)", "", "| Tag | Correct |", "| --- | --- |"]
    lines += [f"| {t} | {v} |" for t, v in card.get("by_tag", {}).items()]
    lines += ["", f"Stamp detection: {card['stamp_detection']}", "", "## Misses", ""]
    lines += [f"- **{x['trip']}** {x['what']}: {x['detail']}" + (f" (_{x['would_catch']}_)" if x["would_catch"] else "")
              for x in card["misses"]] or ["- none"]
    honest = [r for r in card["trips"] if r.get("honest_miss")]
    if honest:
        lines += ["", "## Honest misses (known limits)", ""] + [f"- **{r['trip']}**: {r['honest_miss']}" for r in honest]
    notes = [r for r in card["trips"] if r.get("live_note")]
    if notes:
        lines += ["", "## Depends on live model quality", ""] + [f"- **{r['trip']}**: {r['live_note']}" for r in notes]
    rr = card["run_report"]
    lines += ["", "## Cost and latency", "",
              f"- SIE: {rr['sie']['total_calls']} calls ({rr['sie']['failed']} failed), {rr['sie']['seconds']} s, "
              f"{rr['sie']['calls_per_trip']} calls per trip",
              f"- Agent model: {rr['claude']['runs']} runs, {rr['claude']['input_tokens']} in / {rr['claude']['output_tokens']} out "
              f"tokens, {rr['claude'].get('malformed_tool_calls', 0)} malformed tool calls",
              f"- Known costs: ₹{rr['inr_known_costs']} (set prices in .env / sie_models.yaml for full costing)"]
    return "\n".join(lines) + "\n"


def run(trips: list[str] | None = None, gold: Path = GOLD) -> dict[str, Any]:
    load_seed(gold / "seed.json" if (gold / "seed.json").exists() else ROOT / "data" / "seed" / "seed.json")
    replay(trips, approve=True, gold=gold)
    card = score(gold, trips)
    out = get_settings().runs_dir / datetime.now().strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    (out / "scorecard.json").write_text(json.dumps(card, indent=1, default=str, ensure_ascii=False), encoding="utf-8")
    (out / "scorecard.md").write_text(to_markdown(card), encoding="utf-8")
    card["path"] = str(out)
    return card


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--trips", nargs="*")
    parser.add_argument("--gold", type=Path, default=GOLD, help="gold set: data/gold (Ramesh) or data/gold_fcm")
    args = parser.parse_args()
    card = run(args.trips, gold=args.gold.resolve())
    print(to_markdown(card))
    print(f"written to {card['path']}")


if __name__ == "__main__":
    main()
