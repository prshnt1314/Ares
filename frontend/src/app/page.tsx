"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import type { FormEvent } from "react";
import FareCalendar from "./FareCalendar";
import VisaAnswer, { type VisaTableAnswer } from "./VisaAnswer";
import { api, request, useWaking } from "./api";
import Loading from "./Loading";
import LiveSearch, { MAX_RESYNC, type Dates, type Search } from "./LiveSearch";
import LongWeekends from "./LongWeekends";
import PlaceGuidePopup from "./PlaceGuide";
import SeasonGuide from "./SeasonGuide";
import TravelSettings from "./TravelSettings";
import UsualFares, { monthName, type UsualFareData } from "./usualFares";
import { FareSummary, ScoreAndCost, dealText, type Overview } from "./legacy/DestinationCard";


type Destination = {
  id: string;
  canonical_name: string;
  popularity: number;
  country_name?: string | null;
  country_code?: string | null;
  image_url?: string | null;
  destination_airport?: string | null;
  airport_codes?: string[];
  lowest_observed_price?: number | null;
  fare_currency?: string | null;
  observed_departure_date?: string | null;
  observed_return_date?: string | null;
  fare_found_at?: string | null;
  fare_provider?: string | null;
  observation_count: number;
  latest_retrieved_at?: string | null;
  has_observed_fare: boolean;
  has_guide?: boolean;
  visa?: VisaTableAnswer | null;
  overview?: Overview | null;
};

type RefreshJob = { id: string; status: string; progress_message?: string | null; started_at?: string | null; finished_at?: string | null; error_message?: string | null; summary?: { routes_fetched?: number; observations_inserted?: number; errors?: unknown[] } };

type Sort = "popularity" | "price" | "name" | "freshness" | "score" | "live" | "usual";

type Region = "all" | "india" | "abroad";
const REGIONS: [Region, string][] = [["all", "All"], ["india", "India"], ["abroad", "Abroad"]];
const inRegion = (item: Destination, region: Region) => region === "all" || (item.country_code === "IN") === (region === "india");

type Snapshot = {
  search?: Search | null;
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

// "Baku" alone hides that it is Azerbaijan, so places abroad carry their country.
function placeName(item: Destination) {
  const country = item.country_name;
  return !country || item.country_code === "IN" || country === item.canonical_name ? item.canonical_name : item.canonical_name + ", " + country;
}

// Opens the live fares on Google. The number of travellers is chosen there.
function googleFlights(item: Destination, search: Search | null) {
  const to = item.destination_airport || item.airport_codes?.[0] || item.canonical_name;
  const dates = search ? " on " + search.outbound_date + " through " + search.return_date : "";
  return "https://www.google.com/travel/flights?curr=INR&q=" + encodeURIComponent("Flights to " + to + " from BLR" + dates);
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
  const [sort, setSort] = useState<Sort>("popularity");
  const [query, setQuery] = useState("");
  const [region, setRegion] = useState<Region>("all");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [adminChecked, setAdminChecked] = useState(false);
  const [admin, setAdmin] = useState(false);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [adminError, setAdminError] = useState("");
  const [refreshJob, setRefreshJob] = useState<RefreshJob | null>(null);
  const [refreshBusy, setRefreshBusy] = useState(false);
  const [picked, setPicked] = useState<string[]>([]);
  const [chosenDates, setChosenDates] = useState<Dates | null>(null);
  const [guideOpen, setGuideOpen] = useState<string | null>(null);
  const [season, setSeason] = useState<string | null>(null);
  const [calendarDestination, setCalendarDestination] = useState<string | null>(null);

  const [usual, setUsual] = useState<UsualFareData | null>(null);
  const [usualMonth, setUsualMonth] = useState("");
  const [travellers, setTravellers] = useState(1);
  const waking = useWaking();

  // Estimates are extra: without them the page works as before.
  useEffect(() => { api<UsualFareData>("/api/fare-estimates").then(setUsual).catch(() => undefined); }, []);

  const load = useCallback(async (selectedSort: string) => {
    setLoading(true);
    setError("");
    try {
      // The two sorts for the chosen dates are done here, because they need the cards' own data.
      const serverSort = ["popularity", "price", "name", "freshness"].includes(selectedSort) ? selectedSort : "popularity";
      setSnapshot(await api<Snapshot>("/api/discover?limit=1000&sort=" + serverSort));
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
    const response = await request("/api/global-fare-refresh/latest");
    if (!response.ok) return;
    const body = await response.json();
    setRefreshJob(body.job || null);
  }, []);

  useEffect(() => {
    let active = true;
    request("/api/admin/session")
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
    let asking = false;
    const timer = window.setInterval(async () => {
      if (asking) return;
      asking = true;
      try {
        const response = await request("/api/global-fare-refresh/" + refreshJob.id);
        if (!response.ok) return;
        const body = await response.json();
        setRefreshJob(body);
        if (!["queued", "running"].includes(body.status)) {
          setRefreshBusy(false);
          await load(sort);
        }
      } catch { /* The next poll retries transient network errors. */ } finally { asking = false; }
    }, 2500);
    return () => window.clearInterval(timer);
  }, [admin, refreshJob?.id, refreshJob?.status, load, sort]);

  const signIn = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setAdminError("");
    try {
      const response = await request("/api/admin/session", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username, password }),
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.detail || "Administrator sign-in failed.");
      setAdmin(true); setPassword(""); await Promise.all([loadLatestRefresh(), load(sort)]);
    } catch (err) { setAdminError((err as Error).message); }
  };

  const startRefresh = async () => {
    setRefreshBusy(true); setAdminError("");
    try {
      const response = await request("/api/global-fare-refresh", { method: "POST" });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.detail || "Could not queue the global fare refresh.");
      setRefreshJob({ id: body.job_id, status: body.status, progress_message: "Waiting for fare refresh worker" });
    } catch (err) { setAdminError((err as Error).message); setRefreshBusy(false); }
  };

  const signOut = async () => {
    await request("/api/admin/session", { method: "DELETE" }).catch(() => undefined);
    setAdmin(false); setRefreshJob(null); setPicked([]); await load(sort);
  };

  const search = snapshot?.search || null;
  // Start with the dates and travellers chosen on this page, if there are any.
  const partySize = search ? search.adults + search.children : 0;
  useEffect(() => { if (partySize) setTravellers(partySize); }, [partySize]);
  const months = useMemo(() => (usual?.months || []).filter((month) => Object.values(usual?.items || {}).some((item) => item[month])), [usual]);
  const month = [usualMonth, search?.outbound_date.slice(0, 7) || "", months[0] || ""].find((value) => months.includes(value)) || "";

  const destinations = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase();
    const found = (snapshot?.items || []).filter((item) =>
      inRegion(item, region) && (!needle ||
      item.canonical_name.toLocaleLowerCase().includes(needle) ||
      (item.country_name || "").toLocaleLowerCase().includes(needle))
    );
    if (sort === "score") return found.sort((a, b) => (b.overview?.score.value ?? -1) - (a.overview?.score.value ?? -1));
    if (sort === "live") {
      // Live fares cover everyone and cached fares cover one adult, so they are ordered apart.
      const group = (item: Destination) => ["live", "cached"].indexOf(item.overview?.fare.status || "") + 1 || 3;
      return found.sort((a, b) => group(a) - group(b) || (a.overview?.fare.price ?? 0) - (b.overview?.fare.price ?? 0));
    }
    if (sort === "usual") {
      const fare = (item: Destination) => usual?.items[item.id]?.[month]?.average ?? Infinity;
      return found.sort((a, b) => fare(a) === fare(b) ? 0 : fare(a) - fare(b));
    }
    return found;
  }, [snapshot, query, region, sort, usual, month]);

  const guidePlace = snapshot?.items.find((item) => item.id === guideOpen);
  const reload = useCallback(() => load(sort), [load, sort]);
  // Fares on screen belong to the saved dates, so they say nothing about newly typed ones.
  const unpicked = (sameDates: boolean) => destinations.filter((item) => !picked.includes(item.id) && !(sameDates && item.overview?.fare.status === "live" && item.overview.fare.is_fresh));
  const togglePick = (id: string) => setPicked((old) => old.includes(id) ? old.filter((item) => item !== id) : old.length < MAX_RESYNC ? [...old, id] : old);
  const applyDates = (dates: Dates) => {
    setChosenDates(dates);
    document.querySelector(".admin-panel")?.scrollIntoView({ behavior: "smooth" });
  };
  const feedback = async (id: string, type: "interested" | "not_interested") => {
    try {
      await api("/api/trips/" + search?.trip_id + "/feedback", "POST", { destination_id: id, feedback_type: type });
      await reload();
    } catch (err) { setError((err as Error).message); }
  };

  return (
    <main className="shell">
      <aside className="rail">
        <div className="brand"><b>A</b><span><strong>ARES</strong><small>TRAVEL FARE RADAR</small></span></div>
        <nav><button className="active">◈ Discover</button></nav>
        <small className="rail-note">GLOBAL SNAPSHOT<br />ORIGIN: BLR</small>
      </aside>
      <section className="main">
        <header>
          <div><small>YOUR NEXT JOURNEY STARTS HERE</small><h1>Where can you go?</h1></div>
          <span className="pill good">BLR · INR</span>
        </header>

        {months.length > 0 && <UsualFares months={months} month={month} onMonth={setUsualMonth} travellers={travellers} onTravellers={setTravellers} />}

        <section className="panel">
          <div className="heading"><div><small>FROM BENGALURU · BLR</small><h2>Destination opportunities</h2></div><span>{destinations.length} shown</span></div>
          <p className="muted">{search ? <>Fares, scores and costs are for <b>{formatDate(search.outbound_date)} – {formatDate(search.return_date)}</b>, {search.adults} adult{search.adults === 1 ? "" : "s"}{search.children ? " and " + search.children + (search.children === 1 ? " child" : " children") : ""}.</> : "The lowest stored fare for each destination from Bengaluru. The administrator can choose dates to add live fares, scores and trip costs."}</p>
          <div className="destination-nav" role="group" aria-label="India or abroad">
            {REGIONS.map(([key, label]) => <button key={key} type="button" aria-pressed={region === key} className={region === key ? "active" : ""} onClick={() => setRegion(key)}>{label} <span>{(snapshot?.items || []).filter((item) => inRegion(item, key)).length}</span></button>)}
          </div>
          <div className="actions">
            <label className="inline-field">Find a destination <input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="City or country" style={{ width: 150 }} /></label>
            <label className="inline-field">Sort by <select value={sort} onChange={(event) => setSort(event.target.value as Sort)}><option value="popularity">Most popular with Indians</option>{search && <><option value="score">Score for these dates</option><option value="live">Fare for these dates</option></>}{month && <option value="usual">Usual fare in {monthName(month)}</option>}<option value="price">Lowest cached fare, any date</option><option value="freshness">Recently refreshed</option><option value="name">Destination name</option></select></label>
          </div>
          {error && <div className="message error">{error}{!snapshot && <button type="button" onClick={() => void load(sort)}>Try again</button>}</div>}
          {loading && !snapshot && <div className="empty"><Loading text="Loading the latest destination snapshot…" /></div>}
          {!loading && !error && destinations.length === 0 && <div className="empty">No destinations match your search{region === "all" ? "" : region === "india" ? " in India" : " abroad"}.</div>}
          <div className="cards">
            {destinations.map((destination) => (
              <article key={destination.id}>
                {destination.image_url && <img className="destination-image" src={destination.image_url} alt={destination.canonical_name} loading="lazy" />}
                {admin && <label className="resync-pick"><input type="checkbox" checked={picked.includes(destination.id)} disabled={!picked.includes(destination.id) && picked.length >= MAX_RESYNC} onChange={() => togglePick(destination.id)} /> Resync</label>}
                <small>#{destination.popularity} · {destination.country_code === "IN" ? "India" : "Abroad"}{destination.destination_airport || destination.airport_codes?.[0] ? " · " + (destination.destination_airport || destination.airport_codes?.[0]) : ""}</small>
                <h3>{destination.has_guide ? <button className="place-link" onClick={() => setGuideOpen(destination.id)}>{placeName(destination)}</button> : placeName(destination)}</h3>
                {search && destination.overview ? <>
                  <FareSummary fare={{ ...destination.overview.fare, other_dates_fare: null }} />
                  {destination.overview.deal && <p className="muted">{dealText(destination.overview.deal)}</p>}
                  {destination.lowest_observed_price != null && <p className="muted">Lowest cached fare on any date: {formatPrice(destination.lowest_observed_price, destination.fare_currency || "INR")} for one adult, {formatDate(destination.observed_departure_date)}{destination.observed_return_date ? " – " + formatDate(destination.observed_return_date) : ""}</p>}
                </> : destination.has_observed_fare && destination.lowest_observed_price != null ? (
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
                {month && usual?.items[destination.id]?.[month] && <p className="usual-fare">Usual fare in {monthName(month)}: <b>about {formatPrice(usual.items[destination.id][month].average * travellers)}</b> for {travellers === 1 ? "one adult" : travellers + " travellers"}</p>}
                <VisaAnswer answer={search && destination.overview ? destination.overview.visa : destination.visa} />
                {search && destination.overview && <ScoreAndCost overview={destination.overview} />}
                {admin && search && <div className="feedback-actions"><button onClick={() => void feedback(destination.id, "interested")}>Interested</button><button onClick={() => void feedback(destination.id, "not_interested")}>Not interested</button></div>}
                <div className="card-actions">
                {destination.has_guide && <button className="calendar-toggle guide-toggle" onClick={() => setGuideOpen(destination.id)}>Place guide</button>}
                <a className="calendar-toggle" href={googleFlights(destination, search)} target="_blank" rel="noreferrer">Google Flights ↗</a>
                <button className="calendar-toggle" onClick={() => setSeason(season === destination.id ? null : destination.id)}>{season === destination.id ? "Hide best months" : "Best months"}</button>
                <button className="calendar-toggle" onClick={() => setCalendarDestination(calendarDestination === destination.id ? null : destination.id)}>{calendarDestination === destination.id ? "Hide fare calendar" : "View fare calendar"}</button>
                </div>
                {season === destination.id && <SeasonGuide destinationId={destination.id} fares={usual?.items[destination.id]} />}
                {calendarDestination === destination.id && <FareCalendar destinationId={destination.id} destinationName={destination.canonical_name} />}
              </article>
            ))}
          </div>
          {admin && picked.length > 0 && <button className="primary jump-resync" onClick={() => document.querySelector(".admin-panel")?.scrollIntoView({ behavior: "smooth" })}>Go to Resync ({picked.length} ticked)</button>}
          <p className="muted">Fares are what Ares last saw, not booking offers. Check the price with the airline before you decide.</p>
        </section>

        <LongWeekends onUse={admin ? applyDates : undefined} />

        <section className="panel">
          <div className="heading">
            <div><small>GLOBAL DESTINATION SNAPSHOT</small><h2>Fare data on this page</h2></div>
            <span>{snapshot?.total_destinations ?? "—"} destinations</span>
          </div>
          <div className="snapshot-stats">
            <article><small>DESTINATIONS</small><strong>{snapshot?.total_destinations ?? "—"}</strong></article>
            <article><small>WITH OBSERVED FARES</small><strong>{snapshot?.destinations_with_fares ?? "—"}</strong></article>
            <article><small>WITHOUT FARE DATA</small><strong>{snapshot?.destinations_without_fares ?? "—"}</strong></article>
          </div>
          <div className="actions">
            <button onClick={() => void load(sort)} disabled={loading}>{loading ? "Loading…" : "Refresh snapshot"}</button>
          </div>
          <p className="muted">Last data import: {formatTimestamp(snapshot?.last_refresh_at)}</p>
        </section>

        <section className="panel admin-panel">
          <div className="heading"><div><small>UPDATE FARES</small><h2>Resync</h2></div><span>{admin ? "Administrator" : "Protected"}</span></div>
          {!adminChecked ? <p className="muted">Checking administrator session…</p> : admin ? (
            <>
              {snapshot && <LiveSearch search={search} dates={chosenDates} picked={snapshot.items.filter((item) => picked.includes(item.id))}
                canPickMore={(sameDates) => picked.length < MAX_RESYNC && unpicked(sameDates).length > 0}
                onPickMore={(sameDates) => setPicked((old) => [...old, ...unpicked(sameDates).map((item) => item.id)].slice(0, MAX_RESYNC))}
                onRemove={togglePick} onClear={() => setPicked([])} onChanged={reload} />}
              <h3>Cached fares for browsing</h3>
              <p className="muted">Loads recent fares that other people found, for all destinations and many dates. It does not search Google Flights, and live fares stay as they are.</p>
              <div className="actions">
                <button onClick={startRefresh} disabled={refreshBusy || !!refreshJob && ["queued", "running"].includes(refreshJob.status)}>
                  {refreshBusy || refreshJob && ["queued", "running"].includes(refreshJob.status) ? "Refresh in progress…" : "Refresh cached fares"}
                </button>
                <button onClick={signOut}>Sign out</button>
              </div>
              {refreshJob && <div className="refresh-status"><b>{refreshJob.status.replaceAll("_", " ")}</b><p className="muted">{refreshJob.progress_message || "No progress details"}</p>{refreshJob.error_message && <p className="message error">{refreshJob.error_message}</p>}{refreshJob.summary && <small>{refreshJob.summary.routes_fetched ?? 0} routes · {refreshJob.summary.observations_inserted ?? 0} observations inserted · {(refreshJob.summary.errors || []).length} route errors</small>}</div>}
              <TravelSettings onSaved={reload} />
            </>
          ) : (
            <form className="admin-login" onSubmit={signIn}>
              <label>Admin username<input value={username} onChange={(event) => setUsername(event.target.value)} autoComplete="username" required /></label>
              <label>Password<input type="password" value={password} onChange={(event) => setPassword(event.target.value)} autoComplete="current-password" required /></label>
              <button className="primary" type="submit">Sign in to Resync</button>
              <small>Administrator authentication is required to trigger provider requests.</small>
            </form>
          )}
          {adminError && <div className="message error">{adminError}</div>}
        </section>

        {guidePlace && <PlaceGuidePopup title={placeName(guidePlace)} destinationId={guidePlace.id} travellers={travellers} onClose={() => setGuideOpen(null)} />}

        {waking && snapshot && <div className="waking"><Loading text="" /></div>}

        <footer>ARES · Global destination and fare intelligence · Origin fixed to BLR for Phase 1.</footer>
      </section>
    </main>
  );
}
