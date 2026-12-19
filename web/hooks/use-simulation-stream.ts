"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import type { Arc, Marker } from "@/components/ui/cobe-globe-satellites"
import {
  ApiError,
  buildWsUrl,
  fetchRunFrames,
  fetchRunResults,
  startSimulationRun,
} from "@/lib/api"
import { generateMockSimulation } from "@/lib/mock-simulation"
import type {
  FrameMetrics,
  ProtocolId,
  RunResultsResponse,
  SimulationFrame,
  StartRunRequest,
} from "@/lib/types"

export type RunPhase = "idle" | "connecting" | "running" | "done" | "error"

export interface StructuredError {
  endpoint: string
  message: string
}

export interface MetricsPoint {
  t: number
  delivery_ratio: number
  avg_latency_ms: number | null
  control_overhead: number
  routing_state_bytes: number
}

function lerpLon(lon1: number, lon2: number, alpha: number): number {
  const delta = (((lon2 - lon1) + 540) % 360) - 180
  const raw = lon1 + delta * alpha
  return (((raw + 180) % 360) + 360) % 360 - 180
}

export function buildGlobeEntities(
  frame: SimulationFrame,
  nextFrame: SimulationFrame | null,
  alpha: number,
  selectedFlowId: string | null
): { markers: Marker[]; arcs: Arc[] } {
  const nextSatMap = new Map<string, [number, number]>()
  if (nextFrame && alpha > 0) {
    for (const s of nextFrame.sats) {
      nextSatMap.set(s.id, [s.lat, s.lon])
    }
  }

  const coords = new Map<string, [number, number]>()
  const markers: Marker[] = []

  for (const t of frame.terminals) {
    const loc: [number, number] = [t.lat, t.lon]
    coords.set(t.id, loc)
    markers.push({
      id: t.id,
      location: loc,
      kind: t.role,
      label: t.id,
    })
  }

  for (const s of frame.sats) {
    const nextLoc = nextSatMap.get(s.id)
    const loc: [number, number] = nextLoc
      ? [
          s.lat + (nextLoc[0] - s.lat) * alpha,
          lerpLon(s.lon, nextLoc[1], alpha),
        ]
      : [s.lat, s.lon]
    coords.set(s.id, loc)
    markers.push({
      id: s.id,
      location: loc,
      kind: "satellite",
      label: s.id,
    })
  }

  const activeFlow =
    (selectedFlowId
      ? frame.flows.find((f) => f.id === selectedFlowId)
      : undefined) ??
    frame.flows.find((f) => f.path.length >= 2) ??
    frame.flows[0]

  const activeEdgeKeys = new Set<string>()
  const arcs: Arc[] = []

  if (activeFlow && activeFlow.path.length >= 2) {
    for (let i = 0; i < activeFlow.path.length - 1; i++) {
      const u = activeFlow.path[i]
      const v = activeFlow.path[i + 1]
      const from = coords.get(u)
      const to = coords.get(v)
      if (!from || !to) continue
      const key = u < v ? `${u}|${v}` : `${v}|${u}`
      activeEdgeKeys.add(key)
      arcs.push({
        id: `flow-${activeFlow.id}-${i}-${u}-${v}`,
        from,
        to,
        color: [0.3, 0.64, 1.0],
        active: true,
      })
    }
  }

  for (let i = 0; i < frame.links.length; i++) {
    const [u, v] = frame.links[i]
    const key = u < v ? `${u}|${v}` : `${v}|${u}`
    if (activeEdgeKeys.has(key)) continue
    const from = coords.get(u)
    const to = coords.get(v)
    if (!from || !to) continue
    arcs.push({
      id: `isl-${u}-${v}`,
      from,
      to,
      color: [0.22, 0.22, 0.25],
      active: false,
    })
  }

  return { markers, arcs }
}

export function useSimulationStream() {
  const framesRef = useRef<SimulationFrame[]>([])
  const wsRef = useRef<WebSocket | null>(null)
  const mockTimerRef = useRef<number | null>(null)
  const pollTimerRef = useRef<number | null>(null)
  const pollInFlightRef = useRef<boolean>(false)

  const playheadTimeRef = useRef<number>(0)
  const isPlayingRef = useRef<boolean>(false)
  const playbackSpeedRef = useRef<number>(5)
  const selectedFlowIdRef = useRef<string | null>(null)
  const streamDoneRef = useRef<boolean>(false)
  const runPhaseRef = useRef<RunPhase>("idle")

  const [runPhase, setRunPhaseState] = useState<RunPhase>("idle")
  const [isMockRun, setIsMockRun] = useState<boolean>(false)
  const [lastError, setLastError] = useState<StructuredError | null>(null)
  const [runId, setRunId] = useState<string | null>(null)
  const [isPlaying, setIsPlaying] = useState<boolean>(false)
  const [playbackSpeed, setPlaybackSpeedState] = useState<number>(5)
  const [currentIndex, setCurrentIndex] = useState<number>(0)
  const [frameCount, setFrameCount] = useState<number>(0)
  const [playheadTime, setPlayheadTime] = useState<number>(0)
  const [currentFrame, setCurrentFrame] = useState<SimulationFrame | null>(null)
  const [metricsHistory, setMetricsHistory] = useState<MetricsPoint[]>([])
  const [results, setResults] = useState<RunResultsResponse | null>(null)
  const [resultsLoading, setResultsLoading] = useState<boolean>(false)

  const setRunPhase = useCallback((next: RunPhase) => {
    runPhaseRef.current = next
    setRunPhaseState(next)
  }, [])

  const clearError = useCallback(() => {
    setLastError(null)
  }, [])

  const closeActiveTransport = useCallback(() => {
    if (wsRef.current) {
      wsRef.current.close()
      wsRef.current = null
    }
    if (mockTimerRef.current !== null) {
      window.clearInterval(mockTimerRef.current)
      mockTimerRef.current = null
    }
    if (pollTimerRef.current !== null) {
      window.clearInterval(pollTimerRef.current)
      pollTimerRef.current = null
    }
    pollInFlightRef.current = false
  }, [])

  const setPlaybackSpeed = useCallback((speed: number) => {
    playbackSpeedRef.current = speed
    setPlaybackSpeedState(speed)
  }, [])

  const setSelectedFlowId = useCallback((flowId: string | null) => {
    selectedFlowIdRef.current = flowId
  }, [])

  const setPlaying = useCallback((next: boolean) => {
    isPlayingRef.current = next
    setIsPlaying(next)
  }, [])

  const scrubToTime = useCallback((targetTime: number) => {
    const frames = framesRef.current
    if (frames.length === 0) return
    const maxT = frames[frames.length - 1].t
    const clamped = Math.max(0, Math.min(maxT, targetTime))
    playheadTimeRef.current = clamped

    let idx = 0
    for (let i = 0; i < frames.length; i++) {
      if (frames[i].t <= clamped + 1e-6) idx = i
      else break
    }
    setPlayheadTime(clamped)
    setCurrentIndex(idx)
    setCurrentFrame(frames[idx])
  }, [])

  const replay = useCallback(() => {
    if (framesRef.current.length === 0) return
    playheadTimeRef.current = 0
    setPlayheadTime(0)
    setCurrentIndex(0)
    setCurrentFrame(framesRef.current[0])
    setPlaying(true)
  }, [setPlaying])

  const reset = useCallback(() => {
    closeActiveTransport()
    framesRef.current = []
    streamDoneRef.current = false
    playheadTimeRef.current = 0
    isPlayingRef.current = false
    setIsPlaying(false)
    setIsMockRun(false)
    setRunPhase("idle")
    setLastError(null)
    setRunId(null)
    setCurrentIndex(0)
    setFrameCount(0)
    setPlayheadTime(0)
    setCurrentFrame(null)
    setMetricsHistory([])
    setResults(null)
    setResultsLoading(false)
  }, [closeActiveTransport, setRunPhase])

  const startMockRun = useCallback(
    (params: {
      protocol: ProtocolId
      maxSats: number
      durationS: number
      timeStepS: number
      seed: number
    }) => {
      closeActiveTransport()
      framesRef.current = []
      streamDoneRef.current = false
      playheadTimeRef.current = 0
      setLastError(null)
      setResults(null)
      setCurrentIndex(0)
      setFrameCount(0)
      setPlayheadTime(0)
      setCurrentFrame(null)
      setMetricsHistory([])
      setIsMockRun(true)

      const generated = generateMockSimulation(params)
      setRunId(generated.results.run_id)
      setRunPhase("running")
      setPlaying(true)

      let cursor = 0
      const pushNext = () => {
        if (cursor >= generated.frames.length) {
          if (mockTimerRef.current !== null) {
            window.clearInterval(mockTimerRef.current)
            mockTimerRef.current = null
          }
          streamDoneRef.current = true
          setResults(generated.results)
          setRunPhase("done")
          return
        }
        const f = generated.frames[cursor]
        framesRef.current.push(f)
        setFrameCount(framesRef.current.length)
        if (cursor === 0) {
          setCurrentFrame(f)
        }
        if (f.done) {
          streamDoneRef.current = true
          setResults(generated.results)
          setRunPhase("done")
        }
        cursor += 1
      }

      pushNext()
      if (cursor < generated.frames.length) {
        mockTimerRef.current = window.setInterval(pushNext, 110)
      }
    },
    [closeActiveTransport, setPlaying, setRunPhase]
  )

  const startLiveRun = useCallback(
    async (req: StartRunRequest): Promise<boolean> => {
      closeActiveTransport()
      framesRef.current = []
      streamDoneRef.current = false
      playheadTimeRef.current = 0
      setLastError(null)
      setResults(null)
      setCurrentIndex(0)
      setFrameCount(0)
      setPlayheadTime(0)
      setCurrentFrame(null)
      setMetricsHistory([])
      setIsMockRun(false)
      setRunPhase("connecting")

      try {
        const started = await startSimulationRun(req)
        setRunId(started.run_id)
        setPlaying(true)

        const loadFinalResults = (targetRunId: string) => {
          setResultsLoading(true)
          fetchRunResults(targetRunId)
            .then((res) => setResults(res))
            .catch((err) => {
              if (err instanceof ApiError) {
                setLastError({
                  endpoint: err.endpoint,
                  message: err.message,
                })
              } else {
                setLastError({
                  endpoint: `GET /api/run/${targetRunId}/results`,
                  message:
                    err instanceof Error
                      ? err.message
                      : "Failed to load run results",
                })
              }
            })
            .finally(() => setResultsLoading(false))
        }

        const startPollingFrames = (targetRunId: string) => {
          if (pollTimerRef.current !== null) return
          let cursor = framesRef.current.length
          setRunPhase("running")

          const poll = async () => {
            if (pollInFlightRef.current || streamDoneRef.current) return
            pollInFlightRef.current = true
            try {
              const batch = await fetchRunFrames(targetRunId, cursor)
              if (batch.frames.length > 0) {
                for (const frame of batch.frames) {
                  if (frame.step_index >= framesRef.current.length) {
                    framesRef.current.push(frame)
                  }
                }
                cursor = batch.next_index
                setFrameCount(framesRef.current.length)
                if (framesRef.current.length > 0 && cursor === batch.frames.length) {
                  setCurrentFrame(framesRef.current[0])
                }
              }
              if (batch.status === "error") {
                if (pollTimerRef.current !== null) {
                  window.clearInterval(pollTimerRef.current)
                  pollTimerRef.current = null
                }
                setLastError({
                  endpoint: `GET /api/run/${targetRunId}/frames`,
                  message: batch.error || "Simulation failed",
                })
                setRunPhase("error")
                setPlaying(false)
                return
              }
              if (batch.done) {
                if (pollTimerRef.current !== null) {
                  window.clearInterval(pollTimerRef.current)
                  pollTimerRef.current = null
                }
                streamDoneRef.current = true
                setRunPhase("done")
                loadFinalResults(targetRunId)
              }
            } catch (err) {
              if (pollTimerRef.current !== null) {
                window.clearInterval(pollTimerRef.current)
                pollTimerRef.current = null
              }
              if (err instanceof ApiError) {
                setLastError({ endpoint: err.endpoint, message: err.message })
              } else {
                setLastError({
                  endpoint: `GET /api/run/${targetRunId}/frames`,
                  message:
                    err instanceof Error
                      ? err.message
                      : "Failed to poll simulation frames",
                })
              }
              setRunPhase("error")
              setPlaying(false)
            } finally {
              pollInFlightRef.current = false
            }
          }

          void poll()
          pollTimerRef.current = window.setInterval(() => {
            void poll()
          }, 90)
        }

        const wsEndpoint = buildWsUrl(`/ws/run/${started.run_id}`)
        if (!wsEndpoint) {
          startPollingFrames(started.run_id)
          return true
        }

        const ws = new WebSocket(wsEndpoint)
        wsRef.current = ws

        ws.onopen = () => {
          setRunPhase("running")
        }

        ws.onmessage = (evt) => {
          try {
            const payload = JSON.parse(String(evt.data))
            if (payload && payload.error) {
              setLastError({
                endpoint: `WS ${wsEndpoint}`,
                message: String(payload.error),
              })
              setRunPhase("error")
              setPlaying(false)
              return
            }
            const frame = payload as SimulationFrame
            framesRef.current.push(frame)
            setFrameCount(framesRef.current.length)
            if (framesRef.current.length === 1) {
              setCurrentFrame(frame)
            }
            if (frame.done) {
              streamDoneRef.current = true
              setRunPhase("done")
              loadFinalResults(started.run_id)
            }
          } catch (err) {
            setLastError({
              endpoint: `WS ${wsEndpoint}`,
              message:
                err instanceof Error ? err.message : "Invalid frame received",
            })
            setRunPhase("error")
          }
        }

        ws.onerror = () => {
          if (!streamDoneRef.current && framesRef.current.length === 0) {
            if (wsRef.current === ws) {
              wsRef.current = null
            }
            startPollingFrames(started.run_id)
            return
          }
          if (!streamDoneRef.current) {
            setLastError({
              endpoint: `WS ${wsEndpoint}`,
              message: "WebSocket connection error while streaming frames",
            })
            setRunPhase("error")
            setPlaying(false)
          }
        }

        ws.onclose = () => {
          if (wsRef.current === ws) {
            wsRef.current = null
          }
          if (pollTimerRef.current !== null || runPhaseRef.current === "error") {
            return
          }
          if (framesRef.current.length > 0 && streamDoneRef.current) {
            setRunPhase("done")
          } else if (
            !streamDoneRef.current &&
            (runPhaseRef.current === "connecting" || runPhaseRef.current === "running")
          ) {
            setLastError({
              endpoint: `WS ${wsEndpoint}`,
              message: "WebSocket closed before simulation completed",
            })
            setRunPhase("error")
            setPlaying(false)
          }
        }

        return true
      } catch (err) {
        if (err instanceof ApiError) {
          setLastError({ endpoint: err.endpoint, message: err.message })
        } else {
          setLastError({
            endpoint: "POST /api/run",
            message:
              err instanceof Error ? err.message : "Failed to start simulation",
          })
        }
        setRunPhase("error")
        setPlaying(false)
        return false
      }
    },
    [closeActiveTransport, setPlaying, setRunPhase]
  )

  useEffect(() => {
    let lastTickMs = performance.now()
    const timer = window.setInterval(() => {
      const nowMs = performance.now()
      const dtSec = Math.min(0.25, (nowMs - lastTickMs) / 1000)
      lastTickMs = nowMs

      const frames = framesRef.current
      if (frames.length === 0) return

      const maxT = frames[frames.length - 1].t
      if (isPlayingRef.current) {
        const nextT = playheadTimeRef.current + dtSec * playbackSpeedRef.current
        if (nextT >= maxT) {
          playheadTimeRef.current = maxT
          if (streamDoneRef.current && frames[frames.length - 1].done) {
            isPlayingRef.current = false
            setIsPlaying(false)
          }
        } else {
          playheadTimeRef.current = nextT
        }
      }

      const t = playheadTimeRef.current
      let idx = 0
      for (let i = 0; i < frames.length; i++) {
        if (frames[i].t <= t + 1e-6) idx = i
        else break
      }

      setFrameCount(frames.length)
      setCurrentIndex(idx)
      setPlayheadTime(t)
      setCurrentFrame(frames[idx])
      setMetricsHistory((prev) => {
        const targetLen = frames.length
        if (prev.length === targetLen) return prev
        return frames.map((f) => ({
          t: f.t,
          delivery_ratio: f.metrics.delivery_ratio,
          avg_latency_ms: f.metrics.avg_latency_ms,
          control_overhead: f.metrics.control_overhead,
          routing_state_bytes: f.metrics.routing_state_bytes,
        }))
      })
    }, 100)

    return () => window.clearInterval(timer)
  }, [])

  useEffect(() => {
    return () => closeActiveTransport()
  }, [closeActiveTransport])

  const getGlobeFrameData = useCallback((): {
    markers: Marker[]
    arcs: Arc[]
  } | null => {
    const frames = framesRef.current
    if (frames.length === 0) return null

    const t = playheadTimeRef.current
    let idx = 0
    for (let i = 0; i < frames.length; i++) {
      if (frames[i].t <= t + 1e-6) idx = i
      else break
    }
    const cur = frames[idx]
    const next = idx + 1 < frames.length ? frames[idx + 1] : null
    const span = next ? next.t - cur.t : 0
    const alpha =
      next && span > 1e-6 ? Math.max(0, Math.min(1, (t - cur.t) / span)) : 0

    return buildGlobeEntities(cur, next, alpha, selectedFlowIdRef.current)
  }, [])

  const latestMetrics: FrameMetrics | null = currentFrame?.metrics ?? null

  return {
    runPhase,
    isMockRun,
    lastError,
    clearError,
    runId,
    isPlaying,
    playbackSpeed,
    currentIndex,
    frameCount,
    playheadTime,
    currentFrame,
    latestMetrics,
    metricsHistory,
    results,
    resultsLoading,
    setPlaying,
    setPlaybackSpeed,
    setSelectedFlowId,
    scrubToTime,
    replay,
    reset,
    startLiveRun,
    startMockRun,
    getGlobeFrameData,
    framesRef,
  }
}
