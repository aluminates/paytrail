"""Load data/seed/seed.json into the database (operator, fleet, shippers, contracts, declarations,
payment history, trip bookings)."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

from paytrail.db.models import ComplianceDoc, Contract, Driver, Evidence, Operator, Payment, Shipper, Trip, Vehicle
from paytrail.db.session import init_db, session_scope
from paytrail.settings import get_settings


def load(seed_path: Path, reset: bool = True) -> dict:
    seed = json.loads(seed_path.read_text(encoding="utf-8"))
    init_db(drop=reset)
    if reset:  # the mock WhatsApp log belongs to this database's conversations
        (get_settings().runs_dir / "whatsapp_outbox.jsonl").unlink(missing_ok=True)
    with session_scope() as s:
        op = seed["operator"]
        operator = Operator(name=op["name"], pan=op["pan"], gstin=op["gstin"], gta_registered=op["gta_registered"],
                            issues_lr=op["issues_lr"], forward_charge_option=op["forward_charge_option"],
                            annexure_v_filed_on=date.fromisoformat(op["annexure_v_filed_on"]) if op.get("annexure_v_filed_on") else None,
                            annexure_v_fy=op.get("annexure_v_fy"),
                            udyam_no=op["udyam_no"], udyam_category=op["udyam_category"],
                            udyam_date=date.fromisoformat(op["udyam_date"]), owner_phone=op["owner_phone"],
                            language=op["language"])
        s.add(operator)
        s.flush()
        for v in seed["vehicles"]:
            s.add(Vehicle(operator_id=operator.id, vehicle_no=v["vehicle_no"], owned_from=date.fromisoformat(v["owned_from"])))
        drivers = {}
        for d in seed["drivers"]:
            row = Driver(operator_id=operator.id, name=d["name"], phone=d["phone"], language=d["language"])
            s.add(row)
            drivers[d["phone"]] = row
        shippers = {}
        for code, sh in seed["shippers"].items():
            row = Shipper(operator_id=operator.id, code=code, name=sh["name"], gstin=sh["gstin"], entity_type=sh["entity_type"],
                          industry=sh["industry"], contact_name=sh["contact_name"], contact_phone=sh["contact_phone"],
                          contact_language=sh["contact_language"], tan=sh.get("tan"))
            s.add(row)
            s.flush()
            shippers[code] = row
            c = sh["contract"]
            s.add(Contract(shipper_id=row.id, valid_from=date(2026, 4, 1), credit_days=c["credit_days"],
                           rate_basis=c["rate_basis"], rates=c["rates"], free_time_hours=c["free_time_hours"],
                           detention=c["detention"], weight_tolerance_pct=c["weight_tolerance_pct"],
                           hamali_borne_by=c["hamali_borne_by"], agreed_transit_days=c["agreed_transit_days"],
                           penalty_clauses={}))
            decl = sh.get("declaration")
            if decl is None:  # this payer was never given a s.393(4) declaration
                continue
            ev = Evidence(trip_id=None, source="document", quoted_text=(
                f"Declaration under s.393(4) of the Income-tax Act, 2025 by {op['name']} (PAN {op['pan']}) for tax year "
                f"2026-27: business of plying goods carriages; owns {len(seed['vehicles'])} goods carriages "
                f"({', '.join(v['vehicle_no'] for v in seed['vehicles'])}); not more than ten at any time during the tax year."),
                data={"role": "declaration", "shipper": code})
            s.add(ev)
            s.flush()
            s.add(ComplianceDoc(operator_id=operator.id, shipper_id=row.id, kind="s393_4_declaration", tax_year="2026-27",
                                signed_date=date.fromisoformat(decl["signed"]), sent_date=date.fromisoformat(decl["sent"]),
                                data={"pan": op["pan"], "vehicle_count": len(seed["vehicles"])}, evidence_id=ev.id))
        s.add(ComplianceDoc(operator_id=operator.id, kind="udyam", data={"udyam_no": op["udyam_no"], "category": op["udyam_category"]}))
        s.add(ComplianceDoc(operator_id=operator.id, kind="ledger", data={}))
        for p in seed["history_payments"]:
            s.add(Payment(shipper_id=shippers[p["shipper"]].id, paid_on=date.fromisoformat(p["paid_on"]), gross=p["gross"],
                          tds=p["tds"], net=p["net"], days_to_pay=p["days_to_pay"], historical=True))
        s.flush()
        for t in seed["trips"]:
            s.add(Trip(operator_id=operator.id, code=t["code"], lr_no=t["lr_no"], vehicle_no=t["vehicle_no"],
                       driver_id=drivers[t["driver_phone"]].id, shipper_id=shippers[t["shipper"]].id, route=t["route"], from_state=t.get("from_state"),
                       distance_km=t["distance_km"], goods=t["goods"], packages=t["packages"],
                       dispatched_kg=t["dispatched_kg"], invoice_no=t["invoice_no"], invoice_value=t["invoice_value"],
                       eway_bill_no=t["eway_bill_no"], booked_at=datetime.fromisoformat(t["booked_at"]),
                       dispatched_at=datetime.fromisoformat(t["dispatched_at"]), state="booked"))
    return {"trips": len(seed["trips"]), "shippers": len(seed["shippers"])}
