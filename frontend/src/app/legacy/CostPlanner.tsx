"use client";

import { useCallback, useEffect, useState } from "react";
import type { FormEvent } from "react";
import { age, missingText } from "./DestinationCard";

const API = (process.env.NEXT_PUBLIC_ARES_API_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
const CATEGORIES = [
  ["meals", "Meals", "mandatory"], ["local_transport", "Local transport", "mandatory"],
  ["transfers", "Airport transfers", "mandatory"], ["baggage", "Baggage add-ons", "mandatory"],
  ["visa", "Visa", "mandatory"], ["insurance", "Travel insurance", "mandatory"],
  ["taxes_fees", "Taxes and fees", "mandatory"], ["forex_fees", "Forex / card fees", "mandatory"],
  ["activities", "Activities and attractions", "discretionary"], ["other", "Other", "discretionary"],
] as const;

type Destination = { id: string; canonical_name: string };
type Component = { id: string; destination_id: string; category: string; scope: string; label: string; amount: number | null; currency: string; evidence_status: string; source_name?: string | null; source_url?: string | null; notes?: string | null };
type Rollup = {
  destination_id: string; components: Component[]; known_total: number | null; missing: string[];
  flight: { amount: number | null; status: string; age_hours: number | null; is_estimate: boolean };
  visa: { status: string; amount?: number; reason?: string };
  budget: { status: string; budget_inr: number | null; left_inr?: number; over_by_inr?: number };
};

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(API + path, { ...init, credentials: "include", headers: { "Content-Type": "application/json", ...(init?.headers || {}) } });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || "Cost component request failed.");
  return body as T;
}
function money(value: number | null | undefined, currency: string) {
  if (value == null) return "Not available";
  try { return new Intl.NumberFormat("en-IN", { style: "currency", currency, maximumFractionDigits: 0 }).format(value); }
  catch { return currency + " " + Math.round(value).toLocaleString("en-IN"); }
}

export default function CostPlanner({ tripId, destinations, refreshKey = 0 }: { tripId: string; destinations: Destination[]; refreshKey?: number }) {
  const [selected, setSelected] = useState("");
  const [currency, setCurrency] = useState("INR");
  const [category, setCategory] = useState("meals");
  const [scope, setScope] = useState("mandatory");
  const [label, setLabel] = useState("Estimated meals for full party");
  const [amount, setAmount] = useState("");
  const [evidence, setEvidence] = useState("user_estimate");
  const [sourceName, setSourceName] = useState("");
  const [sourceUrl, setSourceUrl] = useState("");
  const [notes, setNotes] = useState("");
  const [rollups, setRollups] = useState<Rollup[]>([]);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const load = useCallback(async () => {
    if (!tripId) return;
    setLoading(true);
    try {
      const result = await request<{ destination_rollups: Rollup[] }>("/api/trips/" + encodeURIComponent(tripId) + "/cost-components");
      setRollups(result.destination_rollups || []);
      setError("");
    } catch (err) { setError((err as Error).message); }
    finally { setLoading(false); }
  }, [tripId]);

  useEffect(() => { void load(); }, [load, refreshKey]);
  useEffect(() => {
    if (!selected && destinations.length) setSelected(destinations[0].id);
  }, [destinations, selected]);
  useEffect(() => {
    const item = CATEGORIES.find(x => x[0] === category);
    if (item) setScope(item[2]);
    setLabel(CATEGORIES.find(x => x[0] === category)?.[1] + " estimate for full party");
  }, [category]);

  const add = async (event: FormEvent) => {
    event.preventDefault();
    if (!selected) return;
    setSaving(true); setError(""); setNotice("");
    try {
      await request("/api/trips/" + encodeURIComponent(tripId) + "/cost-components", {
        method: "POST",
        body: JSON.stringify({
          destination_id: selected, category, scope, label: label.trim(),
          amount: evidence === "unknown" ? null : evidence === "not_applicable" ? 0 : Number(amount),
          currency: currency.toUpperCase(), evidence_status: evidence,
          source_name: sourceName.trim() || null, source_url: sourceUrl.trim() || null, notes: notes.trim() || null,
        }),
      });
      setAmount(""); setSourceName(""); setSourceUrl(""); setNotes("");
      setNotice("Cost component saved."); await load();
    } catch (err) { setError((err as Error).message); }
    finally { setSaving(false); }
  };

  const remove = async (id: string) => {
    try {
      await request("/api/trips/" + encodeURIComponent(tripId) + "/cost-components/" + encodeURIComponent(id), { method: "DELETE" });
      setNotice("Cost component removed."); await load();
    } catch (err) { setError((err as Error).message); }
  };

  const active = rollups.find(x => x.destination_id === selected);
  const components = active?.components || [];

  return <section className="panel cost-planner">
    <div className="heading"><div><small>TRIP COST</small><h2>What this trip will cost</h2></div><span>{rollups.reduce((n, x) => n + x.components.length, 0)} cost entries</span></div>
    <p className="muted">The flight and visa fees fill in by themselves. Add the other costs for the whole party. Missing costs are listed, never counted as zero.</p>
    {!destinations.length ? <div className="empty">Load destination data for this trip before adding cost components.</div> : <>
      <div className="actions"><label className="inline-field">Destination <select value={selected} onChange={e => setSelected(e.target.value)}>{destinations.map(d => <option key={d.id} value={d.id}>{d.canonical_name}</option>)}</select></label><label className="inline-field">Trip currency <input value={currency} maxLength={3} onChange={e => setCurrency(e.target.value.toUpperCase())}/></label></div>
      {active && <div className="cost-headlines">
        <article><small>FLIGHT FOR EVERYONE</small><strong>{active.flight.amount == null ? "No fare found yet" : money(active.flight.amount, currency)}</strong><span>{active.flight.amount == null ? "Use Resync to search live fares" : (active.flight.is_estimate ? "Estimate from a cached one-adult fare" : "Live fare for the whole party") + " · " + age(active.flight.age_hours)}</span></article>
        <article><small>KNOWN COST, HOTELS NOT INCLUDED</small><strong>{money(active.known_total, currency)}</strong><span>Visa: {active.visa.status === "not_needed" ? "not needed" : active.visa.status === "typed" ? "the amount you typed" : active.visa.status === "missing" ? "missing, " + active.visa.reason : money(active.visa.amount, currency) + " for everyone, at the adult fee"}</span><em>{active.missing.length ? "Missing: " + missingText(active.missing) : "Nothing missing except hotels"}</em></article>
        <article><small>BUDGET</small><strong>{active.budget.status === "left_before_hotels" ? money(active.budget.left_inr, "INR") + " left" : active.budget.status === "over_budget" ? money(active.budget.over_by_inr, "INR") + " over" : active.budget.status === "budget_not_set" ? "Not set" : active.budget.status === "no_fare_yet" ? "Needs a fare" : "Only for INR trips"}</strong><span>{active.budget.budget_inr ? "Of " + money(active.budget.budget_inr, "INR") + ", before hotels" : "Add budgets in Settings"}</span></article>
      </div>}
      <form className="cost-entry-form" onSubmit={add}>
        <label>Cost category<select value={category} onChange={e => setCategory(e.target.value)}>{CATEGORIES.map(x => <option key={x[0]} value={x[0]}>{x[1]}</option>)}</select></label>
        <label>Scope<select value={scope} onChange={e => setScope(e.target.value)}><option value="mandatory">Mandatory</option><option value="discretionary">Discretionary</option></select></label>
        <label>Description<input value={label} maxLength={160} onChange={e => setLabel(e.target.value)} required/></label>
        <label>Evidence<select value={evidence} onChange={e => setEvidence(e.target.value)}><option value="user_estimate">My estimate</option><option value="provider_observed">Provider observed</option><option value="official_source">Official source</option><option value="unknown">Unknown / not researched</option><option value="not_applicable">Not applicable (₹0)</option></select></label>
        <label>Full-party amount<input type="number" min="0" step="0.01" value={amount} onChange={e => setAmount(e.target.value)} disabled={evidence === "unknown" || evidence === "not_applicable"} required={evidence !== "unknown" && evidence !== "not_applicable"} placeholder={evidence === "unknown" ? "Unknown" : evidence === "not_applicable" ? "₹0" : "Enter amount"}/></label>
        <label>Source name<input value={sourceName} onChange={e => setSourceName(e.target.value)} placeholder="Provider / authority"/></label>
        <label className="cost-source-url">Source URL<input type="url" value={sourceUrl} onChange={e => setSourceUrl(e.target.value)} placeholder="https://…"/></label>
        <label className="cost-notes">Notes<input value={notes} onChange={e => setNotes(e.target.value)} placeholder="Assumptions, exclusions, per-day basis…"/></label>
        <button className="primary" type="submit" disabled={saving || !selected || !label.trim() || (evidence !== "unknown" && evidence !== "not_applicable" && amount === "") || (evidence === "official_source" && !sourceUrl.trim())}>{saving ? "Saving…" : "Add cost component"}</button>
      </form>
      {error && <p className="message error">{error}</p>}{notice && <p className="message">{notice}</p>}
      <div className="cost-component-list"><h3>Recorded components</h3>{loading ? <p className="muted">Loading saved costs…</p> : components.length ? components.map(item => <article key={item.id}><div><b>{item.label}</b><small>{item.category.replaceAll("_", " ")} · {item.scope} · {item.evidence_status.replaceAll("_", " ")}</small>{item.source_url && <a href={item.source_url} target="_blank" rel="noreferrer">Source evidence</a>}</div><strong>{item.amount == null ? "Unknown" : money(item.amount, item.currency)}</strong><button type="button" onClick={() => void remove(item.id)} aria-label={"Remove " + item.label}>Remove</button></article>) : <div className="empty">No cost components recorded for this destination yet.</div>}</div>
      <p className="cost-disclaimer">Amounts are full-party totals in the selected trip currency. The backend validates the trip currency. If the trip uses a currency other than the default INR, change the currency field before saving. Provider-observed and official-source labels describe the evidence you enter; ARES does not independently verify those claims.</p>
    </>}
  </section>;
}
