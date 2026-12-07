"""Loop 1: ask the driver to fix the POD before he leaves the unloading point."""

from __future__ import annotations

from sqlalchemy.orm import Session

from paytrail.agents import prompts
from paytrail.agents.runtime import AgentSpec, Tool, run
from paytrail.agents.schemas import DRIVER_MESSAGE
from paytrail.agents.tools import trip_tools
from paytrail.db import repositories as repo
from paytrail.db.models import Driver, Message, Operator, Trip
from paytrail.knowledge import Knowledge
from paytrail.outbox.outbox import create_draft
from paytrail.read.pii import PiiMap
from paytrail.read.sie_client import SIEGateway
from paytrail.verify import draft_check
from paytrail.verify.draft_check import fact

# Name who stamps and why: the receiver at the warehouse acknowledges the delivery on the POD.
MOCK_TEXT = {
    "kn": "ನಮಸ್ಕಾರ. LR {{fact:lr_no}} ರ ಡೆಲಿವರಿ ಪ್ರತಿ (POD) ಮೇಲೆ ಸ್ವೀಕೃತಿ ಸ್ಪಷ್ಟವಾಗಿಲ್ಲ. "
          "ದಯವಿಟ್ಟು ಗೋದಾಮಿನಲ್ಲಿ ಸರಕು ಸ್ವೀಕರಿಸಿದವರಿಗೆ ಅವರ ಕಂಪನಿಯ ಮುದ್ರೆ ಮತ್ತು ಸಹಿ ಹಾಕಲು ಕೇಳಿ, ನಂತರ ಹೊಸ ಫೋಟೋ ಕಳುಹಿಸಿ.",
    "hi": "नमस्ते। LR {{fact:lr_no}} की डिलीवरी कॉपी (POD) पर पावती साफ़ नहीं है। "
          "कृपया गोदाम पर माल लेने वाले से उनकी कंपनी की मुहर और हस्ताक्षर लगवाएँ, फिर नई फोटो भेजें।",
    "en": "Hello. The delivery copy (POD) for LR {{fact:lr_no}} does not show a clear acknowledgement. "
          "Please ask the receiver at the warehouse to put their company stamp and signature on it, then send a new photo.",
}


def run_pod_gate(session: Session, trip: Trip, k: Knowledge, gateway: SIEGateway, failures: list[str],
                 feedback: str | None = None) -> Message | None:
    operator = session.get(Operator, trip.operator_id)
    driver = session.get(Driver, trip.driver_id) if trip.driver_id else None
    language = driver.language if driver else "kn"
    max_retakes = int(k.agents["loops"]["pod_gate"]["max_retakes"])
    facts = {"lr_no": fact(trip.lr_no, "ref"), "retakes": fact(trip.pod_retakes, "text"),
             "max_retakes": fact(max_retakes, "text")}

    def judge(submission: dict) -> list[str]:
        return draft_check.check(submission.get("message_template", ""), facts, k)

    task = (f"Trip {trip.code}: the POD photo failed these checks: {'; '.join(failures)}. "
            f"This is retake {trip.pod_retakes} of {max_retakes}. Driver's language: {language}."
            f" Facts you may cite: {sorted(facts)}." + (f" Owner feedback on the last draft: {feedback}" if feedback else ""))
    spec = AgentSpec(
        loop="pod_gate", subject=f"trip:{trip.id}", system=prompts.system("pod_gate.md", operator.name),
        task=task, tools=trip_tools(session, trip),
        submit=Tool("submit_driver_message", "Submit the message for the driver (goes to the owner for approval).",
                    DRIVER_MESSAGE, judge),
        mock_plan=[("get_trip", {}), ("get_check_results", {})],
        mock_policy=lambda _: {"message_template": MOCK_TEXT.get(language, MOCK_TEXT["en"]), "language": language,
                               "escalate_to_owner": trip.pod_retakes > max_retakes, "reason": "; ".join(failures)},
    )
    pii = PiiMap()
    result = run(session, spec, k, pii)
    if result.submission is None:
        repo.open_review(session, f"trip:{trip.id}", "agent_failed", f"POD gate agent: {result.stopped}", trip.id)
        return None
    if result.submission.get("escalate_to_owner"):
        repo.open_review(session, f"trip:{trip.id}", "pod_escalation", result.submission.get("reason", ""), trip.id)
    return create_draft(session, k, gateway, audience="driver", to=driver.phone if driver else "", language=language,
                        template=result.submission["message_template"], facts=facts, loop="pod_gate",
                        trip_id=trip.id, agent_run_id=result.run_id, pii_reverse=pii.reverse)
