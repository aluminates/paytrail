"""The forward-charge world: Basava Logistics, a GST-registered GTA in Hubballi with 9 trucks that
opted for forward charge at 18% (Annexure V filed Feb 2026 for 2026-27). Two shippers: one in
Karnataka (CGST + SGST) and one in Maharashtra (IGST), plus an unregistered buyer whose goods are
loaded in Goa (place of supply = the loading point, IGST s.12(8)(b) -> IGST). Six trips.

Expected outcomes are plain arithmetic here, independent of the verifier. All names and numbers
are invented; GSTINs carry valid checksums.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from paytrail.verify.formats import make_gstin

OPERATOR = {
    "name": "Basava Logistics",
    "pan": "AAJFB6123P",  # 4th char F = firm -> 2% TDS class
    "gta_registered": True, "issues_lr": True, "forward_charge_option": "FCM18",
    "annexure_v_filed_on": "2026-02-15", "annexure_v_fy": "2026-27",
    "udyam_no": "UDYAM-KR-09-0098765", "udyam_category": "small", "udyam_date": "2021-08-01",
    "owner_phone": "+910000000002", "language": "kn",
}
OPERATOR["gstin"] = make_gstin("29", OPERATOR["pan"])
GST_RATE_PCT = 18  # FCM18 from 22 Sep 2025
TDS_PCT = 2  # firm PAN, no s.393(4) declaration given to these payers

VEHICLES = [{"vehicle_no": f"KA25F{1000 + i}", "owned_from": "2022-01-10"} for i in range(9)]
DRIVERS = [
    {"name": "Shivappa", "phone": "+919845000201", "language": "kn"},
    {"name": "Santosh", "phone": "+919845000202", "language": "hi"},
]

SHIPPERS = {
    "ka_steel": {
        "name": "Tumakuru Steel Fabricators Pvt Ltd", "pan": "AABCT7781H", "tan": "BLRT07781H", "state": "29",
        "entity_type": "body_corporate", "industry": "steel", "contact_name": "Prakash (Accounts)",
        "contact_phone": "+919900000301", "contact_language": "kn", "consignee": "Tumakuru Steel, Antharasanahalli",
        "contract": {"credit_days": 30, "rate_basis": "trip", "rates": {"Hubballi-Tumakuru": 5000000},
                     "free_time_hours": 4, "detention": None, "weight_tolerance_pct": None,
                     "hamali_borne_by": "consignee", "agreed_transit_days": 2},
        "routes": {"Hubballi-Tumakuru": 330},
        "goods": "Steel sections", "packages": 60, "kg": 15000, "invoice_value": 90000000,
    },
    "mh_sugar": {
        "name": "Kolhapur Sugar Mills Ltd", "pan": "AAACK3349R", "tan": "PNEK03349R", "state": "27",
        "entity_type": "body_corporate", "industry": "sugar", "contact_name": "Mr. Patil (Accounts)",
        "contact_phone": "+919900000302", "contact_language": "en", "consignee": "Kolhapur Sugar Mills, Kagal",
        "contract": {"credit_days": 30, "rate_basis": "trip", "rates": {"Hubballi-Kolhapur": 4000000},
                     "free_time_hours": 4, "detention": None, "weight_tolerance_pct": None,
                     "hamali_borne_by": "consignee", "agreed_transit_days": 2},
        "routes": {"Hubballi-Kolhapur": 200},
        "goods": "Packaging material", "packages": 300, "kg": 12000, "invoice_value": 30000000,
    },
    "goa_unregistered": {  # an individual furniture maker: no GSTIN, not liable to deduct TDS
        "name": "Fernandes Furniture Works", "pan": "ABCPF5521K", "tan": None, "state": "30", "registered": False,
        "entity_type": "individual", "industry": "furniture", "contact_name": "Mr. Fernandes",
        "contact_phone": "+919900000303", "contact_language": "en", "consignee": "Fernandes showroom, Hubballi",
        "contract": {"credit_days": 15, "rate_basis": "trip", "rates": {"Panaji-Hubballi": 3000000},
                     "free_time_hours": 4, "detention": None, "weight_tolerance_pct": None,
                     "hamali_borne_by": "consignee", "agreed_transit_days": 1},
        "routes": {"Panaji-Hubballi": 170},
        "goods": "Furniture", "packages": 40, "kg": 4000, "invoice_value": 40000000,
    },
}
ROUTE_STATE = {"Hubballi": "29", "Panaji": "30"}  # GST state code of each loading point
for _code, s in SHIPPERS.items():
    s["gstin"] = make_gstin(s["state"], s["pan"]) if s.get("registered", True) else None


@dataclass
class FcmTrip:
    code: str
    shipper: str
    route: str
    fault: str
    day: date
    driver: int
    vehicle: int
    lr_no: str
    pay_days: int = 20


TRIPS = [
    FcmTrip("F01", "ka_steel", "Hubballi-Tumakuru", "clean_intra_state", date(2026, 11, 2), 0, 0, "7101"),
    FcmTrip("F02", "mh_sugar", "Hubballi-Kolhapur", "clean_inter_state", date(2026, 11, 4), 1, 1, "7102"),
    FcmTrip("F03", "ka_steel", "Hubballi-Tumakuru", "tds_on_gst", date(2026, 11, 6), 0, 2, "7103"),
    FcmTrip("F04", "mh_sugar", "Hubballi-Kolhapur", "gst_withheld_not_filed", date(2026, 11, 9), 1, 3, "7104"),
    FcmTrip("F05", "ka_steel", "Hubballi-Tumakuru", "gst_withheld_filed", date(2026, 11, 11), 0, 4, "7105"),
    FcmTrip("F06", "goa_unregistered", "Panaji-Hubballi", "unregistered_loaded_in_goa", date(2026, 11, 12), 1, 5, "7106"),
]


def gst_heads(shipper: str, route: str, freight: int) -> dict[str, int]:
    """Independent of the system. Place of supply: a registered recipient's state, else the loading
    point's state. Same state as the supplier -> CGST + SGST at half the rate each; else IGST."""
    sh = SHIPPERS[shipper]
    place = sh["state"] if sh["gstin"] else ROUTE_STATE[route.split("-")[0]]
    if place == OPERATOR["gstin"][:2]:
        half = freight * GST_RATE_PCT // 200
        return {"cgst": half, "sgst": half}
    return {"igst": freight * GST_RATE_PCT // 100}
