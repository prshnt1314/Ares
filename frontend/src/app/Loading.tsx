import { useWaking } from "./api";

/** A spinner. It explains a long wait when the sleeping server has to start first. */
export default function Loading({ text }: { text: string }) {
  const waking = useWaking();
  return <p className="loading" role="status"><span className="spinner" aria-hidden="true" />{waking ? "Waking up the server. This can take up to a minute…" : text}</p>;
}
