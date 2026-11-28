import { mockFetch } from "./mock.js";

export const MOCK = new URLSearchParams(location.search).get("mock") === "1";

export class ApiError extends Error {
  constructor(status, message, detail = null) {
    super(message);
    this.status = status;
    this.detail = detail;
  }
}

export async function api(method, path, body) {
  if (MOCK) return mockFetch(method, path, body);
  const init = { method, headers: {} };
  if (body instanceof FormData) init.body = body;
  else if (body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  const res = await fetch(path, init);
  const text = await res.text();
  const data = text ? safeJson(text) : null;
  if (!res.ok) {
    const detail = data?.detail ?? null;
    throw new ApiError(res.status, typeof detail === "string" ? detail : detail?.message ?? (detail ? JSON.stringify(detail) : text || res.statusText), detail);
  }
  return data;
}

function safeJson(text) {
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

// Polls a background run until it finishes; onProgress receives the progress text.
export async function waitRun(runId, onProgress = () => {}) {
  for (let delay = 400; ; delay = Math.min(delay * 1.3, 2000)) {
    const run = await api("GET", `/api/runs/${runId}`);
    onProgress(run.progress || run.status, run);
    if (run.status === "done") return run.result;
    if (run.status === "error") throw new ApiError(500, run.error || "Run failed");
    await new Promise((r) => setTimeout(r, delay));
  }
}

export async function startAndWait(method, path, body, onProgress) {
  const { run_id } = await api(method, path, body);
  return waitRun(run_id, onProgress);
}

// Mock mode serves scene backgrounds bundled under fixtures/backgrounds by file name.
export const assetUrl = (path) =>
  !path ? null : MOCK ? `/static/fixtures/backgrounds/${path.split("/").pop()}` : `/api/assets?path=${encodeURIComponent(path)}`;
