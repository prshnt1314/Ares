import { useSyncExternalStore } from "react";

export const API = (process.env.NEXT_PUBLIC_ARES_API_URL || "http://127.0.0.1:8000").replace(/\/$/, "");

// The free Render server sleeps after about 15 minutes without visitors and needs up to a minute to start.
const SLEEPS_AFTER = 10 * 60 * 1000;
const GIVE_UP_AFTER = 2 * 60 * 1000;
const NO_ANSWER = "The server did not answer. Please try again in a minute.";

let lastAnswer = 0;
let waiting = 0;
let wakeUp: Promise<void> | null = null;
const listeners = new Set<() => void>();
const mayBeAsleep = () => Date.now() - lastAnswer > SLEEPS_AFTER;

function addWaiting(change: number) {
  waiting += change;
  listeners.forEach(listener => listener());
}

/** True while a request waits for the sleeping server. */
export function useWaking() {
  return useSyncExternalStore(
    listener => { listeners.add(listener); return () => listeners.delete(listener); },
    () => waiting > 0, () => false,
  );
}

// Render answers for a sleeping server with an HTML page. Our own errors are always JSON.
function fromGateway(response: Response) {
  return [502, 503, 504].includes(response.status) && !response.headers.get("content-type")?.includes("json");
}

async function knock() {
  const end = Date.now() + GIVE_UP_AFTER;
  while (Date.now() < end) {
    if (!navigator.onLine) throw new Error("You seem to be offline.");
    try {
      if (!fromGateway(await fetch(API + "/health", { cache: "no-store", signal: AbortSignal.timeout(30000) }))) return;
    } catch { /* Still starting. */ }
    await new Promise(resolve => setTimeout(resolve, 3000));
  }
  throw new Error(NO_ANSWER);
}

// All requests share one wake-up call.
function wake() {
  if (!wakeUp) {
    addWaiting(1);
    wakeUp = knock().finally(() => { wakeUp = null; addWaiting(-1); });
  }
  return wakeUp;
}

/** Like fetch, but it waits for a sleeping server. Only reads are sent twice, so nothing is saved twice. */
export async function request(path: string, init: RequestInit = {}): Promise<Response> {
  const reading = !init.method || init.method === "GET";
  const cold = mayBeAsleep();
  let counted = false;
  const slow = cold ? setTimeout(() => { counted = true; addWaiting(1); }, 4000) : undefined;
  try {
    if (cold && !reading) await wake();
    for (let attempt = 1; ; attempt++) {
      try {
        const response = await fetch(API + path, { credentials: "include", cache: "no-store", ...init });
        if (!fromGateway(response)) { lastAnswer = Date.now(); return response; }
      } catch (err) {
        if (init.signal?.aborted) throw err;
      }
      if (!reading || attempt === 2) throw new Error(NO_ANSWER);
      await wake();
    }
  } finally {
    clearTimeout(slow);
    if (counted) addWaiting(-1);
  }
}

export async function api<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  const response = await request(path, {
    method,
    ...(body === undefined ? {} : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    // FastAPI sends a list when a field is invalid.
    const detail = Array.isArray(data.detail) ? data.detail.map((item: { msg?: string }) => item.msg).join(". ") : data.detail;
    throw new Error(detail || "The request failed (" + response.status + ").");
  }
  return data as T;
}
