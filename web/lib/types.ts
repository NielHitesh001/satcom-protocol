export type ProtocolId =
  | "aodv"
  | "olsr"
  | "practical_predictive"
  | "predictive";

export type DataSourceId = "synthetic" | "celestrak" | "spacetrack";

export type TimeMode = "epoch" | "now";

export type TerminalRole = "user_terminal" | "ground_station";

export type FlowStatus = "active" | "delivered" | "dropped";

export interface SatelliteNode {
  id: string;
  norad_id?: string;
  NORAD_CAT_ID?: number;
  OBJECT_NAME?: string;
  EPOCH?: string;
  source?: string;
  age_hours?: number;
  freshness?: "fresh" | "stale";
  is_stale?: boolean;
  lat: number;
  lon: number;
  alt_km: number;
}

export interface TerminalNode {
  id: string;
  role: TerminalRole;
  lat: number;
  lon: number;
  alt_m?: number;
}

export interface HopDetail {
  from: string;
  to: string;
  range_km: number;
  elevation_deg: number | null;
  delay_ms: number;
}

export interface FlowRecord {
  id: string;
  src: string;
  dst: string;
  path: string[];
  hop_details?: HopDetail[];
  status: FlowStatus;
  latency_ms: number | null;
  hops: number;
  sent?: number;
  delivered?: number;
  dropped?: number;
  residual?: number;
}

export interface FrameMetrics {
  delivery_ratio: number;
  avg_latency_ms: number | null;
  control_overhead: number;
  control_bytes?: number;
  routing_state_bytes: number;
  packets_sent?: number;
  packets_delivered?: number;
  packets_dropped?: number;
  packets_residual?: number;
}

export interface SimulationFrame {
  t: number;
  step_index: number;
  total_steps: number;
  done: boolean;
  sats: SatelliteNode[];
  links: [string, string][];
  terminals: TerminalNode[];
  flows: FlowRecord[];
  metrics: FrameMetrics;
  source?: string;
  group?: string | null;
  element_epoch_utc?: string | null;
  age_hours?: number | null;
  is_stale?: boolean;
}

export interface ScenarioSummary {
  filename: string;
  name: string;
  protocol: string;
  duration_s: number;
  time_step_s: number;
  max_sats: number;
  has_constellation?: boolean;
}

export interface ScenarioDetailResponse {
  filename: string;
  scenario: Record<string, unknown>;
  terminals: TerminalNode[];
}

export interface ElementsPreviewResponse {
  source: DataSourceId;
  requested_source: DataSourceId;
  group: string;
  count: number;
  start_time_utc: string;
  time_mode: TimeMode;
  element_epoch_utc: string | null;
  fetched_utc: string | null;
  age_hours: number;
  is_stale: boolean;
  cache_hit: boolean;
  fallback_used: boolean;
  fallback_notice: string | null;
  sats: SatelliteNode[];
  links: [string, string][];
  terminals: TerminalNode[];
}

export interface StartRunRequest {
  scenario: string;
  protocol?: ProtocolId;
  max_sats?: number;
  duration_s?: number;
  time_step_s?: number;
  seed?: number;
  data_source?: DataSourceId;
  sat_group?: string;
  time_mode?: TimeMode;
}

export interface StartRunResponse {
  run_id: string;
  status: string;
  scenario: string;
  protocol: string;
  seed: number;
  data_source?: DataSourceId;
  requested_source?: DataSourceId;
  sat_group?: string;
  time_mode?: TimeMode;
  fallback_used?: boolean;
  fallback_notice?: string | null;
  element_epoch_utc?: string | null;
  fetched_utc?: string | null;
  age_hours?: number | null;
  is_stale?: boolean;
}

export interface RunFramesResponse {
  run_id: string;
  status: "running" | "completed" | "error";
  error: string | null;
  frames: SimulationFrame[];
  next_index: number;
  done: boolean;
}

export interface FlowResultRow {
  flow_id: string;
  src: string;
  dst: string;
  sent: number;
  delivered: number;
  dropped: number;
  residual: number;
  delivery_ratio: number;
  loss_ratio: number;
  mean_latency_s: number | null;
  median_latency_s: number | null;
  p95_latency_s: number | null;
  p99_latency_s: number | null;
  jitter_s: number | null;
  mean_hops: number | null;
}

export interface RunResultsResponse {
  run_id: string;
  flows: FlowResultRow[];
  manifest: Record<string, unknown>;
  csv_text: string;
  manifest_text: string;
}

export interface CompareProtocolResult {
  protocol: string;
  is_benchmark: boolean;
  summary: {
    protocol: string;
    delivery_ratio: number;
    loss_ratio: number;
    mean_latency_s: number | null;
    p95_latency_s: number | null;
    mean_hops: number | null;
    control_sent: number;
    control_airtime_bytes: number;
    peak_state_bytes_total: number;
    goodput_bps: number | null;
    packets_sent: number;
    packets_delivered: number;
    packets_dropped: number;
    packets_residual: number;
  };
}

export interface CompareResponse {
  scenario: string;
  seed: number;
  results: CompareProtocolResult[];
  data_source?: DataSourceId;
  sat_group?: string;
  fallback_used?: boolean;
  fallback_notice?: string | null;
}
