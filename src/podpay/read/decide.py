"""Small-model classification with probabilities (GLiNER2.5 multi-Decide).

Questions: which deduction tag a remittance line is, what a shipper reply means, what a voice
note says happened, and (fallback) which document a photo is."""

from __future__ import annotations

from podpay.read.sie_client import SIEGateway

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


def deduction_tag(gateway: SIEGateway, reason_text: str) -> tuple[str | None, float, dict[str, float]]:
    """Tag a remittance deduction line. Criteria = playbook descriptions; signals help the mock."""
    tags = gateway.k.tags
    criteria = {tag: spec["description"] for tag, spec in tags.items()}
    keywords: dict[str, list[str]] = {}
    for tag, spec in tags.items():
        words: list[str] = []
        for lang_words in (spec.get("signals") or {}).values():
            words.extend(lang_words or [])
        keywords[tag] = words
    return classify(gateway, reason_text, "Which kind of deduction is this line on a freight payment advice?",
                    criteria, keywords)
