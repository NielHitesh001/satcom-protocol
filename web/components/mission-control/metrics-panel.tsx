"use client"

import { useMemo, useState } from "react"
import { Loader2 } from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import type { MetricsPoint } from "@/hooks/use-simulation-stream"
import { logUiAction } from "@/lib/dev-log"
import type {
  CompareResponse,
  DataSourceId,
  FrameMetrics,
  ProtocolId,
  RunResultsResponse,
} from "@/lib/types"

type LiveMetricKey = "latency" | "delivery" | "control"
type CompareMetricKey = "delivery" | "latency" | "control" | "hops"

function formatLatencyMs(val: number | null): string {
  if (val === null || !Number.isFinite(val)) return "—"
  if (val > 0 && val < 0.05) return "<0.1 ms"
  return `${val.toFixed(1)} ms`
}

function downloadTextFile(filename: string, content: string, mime: string) {
  const blob = new Blob([content], { type: mime })
  const url = URL.createObjectURL(blob)
  const a = document.createElement("a")
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}

export function StatStrip({ metrics }: { metrics: FrameMetrics | null }) {
  const sent = metrics?.packets_sent ?? 0
  const delivered = metrics?.packets_delivered ?? 0
  const dropped = metrics?.packets_dropped ?? 0
  const residual = metrics?.packets_residual ?? 0

  return (
    <section
      aria-label="Key telemetry"
      className="grid grid-cols-2 gap-3 lg:grid-cols-4"
    >
      <div className="flex flex-col rounded-[12px] border border-border bg-[#19191b] p-4">
        <span className="text-xs text-[#a1a1a6]">Delivery ratio</span>
        <span className="mt-2 font-mono text-[28px] leading-none font-medium tabular-nums text-foreground">
          {metrics ? `${(metrics.delivery_ratio * 100).toFixed(1)}%` : "—"}
        </span>
        <span className="mt-2 truncate font-mono text-xs tabular-nums text-muted-foreground">
          {metrics
            ? `${delivered.toLocaleString()} of ${sent.toLocaleString()} packets`
            : "Awaiting run"}
        </span>
      </div>

      <div className="flex flex-col rounded-[12px] border border-border bg-[#19191b] p-4">
        <span className="text-xs text-[#a1a1a6]">Mean latency</span>
        <span className="mt-2 font-mono text-[28px] leading-none font-medium tabular-nums text-foreground">
          {formatLatencyMs(metrics?.avg_latency_ms ?? null)}
        </span>
        <span className="mt-2 truncate font-mono text-xs text-muted-foreground">
          Prop + serialization
        </span>
      </div>

      <div className="flex flex-col rounded-[12px] border border-border bg-[#19191b] p-4">
        <span className="text-xs text-[#a1a1a6]">Packet accounting</span>
        <span className="mt-2 font-mono text-[28px] leading-none font-medium tabular-nums text-foreground">
          {metrics ? `${sent.toLocaleString()} sent` : "—"}
        </span>
        <span className="mt-2 truncate font-mono text-xs tabular-nums text-muted-foreground">
          {metrics
            ? `${delivered} del · ${dropped} drop · ${residual} res`
            : "sent = del + drop + res"}
        </span>
      </div>

      <div className="flex flex-col rounded-[12px] border border-border bg-[#19191b] p-4">
        <span className="text-xs text-[#a1a1a6]">Control overhead</span>
        <span className="mt-2 font-mono text-[28px] leading-none font-medium tabular-nums text-foreground">
          {metrics ? `${metrics.control_overhead.toLocaleString()} msgs` : "—"}
        </span>
        <span className="mt-2 truncate font-mono text-xs tabular-nums text-muted-foreground">
          {metrics
            ? `${((metrics.control_bytes ?? 0) / 1024).toFixed(1)} KB ctrl · ${(metrics.routing_state_bytes / 1024).toFixed(1)} KB state`
            : "Messages and routing state"}
        </span>
      </div>
    </section>
  )
}

const LIVE_SERIES: {
  key: LiveMetricKey
  label: string
  unit: string
  extract: (p: MetricsPoint) => number | null
  formatTick: (v: number) => string
  formatValue: (v: number | null) => string
}[] = [
  {
    key: "latency",
    label: "Latency (ms)",
    unit: "ms",
    extract: (p) => p.avg_latency_ms,
    formatTick: (v) => `${v.toFixed(1)}`,
    formatValue: (v) => formatLatencyMs(v),
  },
  {
    key: "delivery",
    label: "Delivery (%)",
    unit: "%",
    extract: (p) => p.delivery_ratio * 100,
    formatTick: (v) => `${v.toFixed(0)}%`,
    formatValue: (v) => (v !== null ? `${v.toFixed(1)}%` : "—"),
  },
  {
    key: "control",
    label: "Control msgs",
    unit: "msgs",
    extract: (p) => p.control_overhead,
    formatTick: (v) =>
      v >= 1000 ? `${(v / 1000).toFixed(1)}k` : `${Math.round(v)}`,
    formatValue: (v) => (v !== null ? `${Math.round(v).toLocaleString()}` : "—"),
  },
]

function getModelSpecs(dataSource: DataSourceId): { label: string; value: string }[] {
  const isReal = dataSource !== "synthetic"
  return [
    {
      label: "Orbital propagator",
      value: isReal
        ? "SGP4 (OMM JSON) → Vallado IAU TEME→ITRS → WGS-84"
        : "SGP4 TEME → GMST ECEF (approx) → WGS-84",
    },
    {
      label: "Motion rendering",
      value: "Linear interpolation between topology steps",
    },
    {
      label: "Delay model",
      value: "Light-time propagation and bit-rate serialization",
    },
    {
      label: "Packet invariant",
      value: "sent = delivered + dropped + residual",
    },
    {
      label: "Protocol fidelity",
      value: "Simplified non-RFC research models",
    },
    {
      label: "Benchmark rule",
      value: "Predictive has zero control cost (non-deployable)",
    },
  ]
}

export function LiveTelemetrySection({
  history,
  simTimeS,
  durationS,
  dataSource = "synthetic",
}: {
  history: MetricsPoint[]
  simTimeS: number
  durationS: number
  dataSource?: DataSourceId
}) {
  const modelSpecs = useMemo(() => getModelSpecs(dataSource), [dataSource])
  const [metricKey, setMetricKey] = useState<LiveMetricKey>("latency")
  const spec = LIVE_SERIES.find((s) => s.key === metricKey) ?? LIVE_SERIES[0]

  const chart = useMemo(() => {
    const W = 720
    const H = 264
    const padL = 56
    const padR = 16
    const padT = 16
    const padB = 32
    const plotW = W - padL - padR
    const plotH = H - padT - padB

    const points = history
      .map((p) => ({ t: p.t, y: spec.extract(p) }))
      .filter((d): d is { t: number; y: number } => d.y !== null && Number.isFinite(d.y))

    if (points.length < 2) return null

    const minT = Math.min(0, points[0].t)
    const maxT = Math.max(durationS, points[points.length - 1].t, minT + 1)

    let minY = Math.min(...points.map((p) => p.y))
    let maxY = Math.max(...points.map((p) => p.y))
    if (spec.key === "delivery") {
      minY = 0
      maxY = 100
    } else if (Math.abs(maxY - minY) < 1e-6) {
      minY = Math.max(0, minY * 0.8)
      maxY = minY + Math.max(1, maxY * 0.4)
    } else {
      const margin = (maxY - minY) * 0.12
      minY = Math.max(0, minY - margin)
      maxY = maxY + margin
    }

    const xOf = (t: number) => padL + ((t - minT) / (maxT - minT)) * plotW
    const yOf = (y: number) => padT + (1 - (y - minY) / (maxY - minY)) * plotH

    const linePath = points
      .map((p, i) => `${i === 0 ? "M" : "L"}${xOf(p.t).toFixed(1)},${yOf(p.y).toFixed(1)}`)
      .join(" ")
    const areaPath = `${linePath} L${xOf(points[points.length - 1].t).toFixed(1)},${(padT + plotH).toFixed(1)} L${xOf(points[0].t).toFixed(1)},${(padT + plotH).toFixed(1)} Z`

    const yTicks = [0, 0.25, 0.5, 0.75, 1].map((f) => {
      const val = minY + (maxY - minY) * (1 - f)
      return { y: padT + plotH * f, label: spec.formatTick(val) }
    })

    const xTicks = [0, 0.25, 0.5, 0.75, 1].map((f) => {
      const tVal = minT + (maxT - minT) * f
      return { x: padL + plotW * f, label: `${Math.round(tVal)}s` }
    })

    const clampedT = Math.max(minT, Math.min(maxT, simTimeS))
    const playheadX = xOf(clampedT)

    let activePoint = points[0]
    let bestDist = Infinity
    for (const pt of points) {
      const d = Math.abs(pt.t - clampedT)
      if (d <= bestDist) {
        bestDist = d
        activePoint = pt
      }
    }

    return {
      W,
      H,
      padL,
      padR,
      padT,
      plotW,
      plotH,
      linePath,
      areaPath,
      yTicks,
      xTicks,
      playheadX,
      activePoint,
      activePx: xOf(activePoint.t),
      activePy: yOf(activePoint.y),
    }
  }, [durationS, history, simTimeS, spec])

  return (
    <section className="grid grid-cols-1 gap-4 xl:grid-cols-12">
      <div className="flex flex-col rounded-[16px] border border-border bg-[#19191b] p-5 xl:col-span-8">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-baseline gap-3">
            <h2 className="text-sm font-medium text-foreground">
              Telemetry over time
            </h2>
            {chart && (
              <span className="font-mono text-xs tabular-nums text-[#a1a1a6]">
                {spec.formatValue(chart.activePoint.y)} at{" "}
                {chart.activePoint.t.toFixed(1)} s
              </span>
            )}
          </div>

          <div
            className="flex items-center gap-1 rounded-[10px] border border-border bg-[#0f0f10] p-1"
            role="group"
            aria-label="Select telemetry series"
          >
            {LIVE_SERIES.map((s) => {
              const active = s.key === metricKey
              return (
                <button
                  key={s.key}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setMetricKey(s.key)}
                  className={`h-6 rounded-[6px] px-2.5 text-xs font-medium transition-colors duration-150 ease-[cubic-bezier(0.22,1,0.36,1)] ${
                    active
                      ? "bg-[#232325] text-foreground shadow-[inset_0_1px_0_rgba(255,255,255,0.08)]"
                      : "text-muted-foreground hover:text-foreground"
                  }`}
                >
                  {s.label}
                </button>
              )
            })}
          </div>
        </div>

        <div className="h-[280px] w-full">
          {chart ? (
            <svg
              viewBox={`0 0 ${chart.W} ${chart.H}`}
              className="h-full w-full"
              role="img"
              aria-label={`${spec.label} over simulation time`}
            >
              <defs>
                <linearGradient
                  id="telemetry-area-fill"
                  x1="0"
                  y1="0"
                  x2="0"
                  y2="1"
                >
                  <stop offset="0%" stopColor="#4da3ff" stopOpacity="0.09" />
                  <stop offset="100%" stopColor="#4da3ff" stopOpacity="0" />
                </linearGradient>
              </defs>

              {chart.yTicks.map((tick) => (
                <g key={`y-${tick.y}`}>
                  <line
                    x1={chart.padL}
                    y1={tick.y}
                    x2={chart.padL + chart.plotW}
                    y2={tick.y}
                    stroke="rgba(237,237,237,0.06)"
                    strokeWidth="1"
                  />
                  <text
                    x={chart.padL - 8}
                    y={tick.y + 4}
                    textAnchor="end"
                    fill="#85858b"
                    fontSize="12"
                    fontFamily="var(--font-ibm-plex-mono), monospace"
                    style={{ fontVariantNumeric: "tabular-nums" }}
                  >
                    {tick.label}
                  </text>
                </g>
              ))}

              {chart.xTicks.map((tick) => (
                <text
                  key={`x-${tick.x}`}
                  x={tick.x}
                  y={chart.H - 8}
                  textAnchor="middle"
                  fill="#85858b"
                  fontSize="12"
                  fontFamily="var(--font-ibm-plex-mono), monospace"
                  style={{ fontVariantNumeric: "tabular-nums" }}
                >
                  {tick.label}
                </text>
              ))}

              <path d={chart.areaPath} fill="url(#telemetry-area-fill)" />
              <path
                d={chart.linePath}
                fill="none"
                stroke="#4da3ff"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
              />

              <line
                x1={chart.playheadX}
                y1={chart.padT}
                x2={chart.playheadX}
                y2={chart.padT + chart.plotH}
                stroke="rgba(237,237,237,0.18)"
                strokeWidth="1"
                strokeDasharray="3 3"
              />

              <circle
                cx={chart.activePx}
                cy={chart.activePy}
                r="4"
                fill="#4da3ff"
                stroke="#19191b"
                strokeWidth="2"
              />
            </svg>
          ) : (
            <div className="flex h-full items-center justify-center rounded-[10px] border border-border bg-[#141415] px-4 text-center text-[13px] text-muted-foreground">
              Run simulation to plot time-series telemetry
            </div>
          )}
        </div>
      </div>

      <div className="flex flex-col rounded-[16px] border border-border bg-[#19191b] p-5 xl:col-span-4">
        <h2 className="mb-3 text-sm font-medium text-foreground">
          Model specifications
        </h2>
        <dl className="divide-y divide-border text-xs">
          {modelSpecs.map((row) => (
            <div
              key={row.label}
              className="flex flex-col gap-1 py-2.5 first:pt-1 last:pb-0"
            >
              <dt className="text-muted-foreground">{row.label}</dt>
              <dd className="font-mono text-xs text-foreground">{row.value}</dd>
            </div>
          ))}
        </dl>
      </div>
    </section>
  )
}

const COMPARE_METRICS: {
  key: CompareMetricKey
  label: string
  extract: (r: CompareResponse["results"][0]) => number | null
  format: (v: number | null) => string
}[] = [
  {
    key: "delivery",
    label: "Delivery ratio",
    extract: (r) => r.summary.delivery_ratio * 100,
    format: (v) => (v !== null ? `${v.toFixed(1)}%` : "—"),
  },
  {
    key: "latency",
    label: "Mean latency",
    extract: (r) =>
      r.summary.mean_latency_s !== null ? r.summary.mean_latency_s * 1000 : null,
    format: (v) => formatLatencyMs(v),
  },
  {
    key: "control",
    label: "Control messages",
    extract: (r) => r.summary.control_sent,
    format: (v) => (v !== null ? v.toLocaleString() : "—"),
  },
  {
    key: "hops",
    label: "Mean hops",
    extract: (r) => r.summary.mean_hops,
    format: (v) => (v !== null ? v.toFixed(2) : "—"),
  },
]

export function CompareSection({
  activeProtocol,
  compareData,
  compareLoading,
  compareError,
  onRunCompare,
}: {
  activeProtocol: ProtocolId
  compareData: CompareResponse | null
  compareLoading: boolean
  compareError: string | null
  onRunCompare: () => void
}) {
  const [metricKey, setMetricKey] = useState<CompareMetricKey>("delivery")
  const spec =
    COMPARE_METRICS.find((m) => m.key === metricKey) ?? COMPARE_METRICS[0]

  const maxVal = useMemo(() => {
    if (!compareData) return 1
    if (metricKey === "delivery") return 100
    const vals = compareData.results
      .map((r) => spec.extract(r))
      .filter((v): v is number => v !== null && Number.isFinite(v))
    return Math.max(...vals, 1e-6)
  }, [compareData, metricKey, spec])

  return (
    <section className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-4 rounded-[16px] border border-border bg-[#19191b] p-5">
        <div>
          <h2 className="text-sm font-medium text-foreground">
            Protocol benchmark
          </h2>
          <p className="mt-1 text-xs text-muted-foreground">
            Same scenario, traffic workload, and seed across all four protocols
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <div
            className="flex items-center gap-1 rounded-[10px] border border-border bg-[#0f0f10] p-1"
            role="group"
            aria-label="Benchmark metric"
          >
            {COMPARE_METRICS.map((m) => {
              const active = m.key === metricKey
              return (
                <button
                  key={m.key}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setMetricKey(m.key)}
                  className={`h-6 rounded-[6px] px-2.5 text-xs font-medium transition-colors duration-150 ease-[cubic-bezier(0.22,1,0.36,1)] ${
                    active
                      ? "bg-[#232325] text-foreground shadow-[inset_0_1px_0_rgba(255,255,255,0.08)]"
                      : "text-muted-foreground hover:text-foreground"
                  }`}
                >
                  {m.label}
                </button>
              )
            })}
          </div>

          <Button
            size="sm"
            onClick={() => {
              logUiAction("compare-all-button")
              onRunCompare()
            }}
            disabled={compareLoading}
          >
            {compareLoading ? (
              <>
                <Loader2 className="size-4 animate-spin" strokeWidth={1.5} />
                Running
              </>
            ) : (
              "Run comparison"
            )}
          </Button>
        </div>
      </div>

      {compareError && (
        <div
          role="alert"
          className="flex items-center gap-2 rounded-[10px] border border-[#e5484d]/40 bg-[#19191b] px-4 py-3 text-xs text-foreground"
        >
          <span className="size-1.5 shrink-0 rounded-full bg-[#e5484d]" />
          <span>{compareError}</span>
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <div className="flex min-h-[300px] flex-col rounded-[16px] border border-border bg-[#19191b] p-5 xl:col-span-6">
          <div className="mb-4 flex items-baseline justify-between gap-2">
            <h3 className="text-sm font-medium text-foreground">
              {spec.label}
            </h3>
            {compareData && (
              <span className="font-mono text-xs text-muted-foreground">
                seed {compareData.seed} · selected highlighted
              </span>
            )}
          </div>

          {compareData ? (
            <div className="relative flex flex-1 flex-col justify-center gap-5">
              {/* Vertical hairline grid */}
              <div
                aria-hidden="true"
                className="pointer-events-none absolute inset-y-0 right-[84px] left-[168px] hidden grid-cols-4 sm:grid"
              >
                <div className="border-l border-white/[0.06]" />
                <div className="border-l border-white/[0.06]" />
                <div className="border-l border-white/[0.06]" />
                <div className="border-r border-l border-white/[0.06]" />
              </div>

              {compareData.results.map((row) => {
                const val = spec.extract(row)
                const pct =
                  val !== null && maxVal > 0
                    ? Math.max(val > 0 ? 2 : 0, (val / maxVal) * 100)
                    : 0
                const isSelected = row.protocol === activeProtocol

                return (
                  <div
                    key={row.protocol}
                    className="relative flex flex-col gap-1.5 sm:flex-row sm:items-center sm:gap-3"
                  >
                    <div className="flex shrink-0 flex-col sm:w-[156px]">
                      <span className="truncate font-mono text-xs text-foreground">
                        {row.protocol}
                      </span>
                      {row.is_benchmark && (
                        <span className="font-mono text-xs text-muted-foreground">
                          benchmark
                        </span>
                      )}
                    </div>

                    <div className="h-5 flex-1 overflow-hidden rounded-[4px] bg-[#0f0f10]">
                      <div
                        className={`h-full rounded-[4px] transition-[width] duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] ${
                          isSelected ? "bg-[#4da3ff]" : "bg-[#34343a]"
                        }`}
                        style={{ width: `${Math.min(100, pct)}%` }}
                      />
                    </div>

                    <span className="shrink-0 font-mono text-xs tabular-nums text-foreground sm:w-[72px] sm:text-right">
                      {spec.format(val)}
                    </span>
                  </div>
                )
              })}
            </div>
          ) : (
            <div className="flex flex-1 items-center justify-center rounded-[10px] border border-border bg-[#141415] px-4 text-center text-[13px] text-muted-foreground">
              Click Run comparison to benchmark AODV, OLSR, practical
              predictive, and predictive
            </div>
          )}
        </div>

        <div className="flex flex-col rounded-[16px] border border-border bg-[#19191b] p-5 xl:col-span-6">
          <h3 className="mb-3 text-sm font-medium text-foreground">
            Summary table
          </h3>

          {compareData ? (
            <div className="overflow-x-auto">
              <Table className="w-full">
                <TableHeader>
                  <TableRow className="border-border hover:bg-transparent">
                    <TableHead className="h-9 px-1.5 text-xs font-normal text-muted-foreground">
                      Protocol
                    </TableHead>
                    <TableHead className="h-9 px-1.5 text-right text-xs font-normal text-muted-foreground">
                      Delivery
                    </TableHead>
                    <TableHead className="h-9 px-1.5 text-right text-xs font-normal text-muted-foreground">
                      Latency
                    </TableHead>
                    <TableHead className="h-9 px-1.5 text-right text-xs font-normal text-muted-foreground">
                      Control
                    </TableHead>
                    <TableHead className="h-9 px-1.5 text-right text-xs font-normal text-muted-foreground">
                      Hops
                    </TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {compareData.results.map((row) => {
                    const isSelected = row.protocol === activeProtocol
                    return (
                      <TableRow
                        key={row.protocol}
                        className={`h-11 border-border font-mono text-xs tabular-nums ${
                          isSelected
                            ? "bg-[#232325] shadow-[inset_2px_0_0_#4da3ff] hover:bg-[#232325]"
                            : "hover:bg-[#1f1f22]"
                        }`}
                      >
                        <TableCell className="px-1.5 py-2 text-foreground">
                          <div>{row.protocol}</div>
                          {row.is_benchmark && (
                            <div className="text-xs text-muted-foreground">
                              benchmark
                            </div>
                          )}
                        </TableCell>
                        <TableCell className="px-1.5 py-2 text-right text-foreground">
                          {(row.summary.delivery_ratio * 100).toFixed(1)}%
                        </TableCell>
                        <TableCell className="px-1.5 py-2 text-right text-[#a1a1a6]">
                          {formatLatencyMs(
                            row.summary.mean_latency_s !== null
                              ? row.summary.mean_latency_s * 1000
                              : null
                          )}
                        </TableCell>
                        <TableCell className="px-1.5 py-2 text-right text-[#a1a1a6]">
                          {row.summary.control_sent.toLocaleString()}
                        </TableCell>
                        <TableCell className="px-1.5 py-2 text-right text-[#a1a1a6]">
                          {row.summary.mean_hops !== null
                            ? row.summary.mean_hops.toFixed(2)
                            : "—"}
                        </TableCell>
                      </TableRow>
                    )
                  })}
                </TableBody>
              </Table>
            </div>
          ) : (
            <div className="flex flex-1 items-center justify-center rounded-[10px] border border-border bg-[#141415] px-4 py-10 text-center text-[13px] text-muted-foreground">
              No comparison results yet
            </div>
          )}
        </div>
      </div>
    </section>
  )
}

export function ResultsSection({
  results,
  resultsLoading,
}: {
  results: RunResultsResponse | null
  resultsLoading: boolean
}) {
  const [filterText, setFilterText] = useState("")
  const [sortBy, setSortBy] = useState<
    "flow_id" | "delivery_ratio" | "mean_latency_s"
  >("flow_id")
  const [sortAsc, setSortAsc] = useState(true)

  const filteredFlows = useMemo(() => {
    if (!results) return []
    const q = filterText.trim().toLowerCase()
    const base = q
      ? results.flows.filter(
          (f) =>
            f.flow_id.toLowerCase().includes(q) ||
            f.src.toLowerCase().includes(q) ||
            f.dst.toLowerCase().includes(q)
        )
      : [...results.flows]
    base.sort((a, b) => {
      const av = a[sortBy]
      const bv = b[sortBy]
      if (av === null && bv === null) return 0
      if (av === null) return 1
      if (bv === null) return -1
      const cmp = av < bv ? -1 : av > bv ? 1 : 0
      return sortAsc ? cmp : -cmp
    })
    return base
  }, [results, filterText, sortBy, sortAsc])

  const toggleSort = (col: "flow_id" | "delivery_ratio" | "mean_latency_s") => {
    if (sortBy === col) {
      setSortAsc((prev) => !prev)
    } else {
      setSortBy(col)
      setSortAsc(col === "flow_id")
    }
  }

  const sortArrow = (col: "flow_id" | "delivery_ratio" | "mean_latency_s") => {
    if (sortBy !== col) return ""
    return sortAsc ? " ↑" : " ↓"
  }

  return (
    <section className="flex flex-col rounded-[16px] border border-border bg-[#19191b] p-5">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-baseline gap-3">
          <h2 className="text-sm font-medium text-foreground">
            Per-flow results
          </h2>
          {results && (
            <span className="font-mono text-xs text-muted-foreground">
              {results.run_id}
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <input
            type="text"
            value={filterText}
            onChange={(e) => setFilterText(e.target.value)}
            placeholder="Search flows"
            aria-label="Filter exported flow rows"
            disabled={!results}
            className="h-8 w-56 rounded-[8px] border border-border bg-[#0f0f10] px-3 text-xs text-foreground outline-none transition-colors duration-150 placeholder:text-muted-foreground focus:border-[#4da3ff] disabled:opacity-50"
          />
          <Button
            size="sm"
            variant="outline"
            disabled={!results}
            onClick={() => {
              if (!results) return
              logUiAction("download-csv-button", { runId: results.run_id })
              downloadTextFile(
                `${results.run_id}_flows.csv`,
                results.csv_text,
                "text/csv"
              )
            }}
          >
            Export CSV
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={!results}
            onClick={() => {
              if (!results) return
              logUiAction("download-manifest-button", {
                runId: results.run_id,
              })
              downloadTextFile(
                `${results.run_id}_manifest.json`,
                results.manifest_text,
                "application/json"
              )
            }}
          >
            Export manifest
          </Button>
        </div>
      </div>

      {resultsLoading ? (
        <div className="flex items-center justify-center gap-2 py-12 text-[13px] text-muted-foreground">
          <Loader2 className="size-4 animate-spin" strokeWidth={1.5} />
          Loading CSV and manifest
        </div>
      ) : results ? (
        <div className="-mx-1 overflow-x-auto px-1">
          <Table>
            <TableHeader>
              <TableRow className="border-border hover:bg-transparent">
                <TableHead className="h-9 px-2 text-xs font-normal text-muted-foreground">
                  <button
                    type="button"
                    onClick={() => toggleSort("flow_id")}
                    className="transition-colors duration-150 hover:text-foreground"
                  >
                    Flow{sortArrow("flow_id")}
                  </button>
                </TableHead>
                <TableHead className="h-9 px-2 text-xs font-normal text-muted-foreground">
                  Route
                </TableHead>
                <TableHead className="h-9 px-2 text-right text-xs font-normal text-muted-foreground">
                  Sent
                </TableHead>
                <TableHead className="h-9 px-2 text-right text-xs font-normal text-muted-foreground">
                  Delivered
                </TableHead>
                <TableHead className="h-9 px-2 text-right text-xs font-normal text-muted-foreground">
                  Dropped
                </TableHead>
                <TableHead className="h-9 px-2 text-right text-xs font-normal text-muted-foreground">
                  Residual
                </TableHead>
                <TableHead className="h-9 px-2 text-right text-xs font-normal text-muted-foreground">
                  <button
                    type="button"
                    onClick={() => toggleSort("delivery_ratio")}
                    className="transition-colors duration-150 hover:text-foreground"
                  >
                    Delivery{sortArrow("delivery_ratio")}
                  </button>
                </TableHead>
                <TableHead className="h-9 px-2 text-right text-xs font-normal text-muted-foreground">
                  <button
                    type="button"
                    onClick={() => toggleSort("mean_latency_s")}
                    className="transition-colors duration-150 hover:text-foreground"
                  >
                    Mean latency{sortArrow("mean_latency_s")}
                  </button>
                </TableHead>
                <TableHead className="h-9 px-2 text-right text-xs font-normal text-muted-foreground">
                  P95 latency
                </TableHead>
                <TableHead className="h-9 px-2 text-right text-xs font-normal text-muted-foreground">
                  Mean hops
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {filteredFlows.map((row) => (
                <TableRow
                  key={row.flow_id}
                  className="h-10 border-border font-mono text-xs tabular-nums hover:bg-[#1f1f22]"
                >
                  <TableCell className="px-2 py-2 text-foreground">
                    {row.flow_id}
                  </TableCell>
                  <TableCell className="px-2 py-2 font-sans text-[13px] text-foreground">
                    {row.src} → {row.dst}
                  </TableCell>
                  <TableCell className="px-2 py-2 text-right text-[#a1a1a6]">
                    {row.sent}
                  </TableCell>
                  <TableCell className="px-2 py-2 text-right text-foreground">
                    {row.delivered}
                  </TableCell>
                  <TableCell className="px-2 py-2 text-right text-[#a1a1a6]">
                    {row.dropped}
                  </TableCell>
                  <TableCell className="px-2 py-2 text-right text-[#a1a1a6]">
                    {row.residual}
                  </TableCell>
                  <TableCell className="px-2 py-2 text-right text-foreground">
                    {(row.delivery_ratio * 100).toFixed(1)}%
                  </TableCell>
                  <TableCell className="px-2 py-2 text-right text-foreground">
                    {formatLatencyMs(
                      row.mean_latency_s !== null
                        ? row.mean_latency_s * 1000
                        : null
                    )}
                  </TableCell>
                  <TableCell className="px-2 py-2 text-right text-[#a1a1a6]">
                    {formatLatencyMs(
                      row.p95_latency_s !== null
                        ? row.p95_latency_s * 1000
                        : null
                    )}
                  </TableCell>
                  <TableCell className="px-2 py-2 text-right text-[#a1a1a6]">
                    {row.mean_hops !== null ? row.mean_hops.toFixed(1) : "—"}
                  </TableCell>
                </TableRow>
              ))}
              {filteredFlows.length === 0 && (
                <TableRow className="hover:bg-transparent">
                  <TableCell
                    colSpan={10}
                    className="py-8 text-center font-sans text-[13px] text-muted-foreground"
                  >
                    No matching flows
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        </div>
      ) : (
        <div className="flex items-center justify-center rounded-[10px] border border-border bg-[#141415] px-4 py-12 text-center text-[13px] text-muted-foreground">
          Complete a simulation run to inspect and export per-flow CSV and
          manifest data
        </div>
      )}
    </section>
  )
}
