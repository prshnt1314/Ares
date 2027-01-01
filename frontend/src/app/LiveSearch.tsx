"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";

export const MAX_RESYNC = 10;

export type Search = {
  outbound_date: string; return_date: string; adults: number; children: number;
  child_ages: number[]; infants_on_lap: number; trip_id?: string;
};
export type Dates = { outbound_date: string; return_date: string };

type Job = {
  id: string; status: string; progress_message?: string | null; error_message?: string | null;
  summary?: { provider_warnings?: { destination?: string; message?: string; error?: string }[] };
};
type Picked = { id: string; canonical_name: string };

const isRunning = (job: Job | null) => !!job && ["queued", "running"].includes(job.status);

function inDays(days: number) {
  return new Date(Date.now() + days * 86400000).toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });
}

export default function LiveSearch({ search, dates, picked, canPickMore, onPickMore, onRemove, onClear, onChanged }: {
  search: Search | null; dates: Dates | null; picked: Picked[]; canPickMore: (sameDates: boolean) => boolean;
  onPickMore: (sameDates: boolean) => void; onRemove: (id: string) => void; onClear: () => void; onChanged: () => Promise<void>;
}) {
  const [form, setForm] = useState({ outbound_date: inDays(30), return_date: inDays(37), adults: 2, children: 0, ages: "", onLap: 0 });
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [job, setJob] = useState<Job | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const filled = useRef(false);

  useEffect(() => {
    api<{ enabled: boolean }>("/api/providers/fast-flights/status").then(body => setEnabled(!!body.enabled)).catch(() => setEnabled(null));
  }, []);

  // Fill the form once: from the saved search, or else from the household profile.
  useEffect(() => {
    if (filled.current) return;
    filled.current = true;
    if (search) {
      setForm({ outbound_date: search.outbound_date, return_date: search.return_date, adults: search.adults, children: search.children, ages: search.child_ages.join(", "), onLap: search.infants_on_lap });
      return;
    }
    api<{ adults: number; children: number; child_ages: number[] }>("/api/traveller-profile")
      .then(profile => setForm(old => ({ ...old, adults: profile.adults, children: profile.children, ages: (profile.child_ages || []).join(", ") })))
      .catch(() => undefined);
  }, [search]);

  useEffect(() => { if (dates) setForm(old => ({ ...old, ...dates })); }, [dates]);

  // After a page reload, pick up a Resync that is still running, or show how the last one ended.
  const tripId = search?.trip_id;
  useEffect(() => {
    if (!tripId) return;
    let active = true;
    api<{ items: Job[] }>("/api/trips/" + tripId + "/sync-jobs?limit=1")
      .then(body => body.items[0] ? api<Job>("/api/sync-jobs/" + body.items[0].id) : null)
      .then(last => { if (active) setJob(old => isRunning(old) ? old : last); })
      .catch(() => undefined);
    return () => { active = false; };
  }, [tripId]);

  const running = isRunning(job);
  useEffect(() => {
    if (!job || !running) return;
    let asking = false;
    const timer = window.setInterval(async () => {
      if (asking) return;
      asking = true;
      try {
        const next = await api<Job>("/api/sync-jobs/" + job.id);
        setJob(next);
        if (!isRunning(next)) await onChanged();
      } catch { /* The next poll retries. */ } finally { asking = false; }
    }, 2000);
    return () => window.clearInterval(timer);
  }, [job?.id, running, onChanged]); // eslint-disable-line react-hooks/exhaustive-deps

  const ages = form.ages.split(",").map(value => value.trim()).filter(Boolean).map(Number);
  const babies = ages.filter(age => age < 2).length;

  const save = useCallback(() => api<Search>("/api/discover/search", "PUT", {
    outbound_date: form.outbound_date, return_date: form.return_date, adults: form.adults, children: form.children,
    child_ages: ages, infants_on_lap: Math.min(form.onLap, babies),
  }), [form]); // eslint-disable-line react-hooks/exhaustive-deps

  const run = async (resync: boolean) => {
    setBusy(true); setError(""); setNotice("");
    try {
      const saved = await save();
      if (resync) {
        const started = await api<{ job_id: string }>("/api/trips/" + saved.trip_id + "/resync", "POST", { destination_ids: picked.map(item => item.id) });
        setJob({ id: started.job_id, status: "queued", progress_message: "Waiting to start" });
        onClear();
      } else setNotice("Dates saved. Cards show stored fares for them; press Resync for live ones.");
      await onChanged();
    } catch (err) { setError((err as Error).message); }
    finally { setBusy(false); }
  };

  const sameDates = !!search && search.outbound_date === form.outbound_date && search.return_date === form.return_date;
  const problems = job?.summary?.provider_warnings || [];
  return <div className="live-search">
    <h3>Live fares from Google Flights</h3>
    <p className="muted">Choose dates and travellers, tick up to {MAX_RESYNC} destinations above, then press Resync. Each search takes a few seconds.</p>
    {enabled === false && <p className="message error">Live search is off. Set <code>ARES_FAST_FLIGHTS_ENABLED=true</code> on the backend to use Resync.</p>}
    <div className="tripform">
      <label>Departure<input type="date" value={form.outbound_date} min={inDays(0)} onChange={event => setForm({ ...form, outbound_date: event.target.value })} /></label>
      <label>Return<input type="date" value={form.return_date} min={form.outbound_date} onChange={event => setForm({ ...form, return_date: event.target.value })} /></label>
      <label>Adults<input type="number" min="1" max="9" value={form.adults} onChange={event => setForm({ ...form, adults: Number(event.target.value) })} /></label>
      <label>Children<input type="number" min="0" max="8" value={form.children} onChange={event => setForm({ ...form, children: Number(event.target.value) })} /></label>
      {form.children > 0 && <label>Child ages<input value={form.ages} placeholder="8, 2" onChange={event => setForm({ ...form, ages: event.target.value })} /></label>}
      {form.children > 0 && babies > 0 && <label>Under 2, on a lap<select value={Math.min(form.onLap, babies)} onChange={event => setForm({ ...form, onLap: Number(event.target.value) })}>{Array.from({ length: babies + 1 }, (_, count) => <option key={count} value={count}>{count} of {babies}</option>)}</select></label>}
    </div>
    {picked.length > 0 && <div className="resync-picked">{picked.map(item => <button key={item.id} onClick={() => onRemove(item.id)} aria-label={"Remove " + item.canonical_name}>{item.canonical_name} ×</button>)}</div>}
    <div className="actions">
      <button className="primary" onClick={() => void run(true)} disabled={!enabled || !picked.length || busy || running}>{running ? "Resync in progress…" : "Resync live fares (" + picked.length + ")"}</button>
      <button onClick={() => void run(false)} disabled={busy || running}>Save dates only</button>
      <button onClick={() => onPickMore(sameDates)} disabled={!canPickMore(sameDates) || running}>Pick {MAX_RESYNC} without a live fare</button>
      {picked.length > 0 && <button onClick={onClear}>Clear</button>}
    </div>
    {notice && <p className="message">{notice}</p>}
    {error && <p className="message error">{error}</p>}
    {job && <div className="refresh-status" role="status"><b>Resync {job.status.replaceAll("_", " ")}</b>
      {running && <p className="muted">{job.progress_message}</p>}
      {!running && problems.length > 0 && <ul>{problems.slice(0, 12).map((item, index) => <li key={index}>{item.destination ? item.destination + ": " : ""}{item.message || item.error || "No details given"}</li>)}</ul>}
      {!running && !problems.length && job.error_message && <p className="muted">{job.error_message}</p>}
    </div>}
  </div>;
}
