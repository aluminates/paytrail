"""Build the forward-charge gold set: data/gold_fcm/{trips/Fxx, truth_index.json, seed.json}.

  python -m data.generate.build_fcm
"""

from __future__ import annotations

import argparse
import json
import shutil
from datetime import datetime, timedelta
from pathlib import Path

from data.generate import documents as docs
from data.generate.build import TripWriter, fmt_date, fmt_dt
from data.generate.catalog_fcm import DRIVERS, OPERATOR, ROUTE_STATE, SHIPPERS, TDS_PCT, TRIPS, VEHICLES, FcmTrip, gst_heads
from paytrail.domain.clock import IST

ROOT = Path(__file__).resolve().parents[2]


def build_trip(spec: FcmTrip, out: Path, truth: dict, index: int) -> dict:
    sh = SHIPPERS[spec.shipper]
    doc_sh = {**sh, "gstin": sh["gstin"] or "URP"}  # an unregistered person on the documents
    driver = DRIVERS[spec.driver]
    vehicle = VEHICLES[spec.vehicle]["vehicle_no"]
    km = sh["routes"][spec.route]
    start = datetime(spec.day.year, spec.day.month, spec.day.day, 8, 0, tzinfo=IST)
    arrival = start + timedelta(hours=round(km / 40 + 1, 1))
    signed = arrival + timedelta(hours=2)
    ewb_no = f"3713{int(spec.lr_no):08d}"
    invoice_no = f"INV/{spec.code}/{spec.lr_no}"

    class V:
        route = spec.route
        vehicle_no = vehicle

    w = TripWriter(out / spec.code, truth)
    seed = 500 + index * 10
    w.photo("lr.jpg", start + timedelta(minutes=5), driver["phone"],
            docs.lr_lines(OPERATOR, doc_sh, V, spec.lr_no, ewb_no, invoice_no, fmt_date(start.date())),
            caption=f"LR {spec.lr_no}", signature=True, seed=seed + 1)
    ewb_gen = start - timedelta(minutes=30)
    valid = datetime.combine(ewb_gen.date() + timedelta(days=max(1, -(-km // 200))), datetime.min.time()).replace(hour=23, minute=59)
    w.photo("invoice.jpg", start + timedelta(minutes=10), driver["phone"],
            docs.invoice_lines(doc_sh, invoice_no, fmt_date(start.date()), sh["goods"], sh["packages"], sh["invoice_value"]),
            caption=f"Invoice LR {spec.lr_no}", seed=seed + 12)
    w.photo("ewb.jpg", start + timedelta(minutes=15), driver["phone"],
            docs.ewb_lines(doc_sh, ewb_no, fmt_dt(ewb_gen), fmt_dt(valid), invoice_no, vehicle, spec.lr_no, km),
            caption=f"EWB LR {spec.lr_no}", seed=seed + 2)
    w.photo("pod.jpg", signed + timedelta(minutes=10), driver["phone"],
            docs.pod_lines(OPERATOR, sh, spec.lr_no, fmt_date(signed.date()), signed.strftime("%H:%M"), "Ganesh",
                           sh["packages"], "Received in good condition"),
            caption=f"POD LR {spec.lr_no}", stamp=sh["consignee"], signature=True, seed=seed + 3)

    # --- expected (independent arithmetic)
    freight = sh["contract"]["rates"][spec.route]
    heads = gst_heads(spec.shipper, spec.route, freight)
    gst = sum(heads.values())
    total = freight + gst
    tds_ok = freight * TDS_PCT // 100
    lines: list[tuple[str, str, int, str | None]] = []
    exp: list[dict] = []
    if spec.fault == "unregistered_loaded_in_goa":
        pass  # an individual, not liable to deduct TDS: paid in full
    elif spec.fault == "tds_on_gst":
        lines.append(("D1", f"TDS @{TDS_PCT}% u/s 393", total * TDS_PCT // 100, None))
        exp.append({"line_ref": "D1", "tag": "TDS_ON_GST", "verdict": "partial", "contest_amount": gst * TDS_PCT // 100})
    else:
        lines.append(("D1", f"TDS @{TDS_PCT}% u/s 393", tds_ok, None))
        exp.append({"line_ref": "D1", "tag": "TDS_VALID", "verdict": "accept", "contest_amount": 0})
    pay_at = datetime.combine(signed.date() + timedelta(days=spec.pay_days), datetime.min.time()).replace(hour=11, tzinfo=IST)
    if spec.fault in ("gst_withheld_not_filed", "gst_withheld_filed"):
        lines.append(("D2", "GST withheld pending GSTR-1 filing", gst, None))
        filed = spec.fault == "gst_withheld_filed"
        exp.append({"line_ref": "D2", "tag": "GST_WITHHELD_PENDING_FILING", "verdict": "contest" if filed else "follow_up",
                    "contest_amount": gst})
        if filed:  # the clerk ticks "reported in GSTR-1" on the dashboard before the payment arrives
            w.events.append({"at": (pay_at - timedelta(days=3)).isoformat(), "from": "clerk", "type": "gstr1_reported",
                             "lr_no": spec.lr_no})
    utr = f"NEFTN{pay_at:%y%m%d}{spec.lr_no}"
    w.photo("remittance.jpg", pay_at, sh["contact_phone"], docs.remittance_lines(sh, pay_at.date().isoformat(), utr,
                                                                                 spec.lr_no, total, lines),
            caption="Payment advice", seed=seed + 4)
    w.close({"trip": spec.code, "lr_no": spec.lr_no, "shipper": spec.shipper, "fault": spec.fault, "pod": "pass",
             "live_note": None, "review_reasons": [],
             "bill": {"freight": freight, "detention": 0, "gst": heads, "total": total},
             "deductions": exp, "msmed_interest": False, "case_after_reply": None, "honest_miss": None})
    return {"code": spec.code, "lr_no": spec.lr_no, "vehicle_no": vehicle, "driver_phone": driver["phone"],
            "shipper": spec.shipper, "route": spec.route, "from_state": ROUTE_STATE[spec.route.split("-")[0]],
            "distance_km": km, "goods": sh["goods"],
            "packages": sh["packages"], "dispatched_kg": sh["kg"], "invoice_no": invoice_no,
            "invoice_value": sh["invoice_value"], "eway_bill_no": ewb_no,
            "booked_at": (start - timedelta(days=1)).isoformat(), "dispatched_at": start.isoformat()}


def build(out: Path) -> dict:
    if out.exists():
        shutil.rmtree(out)
    (out / "trips").mkdir(parents=True)
    truth: dict = {}
    bookings = [build_trip(spec, out / "trips", truth, i) for i, spec in enumerate(TRIPS)]
    (out / "truth_index.json").write_text(json.dumps(truth, indent=1, ensure_ascii=False), encoding="utf-8")
    seed = {"operator": OPERATOR, "vehicles": VEHICLES, "drivers": DRIVERS, "shippers": SHIPPERS, "trips": bookings,
            "history_payments": []}
    (out / "seed.json").write_text(json.dumps(seed, indent=1, ensure_ascii=False), encoding="utf-8")
    return {"fcm_trips": len(bookings), "media": len(truth)}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "gold_fcm")
    print(build(parser.parse_args().out))


if __name__ == "__main__":
    main()
