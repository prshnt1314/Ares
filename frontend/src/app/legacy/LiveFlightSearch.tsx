"use client";

import { useEffect, useMemo, useState } from "react";

const API = (process.env.NEXT_PUBLIC_ARES_API_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
type Destination = { id: string; canonical_name: string; country_name?: string; airport_codes?: string[] };
type SearchResult = {
  trip_id: string; destination_id: string; destination_airport: string;
  provider: string; searched_at: string; result_count: number;
  skipped_unpriced?: number; skipped_unreadable?: number;
  status: string; note: string;
  items: Array<{
    itinerary_id: string; quoted_total: number | null; currency: string;
    airlines: string[]; stops: number | null; legs_stored: number;
    outbound_present: boolean; return_present: boolean; quote_scope: string;
  }>;
};

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(API + path, {
    ...init, credentials: "include",
    headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || "Live flight search failed.");
  return body as T;
}

export default function LiveFlightSearch({
  tripId, destinations, onSearchComplete,
}: {
  tripId: string;
  destinations: Destination[];
  onSearchComplete?: () => void;
}) {
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [destinationId, setDestinationId] = useState("");
  const [travelClass, setTravelClass] = useState("economy");
  const [maxResults, setMaxResults] = useState(10);
  const [infantsInSeat, setInfantsInSeat] = useState(0);
  const [infantsOnLap, setInfantsOnLap] = useState(0);
  const [childAges, setChildAges] = useState<number[]>([]);
  const underTwoCount = childAges.filter(age => Number.isInteger(age) && age >= 0 && age < 2).length;
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<SearchResult | null>(null);
  const available = useMemo(
    () => destinations.filter(x => (x.airport_codes || []).some(code => /^[A-Z]{3}$/i.test(code))),
    [destinations],
  );

  useEffect(() => {
    let active = true;
    request<{ enabled: boolean }>("/api/providers/fast-flights/status")
      .then(x => { if (active) setEnabled(x.enabled); })
      .catch(() => { if (active) setEnabled(false); });
    request<{ parties?: Array<{ child_ages?: number[] }> }>("/api/trips/" + encodeURIComponent(tripId))
      .then(x => { if (active) setChildAges(x.parties?.[0]?.child_ages || []); })
      .catch(() => { if (active) setChildAges([]); });
    return () => { active = false; };
  }, [tripId]);

  useEffect(() => {
    if (!available.some(x => x.id === destinationId)) {
      setDestinationId(available[0]?.id || "");
    }
  }, [available, destinationId]);

  const search = async () => {
    if (!tripId || !destinationId || !enabled || loading) return;
    setLoading(true); setError(""); setResult(null);
    try {
      const data = await request<SearchResult>(
        "/api/trips/" + encodeURIComponent(tripId) + "/live-flights",
        { method: "POST", body: JSON.stringify({
          destination_id: destinationId, travel_class: travelClass, max_results: maxResults,
          infants_in_seat: infantsInSeat, infants_on_lap: infantsOnLap,
        }) },
      );
      setResult(data);
      onSearchComplete?.();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setLoading(false);
    }
  };

  return <section className="panel live-flight-search">
    <div className="heading">
      <div><small>LIVE PROVIDER · FAST-FLIGHTS</small><h2>Search current flight options</h2></div>
      <span>{enabled === null ? "Checking provider…" : enabled ? "On-demand enabled" : "Disabled by backend"}</span>
    </div>
    <p className="muted">Search Google Flights for one destination using this trip's dates and saved traveller count. This is a separate live lookup, not the cached Travelpayouts fare feed.</p>
    {enabled === false && <p className="live-flight-hint">The provider is disabled. Set <code>ARES_FAST_FLIGHTS_ENABLED=true</code> in the backend environment and redeploy to enable live searches.</p>}
    <div className="live-flight-controls">
      <label>Destination
        <select value={destinationId} onChange={e => setDestinationId(e.target.value)} disabled={!available.length || loading}>
          {available.map(item => <option value={item.id} key={item.id}>{item.canonical_name}{item.country_name ? " · " + item.country_name : ""} ({item.airport_codes?.[0]})</option>)}
        </select>
      </label>
      <label>Cabin
        <select value={travelClass} onChange={e => setTravelClass(e.target.value)} disabled={loading}>
          <option value="economy">Economy</option><option value="premium_economy">Premium economy</option>
          <option value="business">Business</option><option value="first">First</option>
        </select>
      </label>
      <label>Maximum results
        <select value={maxResults} onChange={e => setMaxResults(Number(e.target.value))} disabled={loading}>
          <option value={5}>5</option><option value={10}>10</option><option value={20}>20</option>
        </select>
      </label>
      {underTwoCount > 0 && <>
        <label>Infants in own seat
          <select value={infantsInSeat} onChange={e => setInfantsInSeat(Number(e.target.value))} disabled={loading}>
            {Array.from({length: underTwoCount + 1}, (_, i) => <option value={i} key={i}>{i}</option>)}
          </select>
        </label>
        <label>Infants on adult lap
          <select value={infantsOnLap} onChange={e => setInfantsOnLap(Number(e.target.value))} disabled={loading}>
            {Array.from({length: underTwoCount + 1}, (_, i) => <option value={i} key={i}>{i}</option>)}
          </select>
        </label>
      </>}
      <button className="primary" type="button" onClick={() => void search()} disabled={!enabled || !destinationId || loading}>
        {loading ? "Searching Google Flights…" : "Search live flights"}
      </button>
    </div>
    {underTwoCount > 0 && <p className="live-flight-hint">This trip has {underTwoCount} traveller(s) under age 2. Select each infant's seat arrangement before searching; the saved child age is not used to guess lap versus seat.</p>}
    {!available.length && <p className="live-flight-hint">No trip destinations currently have a mapped airport code.</p>}
    {error && <p className="message error">{error}</p>}
    {result && <>
      <div className="live-flight-result-head">
        <strong>{result.result_count} result(s) returned</strong>
        <small>{result.destination_airport} · {new Date(result.searched_at).toLocaleString()}</small>
      </div>
      {result.items.length > 0 ? <div className="live-flight-results">
        {result.items.map((item, index) => <article key={item.itinerary_id}>
          <div><small>OPTION {index + 1} · WHOLE PARTY, ROUND TRIP</small><strong>{item.quoted_total == null ? "Price not provided" : new Intl.NumberFormat("en-IN", { style: "currency", currency: item.currency, maximumFractionDigits: 0 }).format(item.quoted_total)}</strong></div>
          <div><small>AIRLINES</small><span>{item.airlines.length ? item.airlines.join(", ") : "Not provided"}</span></div>
          <div><small>STOPS</small><span>{item.stops == null ? "Unknown" : item.stops}</span></div>
          <div><small>SCHEDULE</small><span>{item.outbound_present ? "Outbound" : "Outbound missing"} · {item.return_present ? "Return" : "Return missing"}</span></div>
        </article>)}
      </div> : <p className="live-flight-hint">Google Flights returned no priced options for this search. This is not proof that no flights operate on the route.</p>}
      {((result.skipped_unpriced || 0) + (result.skipped_unreadable || 0)) > 0 && <p className="live-flight-hint">{(result.skipped_unpriced || 0) + (result.skipped_unreadable || 0)} result(s) left out because the price or schedule could not be read.</p>}
      <p className="live-flight-disclaimer">{result.note}</p>
    </>}
  </section>;
}
