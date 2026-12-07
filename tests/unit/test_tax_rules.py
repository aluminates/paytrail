from datetime import date, datetime

from paytrail.billing.gst_tree import decide
from paytrail.domain.enums import TaxMode
from paytrail.verify import msmed, tds
from paytrail.verify.eway import expiry, valid_days

PAN = "AHKPR4821L"


def test_tax_year_and_regime(k):
    assert tds.tax_year(date(2026, 3, 31)) == "2025-26"
    assert tds.tax_year(date(2026, 4, 1)) == "2026-27"
    assert tds.regime(date(2026, 4, 1), k) == "ita2025"
    assert tds.regime(date(2026, 3, 31), k) == "ita1961"
    assert tds.section_for(date(2026, 3, 31), k) == "194C(1)"


def test_rates_and_threshold(k):
    assert tds.expected_rate(PAN, k) == 0.01
    assert tds.expected_rate("AABCM4821K", k) == 0.02
    assert tds.expected_rate(None, k) == 0.20
    assert not tds.threshold_crossed([2_500_000, 2_900_000], k)  # Rs 25k + 29k: below both limits
    assert tds.threshold_crossed([3_100_000], k)  # single payment above Rs 30,000
    assert tds.threshold_crossed([2_900_000] * 4, k)  # aggregate above Rs 1,00,000


def test_transporter_declaration(k):
    decl = {"tax_year": "2026-27", "signed_date": date(2026, 4, 2), "sent_date": date(2026, 4, 3), "pan": PAN}
    ok, problems = tds.declaration_valid(decl, date(2026, 11, 1), date(2026, 4, 8), PAN, 4, k)
    assert ok, problems
    late = {**decl, "sent_date": date(2026, 11, 20)}
    assert not tds.declaration_valid(late, date(2026, 12, 1), date(2026, 4, 8), PAN, 4, k)[0]
    assert not tds.declaration_valid(decl, date(2026, 11, 1), date(2026, 4, 8), PAN, 11, k)[0]  # peak > 10 carriages
    assert not tds.declaration_valid({**decl, "tax_year": "2025-26"}, date(2026, 11, 1), date(2026, 4, 8), PAN, 4, k)[0]


def test_gst_decision_tree(k):
    common = dict(recipient_entity="body_corporate", recipient_gstin="29AABCM4821K1ZU", goods="FMCG goods",
                  freight=3_800_000, bill_date=date(2026, 11, 1), k=k)
    assert decide(issues_lr=False, forward_charge_option=None, **common).mode == TaxMode.EXEMPT
    rcm = decide(issues_lr=True, forward_charge_option=None, **common)
    assert rcm.mode == TaxMode.RCM5 and rcm.rate == 0.0 and "reverse charge" in rcm.note
    annex = dict(annexure_v_filed_on=date(2025, 2, 10), annexure_v_fy="2025-26")
    fcm = decide(issues_lr=True, forward_charge_option="FCM18", **common, **annex)
    assert fcm.mode == TaxMode.FCM18 and fcm.rate == 0.18 and "2025-26" in fcm.note
    old = decide(issues_lr=True, forward_charge_option="FCM18", **{**common, "bill_date": date(2025, 9, 1)}, **annex)
    assert old.rate == 0.12  # before 22 Sep 2025
    late = decide(issues_lr=True, forward_charge_option="FCM18", **common,
                  annexure_v_filed_on=date(2025, 4, 10), annexure_v_fy="2025-26")  # outside 1 Jan-31 Mar
    assert late.mode == TaxMode.RCM5 and "outside" in late.owner_note and not late.flag_owner
    assert decide(issues_lr=True, forward_charge_option=None, **{**common, "goods": "food grain"}).mode == TaxMode.EXEMPT
    assert decide(issues_lr=True, forward_charge_option=None, **{**common, "freight": 70_000}).mode == TaxMode.EXEMPT


def test_msmed_due_date_and_interest(k):
    accepted = date(2026, 10, 1)
    assert msmed.due_date(accepted, 60, True, k) == date(2026, 11, 15)  # capped at 45 days
    assert msmed.due_date(accepted, 30, True, k) == date(2026, 10, 31)
    assert msmed.due_date(accepted, None, False, k) == date(2026, 10, 16)  # no agreement: 15 days
    assert msmed.bank_rate_on(date(2026, 12, 5), k) == 0.0625
    value, rate = msmed.interest(10_000_000, date(2026, 12, 5), date(2027, 1, 5), k)
    assert rate == 0.1875 and 150_000 < value < 165_000  # ~1.6% for a month on Rs 1 lakh
    assert msmed.interest(10_000_000, date(2026, 12, 5), date(2026, 12, 1), k)[0] == 0
    assert not msmed.eligible("medium", date(2023, 1, 1), accepted, k)[0]
    assert not msmed.eligible("micro", date(2026, 11, 1), accepted, k)[0]  # registered after supply


def test_eway_validity(k):
    assert valid_days(410, k) == 3
    assert valid_days(150, k) == 1
    exp = expiry(datetime(2026, 11, 1, 9, 0), 410, k)
    assert (exp.day, exp.hour, exp.minute) == (4, 23, 59)


def test_quarters_and_form140_due_dates(k):
    from datetime import date

    from paytrail.verify.tds import quarter_of, statement_due_date

    assert quarter_of(date(2026, 12, 3)) == ("2026-27", "Q3") and quarter_of(date(2027, 2, 10)) == ("2026-27", "Q4")
    assert statement_due_date("2026-27", "Q1", k) == date(2026, 7, 31)
    assert statement_due_date("2026-27", "Q3", k) == date(2027, 1, 31)
    assert statement_due_date("2026-27", "Q4", k) == date(2027, 5, 31)


def test_form168_parser_reads_csv_and_pipes():
    from paytrail.deductions.form168 import parse

    csv_text = ("FORM 168 - ANNUAL TAX STATEMENT\n"
                "Deductor TAN,Deductor Name,Section,Payment Date,Amount Paid,Tax Deducted,Quarter\n"
                'BLRD07310Q,"Dharwad Cement Traders",393,2026-11-05,"22,500.00",225.00,Q3\n')
    pipes = ("Name of Deductor | TAN | Tax Deducted | Payment Date\n"
             "Dharwad Cement Traders | BLRD07310Q | 225.00 | 05/11/2026\n")
    for text in (csv_text, pipes):
        parsed = parse(text)
        assert not parsed.problems
        assert parsed.by_tan_quarter() == {"BLRD07310Q|2026-27 Q3": 22_500}


def test_form168_unknown_layout_is_not_guessed():
    from paytrail.deductions.form168 import parse

    parsed = parse("Annual statement\nDharwad Cement Traders paid 225 in November")
    assert not parsed.rows and "layout not recognised" in parsed.problems[0]


def test_gst_split_intra_and_inter_state(k):
    from paytrail.verify.gst import split

    ka, ka2, mh = "29AAFFB1234C1Z5", "29AABCM4821K1ZU", "27AABCS9876D1Z2"
    pos, heads = split(0.18, 5_000_000, ka, ka2, "27", k)  # registered: the recipient's state, not the loading point
    assert pos == "29" and heads == [("cgst", 0.09, 450_000), ("sgst", 0.09, 450_000)]
    pos, heads = split(0.18, 5_000_000, ka, mh, "29", k)
    assert pos == "27" and heads == [("igst", 0.18, 900_000)]
    pos, heads = split(0.18, 5_000_000, ka, None, "30", k)  # unregistered: where the goods are handed over (Goa)
    assert pos == "30" and heads == [("igst", 0.18, 900_000)]
    assert split(0.18, 5_000_000, ka, None, "29", k)[1][0][0] == "cgst"
    assert split(0.18, 5_000_000, ka, None, None, k) == (None, [])  # unknown: the bill is held


def test_annexure_v_window(k):
    from paytrail.verify.gst import fcm_option_valid

    assert fcm_option_valid("FCM18", date(2026, 2, 15), "2026-27", date(2026, 11, 2), k)[0]
    assert fcm_option_valid("FCM18", date(2026, 2, 15), "2026-27", date(2027, 6, 1), k)[0]  # continues next year
    assert not fcm_option_valid("FCM18", date(2026, 2, 15), "2026-27", date(2026, 3, 20), k)[0]  # before its first year
    assert not fcm_option_valid("FCM18", None, None, date(2026, 11, 2), k)[0]


def test_tds_on_gst_partial_excludes_gst(k):
    from datetime import date as d

    from paytrail.verify import engine

    ctx = engine.DeductionContext(reason_text="TDS @2% u/s 393", amount=118_000, payment_date=d(2026, 12, 1),
                                  today=d(2026, 12, 1), lr_no="7103",
                                  bill={"subtotal": 5_000_000, "gst": 900_000, "total": 5_900_000, "tax_mode": "FCM18"},
                                  operator={"pan": "AAJFB6123P"}, payments_this_year=[5_900_000])
    tag = engine.refine(None, "tds", ctx, k)
    ev = engine.evaluate(tag, ctx, k)
    assert tag == "TDS_ON_GST" and [(a.verdict, a.amount) for a in ev.allowed] == [("partial", 18_000)]


def test_msmed_interest_statement(k):
    st, _ = msmed.statement(2_100_000, date(2026, 10, 12), 60, True, date(2026, 12, 7), True, "micro",
                            date(2023, 6, 1), k)
    assert st.due == date(2026, 11, 26) and st.days_late == 11 and st.full_months == 0 and st.part_days == 11
    assert st.bank_rate == 0.0575 and round(st.annual_rate, 6) == 0.1725  # rate in force on the appointed day
    assert 10_800 < st.interest < 11_000 and st.facts()["days_late"]["value"] == 11
    assert msmed.statement(2_100_000, date(2026, 10, 12), 60, True, date(2026, 11, 20), True, "micro",
                           date(2023, 6, 1), k)[0] is None  # paid on time
    none, why = msmed.statement(2_100_000, date(2026, 10, 12), 60, True, date(2026, 12, 7), True, "medium",
                                date(2023, 6, 1), k)
    assert none is None and "micro or small" in why


def test_followup_drafts_never_mention_odr():
    from paytrail.agents.followup import ODR

    assert ODR.search("we will file on the MSME ODR portal") and ODR.search("{{rule:msmed.recovery}}")
    assert not ODR.search("Under {{rule:msmed.interest}} interest of {{fact:interest}} is payable")
