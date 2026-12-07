"""Interactive driver for a recorded Paytrail demo. Start the stage first (`make demo-stage`), then:

  python -m sim.demo_driver                      # all steps; Enter before each send
  python -m sim.demo_driver --step retake        # one step (voice | retake | payment)
  python -m sim.demo_driver --auto               # dry run with fixed pauses (approves T11 itself)
  python -m sim.demo_driver --fallback-mock      # if a live call fails, switch the server to mock and retry
  python -m sim.demo_driver --reset              # re-stage (fresh seed + replay, T11 T16 T35 held)

Every event goes through the same webhook as a WhatsApp message (POST /webhook/mock) from the right driver or
shipper phone, with the trip's own caption and timestamp. Nothing here calls SIE or the LLM itself.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
GOLD = ROOT / "data" / "gold"
VOICE = ROOT / "data" / "real" / "voice"
SEED = ROOT / "data" / "seed" / "seed.json"
MIME = {".mp3": "audio/mpeg", ".ogg": "audio/ogg", ".wav": "audio/wav", ".m4a": "audio/mp4", ".jpg": "image/jpeg"}


class StepFailed(RuntimeError):
    pass


class Driver:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.http = httpx.Client(base_url=args.url, timeout=httpx.Timeout(args.timeout, connect=5))
        self.timings: list[tuple[str, float]] = []

    # --- plumbing -------------------------------------------------------------------------------

    def say(self, step: str, line: str, click: str | None = None) -> None:
        print(f"\n━━ {step} " + "━" * max(0, 70 - len(step)))
        print(f"  SAY: “{line}”")
        if click:
            print(f"  CLICK FIRST: {click}")

    def wait(self, prompt: str = "press Enter to send") -> None:
        if self.args.auto:
            time.sleep(self.args.pause)
            return
        try:
            input(f"  … {prompt} ")
        except EOFError:
            pass

    def get(self, path: str):
        r = self.http.get(f"/api{path}")
        r.raise_for_status()
        return r.json()

    def modes(self) -> dict:
        r = self.http.get("/api/demo/mode")
        if r.status_code == 404:
            sys.exit("The server has no demo controls. Start it with `make demo-stage` (sets DEMO_CONTROLS=true).")
        r.raise_for_status()
        return r.json()

    def trip_id(self, code: str) -> int:
        return next(t["id"] for t in self.get("/trip-list") if t["trip"] == code)

    def send(self, code: str, event: dict, media: Path | None = None) -> float:
        """One WhatsApp event through the webhook; returns seconds (processing runs inside the request)."""
        folder = GOLD / "trips" / code
        payload = {"id": f"wamid.demo.{code}.{uuid.uuid4().hex[:10]}", "from": event["from"], "type": event["type"],
                   "ts": event["at"]}
        if event["type"] == "text":
            payload["text"] = event["text"]
        else:
            path = media or folder / event["file"]
            payload.update(media_b64=base64.b64encode(path.read_bytes()).decode(), filename=path.name,
                           mime=MIME.get(path.suffix.lower(), event.get("mime")), text=event.get("caption"))
        started = time.perf_counter()
        try:
            r = self.http.post("/webhook/mock", json=payload)
            r.raise_for_status()
        except httpx.TimeoutException as e:
            raise StepFailed(f"the server took longer than {self.args.timeout:.0f}s ({type(e).__name__})") from e
        except httpx.HTTPError as e:
            detail = getattr(getattr(e, "response", None), "text", "")[:300]
            raise StepFailed(f"the webhook call failed: {e} {detail}") from e
        return time.perf_counter() - started

    def run(self, name: str, fn) -> None:
        """A step, with one retry on mock when --fallback-mock is set and the server is live."""
        started = time.perf_counter()
        try:
            fn()
        except StepFailed as e:
            live = self.modes()["sie_mode"] == "live" or self.modes()["llm_mode"] == "live"
            if self.args.fallback_mock and live:
                print(f"  ✗ {e}\n  → falling back to mock modes and retrying this step once")
                self.http.post("/api/demo/mode", json={"sie_mode": "mock", "llm_mode": "mock"}).raise_for_status()
                try:
                    fn()
                except StepFailed as e2:
                    self.fail(name, e2)
                    return
            else:
                self.fail(name, e)
                return
        self.timings.append((name, time.perf_counter() - started))

    def fail(self, name: str, error: Exception) -> None:
        print(f"  ✗ {name} failed: {error}")
        print(f"    retry: python -m sim.demo_driver --step {name}"
              + ("" if self.args.fallback_mock else " --fallback-mock"))
        print("    or start clean: python -m sim.demo_driver --reset")
        self.timings.append((f"{name} (FAILED)", 0.0))

    # --- steps ----------------------------------------------------------------------------------

    def step_voice(self) -> None:
        """a. T16: the driver's real voice note says he has reached; then the rest of the trip up to the bill."""
        from sim.timelapse import staged_rest

        rest = staged_rest(GOLD, "T16")
        note, more = rest[0], [e for e in rest[1:] if e.get("file") != "remittance.jpg"]
        language = driver_language(note["from"])
        recording = pick_recording("reached", language, self.args.wa)
        self.say("a · T16 voice note", "Imran has reached the warehouse. He sends a voice note in Hindi, like every "
                 "driver does. Paytrail hears it, translates it and logs the arrival time for detention.",
                 "Trips → LR 4516")
        print(f"  sending {recording.name if recording else note['file']} from {note['from']} ({language}) at {note['at']}")
        self.wait()
        seconds = self.send("T16", note, recording)
        tid = self.trip_id("T16")
        story = self.get(f"/trips/{tid}/story")
        sha = hashlib.sha256((recording or GOLD / "trips" / "T16" / note["file"]).read_bytes()).hexdigest()
        voice = next((e for s in story["steps"] if s["key"] == "documents" for e in s["items"]
                      if e["kind"] == "voice" and sha in (e.get("media_url") or "")), None)
        if voice is None:
            raise StepFailed("the voice note was not stored as evidence (check the server log)")
        print(f"  ✓ {seconds:.1f}s · transcript: {voice['transcript'] or '—'}")
        print(f"    English: {voice['english'] or '—'}")
        print(f"    intent: {voice['intent'] or 'none'}")
        if voice["intent"] != "reached":
            raise StepFailed(f"the intent was {voice['intent']!r}, not 'reached' (speech or translation missed it)")
        print(f"  sending the rest of T16 ({len(more)} messages: released, POD, gate pass) so the bill is drafted …")
        released = pick_recording("released", language, self.args.wa, quiet=True)  # a real note, if recorded
        total = sum(self.send("T16", e, released if e["type"] == "audio" else None) for e in more)
        bill = next((s["bill"] for s in self.get(f"/trips/{tid}/story")["steps"] if s["key"] == "bill"), None)
        if bill is None:
            raise StepFailed("the rest of T16 was sent but no bill was drafted (see the trip's review items)")
        detention = next((line["amount"] for line in bill["lines"] if line["description"].startswith("Detention")), 0)
        print(f"  ✓ {total:.1f}s · bill {bill['bill_no']} · total ₹{bill['total'] / 100:,.0f} · detention ₹{detention / 100:,.0f}")
        print("  NEXT: Trips → LR 4516: play the voice note; scroll to 'Bill generated' (detention evidence).")

    def step_retake(self) -> None:
        """b. T11: an unstamped POD → retake request → the presenter approves → the stamped retake → the bill."""
        from sim.timelapse import staged_rest

        first, retake = staged_rest(GOLD, "T11")[:2]
        self.say("b · T11 POD retake", "Ravi sends the POD photo before leaving the warehouse. There's no stamp. "
                 "Paytrail catches it while he's still there and drafts a retake request in Hindi.", "Overview")
        self.wait()
        seconds = self.send("T11", first)
        draft = next((m for m in self.get("/messages?state=awaiting_approval") if m.get("trip") == "T11"
                      and m["loop"] == "pod_gate"), None)
        if draft is None:
            blocked = [m for m in self.get("/messages?state=blocked") if m.get("trip") == "T11"]
            raise StepFailed("no retake request is waiting" + (f" (blocked: {blocked[0]['problems']})" if blocked else
                                                               " (was the stamp seen as present?)"))
        print(f"  ✓ {seconds:.1f}s · retake request #{draft['id']} waits for approval")
        print(f"    {draft['text']}")
        if draft.get("gloss_en") and draft["gloss_en"] != draft["text"]:
            print(f"    English: {draft['gloss_en']}")
        if draft.get("guard_warning"):
            print(f"    ⚠ safety warning: {draft['guard_warning']['note']} (tick it before approving)")
        print("  NEXT: open Approvals → 'POD retake request to the driver' (LR 4511) → Approve and send.")
        if self.args.auto:
            time.sleep(self.args.pause)
            if draft.get("guard_warning"):
                self.http.post(f"/api/messages/{draft['id']}/acknowledge-warning", json={"by": "dry-run"})
            self.http.post(f"/api/messages/{draft['id']}/approve", json={"by": "dry-run"}).raise_for_status()
        else:
            self.wait("approve it in the dashboard, then press Enter to send the stamped retake")
        sent = any(m["id"] == draft["id"] for m in self.get("/messages?state=sent"))
        print("  ✓ the driver has the request (see his phone in Approvals)" if sent
              else "  ! the request isn't approved yet; sending the retake anyway")
        self.say("b · T11 stamped retake", "Ravi gets the receiver's stamp and sends a new photo. It passes, and the "
                 "bill is drafted straight away.")
        self.wait()
        seconds = self.send("T11", retake)
        story = self.get(f"/trips/{self.trip_id('T11')}/story")
        bill = next((s["bill"] for s in story["steps"] if s["key"] == "bill"), None)
        if bill is None:
            raise StepFailed("the retake was sent but no bill was drafted (the retake may have failed a check)")
        print(f"  ✓ {seconds:.1f}s · retake passed · bill {bill['bill_no']} ₹{bill['total'] / 100:,.0f} waits for approval")
        print("  NEXT: Trips → LR 4511: 'Retake requested → retake passed', then the bill.")

    def step_payment(self) -> None:
        """c. T35: the cement dealer pays short with three deductions; Paytrail judges each and drafts one reply."""
        from sim.timelapse import staged_rest

        advice = staged_rest(GOLD, "T35")[0]
        self.say("c · T35 payment advice", "The cement dealer pays short, with three deductions. Paytrail checks each "
                 "one against the law and the contract, and drafts one reply: contest two, accept one.", "Recovery")
        self.wait()
        seconds = self.send("T35", advice)
        lines = [d for d in self.get("/deductions") if d.get("trip") == "T35"]
        if not lines:
            raise StepFailed("the payment advice was not read into deductions (see the review queue)")
        print(f"  ✓ {seconds:.1f}s · {len(lines)} deductions:")
        for d in lines:
            print(f"    {d['line_ref']} “{d['reason']}” → {d['sentence']}")
        reply = next((m for m in self.get("/messages?state=awaiting_approval") if m.get("trip") == "T35"), None)
        print(f"  {'✓ one reply waits for approval' if reply else '! no reply drafted yet'}")
        print("  NEXT: Recovery → Deductions by type; then Approvals → 'Reply about the deductions' (LR 4535).")


STEPS = {"voice": Driver.step_voice, "retake": Driver.step_retake, "payment": Driver.step_payment}
ALIASES = {"a": "voice", "b": "retake", "c": "payment"}


def driver_language(phone: str) -> str:
    seed = json.loads(SEED.read_text(encoding="utf-8"))
    return next((d["language"] for d in seed["drivers"] if d["phone"] == phone), "hi")


def pick_recording(base: str, language: str, whatsapp: bool, quiet: bool = False) -> Path | None:
    """reached_hi.mp3 (or the WhatsApp copy reached_wa_hi.ogg with --wa); None -> the gold synthetic note."""
    names = [f"{base}_wa_{language}.ogg", f"{base}_{language}.mp3"] if whatsapp else [f"{base}_{language}.mp3",
                                                                                      f"{base}_wa_{language}.ogg"]
    for name in names:
        if (VOICE / name).exists():
            return VOICE / name
    if not quiet:
        print(f"  ! no data/real/voice/{base}_{language}.* recording: sending the trip's synthetic note instead")
    return None


def reset(args: argparse.Namespace) -> None:
    env = {**os.environ, "SIE_MODE": "mock", "LLM_MODE": "mock", "INLINE_JOBS": "true", "WHATSAPP_PROVIDER": "mock",
           "DATABASE_URL": os.environ.get("DATABASE_URL", "sqlite:///./paytrail.db"), "MEDIA_BACKEND": "local"}
    print("re-staging: fresh seed, every trip replayed on mock, T11 T16 T35 stopped before their demo moments …", flush=True)
    subprocess.run([sys.executable, "scripts/voice_truth.py"], cwd=ROOT, env=env, check=True)
    subprocess.run([sys.executable, "-m", "sim.timelapse", "--stage"], cwd=ROOT, env=env, check=True)
    print("done. Reload the dashboard.")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--step", choices=[*STEPS, *ALIASES], help="run one step only")
    p.add_argument("--auto", action="store_true", help="no Enter: fixed pauses, and the T11 approval is done for you")
    p.add_argument("--pause", type=float, default=3.0, help="seconds between steps with --auto")
    p.add_argument("--reset", action="store_true", help="re-stage the demo and exit")
    p.add_argument("--fallback-mock", action="store_true", help="on a failed live call, switch the server to mock and retry")
    p.add_argument("--no-prewarm", action="store_true", help="skip waking the SIE models")
    p.add_argument("--wa", action="store_true", help="send the WhatsApp-style OGG copy of the voice note instead of the MP3")
    p.add_argument("--url", default="http://localhost:8000")
    p.add_argument("--timeout", type=float, default=300.0, help="seconds per webhook call before giving up")
    args = p.parse_args()
    if args.reset:
        reset(args)
        return
    d = Driver(args)
    try:
        m = d.modes()
    except httpx.HTTPError as e:
        sys.exit(f"No Paytrail server at {args.url} ({e}). Start it with `make demo-stage`.")
    print(f"Paytrail demo driver · server {args.url}")
    print(f"  modes: SIE {m['sie_mode']} · LLM {m['llm_mode']} ({m['llm_provider']}) · WhatsApp {m['whatsapp_provider']}")
    if m["sie_mode"] != "live" or m["llm_mode"] != "live":
        print("  (recording setup: SIE_MODE=live, LLM_MODE=live, LLM_PROVIDER=azure_openai in .env)")
    if not args.no_prewarm and m["sie_mode"] == "live":
        print("\npre-warming the SIE models (cold starts happen here, not on camera) …")
        try:
            warm = d.http.post("/api/demo/prewarm", timeout=900).json()
            for c in warm["calls"]:
                print(f"  {'✓' if c['ok'] else '✗'} {c['role']:9} {c['model']:40} {c['seconds']:6.1f}s {c['error'] or ''}")
        except httpx.HTTPError as e:
            print(f"  ✗ pre-warm failed ({e}); continuing")
    names = [ALIASES.get(args.step, args.step)] if args.step else list(STEPS)
    for name in names:
        d.run(name, lambda name=name: STEPS[name](d))
    print("\ntimings:")
    for name, seconds in d.timings:
        print(f"  {name:18} {seconds:6.1f}s")


if __name__ == "__main__":
    main()
