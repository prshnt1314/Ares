"use client";

import { useEffect, useMemo, useState } from "react";

type FareDay = {
  date: string;
  status: "observed" | "unobserved";
  fare: null | {
    lowest_observed_price: number;
    currency: string;
    return_date?: string | null;
    stops?: number | null;
    provider_agent?: string | null;
    fare_found_at?: string | null;
    latest_retrieved_at?: string | null;
    actual?: boolean;
    observation_count: number;
  };
};

type CalendarResponse = {
  destination: string;
  destination_airport?: string | null;
  date_range: { from: string; to: string };
  query: { trip_duration_days: number; trip_class: number; currency: string };
  summary: { calendar_days: number; days_with_observations: number; days_without_observations: number; observation_count: number };
  route_coverage?: null | {
    provider: string;
    status: string;
    attempted_at: string;
    succeeded_at?: string | null;
    provider_row_count: number;
    error_message?: string | null;
    request_params_json?: string;
  };
  days: FareDay[];
  coverage_semantics: { unobserved: string; freshness: string };
};

const API = (process.env.NEXT_PUBLIC_ARES_API_URL || "http://127.0.0.1:8000").replace(/\/$/, "");

function dateKey(value: Date) {
  return [value.getFullYear(), String(value.getMonth() + 1).padStart(2, "0"), String(value.getDate()).padStart(2, "0")].join("-");
}
function price(value: number, currency: string) {
  try { return new Intl.NumberFormat("en-IN", { style: "currency", currency, maximumFractionDigits: 0 }).format(value); }
  catch { return currency + " " + Math.round(value).toLocaleString("en-IN"); }
}
function readableDate(value: string) {
  return new Date(value + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
}

export default function FareCalendar({ destinationId, destinationName }: { destinationId: string; destinationName: string }) {
  const [month, setMonth] = useState(() => new Date(new Date().getFullYear(), new Date().getMonth(), 1));
  const [duration, setDuration] = useState(7);
  const [tripClass, setTripClass] = useState(0);
  const [data, setData] = useState<CalendarResponse | null>(null);
  const [selectedDate, setSelectedDate] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const start = dateKey(month);
  const end = dateKey(new Date(month.getFullYear(), month.getMonth() + 1, 0));
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError("");
    fetch(API + "/api/destinations/" + encodeURIComponent(destinationId) + "/fare-calendar?from_date=" + start + "&to_date=" + end + "&trip_duration=" + duration + "&trip_class=" + tripClass + "&currency=INR", { cache: "no-store", signal: controller.signal })
      .then(async response => {
        const body = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(body.detail || "Could not load this fare calendar.");
        return body as CalendarResponse;
      })
      .then(body => { setData(body); setSelectedDate(old => body.days.some(day => day.date === old && day.status === "observed") ? old : ""); })
      .catch(err => { if (err.name !== "AbortError") setError(err.message || "Could not load this fare calendar."); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [destinationId, start, end, duration, tripClass]);

  const offset = new Date(month.getFullYear(), month.getMonth(), 1).getDay();
  const cells = useMemo(() => [...Array(offset).fill(null), ...(data?.days || [])], [offset, data]);
  const selected = data?.days.find(day => day.date === selectedDate && day.status === "observed");

  return (
    <section className="fare-calendar">
      <div className="calendar-heading">
        <div><small>OBSERVED FARE CALENDAR</small><h4>{destinationName}</h4></div>
        <div className="calendar-nav">
          <button aria-label="Previous month" onClick={() => setMonth(new Date(month.getFullYear(), month.getMonth() - 1, 1))}>‹</button>
          <b>{month.toLocaleDateString("en-IN", { month: "long", year: "numeric" })}</b>
          <button aria-label="Next month" onClick={() => setMonth(new Date(month.getFullYear(), month.getMonth() + 1, 1))}>›</button>
        </div>
      </div>
      <div className="calendar-filters">
        <label>Trip duration<select value={duration} onChange={event => setDuration(Number(event.target.value))}>{[3, 5, 7, 10, 14, 21, 30].map(days => <option key={days} value={days}>{days} days</option>)}</select></label>
        <label>Cabin<select value={tripClass} onChange={event => setTripClass(Number(event.target.value))}><option value={0}>Economy</option><option value={1}>Business</option><option value={2}>First</option></select></label>
      </div>
      {loading && <p className="muted">Loading stored fare observations…</p>}
      {error && <p className="message error">{error}</p>}
      {!loading && !error && data && <>
        <div className="calendar-summary"><b>{data.summary.days_with_observations} of {data.summary.calendar_days} days</b> have stored fares · {data.summary.observation_count} matching observations</div>
        <div className="calendar-grid calendar-weekdays">{["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"].map(day => <span key={day}>{day}</span>)}</div>
        <div className="calendar-grid">
          {cells.map((day, index) => day ? <button key={day.date} className={"calendar-day " + (day.status === "observed" ? "observed" : "unobserved") + (selectedDate === day.date ? " selected" : "")} onClick={() => setSelectedDate(day.status === "observed" ? day.date : "")} aria-label={day.status === "observed" ? readableDate(day.date) + ", " + price(day.fare!.lowest_observed_price, day.fare!.currency) : readableDate(day.date) + ", no stored observation"} disabled={day.status !== "observed"}>
            <span>{Number(day.date.slice(-2))}</span>
            {day.fare ? <strong>{price(day.fare.lowest_observed_price, day.fare.currency).replace(/[₹,]/g, "").replace("INR", "₹")}</strong> : <small>—</small>}
          </button> : <span className="calendar-blank" key={"blank-" + index} />)}
        </div>
        {selected?.fare && <article className="calendar-detail"><small>OBSERVED RETURN FARE · {readableDate(selected.date)}</small><strong>{price(selected.fare.lowest_observed_price, selected.fare.currency)}</strong><p>Return: {selected.fare.return_date ? readableDate(selected.fare.return_date) : "Not supplied"} · {selected.fare.stops == null ? "Stops not supplied" : selected.fare.stops === 0 ? "Non-stop" : selected.fare.stops + " stop(s)"}</p><p className="muted">{selected.fare.observation_count} matching cached observation(s) · Last imported {selected.fare.latest_retrieved_at ? new Date(selected.fare.latest_retrieved_at).toLocaleString("en-IN") : "not supplied"}</p></article>}
        {data.route_coverage && <p className="muted calendar-coverage">Route scan record: {data.route_coverage.status.replaceAll("_", " ")} · {data.route_coverage.provider_row_count} provider rows reported.</p>}
        <p className="calendar-disclaimer">A dash means ARES has no qualifying stored observation for that date. It does not mean the provider checked the date or that flights are unavailable. Prices are historical cached observations, not live quotes.</p>
      </>}
    </section>
  );
}
