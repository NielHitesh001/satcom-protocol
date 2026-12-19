import type {
  CompareResponse,
  FlowRecord,
  FlowResultRow,
  HopDetail,
  ProtocolId,
  RunResultsResponse,
  SatelliteNode,
  ScenarioSummary,
  SimulationFrame,
  TerminalNode,
} from "./types";

export const MOCK_SCENARIOS: ScenarioSummary[] = [
  {
    filename: "mission_control.yaml",
    name: "mission_control_ut_gs",
    protocol: "predictive",
    duration_s: 120,
    time_step_s: 5,
    max_sats: 150,
    has_constellation: true,
  },
  {
    filename: "example.yaml",
    name: "example_small",
    protocol: "predictive",
    duration_s: 180,
    time_step_s: 15,
    max_sats: 15,
    has_constellation: false,
  },
  {
    filename: "walker_compare.yaml",
    name: "walker_compare_n30",
    protocol: "practical_predictive",
    duration_s: 120,
    time_step_s: 15,
    max_sats: 30,
    has_constellation: true,
  },
];

export const MOCK_TERMINALS: TerminalNode[] = [
  { id: "UT-PUNE", role: "user_terminal", lat: 16.8, lon: 75.7, alt_m: 560 },
  { id: "UT-BLR", role: "user_terminal", lat: 12.97, lon: 77.59, alt_m: 900 },
  { id: "GS-DEL", role: "ground_station", lat: 28.61, lon: 77.21, alt_m: 220 },
  { id: "UT-LON", role: "user_terminal", lat: 51.51, lon: -0.13, alt_m: 35 },
  { id: "GS-NYC", role: "ground_station", lat: 40.71, lon: -74.01, alt_m: 10 },
];

const PROTOCOL_PROFILES: Record<
  ProtocolId,
  {
    deliveryRatio: number;
    baseLatencyMs: number;
    ctrlPerStep: number;
    statePerSat: number;
    warmupSteps: number;
  }
> = {
  predictive: {
    deliveryRatio: 1.0,
    baseLatencyMs: 22.0,
    ctrlPerStep: 0,
    statePerSat: 256,
    warmupSteps: 0,
  },
  practical_predictive: {
    deliveryRatio: 0.96,
    baseLatencyMs: 23.4,
    ctrlPerStep: 240,
    statePerSat: 512,
    warmupSteps: 0,
  },
  aodv: {
    deliveryRatio: 0.84,
    baseLatencyMs: 31.2,
    ctrlPerStep: 380,
    statePerSat: 340,
    warmupSteps: 2,
  },
  olsr: {
    deliveryRatio: 0.91,
    baseLatencyMs: 24.8,
    ctrlPerStep: 14500,
    statePerSat: 1480,
    warmupSteps: 1,
  },
};

function wrapLon(lon: number): number {
  return ((((lon + 180) % 360) + 360) % 360) - 180;
}

function greatCircleKm(
  a: [number, number],
  b: [number, number],
  altAKm = 0,
  altBKm = 0
): number {
  const toRad = Math.PI / 180;
  const lat1 = a[0] * toRad;
  const lon1 = a[1] * toRad;
  const lat2 = b[0] * toRad;
  const lon2 = b[1] * toRad;
  const r1 = 6378.137 + altAKm;
  const r2 = 6378.137 + altBKm;
  const x1 = r1 * Math.cos(lat1) * Math.cos(lon1);
  const y1 = r1 * Math.cos(lat1) * Math.sin(lon1);
  const z1 = r1 * Math.sin(lat1);
  const x2 = r2 * Math.cos(lat2) * Math.cos(lon2);
  const y2 = r2 * Math.cos(lat2) * Math.sin(lon2);
  const z2 = r2 * Math.sin(lat2);
  return Math.hypot(x2 - x1, y2 - y1, z2 - z1);
}

function generateMockSats(count: number, t: number): SatelliteNode[] {
  const nPlanes = Math.min(10, Math.max(4, Math.round(Math.sqrt(count))));
  const perPlane = Math.max(1, Math.ceil(count / nPlanes));
  const sats: SatelliteNode[] = [];
  const inc = 53.0 * (Math.PI / 180);
  const omegaRadPerS = (2 * Math.PI) / (95 * 60); // ~95 min LEO orbit

  let idx = 0;
  for (let p = 0; p < nPlanes && sats.length < count; p++) {
    const raan = (360 * p) / nPlanes;
    for (let k = 0; k < perPlane && sats.length < count; k++) {
      idx++;
      const phase0 =
        (2 * Math.PI * k) / perPlane + (2 * Math.PI * p) / (nPlanes * perPlane);
      const u = phase0 + omegaRadPerS * t;
      const lat = Math.asin(Math.sin(inc) * Math.sin(u)) * (180 / Math.PI);
      const lonInPlane =
        Math.atan2(Math.cos(inc) * Math.sin(u), Math.cos(u)) * (180 / Math.PI);
      const earthRot = (360 / 86164) * t;
      const lon = wrapLon(raan + lonInPlane - earthRot);
      sats.push({
        id: `SYN-LEO-${90000 + idx}`,
        norad_id: String(90000 + idx),
        lat: Number(lat.toFixed(4)),
        lon: Number(lon.toFixed(4)),
        alt_km: 550,
      });
    }
  }
  return sats;
}

function buildMockFlow(
  id: string,
  srcTerminal: TerminalNode,
  dstTerminal: TerminalNode,
  sats: SatelliteNode[],
  stepIndex: number,
  totalSteps: number,
  t: number,
  profile: (typeof PROTOCOL_PROFILES)[ProtocolId],
  protocol: ProtocolId
): FlowRecord {
  const nearestSrc = [...sats]
    .sort(
      (a, b) =>
        greatCircleKm([srcTerminal.lat, srcTerminal.lon], [a.lat, a.lon], 0, a.alt_km) -
        greatCircleKm([srcTerminal.lat, srcTerminal.lon], [b.lat, b.lon], 0, b.alt_km)
    )[0];
  const nearestDst = [...sats]
    .sort(
      (a, b) =>
        greatCircleKm([dstTerminal.lat, dstTerminal.lon], [a.lat, a.lon], 0, a.alt_km) -
        greatCircleKm([dstTerminal.lat, dstTerminal.lon], [b.lat, b.lon], 0, b.alt_km)
    )[0];

  if (stepIndex < profile.warmupSteps || !nearestSrc || !nearestDst) {
    return {
      id,
      src: srcTerminal.id,
      dst: dstTerminal.id,
      path: [],
      hop_details: [],
      status: "active",
      latency_ms: null,
      hops: 0,
      sent: Math.max(1, stepIndex),
      delivered: 0,
      dropped: 0,
      residual: 0,
    };
  }

  // Pick 1-2 intermediate relay satellites near the midpoint
  const midLat = (nearestSrc.lat + nearestDst.lat) / 2;
  const midLon = wrapLon((nearestSrc.lon + nearestDst.lon) / 2);
  const relays = [...sats]
    .filter((s) => s.id !== nearestSrc.id && s.id !== nearestDst.id)
    .sort(
      (a, b) =>
        greatCircleKm([midLat, midLon], [a.lat, a.lon], 550, a.alt_km) -
        greatCircleKm([midLat, midLon], [b.lat, b.lon], 550, b.alt_km)
    );

  const hopsList: SatelliteNode[] = [nearestSrc];
  if (relays[0] && greatCircleKm([nearestSrc.lat, nearestSrc.lon], [nearestDst.lat, nearestDst.lon], 550, 550) > 1500) {
    hopsList.push(relays[0]);
  }
  if (relays[1] && greatCircleKm([nearestSrc.lat, nearestSrc.lon], [nearestDst.lat, nearestDst.lon], 550, 550) > 3200) {
    hopsList.push(relays[1]);
  }
  if (nearestDst.id !== nearestSrc.id) {
    hopsList.push(nearestDst);
  }
  if (protocol === "aodv" && relays[2] && stepIndex % 5 === 3) {
    hopsList.splice(1, 0, relays[2]);
  }

  const nodeById = new Map<string, { lat: number; lon: number; altKm: number }>();
  nodeById.set(srcTerminal.id, { lat: srcTerminal.lat, lon: srcTerminal.lon, altKm: 0 });
  nodeById.set(dstTerminal.id, { lat: dstTerminal.lat, lon: dstTerminal.lon, altKm: 0 });
  for (const s of hopsList) {
    nodeById.set(s.id, { lat: s.lat, lon: s.lon, altKm: s.alt_km });
  }

  const path = [srcTerminal.id, ...hopsList.map((s) => s.id), dstTerminal.id];
  const hopDetails: HopDetail[] = [];
  for (let i = 0; i < path.length - 1; i++) {
    const u = path[i];
    const v = path[i + 1];
    const nu = nodeById.get(u)!;
    const nv = nodeById.get(v)!;
    const rangeKm = Number(
      greatCircleKm([nu.lat, nu.lon], [nv.lat, nv.lon], nu.altKm, nv.altKm).toFixed(2)
    );
    const propMs = (rangeKm / 299792.458) * 1000 + 0.041;
    const isGround = u === srcTerminal.id || v === dstTerminal.id;
    const elev = isGround
      ? Number((24 + Math.max(0, 40 - rangeKm / 45)).toFixed(2))
      : null;
    hopDetails.push({
      from: u,
      to: v,
      range_km: rangeKm,
      elevation_deg: elev,
      delay_ms: Number(propMs.toFixed(3)),
    });
  }

  const totalDelayMs = Number(
    (
      hopDetails.reduce((acc, h) => acc + h.delay_ms, 0) +
      (protocol === "aodv" ? 5.2 : protocol === "olsr" ? 1.1 : 0)
    ).toFixed(2)
  );
  const sent = Math.max(1, Math.round(t * 0.5));
  const delivered = Math.round(sent * profile.deliveryRatio);
  const dropped = sent - delivered;

  return {
    id,
    src: srcTerminal.id,
    dst: dstTerminal.id,
    path,
    hop_details: hopDetails,
    status: stepIndex === totalSteps - 1 ? "delivered" : "active",
    latency_ms: totalDelayMs,
    hops: path.length - 1,
    sent,
    delivered,
    dropped,
    residual: 0,
  };
}

export function generateMockSimulation(params: {
  protocol: ProtocolId;
  maxSats: number;
  durationS: number;
  timeStepS: number;
  seed: number;
}): { frames: SimulationFrame[]; results: RunResultsResponse } {
  const { protocol, maxSats, durationS, timeStepS, seed } = params;
  const profile = PROTOCOL_PROFILES[protocol];
  const step = Math.max(1, timeStepS);
  const totalSteps = Math.max(2, Math.floor(durationS / step) + 1);
  const frames: SimulationFrame[] = [];

  for (let i = 0; i < totalSteps; i++) {
    const t = Math.min(durationS, i * step);
    const sats = generateMockSats(Math.min(maxSats, 200), t);

    // Build nearest-neighbor ISLs
    const links: [string, string][] = [];
    const seen = new Set<string>();
    for (let a = 0; a < sats.length; a++) {
      const sa = sats[a];
      const neighbors = sats
        .map((sb, b) => ({
          b,
          d: greatCircleKm([sa.lat, sa.lon], [sb.lat, sb.lon], sa.alt_km, sb.alt_km),
        }))
        .filter((x) => x.b !== a && x.d <= 3600)
        .sort((x, y) => x.d - y.d)
        .slice(0, 3);
      for (const n of neighbors) {
        const sb = sats[n.b];
        const key = sa.id < sb.id ? `${sa.id}|${sb.id}` : `${sb.id}|${sa.id}`;
        if (!seen.has(key)) {
          seen.add(key);
          links.push([sa.id, sb.id]);
        }
      }
    }

    const f1 = buildMockFlow("f1", MOCK_TERMINALS[0], MOCK_TERMINALS[2], sats, i, totalSteps, t, profile, protocol);
    const f2 = buildMockFlow("f2", MOCK_TERMINALS[3], MOCK_TERMINALS[4], sats, i, totalSteps, t, profile, protocol);
    const f3 = buildMockFlow("f3", MOCK_TERMINALS[1], MOCK_TERMINALS[2], sats, i, totalSteps, t, profile, protocol);
    const flows = [f1, f2, f3];

    const packetsSent = flows.reduce((acc, f) => acc + (f.sent ?? 0), 0);
    const packetsDelivered = flows.reduce((acc, f) => acc + (f.delivered ?? 0), 0);
    const packetsDropped = flows.reduce((acc, f) => acc + (f.dropped ?? 0), 0);
    const latencies = flows
      .map((f) => f.latency_ms)
      .filter((v): v is number => v !== null);

    frames.push({
      t,
      step_index: i,
      total_steps: totalSteps,
      done: i === totalSteps - 1,
      sats,
      links,
      terminals: MOCK_TERMINALS,
      flows,
      metrics: {
        delivery_ratio: packetsSent > 0 ? Number((packetsDelivered / packetsSent).toFixed(4)) : 0,
        avg_latency_ms:
          latencies.length > 0
            ? Number((latencies.reduce((a, b) => a + b, 0) / latencies.length).toFixed(2))
            : null,
        control_overhead: Math.round(profile.ctrlPerStep * (i + 1)),
        control_bytes: Math.round(profile.ctrlPerStep * (i + 1) * 48),
        routing_state_bytes: sats.length * profile.statePerSat,
        packets_sent: packetsSent,
        packets_delivered: packetsDelivered,
        packets_dropped: packetsDropped,
        packets_residual: 0,
      },
    });
  }

  const last = frames[frames.length - 1];
  const flowRows: FlowResultRow[] = last.flows.map((f) => {
    const sent = f.sent ?? 1;
    const delivered = f.delivered ?? 0;
    const dropped = f.dropped ?? 0;
    const latS = f.latency_ms !== null ? f.latency_ms / 1000 : null;
    return {
      flow_id: f.id,
      src: f.src,
      dst: f.dst,
      sent,
      delivered,
      dropped,
      residual: f.residual ?? 0,
      delivery_ratio: sent > 0 ? Number((delivered / sent).toFixed(4)) : 0,
      loss_ratio: sent > 0 ? Number((dropped / sent).toFixed(4)) : 0,
      mean_latency_s: latS,
      median_latency_s: latS,
      p95_latency_s: latS !== null ? Number((latS * 1.15).toFixed(4)) : null,
      p99_latency_s: latS !== null ? Number((latS * 1.22).toFixed(4)) : null,
      jitter_s: latS !== null ? 0.0021 : null,
      mean_hops: f.hops || null,
    };
  });

  const header =
    "flow_id,src,dst,sent,delivered,dropped,residual,delivery_ratio,loss_ratio,mean_latency_s,median_latency_s,p95_latency_s,p99_latency_s,jitter_s,mean_hops";
  const csvLines = [
    header,
    ...flowRows.map((r) =>
      [
        r.flow_id,
        r.src,
        r.dst,
        r.sent,
        r.delivered,
        r.dropped,
        r.residual,
        r.delivery_ratio,
        r.loss_ratio,
        r.mean_latency_s ?? "",
        r.median_latency_s ?? "",
        r.p95_latency_s ?? "",
        r.p99_latency_s ?? "",
        r.jitter_s ?? "",
        r.mean_hops ?? "",
      ].join(",")
    ),
  ];

  const manifest = {
    scenario: "mission_control_ut_gs (offline mock)",
    protocol,
    seed,
    duration_s: durationS,
    delivery_ratio: last.metrics.delivery_ratio,
    mean_latency_s:
      last.metrics.avg_latency_ms !== null
        ? last.metrics.avg_latency_ms / 1000
        : null,
    control_sent: last.metrics.control_overhead,
    peak_state_bytes_total: last.metrics.routing_state_bytes,
    mode: "offline_mock",
  };

  return {
    frames,
    results: {
      run_id: `mock-${protocol}-${seed}`,
      flows: flowRows,
      manifest,
      csv_text: csvLines.join("\n"),
      manifest_text: JSON.stringify(manifest, null, 2),
    },
  };
}

export function generateMockComparison(seed: number): CompareResponse {
  const protocols: ProtocolId[] = [
    "aodv",
    "olsr",
    "practical_predictive",
    "predictive",
  ];
  return {
    scenario: "mission_control_ut_gs (offline mock)",
    seed,
    results: protocols.map((proto) => {
      const p = PROTOCOL_PROFILES[proto];
      const sent = 156;
      const delivered = Math.round(sent * p.deliveryRatio);
      const dropped = sent - delivered;
      return {
        protocol: proto,
        is_benchmark: proto === "predictive",
        summary: {
          protocol: proto,
          delivery_ratio: Number((delivered / sent).toFixed(4)),
          loss_ratio: Number((dropped / sent).toFixed(4)),
          mean_latency_s: p.baseLatencyMs / 1000,
          p95_latency_s: (p.baseLatencyMs * 1.18) / 1000,
          mean_hops: proto === "aodv" ? 3.8 : 3.2,
          control_sent: p.ctrlPerStep * 25,
          control_airtime_bytes: p.ctrlPerStep * 25 * 48,
          peak_state_bytes_total: 150 * p.statePerSat,
          goodput_bps: Math.round((delivered * 512 * 8) / 120),
          packets_sent: sent,
          packets_delivered: delivered,
          packets_dropped: dropped,
          packets_residual: 0,
        },
      };
    }),
  };
}
