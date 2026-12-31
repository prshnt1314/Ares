"use client";

import { useCallback, useEffect, useState } from "react";

const API = (process.env.NEXT_PUBLIC_ARES_API_URL || "http://127.0.0.1:8000").replace(/\\/$/, "");

type Leg = { leg_type: string; leg_order: number; departure_airport?: string | null; arrival_airport?: string | null; departure_at?: string | null; arrival_at?: string | null; duration_minutes?: number | null; segments: Array<Record<string, unknown>> };
type Item = { itinerary_id: string; destination_id: string; destination: string; quoted_total: number; currency: string; stops: number | null; baggage: { status: string; evidence: Array<Record<string, unknown>>; evidence_status: string }; friction: { evidence_status: string; overnight_connection?: string; self_transfer?: boolean | string; airport_changes?: unknown[]; layovers?: Array<Record<string, unknown>> }; legs: Leg[]; evidence_completeness: string };
type Response = { items: Item[]; summary: { itineraries_assessed: number; baggage_reported: number; baggage_unknown: number; friction_partial_or_limited: number; overnight_unknown: number }; note: string };

async function loadEvidence(tripId: string): Promise<Response> {
  const response = await fetch(API + "/api/trips/" + encodeURIComponent(tripId) + "/journey-evidence", { credentials: "include" });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || "Journey evidence could not be loaded.");
  return body as Response;
}
function display(value: unknown): string {
  if (value == null || value === "") return "Not provided";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (Array.isArray(value)) return value.length ? value.map(String).join(", ") : "None reported";
  return String(value).replaceAll("_", " ");
}
function duration(value: number | null | undefined): string {
  if (value == null) return "Unknown";
  return Math.floor(value / 60) + "h " + (value % 60) + "m";
}

export default function JourneyEvidence({ tripId }: { tripId: string }) {
  const [data, setData] = useState<Response | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const refresh = useCallback(async () => {
    if (!tripId) return;
    setLoading(true); setError("");
    try { setData(await loadEvidence(tripId)); }
    catch (err) { setError((err as Error).message); }
    finally { setLoading(false); }
  }, [tripId]);
  useEffect(() => { void refresh(); }, [refresh]);

  return <section className="panel journey-evidence">
    <div className="heading"><div><small>PHASE 2 · F5 BAGGAGE & JOURNEY FRICTION</small><h2>Check the real journey, not just the fare</h2></div><button type="button" onClick={() => void refresh()} disabled={loading || !tripId}>{loading ? "Refreshing…" : "Refresh evidence"}</button></div>
    <p className="muted">Review baggage inclusions, connection risks and overnight layovers against saved itinerary evidence. Provider fields are not independently verified; missing details remain unknown.</p>
    {error && <p className="message error">{error}</p>}
    {loading && !data ? <p className="muted">Loading journey evidence…</p> : data && <>
      <div className="journey-summary">
        <article><small>ITINERARIES</small><strong>{data.summary.itineraries_assessed}</strong></article>
        <article><small>BAGGAGE REPORTED</small><strong>{data.summary.baggage_reported}</strong></article>
        <article><small>BAGGAGE UNKNOWN</small><strong>{data.summary.baggage_unknown}</strong></article>
        <article><small>OVERNIGHT UNKNOWN</small><strong>{data.summary.overnight_unknown}</strong></article>
      </div>
      {!data.items.length ? <div className="empty">No saved flight itineraries are available for this trip yet. This is missing evidence, not confirmation that flights or baggage are unavailable.</div> :
        <div className="journey-list">{data.items.map(item => <article key={item.itinerary_id}>
          <div className="journey-title"><div><b>{item.destination}</b><small>{item.stops == null ? "Stops unknown" : item.stops + " stop(s)"} · {item.currency} {Number(item.quoted_total).toLocaleString("en-IN")}</small></div><span>{item.evidence_completeness === "partial" ? "Partial evidence" : "Evidence unknown"}</span></div>
          <div className="journey-facts">
            <div><small>BAGGAGE</small><strong>{display(item.baggage.status)}</strong><p>{item.baggage.evidence.length ? item.baggage.evidence.map((x, i) => <span key={i}>{display(x)}</span>) : "No baggage details supplied by provider."}</p></div>
            <div><small>SELF-TRANSFER</small><strong>{display(item.friction.self_transfer)}</strong><small>OVERNIGHT CONNECTION</small><strong>{display(item.friction.overnight_connection)}</strong></div>
            <div><small>AIRPORT CHANGES</small><strong>{display(item.friction.airport_changes)}</strong><small>LAYOVERS</small><strong>{item.friction.layovers?.length ? item.friction.layovers.length + " reported" : "Not provided"}</strong></div>
          </div>
          {item.friction.layovers?.length ? <ul className="journey-layovers">{item.friction.layovers.map((layover, i) => <li key={i}>{display(layover)}</li>)}</ul> : null}
          {item.legs.length ? <div className="journey-legs">{item.legs.map((leg, i) => <div key={i}><b>{leg.leg_type} leg {leg.leg_order}</b><span>{display(leg.departure_airport)} → {display(leg.arrival_airport)}</span><span>{duration(leg.duration_minutes)}</span><small>{display(leg.departure_at)} → {display(leg.arrival_at)}</small></div>)}</div> : <p className="muted">Flight-leg schedule details are not stored for this itinerary.</p>}
          <small className="journey-evidence-status">Evidence: {display(item.friction.evidence_status)} · itinerary {item.itinerary_id}</small>
        </article>)}</div>}
      <p className="journey-disclaimer">{data.note}</p>
    </>}
  </section>;
}
