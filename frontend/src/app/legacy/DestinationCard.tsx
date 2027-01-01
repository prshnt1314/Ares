"use client";

import VisaAnswer, { type VisaTableAnswer } from "../VisaAnswer";

export type Fare = {
  status?: "live" | "cached" | "none";
  reason?: string;
  source?: string;
  provider?: string | null;
  price?: number;
  currency?: string;
  price_covers?: "whole_party" | "one_adult";
  party_price?: number;
  party_price_is_estimate?: boolean;
  travellers?: number;
  found_at?: string;
  age_hours?: number | null;
  depart_date?: string;
  return_date?: string;
  stops?: number | null;
  is_fresh?: boolean;
  newer_cached_fare?: Fare;
  other_dates_fare?: Fare | null;
  live_search_failed_at?: string;
};

export type Overview = {
  fare: Fare;
  visa?: VisaTableAnswer | null;
  deal: null | { classification: string; comparable_observation_count: number };
  score: {
    value: number | null;
    parts: { key: string; label: string; score: number; weight: number; note: string }[];
    missing: { key: string; label: string; reason: string }[];
    feedback_points: number;
  };
  cost: {
    currency: string;
    known_total: number | null;
    visa: { status: string; amount?: number; reason?: string };
    missing: string[];
    budget?: { status: string; left_inr?: number; over_by_inr?: number };
  };
};

export type Destination = {
  id: string; canonical_name: string; country_name?: string; airport_codes?: string[];
  catalogue_rank?: number; catalogue_segment?: "domestic" | "international";
};

export function money(value: number, currency = "INR") {
  return new Intl.NumberFormat("en-IN", { style: "currency", currency, maximumFractionDigits: 0 }).format(value);
}
export function day(value?: string) {
  return value ? new Date(value.slice(0, 10) + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" }) : "date unknown";
}
export function age(hours?: number | null) {
  if (hours == null) return "age unknown";
  if (hours < 1) return "under an hour old";
  if (hours < 48) return Math.round(hours) + (Math.round(hours) === 1 ? " hour old" : " hours old");
  return Math.round(hours / 24) + " days old";
}
export function stops(value?: number | null) {
  return value == null ? "stops unknown" : value === 0 ? "nonstop" : value + (value === 1 ? " stop" : " stops");
}

const MISSING: Record<string, string> = {
  flight: "flight", meals: "meals", local_transport: "local transport", transfers: "airport transfers", baggage: "extra baggage",
  visa: "visa fee", insurance: "insurance", taxes_fees: "taxes and fees", forex_fees: "forex fees", activities: "activities", other: "other",
};
export function missingText(items: string[]) {
  return items.map(item => MISSING[item] || item).join(", ");
}

export function dealText(deal: Overview["deal"]) {
  if (!deal) return "";
  const days = deal.comparable_observation_count;
  if (days < 5) return `Too early to call a deal: ${days} of 5 earlier days of prices`;
  if (deal.classification === "historical_deal") return `Deal: among the lowest of ${days} earlier days of prices`;
  if (deal.classification === "market_deal") return `At or below the usual price over ${days} earlier days`;
  return `Above the usual price over ${days} earlier days`;
}

export function FareSummary({ fare }: { fare: Fare }) {
  const live = fare.status === "live";
  return <>
    {fare.status === "none" || fare.price == null ? <>
      <strong className="fare unavailable">{fare.reason === "departure_passed" ? "This trip has departed" : "No fare found yet"}</strong>
      {fare.other_dates_fare?.price != null && <p className="muted">On other dates: {money(fare.other_dates_fare.price, fare.other_dates_fare.currency)} for one adult, {day(fare.other_dates_fare.depart_date)} – {day(fare.other_dates_fare.return_date)} · cached, {age(fare.other_dates_fare.age_hours)}</p>}
    </> : <>
      <strong className="fare">{money(fare.price, fare.currency)}</strong>
      <p><span className={live && fare.is_fresh ? "tag live" : "tag"}>{!live ? "Cached" : fare.is_fresh ? "Live" : "Last live fare"}</span> {live ? `whole party of ${fare.travellers}` : "one adult"}, round trip · {age(fare.age_hours)}</p>
      {fare.party_price_is_estimate && fare.party_price != null && <p className="muted">About {money(fare.party_price, fare.currency)} for {fare.travellers} travellers, if children pay the adult fare</p>}
      <p className="muted">{day(fare.depart_date)} – {day(fare.return_date)} · {stops(fare.stops)} · {live ? "Google Flights" : fare.provider || "source unknown"}</p>
    </>}
    {fare.newer_cached_fare?.price != null && <p className="muted">Newer cached fare: {money(fare.newer_cached_fare.price, fare.newer_cached_fare.currency)} for one adult, {age(fare.newer_cached_fare.age_hours)}</p>}
    {fare.live_search_failed_at && <p className="muted">The last live search failed, so earlier fares are kept.</p>}
  </>;
}

export function ScoreAndCost({ overview }: { overview: Overview }) {
  const { score, cost } = overview;
  const budget = cost.budget;
  return <>
    {score && <div className="score-box">
      {score.value == null ? <p><b>No score yet</b> · needs a fare</p> : <p><b>Score {Math.round(score.value)}</b> out of 100 · hotels not included</p>}
      {score.value != null && score.missing.length > 0 && <p className="muted">Left out: {score.missing.map(part => part.label.toLowerCase() + " (" + part.reason + ")").join(", ")}</p>}
      {score.parts.length > 0 && <details><summary>How it is worked out</summary>
        <ul>{score.parts.map(part => <li key={part.key}><b>{part.label}: {Math.round(part.score)}</b>, weight {part.weight} · {part.note}</li>)}
          {score.feedback_points !== 0 && <li>Your feedback: {score.feedback_points > 0 ? "+" : ""}{score.feedback_points}</li>}</ul>
      </details>}
    </div>}
    {cost && cost.known_total != null && <div className="cost-note">
      <b>Known cost: {money(cost.known_total, cost.currency)}</b> for everyone · hotels not included
      {budget?.status === "left_before_hotels" && <p>{money(budget.left_inr || 0)} of your budget left before hotels</p>}
      {budget?.status === "over_budget" && <p className="visa-alert">Already {money(budget.over_by_inr || 0)} over your budget, before hotels</p>}
      {cost.missing.length > 0 && <p className="muted">Not counted: {missingText(cost.missing)}</p>}
    </div>}
  </>;
}

export default function DestinationCard({ destination, overview, admin, saved, selected, onSelect, onSave, onFeedback }: {
  destination: Destination; overview?: Overview; admin: boolean; saved: boolean; selected: boolean;
  onSelect: () => void; onSave: () => void; onFeedback: (type: "interested" | "not_interested") => void;
}) {
  const { fare, deal } = overview || {};
  return <article>
    <div className="card-tools">
      {admin && <label className="resync-pick"><input type="checkbox" checked={selected} onChange={onSelect} /> Resync</label>}
      <button onClick={onSave} disabled={!admin || saved}>{saved ? "★ Saved" : "☆ Save"}</button>
    </div>
    <small>#{destination.catalogue_rank || "—"} · {destination.country_name || "DESTINATION"}{destination.airport_codes?.length ? " · " + destination.airport_codes.join(" · ") : ""}</small>
    <h3>{destination.canonical_name}</h3>
    {fare && <FareSummary fare={fare} />}
    {deal && <p className="muted">{dealText(deal)}</p>}
    {overview && <VisaAnswer answer={overview.visa} />}
    {overview && <ScoreAndCost overview={overview} />}
    <div className="feedback-actions">
      <button disabled={!admin} onClick={() => onFeedback("interested")}>Interested</button>
      <button disabled={!admin} onClick={() => onFeedback("not_interested")}>Not interested</button>
    </div>
  </article>;
}
