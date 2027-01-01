"use client";

import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import Loading from "./Loading";
import { money } from "./legacy/DestinationCard";

type Cited = { sources: string[] };
type Guide = {
  place: string; currency: string; checked_at: string; summary: string; help: string; help_sources: string[];
  inr_per_unit: number | null; rate_date: string | null; needs_check: boolean;
  ratings: (Cited & { key: string; label: string; score: number | null; why: string })[];
  prices: (Cited & { label: string; amount: number; amount_to: number | null; per_person: boolean; note: string | null })[];
  pace: Cited & { text: string };
  things: (Cited & { name: string; cost: number | null; cost_to?: number; cost_note: string; tip: string; kids: boolean })[];
  photos: (Cited & { name: string; tip: string })[];
  warnings: (Cited & { level: "high" | "medium" | "low"; title: string; what: string; do: string })[];
  sources: Record<string, { name: string; url: string; kind: string }>;
};

/** The guide in a popup. Esc, the phone's Back button, the close button and a tap outside all close it. */
export default function PlaceGuidePopup({ title, destinationId, travellers, onClose }: {
  title: string; destinationId: string; travellers: number; onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    const element = dialog.current;
    if (element && !element.open) element.showModal();
    document.body.style.overflow = "hidden";
    // A history entry of its own, so that Back closes the popup and stays on the page.
    if (!window.history.state?.placeGuide) window.history.pushState({ ...window.history.state, placeGuide: true }, "");
    const back = () => close.current();
    window.addEventListener("popstate", back);
    return () => {
      window.removeEventListener("popstate", back);
      document.body.style.overflow = "";
    };
  }, []);
  const leave = () => window.history.back();

  return <dialog ref={dialog} className="guide-popup" aria-label={"Place guide: " + title}
    onCancel={event => { event.preventDefault(); leave(); }}
    onClick={event => { if (event.target === dialog.current) leave(); }}>
    <div className="guide-popup-body">
      <header><h3>{title}</h3><button type="button" onClick={leave} aria-label="Close place guide">✕</button></header>
      <PlaceGuide destinationId={destinationId} travellers={travellers} />
    </div>
  </dialog>;
}

function PlaceGuide({ destinationId, travellers }: { destinationId: string; travellers: number }) {
  const [guide, setGuide] = useState<Guide | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    api<Guide>("/api/destinations/" + encodeURIComponent(destinationId) + "/guide")
      .then(body => { if (active) setGuide(body); })
      .catch(err => { if (active) setError((err as Error).message); });
    return () => { active = false; };
  }, [destinationId]);

  if (error) return <p className="message error">{error}</p>;
  if (!guide) return <Loading text="Loading the guide…" />;

  const numbers = Object.keys(guide.sources);
  const cite = (keys: string[]) => <span className="cite">{keys.map(key =>
    <a key={key} href={guide.sources[key].url} target="_blank" rel="noreferrer" title={guide.sources[key].name}>[{numbers.indexOf(key) + 1}]</a>)}</span>;
  const abroad = guide.currency !== "INR";
  const local = (from: number, to?: number | null) => guide.currency + " " + from.toLocaleString("en-IN") + (to ? " – " + to.toLocaleString("en-IN") : "");
  const rupees = (from: number, to?: number | null, people = 1) => {
    const rate = guide.inr_per_unit;
    return rate == null ? null : money(from * rate * people) + (to ? " – " + money(to * rate * people) : "");
  };

  const price = (item: Guide["things"][number]) => {
    if (item.cost == null) return item.cost_note ? "Price " + item.cost_note : "Price not found";
    const inRupees = rupees(item.cost, item.cost_to);
    const amount = item.cost === 0 ? "Free" : !inRupees ? local(item.cost, item.cost_to) : abroad ? inRupees + " (" + local(item.cost, item.cost_to) + ")" : inRupees;
    return amount + (item.cost_note ? (item.cost === 0 ? " " : ", ") + item.cost_note : "");
  };

  return <section className="place-guide" aria-label={"Guide to " + guide.place}>
    <p className="guide-summary">{guide.summary}</p>
    {guide.needs_check && <p className="message">This guide was last checked on {guide.checked_at}. Prices and rules may have changed.</p>}

    <h4>How it feels</h4>
    <ul className="guide-ratings">{guide.ratings.map(item => <li key={item.key}>
      <div><b>{item.label}</b><span className={"guide-score s" + (item.score ?? 0)}>{item.score == null ? "Not rated" : item.score + "/5"}</span></div>
      <p>{item.why} {cite(item.sources)}</p>
    </li>)}</ul>

    <h4>Watch out for</h4>
    <ul className="guide-warnings">{guide.warnings.map(item => <li key={item.title} className={item.level}>
      <b>{item.title}</b><p>{item.what} <strong>{item.do}</strong> {cite(item.sources)}</p>
    </li>)}</ul>
    <p>{guide.help} {cite(guide.help_sources)}</p>

    <h4>What things cost</h4>
    <div className="tablebox"><table><thead><tr><th>Item</th><th>Price</th>{travellers > 1 && guide.inr_per_unit != null && <th>For {travellers}</th>}</tr></thead>
      <tbody>{guide.prices.map(item => <tr key={item.label}>
        <td>{item.label}{item.note && <small>{item.note}</small>} {cite(item.sources)}</td>
        <td>{rupees(item.amount, item.amount_to) || local(item.amount, item.amount_to)}{abroad && guide.inr_per_unit != null && <small>{local(item.amount, item.amount_to)}</small>}</td>
        {travellers > 1 && guide.inr_per_unit != null && <td>{item.per_person ? rupees(item.amount, item.amount_to, travellers) : "—"}</td>}
      </tr>)}</tbody></table></div>
    <p className="muted">{!abroad ? "" : guide.inr_per_unit == null ? "No exchange rate is stored yet, so prices are in " + guide.currency + ". " : "1 " + guide.currency + " = " + money2(guide.inr_per_unit) + (guide.rate_date ? ", rate of " + guide.rate_date : "") + ". Your card or money changer adds a few percent. "}Children are counted as adults.</p>

    <h4>Things to do</h4>
    <p>{guide.pace.text} {cite(guide.pace.sources)}</p>
    <ul className="guide-list">{guide.things.map(item => <li key={item.name}>
      <b>{item.name}</b>{item.kids && <span className="guide-tag">Good with kids</span>}
      <p>{price(item)}. {item.tip} {cite(item.sources)}</p>
    </li>)}</ul>

    <h4>Photos and stories</h4>
    <ul className="guide-list">{guide.photos.map(item => <li key={item.name}><b>{item.name}</b><p>{item.tip} {cite(item.sources)}</p></li>)}</ul>

    <details><summary>Sources · checked {guide.checked_at}</summary>
      <ol>{numbers.map(key => <li key={key}><a href={guide.sources[key].url} target="_blank" rel="noreferrer">{guide.sources[key].name}</a> ({guide.sources[key].kind})</li>)}</ol>
      <p>The ratings are Ares&apos;s own judgement from these sources, not user reviews.</p>
    </details>
  </section>;
}

function money2(value: number) {
  return "₹" + value.toLocaleString("en-IN", { maximumFractionDigits: value < 1 ? 4 : 2 });
}
