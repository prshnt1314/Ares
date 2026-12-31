"use client";

import { useState } from "react";
import { api } from "./api";

type Settings = Record<string, unknown> & { travel_months?: number[] };

const NUMBERS: [string, string][] = [
  ["domestic_budget_inr", "Domestic budget (INR)"], ["international_budget_inr", "International budget (INR)"],
  ["domestic_duration_min_days", "Shortest domestic trip (days)"], ["domestic_duration_max_days", "Longest domestic trip (days)"],
  ["international_duration_min_days", "Shortest international trip (days)"], ["international_duration_max_days", "Longest international trip (days)"],
];

export default function TravelSettings({ onSaved }: { onSaved: () => Promise<void> }) {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [months, setMonths] = useState("");
  const [message, setMessage] = useState("");
  const [failed, setFailed] = useState(false);
  const show = (text: string, error = false) => { setMessage(text); setFailed(error); };
  const fill = (saved: Settings) => { setSettings(saved); setMonths((saved.travel_months || []).join(", ")); };

  const open = async () => {
    if (settings) return;
    try { fill(await api<Settings>("/api/settings")); } catch (err) { show((err as Error).message, true); }
  };
  const save = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!settings) return;
    try {
      const values: Settings = { travel_months: months.split(",").map(value => value.trim()).filter(Boolean).map(Number) };
      for (const key of [...NUMBERS.map(([name]) => name), "date_flexibility_days", "nonstop_preference", "default_travel_class"]) values[key] = settings[key];
      fill(await api<Settings>("/api/settings", "PUT", values));
      show("Settings saved.");
      await onSaved();
    } catch (err) { show((err as Error).message, true); }
  };

  return <details className="fold" onToggle={event => { if (event.currentTarget.open) void open(); }}>
    <summary>Travel settings: budget, cabin, stops and trip length</summary>
    {settings && <form className="settings" onSubmit={save}>
      {NUMBERS.map(([key, label]) => <label key={key}>{label}<input type="number" min="1" value={(settings[key] as number | null) ?? ""} onChange={event => setSettings({ ...settings, [key]: event.target.value ? Number(event.target.value) : null })} /></label>)}
      <label>Preferred travel months (1–12)<input value={months} placeholder="4, 10, 12" onChange={event => setMonths(event.target.value)} /></label>
      <label>Date flexibility (days)<input type="number" min="0" max="30" value={(settings.date_flexibility_days as number) ?? 0} onChange={event => setSettings({ ...settings, date_flexibility_days: Number(event.target.value) })} /></label>
      <label>Stops<select value={(settings.nonstop_preference as string) || "any"} onChange={event => setSettings({ ...settings, nonstop_preference: event.target.value })}><option value="any">Any</option><option value="prefer">Prefer nonstop</option><option value="require">Nonstop only</option></select></label>
      <label>Cabin class<select value={(settings.default_travel_class as string) || "economy"} onChange={event => setSettings({ ...settings, default_travel_class: event.target.value })}><option value="economy">Economy</option><option value="premium_economy">Premium economy</option><option value="business">Business</option><option value="first">First</option></select></label>
      <button className="primary">Save settings</button>
    </form>}
    {message && <p className={failed ? "message error" : "message"}>{message}</p>}
  </details>;
}
