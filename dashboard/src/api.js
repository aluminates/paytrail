export async function get(path) {
  const r = await fetch(`/api${path}`);
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return r.json();
}

export async function post(path, body = {}) {
  const r = await fetch(`/api${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!r.ok) throw new Error((await r.json()).detail || r.status);
  return r.json();
}

// ₹38,400 · ₹1,248.50 (Indian grouping)
export function inr(paise) {
  if (paise === null || paise === undefined) return "—";
  return "₹" + (paise / 100).toLocaleString("en-IN", { maximumFractionDigits: 2 });
}

// Compact: ₹4.82L / ₹1.2Cr above a lakh, else the full figure
export function inrShort(paise) {
  if (paise === null || paise === undefined) return "—";
  const r = paise / 100;
  if (Math.abs(r) >= 1e7) return `₹${(r / 1e7).toFixed(2).replace(/\.?0+$/, "")}Cr`;
  if (Math.abs(r) >= 1e5) return `₹${(r / 1e5).toFixed(2).replace(/\.?0+$/, "")}L`;
  return "₹" + Math.round(r).toLocaleString("en-IN");
}

export function when(ts) {
  if (!ts) return "";
  if (typeof ts === "string" && ts.length === 10) return day(ts);
  const d = new Date(ts);
  if (isNaN(d)) return String(ts);
  return d.toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

export function day(ts) {
  if (!ts) return "";
  const d = new Date(ts);
  return isNaN(d) ? String(ts) : d.toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
}
