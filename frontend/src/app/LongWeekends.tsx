"use client";

import { useState } from "react";
import { api } from "./api";
import { day, money, stops } from "./legacy/DestinationCard";
import type { Dates } from "./LiveSearch";

type Fare = { destination_id: string; canonical_name: string; price: number; currency: string; depart_date: string; return_date: string; stops?: number | null };
type Weekend = { start_date: string; end_date: string; calendar_days: number; leave_days: number; holidays: { name: string }[]; best_fares?: Fare[] };
type Answer = { items: Weekend[]; holiday_source_url?: string; weekend_note?: string };

const YEAR = 2027;
const FIRST = 6;

export default function LongWeekends({ onUse }: { onUse?: (dates: Dates) => void }) {
  const [leave, setLeave] = useState(1);
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [all, setAll] = useState(false);
  const [error, setError] = useState("");

  const find = async (days: number) => {
    setLeave(days); setAll(false);
    try { setAnswer(await api<Answer>("/api/calendar/long-weekends?year=" + YEAR + "&max_leave_days=" + days)); setError(""); }
    catch (err) { setError((err as Error).message); }
  };
  const items = answer ? (all ? answer.items : answer.items.slice(0, FIRST)) : [];

  return <details className="fold panel" onToggle={event => { if (event.currentTarget.open && !answer) void find(leave); }}>
    <summary>Long weekends in {YEAR}</summary>
    <label className="inline-field">Leave days, at most <select value={leave} onChange={event => void find(Number(event.target.value))}>{[0, 1, 2, 3, 4, 5].map(days => <option key={days}>{days}</option>)}</select></label>
    <p className="muted">Karnataka general holidays. Fares are cached round trips for one adult that fit inside each window. {answer?.weekend_note} {answer?.holiday_source_url && <a href={answer.holiday_source_url} target="_blank" rel="noreferrer">Holiday list</a>}</p>
    {error && <p className="message error">{error}</p>}
    {answer && !answer.items.length && <div className="empty">No long weekend fits. Try more leave days.</div>}
    <div className="cards">{items.map(item => <article key={item.start_date + item.end_date}>
      <small>{item.calendar_days} DAYS OFF · {item.leave_days === 0 ? "NO LEAVE" : item.leave_days + " LEAVE DAY" + (item.leave_days === 1 ? "" : "S")}</small>
      <h3>{day(item.start_date)} – {day(item.end_date)}</h3>
      <p className="muted">{item.holidays.map(holiday => holiday.name).join(" · ")}</p>
      {item.best_fares?.length ? <ul>{item.best_fares.map(fare => <li key={fare.destination_id}><b>{fare.canonical_name}</b> {money(fare.price, fare.currency)} · {stops(fare.stops)}</li>)}</ul> : <p className="muted">No cached fare fits this window yet.</p>}
      {onUse && <button onClick={() => onUse({ outbound_date: item.start_date, return_date: item.end_date })}>Use these dates</button>}
    </article>)}</div>
    {answer && !all && answer.items.length > FIRST && <div className="actions"><button onClick={() => setAll(true)}>Show all {answer.items.length}</button></div>}
  </details>;
}
