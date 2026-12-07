# DEMO: recording the Paytrail demo

**Setup in `.env`:** `SIE_MODE=live`, `LLM_MODE=live`, `LLM_PROVIDER=azure_openai` (gpt-6-luna), `TLS_TRUST=system` on
the office laptop. Voice notes go in `data/real/voice/` (`reached_hi.mp3`; also `released_hi.mp3` if you have it).

## Commands

| Terminal | Command | What it does |
| --- | --- | --- |
| 1 | `make demo-stage` | Fresh seed. Replays every trip on mock, stopping T11 before its first POD, T16 before the "reached" voice note and T35 before the payment advice. Then serves http://localhost:8000 with the `.env` modes |
| 2 | `make demo-drive ARGS="--fallback-mock"` | Prints the modes, pre-warms the SIE models (cold starts happen here), then runs the three steps. Before each one it prints the line to say and waits for Enter |

Rehearse first with `make demo-drive ARGS="--auto"` (fixed pauses; it approves T11 itself), then `python -m sim.demo_driver --reset`
before recording. The rehearsal also fills the SIE cache, so the same photos and notes read instantly on camera.
Drafting (gpt-6-luna) isn't cached: allow 10–30 s per step, and up to 80 s for T35 on a slow call. Keep talking over the wait.

## Windows

The browser goes on the left (http://localhost:8000, Overview) and terminal 2 on the right, small. Keep terminal 1 hidden.

## Steps

| Step | Terminal 2 says | Click in the dashboard |
| --- | --- | --- |
| a · T16 voice note | the line to say, then Enter | **Trips → LR 4516**: play the voice note and point to its Hindi transcript, English and intent. Then scroll to **Bill generated**: the detention line shows its evidence (the voice note, the POD time and the gate pass) |
| b · T11 POD retake | Enter: the unstamped POD is sent | **Overview**: the retake card. **Approvals**: the Hindi request with its English gloss. **Approve and send**, and it appears on the driver's phone (right). Then Enter in terminal 2 |
| b · stamped retake | Enter: the stamped POD is sent | **Trips → LR 4511**: "Retake requested → retake passed", then the bill waiting for approval |
| c · T35 payment advice | Enter: the payment advice is sent | **Recovery**: wrong TDS → part contested; hamali → contested; NEFT → accepted. **Approvals**: one reply naming only the two contested lines |
| close | | Footer: **Proof: scorecard and run report**. Optionally show `make verify` |

You can also upload any document live: **Trips → Submit a document** (POD, LR, invoice, e-way bill or payment advice, or **Use a sample**).

## If something fails

- **A step prints ✗:** run it again with `python -m sim.demo_driver --step voice|retake|payment --fallback-mock`. With `--fallback-mock` the server switches to mock modes and retries once, so the step still lands.
- **The state is messy:** `python -m sim.demo_driver --reset`, then reload the browser.
- **Don't run `make scorecard` or `make demo` while recording:** they reset the same `paytrail.db`. If you did, run `--reset`.
- **The server is down:** in terminal 1, Ctrl+C and run `make demo-stage` again.
- **No network at all:** start with `SIE_MODE=mock LLM_MODE=mock make demo-stage`. Every step works on mock, and the real voice notes still show their transcripts (`data/real/voice/truth_index.json`).
- **T16's bill shows `-v2`:** live Whisper reads nothing from the synthetic "released" tone, so the bill is drafted at the POD without detention. When the gate pass arrives, Paytrail rebuilds it as v2 with ₹3,000 detention and tells the owner. That is a real feature (late evidence), so narrate it. Recording `released_hi.mp3` avoids it.
