// api.ts — every call through here: X-Aura-App on everything, one parse.
import type { HelloReply } from "../api/types.gen";

export const API_MISMATCH = "api_mismatch";

export class ApiMismatch extends Error {
  constructor() { super("Aura API mismatch"); this.name = "ApiMismatch"; }
}

// All API replies (success and error) carry the server protocol version.
// Use this at raw-fetch seams too, before accepting the response payload.
export function requireApiVersion(res: Response): Response {
  if (res.headers.get("X-Aura-API") !== "1") throw new ApiMismatch();
  return res;
}

export async function fetchApi(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const result = await fetch(input, init);
  return requireApiVersion(result);
}

export async function api<T = unknown>(
  path: string,
  init: RequestInit = {}
): Promise<{ status: number; data: T | null; error: string | null }> {
  let res!: Response;
  let raw!: string;
  try {
    res = await fetch(path.startsWith("/api") ? path : `/api/v1${path}`, {
      cache: "no-store",
      ...init,
      headers: { "Content-Type": "application/json", "X-Aura-App": "1", ...(init.headers || {}) },
    });
    requireApiVersion(res);
    raw = await res.text();
  } catch (cause) {
    if (cause instanceof ApiMismatch)
      return { status: res.status, data: null, error: API_MISMATCH };
    // A lost engine is a recoverable state, not an unhandled rejection in an
    // onMount/effect promise (which can tear down the whole Svelte surface).
    return { status: 0, data: null, error: "server unreachable" };
  }
  const ct = res.headers.get("Content-Type") || "";
  let data: T | null = null;
  let error: string | null = null;
  try {
    data = ct.includes("json") ? (JSON.parse(raw) as T) : null;
    if (data && typeof (data as { error?: unknown }).error === "string")
      error = (data as unknown as { error: string }).error;
  } catch {
    error = `bad reply (${res.status})`;
  }
  if (!res.ok && !error) error = `request failed (${res.status})`;
  return { status: res.status, data, error };
}

export async function hello(): Promise<HelloReply | { error: string; kind: "api_mismatch" | "unavailable" }> {
  const r = await api<HelloReply>("/hello");
  if (r.error === API_MISMATCH)
    return { error: "the app in this tab and the running Aura are different generations — restart `aura app`", kind: "api_mismatch" };
  if (r.data && typeof r.data.api === "number") {
    if (r.data.api !== 1)
      return { error: "the app in this tab and the running Aura are different generations — restart `aura app`", kind: "api_mismatch" };
    return r.data;
  }
  return { error: r.error ?? "no hello", kind: "unavailable" };
}
