"use client";

import { useCallback, useEffect, useState } from "react";
import VisaAnswer, { type VisaTableAnswer } from "../VisaAnswer";

const API = (process.env.NEXT_PUBLIC_ARES_API_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
type Destination = { id: string; canonical_name: string; country_name?: string };
type Assessment = {
  visa_status: string; passport_nationality: string; travel_purpose: string;
  max_stay_days?: number | null; entry_conditions: string[]; source_authority?: string | null;
  source_url?: string | null; source_type: string; source_published_at?: string | null;
  evidence_checked_at: string; valid_until?: string | null; notes?: string | null;
  evidence_confidence: string; visa_fee_amount?: number | null; visa_fee_currency?: string | null;
  processing_days_min?: number | null; processing_days_max?: number | null;
  recommended_lead_days?: number | null;
};
type Item = Omit<Destination, "id"> & { destination_id: string; table_answer: VisaTableAnswer | null; assessment: Assessment | null; freshness: string; days_until_departure: number | null;
  application_warning?: { code: string; message: string; days_until_departure: number; required_lead_days: number } | null };
type VisaResponse = { passport_nationality: string | null; items: Item[]; note: string };
type SourceCapture = { id: string; page_title?: string | null; retrieved_at: string; content_sha256: string; extracted_text: string; note: string };
type RegistryRecheck = { sources_due: number; results: { registry_id: string; fetch_status: string; error?: string | null; page_title?: string | null }[]; note: string };
type Props = { tripId: string; destinations: Destination[]; passportNationality?: string };

async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(API + path, { ...init, credentials: "include",
    headers: { "Content-Type": "application/json", ...(init?.headers || {}) } });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || "Visa evidence request failed.");
  return body as T;
}
export default function VisaEvidence({ tripId, destinations, passportNationality = "" }: Props) {
  const [nationality, setNationality] = useState(passportNationality.toUpperCase());
  const [data, setData] = useState<VisaResponse | null>(null);
  const [destinationId, setDestinationId] = useState("");
  const [status, setStatus] = useState("unknown");
  const [sourceType, setSourceType] = useState("government");
  const [sourceAuthority, setSourceAuthority] = useState("");
  const [sourceUrl, setSourceUrl] = useState("");
  const [confidence, setConfidence] = useState("unverified");
  const [feeAmount, setFeeAmount] = useState("");
  const [feeCurrency, setFeeCurrency] = useState("INR");
  const [processingMin, setProcessingMin] = useState("");
  const [processingMax, setProcessingMax] = useState("");
  const [leadDays, setLeadDays] = useState("");
  const [maxStay, setMaxStay] = useState("");
  const [conditions, setConditions] = useState("");
  const [notes, setNotes] = useState("");
  const [publishedAt, setPublishedAt] = useState("");
  const [validUntil, setValidUntil] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [sourceBusy, setSourceBusy] = useState(false);
  const [sourceCapture, setSourceCapture] = useState<SourceCapture | null>(null);
  const [sourceCountryCode, setSourceCountryCode] = useState("");
  const [sourceInterval, setSourceInterval] = useState("168");
  const [registryBusy, setRegistryBusy] = useState(false);
  const [recheckResult, setRecheckResult] = useState<RegistryRecheck | null>(null);

  const refresh = useCallback(async () => {
    if (!tripId) return;
    setBusy(true); setError("");
    try {
      const query = nationality.trim() ? "?passport_nationality=" + encodeURIComponent(nationality.trim().toUpperCase()) : "";
      const result = await api<VisaResponse>("/api/trips/" + encodeURIComponent(tripId) + "/visa" + query);
      setData(result);
      if (!destinationId && result.items.length) setDestinationId(result.items[0].destination_id);
    } catch (err) { setError((err as Error).message); }
    finally { setBusy(false); }
  }, [tripId, nationality, destinationId]);

  useEffect(() => { setNationality(passportNationality.toUpperCase()); }, [passportNationality]);
  useEffect(() => { void refresh(); }, [refresh]);

  async function fetchSource() {
    setSourceBusy(true); setError(""); setNotice(""); setSourceCapture(null);
    try {
      if (!destinationId) throw new Error("Select a destination before fetching its source.");
      if (nationality.trim().length !== 3) throw new Error("Enter the three-letter passport nationality code.");
      if (!sourceUrl.trim()) throw new Error("Enter an official HTTPS source URL first.");
      const result = await api<SourceCapture>("/api/trips/" + encodeURIComponent(tripId) + "/visa/source-observations", {
        method: "POST",
        body: JSON.stringify({ destination_id: destinationId,
          passport_nationality: nationality.trim().toUpperCase(), source_url: sourceUrl.trim() }),
      });
      setSourceCapture(result);
      setNotice("Live source page captured. Review the extracted content before recording a visa assessment.");
    } catch (err) { setError((err as Error).message); }
    finally { setSourceBusy(false); }
  }

  async function saveSourceToRegistry() {
    setRegistryBusy(true); setError(""); setNotice(""); setRecheckResult(null);
    try {
      if (nationality.trim().length !== 3) throw new Error("Enter the three-letter passport nationality code.");
      if (sourceCountryCode.trim().length !== 2) throw new Error("Enter the destination country's ISO alpha-2 code.");
      if (!sourceUrl.trim() || !sourceAuthority.trim()) throw new Error("Enter the official source URL and authority.");
      await api("/api/visa/source-registry", { method: "POST", body: JSON.stringify({
        passport_nationality: nationality.trim().toUpperCase(),
        destination_country_code: sourceCountryCode.trim().toUpperCase(),
        source_authority: sourceAuthority.trim(), source_type: sourceType,
        source_url: sourceUrl.trim(), check_interval_hours: Number(sourceInterval),
      }) });
      setNotice("Official source added to the passport-specific registry.");
    } catch (err) { setError((err as Error).message); }
    finally { setRegistryBusy(false); }
  }

  async function recheckDueSources() {
    setRegistryBusy(true); setError(""); setNotice(""); setRecheckResult(null);
    try {
      if (nationality.trim().length !== 3) throw new Error("Enter the three-letter passport nationality code.");
      const result = await api<RegistryRecheck>("/api/trips/" + encodeURIComponent(tripId) + "/visa/source-observations/recheck-due", {
        method: "POST", body: JSON.stringify({ passport_nationality: nationality.trim().toUpperCase(), destination_id: destinationId || null }),
      });
      setRecheckResult(result);
      setNotice("Due official sources checked: " + result.sources_due + ".");
    } catch (err) { setError((err as Error).message); }
    finally { setRegistryBusy(false); }
  }

  async function save(event: React.FormEvent) {
    event.preventDefault(); setBusy(true); setError(""); setNotice("");
    try {
      if (nationality.trim().length !== 3) throw new Error("Enter the three-letter passport nationality code.");
      const payload = {
        destination_id: destinationId, passport_nationality: nationality.trim().toUpperCase(),
        visa_status: status, travel_purpose: "tourism", source_type: sourceType,
        source_authority: sourceAuthority.trim() || null, source_url: sourceUrl.trim() || null,
        evidence_confidence: confidence, visa_fee_amount: feeAmount === "" ? null : Number(feeAmount),
        visa_fee_currency: feeAmount === "" ? null : feeCurrency.toUpperCase(),
        processing_days_min: processingMin === "" ? null : Number(processingMin),
        processing_days_max: processingMax === "" ? null : Number(processingMax),
        recommended_lead_days: leadDays === "" ? null : Number(leadDays),
        max_stay_days: maxStay === "" ? null : Number(maxStay),
        entry_conditions: conditions.split("\n").map(x => x.trim()).filter(Boolean),
        source_published_at: publishedAt || null, valid_until: validUntil || null, notes: notes.trim() || null,
        evidence_checked_at: new Date().toISOString(),
      };
      await api("/api/trips/" + encodeURIComponent(tripId) + "/visa", { method: "POST", body: JSON.stringify(payload) });
      setNotice("Visa evidence snapshot saved. Refreshing the assessment…");
      await refresh();
    } catch (err) { setError((err as Error).message); }
    finally { setBusy(false); }
  }

  return <section className="panel visa-evidence">
    <div className="heading"><div><small>PHASE 2 · F7 VISA & ENTRY INTELLIGENCE</small><h2>Passport-specific entry requirements</h2></div>
      <button type="button" onClick={() => void refresh()} disabled={busy}>{busy ? "Refreshing…" : "Refresh evidence"}</button></div>
    <p className="muted">Record source-attributed visa rules for the selected passport nationality. ARES does not automatically determine visa eligibility: verify every assessment with the destination government or embassy before booking or travel.</p>
    <div className="visa-nationality"><label>Passport nationality (ISO alpha-3)<input maxLength={3} value={nationality} onChange={e => setNationality(e.target.value.toUpperCase())} placeholder="IND"/></label><button type="button" onClick={() => void refresh()} disabled={busy || nationality.trim().length !== 3}>Load nationality</button></div>
    {error && <p className="message error">{error}</p>}{notice && <p className="message success">{notice}</p>}
    {data && <div className="visa-summary">
      <article><small>DESTINATIONS</small><strong>{data.items.length}</strong></article>
      <article><small>FRESH ASSESSMENTS</small><strong>{data.items.filter(x => x.freshness === "fresh").length}</strong></article>
      <article><small>STALE / UNVERIFIED</small><strong>{data.items.filter(x => x.freshness !== "fresh").length}</strong></article>
      <article><small>APPLICATION WARNINGS</small><strong>{data.items.filter(x => x.application_warning).length}</strong></article>
    </div>}
    {data && <div className="visa-list">{data.items.map(item => <article key={item.destination_id}>
      <div className="visa-title"><div><b>{item.canonical_name}</b><small>{item.country_name || "Country not specified"} · {nationality || "Passport nationality not set"}</small></div>
        <span className={"visa-freshness " + item.freshness}>{item.freshness}</span></div>
      {(!nationality || nationality === "IND") && <VisaAnswer answer={item.table_answer} />}
      {item.assessment ? <>
        <div className="visa-facts">
          <div><small>ENTRY STATUS</small><strong>{item.assessment.visa_status.replaceAll("_", " ")}</strong></div>
          <div><small>MAXIMUM STAY</small><strong>{item.assessment.max_stay_days == null ? "Not recorded" : item.assessment.max_stay_days + " days"}</strong></div>
          <div><small>VISA FEE</small><strong>{item.assessment.visa_fee_amount == null ? "Not recorded" : item.assessment.visa_fee_currency + " " + item.assessment.visa_fee_amount.toLocaleString()}</strong></div>
          <div><small>PROCESSING TIME</small><strong>{item.assessment.processing_days_min == null && item.assessment.processing_days_max == null ? "Not recorded" : (item.assessment.processing_days_min ?? "?") + "–" + (item.assessment.processing_days_max ?? "?") + " days"}</strong></div>
          <div><small>RECOMMENDED LEAD</small><strong>{item.assessment.recommended_lead_days == null ? "Not recorded" : item.assessment.recommended_lead_days + " days"}</strong></div>
          <div><small>EVIDENCE CONFIDENCE</small><strong>{item.assessment.evidence_confidence}</strong></div>
        </div>
        <p className="visa-source"><b>Source:</b> {item.assessment.source_authority || "Not recorded"} · {item.assessment.source_type} · checked {item.assessment.evidence_checked_at?.slice(0, 10) || "unknown"}
          {item.assessment.source_url && <> · <a href={item.assessment.source_url} target="_blank" rel="noreferrer">Open source</a></>}</p>
        {item.assessment.entry_conditions?.length > 0 && <p className="visa-conditions"><b>Entry conditions:</b> {item.assessment.entry_conditions.join(" · ")}</p>}
        {item.application_warning && <p className="visa-warning"><b>Insufficient application time:</b> {item.application_warning.message} ({item.application_warning.days_until_departure} days to departure; recorded lead time {item.application_warning.required_lead_days} days.)</p>}
        {item.assessment.notes && <p className="visa-source">{item.assessment.notes}</p>}
      </> : <p className="muted">You have not recorded evidence of your own for this destination.</p>}
    </article>)}</div>}
    <form className="visa-entry-form" onSubmit={save}>
      <h3>Add an evidence snapshot</h3>
      <label>Destination<select value={destinationId} onChange={e => setDestinationId(e.target.value)} required><option value="">Select destination</option>{destinations.map(d => <option key={d.id} value={d.id}>{d.canonical_name}{d.country_name ? " · " + d.country_name : ""}</option>)}</select></label>
      <label>Entry status<select value={status} onChange={e => setStatus(e.target.value)}><option value="unknown">Unknown</option><option value="visa_free">Visa-free</option><option value="evisa">eVisa</option><option value="visa_on_arrival">Visa on arrival</option><option value="visa_required">Visa required</option><option value="transit_visa_may_apply">Transit visa may apply</option></select></label>
      <label>Source type<select value={sourceType} onChange={e => setSourceType(e.target.value)}><option value="government">Government</option><option value="embassy">Embassy</option><option value="airline">Airline</option><option value="iata">IATA</option><option value="other">Other</option></select></label>
      <label>Evidence confidence<select value={confidence} onChange={e => setConfidence(e.target.value)}><option value="unverified">Unverified</option><option value="low">Low</option><option value="medium">Medium</option><option value="high">High (government/embassy only)</option></select></label>
      <label>Source authority<input value={sourceAuthority} onChange={e => setSourceAuthority(e.target.value)} placeholder="Official immigration department"/></label>
      <label className="visa-wide">Official source URL<input type="url" value={sourceUrl} onChange={e => setSourceUrl(e.target.value)} placeholder="https://…"/></label>
      <div className="visa-wide"><button type="button" onClick={() => void fetchSource()} disabled={sourceBusy || busy || !destinationId || nationality.trim().length !== 3 || !sourceUrl.trim()}>{sourceBusy ? "Fetching official page…" : "Fetch live official source"}</button>
        <small className="visa-entry-note">Live retrieval is restricted to hostnames configured in the backend's ARES_VISA_OFFICIAL_HOSTS allowlist. Redirects and non-public network addresses are blocked.</small></div>
      <label>Destination country code (ISO alpha-2)<input maxLength={2} value={sourceCountryCode} onChange={e => setSourceCountryCode(e.target.value.toUpperCase())} placeholder="TH"/></label>
      <label>Recheck interval (hours)<input type="number" min="1" max="8760" value={sourceInterval} onChange={e => setSourceInterval(e.target.value)}/></label>
      <div className="visa-wide visa-registry-actions">
        <button type="button" onClick={() => void saveSourceToRegistry()} disabled={registryBusy || busy || nationality.trim().length !== 3 || sourceCountryCode.trim().length !== 2 || !sourceUrl.trim() || !sourceAuthority.trim()}>{registryBusy ? "Saving…" : "Save source to registry"}</button>
        <button type="button" onClick={() => void recheckDueSources()} disabled={registryBusy || busy || nationality.trim().length !== 3}>{registryBusy ? "Checking…" : "Recheck due registered sources"}</button>
        <small className="visa-entry-note">Registry entries are operator-curated. Rechecking fetches only entries due by their interval and matching this passport and trip destination. It does not update visa assessments.</small>
      </div>
      {recheckResult && <div className="visa-wide visa-source-capture"><b>Registry recheck: {recheckResult.sources_due} due source(s)</b>{recheckResult.results.map(item => <small key={item.registry_id}>{item.fetch_status.toUpperCase()} · {item.page_title || item.error || item.registry_id}</small>)}</div>}
      {sourceCapture && <div className="visa-wide visa-source-capture"><b>Captured source: {sourceCapture.page_title || "Untitled page"}</b><small>Retrieved {sourceCapture.retrieved_at.slice(0, 19).replace("T", " ")} UTC · SHA-256 {sourceCapture.content_sha256}</small><p>{sourceCapture.extracted_text}</p><small>Source capture is reference material only. It does not create or update a visa assessment.</small></div>}
      <label>Maximum stay (days)<input type="number" min="1" value={maxStay} onChange={e => setMaxStay(e.target.value)}/></label>
      <label>Visa fee amount<input type="number" min="0" step="0.01" value={feeAmount} onChange={e => setFeeAmount(e.target.value)}/></label>
      <label>Fee currency<input maxLength={3} value={feeCurrency} onChange={e => setFeeCurrency(e.target.value.toUpperCase())}/></label>
      <label>Processing min (days)<input type="number" min="0" value={processingMin} onChange={e => setProcessingMin(e.target.value)}/></label>
      <label>Processing max (days)<input type="number" min="0" value={processingMax} onChange={e => setProcessingMax(e.target.value)}/></label>
      <label>Recommended application lead (days)<input type="number" min="0" value={leadDays} onChange={e => setLeadDays(e.target.value)}/></label>
      <label>Source published date<input type="date" value={publishedAt} onChange={e => setPublishedAt(e.target.value)}/></label>
      <label>Source valid until<input type="date" value={validUntil} onChange={e => setValidUntil(e.target.value)}/></label>
      <label className="visa-wide">Entry conditions (one per line)<textarea rows={3} value={conditions} onChange={e => setConditions(e.target.value)} placeholder="Passport validity…&#10;Proof of onward travel…"/></label>
      <label className="visa-wide">Notes<textarea rows={3} value={notes} onChange={e => setNotes(e.target.value)} placeholder="Scope, exceptions, source context…"/></label>
      <p className="visa-entry-note">Fees and processing times are optional evidence, not estimates. Leave them blank when the official source does not state them. Saving creates an append-only snapshot and does not independently verify the URL or source content.</p>
      <button className="primary" disabled={busy || !tripId || !destinationId || nationality.trim().length !== 3}>Save visa evidence</button>
    </form>
    <p className="visa-entry-note">{data?.note || "No assessment loaded."}</p>
  </section>;
}
