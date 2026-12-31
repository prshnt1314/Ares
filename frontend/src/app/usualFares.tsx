"use client";

export type MonthFare = { average: number; lowest: number; highest: number; samples: number; oldest_search: string };
export type UsualFareData = { months: string[]; trip_days: number[]; items: Record<string, Record<string, MonthFare>> };

export function monthName(month: string) {
  return new Date(month + "-01T00:00:00").toLocaleString("en-IN", { month: "short", year: "numeric" });
}

export default function UsualFares({ months, month, onMonth, travellers, onTravellers }: {
  months: string[]; month: string; onMonth: (month: string) => void; travellers: number; onTravellers: (count: number) => void;
}) {
  return <section className="panel">
    <div className="heading"><div><small>PLAN AHEAD</small><h2>Usual fares by month</h2></div></div>
    {!months.length ? <p className="muted">No months sampled yet. The daily fare script adds them a few at a time.</p> : <>
      <div className="actions">
        <label className="inline-field">Travel month <select value={month} onChange={event => onMonth(event.target.value)}>{months.map(value => <option key={value} value={value}>{monthName(value)}</option>)}</select></label>
        <label className="inline-field">Travellers <select value={travellers} onChange={event => onTravellers(Number(event.target.value))}>{[1, 2, 3, 4, 5, 6, 7, 8, 9].map(count => <option key={count} value={count}>{count}</option>)}</select></label>
      </div>
      <p className="muted">Each destination below shows an estimate for that month: the cheapest economy round trip on random dates, 3 to 10 days long, averaged as more are checked, times the number of travellers. Children are counted at the adult fare. Real fares vary with the exact dates and trip length.</p>
    </>}
  </section>;
}
