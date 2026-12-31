"use client";

import { useEffect, useState } from "react";

const API = (process.env.NEXT_PUBLIC_ARES_API_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
export const MAX_RESYNC = 10;

type Picked = { id: string; canonical_name: string };

export default function Resync({ tripId, picked, childrenUnderTwo, running, onRemove, onClear, onStarted }: {
  tripId: string; picked: Picked[]; childrenUnderTwo: number; running: boolean;
  onRemove: (id: string) => void; onClear: () => void; onStarted: (jobId: string) => void;
}) {
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [onLap, setOnLap] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    fetch(API + "/api/providers/fast-flights/status", { credentials: "include" })
      .then(response => response.ok ? response.json() : { enabled: false })
      .then(body => { if (active) setEnabled(!!body.enabled); })
      .catch(() => { if (active) setEnabled(false); });
    return () => { active = false; };
  }, []);

  const start = async () => {
    setBusy(true); setError("");
    try {
      const lap = Math.min(onLap, childrenUnderTwo);
      const response = await fetch(API + "/api/trips/" + encodeURIComponent(tripId) + "/resync", {
        method: "POST", credentials: "include", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ destination_ids: picked.map(item => item.id), infants_on_lap: lap, infants_in_seat: childrenUnderTwo - lap }),
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : "Resync could not start.");
      onStarted(body.job_id);
    } catch (err) { setError((err as Error).message); }
    finally { setBusy(false); }
  };

  return <section className="panel resync">
    <div className="heading"><div><small>LIVE FARES</small><h2>Resync</h2></div><span>{picked.length} of {MAX_RESYNC} picked</span></div>
    <p className="muted">Tick up to {MAX_RESYNC} destinations below, then press Resync. Ares searches Google Flights for this trip&apos;s dates and travellers, then updates the fare, history, score, trip cost and alerts.</p>
    {enabled === false && <p className="message error">Live search is off. Set <code>ARES_FAST_FLIGHTS_ENABLED=true</code> on the backend to use Resync.</p>}
    {picked.length > 0 && <div className="resync-picked">{picked.map(item => <button key={item.id} onClick={() => onRemove(item.id)} aria-label={"Remove " + item.canonical_name}>{item.canonical_name} ×</button>)}</div>}
    {childrenUnderTwo > 0 && <label className="inline-field">Children under 2 on a lap <select value={onLap} onChange={event => setOnLap(Number(event.target.value))}>{Array.from({ length: childrenUnderTwo + 1 }, (_, n) => <option key={n} value={n}>{n} of {childrenUnderTwo}</option>)}</select></label>}
    <div className="actions">
      <button className="primary" onClick={() => void start()} disabled={!enabled || !picked.length || busy || running}>{running ? "Sync in progress…" : busy ? "Starting…" : "Resync live fares"}</button>
      {picked.length > 0 && <button onClick={onClear}>Clear</button>}
    </div>
    {error && <p className="message error">{error}</p>}
  </section>;
}
