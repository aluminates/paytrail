from datetime import date

import pytest

from paytrail.deductions.remittance import parse
from paytrail.domain.enums import Verdict
from paytrail.verify import engine
from paytrail.verify.engine import DeductionContext

PAN = "AHKPR4821L"
DECL = {"tax_year": "2026-27", "signed_date": date(2026, 4, 2), "sent_date": date(2026, 4, 3), "pan": PAN}


def ctx(**kw) -> DeductionContext:
    base = dict(reason_text="TDS @2%", amount=76_000, payment_date=date(2026, 12, 3), today=date(2026, 12, 6),
                lr_no="4520", bill={"bill_no": "RR/1", "subtotal": 3_800_000, "total": 3_800_000, "gst": 0,
                                    "tax_mode": "RCM5", "freight": 3_800_000},
                operator={"pan": PAN}, shipper={"name": "X", "industry": "fmcg", "entity_type": "body_corporate"},
                contract={"weight_tolerance_pct": None}, pod={"stamp": True, "signature": True, "remark_type": "clean",
                                                             "ocr_confidence": 0.95},
                trip={}, peak_vehicles=4, first_payment_date_in_year=date(2026, 4, 8),
                payments_this_year=[3_800_000] * 5)
    base.update(kw)
    return DeductionContext(**base)


def test_tds_refinement_uses_evidence(k):
    assert engine.refine(None, "tds", ctx(declaration=DECL), k) == "TDS_EXEMPT_DECLARED"
    assert engine.refine(None, "tds", ctx(declaration=None), k) == "TDS_WRONG_RATE"
    assert engine.refine(None, "tds", ctx(declaration=None, amount=38_000), k) == "TDS_VALID"
    assert engine.refine(None, "tds", ctx(declaration=None, amount=38_000, payments_this_year=[2_000_000]), k) == "TDS_BELOW_THRESHOLD"


def test_tds_verdicts_and_amounts(k):
    ev = engine.evaluate("TDS_EXEMPT_DECLARED", ctx(declaration=DECL), k)
    assert ev.default.verdict == Verdict.CONTEST and ev.default.amount == 76_000
    ev = engine.evaluate("TDS_WRONG_RATE", ctx(), k)
    assert ev.default.verdict == Verdict.PARTIAL and ev.default.amount == 38_000
    assert engine.evaluate("TDS_VALID", ctx(amount=38_000), k).default.verdict == Verdict.ACCEPT


def test_shortage_family(k):
    assert engine.refine(None, "shortage", ctx(reason_text="Shortage 3 cartons"), k) == "SHORTAGE_POD_CLEAN"
    remark = {"stamp": True, "signature": True, "remark_type": "short", "short_qty": 3, "ocr_confidence": 0.95}
    c = ctx(reason_text="Shortage 3 cartons", amount=480_000, pod=remark, trip={"unit_value": 160_000})
    assert engine.refine(None, "shortage", c, k) == "SHORTAGE_POD_REMARK"
    assert engine.evaluate("SHORTAGE_POD_REMARK", c, k).default.verdict == Verdict.ACCEPT
    over = ctx(reason_text="Shortage", amount=640_000, pod=remark, trip={"unit_value": 160_000})
    ev = engine.evaluate("SHORTAGE_POD_REMARK", over, k)
    assert ev.default.verdict == Verdict.PARTIAL and ev.default.amount == 160_000
    cement = ctx(reason_text="Shortage 50 kg", amount=35_000, shipper={"industry": "cement"},
                 trip={"dispatched_kg": 25_000, "delivered_kg": 24_950, "invoice_value": 17_500_000})
    assert engine.refine(None, "shortage", cement, k) == "SHORTAGE_WITHIN_TOLERANCE"
    assert engine.evaluate("SHORTAGE_WITHIN_TOLERANCE", cement, k).default.verdict == Verdict.CONTEST


def test_cross_lr_always_wins(k):
    c = ctx(reason_text="Adj against previous bill", referenced_lr="4410")
    assert engine.refine("TDS_VALID", "tds", c, k) == "CROSS_LR_ADJUSTMENT"


def test_late_delivery_cap(k):
    from datetime import datetime

    from paytrail.domain.clock import IST

    trip = {"dispatched_at": datetime(2026, 11, 1, 9, tzinfo=IST), "delivered_at": datetime(2026, 11, 6, 9, tzinfo=IST),
            "distance_km": 150, "eway_generated_at": datetime(2026, 11, 1, 8, tzinfo=IST)}
    c = ctx(reason_text="Late delivery penalty", amount=5_000_000, trip=trip, contract={"agreed_transit_days": 2})
    ev = engine.evaluate("LATE_DELIVERY_PENALTY", c, k)
    assert ev.default.verdict == Verdict.PARTIAL and ev.default.amount == 5_000_000 - 3_800_000  # capped at freight


@pytest.mark.parametrize("tag", sorted(engine.HANDLERS))
def test_every_handler_returns_allowed_verdicts(k, tag):
    ev = engine.evaluate(tag, ctx(reason_text="x", declaration=DECL), k)
    assert ev.allowed and all(a.verdict in Verdict for a in ev.allowed)
    assert "lr_no" in ev.facts and "deduction_amount" in ev.facts


def test_remittance_parser():
    text = "\n".join(["PAYMENT ADVICE", "Payer: Krishna Agro Fertilisers Ltd", "Payment Date: 2026-12-03",
                      "UTR: NEFTN2612034528", "LR No: 4528", "Gross: 21,000.00",
                      "D1 | Adj against previous bill | LR 4410 | 2,500.00", "Net Paid: 18,500.00"])
    p = parse(text)
    assert p.lr_no == "4528" and p.gross == 2_100_000 and p.net == 1_850_000 and not p.problems
    assert p.lines == [{"line_ref": "D1", "reason": "Adj against previous bill", "amount": 250_000, "lr_ref": "4410"}]


def test_remittance_pdf_with_a_text_layer_is_read_without_ocr(k):
    from data.generate.pdf import text_pdf
    from paytrail.deductions.remittance import parse as parse_remittance
    from paytrail.read.pipeline import read_photo

    class NoOcr:  # a gateway that fails if SIE is called
        def __init__(self, k):
            self.k, self.live = k, False

        def ocr(self, _):
            raise AssertionError("a text-layer PDF must not go to OCR")

        def decide(self, *a, **kw):
            raise AssertionError("doc type comes from keywords here")

        def extract(self, text, schema, labels, role="extract"):
            return {}

    lines = ["PAYMENT ADVICE", "Payer: Krishna Agro Fertilisers Ltd", "Payment Date: 2026-12-03", "UTR: NEFTN2612034528",
             "LR No: 4528", "Gross: 21,000.00", "D1 | Adj against previous bill | LR 4410 | 2,500.00", "Net Paid: 18,500.00"]
    result = read_photo(NoOcr(k), text_pdf(lines), mime="application/pdf")
    assert result.method == "pdf_text" and result.doc_type == "remittance"
    parsed = parse_remittance(result.text)
    assert parsed.lr_no == "4528" and parsed.net == 1_850_000 and not parsed.problems


def test_payer_shorthand_is_expanded_before_decide_reads_it(k):
    """Live Decide scores 'TDS @2% u/s 393' below the threshold; the expanded words clear it."""
    from paytrail.deductions.classify import tag_line

    seen = []

    class Gateway:
        def __init__(self):
            self.k = k

        def decide(self, text, question, criteria, keywords):
            seen.append(text)
            return {name: (0.9 if name == "tds" else 0.01) for name in criteria}

    assert tag_line(Gateway(), "TDS @2% u/s 393")[1] == "tds"
    assert seen == ["TDS (tax deducted at source) at 2% under section 393"]
