"use client"

import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import {
  ControlSidebar,
  type BackendHealth,
} from "@/components/mission-control/control-sidebar"
import {
  CompareSection,
  LiveTelemetrySection,
  ResultsSection,
  StatStrip,
} from "@/components/mission-control/metrics-panel"
import { PathDetailDrawer } from "@/components/mission-control/path-detail-drawer"
import { TerminalsFlowsPanel } from "@/components/mission-control/terminals-flows-panel"
import { TimelineBar } from "@/components/mission-control/timeline-bar"
import { TopBar } from "@/components/mission-control/top-bar"
import { Button } from "@/components/ui/button"
import { GlobeSatellites } from "@/components/ui/cobe-globe-satellites"
import {
  buildGlobeEntities,
  useSimulationStream,
  type StructuredError,
} from "@/hooks/use-simulation-stream"
import {
  ApiError,
  fetchOrbitalElements,
  fetchScenarioDetail,
  fetchScenarios,
  runProtocolComparison,
} from "@/lib/api"
import { logUiAction } from "@/lib/dev-log"
import {
  generateMockComparison,
  MOCK_SCENARIOS,
  MOCK_TERMINALS,
} from "@/lib/mock-simulation"
import type {
  CompareResponse,
  DataSourceId,
  ElementsPreviewResponse,
  FlowRecord,
  ProtocolId,
  SatelliteNode,
  ScenarioSummary,
  TerminalNode,
  TimeMode,
} from "@/lib/types"

const VALID_PROTOCOLS: ProtocolId[] = [
  "aodv",
  "olsr",
  "practical_predictive",
  "predictive",
]

function normalizeProtocol(raw: string): ProtocolId {
  const lower = raw.toLowerCase()
  if ((VALID_PROTOCOLS as string[]).includes(lower)) {
    return lower as ProtocolId
  }
  return "predictive"
}

function computeSphericalMidpoint(
  coords: [number, number][]
): [number, number] | null {
  if (coords.length === 0) return null
  let sx = 0
  let sy = 0
  let sz = 0
  for (const [latDeg, lonDeg] of coords) {
    const lat = (latDeg * Math.PI) / 180
    const lon = (lonDeg * Math.PI) / 180
    sx += Math.cos(lat) * Math.cos(lon)
    sy += Math.cos(lat) * Math.sin(lon)
    sz += Math.sin(lat)
  }
  const len = Math.hypot(sx, sy, sz)
  if (len < 1e-6) return coords[0]
  const latMid = Math.asin(sz / len) * (180 / Math.PI)
  const lonMid = Math.atan2(sy, sx) * (180 / Math.PI)
  return [latMid, lonMid]
}

export default function MissionControlPage() {
  const stream = useSimulationStream()

  const [scenarios, setScenarios] = useState<ScenarioSummary[]>(MOCK_SCENARIOS)
  const [selectedScenario, setSelectedScenario] = useState<string>(
    "mission_control.yaml"
  )
  const [dataSource, setDataSource] = useState<DataSourceId>("synthetic")
  const [satGroup, setSatGroup] = useState<string>("starlink")
  const [timeMode, setTimeMode] = useState<TimeMode>("epoch")
  const [protocol, setProtocol] = useState<ProtocolId>("predictive")
  const [maxSats, setMaxSats] = useState<number>(150)
  const [debouncedMaxSats, setDebouncedMaxSats] = useState<number>(150)
  const [durationS, setDurationS] = useState<number>(120)
  const [timeStepS, setTimeStepS] = useState<number>(5)
  const [seed] = useState<number>(42)

  const [previewTerminals, setPreviewTerminals] =
    useState<TerminalNode[]>(MOCK_TERMINALS)
  const [elementsPreview, setElementsPreview] =
    useState<ElementsPreviewResponse | null>(null)
  const [elementsLoading, setElementsLoading] = useState<boolean>(false)
  const [elementsError, setElementsError] = useState<StructuredError | null>(
    null
  )
  const [explicitFallbackNotice, setExplicitFallbackNotice] = useState<
    string | null
  >(null)

  const [backendHealth, setBackendHealth] = useState<BackendHealth>("checking")
  const [apiError, setApiError] = useState<StructuredError | null>(null)
  const [mockMode, setMockMode] = useState<boolean>(false)

  const [selectedFlowId, setSelectedFlowId] = useState<string | null>(null)
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null)
  const [focusCoords, setFocusCoords] = useState<[number, number] | null>(null)

  const [activeTab, setActiveTab] = useState<string>("live")
  const [compareData, setCompareData] = useState<CompareResponse | null>(null)
  const [compareLoading, setCompareLoading] = useState<boolean>(false)
  const [compareError, setCompareError] = useState<string | null>(null)

  const elementsReqIdRef = useRef(0)

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedMaxSats(maxSats)
    }, 220)
    return () => window.clearTimeout(timer)
  }, [maxSats])

  const loadScenarioMeta = useCallback(async (filename: string) => {
    try {
      const detail = await fetchScenarioDetail(filename)
      setPreviewTerminals(detail.terminals)
      setApiError(null)
    } catch (err) {
      if (err instanceof ApiError) {
        setApiError({ endpoint: err.endpoint, message: err.message })
      } else {
        setApiError({
          endpoint: `GET /api/scenarios/${filename}`,
          message:
            err instanceof Error
              ? err.message
              : "Failed to load scenario details",
        })
      }
    }
  }, [])

  const loadElementsPreview = useCallback(
    async (opts?: {
      scenario?: string
      source?: DataSourceId
      group?: string
      maxSats?: number
      timeMode?: TimeMode
    }) => {
      const targetScenario = opts?.scenario ?? selectedScenario
      const targetSource = opts?.source ?? dataSource
      const targetGroup = opts?.group ?? satGroup
      const targetMaxSats = opts?.maxSats ?? debouncedMaxSats
      const targetTimeMode = opts?.timeMode ?? timeMode

      const reqId = ++elementsReqIdRef.current
      setElementsLoading(true)
      setElementsError(null)
      setElementsPreview(null)

      try {
        const preview = await fetchOrbitalElements({
          scenario: targetScenario,
          source: targetSource,
          group: targetSource === "synthetic" ? undefined : targetGroup,
          max_sats: targetMaxSats,
          time_mode: targetTimeMode,
        })
        if (elementsReqIdRef.current !== reqId) return
        setElementsPreview(preview)
        setPreviewTerminals(preview.terminals)
        setBackendHealth("ready")
        setElementsError(null)
      } catch (err) {
        if (elementsReqIdRef.current !== reqId) return
        setElementsPreview(null)
        const structured: StructuredError =
          err instanceof ApiError
            ? { endpoint: err.endpoint, message: err.message }
            : {
                endpoint: `GET /api/elements?source=${targetSource}`,
                message:
                  err instanceof Error
                    ? err.message
                    : "Failed to fetch orbital elements",
              }
        setElementsError(structured)
        if (targetSource === "synthetic") {
          setBackendHealth("error")
        }
      } finally {
        if (elementsReqIdRef.current === reqId) {
          setElementsLoading(false)
        }
      }
    },
    [dataSource, debouncedMaxSats, satGroup, selectedScenario, timeMode]
  )

  const probeBackend = useCallback(async () => {
    setBackendHealth("checking")
    try {
      const res = await fetchScenarios()
      setBackendHealth("ready")
      setApiError(null)
      if (res.default_sat_group && res.default_sat_group.trim()) {
        setSatGroup(res.default_sat_group.trim())
      }
      if (res.scenarios.length > 0) {
        setScenarios(res.scenarios)
        const preferred =
          res.scenarios.find((s) => s.filename === selectedScenario) ??
          res.scenarios.find((s) => s.filename === "mission_control.yaml") ??
          res.scenarios[0]
        setSelectedScenario(preferred.filename)
        setProtocol(normalizeProtocol(preferred.protocol))
        setMaxSats(preferred.max_sats || 150)
        setDurationS(preferred.duration_s || 120)
        setTimeStepS(preferred.time_step_s || 5)
        await loadScenarioMeta(preferred.filename)
      }
      await loadElementsPreview()
    } catch (err) {
      setBackendHealth("error")
      if (err instanceof ApiError) {
        setApiError({ endpoint: err.endpoint, message: err.message })
      } else {
        setApiError({
          endpoint: "GET /api/scenarios",
          message:
            err instanceof Error ? err.message : "FastAPI backend unreachable",
        })
      }
    }
  }, [loadElementsPreview, loadScenarioMeta, selectedScenario])

  useEffect(() => {
    let cancelled = false
    fetchScenarios()
      .then(async (res) => {
        if (cancelled) return
        setBackendHealth("ready")
        setApiError(null)
        if (res.default_sat_group && res.default_sat_group.trim()) {
          setSatGroup(res.default_sat_group.trim())
        }
        if (res.scenarios.length > 0) {
          setScenarios(res.scenarios)
          const preferred =
            res.scenarios.find((s) => s.filename === "mission_control.yaml") ??
            res.scenarios[0]
          setSelectedScenario(preferred.filename)
          setProtocol(normalizeProtocol(preferred.protocol))
          setMaxSats(preferred.max_sats || 150)
          setDurationS(preferred.duration_s || 120)
          setTimeStepS(preferred.time_step_s || 5)
          await loadScenarioMeta(preferred.filename)
        }
      })
      .catch((err) => {
        if (cancelled) return
        setBackendHealth("error")
        if (err instanceof ApiError) {
          setApiError({ endpoint: err.endpoint, message: err.message })
        } else {
          setApiError({
            endpoint: "GET /api/scenarios",
            message:
              err instanceof Error
                ? err.message
                : "FastAPI backend unreachable",
          })
        }
      })
    return () => {
      cancelled = true
    }
  }, [loadScenarioMeta])

  useEffect(() => {
    if (mockMode) return
    if (dataSource !== "synthetic" && !satGroup.trim()) return
    void loadElementsPreview()
  }, [
    dataSource,
    debouncedMaxSats,
    loadElementsPreview,
    mockMode,
    satGroup,
    selectedScenario,
    timeMode,
  ])

  const handleDataSourceChange = (nextSource: DataSourceId) => {
    stream.reset()
    setSelectedFlowId(null)
    stream.setSelectedFlowId(null)
    setSelectedNodeId(null)
    setElementsError(null)
    setApiError(null)
    setExplicitFallbackNotice(null)
    setDataSource(nextSource)
    if (nextSource !== "synthetic" && timeMode === "epoch") {
      setTimeMode("now")
    } else if (nextSource === "synthetic" && timeMode === "now") {
      setTimeMode("epoch")
    }
  }

  const handleScenarioChange = (filename: string) => {
    setSelectedScenario(filename)
    const found = scenarios.find((s) => s.filename === filename)
    if (found) {
      setProtocol(normalizeProtocol(found.protocol))
      setMaxSats(found.max_sats || 50)
      setDurationS(found.duration_s || 120)
      setTimeStepS(found.time_step_s || 10)
    }
    if (!mockMode) {
      void loadScenarioMeta(filename)
    }
  }

  const handleRun = async () => {
    setSelectedFlowId(null)
    stream.setSelectedFlowId(null)
    setApiError(null)
    stream.clearError()

    if (mockMode) {
      stream.startMockRun({
        protocol,
        maxSats,
        durationS,
        timeStepS,
        seed,
      })
      return
    }

    const ok = await stream.startLiveRun({
      scenario: selectedScenario,
      protocol,
      max_sats: maxSats,
      duration_s: durationS,
      time_step_s: timeStepS,
      seed,
      data_source: dataSource,
      sat_group: dataSource === "synthetic" ? undefined : satGroup.trim(),
      time_mode: timeMode,
    })
    if (ok) {
      setBackendHealth("ready")
    } else if (dataSource === "synthetic") {
      setBackendHealth("error")
    }
  }

  const handleTogglePlay = () => {
    stream.setPlaying(!stream.isPlaying)
  }

  const handleReset = () => {
    stream.reset()
    setApiError(null)
    setSelectedFlowId(null)
    stream.setSelectedFlowId(null)
    setSelectedNodeId(null)
    setFocusCoords(null)
    setActiveTab("live")
    setCompareData(null)
    setCompareError(null)
  }

  const handleRunCompare = async () => {
    setCompareLoading(true)
    setCompareError(null)
    try {
      if (mockMode) {
        setCompareData(generateMockComparison(seed))
      } else {
        const res = await runProtocolComparison({
          scenario: selectedScenario,
          max_sats: maxSats,
          duration_s: durationS,
          time_step_s: timeStepS,
          seed,
          data_source: dataSource,
          sat_group: dataSource === "synthetic" ? undefined : satGroup.trim(),
          time_mode: timeMode,
        })
        setCompareData(res)
      }
    } catch (err) {
      if (err instanceof ApiError) {
        setCompareError(`${err.endpoint}: ${err.message}`)
        setApiError({ endpoint: err.endpoint, message: err.message })
      } else {
        setCompareError(
          err instanceof Error ? err.message : "Comparison failed"
        )
      }
    } finally {
      setCompareLoading(false)
    }
  }

  const activeFrame = stream.currentFrame
  const terminals = useMemo(
    () => activeFrame?.terminals ?? previewTerminals,
    [activeFrame, previewTerminals]
  )
  const flows = useMemo(() => activeFrame?.flows ?? [], [activeFrame])
  const visibleError = stream.lastError ?? elementsError ?? apiError

  const effectiveSource: DataSourceId = mockMode
    ? "synthetic"
    : ((activeFrame?.source as DataSourceId | undefined) ??
      elementsPreview?.source ??
      dataSource)
  const sourceGroupLabel = mockMode
    ? "mock"
    : (activeFrame?.group ??
      elementsPreview?.group ??
      (dataSource === "synthetic" ? "synthetic" : satGroup))
  const epochAgeHours =
    activeFrame?.age_hours ?? elementsPreview?.age_hours ?? null
  const isStale = Boolean(
    activeFrame?.is_stale ?? elementsPreview?.is_stale ?? false
  )

  const fallbackBannerMessage =
    explicitFallbackNotice ??
    (elementsPreview?.fallback_used ? elementsPreview.fallback_notice : null)

  const selectedFlow: FlowRecord | null = useMemo(() => {
    if (!selectedFlowId) return null
    return flows.find((f) => f.id === selectedFlowId) ?? null
  }, [flows, selectedFlowId])

  const selectedSatellite: SatelliteNode | null = useMemo(() => {
    if (!selectedNodeId) return null
    const list = activeFrame?.sats ?? elementsPreview?.sats ?? []
    return list.find((s) => s.id === selectedNodeId) ?? null
  }, [activeFrame, elementsPreview, selectedNodeId])

  const focusOnFlow = useCallback(
    (flow: FlowRecord) => {
      if (!activeFrame) return
      const coordMap = new Map<string, [number, number]>()
      for (const t of activeFrame.terminals) {
        coordMap.set(t.id, [t.lat, t.lon])
      }
      for (const s of activeFrame.sats) {
        coordMap.set(s.id, [s.lat, s.lon])
      }
      const pts: [number, number][] = []
      const pathIds = flow.path.length >= 2 ? flow.path : [flow.src, flow.dst]
      for (const id of pathIds) {
        const loc = coordMap.get(id)
        if (loc) pts.push(loc)
      }
      const mid = computeSphericalMidpoint(pts)
      if (mid) setFocusCoords(mid)
    },
    [activeFrame]
  )

  const handleSelectFlow = (flow: FlowRecord) => {
    setSelectedFlowId(flow.id)
    stream.setSelectedFlowId(flow.id)
    setSelectedNodeId(flow.src)
    focusOnFlow(flow)
  }

  const handleSelectTerminal = (terminal: TerminalNode) => {
    setSelectedNodeId(terminal.id)
    setFocusCoords([terminal.lat, terminal.lon])
    const matchingFlow = flows.find(
      (f) => f.src === terminal.id || f.dst === terminal.id
    )
    if (matchingFlow) {
      setSelectedFlowId(matchingFlow.id)
      stream.setSelectedFlowId(matchingFlow.id)
    }
  }

  const handleGlobeSelect = useCallback(
    (hitId: string) => {
      logUiAction("globe-select", { hitId })
      if (hitId.startsWith("flow-")) {
        const parts = hitId.split("-")
        const fid = parts[1]
        const flow = flows.find((f) => f.id === fid)
        if (flow) {
          setSelectedFlowId(flow.id)
          stream.setSelectedFlowId(flow.id)
          focusOnFlow(flow)
          return
        }
      }

      setSelectedNodeId(hitId)
      const term = terminals.find((t) => t.id === hitId)
      if (term) {
        setFocusCoords([term.lat, term.lon])
      } else {
        const satsList = activeFrame?.sats ?? elementsPreview?.sats ?? []
        const sat = satsList.find((s) => s.id === hitId)
        if (sat) setFocusCoords([sat.lat, sat.lon])
      }

      const flowContainingNode = flows.find(
        (f) => f.path.includes(hitId) || f.src === hitId || f.dst === hitId
      )
      if (flowContainingNode) {
        setSelectedFlowId(flowContainingNode.id)
        stream.setSelectedFlowId(flowContainingNode.id)
      }
    },
    [activeFrame, elementsPreview, flows, focusOnFlow, stream, terminals]
  )

  const globeSnapshot = useMemo(() => {
    if (activeFrame) {
      return buildGlobeEntities(activeFrame, null, 0, selectedFlowId)
    }
    if (elementsPreview && elementsPreview.sats.length > 0) {
      const stagedCoords = new Map<string, [number, number]>()
      const markers = [
        ...previewTerminals.map((t) => {
          const loc: [number, number] = [t.lat, t.lon]
          stagedCoords.set(t.id, loc)
          return {
            id: t.id,
            location: loc,
            kind: t.role,
            label: t.id,
          }
        }),
        ...elementsPreview.sats.map((s) => {
          const loc: [number, number] = [s.lat, s.lon]
          stagedCoords.set(s.id, loc)
          return {
            id: s.id,
            location: loc,
            kind: "satellite" as const,
            label: s.id,
          }
        }),
      ]
      const arcs = elementsPreview.links
        .map(([u, v]) => {
          const from = stagedCoords.get(u)
          const to = stagedCoords.get(v)
          if (!from || !to) return null
          return {
            id: `isl-${u}-${v}`,
            from,
            to,
            color: [0.22, 0.25, 0.3] as [number, number, number],
            active: false,
          }
        })
        .filter((a): a is NonNullable<typeof a> => a !== null)
      return { markers, arcs }
    }
    return {
      markers: previewTerminals.map((t) => ({
        id: t.id,
        location: [t.lat, t.lon] as [number, number],
        kind: t.role,
        label: t.id,
      })),
      arcs: [],
    }
  }, [activeFrame, elementsPreview, previewTerminals, selectedFlowId])

  const stagedSatCount =
    activeFrame?.sats.length ?? elementsPreview?.sats.length ?? 0
  const stagedLinkCount =
    activeFrame?.links.length ?? elementsPreview?.links.length ?? 0

  const maxScrubTime =
    activeFrame && stream.framesRef.current.length > 0
      ? stream.framesRef.current[stream.framesRef.current.length - 1].t
      : durationS

  return (
    <div className="flex min-h-screen flex-col bg-background text-foreground lg:flex-row">
      <ControlSidebar
        scenarios={scenarios}
        selectedScenario={selectedScenario}
        onScenarioChange={handleScenarioChange}
        dataSource={dataSource}
        onDataSourceChange={handleDataSourceChange}
        satGroup={satGroup}
        onSatGroupChange={(next) => {
          setSatGroup(next)
          setExplicitFallbackNotice(null)
        }}
        timeMode={timeMode}
        onTimeModeChange={setTimeMode}
        elementsLoading={elementsLoading}
        elementsError={Boolean(elementsError)}
        protocol={protocol}
        onProtocolChange={setProtocol}
        maxSats={maxSats}
        onMaxSatsChange={setMaxSats}
        durationS={durationS}
        onDurationChange={setDurationS}
        timeStepS={timeStepS}
        onTimeStepChange={setTimeStepS}
        runPhase={stream.runPhase}
        backendHealth={backendHealth}
        isPlaying={stream.isPlaying}
        hasFrames={stream.frameCount > 0}
        mockMode={mockMode}
        onToggleMockMode={() => {
          setMockMode((prev) => {
            const next = !prev
            if (next) {
              setApiError(null)
              setElementsError(null)
              stream.clearError()
            } else {
              void probeBackend()
            }
            return next
          })
        }}
        onRun={() => void handleRun()}
        onTogglePlay={handleTogglePlay}
        onReset={handleReset}
        terminals={terminals}
        selectedTerminalId={selectedNodeId}
        onSelectTerminal={handleSelectTerminal}
      />

      <div className="flex min-w-0 flex-1 flex-col">
        <TopBar
          selectedScenario={selectedScenario}
          protocol={protocol}
          activeTab={activeTab}
          onTabChange={setActiveTab}
          simTimeS={stream.playheadTime}
          durationS={durationS}
          mockMode={mockMode}
          dataSource={effectiveSource}
          sourceGroup={sourceGroupLabel}
          epochAgeHours={epochAgeHours}
          isStale={isStale}
          elementsLoading={elementsLoading}
          hasError={Boolean(elementsError && !activeFrame)}
        />

        {fallbackBannerMessage && !mockMode && (
          <div
            role="status"
            className="flex flex-wrap items-center justify-between gap-3 border-b border-[#e5a00d]/40 bg-[#e5a00d]/10 px-4 py-2.5 text-xs text-[#f5be38] lg:px-6"
          >
            <div className="flex min-w-0 items-center gap-2">
              <span className="size-1.5 shrink-0 rounded-full bg-[#e5a00d]" />
              <span>{fallbackBannerMessage}</span>
            </div>
            <Button
              size="xs"
              variant="ghost"
              onClick={() => setExplicitFallbackNotice(null)}
              className="text-[#f5be38] hover:text-foreground"
            >
              Dismiss
            </Button>
          </div>
        )}

        {visibleError && !mockMode && (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-3 border-b border-[#e5484d]/40 bg-[#19191b] px-4 py-3 text-xs lg:px-6"
          >
            <div className="flex min-w-0 items-center gap-2">
              <span className="size-1.5 shrink-0 rounded-full bg-[#e5484d]" />
              <span className="text-[#a1a1a6]">
                <span className="font-mono text-foreground">
                  {visibleError.endpoint}
                </span>
                {" — "}
                {visibleError.message}
              </span>
            </div>
            <div className="flex items-center gap-2">
              <Button
                size="xs"
                variant="outline"
                onClick={() => {
                  logUiAction("error-banner-retry")
                  void (elementsError ? loadElementsPreview() : probeBackend())
                }}
              >
                Retry
              </Button>
              {dataSource !== "synthetic" && (
                <Button
                  size="xs"
                  variant="outline"
                  onClick={() => {
                    logUiAction("error-banner-fallback-synthetic", {
                      from: dataSource,
                    })
                    setExplicitFallbackNotice(
                      `Explicitly fell back from ${dataSource} to Synthetic data after fetch failure: ${visibleError.message}`
                    )
                    setElementsError(null)
                    setApiError(null)
                    stream.clearError()
                    setDataSource("synthetic")
                    setTimeMode("epoch")
                  }}
                >
                  Fall back to Synthetic
                </Button>
              )}
              <Button
                size="xs"
                onClick={() => {
                  logUiAction("error-banner-mock")
                  setMockMode(true)
                  setApiError(null)
                  setElementsError(null)
                  stream.clearError()
                  stream.startMockRun({
                    protocol,
                    maxSats,
                    durationS,
                    timeStepS,
                    seed,
                  })
                }}
              >
                Use mock data
              </Button>
              <Button
                size="xs"
                variant="ghost"
                onClick={() => {
                  setApiError(null)
                  setElementsError(null)
                  stream.clearError()
                }}
                className="text-muted-foreground hover:text-foreground"
              >
                Dismiss
              </Button>
            </div>
          </div>
        )}

        <main className="mx-auto flex w-full max-w-[1520px] flex-1 flex-col gap-4 p-4 lg:p-6">
          <StatStrip metrics={stream.latestMetrics} />

          {activeTab === "live" && (
            <>
              <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
                {/* Orbital mesh globe card */}
                <section className="flex flex-col justify-between rounded-[16px] border border-border bg-[#19191b] p-5 xl:col-span-7">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div className="flex items-baseline gap-3">
                      <h2 className="text-sm font-medium text-foreground">
                        Orbital mesh
                      </h2>
                      <span className="font-mono text-xs tabular-nums text-muted-foreground">
                        {stagedSatCount > 0
                          ? `${stagedSatCount} sats · ${stagedLinkCount} links`
                          : `${previewTerminals.length} ground sites staged`}
                      </span>
                    </div>

                    <div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
                      <span className="inline-flex items-center gap-1.5">
                        <span className="size-1.5 rounded-full bg-[#b8b8bf]" />
                        Satellite
                      </span>
                      <span className="inline-flex items-center gap-1.5">
                        <span className="size-1.5 rounded-full bg-[#4da3ff]" />
                        UT
                      </span>
                      <span className="inline-flex items-center gap-1.5">
                        <span className="size-1.5 rounded-full bg-[#e5a00d]" />
                        GS
                      </span>
                      <span className="inline-flex items-center gap-1.5">
                        <span className="inline-block h-0.5 w-3 bg-[#4da3ff]" />
                        Active route
                      </span>
                      <span className="inline-flex items-center gap-1.5">
                        <span className="inline-block h-0.5 w-3 bg-[#45454a]" />
                        ISL
                      </span>
                    </div>
                  </div>

                  {selectedSatellite && (
                    <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-[8px] border border-border bg-[#0f0f10] px-3 py-1.5 font-mono text-xs text-[#a1a1a6]">
                      <span className="text-foreground">
                        {selectedSatellite.OBJECT_NAME ?? selectedSatellite.id}
                      </span>
                      <span>
                        NORAD{" "}
                        {selectedSatellite.NORAD_CAT_ID ??
                          selectedSatellite.norad_id ??
                          "—"}
                      </span>
                      <span>{selectedSatellite.alt_km.toFixed(1)} km</span>
                      <span>{selectedSatellite.source ?? effectiveSource}</span>
                      {selectedSatellite.EPOCH && (
                        <span>epoch {selectedSatellite.EPOCH}</span>
                      )}
                      {selectedSatellite.age_hours !== undefined && (
                        <span
                          className={
                            selectedSatellite.is_stale ? "text-[#e5a00d]" : ""
                          }
                        >
                          {selectedSatellite.age_hours.toFixed(1)}h (
                          {selectedSatellite.freshness ?? "fresh"})
                        </span>
                      )}
                    </div>
                  )}

                  <div className="my-auto flex w-full flex-col items-center justify-center py-4">
                    <div className="w-full max-w-[460px]">
                      <GlobeSatellites
                        markers={globeSnapshot.markers}
                        arcs={globeSnapshot.arcs}
                        getFrameData={stream.getGlobeFrameData}
                        onSelect={handleGlobeSelect}
                        focus={focusCoords}
                        selectedId={selectedNodeId}
                        maxFaintArcs={maxSats}
                        speed={stream.isPlaying ? 0.0008 : 0.002}
                      />
                    </div>
                    {!activeFrame && (
                      <p className="mt-3 text-center text-xs text-muted-foreground">
                        {elementsLoading && !mockMode
                          ? `Loading ${dataSource} orbital elements…`
                          : stagedSatCount > 0
                            ? `${stagedSatCount} ${effectiveSource} satellites staged. Click Run simulation to stream routes and telemetry`
                            : "Click Run simulation to stream satellites, ISL links, and multi-hop routes"}
                      </p>
                    )}
                  </div>

                  <TimelineBar
                    playheadTime={stream.playheadTime}
                    maxTime={maxScrubTime}
                    frameCount={stream.frameCount}
                    currentIndex={stream.currentIndex}
                    totalSteps={activeFrame?.total_steps ?? 0}
                    runPhase={stream.runPhase}
                    isPlaying={stream.isPlaying}
                    playbackSpeed={stream.playbackSpeed}
                    onTogglePlay={handleTogglePlay}
                    onReplay={() => stream.replay()}
                    onScrub={(t) => {
                      stream.setPlaying(false)
                      stream.scrubToTime(t)
                    }}
                    onSpeedChange={(spd) => stream.setPlaybackSpeed(spd)}
                  />
                </section>

                {/* Flows & Link Budget right column */}
                <div className="flex flex-col gap-4 xl:col-span-5">
                  <TerminalsFlowsPanel
                    flows={flows}
                    selectedFlowId={selectedFlowId}
                    onSelectFlow={handleSelectFlow}
                  />
                  <PathDetailDrawer
                    flow={selectedFlow}
                    onClose={() => {
                      setSelectedFlowId(null)
                      stream.setSelectedFlowId(null)
                    }}
                  />
                </div>
              </div>

              <LiveTelemetrySection
                history={stream.metricsHistory}
                simTimeS={stream.playheadTime}
                durationS={durationS}
                dataSource={effectiveSource}
              />
            </>
          )}

          {activeTab === "compare" && (
            <CompareSection
              activeProtocol={protocol}
              compareData={compareData}
              compareLoading={compareLoading}
              compareError={compareError}
              onRunCompare={() => void handleRunCompare()}
            />
          )}

          {activeTab === "results" && (
            <ResultsSection
              results={stream.results}
              resultsLoading={stream.resultsLoading}
            />
          )}
        </main>
      </div>
    </div>
  )
}
