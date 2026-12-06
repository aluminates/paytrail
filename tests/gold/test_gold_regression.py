"""The 30-trip gold set as a regression suite: verdicts and amounts must not drift."""


def test_gold_scorecard(env):
    from data.generate.load import load
    from eval.scorecard import score
    from sim.timelapse import replay

    load(env["seed"])
    replay(None, approve=True, gold=env["gold"])
    card = score(env["gold"], None)
    s = card["summary"]
    assert s["bills_correct"].startswith("27/27")
    assert s["pod_issues_caught_at_delivery"].startswith("3/3")
    assert s["routed_to_human_review"].startswith("7/7")
    assert s["deductions_correctly_judged"].startswith("17/18")  # T25 is the documented honest miss
    assert s["follow_up_replies_handled"].startswith("4/4")
    assert s["unapproved_sends"] == 0
    assert s["unverifiable_numbers_in_sent_drafts"] == 0
    assert s["inr_wrongly_contested"] == "₹0"
    assert [m["trip"] for m in card["misses"]] == ["T25"]
