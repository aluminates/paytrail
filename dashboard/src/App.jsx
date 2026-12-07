import React, { useEffect, useRef, useState } from "react";
import { day, get, inr, inrShort, post, when } from "./api.js";

const SCREENS = ["Overview", "Trips", "Billing", "Recovery", "Approvals"];

// #/overview · #/trips · #/trip/16 · #/billing · #/recovery · #/approvals/12 · #/scorecard
function useRoute() {
  const parse = () => {
    const [screen = "overview", id] = window.location.hash.replace(/^#\/?/, "").split("/");
    return { screen: screen || "overview", id: id ? Number(id) : null };
  };
  const [route, setRoute] = useState(parse());
  useEffect(() => {
    const on = () => setRoute(parse());
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return route;
}

export const go = (screen, id) => { window.location.hash = `/${screen}${id ? `/${id}` : ""}`; };

function useData(path, deps = []) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const reload = () => (path ? get(path).then(setData).catch((e) => setError(String(e))) : null);
  useEffect(() => { reload(); }, deps);
  return [data, reload, error];
}

export default function App() {
  const route = useRoute();
  const [ov, reloadOv] = useData("/overview", [route.screen, route.id]);
  return (
    <div className="app">
      <header>
        <div className="brand">
          <b>Paytrail</b>
          <span className="sub">Receivables workspace · {ov?.operator || "…"}</span>
          {ov?.demo_mode && <span className="badge">Demo mode (mock WhatsApp)</span>}
        </div>
        <nav>{SCREENS.map((t) => (
          <button key={t} className={route.screen === t.toLowerCase() || (t === "Trips" && route.screen === "trip") ? "on" : ""}
            onClick={() => go(t.toLowerCase())}>{t}{t === "Approvals" && ov?.tiles.awaiting_approval.count ? ` (${ov.tiles.awaiting_approval.count})` : ""}</button>))}
        </nav>
      </header>
      <main>
        {route.screen === "overview" && <Overview ov={ov} />}
        {route.screen === "trips" && <Trips />}
        {route.screen === "trip" && route.id && <TripStory id={route.id} onChange={reloadOv} />}
        {route.screen === "billing" && <Billing />}
        {route.screen === "recovery" && <Recovery />}
        {route.screen === "approvals" && <Approvals selectedId={route.id} onChange={reloadOv} />}
        {route.screen === "scorecard" && <Scorecard />}
      </main>
      <footer><a href="#/scorecard">Proof: scorecard and run report</a></footer>
    </div>
  );
}

// ---------------------------------------------------------------------------------------------
// Overview
// ---------------------------------------------------------------------------------------------

function Overview({ ov }) {
  if (!ov) return <p className="muted">Loading…</p>;
  const t = ov.tiles;
  const open = (card) => (card.screen === "approvals" ? go("approvals", card.message_id)
    : card.trip_id ? go("trip", card.trip_id) : go(card.screen));
  return (
    <section>
      <h2 className="greeting">{ov.greeting}</h2>
      <div className="tiles">
        <Tile label="Outstanding" value={inrShort(t.outstanding.amount)} sub={t.outstanding.detail} onClick={() => go("billing")} />
        <Tile label="Awaiting approval" value={t.awaiting_approval.count} sub="drafts waiting for you" onClick={() => go("approvals")} />
        <Tile label="Pending PODs" value={t.pending_pods.count} sub="delivered, POD not yet OK" onClick={() => go("trips")} />
        <Tile label="Disputes to review" value={t.disputes.count} sub="open cases and deductions" onClick={() => go("recovery")} />
      </div>
      <h3>Needs your attention</h3>
      {ov.attention.length === 0 && <p className="muted">Nothing needs you right now.</p>}
      <div className="cards">{ov.attention.map((c, i) => (
        <div key={i} className="card">
          <div className="meta">{c.trip ? <>{c.trip} · LR {c.lr_no} · {c.route}</> : "General"}</div>
          <div>{c.text}</div>
          <button className="primary" onClick={() => open(c)}>{c.action}</button>
        </div>))}
      </div>
      <h3>Money</h3>
      <div className="tiles money">
        <Tile label="Paid this month" value={inrShort(ov.money.paid_this_month)} />
        <Tile label="Recovered so far" value={inrShort(ov.money.recovered)}
          sub={`${inr(ov.money.detention_claimed)} detention + ${inr(ov.money.deductions_won)} deductions won`} />
        <Tile label="At risk" value={inrShort(ov.money.at_risk)} sub="unpaid past the MSME 45 days" warn={ov.money.at_risk > 0} />
      </div>
      <h3>Recent activity</h3>
      <ul className="activity">{ov.activity.map((a, i) => (
        <li key={i}><a href={`#/trip/${a.trip_id}`}>{a.line}</a> <span className="muted">{when(a.ts)}</span></li>))}
      </ul>
    </section>
  );
}

function Tile({ label, value, sub, onClick, warn }) {
  return (
    <div className={`tile${onClick ? " click" : ""}${warn ? " warn" : ""}`} onClick={onClick}>
      <div className="meta">{label}</div>
      <div className="big">{value}</div>
      {sub && <div className="meta">{sub}</div>}
    </div>
  );
}

// ---------------------------------------------------------------------------------------------
// Trips
// ---------------------------------------------------------------------------------------------

const DOCS = { lr_image: "LR", ewb_image: "EWB", invoice_image: "Invoice", pod_image: "POD" };

function SubmitDoc({ tripId, trips, onDone }) {
  const [open, setOpen] = useState(false);
  const [trip, setTrip] = useState(tripId || "");
  const [type, setType] = useState("pod");
  const [samples] = useData(trip ? `/trips/${trip}/samples` : null, [trip]);
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const send = async (form) => {
    setBusy(true); setResult(null);
    try {
      const r = await fetch(`/api/trips/${trip}/submit`, { method: "POST", body: form });
      const body = await r.json();
      setResult(r.ok ? body : { note: body.detail || "Upload failed" });
      onDone?.();
    } finally { setBusy(false); }
  };
  const upload = (file) => { const f = new FormData(); f.append("doc_type", type); f.append("file", file); send(f); };
  const useSample = (smp) => { const f = new FormData(); f.append("doc_type", smp.doc_type); f.append("sample", smp.name); send(f); };
  if (!open) return <button className="primary" onClick={() => setOpen(true)}>Submit a document</button>;
  return (
    <div className="submit">
      <div className="row">
        {!tripId && <select value={trip} onChange={(e) => setTrip(e.target.value)}>
          <option value="">Pick a trip…</option>{trips?.map((t) => <option key={t.id} value={t.id}>LR {t.lr_no} · {t.route}</option>)}</select>}
        <select value={type} onChange={(e) => setType(e.target.value)}>
          <option value="pod">POD</option><option value="lr">LR</option><option value="invoice">Invoice</option><option value="eway_bill">E-way bill</option><option value="remittance">Payment advice</option></select>
        <label className="file">Upload a photo<input type="file" accept="image/*" disabled={!trip || busy} onChange={(e) => e.target.files[0] && upload(e.target.files[0])} /></label>
        <button onClick={() => setOpen(false)}>Close</button>
      </div>
      {trip && samples?.length > 0 && (
        <div className="row"><span className="meta">Use a sample:</span>
          {samples.map((smp) => <button key={smp.name} disabled={busy} onClick={() => useSample(smp)}>{smp.label}</button>)}</div>)}
      <div className="meta">Sent as a WhatsApp photo from this trip's driver (a payment advice, from the shipper).</div>
      {busy && <div className="meta">Reading…</div>}
      {result && <div className={result.demo_mode && !result.read_as || result.read_as === "unknown" ? "note-demo" : "note-ok"}>{result.note}</div>}
    </div>
  );
}

function Trips() {
  const [trips, reloadTrips] = useData("/trip-list");
  const [q, setQ] = useState("");
  const [stage, setStage] = useState("All");
  if (!trips) return <p className="muted">Loading…</p>;
  const stages = ["All", ...new Set(trips.map((t) => t.stage))];
  const shown = trips.filter((t) => (stage === "All" || t.stage === stage)
    && `${t.trip} ${t.lr_no} ${t.route} ${t.shipper}`.toLowerCase().includes(q.toLowerCase()));
  return (
    <section>
      <SubmitDoc trips={trips} onDone={reloadTrips} />
      <div className="row">
        <input className="search" placeholder="Search LR, route, shipper…" value={q} onChange={(e) => setQ(e.target.value)} />
        <select value={stage} onChange={(e) => setStage(e.target.value)}>{stages.map((s) => <option key={s}>{s}</option>)}</select>
      </div>
      <div className="list">{shown.map((t) => (
        <div key={t.id} className="item" onClick={() => go("trip", t.id)}>
          <div><b>LR {t.lr_no}</b> · {t.route} <span className={`chip ${t.stage.replace(/\W/g, "").toLowerCase()}`} title={t.state}>{t.stage}</span></div>
          <div className="meta">{t.trip} · {t.shipper} · {t.bill_total != null ? inr(t.bill_total) : "not billed"}
            {t.open_reviews > 0 && <> · <span className="err">{t.open_reviews} to review</span></>}</div>
          <div className="docs">{Object.entries(DOCS).map(([role, label]) => (
            <span key={role} className={t.documents.includes(role) ? "doc have" : "doc"}>{label}</span>))}</div>
        </div>))}
      </div>
    </section>
  );
}

// ---------------------------------------------------------------------------------------------
// Trip story
// ---------------------------------------------------------------------------------------------

const ICON = { done: "✓", waiting: "…", problem: "!" };

// A voice note: an MP3 copy first (OGG Opus doesn't play in every browser), the original as backup, then what it said.
function Voice({ v, label }) {
  return (
    <div className="voice">
      <audio controls preload="none">
        {v.mp3_url && <source src={v.mp3_url} />}
        <source src={v.media_url} />
      </audio>
      <div className="voice-text">
        {label && <b>{label} </b>}{v.intent && <span className="chip" title="intent read from the note">{v.intent.replace("_", " ")}</span>}
        {v.transcript && <div lang={v.language}>{v.transcript}</div>}
        {v.english && v.english !== v.transcript && <div className="gloss">English: {v.english}</div>}
      </div>
    </div>
  );
}

function Evidence({ e }) {
  if (!e) return null;
  if (e.kind === "voice" && e.media_url) return <Voice v={e} label={e.label} />;
  if (e.media_url && e.kind === "photo") {
    return <a className="ev" href={e.media_url} target="_blank"><img src={e.media_url} alt={e.label} loading="lazy" /> {e.label}</a>;
  }
  return <a className="ev" href={e.media_url || `/api/evidence/${e.id}`} target="_blank">{e.label}</a>;
}

function MessageView({ m }) {
  return (
    <div className="bubble small">
      <div className="meta">{m.to} ({m.language}) · {m.state.replace("_", " ")}{m.approved_by && <> · approved by {m.approved_by}</>}
        {m.sent_at && <> · sent {when(m.sent_at)}</>}</div>
      <pre>{m.text}</pre>
      {m.gloss_en && <div className="gloss">English: {m.gloss_en}</div>}
      {m.attachments?.length > 0 && <div className="meta">Attached: {m.attachments.map((a) => <Evidence key={a.id} e={a} />)}</div>}
      {m.reasons?.length > 0 && <div className="meta">Why: {m.reasons.join("; ")}</div>}
      {m.history?.length > 0 && <div className="meta">{m.history.map((h, i) => <div key={i}>· {h.note}</div>)}</div>}
    </div>
  );
}

function TripStory({ id, onChange }) {
  const [d, reload] = useData(`/trips/${id}/story`, [id]);
  if (!d) return <p className="muted">Loading…</p>;
  const t = d.trip;
  const claim = (billId) => post(`/bills/${billId}/claim-interest`)
    .then((r) => go("approvals", r.message_id)).catch((e) => alert(e.message));
  return (
    <section className="story">
      <a href="#/trips" className="muted">← Trips</a>
      <h2>LR {t.lr_no} · {t.route} <span className="chip" title={t.state}>{t.stage}</span></h2>
      <div className="meta">{t.trip} · {t.shipper} · {t.vehicle_no} · {t.goods}{t.driver && <> · driver {t.driver}</>}</div>
      <SubmitDoc tripId={t.id} onDone={() => { reload(); onChange?.(); }} />
      <ol className="steps">{d.steps.map((s, i) => (
        <li key={i} className={s.status}>
          <span className="icon">{ICON[s.status]}</span>
          <div className="body">
            <div className="title">{s.title} <span className="muted">{s.ts && when(s.ts)}</span></div>
            <StepBody s={s} onClaim={claim} />
          </div>
        </li>))}
      </ol>
      {d.reviews.filter((r) => r.status === "open").length > 0 && (
        <div className="reviews"><b>For your review</b>
          {d.reviews.filter((r) => r.status === "open").map((r) => <div key={r.id} title={`${r.reason}: ${r.detail}`}>· {r.text}</div>)}</div>)}
      <div className="next">
        <b>What happens next:</b> {d.next}
        {d.action && <button className="primary" onClick={() => (d.action.screen === "approvals" ? go("approvals", d.action.message_id) : reload())}>{d.action.label}</button>}
      </div>
    </section>
  );
}

function StepBody({ s, onClaim }) {
  if (s.key === "documents") return <div className="evs">{s.items.map((e) => <Evidence key={e.id} e={e} />)}</div>;
  if (s.key === "fields") {
    return (
      <table className="fields"><tbody>{s.items.map((f, i) => (
        <tr key={i}><td className="muted">{f.doc_label}</td><td>{f.name.replaceAll("_", " ")}</td><td><b>{f.value}</b></td>
          <td><a href={f.media_url} target="_blank" title={`document ${f.document_id}`}>source photo</a></td></tr>))}</tbody></table>
    );
  }
  if (s.key === "verified") {
    return <ul className="checks">{s.items.map((c, i) => <li key={i} className={c.ok ? "pass" : "fail"} title={c.rule_id}>{c.ok ? "✓" : "✗"} {c.text}</li>)}</ul>;
  }
  if (s.key === "retake" || s.key === "sent") return <>{s.messages.map((m) => <MessageView key={m.id} m={m} />)}</>;
  if (s.key === "bill") {
    const b = s.bill;
    return (
      <div>
        <div className="meta">{b.tax_mode} · {b.tax_note} · <a href={b.html_url} target="_blank">open the bill</a>
          {b.versions.length > 1 && <> · versions {b.versions.join(" → ")}</>}{b.hold_reason && <span className="err"> · held: {b.hold_reason}</span>}</div>
        <table className="fields"><tbody>{b.lines.map((l, i) => (
          <tr key={i}><td>{l.description}</td><td><b>{inr(l.amount)}</b></td><td>{l.evidence.map((e) => <Evidence key={e.id} e={e} />)}</td></tr>))}
          <tr><td><b>Total</b></td><td><b>{inr(b.total)}</b></td><td /></tr></tbody></table>
        {b.timestamp_sheet.length > 0 && <div className="meta">Detention timestamp sheet: {b.timestamp_sheet.map((e) => <Evidence key={e.id} e={e} />)}</div>}
      </div>
    );
  }
  if (s.key === "payment") {
    const p = s.payment;
    return (
      <div>
        <div>Gross {inr(p.gross)} · received {inr(p.net)}{p.days_to_pay != null && <> · after {p.days_to_pay} days</>}</div>
        {p.deductions.length > 0 && <ul>{p.deductions.map((d) => <li key={d.line} title={d.tag}>{d.line} · {d.label} · {inr(d.amount)} <span className="muted">(“{d.reason}”)</span></li>)}</ul>}
      </div>
    );
  }
  if (s.key === "recovery") {
    return (
      <div>
        <ul>{s.items.map((d) => (
          <li key={d.line} title={`${d.tag} · ${d.verdict}`}>{d.line} · {d.sentence}
            {d.tag === "MSMED_INTEREST_OMITTED" && <button onClick={() => onClaim(d.bill_id)}>Claim interest</button>}</li>))}</ul>
        {s.messages.map((m) => <MessageView key={m.id} m={m} />)}
        {s.replies.map((r, i) => <div key={i} className="bubble small in"><div className="meta">Shipper replied · {when(r.ts)}</div>{r.text}</div>)}
        {s.cases.map((c) => <div key={c.id} className="meta">Case #{c.id}: {c.stage} · {inr(c.amount)} · {c.status}</div>)}
      </div>
    );
  }
  return null;
}

// ---------------------------------------------------------------------------------------------
// Billing
// ---------------------------------------------------------------------------------------------

function billStatus(b) {
  if (b.status === "draft" && b.message_state === "awaiting_approval") return "awaiting approval";
  if (b.status === "submitted") return "sent";
  return b.status;
}

function Billing() {
  const [bills, reload] = useData("/bills");
  const [open, setOpen] = useState(null);
  if (!bills) return <p className="muted">Loading…</p>;
  return (
    <section>
      <div className="list">{[...bills].reverse().map((b) => (
        <div key={b.id} className="item">
          <div onClick={() => setOpen(open === b.id ? null : b.id)}>
            <b>{b.bill_no}</b> · LR {b.lr_no} · {b.shipper} · <b>{inr(b.total)}</b> <span className="chip">{billStatus(b)}</span>
            <div className="meta">{b.tax_mode}{b.gst > 0 && <> · GST {inr(b.gst)}</>} · {day(b.date)}
              {b.reasons?.length > 0 && <> · attached because: {b.reasons.join("; ")}</>}</div>
            <div className="meta">{b.attachments?.map((a) => <a key={a.id} className="ev" href={a.media_url || `/api/evidence/${a.id}`} target="_blank">{a.label}</a>)}</div>
          </div>
          {b.tax_mode?.startsWith("FCM") && <label className="meta"><input type="checkbox" checked={b.gstr1_reported}
            onChange={(e) => post(`/bills/${b.id}/gstr1`, { reported: e.target.checked }).then(reload)} /> reported in GSTR-1</label>}
          {open === b.id && <iframe className="preview" src={`/api/bills/${b.id}/html`} title={b.bill_no} />}
        </div>))}
      </div>
    </section>
  );
}

// ---------------------------------------------------------------------------------------------
// Recovery
// ---------------------------------------------------------------------------------------------

function Recovery() {
  const [rows] = useData("/deductions");
  const [cases, reloadCases] = useData("/cases");
  if (!rows || !cases) return <p className="muted">Loading…</p>;
  const groups = {};
  rows.forEach((d) => { (groups[d.family_label || "Not yet classified"] ||= []).push(d); });
  const close = (id, status) => {
    const note = prompt(`Close case #${id} as ${status}? Note:`, "");
    if (note !== null) post(`/cases/${id}/close`, { status, note }).then(reloadCases).catch((e) => alert(e.message));
  };
  const claim = (billId) => post(`/bills/${billId}/claim-interest`).then((r) => go("approvals", r.message_id)).catch((e) => alert(e.message));
  const openCases = cases.filter((c) => c.status === "open");
  const closed = cases.filter((c) => c.status !== "open");
  return (
    <section>
      <h3>Disputes in progress</h3>
      {openCases.length === 0 && <p className="muted">No open disputes.</p>}
      <div className="list">{openCases.map((c) => (
        <div key={c.id} className="item">
          <div><a href={`#/trip/${c.trip_id}`}><b>LR {c.lr_no}</b></a> · {c.shipper} · <b>{inr(c.amount)}</b> <span className="chip" title={c.stage}>{c.stage_label}</span></div>
          {c.lines.map((l, i) => <div key={i} className="meta">· {l}</div>)}
          <div className="row"><button onClick={() => close(c.id, "paid")}>Mark paid</button><button onClick={() => close(c.id, "waived")}>Waive</button></div>
        </div>))}
      </div>
      <h3>Deductions by type</h3>
      {Object.entries(groups).map(([family, items]) => (
        <details key={family} open>
          <summary><b>{family}</b> · {items.length}</summary>
          {items.map((d) => (
            <div key={d.id} className="item" title={`${d.tag} (${d.confidence != null ? Math.round(d.confidence * 100) + "%" : "—"}) · ${d.rule_ids?.join(", ")}`}>
              <div><a href={`#/trip/${d.trip_id}`}>LR {d.lr_no}</a> · {d.line_ref} · payer wrote “{d.reason}” · {inr(d.amount)}</div>
              <div><b>{d.sentence}</b>
                {d.tag === "MSMED_INTEREST_OMITTED" && <button onClick={() => claim(d.bill_id)}>Claim interest</button>}</div>
              {d.reply_line && <div className="gloss">Reply ({d.reply_state}): {d.reply_line}</div>}
            </div>))}
        </details>))}
      <Form168 />
      {closed.length > 0 && (
        <>
          <h3>Closed</h3>
          <div className="list">{closed.map((c) => (
            <div key={c.id} className="item muted"><a href={`#/trip/${c.trip_id}`}>LR {c.lr_no}</a> · {c.shipper} · {inr(c.amount)} · {c.status}
              {c.closing && <> · {c.closing.event}</>}</div>))}</div>
        </>)}
    </section>
  );
}

function Form168() {
  const [data] = useData("/form168");
  if (!data) return null;
  if (!data.uploaded) return <p className="muted">Form 168: not uploaded yet.</p>;
  return (
    <>
      <h3>Form 168 check · uploaded {day(data.uploaded)}</h3>
      <table>
        <thead><tr><th>Payer</th><th>Quarter</th><th>TDS they cut</th><th>In Form 168</th><th>Missing</th><th>Status</th></tr></thead>
        <tbody>{data.rows.map((r) => (
          <tr key={r.tan + r.quarter}><td>{r.payer}</td><td>{r.quarter}</td><td>{inr(r.our_tds)}</td><td>{inr(r.form168_tds)}</td>
            <td>{inr(r.difference)}</td><td className={r.status === "shortfall" ? "contest" : ""}>{r.status === "shortfall" ? "short: following up" : r.status}</td></tr>))}</tbody>
      </table>
    </>
  );
}

// ---------------------------------------------------------------------------------------------
// Approvals + mock WhatsApp
// ---------------------------------------------------------------------------------------------

const QUEUES = { awaiting: "awaiting_approval", blocked: "blocked", sent: "sent", rejected: "rejected" };

function Approvals({ selectedId, onChange }) {
  const [queue, setQueue] = useState("awaiting");
  const [msgs, reload] = useData(`/messages?state=${QUEUES[queue]}`, [queue]);
  const [edit, setEdit] = useState(null);
  const [chats, reloadChats] = useData("/whatsapp");
  const [contact, setContact] = useState(null);
  const act = async (fn) => { try { await fn(); } catch (e) { alert(e.message); } reload(); reloadChats(); onChange?.(); };
  const list = msgs ? [...msgs].sort((a, b) => (b.guard_warning ? 1 : 0) - (a.guard_warning ? 1 : 0)) : [];
  const m = list.find((x) => x.id === selectedId) || list[0];
  const chat = chats?.find((c) => c.phone === (contact || m?.to)) || chats?.[0];
  return (
    <section className="approvals">
      <div className="queue">
        <div className="row">{Object.keys(QUEUES).map((q) => <button key={q} className={q === queue ? "on" : ""} onClick={() => setQueue(q)}>{q}</button>)}</div>
        {list.length === 0 && <p className="muted">Nothing here.</p>}
        {list.map((x) => (
          <div key={x.id} className={`qitem${m && x.id === m.id ? " sel" : ""}`} onClick={() => go("approvals", x.id)}>
            <div>{x.guard_warning && <span className="warn-dot" title="safety warning">⚠</span>} {x.purpose}</div>
            <div className="meta">{x.trip ? `LR ${x.lr_no}` : ""} · to {x.audience}{x.max_amount > 0 && <> · {inr(x.max_amount)}</>}</div>
          </div>))}
      </div>
      <div className="draft">
        {!m && <p className="muted">Select a draft.</p>}
        {m && (
          <>
            <div className="meta">{m.purpose} · {m.trip && <a href={`#/trip/${m.trip_id}`}>LR {m.lr_no} · {m.route}</a>} · to {m.audience} ({m.language})</div>
            <p className="agent-note">Drafted by the agent · sent only after your approval</p>
            {m.guard_warning && (
              <div className="warn-banner">
                <b>Safety check: {m.guard_warning.verdict}</b>
                {m.guard_warning.categories?.length > 0 && <> ({m.guard_warning.categories.join(", ")})</>}. {m.guard_warning.note}
                {m.state === "awaiting_approval" && (
                  <label className="ack">
                    <input type="checkbox" checked={!!m.guard_warning_ack}
                      onChange={() => !m.guard_warning_ack && act(() => post(`/messages/${m.id}/acknowledge-warning`, { by: "owner" }))} />
                    {" "}I have read the warning{m.guard_warning_ack ? ` (${m.guard_warning_ack})` : ""}
                  </label>)}
              </div>)}
            {edit === m.id
              ? <EditBox m={m} onCancel={() => setEdit(null)} onSave={(tpl) => { setEdit(null); act(() => post(`/messages/${m.id}/approve`, { by: "owner", edited_template: tpl })); }} />
              : <div className="bubble"><pre>{m.text || m.template}</pre>{m.gloss_en && m.gloss_en !== m.text && <div className="gloss">English: {m.gloss_en}</div>}</div>}
            {m.problems?.length > 0 && <div className="err">{m.problems.join("; ")}</div>}
            {m.tailoring?.length > 0 && <div className="meta">Attached because: {m.tailoring.join("; ")}</div>}
            {m.attachments?.length > 0 && (
              <div className="meta">Evidence: {m.attachments.map((a) => (
                <a key={a} className="ev" href={`/api/evidence/${a}`} target="_blank" onClick={() => post(`/messages/${m.id}/open-evidence`).then(reload)}>E{a}</a>))}
                {m.evidence_opened && <span className="muted"> · opened</span>}</div>)}
            {m.state === "awaiting_approval" && (
              <div className="row">
                <button className="ok" disabled={!!m.guard_warning && !m.guard_warning_ack}
                  title={m.guard_warning && !m.guard_warning_ack ? "Read the safety warning first" : ""}
                  onClick={() => act(() => post(`/messages/${m.id}/approve`, { by: "owner" }))}>Approve and send</button>
                <button onClick={() => setEdit(m.id)}>Edit</button>
                <button className="no" onClick={() => { const note = prompt("What should change?"); if (note) act(() => post(`/messages/${m.id}/reject`, { by: "owner", note })); }}>Reject</button>
              </div>)}
          </>)}
      </div>
      <Phone chats={chats} chat={chat} onPick={setContact} />
    </section>
  );
}

function EditBox({ m, onSave, onCancel }) {
  const [tpl, setTpl] = useState(m.template);
  return (
    <div className="bubble">
      <div className="meta">Edit the wording. Keep {"{{fact:…}}"} placeholders for numbers: typed digits are blocked.</div>
      <textarea value={tpl} onChange={(e) => setTpl(e.target.value)} rows={6} />
      <div className="row"><button className="ok" onClick={() => onSave(tpl)}>Save and send</button><button onClick={onCancel}>Cancel</button></div>
    </div>
  );
}

function Phone({ chats, chat, onPick }) {
  const screen = useRef(null);
  useEffect(() => { if (screen.current) screen.current.scrollTop = screen.current.scrollHeight; }, [chat]);
  if (!chats) return null;
  return (
    <div className="phone">
      <select value={chat?.phone || ""} onChange={(e) => onPick(e.target.value)}>
        {chats.map((c) => <option key={c.phone} value={c.phone}>{c.role}: {c.name}</option>)}
      </select>
      <div className="screen" ref={screen}>
        <div className="phone-head">{chat?.name}<div className="meta">{chat?.phone}</div></div>
        {chat?.messages.map((x, i) => (
          <div key={i} className={`wa ${x.dir === "out" ? "out" : "in"}`}>
            {x.kind === "image" && x.media_url ? <a href={x.media_url} target="_blank"><img className="wa-img" src={x.media_url} alt="photo" loading="lazy" /></a> : null}
            {x.kind === "document" ? <a href={x.media_url} target="_blank">📎 document</a> : null}
            {x.kind === "audio" && x.media_url ? <Voice v={x} /> : null}
            {x.text && x.kind !== "audio" && <div className="wa-text">{x.text}</div>}
            {x.attachments?.length > 0 && <div className="meta">📎 {x.attachments.length} attachment(s)</div>}
            {x.buttons && <div className="wa-buttons">{x.buttons.map((b) => <span key={b[0]}>{b[1]}</span>)}</div>}
            <div className="wa-ts">{when(x.ts)}</div>
          </div>))}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------------------------
// Scorecard (from the footer)
// ---------------------------------------------------------------------------------------------

function Scorecard() {
  const [card] = useData("/scorecard");
  const [run] = useData("/run-report");
  if (!card) return null;
  if (card.available === false) return <p className="muted">No scorecard yet. Run <code>make scorecard</code>.</p>;
  return (
    <section>
      <h3>Scorecard · {card.sie_mode} SIE · {card.llm_mode} LLM · knowledge {card.knowledge_version}</h3>
      <table><tbody>{Object.entries(card.summary).map(([k, v]) => <tr key={k}><td>{k.replaceAll("_", " ")}</td><td><b>{String(v)}</b></td></tr>)}</tbody></table>
      <h4>Misses</h4>
      <ul>{card.misses.map((m, i) => <li key={i}><b>{m.trip}</b> {m.what}: {m.detail} {m.would_catch && <i>({m.would_catch})</i>}</li>)}</ul>
      {run && <><h4>Run report</h4><pre>{JSON.stringify({ sie: { calls: run.sie.total_calls, failed: run.sie.failed, seconds: run.sie.seconds, per_trip: run.sie.calls_per_trip }, agents: { runs: run.claude.runs, tokens_in: run.claude.input_tokens, tokens_out: run.claude.output_tokens } }, null, 2)}</pre></>}
    </section>
  );
}
