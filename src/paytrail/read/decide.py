"""Small-model classification with probabilities (GLiNER2.5 multi-Decide).

Questions: which deduction tag a remittance line is, what a shipper reply means, what a voice
note says happened, and (fallback) which document a photo is."""

from __future__ import annotations

from paytrail.read.sie_client import SIEGateway

DEDUCTION_CRITERIA = {
    "TDS_EXEMPT_DECLARED": "TDS despite valid transporter PAN declaration.",
    "TDS_WRONG_RATE": "Incorrect TDS rate or PAN-related rate.",
    "TDS_ON_GST": "TDS calculated on separately stated GST.",
    "TDS_BELOW_THRESHOLD": "TDS despite payment and annual thresholds not being crossed.",
    "TDS_VALID": "TDS correctly calculated.",
    "TDS_NOT_IN_168": "TDS missing or short in Form 168/AIS after due date.",
    "GST_WITHHELD_PENDING_FILING": "GST withheld pending GSTR-2B/GSTR-1 filing.",
    "GST_BILLED_BUT_RCM": "GST refused because payer claims reverse charge.",
    "GST_RATE_DISPUTE": "Dispute over applicable freight GST rate.",
    "SHORTAGE_POD_CLEAN": "Shortage deduction despite clean, signed and stamped POD.",
    "SHORTAGE_POD_REMARK": "Shortage deduction supported by a POD shortage remark.",
    "SHORTAGE_WITHIN_TOLERANCE": "Shortage within agreed weight-loss tolerance.",
    "DAMAGE_DEDUCTION": "Freight deducted for damaged goods.",
    "LATE_DELIVERY_PENALTY": "Penalty for late delivery.",
    "POD_LATE_SUBMISSION": "Penalty for late POD submission.",
    "DETENTION_DISALLOWED": "Detention charge removed or disallowed.",
    "UNAGREED_CHARGE": "Unagreed admin, documentation or miscellaneous charge.",
    "RATE_DIFFERENCE": "Paid freight rate below the agreed rate.",
    "ADVANCE_ADJUSTMENT": "Recovery of an earlier cash or diesel advance.",
    "SMALL_DIFFERENCE": "Small unexplained, rounding or bank-charge difference.",
    "UNEXPLAINED": "No clear deduction reason or uncertain classification.",
    "HAMALI_UNLOADING": "Loading or unloading labour deducted.",
    "POD_LOST_ORIGINAL": "Payment held because original POD is missing.",
    "INSURANCE_CLAIM_RECOVERY": "Insurance loss or damage claim recovered from freight.",
    "NON_PLACEMENT_PENALTY": "Penalty for failure or delay in vehicle placement.",
    "OVERLOAD_PENALTY": "Penalty for excess vehicle weight or overloading.",
    "GPS_NONCOMPLIANCE_PENALTY": "Penalty for GPS or tracking non-compliance.",
    "EWB_EXPIRY_FINE": "Fine recovered for expired e-way bill.",
    "CHALLAN_TOLL_RECOVERY": "Traffic challan or toll recovered from freight.",
    "BROKER_COMMISSION": "Broker, agent or munshiana commission deducted.",
    "PAYMENT_CHARGES": "NEFT, bank or payment-link charges deducted.",
    "CROSS_LR_ADJUSTMENT": "Deduction relating to a different LR or bill.",
    "DUPLICATE_PAYMENT_RECOVERY": "Recovery of an alleged duplicate payment.",
    "MSMED_INTEREST_OMITTED": "Delayed payment without applicable MSMED interest.",
}

VOICE_KEYWORDS = {
    "reached": ["reached", "arrived", "at the gate", "pahunch", "talupide", "gate pe"],
    "unloading_started": ["unloading started", "unloading start", "khali ho raha", "unload shuru", "iliside"],
    "released": ["released", "unloading done", "finished", "leaving", "nikal", "khali ho gaya", "mugiyitu"],
    "problem": ["short", "damage", "torn", "no stamp", "refuse", "breakdown", "problem"],
    "other": [],
}
REPLY_KEYWORDS = {
    "accepted": ["we will pay", "will release", "agreed", "accepted", "approved the claim", "processed the refund"],
    "partial": ["part", "partial", "half", "only"],
    "disputed": ["deduction is correct", "cannot", "not acceptable", "rejected", "as per policy"],
    "promised_date": ["by ", "next week", "on monday", "before"],
    "asks_document": ["send", "share", "copy of", "proof", "please provide"],
    "other": [],
}


def _rank(probabilities: dict[str, float]) -> tuple[str, float, float]:
    ranked = sorted(probabilities.items(), key=lambda kv: -kv[1])
    top, p1 = ranked[0]
    p2 = ranked[1][1] if len(ranked) > 1 else 0.0
    return top, p1, p1 - p2


def classify(gateway: SIEGateway, text: str, question: str, criteria: dict[str, str],
             keywords: dict[str, list[str]] | None = None) -> tuple[str | None, float, dict[str, float]]:
    """(label or None when unsure, top probability, all probabilities)."""
    probabilities = gateway.decide(text, question, criteria, keywords)
    top, p1, margin = _rank(probabilities)
    t = gateway.k.models["thresholds"]
    if p1 < t["min_decide_score"] or margin < t["min_decide_margin"]:
        return None, p1, probabilities
    return top, p1, probabilities


def voice_intent(gateway: SIEGateway, text: str) -> tuple[str | None, float]:
    criteria = gateway.k.extraction["voice_intents"]
    label, p, _ = classify(gateway, text, "What does the driver report in this message?", criteria, VOICE_KEYWORDS)
    return label, p


def reply_class(gateway: SIEGateway, text: str) -> tuple[str | None, float]:
    criteria = gateway.k.extraction["reply_classes"]
    label, p, _ = classify(gateway, text, "What does the payer say about the disputed freight deduction?",
                           criteria, REPLY_KEYWORDS)
    return label, p


def deduction_tag(gateway, reason_text):
    criteria_items = list(DEDUCTION_CRITERIA.items())
    batch_size = 6

    results = []

    for start in range(0, len(criteria_items), batch_size):
        batch = dict(criteria_items[start:start + batch_size])

        label, score, probabilities = classify(
            gateway,
            reason_text,
            "Which category best describes this freight deduction?",
            batch,
        )

        if label is not None:
            results.append((label, score))

    if not results:
        return None, 0.0, {}

    best_label, best_score = max(results, key=lambda item: item[1])

    return best_label, best_score, {
        label: score for label, score in results
    }
