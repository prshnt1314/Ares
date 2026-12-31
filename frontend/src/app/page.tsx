"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import type { FormEvent } from "react";
import FareCalendar from "./FareCalendar";
import VisaAnswer, { type VisaTableAnswer } from "./VisaAnswer";

const API = (process.env.NEXT_PUBLIC_ARES_API_URL || "http://127.0.0.1:8000").replace(/\/$/, "");

type Destination = {
  id: string;
  canonical_name: string;
  country_name?: string | null;
  image_url?: string | null;
  destination_airport?: string | null;
  lowest_observed_price?: number | null;
  fare_currency?: string | null;
  observed_departure_date?: string | null;
  observed_return_date?: string | null;
  fare_found_at?: string | null;
  fare_provider?: string | null;
  observation_count: number;
  latest_retrieved_at?: string | null;
  has_observed_fare: boolean;
  visa?: VisaTableAnswer | null;
};

type RefreshJob = { id: string; status: string; progress_message?: string | null; started_at?: string | null; finished_at?: string | null; error_message?: string | null; summary?: { routes_fetched?: number; observations_inserted?: number; errors?: unknown[] } };

type Snapshot = {
  origin_airport: string;
  total_destinations: number;
  destinations_with_fares: number;
  destinations_without_fares: number;
  last_refresh_at?: string | null;
  items: Destination[];
};

function formatPrice(value: number, currency = "INR") {
  try {
    return new Intl.NumberFormat("en-IN", {
      style: "currency",
      currency,
      maximumFractionDigits: 0,
    }).format(value);
  } catch {
    return currency + " " + Math.round(value).toLocaleString("en-IN");
  }
}

function formatDate(value?: string | null) {
  if (!value) return "Date not supplied";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime())
    ? value
    : parsed.toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
}

function formatTimestamp(value?: string | null) {
  if (!value) return "No fare refresh recorded";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime())
    ? value
    : parsed.toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" });
}

export default function Home() {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [sort, setSort] = useState<"price" | "name" | "freshness">("price");
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [adminChecked, setAdminChecked] = useState(false);
  const [admin, setAdmin] = useState(false);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [adminError, setAdminError] = useState("");
  const [refreshJob, setRefreshJob] = useState<RefreshJob | null>(null);
  const [refreshBusy, setRefreshBusy] = useState(false);
  const [calendarDestination, setCalendarDestination] = useState<string | null>(null);

  const load = useCallback(async (selectedSort: string) => {
    setLoading(true);
    try {
      const response = await fetch(API + "/api/discover?limit=1000&sort=" + selectedSort, {
        cache: "no-store",
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.detail || "Could not load the destination snapshot.");
      setSnapshot(body as Snapshot);
      setError("");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load(sort);
    const timer = window.setInterval(() => void load(sort), 5 * 60 * 1000);
    return () => window.clearInterval(timer);
  }, [load, sort]);

  const loadLatestRefresh = useCallback(async () => {
    const response = await fetch(API + "/api/global-fare-refresh/latest", { credentials: "include", cache: "no-store" });
    if (!response.ok) return;
    const body = await response.json();
    setRefreshJob(body.job || null);
  }, []);

  useEffect(() => {
    let active = true;
    fetch(API + "/api/admin/session", { credentials: "include", cache: "no-store" })
      .then((response) => response.ok ? response.json() : { authenticated: false })
      .then(async (body) => {
        if (!active) return;
        setAdmin(!!body.authenticated);
        if (body.authenticated) await loadLatestRefresh();
      })
      .catch(() => undefined)
      .finally(() => { if (active) setAdminChecked(true); });
    return () => { active = false; };
  }, [loadLatestRefresh]);

  useEffect(() => {
    if (!admin || !refreshJob || !["queued", "running"].includes(refreshJob.status)) return;
    const timer = window.setInterval(async () => {
      try {
        const response = await fetch(API + "/api/global-fare-refresh/" + refreshJob.id, { credentials: "include", cache: "no-store" });
        if (!response.ok) return;
        const body = await response.json();
        setRefreshJob(body);
        if (!["queued", "running"].includes(body.status)) {
          setRefreshBusy(false);
          await load(sort);
        }
      } catch { /* The next poll retries transient network errors. */ }
    }, 2500);
    return () => window.clearInterval(timer);
  }, [admin, refreshJob?.id, refreshJob?.status, load, sort]);

  const signIn = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setAdminError("");
    try {
      const response = await fetch(API + "/api/admin/session", {
        method: "POST", credentials: "include", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username, password }),
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.detail || "Administrator sign-in failed.");
      setAdmin(true); setPassword(""); await loadLatestRefresh();
    } catch (err) { setAdminError((err as Error).message); }
  };

  const startRefresh = async () => {
    setRefreshBusy(true); setAdminError("");
    try {
      const response = await fetch(API + "/api/global-fare-refresh", { method: "POST", credentials: "include" });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.detail || "Could not queue the global fare refresh.");
      setRefreshJob({ id: body.job_id, status: body.status, progress_message: "Waiting for fare refresh worker" });
    } catch (err) { setAdminError((err as Error).message); setRefreshBusy(false); }
  };

  const signOut = async () => {
    await fetch(API + "/api/admin/session", { method: "DELETE", credentials: "include" }).catch(() => undefined);
    setAdmin(false); setRefreshJob(null);
  };

  const destinations = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase();
    return (snapshot?.items || []).filter((item) =>
      !needle ||
      item.canonical_name.toLocaleLowerCase().includes(needle) ||
      (item.country_name || "").toLocaleLowerCase().includes(needle)
    );
  }, [snapshot, query]);

  return (
    <main className="shell">
      <aside className="rail">
        <div className="brand"><b>A</b><span><strong>ARES</strong><small>TRAVEL FARE RADAR</small></span></div>
        <nav><button className="active">◈ Discover</button><a href="/legacy">▤ Plan a trip</a></nav>
        <small className="rail-note">GLOBAL SNAPSHOT<br />ORIGIN: BLR</small>
      </aside>
      <section className="main">
        <header>
          <div><small>YOUR NEXT JOURNEY STARTS HERE</small><h1>Where can you go?</h1></div>
          <span className="pill good">BLR · INR</span>
        </header>

        <section className="panel admin-panel">
          <div className="heading"><div><small>DATA OPERATIONS</small><h2>Global fare refresh</h2></div><span>{admin ? "Administrator" : "Protected"}</span></div>
          {!adminChecked ? <p className="muted">Checking administrator session…</p> : admin ? (
            <>
              <div className="actions">
                <button className="primary" onClick={startRefresh} disabled={refreshBusy || !!refreshJob && ["queued", "running"].includes(refreshJob.status)}>
                  {refreshBusy || refreshJob && ["queued", "running"].includes(refreshJob.status) ? "Refresh in progress…" : "Refresh all BLR fares"}
                </button>
                <button onClick={signOut}>Sign out</button>
              </div>
              {refreshJob && <div className="refresh-status"><b>{refreshJob.status.replaceAll("_", " ")}</b><p className="muted">{refreshJob.progress_message || "No progress details"}</p>{refreshJob.error_message && <p className="message error">{refreshJob.error_message}</p>}{refreshJob.summary && <small>{refreshJob.summary.routes_fetched ?? 0} routes · {refreshJob.summary.observations_inserted ?? 0} observations inserted · {(refreshJob.summary.errors || []).length} route errors</small>}</div>}
            </>
          ) : (
            <form className="admin-login" onSubmit={signIn}>
              <label>Admin username<input value={username} onChange={(event) => setUsername(event.target.value)} autoComplete="username" required /></label>
              <label>Password<input type="password" value={password} onChange={(event) => setPassword(event.target.value)} autoComplete="current-password" required /></label>
              <button className="primary" type="submit">Sign in to refresh</button>
              <small>Administrator authentication is required to trigger provider requests.</small>
            </form>
          )}
          {adminError && <div className="message error">{adminError}</div>}
        </section>

        <section className="panel">
          <div className="heading">
            <div><small>GLOBAL DESTINATION SNAPSHOT</small><h2>Explore indicative airfares</h2></div>
            <span>{snapshot?.total_destinations ?? "—"} destinations</span>
          </div>
          <p className="muted">A continuously refreshed view of destinations from Bengaluru. No trip creation, travel dates or passenger details required.</p>
          <div className="snapshot-stats">
            <article><small>DESTINATIONS</small><strong>{snapshot?.total_destinations ?? "—"}</strong></article>
            <article><small>WITH OBSERVED FARES</small><strong>{snapshot?.destinations_with_fares ?? "—"}</strong></article>
            <article><small>WITHOUT FARE DATA</small><strong>{snapshot?.destinations_without_fares ?? "—"}</strong></article>
          </div>
          <div className="actions">
            <label className="inline-field">Find a destination <input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="City or country" /></label>
            <label className="inline-field">Sort by <select value={sort} onChange={(event) => setSort(event.target.value as typeof sort)}><option value="price">Lowest observed fare</option><option value="freshness">Recently refreshed</option><option value="name">Destination name</option></select></label>
            <button onClick={() => void load(sort)} disabled={loading}>{loading ? "Loading…" : "Refresh snapshot"}</button>
          </div>
          <p className="muted">Last data import: {formatTimestamp(snapshot?.last_refresh_at)}</p>
          {error && <div className="message error">{error}</div>}
        </section>

        <section className="panel">
          <div className="heading"><div><small>FROM BENGALURU · BLR</small><h2>Destination opportunities</h2></div><span>{destinations.length} shown</span></div>
          {loading && !snapshot && <div className="empty">Loading the latest destination snapshot…</div>}
          {!loading && !error && destinations.length === 0 && <div className="empty">No destinations match your search.</div>}
          <div className="cards">
            {destinations.map((destination) => (
              <article key={destination.id}>
                {destination.image_url && <img className="destination-image" src={destination.image_url} alt={destination.canonical_name} loading="lazy" />}
                <small>{destination.country_name || "DESTINATION"}{destination.destination_airport ? " · " + destination.destination_airport : ""}</small>
                <h3>{destination.canonical_name}</h3>
                {destination.has_observed_fare && destination.lowest_observed_price != null ? (
                  <>
                    <div className="fare">{formatPrice(destination.lowest_observed_price, destination.fare_currency || "INR")}</div>
                    <p className="muted">Lowest observed return fare</p>
                    <p className="muted">Observed departure: {formatDate(destination.observed_departure_date)}{destination.observed_return_date ? " – " + formatDate(destination.observed_return_date) : ""}</p>
                    <p className="muted">{destination.observation_count} cached observation{destination.observation_count === 1 ? "" : "s"} · last imported {formatTimestamp(destination.latest_retrieved_at)}</p>
                    <small>Source: {destination.fare_provider || "Provider not specified"}</small>
                  </>
                ) : (
                  <><div className="fare unavailable">No fare observed yet</div><p className="muted">ARES has no qualifying cached fare for this destination from BLR. This does not mean flights are unavailable.</p></>
                )}
                <VisaAnswer answer={destination.visa} />
                <button className="calendar-toggle" onClick={() => setCalendarDestination(calendarDestination === destination.id ? null : destination.id)}>{calendarDestination === destination.id ? "Hide fare calendar" : "View fare calendar"}</button>
                {calendarDestination === destination.id && <FareCalendar destinationId={destination.id} destinationName={destination.canonical_name} />}
              </article>
            ))}
          </div>
          <p className="muted">All prices are indicative historical observations, not live quotes or guaranteed availability. The displayed lowest fare is tied to its observed departure date; it is not a date-independent price promise.</p>
        </section>
        <footer>ARES · Global destination and fare intelligence · Origin fixed to BLR for Phase 1.</footer>
      </section>
    </main>
  );
}
