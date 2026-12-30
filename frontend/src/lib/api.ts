/** Thin fetch wrapper for /api/v1. Throws ApiError with the server's `detail` message. */

export class ApiError extends Error {
  status: number;
  detail: unknown;

  constructor(status: number, message: string, detail?: unknown) {
    super(message);
    this.status = status;
    this.detail = detail;
  }
}

type Json = Record<string, unknown> | unknown[] | string | number | boolean | null;

interface Options {
  method?: "GET" | "POST" | "PUT" | "DELETE" | "PATCH";
  body?: Json | object;
  signal?: AbortSignal;
}

function messageFrom(detail: unknown, fallback: string): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail) && detail.length > 0) {
    const first = detail[0] as { msg?: string; loc?: unknown[] };
    const field = Array.isArray(first.loc) ? first.loc[first.loc.length - 1] : undefined;
    if (first.msg) return field && field !== "body" ? `${String(field)}: ${first.msg}` : first.msg;
  }
  return fallback;
}

export async function api<T = unknown>(path: string, options: Options = {}): Promise<T> {
  const res = await fetch(`/api/v1${path}`, {
    method: options.method ?? (options.body !== undefined ? "POST" : "GET"),
    headers: options.body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
    credentials: "same-origin",
    signal: options.signal,
  });
  return read<T>(res);
}

/** A GET with the response's ETag (the library lists: the version the browser holds, to ask what changed since). */
export async function apiWithEtag<T = unknown>(path: string): Promise<{ data: T; etag: string | null }> {
  const res = await fetch(`/api/v1${path}`, { credentials: "same-origin" });
  return { data: await read<T>(res), etag: res.headers.get("etag") };
}

/** POST a file as the request body itself (application/octet-stream), e.g. a backup to restore. */
export async function apiUpload<T = unknown>(path: string, file: Blob): Promise<T> {
  const res = await fetch(`/api/v1${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/octet-stream" },
    body: file,
    credentials: "same-origin",
  });
  return read<T>(res);
}

async function read<T>(res: Response): Promise<T> {
  if (res.status === 204) return undefined as T;
  const text = await res.text();
  let data: { detail?: unknown } | undefined;
  try {
    data = text ? JSON.parse(text) : undefined;
  } catch {
    // not JSON: a plain-text error page ("Internal Server Error") or a proxy's HTML
    if (res.ok) throw new ApiError(res.status, "The server sent something that isn't JSON");
  }
  if (!res.ok) {
    const detail = data?.detail;
    throw new ApiError(res.status, messageFrom(detail, res.statusText || "Request failed"), detail);
  }
  return data as T;
}

export function errorMessage(error: unknown): string {
  if (error instanceof Error) return error.message;
  return "Something went wrong";
}
