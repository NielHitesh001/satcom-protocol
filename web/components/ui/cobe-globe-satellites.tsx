"use client"

import { useEffect, useRef, useCallback, useState, useSyncExternalStore } from "react"
import createGlobe from "cobe"
import { AlertTriangle } from "lucide-react"

export type MarkerKind = "satellite" | "user_terminal" | "ground_station"

export interface Marker {
  id: string
  location: [number, number]
  kind?: MarkerKind
  label?: string
}

export interface Arc {
  id: string
  from: [number, number]
  to: [number, number]
  color?: [number, number, number]
  active?: boolean
}

export interface GlobeSatellitesProps {
  markers?: Marker[]
  arcs?: Arc[]
  /** Optional 60fps frame puller called inside rAF without triggering React re-renders */
  getFrameData?: () => { markers: Marker[]; arcs: Arc[] } | null
  onSelect?: (id: string) => void
  focus?: [number, number] | null
  selectedId?: string | null
  maxFaintArcs?: number
  className?: string
  speed?: number
}

const defaultMarkers: Marker[] = [
  { id: "sat-1", location: [45.0, -120.0], kind: "satellite" },
  { id: "sat-2", location: [30.0, 45.0], kind: "satellite" },
  { id: "sat-3", location: [-15.0, 100.0], kind: "satellite" },
  { id: "sat-4", location: [60.0, -30.0], kind: "satellite" },
  { id: "sat-5", location: [-40.0, -60.0], kind: "satellite" },
  { id: "sat-6", location: [10.0, 150.0], kind: "satellite" },
  { id: "sat-7", location: [55.0, 80.0], kind: "satellite" },
  { id: "sat-8", location: [-25.0, 20.0], kind: "satellite" },
  { id: "sat-9", location: [70.0, 25.0], kind: "satellite" },
  { id: "sat-10", location: [-5.0, -75.0], kind: "satellite" },
  { id: "sat-11", location: [35.0, -95.0], kind: "satellite" },
  { id: "sat-12", location: [-50.0, 140.0], kind: "satellite" },
  { id: "sat-13", location: [20.0, -20.0], kind: "satellite" },
  { id: "sat-14", location: [50.0, 120.0], kind: "satellite" },
  { id: "sat-15", location: [-30.0, 70.0], kind: "satellite" },
  { id: "sat-16", location: [5.0, -150.0], kind: "satellite" },
]

const DEFAULT_ARCS: Arc[] = []
const INITIAL_PHI = -Math.PI / 2 - (35 * Math.PI) / 180 // ~35°E (Europe + India)
const BASE_THETA = 0.28
const MARKER_ELEVATION = 0.05
const GLOBE_RADIUS = 0.8

function toAnchorId(id: string): string {
  return id.replace(/[^a-zA-Z0-9_-]/g, "_")
}

function latLonToVec3([lat, lon]: [number, number]): [number, number, number] {
  const phi = (lat * Math.PI) / 180
  const theta = (lon * Math.PI) / 180 - Math.PI
  const cosPhi = Math.cos(phi)
  return [-cosPhi * Math.cos(theta), Math.sin(phi), cosPhi * Math.sin(theta)]
}

function chordSq(a: [number, number], b: [number, number]): number {
  const va = latLonToVec3(a)
  const vb = latLonToVec3(b)
  const dx = va[0] - vb[0]
  const dy = va[1] - vb[1]
  const dz = va[2] - vb[2]
  return dx * dx + dy * dy + dz * dz
}

/**
 * Probe WebGL availability using a throwaway offscreen canvas so we never lock
 * the live target canvas context before calling createGlobe(canvas, ...).
 */
function canUseWebGL(): boolean {
  try {
    const test = document.createElement("canvas")
    test.width = 4
    test.height = 4
    const gl = (test.getContext("webgl2", { alpha: true }) ||
      test.getContext("webgl", { alpha: true })) as WebGLRenderingContext | null
    if (!gl) return false

    const vs = gl.createShader(gl.VERTEX_SHADER)
    const fs = gl.createShader(gl.FRAGMENT_SHADER)
    if (!vs || !fs) return false
    gl.shaderSource(vs, "attribute vec2 p;void main(){gl_Position=vec4(p,0.,1.);}")
    gl.compileShader(vs)
    const vsOk = Boolean(gl.getShaderParameter(vs, gl.COMPILE_STATUS))
    gl.shaderSource(fs, "precision mediump float;void main(){gl_FragColor=vec4(1.);}")
    gl.compileShader(fs)
    const fsOk = Boolean(gl.getShaderParameter(fs, gl.COMPILE_STATUS))
    gl.deleteShader(vs)
    gl.deleteShader(fs)

    const lose = gl.getExtension("WEBGL_lose_context")
    lose?.loseContext()
    return vsOk && fsOk
  } catch {
    return false
  }
}

/**
 * Project [lat, lon] using cobe v2's rotation & perspective so tap hit-testing
 * and the 2D orthographic fallback match rendered marker/arc positions.
 */
function projectLocation(
  location: [number, number],
  phi: number,
  theta: number,
  elevation = MARKER_ELEVATION
): { x: number; y: number; visible: boolean; z: number } {
  const v = latLonToVec3(location)
  const r = GLOBE_RADIUS + elevation
  const px = v[0] * r
  const py = v[1] * r
  const pz = v[2] * r

  const cPhi = Math.cos(phi)
  const sPhi = Math.sin(phi)
  const rx = cPhi * px + sPhi * pz
  const ry = py
  const rz = cPhi * pz - sPhi * px

  const cTh = Math.cos(theta)
  const sTh = Math.sin(theta)
  const sx = rx
  const sy = cTh * ry - sTh * rz
  const sz = sTh * ry + cTh * rz

  const visible = sz >= 0 || Math.hypot(sx, sy) >= GLOBE_RADIUS
  return {
    x: (sx + 1) * 0.5,
    y: (-sy + 1) * 0.5,
    visible,
    z: sz,
  }
}

function wrapAngleDelta(target: number, current: number): number {
  return ((target - current + 3 * Math.PI) % (2 * Math.PI)) - Math.PI
}

function capArcs(arcs: Arc[], maxFaintArcs: number): { faint: Arc[]; active: Arc[] } {
  const faint = arcs.filter((a) => !a.active)
  const active = arcs.filter((a) => Boolean(a.active))
  let cappedFaint = faint
  if (faint.length > maxFaintArcs) {
    cappedFaint = [...faint]
      .sort((a, b) => chordSq(a.from, a.to) - chordSq(b.from, b.to))
      .slice(0, maxFaintArcs)
  }
  return { faint: cappedFaint, active }
}

function prepareCobeData(
  markers: Marker[],
  arcs: Arc[],
  maxFaintArcs: number,
  selectedId: string | null | undefined
) {
  const cobeMarkers = markers.map((m) => {
    const kind = m.kind ?? "satellite"
    const isSelected = selectedId === m.id
    let color: [number, number, number]
    let size: number
    if (kind === "user_terminal") {
      color = isSelected ? [0.55, 0.78, 1.0] : [0.3, 0.64, 1.0]
      size = isSelected ? 0.064 : 0.048
    } else if (kind === "ground_station") {
      color = isSelected ? [0.96, 0.74, 0.22] : [0.9, 0.63, 0.05]
      size = isSelected ? 0.066 : 0.05
    } else {
      color = isSelected ? [0.3, 0.64, 1.0] : [0.8, 0.84, 0.9]
      size = isSelected ? 0.044 : 0.028
    }
    return {
      location: m.location,
      size,
      color,
      id: toAnchorId(m.id),
    }
  })

  const { faint: cappedFaint, active } = capArcs(arcs, maxFaintArcs)

  const cobeArcs = [
    ...cappedFaint.map((a) => ({
      from: a.from,
      to: a.to,
      color: a.color ?? ([0.28, 0.31, 0.37] as [number, number, number]),
      id: toAnchorId(a.id),
    })),
    ...active.map((a) => ({
      from: a.from,
      to: a.to,
      color: a.color ?? ([0.3, 0.64, 1.0] as [number, number, number]),
      id: toAnchorId(a.id),
    })),
  ]

  return { cobeMarkers, cobeArcs }
}

function drawCanvas2DGlobe(
  ctx: CanvasRenderingContext2D,
  width: number,
  height: number,
  phi: number,
  theta: number,
  markers: Marker[],
  arcs: Arc[],
  maxFaintArcs: number,
  selectedId: string | null | undefined
) {
  ctx.clearRect(0, 0, width, height)
  const cx = width * 0.5
  const cy = height * 0.5
  const radius = Math.min(width, height) * 0.5 * GLOBE_RADIUS

  // Outer atmospheric glow
  const glowGrad = ctx.createRadialGradient(cx, cy, radius * 0.82, cx, cy, radius * 1.18)
  glowGrad.addColorStop(0, "rgba(77, 163, 255, 0.14)")
  glowGrad.addColorStop(1, "rgba(25, 25, 27, 0)")
  ctx.fillStyle = glowGrad
  ctx.beginPath()
  ctx.arc(cx, cy, radius * 1.18, 0, Math.PI * 2)
  ctx.fill()

  // Sphere body
  const sphereGrad = ctx.createRadialGradient(
    cx - radius * 0.32,
    cy - radius * 0.32,
    radius * 0.08,
    cx,
    cy,
    radius
  )
  sphereGrad.addColorStop(0, "#313745")
  sphereGrad.addColorStop(0.55, "#1f232c")
  sphereGrad.addColorStop(1, "#121419")
  ctx.fillStyle = sphereGrad
  ctx.beginPath()
  ctx.arc(cx, cy, radius, 0, Math.PI * 2)
  ctx.fill()
  ctx.strokeStyle = "rgba(180, 198, 224, 0.24)"
  ctx.lineWidth = 1.25
  ctx.stroke()

  // Graticule (every 30 degrees)
  ctx.save()
  ctx.beginPath()
  ctx.arc(cx, cy, radius, 0, Math.PI * 2)
  ctx.clip()

  ctx.strokeStyle = "rgba(190, 208, 235, 0.11)"
  ctx.lineWidth = 1
  for (let lat = -60; lat <= 60; lat += 30) {
    ctx.beginPath()
    let started = false
    for (let lon = -180; lon <= 180; lon += 6) {
      const p = projectLocation([lat, lon], phi, theta, 0)
      if (p.z >= 0) {
        const px = p.x * width
        const py = p.y * height
        if (!started) {
          ctx.moveTo(px, py)
          started = true
        } else {
          ctx.lineTo(px, py)
        }
      } else {
        started = false
      }
    }
    ctx.stroke()
  }
  for (let lon = -180; lon < 180; lon += 30) {
    ctx.beginPath()
    let started = false
    for (let lat = -90; lat <= 90; lat += 6) {
      const p = projectLocation([lat, lon], phi, theta, 0)
      if (p.z >= 0) {
        const px = p.x * width
        const py = p.y * height
        if (!started) {
          ctx.moveTo(px, py)
          started = true
        } else {
          ctx.lineTo(px, py)
        }
      } else {
        started = false
      }
    }
    ctx.stroke()
  }
  ctx.restore()

  // Arcs (faint ISLs + active flow route)
  const { faint, active } = capArcs(arcs, maxFaintArcs)
  const drawArc = (a: Arc, isActive: boolean) => {
    const p1 = projectLocation(a.from, phi, theta, MARKER_ELEVATION)
    const p2 = projectLocation(a.to, phi, theta, MARKER_ELEVATION)
    if (!p1.visible && !p2.visible) return
    const x1 = p1.x * width
    const y1 = p1.y * height
    const x2 = p2.x * width
    const y2 = p2.y * height
    const midLat = (a.from[0] + a.to[0]) * 0.5
    const midLon = (a.from[1] + a.to[1]) * 0.5
    const pm = projectLocation([midLat, midLon], phi, theta, MARKER_ELEVATION + (isActive ? 0.1 : 0.04))
    ctx.beginPath()
    ctx.moveTo(x1, y1)
    ctx.quadraticCurveTo(pm.x * width, pm.y * height, x2, y2)
    ctx.strokeStyle = isActive ? "rgba(77, 163, 255, 0.92)" : "rgba(130, 145, 168, 0.22)"
    ctx.lineWidth = isActive ? 2.1 : 0.8
    ctx.stroke()
  }
  for (const a of faint) drawArc(a, false)
  for (const a of active) drawArc(a, true)

  // Markers & terminal labels
  ctx.font = "11px var(--font-ibm-plex-mono), monospace"
  ctx.textBaseline = "bottom"
  for (const m of markers) {
    const kind = m.kind ?? "satellite"
    const proj = projectLocation(
      m.location,
      phi,
      theta,
      kind === "satellite" ? MARKER_ELEVATION : 0.008
    )
    if (!proj.visible) continue
    const x = proj.x * width
    const y = proj.y * height
    const isSelected = selectedId === m.id

    ctx.beginPath()
    if (kind === "user_terminal") {
      ctx.fillStyle = isSelected ? "#8dc4ff" : "#4da3ff"
      ctx.arc(x, y, isSelected ? 5.5 : 4.2, 0, Math.PI * 2)
      ctx.fill()
      ctx.fillStyle = "#ededed"
      ctx.fillText(m.label ?? m.id, x + 6, y - 3)
    } else if (kind === "ground_station") {
      ctx.fillStyle = isSelected ? "#f5be38" : "#e5a00d"
      ctx.arc(x, y, isSelected ? 5.8 : 4.4, 0, Math.PI * 2)
      ctx.fill()
      ctx.fillStyle = "#ededed"
      ctx.fillText(m.label ?? m.id, x + 6, y - 3)
    } else {
      ctx.fillStyle = isSelected ? "#4da3ff" : "rgba(218, 224, 236, 0.9)"
      ctx.arc(x, y, isSelected ? 4.2 : 2.3, 0, Math.PI * 2)
      ctx.fill()
    }
  }
}

const EMPTY_SUBSCRIBE = () => () => {}
const GET_ANCHOR_SNAPSHOT = () =>
  typeof CSS !== "undefined" &&
  typeof CSS.supports === "function" &&
  CSS.supports("anchor-name: --x")
const GET_ANCHOR_SERVER_SNAPSHOT = () => false

export function GlobeSatellites({
  markers = defaultMarkers,
  arcs = DEFAULT_ARCS,
  getFrameData,
  onSelect,
  focus = null,
  selectedId = null,
  maxFaintArcs = 140,
  className = "",
  speed = 0.0025,
}: GlobeSatellitesProps) {
  const hostRef = useRef<HTMLDivElement>(null)
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const pointerInteracting = useRef<{ x: number; y: number } | null>(null)
  const pointerDownPos = useRef<{ x: number; y: number } | null>(null)
  const dragOffset = useRef({ phi: 0, theta: 0 })
  const phiOffsetRef = useRef(0)
  const thetaOffsetRef = useRef(0)
  const autoPhiRef = useRef(INITIAL_PHI)
  const isPausedRef = useRef(false)
  const webglInitsRef = useRef(0)

  const markersRef = useRef<Marker[]>(markers)
  const arcsRef = useRef<Arc[]>(arcs)
  const speedRef = useRef(speed)
  const maxFaintArcsRef = useRef(maxFaintArcs)
  const selectedIdRef = useRef(selectedId)
  const onSelectRef = useRef(onSelect)
  const getFrameDataRef = useRef(getFrameData)
  const focusTargetRef = useRef<{ phi: number; theta: number } | null>(null)
  const lastSizeRef = useRef<{ width: number; height: number }>({ width: 0, height: 0 })

  const supportsAnchor = useSyncExternalStore(
    EMPTY_SUBSCRIBE,
    GET_ANCHOR_SNAPSHOT,
    GET_ANCHOR_SERVER_SNAPSHOT
  )
  const [rendererMode, setRendererMode] = useState<"webgl" | "canvas2d" | "error">("webgl")
  const [renderError, setRenderError] = useState<string | null>(null)

  useEffect(() => {
    markersRef.current = markers
  }, [markers])

  useEffect(() => {
    arcsRef.current = arcs
  }, [arcs])

  useEffect(() => {
    speedRef.current = speed
  }, [speed])

  useEffect(() => {
    maxFaintArcsRef.current = maxFaintArcs
  }, [maxFaintArcs])

  useEffect(() => {
    selectedIdRef.current = selectedId
  }, [selectedId])

  useEffect(() => {
    onSelectRef.current = onSelect
  }, [onSelect])

  useEffect(() => {
    getFrameDataRef.current = getFrameData
  }, [getFrameData])

  useEffect(() => {
    if (!focus) {
      focusTargetRef.current = null
      return
    }
    const [lat, lon] = focus
    const targetPhi = -Math.PI / 2 - (lon * Math.PI) / 180
    const targetTheta = Math.max(-1.15, Math.min(1.15, (lat * Math.PI) / 180))
    focusTargetRef.current = { phi: targetPhi, theta: targetTheta }
  }, [focus])

  const handleTapSelect = useCallback((clientX: number, clientY: number) => {
    const cb = onSelectRef.current
    const canvas = canvasRef.current
    if (!cb || !canvas) return

    const rect = canvas.getBoundingClientRect()
    if (rect.width <= 0 || rect.height <= 0) return

    const clickX = clientX - rect.left
    const clickY = clientY - rect.top
    const currentPhi = autoPhiRef.current + phiOffsetRef.current + dragOffset.current.phi
    const currentTheta = BASE_THETA + thetaOffsetRef.current + dragOffset.current.theta

    const frame = getFrameDataRef.current?.()
    const currentMarkers = frame?.markers ?? markersRef.current
    const currentArcs = frame?.arcs ?? arcsRef.current

    let bestId: string | null = null
    let bestDist = 26 // px hit radius

    for (const m of currentMarkers) {
      const proj = projectLocation(m.location, currentPhi, currentTheta)
      if (!proj.visible) continue
      const mx = proj.x * rect.width
      const my = proj.y * rect.height
      const d = Math.hypot(mx - clickX, my - clickY)
      const priorityBias = m.kind && m.kind !== "satellite" ? 0.72 : 1.0
      if (d * priorityBias < bestDist) {
        bestDist = d * priorityBias
        bestId = m.id
      }
    }

    if (!bestId) {
      let bestArcDist = 18
      for (const a of currentArcs) {
        const midLat = (a.from[0] + a.to[0]) * 0.5
        const midLon = (a.from[1] + a.to[1]) * 0.5
        const proj = projectLocation(
          [midLat, midLon],
          currentPhi,
          currentTheta,
          MARKER_ELEVATION + 0.08
        )
        if (!proj.visible) continue
        const ax = proj.x * rect.width
        const ay = proj.y * rect.height
        const d = Math.hypot(ax - clickX, ay - clickY)
        const bias = a.active ? 0.65 : 1.0
        if (d * bias < bestArcDist) {
          bestArcDist = d * bias
          bestId = a.id
        }
      }
    }

    if (bestId) {
      cb(bestId)
    }
  }, [])

  const handlePointerUp = useCallback(
    (e: PointerEvent) => {
      if (pointerInteracting.current !== null) {
        phiOffsetRef.current += dragOffset.current.phi
        thetaOffsetRef.current = Math.max(
          -1.2,
          Math.min(1.2, thetaOffsetRef.current + dragOffset.current.theta)
        )
        dragOffset.current = { phi: 0, theta: 0 }

        if (pointerDownPos.current) {
          const moved = Math.hypot(
            e.clientX - pointerDownPos.current.x,
            e.clientY - pointerDownPos.current.y
          )
          if (moved < 6) {
            handleTapSelect(e.clientX, e.clientY)
          }
        }
      }
      pointerInteracting.current = null
      pointerDownPos.current = null
      if (canvasRef.current) canvasRef.current.style.cursor = "grab"
      isPausedRef.current = false
    },
    [handleTapSelect]
  )

  useEffect(() => {
    const handlePointerMove = (e: PointerEvent) => {
      if (pointerInteracting.current !== null) {
        dragOffset.current = {
          phi: (e.clientX - pointerInteracting.current.x) / 260,
          theta: (e.clientY - pointerInteracting.current.y) / 650,
        }
      }
    }
    window.addEventListener("pointermove", handlePointerMove, { passive: true })
    window.addEventListener("pointerup", handlePointerUp, { passive: true })
    return () => {
      window.removeEventListener("pointermove", handlePointerMove)
      window.removeEventListener("pointerup", handlePointerUp)
    }
  }, [handlePointerUp])

  useEffect(() => {
    const host = hostRef.current
    if (!host) return
    const hostEl: HTMLDivElement = host

    let globe: ReturnType<typeof createGlobe> | null = null
    let animationId = 0
    let disposed = false
    let activeCanvas: HTMLCanvasElement | null = null
    let activeMode: "webgl" | "canvas2d" | null = null
    let cleanupListeners: (() => void) | null = null

    const createInteractiveCanvas = (mode: "webgl" | "canvas2d") => {
      hostEl.replaceChildren()
      const canvas = document.createElement("canvas")
      canvas.style.display = "block"
      canvas.style.width = "100%"
      canvas.style.height = "100%"
      canvas.style.cursor = "grab"
      canvas.style.opacity = "1"
      canvas.style.borderRadius = "50%"
      canvas.style.touchAction = "none"
      canvas.dataset.rendererMode = mode
      canvas.setAttribute("aria-label", "Interactive 3D Earth satellite constellation globe")
      hostEl.appendChild(canvas)
      canvasRef.current = canvas
      activeCanvas = canvas

      const onPointerDown = (e: PointerEvent) => {
        pointerInteracting.current = { x: e.clientX, y: e.clientY }
        pointerDownPos.current = { x: e.clientX, y: e.clientY }
        focusTargetRef.current = null
        canvas.style.cursor = "grabbing"
        isPausedRef.current = true
      }

      const onContextLost = (e: Event) => {
        e.preventDefault()
        if (!disposed && activeMode === "webgl") {
          switchToCanvas2D()
        }
      }

      canvas.addEventListener("pointerdown", onPointerDown)
      canvas.addEventListener("webglcontextlost", onContextLost)
      cleanupListeners = () => {
        canvas.removeEventListener("pointerdown", onPointerDown)
        canvas.removeEventListener("webglcontextlost", onContextLost)
      }
      return canvas
    }

    const advanceRotation = () => {
      const target = focusTargetRef.current
      if (target && !isPausedRef.current) {
        const currentPhi = autoPhiRef.current + phiOffsetRef.current
        const currentTheta = BASE_THETA + thetaOffsetRef.current
        const dPhi = wrapAngleDelta(target.phi, currentPhi)
        const dTheta = target.theta - currentTheta
        phiOffsetRef.current += dPhi * 0.12
        thetaOffsetRef.current += dTheta * 0.12
        if (Math.abs(dPhi) < 0.004 && Math.abs(dTheta) < 0.004) {
          focusTargetRef.current = null
        }
      } else if (!isPausedRef.current) {
        autoPhiRef.current += speedRef.current
      }
      return {
        phi: autoPhiRef.current + phiOffsetRef.current + dragOffset.current.phi,
        theta: Math.max(
          -1.2,
          Math.min(1.2, BASE_THETA + thetaOffsetRef.current + dragOffset.current.theta)
        ),
      }
    }

    const switchToCanvas2D = () => {
      if (disposed) return
      if (animationId) {
        cancelAnimationFrame(animationId)
        animationId = 0
      }
      if (cleanupListeners) {
        cleanupListeners()
        cleanupListeners = null
      }
      if (globe) {
        try {
          globe.destroy()
        } catch {
          // ignore destroy errors after context loss
        }
        globe = null
      }

      const canvas = createInteractiveCanvas("canvas2d")
      const ctx = canvas.getContext("2d")
      if (!ctx) {
        setRendererMode("error")
        setRenderError("Neither WebGL nor 2D Canvas context is available in this browser.")
        return
      }

      activeMode = "canvas2d"
      setRendererMode("canvas2d")
      setRenderError(null)

      const animate2D = () => {
        if (disposed || activeMode !== "canvas2d") return
        const rect = hostEl.getBoundingClientRect()
        const width = Math.max(1, Math.round(rect.width || hostEl.offsetWidth || 360))
        const height = Math.max(1, Math.round(rect.height || hostEl.offsetHeight || width))
        const dpr = Math.min(window.devicePixelRatio || 1, 2)
        if (canvas.width !== Math.round(width * dpr) || canvas.height !== Math.round(height * dpr)) {
          canvas.width = Math.round(width * dpr)
          canvas.height = Math.round(height * dpr)
        }
        ctx.save()
        ctx.scale(dpr, dpr)
        const { phi, theta } = advanceRotation()
        const frame = getFrameDataRef.current?.()
        const liveMarkers = frame?.markers ?? markersRef.current
        const liveArcs = frame?.arcs ?? arcsRef.current
        drawCanvas2DGlobe(
          ctx,
          width,
          height,
          phi,
          theta,
          liveMarkers,
          liveArcs,
          maxFaintArcsRef.current,
          selectedIdRef.current
        )
        ctx.restore()
        animationId = requestAnimationFrame(animate2D)
      }
      animate2D()
    }

    function init() {
      if (disposed || activeMode !== null) return
      const rect = hostEl.getBoundingClientRect()
      const width = Math.round(rect.width || hostEl.offsetWidth)
      const height = Math.round(rect.height || hostEl.offsetHeight || width)
      if (width <= 0 || height <= 0) return

      if (!canUseWebGL()) {
        switchToCanvas2D()
        return
      }

      const canvas = createInteractiveCanvas("webgl")
      lastSizeRef.current = { width, height }
      webglInitsRef.current += 1
      canvas.dataset.webglInitCount = String(webglInitsRef.current)

      try {
        const initial = prepareCobeData(
          markersRef.current,
          arcsRef.current,
          maxFaintArcsRef.current,
          selectedIdRef.current
        )

        globe = createGlobe(canvas, {
          devicePixelRatio: Math.min(window.devicePixelRatio || 1, 2),
          width,
          height,
          phi: INITIAL_PHI,
          theta: BASE_THETA,
          dark: 0.78,
          diffuse: 1.4,
          mapSamples: 16000,
          mapBrightness: 6.5,
          mapBaseBrightness: 0.18,
          baseColor: [0.26, 0.3, 0.38],
          markerColor: [0.82, 0.85, 0.9],
          glowColor: [0.16, 0.22, 0.32],
          markerElevation: MARKER_ELEVATION,
          markers: initial.cobeMarkers,
          arcs: initial.cobeArcs,
          arcColor: [0.28, 0.31, 0.37],
          arcWidth: 0.7,
          arcHeight: 0.18,
          opacity: 0.98,
          context: { preserveDrawingBuffer: true },
        })
        if (canvas.width === 0 || canvas.height === 0) {
          switchToCanvas2D()
          return
        }
        activeMode = "webgl"
        setRendererMode("webgl")
        setRenderError(null)
      } catch (err) {
        console.warn("[GlobeSatellites] WebGL init failed; falling back to 2D canvas:", err)
        switchToCanvas2D()
        return
      }

      const animate = () => {
        if (disposed || !globe || activeMode !== "webgl") return

        const { phi, theta } = advanceRotation()
        const frame = getFrameDataRef.current?.()
        const liveMarkers = frame?.markers ?? markersRef.current
        const liveArcs = frame?.arcs ?? arcsRef.current
        const { cobeMarkers, cobeArcs } = prepareCobeData(
          liveMarkers,
          liveArcs,
          maxFaintArcsRef.current,
          selectedIdRef.current
        )

        const hostRect = hostEl.getBoundingClientRect()
        const curW = Math.round(hostRect.width || hostEl.offsetWidth)
        const curH = Math.round(hostRect.height || hostEl.offsetHeight || curW)
        const sizePatch =
          curW > 0 &&
          (curW !== lastSizeRef.current.width || curH !== lastSizeRef.current.height)
            ? (() => {
                lastSizeRef.current = { width: curW, height: curH }
                return { width: curW, height: curH }
              })()
            : {}

        try {
          globe.update({
            phi,
            theta,
            markers: cobeMarkers,
            arcs: cobeArcs,
            ...sizePatch,
          })
        } catch (err) {
          console.warn("[GlobeSatellites] WebGL update failed; falling back to 2D canvas:", err)
          switchToCanvas2D()
          return
        }

        animationId = requestAnimationFrame(animate)
      }

      animate()
    }

    const ro = new ResizeObserver((entries) => {
      const r = entries[0]?.contentRect
      if (!r || r.width <= 0) return
      if (activeMode === null) {
        init()
      }
    })
    ro.observe(hostEl)

    if (hostEl.offsetWidth > 0) {
      init()
    }

    return () => {
      disposed = true
      ro.disconnect()
      if (animationId) cancelAnimationFrame(animationId)
      if (cleanupListeners) cleanupListeners()
      if (globe) {
        globe.destroy()
        globe = null
      }
      if (activeCanvas && canvasRef.current === activeCanvas) {
        canvasRef.current = null
      }
      hostEl.replaceChildren()
    }
  }, [])

  const terminalMarkers = markers.filter((m) => m.kind && m.kind !== "satellite")
  const satCount = markers.filter((m) => !m.kind || m.kind === "satellite").length

  return (
    <div className={`relative w-full aspect-square min-h-[300px] select-none ${className}`}>
      {/* Imperatively managed canvas host prevents cobe reparenting from conflicting with React */}
      <div ref={hostRef} className="pointer-events-auto absolute inset-0" />

      {rendererMode === "error" && renderError && (
        <div
          role="alert"
          className="absolute inset-0 flex flex-col items-center justify-center rounded-full border border-border bg-[#141415] p-6 text-center"
        >
          <AlertTriangle
            className="mb-2 size-4 text-[#e5484d]"
            strokeWidth={1.5}
          />
          <p className="text-[13px] font-medium text-[#ededed]">
            Globe renderer unavailable
          </p>
          <p className="mt-1 max-w-xs text-xs text-[#a1a1a6]">{renderError}</p>
          <div className="mt-3 font-mono text-xs tabular-nums text-[#85858b]">
            {satCount} satellites · {terminalMarkers.length} ground sites staged
          </div>
          {terminalMarkers.length > 0 && (
            <div className="mt-3 flex flex-wrap justify-center gap-2">
              {terminalMarkers.map((t) => (
                <span
                  key={t.id}
                  className="rounded-[6px] border border-border bg-[#19191b] px-2 py-0.5 font-mono text-xs tabular-nums text-[#ededed]"
                >
                  {t.id} ({t.location[0].toFixed(1)}°, {t.location[1].toFixed(1)}°)
                </span>
              ))}
            </div>
          )}
        </div>
      )}

      {rendererMode === "webgl" &&
        supportsAnchor &&
        markers.map((m) => {
          const anchorId = toAnchorId(m.id)
          const kind = m.kind ?? "satellite"
          const isSelected = selectedId === m.id

          if (kind === "user_terminal") {
            return (
              <div
                key={m.id}
                style={{
                  position: "absolute",
                  positionAnchor: `--cobe-${anchorId}`,
                  bottom: "anchor(top)",
                  left: "anchor(center)",
                  translate: "-50% -4px",
                  zIndex: isSelected ? 20 : 10,
                  pointerEvents: "none",
                  opacity: `var(--cobe-visible-${anchorId}, 0)`,
                  transition: "opacity 180ms cubic-bezier(0.22, 1, 0.36, 1)",
                }}
              >
                <div
                  className={`flex items-center gap-1.5 rounded-[6px] border px-2 py-0.5 font-mono text-xs ${
                    isSelected
                      ? "border-[#4da3ff] bg-[#19191b] text-[#ededed]"
                      : "border-white/[0.14] bg-[#0f0f10] text-[#ededed]"
                  }`}
                >
                  <span className="size-1.5 shrink-0 rounded-full bg-[#4da3ff]" />
                  <span className="whitespace-nowrap">{m.label ?? m.id}</span>
                </div>
              </div>
            )
          }

          if (kind === "ground_station") {
            return (
              <div
                key={m.id}
                style={{
                  position: "absolute",
                  positionAnchor: `--cobe-${anchorId}`,
                  bottom: "anchor(top)",
                  left: "anchor(center)",
                  translate: "-50% -4px",
                  zIndex: isSelected ? 20 : 10,
                  pointerEvents: "none",
                  opacity: `var(--cobe-visible-${anchorId}, 0)`,
                  transition: "opacity 180ms cubic-bezier(0.22, 1, 0.36, 1)",
                }}
              >
                <div
                  className={`flex items-center gap-1.5 rounded-[6px] border px-2 py-0.5 font-mono text-xs ${
                    isSelected
                      ? "border-[#e5a00d] bg-[#19191b] text-[#ededed]"
                      : "border-white/[0.14] bg-[#0f0f10] text-[#ededed]"
                  }`}
                >
                  <span className="size-1.5 shrink-0 rounded-full bg-[#e5a00d]" />
                  <span className="whitespace-nowrap">{m.label ?? m.id}</span>
                </div>
              </div>
            )
          }

          return null
        })}
    </div>
  )
}
