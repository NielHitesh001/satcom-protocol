import type {
  CompareResponse,
  DataSourceId,
  ElementsPreviewResponse,
  ProtocolId,
  RunFramesResponse,
  RunResultsResponse,
  ScenarioDetailResponse,
  ScenarioSummary,
  StartRunRequest,
  StartRunResponse,
  TimeMode,
} from "./types";

const FETCH_TIMEOUT_MS = 20000;
const CATALOG_TIMEOUT_MS = 30000;

export class ApiError extends Error {
  endpoint: string;
  statusCode?: number;

  constructor(endpoint: string, message: string, statusCode?: number) {
    super(message);
    this.name = "ApiError";
    this.endpoint = endpoint;
    this.statusCode = statusCode;
  }
}

export function getApiBaseUrl(): string {
  const configured =
    process.env.NEXT_PUBLIC_API_BASE || process.env.NEXT_PUBLIC_API_URL;
  if (configured && configured.trim()) {
    return configured.trim().replace(/\/+$/, "");
  }
  if (typeof window !== "undefined") {
    return "";
  }
  return (process.env.BACKEND_URL || "").trim().replace(/\/+$/, "");
}

export function hasExplicitDirectBackend(): boolean {
  return Boolean(
    (process.env.NEXT_PUBLIC_WS_URL || "").trim() ||
      (process.env.NEXT_PUBLIC_API_BASE || "").trim() ||
      (process.env.NEXT_PUBLIC_API_URL || "").trim()
  );
}

export function buildWsUrl(path: string): string | null {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const explicitWs = (process.env.NEXT_PUBLIC_WS_URL || "").trim();
  if (explicitWs) {
    return `${explicitWs.replace(/\/+$/, "")}${normalizedPath}`;
  }
  const explicitHttp = (
    process.env.NEXT_PUBLIC_API_BASE ||
    process.env.NEXT_PUBLIC_API_URL ||
    ""
  ).trim();
  if (explicitHttp) {
    const wsBase = explicitHttp.replace(/\/+$/, "").replace(/^http/i, "ws");
    return `${wsBase}${normalizedPath}`;
  }
  return null;
}

async function fetchJson<T>(
  path: string,
  init?: RequestInit,
  timeoutMs: number = FETCH_TIMEOUT_MS
): Promise<T> {
  const method = (init?.method || "GET").toUpperCase();
  const baseUrl = getApiBaseUrl();
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const url = `${baseUrl}${normalizedPath}`;
  const endpoint = `${method} ${url}`;

  const controller = new AbortController();
  const timer =
    typeof window !== "undefined"
      ? window.setTimeout(() => controller.abort(), timeoutMs)
      : null;

  try {
    const res = await fetch(url, {
      ...init,
      signal: controller.signal,
      headers: {
        "Content-Type": "application/json",
        ...(init?.headers || {}),
      },
    });
    if (!res.ok) {
      let errorEndpoint = endpoint;
      let detail = `HTTP ${res.status} ${res.statusText || ""}`.trim();
      try {
        const body = await res.json();
        if (body?.detail && typeof body.detail === "object") {
          if (body.detail.endpoint) {
            errorEndpoint = String(body.detail.endpoint);
          }
          if (body.detail.message) {
            detail = String(body.detail.message);
          }
        } else if (body?.detail) {
          detail = String(body.detail);
        }
      } catch {
        // ignore non-JSON error body
      }
      throw new ApiError(errorEndpoint, detail, res.status);
    }
    return (await res.json()) as T;
  } catch (err) {
    if (err instanceof ApiError) throw err;
    if (err instanceof DOMException && err.name === "AbortError") {
      throw new ApiError(
        endpoint,
        `Request timed out after ${timeoutMs / 1000}s`
      );
    }
    const msg =
      err instanceof Error
        ? err.message
        : "Network or CORS error reaching backend";
    throw new ApiError(endpoint, msg);
  } finally {
    if (timer !== null) {
      window.clearTimeout(timer);
    }
  }
}

export function fetchScenarios(): Promise<{
  scenarios: ScenarioSummary[];
  default_sat_group?: string;
}> {
  return fetchJson("/api/scenarios");
}

export function fetchScenarioDetail(
  name: string
): Promise<ScenarioDetailResponse> {
  return fetchJson(`/api/scenarios/${encodeURIComponent(name)}`);
}

export function fetchOrbitalElements(params: {
  scenario: string;
  source: DataSourceId;
  group?: string;
  max_sats?: number;
  time_mode?: TimeMode;
}): Promise<ElementsPreviewResponse> {
  const qs = new URLSearchParams();
  qs.set("scenario", params.scenario);
  qs.set("source", params.source);
  if (params.group && params.group.trim()) {
    qs.set("group", params.group.trim());
  }
  if (params.max_sats !== undefined) {
    qs.set("max_sats", String(params.max_sats));
  }
  if (params.time_mode) {
    qs.set("time_mode", params.time_mode);
  }
  return fetchJson(`/api/elements?${qs.toString()}`, undefined, CATALOG_TIMEOUT_MS);
}

export function startSimulationRun(
  req: StartRunRequest
): Promise<StartRunResponse> {
  return fetchJson(
    "/api/run",
    {
      method: "POST",
      body: JSON.stringify(req),
    },
    CATALOG_TIMEOUT_MS
  );
}

export function fetchRunFrames(
  runId: string,
  after: number
): Promise<RunFramesResponse> {
  return fetchJson(
    `/api/run/${encodeURIComponent(runId)}/frames?after=${encodeURIComponent(
      String(after)
    )}`
  );
}

export function fetchRunResults(runId: string): Promise<RunResultsResponse> {
  return fetchJson(`/api/run/${encodeURIComponent(runId)}/results`);
}

export function runProtocolComparison(params: {
  scenario: string;
  max_sats?: number;
  duration_s?: number;
  time_step_s?: number;
  seed?: number;
  protocols?: ProtocolId[];
  data_source?: DataSourceId;
  sat_group?: string;
  time_mode?: TimeMode;
}): Promise<CompareResponse> {
  return fetchJson(
    "/api/compare",
    {
      method: "POST",
      body: JSON.stringify(params),
    },
    60000
  );
}
