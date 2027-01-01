"use client";

import { useEffect, useState } from "react";
import { api } from "./api";
import Loading from "./Loading";
import { monthName, type MonthFare } from "./usualFares";
import { money } from "./legacy/DestinationCard";

type Month = { month: number; weather_score: number | null; mean_temp_c: number | null; rain_mm_per_day: number | null };
type Guide = { status: string; method: string; based_on: string | null; months: Month[] };

export default function SeasonGuide({ destinationId, fares }: { destinationId: string; fares?: Record<string, MonthFare> }) {
  const [guide, setGuide] = useState<Guide | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    api<Guide>("/api/destinations/" + encodeURIComponent(destinationId) + "/season-score?year=" + new Date().getFullYear())
      .then(body => { if (active) setGuide(body); })
      .catch(err => { if (active) setError((err as Error).message); });
    return () => { active = false; };
  }, [destinationId]);

  if (error) return <p className="message error">{error}</p>;
  if (!guide) return <Loading text="Loading usual weather…" />;
  const usual = Object.entries(fares || {}).sort(([a], [b]) => a.localeCompare(b));
  const fareTable = usual.length > 0 && <>
    <div className="tablebox"><table><thead><tr><th>Month</th><th>Usual fare</th><th>Range</th></tr></thead>
      <tbody>{usual.map(([month, fare]) => <tr key={month}>
        <td>{monthName(month)}</td><td>{money(fare.average)}</td>
        <td>{fare.samples > 1 ? money(fare.lowest) + " – " + money(fare.highest) : "1 trip checked"}</td>
      </tr>)}</tbody></table></div>
    <p className="muted">Usual fare: one adult, economy round trip of 3 to 10 days. An estimate from random dates in the month.</p>
  </>;
  if (guide.status === "not_loaded") return <div className="season">{fareTable}<p className="muted">Past weather is not loaded yet. It loads with this destination&apos;s first Resync.</p></div>;
  return <div className="season">
    {fareTable}
    <div className="tablebox"><table><thead><tr><th>Month</th><th>Weather</th><th>Temp</th><th>Rain/day</th></tr></thead>
      <tbody>{guide.months.map(item => <tr key={item.month}>
        <td>{new Date(2027, item.month - 1, 1).toLocaleString("en", { month: "short" })}</td>
        <td>{item.weather_score == null ? "—" : Math.round(item.weather_score) + "/100"}</td>
        <td>{item.mean_temp_c == null ? "—" : Math.round(item.mean_temp_c) + "°C"}</td>
        <td>{item.rain_mm_per_day == null ? "—" : item.rain_mm_per_day + " mm"}</td>
      </tr>)}</tbody></table></div>
    <p className="muted">{guide.method}{guide.based_on ? " Based on " + guide.based_on + "." : ""}</p>
  </div>;
}
