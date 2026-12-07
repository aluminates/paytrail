"""The 30-trip gold set as a regression suite: verdicts and amounts must not drift."""


def test_gold_scorecard(env):
    from data.generate.load import load
    from eval.scorecard import score
    from sim.timelapse import replay

    load(env["seed"])
    replay(None, approve=True, gold=env["gold"])
    card = score(env["gold"], None)
    s = card["summary"]
    assert s["bills_correct"].startswith("35/35")
    assert s["bill_packets_tailored"].startswith("3/3")  # T01 plain; T36 declaration; T37 timestamp sheet
    assert s["pod_issues_caught_at_delivery"].startswith("3/3")
    assert s["routed_to_human_review"].startswith("7/7")
    assert s["deductions_correctly_judged"].startswith("25/25")  # T25: Kannada remark translated first
    assert s["multi_line_replies_scoped"].startswith("1/1")  # T35: one reply, contested lines only
    assert all(v.endswith("(100%)") for v in card["by_tag"].values()), card["by_tag"]  # every tag fully right
    assert s["follow_up_replies_handled"].startswith("4/4")
    assert s["form168_shortfalls_found"].startswith("1/1") and s["form168_false_flags"] == 0
    assert s["form168_pdf_variants_read"].startswith("3/3")
    assert s["timestamp_sheets_with_late_evidence"].startswith("1/1")  # T37: gate pass after the bill draft
    assert s["interest_claims_correct"].startswith("1/1")  # T07: owner-triggered s.16 notice
    assert s["overdue_cases_closed_by_payment"] == 1 and s["stale_reminders_after_payment"] == 0  # T07
    assert s["unapproved_sends"] == 0
    assert s["unverifiable_numbers_in_sent_drafts"] == 0
    assert s["inr_wrongly_contested"] == "₹0"
    assert s["needless_retake_requests"] == 1
    assert [(m["trip"], m["what"]) for m in card["misses"]] == [("T38", "pod")]  # the faint-stamp honest miss


def test_gold_forward_charge_scorecard(env):
    """Basava Logistics (FCM18): CGST+SGST, IGST, TDS on GST, GST withheld before and after GSTR-1."""
    from data.generate.load import load
    from eval.scorecard import score
    from sim.timelapse import replay

    load(env["gold_fcm"] / "seed.json")
    replay(None, approve=True, gold=env["gold_fcm"])
    card = score(env["gold_fcm"], None)
    s = card["summary"]
    assert s["bills_correct"].startswith("6/6") and s["deductions_correctly_judged"].startswith("7/7")  # F06: IGST via s.12(8)(b)
    assert s["inr_contested_correctly"] == "₹9,180" and s["inr_wrongly_contested"] == "₹0"
    assert s["unapproved_sends"] == 0 and card["misses"] == []
