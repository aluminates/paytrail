import React, { useEffect, useState } from "react";
import { get, inr, post } from "./api.js";

const TABS = ["Approvals", "Trips", "Deductions", "Deductions demo", "Reviews", "Scorecard"];

export default function App() {
  const [tab, setTab] = useState("Approvals");
  return (
    <div className="app">
      <header>
        <b>POD-to-Payment</b>
        <nav>{TABS.map((t) => <button key={t} className={t === tab ? "on" : ""} onClick={() => setTab(t)}>{t}</button>)}</nav>
      </header>
      <main>
        {tab === "Approvals" && <Approvals />}
        {tab === "Trips" && <Trips />}
        {tab === "Deductions" && <Deductions />}
        {tab === "Deductions demo" && <DeductionsDemo />}
        {tab === "Reviews" && <Reviews />}
        {tab === "Scorecard" && <Scorecard />}
      </main>
    </div>
  );
}

function useData(path, deps = []) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const reload = () => get(path).then(setData).catch((e) => setError(String(e)));
  useEffect(() => { reload(); }, deps);
  return [data, reload, error];
}

function Approvals() {
  const [state, setState] = useState("awaiting_approval");
  const [msgs, reload, error] = useData(`/messages?state=${state}`, [state]);
  const act = async (fn) => { try { await fn(); } catch (e) { alert(e.message); } reload(); };
  return (
    <section>
      <div className="row">
        {["awaiting_approval", "blocked", "sent", "rejected", "superseded"].map((s) => (
          <button key={s} className={s === state ? "on" : ""} onClick={() => setState(s)}>{s.replace("_", " ")}</button>
        ))}
      </div>
      {error && <p className="err">{error}</p>}
      {msgs && msgs.length === 0 && <p className="muted">Nothing here.</p>}
      {msgs && msgs.map((m) => (
        <div key={m.id} className={m.state === "superseded" ? "bubble superseded" : "bubble"}>
          <div className="meta">#{m.id} · {m.loop} → {m.audience} ({m.language}) · trip {m.trip_id ?? "—"}
            {m.max_amount > 0 && <> · up to {inr(m.max_amount)}</>}</div>
          {m.guard_warning && (
            <div className="warn-banner">
              <b>Safety check: {m.guard_warning.verdict}</b>
              {m.guard_warning.categories?.length > 0 && <> ({m.guard_warning.categories.join(", ")})</>}. {m.guard_warning.note}
              {m.state === "awaiting_approval" && (
                <label className="ack">
                  <input type="checkbox" checked={!!m.guard_warning_ack}
                    onChange={() => !m.guard_warning_ack && act(() => post(`/messages/${m.id}/acknowledge-warning`, { by: "owner" }))} />
                  {" "}I have read the warning{m.guard_warning_ack ? ` (${m.guard_warning_ack})` : ""}
                </label>
              )}
            </div>
          )}
          <pre>{m.text || m.template}</pre>
          {m.gloss_en && <div className="gloss">English: {m.gloss_en}</div>}
          {m.problems?.length > 0 && <div className="err">{m.problems.join("; ")}</div>}
          {m.tailoring?.length > 0 && <div className="meta">Attached because: {m.tailoring.join("; ")}</div>}
          {m.attachments?.length > 0 && (
            <div className="meta">Attachments: {m.attachments.map((a) => <a key={a} href={`/api/evidence/${a}`} target="_blank" onClick={() => post(`/messages/${m.id}/open-evidence`)}>E{a} </a>)}</div>
          )}
          {m.state === "awaiting_approval" && (
            <div className="row">
              <button className="ok" disabled={!!m.guard_warning && !m.guard_warning_ack}
                title={m.guard_warning && !m.guard_warning_ack ? "Read the safety warning first" : ""}
                onClick={() => act(() => post(`/messages/${m.id}/approve`, { by: "owner" }))}>Approve and send</button>
              <button onClick={() => act(() => post(`/messages/${m.id}/open-evidence`))}>Open evidence</button>
              <button className="no" onClick={() => { const note = prompt("What should change?"); if (note) act(() => post(`/messages/${m.id}/reject`, { by: "owner", note })); }}>Reject</button>
            </div>
          )}
        </div>
      ))}
    </section>
  );
}

function Trips() {
  const [trips] = useData("/trips");
  const [selected, setSelected] = useState(null);
  return (
    <section className="split">
      <table>
        <thead><tr><th>Trip</th><th>LR</th><th>Route</th><th>State</th><th>Bill</th><th>Reviews</th></tr></thead>
        <tbody>{trips && trips.map((t) => (
          <tr key={t.id} onClick={() => setSelected(t.id)} className={selected === t.id ? "sel" : ""}>
            <td>{t.code}</td><td>{t.lr_no}</td><td>{t.route}</td><td>{t.state}</td><td>{inr(t.bill_total)}</td><td>{t.open_reviews || ""}</td>
          </tr>))}</tbody>
      </table>
      {selected && <TripDetail id={selected} />}
    </section>
  );
}

function TripDetail({ id }) {
  const [d] = useData(`/trips/${id}`, [id]);
  const [bills, reloadBills] = useData("/bills", [id]);
  if (!d) return null;
  const bill = bills?.find((b) => b.trip_id === id);
  return (
    <div className="detail">
      <h3>{d.trip.code} · LR {d.trip.lr_no} · {d.trip.route}</h3>
      {bill && (
        <>
          <h4>Bill {bill.bill_no} ({bill.tax_mode}) · {inr(bill.total)} · {bill.status} <a href={`/api/bills/${bill.id}/html`} target="_blank">open</a>
            {bill.tax_mode?.startsWith("FCM") && <label className="muted"> · <input type="checkbox" checked={bill.gstr1_reported}
              onChange={(e) => post(`/bills/${bill.id}/gstr1`, { reported: e.target.checked }).then(reloadBills)} /> reported in GSTR-1</label>}</h4>
          <ul>{bill.lines.map((l, i) => <li key={i}>{l.description}: <b>{inr(l.amount)}</b> {l.evidence_ids.map((e) => <a key={e} href={`/api/evidence/${e}`} target="_blank"> E{e}</a>)}</li>)}</ul>
        </>
      )}
      <h4>Timeline</h4>
      <ul className="tl">{d.timeline.map((e, i) => <li key={i}><span className="muted">{new Date(e.ts).toLocaleString("en-IN")}</span> {e.type} <i>({e.source})</i>{e.data?.to && <> → {e.data.to}</>}</li>)}</ul>
      <h4>Evidence</h4>
      <ul>{d.evidence.map((e) => <li key={e.id}><a href={e.media ? `/api/media/${e.media}` : `/api/evidence/${e.id}`} target="_blank">E{e.id}</a> {e.role} · {e.quoted_text.slice(0, 90)}</li>)}</ul>
      <h4>Checks</h4>
      <ul>{d.checks.map((c, i) => <li key={i} className={c.outcome}>{c.outcome} · {c.detail} <i className="muted">[{c.rule_id}]</i></li>)}</ul>
    </div>
  );
}

function Form168() {
  const [data] = useData("/form168");
  if (!data || !data.uploaded) return <p className="muted">Form 168: not uploaded yet (the clerk uploads it from Uploads or /api/uploads).</p>;
  return (
    <>
      <h4>Form 168 reconciliation · uploaded {data.uploaded} {data.evidence_id && <a href={`/api/evidence/${data.evidence_id}`} target="_blank">E{data.evidence_id}</a>}</h4>
      <table>
        <thead><tr><th>Payer</th><th>Quarter</th><th>Our TDS</th><th>Form 168 TDS</th><th>Difference</th><th>Statement due</th><th>Status</th></tr></thead>
        <tbody>{data.rows.map((r) => (
          <tr key={r.tan + r.quarter}><td>{r.payer}</td><td>{r.quarter}</td><td>{inr(r.our_tds)}</td><td>{inr(r.form168_tds)}</td>
            <td>{inr(r.difference)}</td><td>{r.statement_due}</td><td className={r.status === "shortfall" ? "contest" : ""}>{r.status}</td></tr>))}</tbody>
      </table>
    </>
  );
}

function Cases() {
  const [cases, reload] = useData("/cases");
  const close = (id, status) => {
    const note = prompt(`Close case #${id} as ${status}? Note:`, "");
    if (note !== null) post(`/cases/${id}/close`, { status, note }).then(reload).catch((e) => alert(e.message));
  };
  if (!cases || cases.length === 0) return null;
  return (
    <>
      <h4>Cases</h4>
      <table>
        <thead><tr><th>#</th><th>Trip</th><th>Stage</th><th>Amount</th><th>Status</th><th>Closed by</th><th></th></tr></thead>
        <tbody>{cases.map((c) => (
          <tr key={c.id} className={c.status === "open" ? "" : "muted"}>
            <td>{c.id}</td><td>{c.trip_id}</td><td>{c.stage}</td><td>{inr(c.amount)}</td><td>{c.status}</td>
            <td>{c.closing ? `${c.closing.event}${c.closing.paid_on ? ` (${c.closing.paid_on}, UTR ${c.closing.utr})` : ""}${c.closing.note ? `: ${c.closing.note}` : ""}` : ""}</td>
            <td>{c.status === "open" && <><button onClick={() => close(c.id, "paid")}>Paid</button> <button onClick={() => close(c.id, "waived")}>Waive</button></>}</td>
          </tr>))}</tbody>
      </table>
    </>
  );
}

function Deductions() {
  const [rows] = useData("/deductions");
  return (
    <>
    <Form168 />
    <Cases />
    <table>
      <thead><tr><th>Trip</th><th>Line</th><th>Reason</th><th>Amount</th><th>Tag</th><th>Verdict</th><th>Contest</th><th>Legal basis</th></tr></thead>
      <tbody>{rows && rows.map((d) => (
        <tr key={d.id} title={d.checks.map((c) => `${c.outcome}: ${c.detail}`).join("\n")}>
          <td>{d.trip_id}</td><td>{d.line_ref}</td><td>{d.reason}</td><td>{inr(d.amount)}</td><td>{d.tag}</td>
          <td className={d.verdict}>{d.verdict || d.allowed?.[0]?.verdict}</td>
          <td>{d.tag === "MSMED_INTEREST_OMITTED"
            ? <>interest {inr(d.amount)} <button onClick={() => post(`/bills/${d.bill_id}/claim-interest`).then((r) => alert(`Interest notice drafted (#${r.message_id}): see Approvals`)).catch((e) => alert(e.message))}>Claim interest</button></>
            : inr(d.contest_amount)}</td><td className="muted">{d.rule_ids?.join(", ")}</td>
        </tr>))}</tbody>
    </table>
    </>
  );
}

function DeductionsDemo() {
  const [rows] = useData("/deductions");
  if (!rows) return null;
  const families = {};
  rows.forEach((d) => { (families[d.family || "unclassified"] ||= []).push(d); });
  return (
    <section>
      {Object.entries(families).map(([family, items]) => (
        <div key={family}>
          <h4>{family} · {items.length}</h4>
          {items.map((d) => (
            <div key={d.id} className="bubble">
              <div className="meta">trip {d.trip_id} · {d.line_ref} · payer wrote: <b>{d.reason}</b> · {inr(d.amount)}</div>
              <div>→ tag <b>{d.tag}</b> {d.confidence != null && <span className="muted">({Math.round(d.confidence * 100)}%)</span>}</div>
              <ul>{d.checks.map((c, i) => <li key={i} className={c.outcome === "fail" ? "contest" : ""}>{c.outcome}: {c.detail}</li>)}</ul>
              <div>→ verdict <b className={d.verdict}>{d.verdict || d.allowed?.[0]?.verdict}</b>
                {d.contest_amount > 0 && <> · requested back <b>{inr(d.contest_amount)}</b></>}
                {d.tag === "MSMED_INTEREST_OMITTED" && <> · interest {inr(d.amount)}</>}</div>
              {d.reply_line && <div className="gloss">Reply ({d.reply_state}): {d.reply_line}</div>}
            </div>))}
        </div>))}
    </section>
  );
}

function Reviews() {
  const [rows] = useData("/reviews");
  return (
    <table>
      <thead><tr><th>#</th><th>Trip</th><th>Reason</th><th>Detail</th><th>Status</th></tr></thead>
      <tbody>{rows && rows.map((r) => <tr key={r.id}><td>{r.id}</td><td>{r.trip_id}</td><td>{r.reason}</td><td>{r.detail}</td><td>{r.status}</td></tr>)}</tbody>
    </table>
  );
}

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
      {run && <><h4>Run report</h4><pre>{JSON.stringify({ sie: { calls: run.sie.total_calls, failed: run.sie.failed, seconds: run.sie.seconds, per_trip: run.sie.calls_per_trip }, claude: { runs: run.claude.runs, tokens_in: run.claude.input_tokens, tokens_out: run.claude.output_tokens } }, null, 2)}</pre></>}
    </section>
  );
}
