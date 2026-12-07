"""The synthetic world: one operator (Ramesh, 4 trucks, Hubballi), three shippers, 38 trips with
known faults. Every name, PAN, GSTIN and number here is invented. GSTINs carry valid checksums.

Amounts are in paise. Expected outcomes are derived here by plain arithmetic, independently of
the system's verifier, so the scorecard tests the system against a separate answer key.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from paytrail.domain.clock import IST
from paytrail.verify.formats import make_gstin

OPERATOR = {
    "name": "Ramesh Roadlines",
    "pan": "AHKPR4821L",  # 4th char P = individual -> 1% TDS class
    "gstin": None, "gta_registered": False, "issues_lr": True, "forward_charge_option": None,
    "udyam_no": "UDYAM-KR-09-0012345", "udyam_category": "micro", "udyam_date": "2023-06-01",
    "owner_phone": "+910000000001", "language": "kn",
}
VEHICLES = [
    {"vehicle_no": "KA25AB1234", "owned_from": "2021-03-10"},
    {"vehicle_no": "KA25AC5678", "owned_from": "2022-07-22"},
    {"vehicle_no": "KA63D9012", "owned_from": "2023-01-15"},
    {"vehicle_no": "KA63E3456", "owned_from": "2024-11-02"},
]
DRIVERS = [
    {"name": "Basavaraj", "phone": "+919845000101", "language": "kn"},
    {"name": "Mahesh", "phone": "+919845000102", "language": "kn"},
    {"name": "Ravi Kumar", "phone": "+919845000103", "language": "hi"},
    {"name": "Imran", "phone": "+919845000104", "language": "hi"},
]

SHIPPERS = {
    "fmcg_distributor": {
        "name": "Malnad FMCG Distributors Pvt Ltd", "pan": "AABCM4821K", "tan": "BLRM04821K", "entity_type": "body_corporate",
        "industry": "fmcg", "contact_name": "Shwetha (Accounts)", "contact_phone": "+919900000201",
        "contact_language": "kn", "consignee": "Sri Lakshmi Agencies",
        "contract": {"credit_days": 45, "rate_basis": "trip", "rates": {"Hubballi-Bengaluru": 3800000, "Hubballi-Belagavi": 1450000},
                     "free_time_hours": 4, "detention": {"per_day": 150000, "rounding": "ceil_day"},
                     "weight_tolerance_pct": None, "hamali_borne_by": "consignee", "agreed_transit_days": 2},
        "declaration": {"signed": "2026-04-02", "sent": "2026-04-03"},
        "routes": {"Hubballi-Bengaluru": 410, "Hubballi-Belagavi": 100},
        "goods": "FMCG goods (cartons)", "packages": 400, "kg": 9200, "invoice_value": 64000000,  # Rs 1,600 per carton
    },
    "cement_dealer": {
        "name": "Dharwad Cement Traders", "pan": "AAFFD7310Q", "tan": "BLRD07310Q", "entity_type": "partnership_firm",
        "industry": "cement", "contact_name": "Gupta ji (Accounts)", "contact_phone": "+919900000202",
        "contact_language": "hi", "consignee": "Dharwad Cement Traders, Hubballi depot",
        "contract": {"credit_days": 30, "rate_basis": "tonne", "rates": {"Bagalkot-Hubballi": 90000},
                     "free_time_hours": 6, "detention": None,  # no agreed detention terms
                     "weight_tolerance_pct": None, "hamali_borne_by": "consignee", "agreed_transit_days": 1},
        "declaration": {"signed": "2026-11-20", "sent": "2026-11-20"},  # AFTER the first payment of the year
        "routes": {"Bagalkot-Hubballi": 120},
        "goods": "Cement (50 kg bags)", "packages": 500, "kg": 25000, "invoice_value": 17500000,  # Rs 350 per bag, Rs 7/kg
    },
    "fertiliser_co": {
        "name": "Krishna Agro Fertilisers Ltd", "pan": "AAACK5512M", "tan": "BLRK05512M", "entity_type": "body_corporate",
        "industry": "fertiliser", "contact_name": "Mr. Nagaraj", "contact_phone": "+919900000203",
        "contact_language": "en", "consignee": "Krishna Agro depot, Davanagere",
        "contract": {"credit_days": 60, "rate_basis": "trip", "rates": {"Hubballi-Davanagere": 2100000},
                     "free_time_hours": 12,
                     "detention": {"scale": [{"from_day": 1, "to_day": 2, "per_day": 150000},
                                             {"from_day": 3, "to_day": 4, "per_day": 200000},
                                             {"from_day": 5, "per_day": 250000}], "rounding": "ceil_day"},
                     "weight_tolerance_pct": None, "hamali_borne_by": "consignee", "agreed_transit_days": 1},
        "declaration": {"signed": "2026-04-05", "sent": "2026-04-06"},
        "routes": {"Hubballi-Davanagere": 150},
        "goods": "Fertiliser (50 kg bags)", "packages": 400, "kg": 20000, "invoice_value": 12000000,  # Rs 300 per bag
    },
}

for _code, s in SHIPPERS.items():
    s["gstin"] = make_gstin("29", s["pan"])


@dataclass
class TripSpec:
    code: str
    shipper: str
    route: str
    fault: str
    day: date
    driver: int
    vehicle: int
    lr_no: str = ""
    pay_days: int = 30
    extras: dict = field(default_factory=dict)


def _d(m: int, d: int) -> date:
    return date(2026, m, d)


TRIPS: list[TripSpec] = [
    # clean
    TripSpec("T01", "fmcg_distributor", "Hubballi-Bengaluru", "clean", _d(10, 1), 0, 0, pay_days=33,
             extras={"packet": {"must_not_attach": ["declaration"]}}),  # no TDS dispute yet: plain bill
    TripSpec("T02", "fmcg_distributor", "Hubballi-Belagavi", "clean", _d(10, 3), 1, 1, pay_days=36),
    TripSpec("T03", "fmcg_distributor", "Hubballi-Bengaluru", "clean", _d(10, 6), 2, 2, pay_days=31),
    TripSpec("T04", "fmcg_distributor", "Hubballi-Belagavi", "clean", _d(10, 8), 3, 3, pay_days=40),
    TripSpec("T05", "cement_dealer", "Bagalkot-Hubballi", "clean", _d(10, 9), 0, 0, pay_days=22),
    TripSpec("T06", "cement_dealer", "Bagalkot-Hubballi", "clean", _d(10, 11), 1, 1, pay_days=25),
    TripSpec("T07", "fertiliser_co", "Hubballi-Davanagere", "clean_paid_late_msmed", _d(10, 12), 2, 2, pay_days=56),
    TripSpec("T08", "fertiliser_co", "Hubballi-Davanagere", "clean", _d(10, 14), 3, 3, pay_days=40),
    TripSpec("T09", "fertiliser_co", "Hubballi-Davanagere", "clean", _d(10, 15), 0, 0, pay_days=38),
    TripSpec("T10", "cement_dealer", "Bagalkot-Hubballi", "clean", _d(10, 17), 1, 1, pay_days=27),
    # POD missing stamp -> retake
    TripSpec("T11", "fmcg_distributor", "Hubballi-Bengaluru", "pod_missing_stamp", _d(10, 18), 2, 2, pay_days=34),
    TripSpec("T12", "fertiliser_co", "Hubballi-Davanagere", "pod_missing_stamp", _d(10, 19), 3, 3, pay_days=39),
    TripSpec("T13", "cement_dealer", "Bagalkot-Hubballi", "pod_missing_stamp", _d(10, 20), 0, 0, pay_days=24),
    # LR mismatch -> review
    TripSpec("T14", "fmcg_distributor", "Hubballi-Belagavi", "lr_mismatch", _d(10, 21), 1, 1),
    TripSpec("T15", "fertiliser_co", "Hubballi-Davanagere", "lr_mismatch", _d(10, 22), 2, 2),
    # detention
    TripSpec("T16", "fmcg_distributor", "Hubballi-Bengaluru", "unclaimed_detention", _d(10, 23), 3, 3, pay_days=35),
    TripSpec("T17", "fertiliser_co", "Hubballi-Davanagere", "detention_disallowed", _d(10, 24), 0, 0, pay_days=40),
    TripSpec("T18", "fmcg_distributor", "Hubballi-Bengaluru", "unclaimed_detention", _d(10, 26), 1, 1, pay_days=32),
    TripSpec("T19", "cement_dealer", "Bagalkot-Hubballi", "detention_no_terms", _d(10, 27), 2, 2, pay_days=26),
    # TDS
    TripSpec("T20", "fmcg_distributor", "Hubballi-Bengaluru", "tds_2pct_exempt", _d(10, 28), 3, 3, pay_days=36),
    TripSpec("T21", "fertiliser_co", "Hubballi-Davanagere", "tds_2pct_exempt", _d(10, 29), 0, 0, pay_days=41),
    TripSpec("T22", "fmcg_distributor", "Hubballi-Belagavi", "tds_2pct_exempt", _d(10, 30), 1, 1, pay_days=33),
    TripSpec("T23", "cement_dealer", "Bagalkot-Hubballi", "tds_wrong_rate_no_declaration", _d(11, 2), 2, 2, pay_days=23),
    # shortage
    TripSpec("T24", "fmcg_distributor", "Hubballi-Bengaluru", "shortage_pod_clean", _d(11, 3), 3, 3, pay_days=34),
    TripSpec("T25", "fertiliser_co", "Hubballi-Davanagere", "shortage_remark_kannada", _d(11, 4), 0, 0, pay_days=39),
    TripSpec("T26", "fmcg_distributor", "Hubballi-Belagavi", "shortage_pod_remark", _d(11, 5), 1, 1, pay_days=35),
    TripSpec("T27", "cement_dealer", "Bagalkot-Hubballi", "cement_shortage_within_tolerance", _d(11, 6), 2, 2, pay_days=24),
    # other
    TripSpec("T28", "fertiliser_co", "Hubballi-Davanagere", "cross_lr_adjustment", _d(11, 9), 3, 3, pay_days=40),
    TripSpec("T29", "fmcg_distributor", "Hubballi-Bengaluru", "unreadable_pod", _d(11, 10), 0, 0),
    TripSpec("T30", "cement_dealer", "Bagalkot-Hubballi", "unreadable_lr", _d(11, 12), 1, 1, pay_days=25),
    # more deduction types (Task 7)
    TripSpec("T31", "fmcg_distributor", "Hubballi-Belagavi", "hamali_deducted", _d(11, 14), 3, 2, pay_days=30),
    TripSpec("T32", "fmcg_distributor", "Hubballi-Bengaluru", "late_penalty_on_time", _d(11, 16), 0, 3, pay_days=31),
    TripSpec("T33", "fertiliser_co", "Hubballi-Davanagere", "late_penalty_over_freight", _d(11, 17), 1, 0, pay_days=38),
    TripSpec("T34", "fertiliser_co", "Hubballi-Davanagere", "neft_charges", _d(11, 18), 2, 1, pay_days=39),
    TripSpec("T35", "cement_dealer", "Bagalkot-Hubballi", "multi_line", _d(11, 19), 3, 2, pay_days=24),
    # bill tailoring: after T20 (TDS despite the declaration) and T17 (detention struck off)
    TripSpec("T36", "fmcg_distributor", "Hubballi-Bengaluru", "clean", _d(12, 8), 2, 0, pay_days=30,
             extras={"packet": {"must_attach": ["declaration"]}}),
    TripSpec("T37", "fertiliser_co", "Hubballi-Davanagere", "unclaimed_detention", _d(12, 9), 3, 1, pay_days=40,
             extras={"packet": {"must_attach": ["timestamp_sheet"],
                                # the gate pass arrives after the bill is drafted: the sheet sent must still list it
                                "sheet_lists": ["voice_note", "pod", "gate_pass"]}}),
    # honest miss (known limit)
    TripSpec("T38", "fmcg_distributor", "Hubballi-Belagavi", "faint_stamp", _d(11, 13), 2, 2, pay_days=34),
]
for i, spec in enumerate(TRIPS):
    spec.lr_no = str(4501 + i)


def t0(spec: TripSpec) -> datetime:
    return datetime(spec.day.year, spec.day.month, spec.day.day, 9, 0, tzinfo=IST)


def transit_hours(km: int) -> float:
    return round(km / 40 + 1, 1)  # ~40 km/h average plus loading


def freight(spec: TripSpec) -> int:
    s = SHIPPERS[spec.shipper]
    rate = s["contract"]["rates"][spec.route]
    return rate * s["kg"] // 1000 if s["contract"]["rate_basis"] == "tonne" else rate


def history_payments() -> list[dict]:
    """Six months of earlier payments per shipper (Apr-Sep 2026) so TDS thresholds are crossed and
    the relationship profile has history."""
    rows = []
    for code in SHIPPERS:
        f = {"fmcg_distributor": 3800000, "cement_dealer": 2250000, "fertiliser_co": 2100000}[code]
        days = {"fmcg_distributor": 38, "cement_dealer": 24, "fertiliser_co": 44}[code]
        for month in range(4, 10):
            for day in (8, 22):
                tds = f // 100 if code == "cement_dealer" else 0
                rows.append({"shipper": code, "paid_on": date(2026, month, day).isoformat(), "gross": f, "tds": tds,
                             "net": f - tds, "days_to_pay": days})
    return rows


def first_history_payment(code: str) -> date:
    return date(2026, 4, 8)


def unit_value(code: str) -> int:
    s = SHIPPERS[code]
    return s["invoice_value"] // s["packages"]


__all__ = ["OPERATOR", "VEHICLES", "DRIVERS", "SHIPPERS", "TRIPS", "TripSpec", "t0", "transit_hours", "freight",
           "history_payments", "unit_value", "timedelta"]
