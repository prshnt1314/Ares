const API = (process.env.NEXT_PUBLIC_ARES_API_URL || "http://127.0.0.1:8000").replace(/\/$/, "");

export async function api<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  const response = await fetch(API + path, {
    method, credentials: "include", cache: "no-store",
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
