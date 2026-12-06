"""The 5-step GST decision tree for a freight bill (knowledge rule gst.bill.decision_tree)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from podpay.domain.enums import TaxMode
from podpay.domain.money import Paise
from podpay.knowledge import Knowledge
from podpay.verify.gst import rate_for

EXEMPT_GOODS = ("agricultural produce", "milk", "salt", "food grain", "rice", "pulses", "flour",
                "organic manure", "newspaper", "relief material", "defence")


@dataclass
class TaxDecision:
    mode: TaxMode
    rate: float
    note: str
    rule_ids: list[str] = field(default_factory=list)
    flag_owner: bool = False

    def gst_on(self, subtotal: Paise) -> Paise:
        return int(round(subtotal * self.rate))


def decide(*, issues_lr: bool, forward_charge_option: str | None, recipient_entity: str, recipient_gstin: str | None,
           goods: str, freight: Paise, bill_date: date, k: Knowledge) -> TaxDecision:
    # 1. No LR -> not a GTA -> Entry 18 exempt
    if not issues_lr:
        return TaxDecision(TaxMode.EXEMPT, 0.0, "Road transport by a non-GTA (no consignment note): exempt.",
                           ["gst.non_gta.truck_owner_exempt"])
    # 2. Entry 21 exemptions
    rule = k.rule("gst.gta.exemptions")
    lowered = goods.lower()
    if any(word in lowered for word in EXEMPT_GOODS) and "fertili" not in lowered:
        return TaxDecision(TaxMode.EXEMPT, 0.0, f"GTA service for {goods}: exempt (Entry 21).", ["gst.gta.exemptions"])
    if freight <= int(rule["consignee_max_inr"]) * 100:
        return TaxDecision(TaxMode.EXEMPT, 0.0, "Freight within the single-consignee limit: exempt (Entry 21).", ["gst.gta.exemptions"])
    # 3. Forward charge option on file (Annexure V)
    if forward_charge_option in (TaxMode.FCM5, TaxMode.FCM18):
        mode = TaxMode(forward_charge_option)
        text = k.value("gst.gta.invoice_text", "forward_charge")
        return TaxDecision(mode, rate_for(mode, bill_date, k), text, ["gst.gta.forward_charge_option", "gst.gta.rates"])
    # 4. RCM recipient
    recipients = k.value("gst.gta.rcm_recipients", "recipients")
    is_rcm = recipient_entity in recipients or bool(recipient_gstin)
    if is_rcm:
        return TaxDecision(TaxMode.RCM5, 0.0,
                           "GST on this freight is payable by the recipient under reverse charge (5%). "
                           "The transporter is not registered under GST and has not opted for forward charge.",
                           ["gst.gta.rcm_recipients", "gst.gta.unregistered_documents"])
    # 5. Nobody can be charged GST: flag
    return TaxDecision(TaxMode.EXEMPT, 0.0, "Recipient is outside the reverse-charge list and no forward-charge option: "
                       "no GST collectable.", ["gst.bill.decision_tree"], flag_owner=True)
