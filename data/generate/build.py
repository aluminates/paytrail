"""Generate the seed world and Ramesh's gold set (38 trips and a Form 168 upload).

  python -m data.generate.build            # writes data/seed/seed.json and data/gold/
  python -m data.generate.build --out DIR  # somewhere else (tests use a temp dir)

Per trip: rendered document photos (.jpg), voice notes (.wav), events.json (the WhatsApp
messages in time order) and expected.yaml (the answer key). data/gold/truth_index.json maps
every media file's sha256 to what a perfect model would read (used by SIE_MODE=mock).
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import shutil
import wave
from datetime import datetime, timedelta
from pathlib import Path

import yaml

from data.generate import documents as docs
from data.generate import pdf as pdfgen
from data.generate.catalog import (
    DRIVERS,
    OPERATOR,
    SHIPPERS,
    TRIPS,
    VEHICLES,
    TripSpec,
    freight,
    history_payments,
    t0,
    transit_hours,
    unit_value,
)
from paytrail.domain.clock import IST
from paytrail.read.pdf import page_images

ROOT = Path(__file__).resolve().parents[2]

VOICE = {
    "kn": {"reached": ("ನಾನು ಗೋದಾಮಿಗೆ ತಲುಪಿದ್ದೇನೆ, ಗೇಟ್ ಹತ್ತಿರ ಇದ್ದೇನೆ", "I have reached the warehouse, I am at the gate"),
           "released": ("ಅನ್‌ಲೋಡಿಂಗ್ ಮುಗಿಯಿತು, ಹೊರಡುತ್ತಿದ್ದೇನೆ", "Unloading finished, I am leaving now")},
    "hi": {"reached": ("मैं गोदाम पहुँच गया हूँ, गेट पे खड़ा हूँ", "I have reached the godown, I am standing at the gate"),
           "released": ("गाड़ी खाली हो गई, निकल रहा हूँ", "Unloading done, I am leaving now")},
}
REACHED_TEXT = {"kn": ("Reached. Talupide", "Reached. I have arrived"), "hi": ("Pahunch gaya, reached", "I have reached")}


FAINT_STAMP_SCORE = 0.22  # what the mock detector gives the faint stamp (threshold 0.50; live grounding-dino gave 0.39)


def fmt_date(d) -> str:
    return d.strftime("%d-%m-%Y")


def fmt_dt(dt: datetime) -> str:
    return dt.strftime("%d-%m-%Y %H:%M")


def wav_bytes(seed: int, seconds: float = 1.2) -> bytes:
    rate = 16000
    freq = 220 + seed * 7
    frames = bytearray()
    for i in range(int(rate * seconds)):
        value = int(8000 * math.sin(2 * math.pi * freq * i / rate))
        frames += value.to_bytes(2, "little", signed=True)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(frames))
    return buffer.getvalue()


class TripWriter:
    def __init__(self, folder: Path, truth: dict) -> None:
        self.folder = folder
        self.truth = truth
        self.events: list[dict] = []
        folder.mkdir(parents=True, exist_ok=True)

    def photo(self, name: str, at: datetime, sender: str, lines: list[str], caption: str | None = None, *,
              stamp: str | None = None, signature: bool = False, quality: str = "ok", seed: int = 0,
              faint_stamp: bool = False, translations: dict[str, str] | None = None) -> None:
        data = docs.render(lines, stamp=stamp, signature=signature, quality=quality, seed=seed, faint_stamp=faint_stamp)
        (self.folder / name).write_bytes(data)
        entry = {"file": f"{self.folder.name}/{name}", "ocr_text": "\n".join(lines), "stamp": bool(stamp),
                 "signature": signature, "unreadable": quality == "unreadable"}
        if faint_stamp:
            entry["stamp_score"] = FAINT_STAMP_SCORE
        if translations:
            entry["translations"] = translations  # MADLAD's English for non-English text on the page
        self.truth[hashlib.sha256(data).hexdigest()] = entry
        self.events.append({"at": at.isoformat(), "from": sender, "type": "image", "file": name, "mime": "image/jpeg",
                            "caption": caption})

    def voice(self, name: str, at: datetime, sender: str, language: str, intent: str, seed: int) -> None:
        text, english = VOICE[language][intent]
        data = wav_bytes(seed)
        (self.folder / name).write_bytes(data)
        self.truth[hashlib.sha256(data).hexdigest()] = {"file": f"{self.folder.name}/{name}", "transcript": text,
                                                        "transcript_en": english, "language": language}
        self.events.append({"at": at.isoformat(), "from": sender, "type": "audio", "file": name, "mime": "audio/wav"})

    def text(self, at: datetime, sender: str, text: str) -> None:
        self.events.append({"at": at.isoformat(), "from": sender, "type": "text", "text": text})

    def close(self, expected: dict) -> None:
        self.events.sort(key=lambda e: e["at"])
        (self.folder / "events.json").write_text(json.dumps(self.events, indent=1, ensure_ascii=False), encoding="utf-8")
        (self.folder / "expected.yaml").write_text(yaml.safe_dump(expected, sort_keys=False, allow_unicode=True), encoding="utf-8")


def msmed_claim(principal: int, accepted, credit_days: int, paid_on) -> dict:
    """s.16 interest by independent arithmetic: full monthly rests, then the part month pro rata.
    Constants (45-day cap, 3x multiplier, Bank Rate series) come from knowledge/rules/msmed.yaml."""
    rules = yaml.safe_load((ROOT / "knowledge" / "rules" / "msmed.yaml").read_text(encoding="utf-8"))["rules"]
    due = accepted + timedelta(days=min(credit_days, int(rules["msmed.payment_period"]["max_agreed_days"])))
    series = sorted((str(day), float(rate)) for day, rate in rules["msmed.interest"]["bank_rate_series"].items())
    bank_rate = [rate for day, rate in series if day <= due.isoformat()][-1]
    monthly = int(rules["msmed.interest"]["multiplier"]) * bank_rate / 12
    days = (paid_on - due).days
    month_len = 365 / 12
    full = int(days // month_len)
    part = (days - full * month_len) / month_len
    interest = principal * ((1 + monthly) ** full * (1 + monthly * part) - 1)
    return {"interest": round(interest), "due_date": due.isoformat(), "days_late": days}


def build_trip(spec: TripSpec, out: Path, truth: dict, index: int, tds_paid: list | None = None) -> tuple[dict, dict]:
    sh = SHIPPERS[spec.shipper]
    km = sh["routes"][spec.route]
    driver = DRIVERS[spec.driver]
    vehicle = VEHICLES[spec.vehicle]["vehicle_no"]
    lang = driver["language"]
    start = t0(spec)
    late_hours = {"late_penalty_over_freight": 48}.get(spec.fault, 0)  # a breakdown on the way
    arrival = start + timedelta(hours=transit_hours(km) + late_hours)
    wait = {"unclaimed_detention": 30, "detention_disallowed": 40, "detention_no_terms": 20,
            "late_penalty_over_freight": 30}.get(spec.fault, 2.5)
    release = arrival + timedelta(hours=wait)
    signed = release - timedelta(minutes=15)
    ewb_no = f"3512{int(spec.lr_no):08d}"
    invoice_no = f"INV/{spec.code}/{spec.lr_no}"
    ewb_gen = start - timedelta(minutes=30)
    valid_days = max(1, math.ceil(km / 200))
    valid_upto = datetime.combine(ewb_gen.date() + timedelta(days=valid_days), datetime.min.time()).replace(hour=23, minute=59)

    class V:  # minimal view for the LR template
        route = spec.route
        vehicle_no = vehicle

    w = TripWriter(out / spec.code, truth)
    seed = index * 10
    lr_quality = "unreadable" if spec.fault == "unreadable_lr" else "ok"
    w.photo("lr.jpg", start + timedelta(minutes=5), driver["phone"],
            docs.lr_lines(OPERATOR, sh, V, spec.lr_no, ewb_no, invoice_no, fmt_date(start.date())),
            caption=f"LR {spec.lr_no}", signature=True, quality=lr_quality, seed=seed + 1)
    w.photo("invoice.jpg", start + timedelta(minutes=10), driver["phone"],
            docs.invoice_lines(sh, invoice_no, fmt_date(start.date()), sh["goods"], sh["packages"], sh["invoice_value"]),
            caption=f"Invoice LR {spec.lr_no}", seed=seed + 12)
    w.photo("ewb.jpg", start + timedelta(minutes=15), driver["phone"],
            docs.ewb_lines(sh, ewb_no, fmt_dt(ewb_gen), fmt_dt(valid_upto), invoice_no, vehicle, spec.lr_no, km),
            caption=f"EWB LR {spec.lr_no}", seed=seed + 2)
    text, _ = REACHED_TEXT[lang]
    w.text(arrival + timedelta(minutes=2), driver["phone"], text)

    detention_trip = spec.fault in ("unclaimed_detention", "detention_disallowed", "detention_no_terms",
                                    "late_penalty_over_freight")
    if detention_trip:
        w.voice("reached.wav", arrival, driver["phone"], lang, "reached", seed + 3)
        w.voice("released.wav", release, driver["phone"], lang, "released", seed + 4)
        w.photo("gate_pass.jpg", release + timedelta(minutes=20), driver["phone"],
                docs.gate_pass_lines(sh, vehicle, fmt_dt(arrival + timedelta(minutes=15)), fmt_dt(release + timedelta(minutes=10))),
                caption=f"Gate pass LR {spec.lr_no}", seed=seed + 5)

    packages = sh["packages"]
    remark = "Received in good condition"
    short_qty = 0
    remark_en: dict[str, str] = {}
    if spec.fault == "shortage_pod_remark":
        short_qty = 3
        remark = f"Recd {packages - short_qty} cartons, {short_qty} cartons short"
    elif spec.fault == "shortage_remark_kannada":
        short_qty = 4
        remark = f"{short_qty} ಚೀಲ ಕಡಿಮೆ"  # Kannada: "4 bags less"; MADLAD translates it before classifying
        remark_en = {remark: f"{short_qty} bags less"}
    pod_lr = {"lr_mismatch": str(int(spec.lr_no) + 9)}.get(spec.fault, spec.lr_no)
    pod_args = dict(op=OPERATOR, sh=sh, lr_no=pod_lr, received_date=fmt_date(signed.date()),
                    received_time=signed.strftime("%H:%M"), receiver="Manjunath", packages=packages - short_qty, remark=remark)
    if spec.fault in ("pod_missing_stamp", "faint_stamp"):
        faint = spec.fault == "faint_stamp"  # a real stamp the detector scores below threshold: needless retake
        w.photo("pod_1_faint_stamp.jpg" if faint else "pod_1_no_stamp.jpg", release + timedelta(minutes=5),
                driver["phone"], docs.pod_lines(**pod_args), caption=f"POD LR {spec.lr_no}",
                stamp=sh["consignee"] if faint else None, signature=True, seed=seed + 6, faint_stamp=faint)
        w.photo("pod_2_retake.jpg", release + timedelta(minutes=35), driver["phone"], docs.pod_lines(**pod_args),
                caption=f"POD LR {spec.lr_no} stamped", stamp=sh["consignee"], signature=True, seed=seed + 7)
    else:
        quality = "unreadable" if spec.fault == "unreadable_pod" else "ok"
        w.photo("pod.jpg", release + timedelta(minutes=5), driver["phone"], docs.pod_lines(**pod_args),
                caption=f"POD LR {spec.lr_no}", stamp=sh["consignee"], signature=True, quality=quality, seed=seed + 8,
                translations=remark_en)
    delivered_kg = sh["kg"]
    if spec.fault == "cement_shortage_within_tolerance":
        delivered_kg = sh["kg"] - 50
        w.photo("weighbridge.jpg", release - timedelta(minutes=40), driver["phone"],
                docs.weighbridge_lines(vehicle, delivered_kg + 13000, 13000, fmt_dt(release - timedelta(minutes=45))),
                caption=f"Weighbridge LR {spec.lr_no}", seed=seed + 9)

    # --- expected outcome (independent arithmetic) ---------------------------------------
    f = freight(spec)
    contract = sh["contract"]
    detention = 0
    if spec.fault in ("unclaimed_detention", "detention_disallowed", "late_penalty_over_freight") and contract["detention"]:
        arrival_b = arrival + timedelta(minutes=15)           # latest of voice note and gate-in
        release_b = signed                                      # earliest of POD time, voice note, gate-out
        hours = (release_b - arrival_b).total_seconds() / 3600 - contract["free_time_hours"]
        days = math.ceil(hours / 24)
        terms = contract["detention"]
        if "per_day" in terms:
            detention = days * terms["per_day"]
        else:
            for day in range(1, days + 1):
                detention += next(b["per_day"] for b in terms["scale"] if b["from_day"] <= day <= b.get("to_day", 99))
    total = f + detention
    no_bill = spec.fault in ("lr_mismatch", "unreadable_pod")
    expected: dict = {"trip": spec.code, "lr_no": spec.lr_no, "shipper": spec.shipper, "fault": spec.fault,
                      "pod": {"pod_missing_stamp": "retake_then_pass", "lr_mismatch": "review",
                              "unreadable_pod": "review"}.get(spec.fault, "pass"),
                      "live_note": None, "packet": spec.extras.get("packet"),
                      "review_reasons": {"lr_mismatch": ["lr_mismatch"], "unreadable_pod": ["low_confidence"],
                                         "unreadable_lr": ["low_confidence"], "detention_no_terms": ["detention_goodwill"],
                                         "cross_lr_adjustment": ["deduction_review"],
                                         "clean_paid_late_msmed": ["deduction_review"]}.get(spec.fault, []),
                      "bill": None if no_bill else {"freight": f, "detention": detention, "total": total},
                      "deductions": [], "msmed_interest": spec.fault == "clean_paid_late_msmed",
                      "case_after_reply": None, "honest_miss": None}

    if not no_bill:
        pay_at = datetime.combine(signed.date() + timedelta(days=spec.pay_days), datetime.min.time()).replace(hour=11, tzinfo=start.tzinfo)
        lines: list[tuple[str, str, int, str | None]] = []
        exp: list[dict] = []
        cement = spec.shipper == "cement_dealer"
        if spec.fault == "tds_2pct_exempt":
            lines.append(("D1", "TDS @2% u/s 393", total * 2 // 100, None))
            exp.append({"line_ref": "D1", "tag": "TDS_EXEMPT_DECLARED", "verdict": "contest", "contest_amount": total * 2 // 100})
        elif spec.fault in ("tds_wrong_rate_no_declaration", "multi_line"):
            lines.append(("D1", "TDS @2% u/s 393", total * 2 // 100, None))
            exp.append({"line_ref": "D1", "tag": "TDS_WRONG_RATE", "verdict": "partial", "contest_amount": total // 100})
        elif cement:
            lines.append(("D1", "TDS @1% u/s 393", total // 100, None))
            exp.append({"line_ref": "D1", "tag": "TDS_VALID", "verdict": "accept", "contest_amount": 0})
        nxt = f"D{len(lines) + 1}"
        if spec.fault == "detention_disallowed":
            lines.append((nxt, "Detention not payable", detention, None))
            exp.append({"line_ref": nxt, "tag": "DETENTION_DISALLOWED", "verdict": "contest", "contest_amount": detention})
        elif spec.fault == "shortage_pod_clean":
            amount = 3 * unit_value(spec.shipper)
            lines.append((nxt, "Shortage 3 cartons", amount, None))
            exp.append({"line_ref": nxt, "tag": "SHORTAGE_POD_CLEAN", "verdict": "contest", "contest_amount": amount})
        elif spec.fault in ("shortage_pod_remark", "shortage_remark_kannada"):
            unit = "cartons" if spec.shipper == "fmcg_distributor" else "bags"
            amount = short_qty * unit_value(spec.shipper)
            lines.append((nxt, f"Shortage {short_qty} {unit}", amount, None))
            exp.append({"line_ref": nxt, "tag": "SHORTAGE_POD_REMARK", "verdict": "accept", "contest_amount": 0})
            if spec.fault == "shortage_remark_kannada":
                expected["live_note"] = ("The Kannada remark is translated by MADLAD (SIE) before it is classified. In "
                                         "mock mode the translation comes from the answer key; in live mode the verdict "
                                         "depends on MADLAD reading '4 ಚೀಲ ಕಡಿಮೆ' as '4 bags less'.")
        elif spec.fault == "cement_shortage_within_tolerance":
            amount = 50 * (sh["invoice_value"] // sh["kg"])
            lines.append((nxt, "Shortage 50 kg", amount, None))
            exp.append({"line_ref": nxt, "tag": "SHORTAGE_WITHIN_TOLERANCE", "verdict": "contest", "contest_amount": amount})
        elif spec.fault == "cross_lr_adjustment":
            lines.append((nxt, "Adj against previous bill", 250000, "4410"))
            exp.append({"line_ref": nxt, "tag": "CROSS_LR_ADJUSTMENT", "verdict": "review", "contest_amount": 0})
        elif spec.fault in ("hamali_deducted", "multi_line"):  # every contract: the consignee bears hamali
            amount = 120000 if spec.fault == "hamali_deducted" else 90000
            lines.append((nxt, "Unloading charges", amount, None))
            exp.append({"line_ref": nxt, "tag": "HAMALI_UNLOADING", "verdict": "contest", "contest_amount": amount})
        elif spec.fault == "late_penalty_on_time":  # delivered within the agreed transit days
            lines.append((nxt, "Late delivery penalty", 200000, None))
            exp.append({"line_ref": nxt, "tag": "LATE_DELIVERY_PENALTY", "verdict": "contest", "contest_amount": 200000})
        elif spec.fault == "late_penalty_over_freight":  # genuinely late; liability capped at the freight (s.10(2))
            penalty = f + 100000
            lines.append((nxt, "Late delivery penalty", penalty, None))
            exp.append({"line_ref": nxt, "tag": "LATE_DELIVERY_PENALTY", "verdict": "partial", "contest_amount": penalty - f})
        elif spec.fault == "neft_charges":
            lines.append((nxt, "NEFT charges", 5000, None))
            exp.append({"line_ref": nxt, "tag": "PAYMENT_CHARGES", "verdict": "accept", "contest_amount": 0})
        if spec.fault == "multi_line":  # a third line, accepted: the one reply covers D1 and D2 only
            lines.append(("D3", "NEFT charges", 2500, None))
            exp.append({"line_ref": "D3", "tag": "PAYMENT_CHARGES", "verdict": "accept", "contest_amount": 0})
            expected["reply_lines"] = ["D1", "D2"]
        if spec.fault == "clean_paid_late_msmed":
            exp.append({"line_ref": "M1", "tag": "MSMED_INTEREST_OMITTED", "verdict": "review", "contest_amount": None})
        expected["deductions"] = exp
        utr = f"NEFTN{pay_at:%y%m%d}{spec.lr_no}"
        if spec.fault == "clean_paid_late_msmed":  # the owner later clicks "Claim interest" on this bill
            expected["msmed_claim"] = msmed_claim(total, signed.date(), contract["credit_days"], pay_at.date())
            expected["overdue_case"] = "paid"  # the payment closes the reminder case; the interest case stays open
            w.events.append({"at": (pay_at + timedelta(days=1)).isoformat(), "from": "owner",
                             "type": "owner_claims_interest", "lr_no": spec.lr_no})
        if tds_paid is not None:
            tds_paid += [{"trip": spec.code, "shipper": spec.shipper, "date": pay_at.date(), "paid": total, "tds": amount}
                         for _, reason, amount, _ in lines if reason.startswith("TDS")]
        w.photo("remittance.jpg", pay_at, sh["contact_phone"],
                docs.remittance_lines(sh, pay_at.date().isoformat(), utr, spec.lr_no, total, lines),
                caption="Payment advice", seed=seed + 11)
        replies = {
            "detention_disallowed": (f"Re LR {spec.lr_no}: OK, we will release the detention amount with the next payment.", "settled"),
            "tds_2pct_exempt": (f"Re LR {spec.lr_no}: TDS was deducted as per our policy. The deduction is correct.", "open"),
            "shortage_pod_clean": (f"Re LR {spec.lr_no}: Please share the copy of the stamped POD.", "open"),
        }
        if spec.fault in replies and spec.code != "T22":
            text, after = replies[spec.fault]
            w.text(pay_at + timedelta(days=4, hours=1), sh["contact_phone"], text)
            expected["case_after_reply"] = after

    if spec.fault == "faint_stamp":
        expected["honest_miss"] = ("The POD carries a real but faint, smudged stamp. The stamp detector (grounding-dino) "
                                   "scores it below the threshold, so the driver gets a needless retake request. The "
                                   "owner sees the photo before approving; the retake then passes and the bill is "
                                   "correct. Fix: a second detector or a human look for scores just under the threshold.")
    w.close(expected)
    booking = {"code": spec.code, "lr_no": spec.lr_no, "vehicle_no": vehicle, "driver_phone": driver["phone"],
               "shipper": spec.shipper, "route": spec.route, "from_state": "29", "distance_km": km, "goods": sh["goods"],
               "packages": packages, "dispatched_kg": sh["kg"], "invoice_no": invoice_no,
               "invoice_value": sh["invoice_value"], "eway_bill_no": ewb_no,
               "booked_at": (start - timedelta(days=1)).isoformat(), "dispatched_at": start.isoformat()}
    return booking, expected


def build(out_root: Path) -> dict:
    gold = out_root / "gold"
    if gold.exists():
        shutil.rmtree(gold)
    (gold / "trips").mkdir(parents=True)
    truth: dict = {}
    bookings = []
    tds_paid: list[dict] = []
    for i, spec in enumerate(TRIPS):
        booking, _ = build_trip(spec, gold / "trips", truth, i, tds_paid)
        bookings.append(booking)
    build_form168(gold / "uploads", tds_paid, truth)
    (gold / "truth_index.json").write_text(json.dumps(truth, indent=1, ensure_ascii=False), encoding="utf-8")
    seed = {"operator": OPERATOR, "vehicles": VEHICLES, "drivers": DRIVERS,
            "shippers": {code: {k: v for k, v in s.items()} for code, s in SHIPPERS.items()},
            "trips": bookings, "history_payments": history_payments()}
    (out_root / "seed").mkdir(parents=True, exist_ok=True)
    (out_root / "seed" / "seed.json").write_text(json.dumps(seed, indent=1, ensure_ascii=False), encoding="utf-8")
    return {"trips": len(bookings), "media": len(truth)}


FORM168_MISSING_TRIP = "T06"  # the cement dealer never reported this trip's TDS (unique date and amount)
FORM168_UPLOADED_AT = datetime(2027, 2, 3, 11, 0, tzinfo=IST)  # after the Q3 Form 140 due date (31 Jan)


def _quarter(d) -> str:
    year = d.year if d.month >= 4 else d.year - 1
    q = {4: 1, 5: 1, 6: 1, 7: 2, 8: 2, 9: 2, 10: 3, 11: 3, 12: 3}.get(d.month, 4)
    return f"{year}-{str(year + 1)[2:]} Q{q}"


def build_form168(out: Path, tds_paid: list[dict], truth: dict) -> None:
    """The clerk's Form 168 export: every TDS deduction except one trip's, plus its answer key. Also as
    a text-layer PDF, a scanned (image-only) PDF with OCR truth for its rendered pages, and a garbled PDF."""
    def rs(p: int) -> str:
        return f"{p // 100}.{p % 100:02d}"

    folder = out / "F168"
    folder.mkdir(parents=True, exist_ok=True)
    rows = ["FORM 168 - ANNUAL TAX STATEMENT (TDS on PAN " + OPERATOR["pan"] + ")",
            "Deductor TAN,Deductor Name,Section,Payment Date,Amount Paid,Tax Deducted,Quarter"]
    missing = [r for r in tds_paid if r["trip"] == FORM168_MISSING_TRIP]
    for r in sorted(tds_paid, key=lambda r: r["date"]):
        if r in missing:
            continue
        sh = SHIPPERS[r["shipper"]]
        rows.append(f'{sh["tan"]},"{sh["name"]}",393,{r["date"].isoformat()},{rs(r["paid"])},{rs(r["tds"])},'
                    f'{_quarter(r["date"]).split()[1]}')
    (folder / "form168.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    (folder / "form168_text.pdf").write_bytes(pdfgen.text_pdf(rows))
    scan = pdfgen.image_pdf(docs.render(rows, seed=168))
    (folder / "form168_scan.pdf").write_bytes(scan)
    for page in page_images(scan, max_pages=10):  # what the reader will OCR, byte for byte
        truth[hashlib.sha256(page).hexdigest()] = {"file": "uploads/F168/form168_scan.pdf", "ocr_text": "\n".join(rows)}
    (folder / "form168_garbled.pdf").write_bytes(b"%PDF-1.4\n" + bytes(range(256)) * 8 + b"\n%%EOF\n")
    (folder / "events.json").write_text(json.dumps([{
        "at": FORM168_UPLOADED_AT.isoformat(), "from": "clerk", "type": "document", "file": "form168.csv",
        "mime": "text/csv", "caption": "Form 168"}], indent=1), encoding="utf-8")
    gap = missing[0]
    twins = [r for r in tds_paid if r["shipper"] == gap["shipper"] and (r["date"], r["tds"]) == (gap["date"], gap["tds"])]
    assert len(twins) == 1, "the missing trip must be identifiable from Form 168 (unique date and amount)"
    expected = {"trip": gap["trip"], "payer": gap["shipper"], "quarter": _quarter(gap["date"]),
                "shortfall": sum(r["tds"] for r in missing),
                "payers_matching": sorted({r["shipper"] for r in tds_paid} - {gap["shipper"]})}
    (folder / "expected.yaml").write_text(yaml.safe_dump(expected, sort_keys=False), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=ROOT / "data")
    args = parser.parse_args()
    print(build(args.out))


if __name__ == "__main__":
    main()
