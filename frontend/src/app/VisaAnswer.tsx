export type VisaTableAnswer = {
  status: string;
  stay_text?: string;
  fee_text?: string;
  wait_text?: string;
  evidence?: string;
  checked_at?: string;
  check_again?: boolean;
  check_again_reason?: string | null;
  too_late_to_apply?: boolean;
  days_until_departure?: number | null;
  next_change?: { effective_from: string; status: string } | null;
  sources?: { name: string; url: string }[];
  note?: string;
};

const LABELS: Record<string, string> = {
  domestic: "No visa needed (India)",
  visa_free: "No visa needed",
  visa_on_arrival: "Visa on arrival",
  eta: "Online permit needed",
  evisa: "E-visa needed",
  visa_required: "Visa needed in advance",
};

function day(value: string) {
  return new Date(value + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
}

export default function VisaAnswer({ answer }: { answer?: VisaTableAnswer | null }) {
  if (!answer) return <p className="visa-answer muted">Visa: no answer stored for this country. Check with its embassy.</p>;
  const label = LABELS[answer.status] || answer.status;
  if (answer.status === "domestic") return <p className="visa-answer"><b>{label}</b></p>;
  return (
    <div className="visa-answer">
      <b>{label}</b>
      <span>Stay: {answer.stay_text} · Fee per person: {answer.fee_text} · Wait: {answer.wait_text}</span>
      {answer.next_change && <span className="visa-alert">Changes on {day(answer.next_change.effective_from)}: {(LABELS[answer.next_change.status] || answer.next_change.status).toLowerCase()}</span>}
      {answer.too_late_to_apply && <span className="visa-alert">Only {answer.days_until_departure} days until departure, which is less than this visa can take.</span>}
      {answer.check_again && <span className="visa-alert">Check again: {answer.check_again_reason === "sources_disagree" ? "sources disagree" : "last checked over 90 days ago"}</span>}
      <details>
        <summary>For Indian passports · checked {answer.checked_at ? day(answer.checked_at) : "date unknown"}{answer.evidence === "partly_official" ? " · partly from unofficial sources" : ""}</summary>
        {answer.note && <p>{answer.note}</p>}
        <p>Sources: {(answer.sources || []).map((source, index) => <span key={source.url}>{index > 0 && ", "}<a href={source.url} target="_blank" rel="noreferrer">{source.name}</a></span>)}</p>
        <p>This is not an entry guarantee. Check the official site before booking.</p>
      </details>
    </div>
  );
}
